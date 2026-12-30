"""Tests for the project settings that the dashboard exposes: domains, webhooks, integrations, etc."""

import json
from unittest import mock

import dns.resolver
import django_dynamic_fixture as fixture
from django.urls import reverse

from readthedocs.builds.constants import BUILD_STATE_CANCELLED
from readthedocs.builds.constants import BUILD_STATE_TRIGGERED
from readthedocs.projects.models import Domain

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
