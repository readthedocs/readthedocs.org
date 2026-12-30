"""Tests for the project settings that the dashboard exposes: domains, webhooks, integrations, etc."""

import json
from unittest import mock

import dns.resolver
import django_dynamic_fixture as fixture
from django.test import override_settings
from django.urls import reverse

from readthedocs.builds.constants import BUILD_STATE_CANCELLED
from readthedocs.builds.constants import BUILD_STATE_TRIGGERED
from readthedocs.integrations.models import Integration
from readthedocs.projects.constants import ADDONS_FLYOUT_SORTING_CUSTOM_PATTERN
from readthedocs.projects.models import AddonsConfig
from readthedocs.projects.models import AutomationRule
from readthedocs.projects.models import Domain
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


@mock.patch(
    "readthedocs.projects.forms.dns.resolver.resolve",
    new=mock.MagicMock(side_effect=dns.resolver.NoAnswer),
)
class DomainsEndpointTests(ProjectResourceTestMixin):
    basename = "projects-domains"
    lookup_url_kwarg = "domain_pk"

    def setUp(self):
        super().setUp()
        self.domain = fixture.get(
            Domain, project=self.project, domain="docs.example.com", canonical=False, https=False
        )
        self.others_domain = fixture.get(
            Domain, project=self.others_project, domain="docs.other.com"
        )

    def test_permissions(self):
        self.assert_admin_only(self.list_url())

    def test_list(self):
        response = self.client.get(self.list_url())
        assert response.status_code == 200
        assert [domain["domain"] for domain in response.json()["results"]] == ["docs.example.com"]

    def test_detail(self):
        response = self.client.get(self.detail_url(self.domain))
        assert response.status_code == 200
        data = response.json()
        assert data["domain"] == "docs.example.com"
        assert data["project"] == "project"
        assert data["_links"]["_self"].endswith(
            f"/api/v3/projects/project/domains/{self.domain.pk}/"
        )

    def test_detail_from_other_project(self):
        url = reverse(
            "projects-domains-detail",
            kwargs={
                "parent_lookup_project__slug": self.project.slug,
                "domain_pk": self.others_domain.pk,
            },
        )
        assert self.client.get(url).status_code == 404

    def test_create(self):
        response = self.client.post(
            self.list_url(), {"domain": "https://Docs.Project.com/", "canonical": True}
        )
        assert response.status_code == 201
        domain = self.project.domains.get(domain="docs.project.com")
        assert domain.canonical
        assert domain.https

    def test_create_validates_like_the_dashboard(self):
        self.domain.canonical = True
        self.domain.save()
        response = self.client.post(
            self.list_url(), {"domain": "docs.project.com", "canonical": True}
        )
        assert response.status_code == 400
        assert response.json() == {"canonical": ["Only one domain can be canonical at a time."]}

        response = self.client.post(self.list_url(), {"domain": "docs.other.com"})
        assert response.status_code == 400
        assert "domain" in response.json()

    def test_create_on_subproject(self):
        self._create_subproject()
        response = self.client.post(self.list_url(self.subproject), {"domain": "docs.project.com"})
        assert response.status_code == 400

    def test_update(self):
        response = self.client.patch(
            self.detail_url(self.domain),
            {"domain": "ignored.example.com", "canonical": True, "https": True},
        )
        assert response.status_code == 204
        self.domain.refresh_from_db()
        assert self.domain.domain == "docs.example.com"
        assert self.domain.canonical
        assert self.domain.https

    def test_delete(self):
        response = self.client.delete(self.detail_url(self.domain))
        assert response.status_code == 204
        assert not self.project.domains.exists()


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


