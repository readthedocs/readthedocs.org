"""Tests for the project settings that the dashboard exposes: domains, webhooks, integrations, etc."""

import json

import django_dynamic_fixture as fixture
from django.test import override_settings
from django.urls import reverse

from readthedocs.builds.constants import BUILD_STATE_CANCELLED
from readthedocs.builds.constants import BUILD_STATE_TRIGGERED
from readthedocs.projects.constants import ADDONS_FLYOUT_SORTING_CUSTOM_PATTERN
from readthedocs.projects.models import AddonsConfig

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
