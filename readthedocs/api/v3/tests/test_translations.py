from django.test import override_settings
from django.urls import reverse
from django_dynamic_fixture import get

from readthedocs.projects.constants import PRIVATE
from readthedocs.projects.constants import SINGLE_VERSION_WITHOUT_TRANSLATIONS
from readthedocs.projects.models import Project

from .mixins import APIEndpointMixin


@override_settings(
    RTD_ALLOW_ORGANIZATIONS=False,
    ALLOW_PRIVATE_REPOS=False,
)
class TranslationsEndpointTests(APIEndpointMixin):
    def setUp(self):
        super().setUp()
        self.translation = get(
            Project,
            slug="project-es",
            name="project-es",
            language="es",
            main_language_project=self.project,
            users=[self.me],
            privacy_level="public",
        )
        self.new_project = get(
            Project,
            slug="project-ja",
            name="project-ja",
            language="ja",
            main_language_project=None,
            users=[self.me],
            privacy_level="public",
        )
        self.list_url = reverse(
            "projects-translations-list",
            kwargs={"parent_lookup_main_language_project__slug": self.project.slug},
        )

    def _detail_url(self, project_slug, translation_slug):
        return reverse(
            "projects-translations-detail",
            kwargs={
                "parent_lookup_main_language_project__slug": project_slug,
                "translation_slug": translation_slug,
            },
        )

    def test_list(self):
        response = self.client.get(self.list_url)
        assert response.status_code == 200
        assert [p["slug"] for p in response.json()["results"]] == ["project-es"]

    def test_create(self):
        self.client.logout()
        response = self.client.post(self.list_url, {"project": self.new_project.slug})
        assert response.status_code == 401

        self.client.credentials(HTTP_AUTHORIZATION=f"Token {self.others_token.key}")
        response = self.client.post(self.list_url, {"project": self.new_project.slug})
        assert response.status_code == 403

        self.client.credentials(HTTP_AUTHORIZATION=f"Token {self.token.key}")
        response = self.client.post(self.list_url, {"project": self.new_project.slug})
        assert response.status_code == 201
        data = response.json()
        assert data["slug"] == "project-ja"
        assert data["translation_of"]["slug"] == "project"
        self.new_project.refresh_from_db()
        assert self.new_project.main_language_project == self.project
        assert set(self.project.translations.values_list("slug", flat=True)) == {
            "project-es",
            "project-ja",
        }

    def test_create_others_project_as_translation(self):
        self.others_project.language = "ja"
        self.others_project.save()
        self.client.credentials(HTTP_AUTHORIZATION=f"Token {self.token.key}")
        response = self.client.post(self.list_url, {"project": self.others_project.slug})
        assert response.status_code == 400
        assert "project" in response.json()
        self.others_project.refresh_from_db()
        assert self.others_project.main_language_project is None

    def test_create_on_others_project(self):
        url = reverse(
            "projects-translations-list",
            kwargs={"parent_lookup_main_language_project__slug": self.others_project.slug},
        )
        self.client.credentials(HTTP_AUTHORIZATION=f"Token {self.token.key}")
        response = self.client.post(url, {"project": self.new_project.slug})
        assert response.status_code == 403
        self.new_project.refresh_from_db()
        assert self.new_project.main_language_project is None

    def test_create_same_language(self):
        self.new_project.language = self.project.language
        self.new_project.save()
        self.client.credentials(HTTP_AUTHORIZATION=f"Token {self.token.key}")
        response = self.client.post(self.list_url, {"project": self.new_project.slug})
        assert response.status_code == 400
        assert response.json()["project"] == ["Both projects can not have the same language (English)."]

    def test_create_language_already_translated(self):
        self.new_project.language = "es"
        self.new_project.save()
        self.client.credentials(HTTP_AUTHORIZATION=f"Token {self.token.key}")
        response = self.client.post(self.list_url, {"project": self.new_project.slug})
        assert response.status_code == 400
        assert response.json()["project"] == ["This project already has a translation for Spanish."]

    def test_create_project_with_translations(self):
        get(
            Project,
            language="fr",
            main_language_project=self.new_project,
            users=[self.me],
        )
        self.client.credentials(HTTP_AUTHORIZATION=f"Token {self.token.key}")
        response = self.client.post(self.list_url, {"project": self.new_project.slug})
        assert response.status_code == 400
        assert response.json()["project"] == [
            "A project with existing translations can not be added as a project translation."
        ]

    def test_create_parent_is_a_translation(self):
        url = reverse(
            "projects-translations-list",
            kwargs={"parent_lookup_main_language_project__slug": self.translation.slug},
        )
        self.client.credentials(HTTP_AUTHORIZATION=f"Token {self.token.key}")
        response = self.client.post(url, {"project": self.new_project.slug})
        assert response.status_code == 400
        assert response.json()["project"] == ['Project "project-es" is already a translation']

    def test_create_versioning_scheme_without_translations(self):
        self.project.versioning_scheme = SINGLE_VERSION_WITHOUT_TRANSLATIONS
        self.project.save()
        self.client.credentials(HTTP_AUTHORIZATION=f"Token {self.token.key}")
        response = self.client.post(self.list_url, {"project": self.new_project.slug})
        assert response.status_code == 400
        assert response.json()["non_field_errors"] == [
            "This project is configured with a versioning scheme that doesn't support translations."
        ]

    def test_create_missing_project(self):
        self.client.credentials(HTTP_AUTHORIZATION=f"Token {self.token.key}")
        response = self.client.post(self.list_url, {})
        assert response.status_code == 400
        assert "project" in response.json()

    def test_delete(self):
        url = self._detail_url(self.project.slug, self.translation.slug)

        self.client.logout()
        response = self.client.delete(url)
        assert response.status_code == 401

        self.client.credentials(HTTP_AUTHORIZATION=f"Token {self.others_token.key}")
        response = self.client.delete(url)
        assert response.status_code == 403

        self.client.credentials(HTTP_AUTHORIZATION=f"Token {self.token.key}")
        response = self.client.delete(url)
        assert response.status_code == 204
        assert not self.project.translations.exists()
        # The translated project itself is kept.
        self.translation.refresh_from_db()
        assert self.translation.main_language_project is None

    def test_delete_private_translation_of_another_user(self):
        """Admins of the main project can unlink any of its translations, like in the dashboard."""
        self.others_project.main_language_project = self.project
        self.others_project.privacy_level = PRIVATE
        self.others_project.save()
        self.client.credentials(HTTP_AUTHORIZATION=f"Token {self.token.key}")
        response = self.client.delete(self._detail_url(self.project.slug, self.others_project.slug))
        assert response.status_code == 204
        self.others_project.refresh_from_db()
        assert self.others_project.main_language_project is None

    def test_delete_not_a_translation(self):
        self.client.credentials(HTTP_AUTHORIZATION=f"Token {self.token.key}")
        response = self.client.delete(self._detail_url(self.project.slug, self.new_project.slug))
        assert response.status_code == 404
        assert Project.objects.filter(slug=self.new_project.slug).exists()

    def test_delete_on_others_project(self):
        self.translation.main_language_project = self.others_project
        self.translation.save()
        self.client.credentials(HTTP_AUTHORIZATION=f"Token {self.token.key}")
        response = self.client.delete(
            self._detail_url(self.others_project.slug, self.translation.slug)
        )
        assert response.status_code == 403
        self.translation.refresh_from_db()
        assert self.translation.main_language_project == self.others_project

    def test_retrieve_not_allowed(self):
        self.client.credentials(HTTP_AUTHORIZATION=f"Token {self.token.key}")
        response = self.client.get(self._detail_url(self.project.slug, self.translation.slug))
        assert response.status_code == 405
