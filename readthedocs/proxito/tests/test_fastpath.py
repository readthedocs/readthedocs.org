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

    def check_same_as_django(self, path):
        fast = self.get(path)
        records = cache.get(f"proxito:fast-path:http:{self.host}")
        cache.clear()
        django = self.get(path, fast_path=False)
        django.pop("Content-Length")
        assert fast == django
        cache.set(f"proxito:fast-path:http:{self.host}", records)

    def test_translations_and_subprojects(self):
        self.subproject_alias.versioning_scheme = "single_version_without_translations"
        self.subproject_alias.save()
        sampled = [
            "/en/latest/",
            "/es/latest/",
            "/projects/subproject/en/latest/",
            "/projects/subproject/es/latest/",
            "/projects/this-is-an-alias/",
        ]
        for path in sampled:
            self.get(path, fast_path=False)
        self.check_same_as_django("/en/latest/guide/")
        self.check_same_as_django("/es/latest/guide/")
        self.check_same_as_django("/projects/subproject/en/latest/guide/index.html")
        self.check_same_as_django("/projects/subproject/es/latest/api.html")
        self.check_same_as_django("/projects/this-is-an-alias/guide/api.html")

    def test_django_answers_everything_but_pages_of_public_versions(self):
        self.get("/en/latest/", fast_path=False)
        self.get("/en/latest/")
        self.get("/", fast_path=False)
        self.get("/en/unknown/", fast_path=False)
        self.get("/_/static/file.js", fast_path=False)
        self.get("/en/latest/../latest/", fast_path=False)
        self.get("/projects/unknown/en/latest/", fast_path=False)
        self.get("/en/latest/", host="unknown.dev.readthedocs.io", fast_path=False)
        self.version.privacy_level = "private"
        self.version.save()
        cache.clear()
        self.get("/en/latest/", fast_path=False)
        self.get("/en/latest/", fast_path=False)

    @mock.patch("readthedocs.proxito.fastpath.newrelic")
    def test_new_relic_transaction_name(self, newrelic):
        self.get("/en/latest/", fast_path=False)
        newrelic.set_transaction_name.assert_not_called()
        self.get("/en/latest/")
        newrelic.set_transaction_name.assert_called_once_with(
            "readthedocs.proxito.fastpath:FastPath"
        )

    def test_django_answers_projects_with_forced_redirects(self):
        Redirect.objects.create(
            project=self.project, redirect_type="exact", from_url="/a", to_url="/b", force=True
        )
        self.get("/en/latest/guide/", fast_path=False)
        self.get("/en/latest/guide/", fast_path=False)

    def test_django_answers_when_the_cache_is_down(self):
        with mock.patch("readthedocs.proxito.fastpath.cache") as cache_down:
            cache_down.get.side_effect = ConnectionError
            assert self.get("/en/latest/guide/", fast_path=False)["status"] == "200 OK"
            cache_down.get.side_effect = [None, ConnectionError]
            assert self.get("/en/latest/guide/", fast_path=False)["status"] == "200 OK"

    def test_django_answers_when_the_fast_path_fails(self):
        self.get("/en/latest/guide/", fast_path=False)
        with mock.patch("readthedocs.proxito.fastpath.serve", side_effect=KeyError):
            self.get("/en/latest/guide/", fast_path=False)
