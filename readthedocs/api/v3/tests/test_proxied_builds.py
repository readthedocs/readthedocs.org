import django_dynamic_fixture as fixture
import pytest
from django.test import override_settings
from django.urls import reverse

from readthedocs.builds.constants import EXTERNAL
from readthedocs.builds.models import Build
from readthedocs.builds.models import Version
from readthedocs.projects.constants import PRIVATE
from readthedocs.projects.constants import PUBLIC
from readthedocs.proxito.cache import CDN_CACHE_CONTROL_HEADER

from .mixins import APIEndpointMixin


@pytest.mark.proxito
@override_settings(PUBLIC_DOMAIN="readthedocs.io", RTD_ALLOW_ORGANIZATIONS=False)
class ProxiedBuildsEndpointTests(APIEndpointMixin):
    host = "project.readthedocs.io"

    def get(self, version_slug="v1.0", **kwargs):
        url = reverse(
            "proxied_projects_versions_builds_api_v3",
            kwargs={
                "parent_lookup_project__slug": self.project.slug,
                "parent_lookup_version__slug": version_slug,
            },
        )
        return self.client.get(url, HTTP_HOST=self.host, **kwargs)

    def test_url_matches_the_api(self):
        kwargs = {
            "parent_lookup_project__slug": "project",
            "parent_lookup_version__slug": "v1.0",
        }
        url = reverse("proxied_projects_versions_builds_api_v3", kwargs=kwargs)
        assert url == "/_/api/v3/projects/project/versions/v1.0/builds/"

    def test_lists_builds_of_a_public_version(self):
        response = self.get()
        assert response.status_code == 200
        (build,) = response.json()["results"]
        assert build["id"] == self.build.pk
        assert build["state"] == {"code": "finished", "name": "Finished"}
        assert build["success"] is True
        assert build["urls"]["build"] == "https://readthedocs.org/projects/project/builds/1/"
        # Same shape as ``builds.current`` in the addons API response.
        assert "_links" not in build
        assert "config" not in build
        assert response[CDN_CACHE_CONTROL_HEADER] == "public, max-age=15"

    def test_lists_only_the_builds_of_the_version(self):
        other_version = fixture.get(
            Version,
            slug="v2.0",
            project=self.project,
            active=True,
            privacy_level=PUBLIC,
        )
        other_build = fixture.get(Build, version=other_version, project=self.project)

        response = self.get(version_slug="v2.0")
        assert [build["id"] for build in response.json()["results"]] == [other_build.pk]

    def test_fields_trims_the_response(self):
        response = self.get(data={"fields": "id,state,success", "limit": 1})
        assert response.json()["results"] == [
            {
                "id": self.build.pk,
                "state": {"code": "finished", "name": "Finished"},
                "success": True,
            }
        ]

    def test_reports_a_running_build_of_a_pull_request_version(self):
        external_version = fixture.get(
            Version,
            slug="42",
            project=self.project,
            active=True,
            type=EXTERNAL,
        )
        fixture.get(
            Build,
            version=external_version,
            project=self.project,
            state="building",
            success=True,
        )

        response = self.get(version_slug="42", data={"fields": "state"})
        assert response.status_code == 200
        assert response.json()["results"] == [{"state": {"code": "building", "name": "Building"}}]
        assert response[CDN_CACHE_CONTROL_HEADER] == "public, max-age=15"

    def test_private_version_lists_nothing_and_is_not_cached(self):
        self.version.privacy_level = PRIVATE
        self.version.save()

        # The proxied API doesn't log users in on .org.
        self.client.force_login(self.me)
        response = self.get()
        assert response.status_code == 200
        assert response.json()["results"] == []
        assert response[CDN_CACHE_CONTROL_HEADER] == "private"

    def test_private_project_is_not_cached(self):
        self.project.privacy_level = PRIVATE
        self.project.save()

        response = self.get()
        assert response.json()["results"] == []
        assert response[CDN_CACHE_CONTROL_HEADER] == "private"

    def test_unknown_version(self):
        response = self.get(version_slug="nope")
        assert response.status_code == 404

    def test_builds_can_not_be_triggered(self):
        url = reverse(
            "proxied_projects_versions_builds_api_v3",
            kwargs={
                "parent_lookup_project__slug": self.project.slug,
                "parent_lookup_version__slug": self.version.slug,
            },
        )
        builds = Build.objects.count()
        self.client.force_login(self.me)
        response = self.client.post(url, headers={"host": self.host})
        assert response.status_code == 403
        assert Build.objects.count() == builds
