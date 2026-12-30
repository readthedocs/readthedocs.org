import django_dynamic_fixture as fixture
from django.contrib.auth.models import User
from django.test import override_settings
from django.urls import reverse

from readthedocs.invitations.models import Invitation

from .mixins import APIEndpointMixin


@override_settings(RTD_ALLOW_ORGANIZATIONS=False)
class ProjectAccessEndpointTests(APIEndpointMixin):
    def setUp(self):
        super().setUp()
        self.maintainer = fixture.get(User, username="maintainer")
        self.project.users.add(self.maintainer)
        self.client.force_login(self.me)

    def _url(self, name, **kwargs):
        kwargs["parent_lookup_project__slug"] = self.project.slug
        return reverse(name, kwargs=kwargs)

    def _maintainers_url(self, username=None):
        if username:
            return self._url("projects-maintainers-detail", maintainer_username=username)
        return self._url("projects-maintainers-list")

    def _invitations_url(self, pk=None):
        if pk:
            return self._url("projects-invitations-detail", invitation_pk=pk)
        return self._url("projects-invitations-list")

    def test_only_project_admins_have_access(self):
        urls = [
            self._maintainers_url(),
            self._maintainers_url("maintainer"),
            self._invitations_url(),
        ]
        for url in urls:
            for method in ["get", "post", "delete"]:
                self.client.logout()
                assert getattr(self.client, method)(url).status_code == 401
                self.client.force_login(self.other)
                assert getattr(self.client, method)(url).status_code == 403
        assert self.project.users.count() == 2

    def test_tokens_cant_change_who_has_access(self):
        invitation = fixture.get(Invitation, object=self.project, to_user=self.other)
        self.client.logout()
        self.client.credentials(HTTP_AUTHORIZATION=f"Token {self.token.key}")
        assert self.client.get(self._maintainers_url()).status_code == 200
        assert self.client.get(self._invitations_url()).status_code == 200

        requests = [
            ("post", self._maintainers_url(), {"username_or_email": self.other.username}),
            ("delete", self._maintainers_url("maintainer"), {}),
            ("delete", self._invitations_url(invitation.pk), {}),
        ]
        for method, url, data in requests:
            response = getattr(self.client, method)(url, data)
            assert response.status_code == 403
            assert "API tokens" in response.json()["detail"]
        assert self.project.users.count() == 2
        assert Invitation.objects.count() == 1

    @override_settings(RTD_ALLOW_ORGANIZATIONS=True)
    def test_not_available_with_organizations(self):
        assert self.client.get(self._maintainers_url()).status_code == 404
        assert self.client.get(self._invitations_url()).status_code == 404

    def test_maintainers_list(self):
        response = self.client.get(self._maintainers_url())
        assert response.status_code == 200
        usernames = {result["username"] for result in response.json()["results"]}
        assert usernames == {self.me.username, "maintainer"}

    def test_maintainer_add_sends_an_invitation(self):
        response = self.client.post(
            self._maintainers_url(),
            {"username_or_email": self.other.username},
        )
        assert response.status_code == 201
        assert response.json() == {"invited": True}
        assert self.project.users.count() == 2

        response = self.client.get(self._invitations_url())
        results = response.json()["results"]
        assert [(r["to"], r["type"]) for r in results] == [(self.other.username, "project")]

        response = self.client.delete(self._invitations_url(results[0]["id"]))
        assert response.status_code == 204
        assert not Invitation.objects.exists()

    def test_maintainer_add_errors(self):
        for value, error in [
            ("maintainer", "User maintainer is already a maintainer"),
            ("nobody", "User nobody does not exist"),
        ]:
            response = self.client.post(self._maintainers_url(), {"username_or_email": value})
            assert response.status_code == 400
            assert response.json() == {"username_or_email": [error]}

    def test_invitation_from_another_project(self):
        invitation = fixture.get(Invitation, object=self.others_project, to_user=self.maintainer)
        assert self.client.delete(self._invitations_url(invitation.pk)).status_code == 404
        assert Invitation.objects.count() == 1

    def test_maintainer_delete(self):
        response = self.client.delete(self._maintainers_url("maintainer"))
        assert response.status_code == 204
        assert list(self.project.users.all()) == [self.me]

    def test_last_maintainer_cant_be_deleted(self):
        self.project.users.remove(self.maintainer)
        response = self.client.delete(self._maintainers_url(self.me.username))
        assert response.status_code == 400
        assert list(self.project.users.all()) == [self.me]