class AutomationRulesEndpointTests(ProjectResourceTestMixin):
    basename = "projects-automation-rules"
    lookup_url_kwarg = "automationrule_pk"

    def setUp(self):
        super().setUp()
        self.rule = self._create_rule(description="First")

    def _create_rule(self, **kwargs):
        return AutomationRule.objects.create(
            project=self.project,
            version_types=["tag"],
            version_predefined_match_pattern="all-versions",
            action=AutomationRule.ACTIVATE_VERSION_ACTION,
            **kwargs,
        )

    def test_permissions(self):
        self.assert_admin_only(self.list_url())

    def test_list(self):
        second = self._create_rule(description="Second", priority=1)
        response = self.client.get(self.list_url())
        assert response.status_code == 200
        assert [rule["pk"] for rule in response.json()["results"]] == [self.rule.pk, second.pk]

    def test_create(self):
        response = self.client.post(
            self.list_url(),
            {
                "description": "Build docs changes",
                "version_types": ["branch", "external"],
                "version_predefined_match_pattern": "custom-match",
                "version_match_pattern": "^release-.*$",
                "webhook_files_match_pattern": ["docs/*.rst"],
                "action": "trigger-build",
            },
            format="json",
        )
        assert response.status_code == 201
        rule = self.project.automation_rules.get(pk=response.json()["pk"])
        assert rule.version_types == ["branch", "external"]
        assert rule.webhook_files_match_pattern == ["docs/*.rst"]
        assert rule.action == AutomationRule.TRIGGER_BUILD_ACTION

    def test_create_infers_custom_match(self):
        response = self.client.post(
            self.list_url(),
            {
                "version_types": ["tag"],
                "version_match_pattern": "^v2.*$",
                "action": "activate-version",
            },
            format="json",
        )
        assert response.status_code == 201
        assert response.json()["version_predefined_match_pattern"] == "custom-match"

    def test_create_without_pattern(self):
        response = self.client.post(
            self.list_url(),
            {"version_types": ["tag"], "action": "activate-version"},
            format="json",
        )
        assert response.status_code == 400
        assert set(response.json()) == {"version_predefined_match_pattern"}

    def test_create_invalid(self):
        data = {
            "version_types": ["tag"],
            "version_predefined_match_pattern": "custom-match",
            "action": "activate-version",
        }
        response = self.client.post(self.list_url(), data, format="json")
        assert response.status_code == 400
        assert set(response.json()) == {"version_match_pattern"}

        data["version_match_pattern"] = "("
        response = self.client.post(self.list_url(), data, format="json")
        assert response.status_code == 400
        assert response.json() == {"version_match_pattern": ["Invalid Python regular expression."]}

        response = self.client.post(
            self.list_url(), {**data, "version_types": ["unknown"]}, format="json"
        )
        assert response.status_code == 400
        assert "version_types" in response.json()

    def test_update(self):
        response = self.client.patch(
            self.detail_url(self.rule), {"enabled": False, "priority": 5}, format="json"
        )
        assert response.status_code == 204
        self.rule.refresh_from_db()
        assert not self.rule.enabled
        assert self.rule.priority == 0

    def test_move(self):
        second = self._create_rule(description="Second", priority=1)
        response = self.client.post(self.detail_url(second, suffix="move"), {"steps": -1})
        assert response.status_code == 204
        self.rule.refresh_from_db()
        second.refresh_from_db()
        assert second.priority == 0
        assert self.rule.priority == 1

        response = self.client.post(self.detail_url(second, suffix="move"), {})
        assert response.status_code == 400

    def test_delete(self):
        response = self.client.delete(self.detail_url(self.rule))
        assert response.status_code == 204
        assert not self.project.automation_rules.exists()


class AddonsEndpointTests(ProjectResourceTestMixin):
    def setUp(self):
        super().setUp()
        self.url = reverse("projects-addons", kwargs={"project_slug": self.project.slug})
        # Created when a project is saved for the first time, the fixture skips that.
        AddonsConfig.objects.get_or_create(project=self.project)

    def test_permissions(self):
        self.client.logout()
        assert self.client.get(self.url).status_code == 401
        assert self.client.patch(self.url, {}).status_code == 401

        self.client.credentials(HTTP_AUTHORIZATION=f"Token {self.others_token.key}")
        assert self.client.get(self.url).status_code == 403
        assert self.client.patch(self.url, {}).status_code == 403

    def test_detail(self):
        response = self.client.get(self.url)
        assert response.status_code == 200
        data = response.json()
        assert data["enabled"] is True
        assert data["analytics_enabled"] is False
        assert data["options_base_version"] is None

    def test_update(self):
        response = self.client.patch(
            self.url,
            {
                "enabled": False,
                "analytics_enabled": True,
                "options_base_version": "v1.0",
                "filetreediff_ignored_files": ["search.html"],
            },
            format="json",
        )
        assert response.status_code == 204
        addons = self.project.addons
        addons.refresh_from_db()
        # Addons can't be disabled on Read the Docs Community.
        assert addons.enabled
        assert addons.analytics_enabled
        assert addons.options_base_version == self.version
        assert addons.filetreediff_ignored_files == ["search.html"]

    @override_settings(RTD_ALLOW_ORGANIZATIONS=True)
    def test_disable_addons_with_organizations(self):
        response = self.client.patch(self.url, {"enabled": False}, format="json")
        assert response.status_code == 204
        self.project.addons.refresh_from_db()
        assert not self.project.addons.enabled

    def test_update_invalid(self):
        response = self.client.patch(
            self.url, {"flyout_sorting": ADDONS_FLYOUT_SORTING_CUSTOM_PATTERN}, format="json"
        )
        assert response.status_code == 400

        response = self.client.patch(
            self.url, {"options_base_version": "not-a-version"}, format="json"
        )
        assert response.status_code == 400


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

    @mock.patch("readthedocs.api.v3.views.delete_object")
    def test_delete_project(self, delete_object):
        response = self.client.delete(self.project_url)
        assert response.status_code == 204
        delete_object.delay.assert_called_once_with(
            model_name="projects.Project",
            pk=self.project.pk,
            user_id=self.me.pk,
        )

    @mock.patch("readthedocs.api.v3.views.delete_object")
    def test_delete_others_project(self, delete_object):
        url = reverse("projects-detail", kwargs={"project_slug": self.others_project.slug})
        assert self.client.delete(url).status_code == 403

        self.client.logout()
        assert self.client.delete(self.project_url).status_code == 401
        delete_object.delay.assert_not_called()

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
