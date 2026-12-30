"""Tests for the project settings that the dashboard exposes: domains, webhooks, integrations, etc."""

import json

from django.urls import reverse

from readthedocs.builds.constants import BUILD_STATE_CANCELLED
from readthedocs.builds.constants import BUILD_STATE_TRIGGERED
from readthedocs.projects.models import AutomationRule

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
