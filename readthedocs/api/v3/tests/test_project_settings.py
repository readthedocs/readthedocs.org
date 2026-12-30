"""Tests for the project settings that the dashboard exposes: domains, webhooks, integrations, etc."""

import json
from unittest import mock

from django.urls import reverse

from readthedocs.builds.constants import BUILD_STATE_CANCELLED
from readthedocs.builds.constants import BUILD_STATE_TRIGGERED
from readthedocs.integrations.models import HttpExchange
from readthedocs.integrations.models import Integration

from .mixins import APIEndpointMixin


class ProjectResourceTestMixin(APIEndpointMixin):
    """Helpers for resources nested under ``/projects/<slug>/``."""

    basename = None
    lookup_url_kwarg = None

    def setUp(self):
        super().setUp()
        self.client.credentials(HTTP_AUTHORIZATION=f"Token {self.token.key}")

    def list_url(self, project=None):
        project = project or self.project
        return reverse(
            f"{self.basename}-list",
            kwargs={"parent_lookup_project__slug": project.slug},
        )

    def detail_url(self, obj, suffix="detail"):
        return reverse(
            f"{self.basename}-{suffix}",
            kwargs={
                "parent_lookup_project__slug": obj.project.slug,
                self.lookup_url_kwarg: obj.pk,
            },
        )

    def assert_admin_only(self, url):
        """Anonymous users and users that aren't admins of the project can't read or write."""
        self.client.logout()
        assert self.client.get(url).status_code == 401
        assert self.client.post(url, {}).status_code == 401

        self.client.credentials(HTTP_AUTHORIZATION=f"Token {self.others_token.key}")
        assert self.client.get(url).status_code == 403
        assert self.client.post(url, {}).status_code == 403


class IntegrationsEndpointTests(ProjectResourceTestMixin):
    basename = "projects-integrations"
    lookup_url_kwarg = "integration_pk"

    def setUp(self):
        super().setUp()
        self.integration = Integration.objects.create(
            project=self.project, integration_type=Integration.API_WEBHOOK
        )

    def test_permissions(self):
        self.assert_admin_only(self.list_url())

    def test_detail(self):
        response = self.client.get(self.detail_url(self.integration))
        assert response.status_code == 200
        data = response.json()
        assert data["type"] == "api_webhook"
        assert data["secret"] == self.integration.secret
        assert data["_links"]["webhook"].endswith(
            f"/api/v2/webhook/project/{self.integration.pk}/"
        )

    def test_exchanges(self):
        HttpExchange.objects.create(
            related_object=self.integration,
            request_headers={"X-GitHub-Event": "push"},
            request_body="{}",
            response_headers={},
            response_body="ok",
            status_code=200,
        )
        url = self.detail_url(self.integration) + "exchanges/"
        self.assert_admin_only(url)
        self.client.credentials(HTTP_AUTHORIZATION=f"Token {self.token.key}")
        response = self.client.get(url)
        assert response.status_code == 200
        results = response.json()["results"]
        assert len(results) == 1
        assert results[0]["status_code"] == 200
        assert results[0]["request_headers"] == {"X-GitHub-Event": "push"}

    @mock.patch("readthedocs.api.v3.views.attach_webhook")
    def test_create(self, attach_webhook):
        response = self.client.post(self.list_url(), {"type": "github_webhook"})
        assert response.status_code == 201
        integration = self.project.integrations.get(integration_type=Integration.GITHUB_WEBHOOK)
        assert integration.secret
        attach_webhook.assert_called_once_with(
            project_pk=self.project.pk,
            user_pk=self.me.pk,
            integration=integration,
        )

    def test_create_github_app(self):
        response = self.client.post(self.list_url(), {"type": "githubapp"})
        assert response.status_code == 400

    @mock.patch("readthedocs.api.v3.views.attach_webhook")
    def test_sync(self, attach_webhook):
        attach_webhook.return_value = True
        response = self.client.post(self.detail_url(self.integration, suffix="sync"))
        assert response.status_code == 200
        assert response.json() == {"synced": True}

        attach_webhook.return_value = False
        response = self.client.post(self.detail_url(self.integration, suffix="sync"))
        assert response.status_code == 400

    def test_delete(self):
        response = self.client.delete(self.detail_url(self.integration))
        assert response.status_code == 204
        assert not self.project.integrations.exists()

    def test_github_app_integration_is_read_only(self):
        integration = Integration.objects.create(
            project=self.project, integration_type=Integration.GITHUBAPP
        )
        response = self.client.get(self.detail_url(integration))
        assert response.status_code == 200
        assert response.json()["type"] == "githubapp"
        assert response.json()["_links"]["webhook"] is None

        assert self.client.delete(self.detail_url(integration)).status_code == 403
        assert self.client.post(self.detail_url(integration, suffix="sync")).status_code == 403


