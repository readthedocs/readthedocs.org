from unittest import mock

import django_dynamic_fixture as fixture
import pytest
from django.core.cache import cache
from django.core.handlers.wsgi import WSGIHandler
from django.test import RequestFactory
from django.test import override_settings

from readthedocs.projects.models import Domain
from readthedocs.projects.models import HTTPHeader
from readthedocs.proxito.fastpath import FastPath
from readthedocs.proxito.tests.base import BaseDocServing
from readthedocs.redirects.models import Redirect


@pytest.mark.proxito
@override_settings(
    PUBLIC_DOMAIN="dev.readthedocs.io",
    RTD_EXTERNAL_VERSION_DOMAIN="dev.readthedocs.build",
)
class TestFastPath(BaseDocServing):
    host = "project.dev.readthedocs.io"

    def setUp(self):
        super().setUp()
        cache.clear()
        self.django = mock.Mock(wraps=WSGIHandler())
        self.application = FastPath(self.django)

    def get(self, path, host=None, fast_path=True):
        """Return the response headers, and check who answered."""
        self.django.reset_mock()
        start_response = mock.Mock()
        environ = RequestFactory().get(path, headers={"host": host or self.host}).environ
        self.application(environ, start_response)
        assert self.django.called != fast_path
        status, headers = start_response.call_args.args[:2]
        return {"status": status, **dict(headers)}

    def test_django_answers_first_and_the_fast_path_after(self):
        fixture.get(
            self.version.__class__,
            project=self.project,
            slug="stable",
            privacy_level="public",
            active=True,
            built=True,
        )
        django = self.get("/en/latest/guide/", fast_path=False)
        with self.assertNumQueries(0):
            fast = self.get("/en/latest/guide/")
        django.pop("Content-Length")
        assert fast == django
        assert fast["X-Accel-Redirect"] == "/proxito/media/html/project/latest/guide/index.html"

        # Another page of another version gets what Django would send for it.
        fast = self.get("/en/stable/api/index.html")
        cache.clear()
        django = self.get("/en/stable/api/index.html", fast_path=False)
        django.pop("Content-Length")
        assert fast == django
        assert fast["X-RTD-Version"] == "stable"

    def test_custom_domain_headers(self):
        domain = fixture.get(
            Domain, project=self.project, domain="docs.example.com", https=False, hsts_max_age=3600
        )
        fixture.get(
            HTTPHeader,
            domain=domain,
            name="X-Frame-Options",
            value="DENY",
            only_if_secure_request=False,
        )
        self.get("/en/latest/", host="docs.example.com", fast_path=False)
        fast = self.get("/en/latest/install.html", host="docs.example.com")
        cache.clear()
        django = self.get("/en/latest/install.html", host="docs.example.com", fast_path=False)
        django.pop("Content-Length")
        assert fast == django
        assert fast["X-Frame-Options"] == "DENY"

    def test_django_answers_everything_but_pages_of_public_versions(self):
        self.get("/en/latest/", fast_path=False)
        self.get("/en/latest/")
        self.get("/", fast_path=False)
        self.get("/es/latest/", fast_path=False)
        self.get("/projects/subproject/en/latest/", fast_path=False)
        self.get("/en/unknown/", fast_path=False)
        self.get("/_/static/file.js", fast_path=False)
        self.get("/en/latest/", host="unknown.dev.readthedocs.io", fast_path=False)
        # None of those changed what the fast path knows about the domain.
        self.get("/en/latest/")

    def test_django_answers_projects_with_forced_redirects(self):
        Redirect.objects.create(
            project=self.project, redirect_type="exact", from_url="/a", to_url="/b", force=True
        )
        self.get("/en/latest/guide/", fast_path=False)
        self.get("/en/latest/guide/", fast_path=False)

    def test_django_answers_when_the_fast_path_fails(self):
        self.get("/en/latest/guide/", fast_path=False)
        with mock.patch("readthedocs.proxito.fastpath.serve", side_effect=KeyError):
            self.get("/en/latest/guide/", fast_path=False)
