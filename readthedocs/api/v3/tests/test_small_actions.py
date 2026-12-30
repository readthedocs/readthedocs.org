from unittest import mock

from django.urls import reverse

from .mixins import APIEndpointMixin


class SmallActionsEndpointTests(APIEndpointMixin):
    def setUp(self):
        super().setUp()
        self.url = reverse(
            "projects-versions-delete-html",
            kwargs={
                "parent_lookup_project__slug": self.project.slug,
                "version_slug": self.version.slug,
            },
        )
        self.client.credentials(HTTP_AUTHORIZATION=f"Token {self.token.key}")

    @mock.patch("readthedocs.api.v3.views.clean_project_resources")
    def test_delete_html_of_an_inactive_version(self, clean_project_resources):
        self.version.active = False
        self.version.built = True
        self.version.save()

        response = self.client.post(self.url)
        assert response.status_code == 204
        self.version.refresh_from_db()
        assert not self.version.built
        clean_project_resources.assert_called_once_with(self.project, self.version)

    @mock.patch("readthedocs.api.v3.views.clean_project_resources")
    def test_delete_html_of_an_active_version(self, clean_project_resources):
        self.version.built = True
        self.version.save()

        response = self.client.post(self.url)
        assert response.status_code == 400
        self.version.refresh_from_db()
        assert self.version.built
        clean_project_resources.assert_not_called()

    @mock.patch("readthedocs.api.v3.views.clean_project_resources")
    def test_delete_html_only_project_admins(self, clean_project_resources):
        self.version.active = False
        self.version.save()

        self.client.logout()
        assert self.client.post(self.url).status_code == 401
        self.client.credentials(HTTP_AUTHORIZATION=f"Token {self.others_token.key}")
        assert self.client.post(self.url).status_code == 403
        clean_project_resources.assert_not_called()

    def test_opt_out_of_advertising(self):
        assert self.project.allow_promos
        url = reverse("projects-detail", kwargs={"project_slug": self.project.slug})
        response = self.client.patch(url, {"allow_promos": False})
        assert response.status_code == 204
        self.project.refresh_from_db()
        assert not self.project.allow_promos
