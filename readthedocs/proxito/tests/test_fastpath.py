from datetime import timedelta
from unittest import mock

import django_dynamic_fixture as fixture
import pytest
from django.test import override_settings
from django.utils import timezone

from readthedocs.projects.models import Domain
from readthedocs.projects.models import ServingRecord
from readthedocs.projects.tasks.utils import build_serving_record
from readthedocs.proxito.fastpath import FastPath
from readthedocs.proxito.fastpath import Records
from readthedocs.proxito.middleware import MISSING_RECORD
from readthedocs.proxito.records import save_record
from readthedocs.proxito.tests.base import BaseDocServing
from readthedocs.redirects.models import Redirect


@pytest.mark.proxito
@override_settings(RTD_PROXITO_FAST_PATH=True)
class TestFastPath(BaseDocServing):
    def setUp(self):
        super().setUp()
        self.django = mock.Mock(return_value=[b"from Django"])
        self.application = FastPath(self.django)

    def get(self, host, path):
        environ = {
            "REQUEST_METHOD": "GET",
            "HTTP_HOST": host,
            "PATH_INFO": path,
            "wsgi.url_scheme": "http",
        }
        start_response = mock.Mock()
        body = self.application(environ, start_response)
        if self.django.called:
            return environ, None
        status, headers = start_response.call_args.args
        return environ, (status, dict(headers), body)

    def test_page_is_answered_from_the_record(self):
        save_record(self.project)
        with self.assertNumQueries(1):
            _, (status, headers, _) = self.get("project.dev.readthedocs.io", "/en/latest/guide/")
        assert status == "200 OK"
        assert headers["X-Accel-Redirect"] == "/proxito/media/html/project/latest/guide/index.html"
        assert headers["X-RTD-Project"] == "project"
        assert headers["X-RTD-Version"] == "latest"
        assert headers["Cache-Tag"] == "project,project:latest"

    def test_translation_is_answered_from_two_records(self):
        save_record(self.project)
        save_record(self.translation)
        with self.assertNumQueries(2):
            _, (_, headers, _) = self.get("project.dev.readthedocs.io", "/es/latest/")
        assert headers["X-Accel-Redirect"] == "/proxito/media/html/translation/latest/index.html"

    def test_custom_domain(self):
        fixture.get(Domain, project=self.project, domain="docs.example.com", https=False)
        save_record(self.project)
        _, (_, headers, _) = self.get("docs.example.com", "/en/latest/")
        assert headers["X-RTD-Project-Method"] == "custom_domain"

    def test_missing_record_falls_back(self):
        environ, response = self.get("project.dev.readthedocs.io", "/en/latest/")
        assert response is None
        assert environ[MISSING_RECORD] == "project"

    def test_missing_record_of_custom_domain_falls_back(self):
        environ, response = self.get("docs.example.com", "/en/latest/")
        assert response is None
        assert environ[MISSING_RECORD] is True

    def test_old_record_falls_back(self):
        save_record(self.project)
        ServingRecord.objects.update(modified=timezone.now() - timedelta(hours=2))
        environ, response = self.get("project.dev.readthedocs.io", "/en/latest/")
        assert response is None
        assert environ[MISSING_RECORD] == "project"

    def test_other_requests_fall_back(self):
        save_record(self.project)
        for path in [
            "/",
            "/en/latest",
            "/en/nope/",
            "/_/static/x.js",
            "/robots.txt",
            "/en//latest/",
        ]:
            self.django.reset_mock()
            environ, response = self.get("project.dev.readthedocs.io", path)
            assert response is None, path
            assert MISSING_RECORD not in environ

    def test_error_falls_back(self):
        self.application.records = mock.Mock(by_slug=mock.Mock(side_effect=Exception))
        _, response = self.get("project.dev.readthedocs.io", "/en/latest/")
        assert response is None

    def test_changes_delete_the_record(self):
        changes = [
            lambda: self.project.save(),
            lambda: self.version.save(),
            lambda: self.project.versions.first().delete(),
            lambda: fixture.get(Domain, project=self.project, domain="docs.example.com"),
            lambda: fixture.get(Redirect, project=self.project),
            lambda: self.project.addons.save(),
            lambda: self.translation.save(),
            lambda: self.subproject.save(),
            lambda: self.subproject_alias.superprojects.first().delete(),
            lambda: self.subproject.delete(),
            lambda: self.translation.delete(),
        ]
        for change in changes:
            save_record(self.project)
            change()
            assert Records().by_slug("project") is None

    def test_change_to_another_project_keeps_the_record(self):
        save_record(self.project)
        self.subproject.versions.first().save()
        assert Records().by_slug("project")

    @mock.patch("readthedocs.proxito.middleware.build_serving_record")
    def test_django_builds_the_missing_record(self, build_serving_record):
        for _ in range(2):
            self.client.get(
                "/en/latest/",
                headers={"host": "project.dev.readthedocs.io"},
                **{MISSING_RECORD: True},
            )
        build_serving_record.delay.assert_called_once_with(project_slug="project")

    @mock.patch("readthedocs.proxito.middleware.build_serving_record")
    def test_django_builds_nothing_when_the_record_exists(self, build_serving_record):
        self.client.get("/en/latest/", headers={"host": "project.dev.readthedocs.io"})
        build_serving_record.delay.assert_not_called()

    def test_build_task(self):
        build_serving_record(project_slug="project")
        build_serving_record(project_slug="nope")
        assert Records().by_slug("project")["versions"] == ["latest"]
