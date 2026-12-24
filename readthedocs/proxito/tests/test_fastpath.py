from unittest import mock

import pytest
from django.core.cache import cache
from django.test import override_settings

from readthedocs.proxito.fastpath import FastPath
from readthedocs.proxito.tests.base import BaseDocServing
from readthedocs.redirects.models import Redirect


@pytest.mark.proxito
@override_settings(
    PUBLIC_DOMAIN="dev.readthedocs.io", RTD_EXTERNAL_VERSION_DOMAIN="dev.readthedocs.build"
)
class TestFastPath(BaseDocServing):
    host = "project.dev.readthedocs.io"

    def setUp(self):
        super().setUp()
        cache.clear()
        self.django = mock.Mock(return_value=[b"from Django"])
        self.application = FastPath(self.django)

    def get(self, path, host=None):
        """Return the fast path's response headers, or ``None`` when Django answered."""
        self.django.reset_mock()
        start_response = mock.Mock()
        environ = {
            "REQUEST_METHOD": "GET",
            "HTTP_HOST": host or self.host,
            "PATH_INFO": path,
            "wsgi.url_scheme": "http",
        }
        self.application(environ, start_response)
        if not self.django.called:
            return dict(start_response.call_args.args[1])

    def test_django_answers_first_and_caches_the_record(self):
        assert self.get("/en/latest/guide/") is None
        response = self.client.get("/en/latest/guide/", headers={"host": self.host})
        assert response.status_code == 200
        assert self.get("/en/latest/guide/") is None

        # Django caches the record when the fast path asked for it.
        self.cache_record()
        with self.assertNumQueries(0):
            headers = self.get("/en/latest/guide/")
        assert headers["X-Accel-Redirect"] == response["X-Accel-Redirect"]
        assert headers["X-RTD-Version"] == "latest"

    def cache_record(self, host=None):
        self.get("/", host=host)
        environ = self.django.call_args.args[0]
        self.client.get("/", headers={"host": host or self.host}, **environ)

    def test_django_answers_everything_but_pages_of_public_versions(self):
        self.version.project.versions.filter(slug="latest").update(privacy_level="private")
        self.cache_record()
        assert self.get("/en/latest/") is None
        assert self.get("/") is None
        assert self.get("/es/latest/") is None
        assert self.get("/projects/subproject/en/latest/") is None
        assert self.get("/en/unknown/") is None
        assert self.get("/_/static/file.js") is None
        assert self.get("/en/latest/", host="unknown.dev.readthedocs.io") is None

    def test_django_answers_projects_with_forced_redirects(self):
        Redirect.objects.create(
            project=self.project, redirect_type="exact", from_url="/a", to_url="/b", force=True
        )
        self.cache_record()
        assert self.get("/en/latest/guide/") is None

    def test_django_answers_when_the_fast_path_fails(self):
        self.cache_record()
        with mock.patch("readthedocs.proxito.fastpath.serve", side_effect=KeyError):
            assert self.get("/en/latest/guide/") is None