class ProjectActionsTests(ProjectResourceTestMixin):
    """Dashboard actions on existing endpoints: delete, translations and cancelling builds."""

    def setUp(self):
        super().setUp()
        self.project_url = reverse("projects-detail", kwargs={"project_slug": self.project.slug})
        self.translation = self._create_new_project()
        self.translation.language = "es"
        self.translation.save()

    def translations_url(self, translation=None):
        if translation:
            return reverse(
                "projects-translations-detail",
                kwargs={
                    "parent_lookup_main_language_project__slug": self.project.slug,
                    "project_slug": translation.slug,
                },
            )
        return reverse(
            "projects-translations-list",
            kwargs={"parent_lookup_main_language_project__slug": self.project.slug},
        )

    def test_update_project_settings(self):
        response = self.client.patch(
            self.project_url,
            {
                "description": "New description",
                "git_checkout_command": ["git clone --depth 1 $READTHEDOCS_GIT_CLONE_URL ."],
                "show_build_overview_in_comment": False,
            },
            format="json",
        )
        assert response.status_code == 204
        self.project.refresh_from_db()
        assert self.project.description == "New description"
        assert self.project.git_checkout_command == [
            "git clone --depth 1 $READTHEDOCS_GIT_CLONE_URL ."
        ]
        assert not self.project.show_build_overview_in_comment

    def test_create_translation(self):
        response = self.client.post(self.translations_url(), {"project": self.translation.slug})
        assert response.status_code == 201
        assert response.json()["slug"] == self.translation.slug
        self.translation.refresh_from_db()
        assert self.translation.main_language_project == self.project

    def test_create_translation_invalid(self):
        # Same language as the main project.
        self.translation.language = self.project.language
        self.translation.save()
        response = self.client.post(self.translations_url(), {"project": self.translation.slug})
        assert response.status_code == 400
        assert "project" in response.json()

        # The user isn't an admin of the translation.
        response = self.client.post(
            self.translations_url(), {"project": self.others_project.slug}
        )
        assert response.status_code == 400

    def test_create_translation_permissions(self):
        self.client.credentials(HTTP_AUTHORIZATION=f"Token {self.others_token.key}")
        response = self.client.post(self.translations_url(), {"project": "others-project"})
        assert response.status_code == 403

    def test_delete_translation(self):
        self.project.translations.add(self.translation)
        response = self.client.delete(self.translations_url(self.translation))
        assert response.status_code == 204
        self.translation.refresh_from_db()
        assert self.translation.main_language_project is None

        self.project.translations.add(self.translation)
        self.client.credentials(HTTP_AUTHORIZATION=f"Token {self.others_token.key}")
        response = self.client.delete(self.translations_url(self.translation))
        assert response.status_code == 403

    def test_cancel_build(self):
        url = reverse(
            "projects-builds-cancel",
            kwargs={"parent_lookup_project__slug": self.project.slug, "build_pk": self.build.pk},
        )
        # The build already finished.
        assert self.client.post(url).status_code == 400

        self.build.state = BUILD_STATE_TRIGGERED
        self.build.save()

        self.client.credentials(HTTP_AUTHORIZATION=f"Token {self.others_token.key}")
        assert self.client.post(url).status_code == 403

        self.client.credentials(HTTP_AUTHORIZATION=f"Token {self.token.key}")
        assert self.client.post(url).status_code == 204
        self.build.refresh_from_db()
        assert self.build.state == BUILD_STATE_CANCELLED
