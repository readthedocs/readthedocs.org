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

    def test_update_environment_variable(self):
        variable = self.project.environmentvariable_set.create(name="TOKEN", value="old")
        url = reverse(
            "projects-environmentvariables-detail",
            kwargs={
                "parent_lookup_project__slug": self.project.slug,
                "environmentvariable_pk": variable.pk,
            },
        )

        response = self.client.patch(url, {"value": "new"})
        assert response.status_code == 204
        variable.refresh_from_db()
        assert variable.value == "new"
        assert variable.name == "TOKEN"

        response = self.client.patch(url, {"public": True})
        assert response.status_code == 204
        variable.refresh_from_db()
        assert variable.public
        assert variable.value == "new"

        self.client.credentials(HTTP_AUTHORIZATION=f"Token {self.others_token.key}")
        assert self.client.patch(url, {"value": "theirs"}).status_code in (403, 404)
        variable.refresh_from_db()
        assert variable.value == "new"

    def test_no_checkout_command_on_direct_upload_projects(self):
        self.project.is_direct_upload = True
        self.project.save()
        url = reverse("projects-detail", kwargs={"project_slug": self.project.slug})

        response = self.client.patch(url, {"git_checkout_command": ["true"]}, format="json")
        assert response.status_code == 400
        self.project.refresh_from_db()
        assert not self.project.git_checkout_command
