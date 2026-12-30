"""Tests for the project settings that the dashboard exposes: domains, webhooks, integrations, etc."""

import json

import django_dynamic_fixture as fixture
from django.urls import reverse

from readthedocs.builds.constants import BUILD_STATE_CANCELLED
from readthedocs.builds.constants import BUILD_STATE_TRIGGERED
from readthedocs.integrations.models import HttpExchange
from readthedocs.projects.models import EmailHook
from readthedocs.projects.models import WebHook
from readthedocs.projects.models import WebHookEvent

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


class EmailNotificationsEndpointTests(ProjectResourceTestMixin):
    basename = "projects-email-notifications"
    lookup_url_kwarg = "emailnotification_pk"

    def setUp(self):
        super().setUp()
        self.email = fixture.get(EmailHook, project=self.project, email="docs@example.com")

    def test_permissions(self):
        self.assert_admin_only(self.list_url())

    def test_list(self):
        response = self.client.get(self.list_url())
        assert response.status_code == 200
        assert [email["email"] for email in response.json()["results"]] == ["docs@example.com"]

    def test_create(self):
        response = self.client.post(self.list_url(), {"email": "team@example.com"})
        assert response.status_code == 201
        assert self.project.emailhook_notifications.filter(email="team@example.com").exists()

    def test_create_existing_email(self):
        response = self.client.post(self.list_url(), {"email": "docs@example.com"})
        assert response.status_code == 201
        assert response.json()["pk"] == self.email.pk
        assert self.project.emailhook_notifications.count() == 1

    def test_create_invalid_email(self):
        response = self.client.post(self.list_url(), {"email": "not-an-email"})
        assert response.status_code == 400

    def test_delete(self):
        response = self.client.delete(self.detail_url(self.email))
        assert response.status_code == 204
        assert not self.project.emailhook_notifications.exists()


class WebhooksEndpointTests(ProjectResourceTestMixin):
    basename = "projects-webhooks"
    lookup_url_kwarg = "webhook_pk"

    def setUp(self):
        super().setUp()
        for name, _ in WebHookEvent.EVENTS:
            WebHookEvent.objects.get_or_create(name=name)
        self.webhook = fixture.get(
            WebHook,
            project=self.project,
            url="https://example.com/hook/",
            payload="{}",
            events=[WebHookEvent.objects.get(name=WebHookEvent.BUILD_FAILED)],
        )

    def test_exchanges(self):
        HttpExchange.objects.create(
            related_object=self.webhook,
            request_headers={},
            request_body="{}",
            response_headers={},
            response_body="",
            status_code=500,
        )
        url = self.detail_url(self.webhook) + "exchanges/"
        self.assert_admin_only(url)
        self.client.credentials(HTTP_AUTHORIZATION=f"Token {self.token.key}")
        response = self.client.get(url)
        assert response.status_code == 200
        results = response.json()["results"]
        assert len(results) == 1
        assert results[0]["status_code"] == 500

    def test_permissions(self):
        self.assert_admin_only(self.list_url())

    def test_detail(self):
        response = self.client.get(self.detail_url(self.webhook))
        assert response.status_code == 200
        data = response.json()
        assert data["url"] == "https://example.com/hook/"
        assert data["events"] == ["build:failed"]
        assert data["secret"] == self.webhook.secret

    def test_create(self):
        response = self.client.post(
            self.list_url(),
            {
                "url": "https://example.com/new/",
                "events": ["build:passed", "build:failed"],
                "payload": '{"build": "{{ build.id }}"}',
                "secret": "ignored",
            },
            format="json",
        )
        assert response.status_code == 201
        webhook = self.project.webhook_notifications.get(url="https://example.com/new/")
        assert set(webhook.events.values_list("name", flat=True)) == {
            "build:passed",
            "build:failed",
        }
        assert webhook.payload == '{\n  "build": "{{ build.id }}"\n}'
        assert webhook.secret != "ignored"
        assert response.json()["secret"] == webhook.secret

    def test_create_default_payload(self):
        response = self.client.post(
            self.list_url(),
            {"url": "https://example.com/new/", "events": ["build:failed"]},
            format="json",
        )
        assert response.status_code == 201
        assert json.loads(response.json()["payload"])["slug"] == "{{ project.slug }}"

    def test_create_invalid(self):
        response = self.client.post(
            self.list_url(),
            {"url": "https://example.com/new/", "events": ["build:unknown"], "payload": "{"},
            format="json",
        )
        assert response.status_code == 400
        assert set(response.json()) == {"events", "payload"}

    def test_update(self):
        response = self.client.patch(
            self.detail_url(self.webhook), {"events": ["build:triggered"]}, format="json"
        )
        assert response.status_code == 204
        assert list(self.webhook.events.values_list("name", flat=True)) == ["build:triggered"]

    def test_delete(self):
        response = self.client.delete(self.detail_url(self.webhook))
        assert response.status_code == 204
        assert not self.project.webhook_notifications.exists()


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
