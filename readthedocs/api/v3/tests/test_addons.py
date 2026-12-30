import django_dynamic_fixture as fixture
from django.test import override_settings
from django.urls import reverse

from readthedocs.builds.constants import EXTERNAL
from readthedocs.builds.models import Version
from readthedocs.projects.constants import ADDONS_FLYOUT_SORTING_CUSTOM_PATTERN
from readthedocs.projects.models import AddonsConfig

from .mixins import APIEndpointMixin


class AddonsEndpointTests(APIEndpointMixin):
    def setUp(self):
        super().setUp()
        AddonsConfig.objects.get_or_create(project=self.project)
        AddonsConfig.objects.get_or_create(project=self.others_project)
        AddonsConfig.objects.filter(project=self.project).update(
            created=self.created,
            modified=self.modified,
        )
        self.url = reverse("projects-addons", kwargs={"project_slug": self.project.slug})
        self.others_url = reverse(
            "projects-addons", kwargs={"project_slug": self.others_project.slug}
        )

    def test_addons_detail(self):
        self.client.credentials(HTTP_AUTHORIZATION=f"Token {self.token.key}")
        response = self.client.get(self.url)
        assert response.status_code == 200
        assert response.json() == self._get_response_dict("projects-addons")

    def test_addons_detail_creates_missing_config(self):
        AddonsConfig.objects.filter(project=self.project).delete()

        self.client.credentials(HTTP_AUTHORIZATION=f"Token {self.token.key}")
        response = self.client.get(self.url)
        assert response.status_code == 200
        assert response.json()["project"] == self.project.slug
        assert AddonsConfig.objects.filter(project=self.project).exists()

    def test_addons_anonymous_user(self):
        self.client.logout()
        assert self.client.get(self.url).status_code == 401
        assert self.client.patch(self.url, {"flyout_enabled": False}).status_code == 401

    def test_addons_others_project(self):
        self.client.credentials(HTTP_AUTHORIZATION=f"Token {self.token.key}")
        assert self.client.get(self.others_url).status_code == 403
        response = self.client.patch(self.others_url, {"flyout_enabled": False})
        assert response.status_code == 403
        assert AddonsConfig.objects.get(project=self.others_project).flyout_enabled

    def test_addons_partial_update(self):
        self.client.credentials(HTTP_AUTHORIZATION=f"Token {self.token.key}")
        data = {
            "flyout_enabled": False,
            "flyout_sorting": ADDONS_FLYOUT_SORTING_CUSTOM_PATTERN,
            "flyout_sorting_custom_pattern": "YYYY.0M",
            "options_base_version": self.version.slug,
            "filetreediff_ignored_files": [" /changelog.html ", "", "tags/*"],
            "customscript_enabled": True,
            "customscript_src": "https://example.com/script.js",
        }
        response = self.client.patch(self.url, data, format="json")
        assert response.status_code == 204

        addons = AddonsConfig.objects.get(project=self.project)
        assert not addons.flyout_enabled
        assert addons.flyout_sorting == ADDONS_FLYOUT_SORTING_CUSTOM_PATTERN
        assert addons.flyout_sorting_custom_pattern == "YYYY.0M"
        assert addons.options_base_version == self.version
        assert addons.filetreediff_ignored_files == ["changelog.html", "tags/*"]
        assert addons.customscript_enabled
        assert addons.customscript_src == "https://example.com/script.js"
        # Fields not included in the request are untouched.
        assert addons.search_enabled
        # The class name differs on Business, which overrides the viewset.
        assert addons.history.latest().history_change_reason.startswith(
            "origin=api-v3 class="
        )

    def test_addons_update(self):
        self.client.credentials(HTTP_AUTHORIZATION=f"Token {self.token.key}")
        data = self.client.get(self.url).json()
        data["search_enabled"] = False
        data["options_base_version"] = None
        response = self.client.put(self.url, data, format="json")
        assert response.status_code == 204

        addons = AddonsConfig.objects.get(project=self.project)
        assert not addons.search_enabled

    def test_addons_custom_pattern_required(self):
        self.client.credentials(HTTP_AUTHORIZATION=f"Token {self.token.key}")
        response = self.client.patch(
            self.url,
            {"flyout_sorting": ADDONS_FLYOUT_SORTING_CUSTOM_PATTERN},
            format="json",
        )
        assert response.status_code == 400
        assert "flyout_sorting_custom_pattern" in response.json()

        addons = AddonsConfig.objects.get(project=self.project)
        assert addons.flyout_sorting != ADDONS_FLYOUT_SORTING_CUSTOM_PATTERN

    def test_addons_invalid_choice(self):
        self.client.credentials(HTTP_AUTHORIZATION=f"Token {self.token.key}")
        response = self.client.patch(self.url, {"flyout_position": "middle"}, format="json")
        assert response.status_code == 400
        assert "flyout_position" in response.json()

    def test_addons_base_version_from_other_project(self):
        fixture.get(Version, slug="others-only", project=self.others_project)
        self.client.credentials(HTTP_AUTHORIZATION=f"Token {self.token.key}")
        response = self.client.patch(
            self.url,
            {"options_base_version": "others-only"},
            format="json",
        )
        assert response.status_code == 400
        assert "options_base_version" in response.json()

    def test_addons_base_version_external(self):
        fixture.get(Version, slug="123", project=self.project, type=EXTERNAL)
        self.client.credentials(HTTP_AUTHORIZATION=f"Token {self.token.key}")
        response = self.client.patch(self.url, {"options_base_version": "123"}, format="json")
        assert response.status_code == 400
        assert "options_base_version" in response.json()

    def test_addons_enabled_read_only(self):
        self.client.credentials(HTTP_AUTHORIZATION=f"Token {self.token.key}")
        response = self.client.patch(self.url, {"enabled": False}, format="json")
        assert response.status_code == 204
        assert AddonsConfig.objects.get(project=self.project).enabled

    @override_settings(RTD_ALLOW_ORGANIZATIONS=True)
    def test_addons_enabled_with_organizations(self):
        self.client.credentials(HTTP_AUTHORIZATION=f"Token {self.token.key}")
        response = self.client.patch(self.url, {"enabled": False}, format="json")
        assert response.status_code == 204
        assert not AddonsConfig.objects.get(project=self.project).enabled
