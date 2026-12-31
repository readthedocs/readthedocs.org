import django_dynamic_fixture as fixture
from django.contrib.auth.models import User
from django.core import mail
from django.test import override_settings
from django.urls import reverse

from readthedocs.invitations.models import Invitation
from readthedocs.organizations.models import Organization
from readthedocs.organizations.models import Team
from readthedocs.projects.models import Project

from .mixins import APIEndpointMixin


@override_settings(RTD_ALLOW_ORGANIZATIONS=True)
class OrganizationAccessEndpointTests(APIEndpointMixin):
    def setUp(self):
        super().setUp()
        self.organization.owners.add(self.me)
        self.team = fixture.get(
            Team,
            organization=self.organization,
            name="Docs",
            slug="docs",
            access="readonly",
        )
        self.member = fixture.get(User, username="member")
        self.organization.add_member(self.member, self.team)
        self.client.force_login(self.me)

    def _url(self, name, **kwargs):
        kwargs["parent_lookup_organization__slug"] = self.organization.slug
        return reverse(name, kwargs=kwargs)

    def _teams_url(self, team=None):
        kwargs = {"parent_lookup_organization__slug": self.organization.slug}
        if team:
            kwargs["team_slug"] = team
            return reverse("organizations-teams-detail", kwargs=kwargs)
        return reverse("organizations-teams-list", kwargs=kwargs)

    def _members_url(self, username=None, team="docs"):
        kwargs = {
            "parent_lookup_organization__slug": self.organization.slug,
            "parent_lookup_team__slug": team,
        }
        if username:
            kwargs["member_username"] = username
            return reverse("organizations-teams-members-detail", kwargs=kwargs)
        return reverse("organizations-teams-members-list", kwargs=kwargs)

    def _owners_url(self, username=None):
        kwargs = {"parent_lookup_organization__slug": self.organization.slug}
        if username:
            kwargs["owner_username"] = username
            return reverse("organizations-owners-detail", kwargs=kwargs)
        return reverse("organizations-owners-list", kwargs=kwargs)

    def test_only_owners_have_access(self):
        urls = [
            self._teams_url(),
            self._teams_url("docs"),
            self._members_url(),
            self._members_url("member"),
            self._owners_url(),
            self._owners_url(self.me.username),
        ]
        for url in urls:
            for method in ["get", "post", "patch", "delete"]:
                self.client.logout()
                assert getattr(self.client, method)(url).status_code == 401

                for user in [self.other, self.member]:
                    self.client.force_login(user)
                    assert getattr(self.client, method)(url).status_code == 403

        assert self.team.members.count() == 1
        assert self.organization.owners.count() == 1

    def test_tokens_cant_change_who_has_access(self):
        self.client.logout()
        self.client.credentials(HTTP_AUTHORIZATION=f"Token {self.token.key}")
        assert self.client.get(self._teams_url()).status_code == 200
        assert self.client.get(self._members_url()).status_code == 200
        assert self.client.get(self._owners_url()).status_code == 200

        self.organization.owners.add(self.member)
        invitation = fixture.get(
            Invitation, object=self.team, to_user=None, to_email="new@example.com"
        )
        requests = [
            ("post", self._teams_url(), {"name": "Writers", "access": "admin"}),
            ("patch", self._teams_url("docs"), {"access": "admin"}),
            ("delete", self._teams_url("docs"), {}),
            ("post", self._members_url(), {"username_or_email": self.other.username}),
            ("delete", self._members_url("member"), {}),
            ("post", self._owners_url(), {"username_or_email": self.other.username}),
            ("delete", self._owners_url("member"), {}),
            (
                "delete",
                self._url("organizations-invitations-detail", invitation_pk=invitation.pk),
                {},
            ),
        ]
        for method, url, data in requests:
            response = getattr(self.client, method)(url, data)
            assert response.status_code == 403
            assert "API tokens" in response.json()["detail"]

        self.team.refresh_from_db()
        assert self.team.access == "readonly"
        assert self.organization.teams.count() == 1
        assert self.team.members.count() == 1
        assert self.organization.owners.count() == 2
        assert Invitation.objects.count() == 1

    def test_invitations(self):
        self.client.post(self._members_url(), {"username_or_email": "new@example.com"})
        self.client.post(self._owners_url(), {"username_or_email": "member"})
        # An invitation of another organization.
        fixture.get(Invitation, object=fixture.get(Organization), to_user=self.other)

        response = self.client.get(self._url("organizations-invitations-list"))
        assert response.status_code == 200
        results = response.json()["results"]
        assert [(r["to"], r["type"], r["name"]) for r in results] == [
            ("new@example.com", "team", "organization docs"),
            ("member", "organization", self.organization.name),
        ]

        url = self._url("organizations-invitations-detail", invitation_pk=results[0]["id"])
        assert self.client.delete(url).status_code == 204
        assert not Invitation.objects.for_object(self.team).exists()

        theirs = Invitation.objects.get(to_user=self.other)
        url = self._url("organizations-invitations-detail", invitation_pk=theirs.pk)
        assert self.client.delete(url).status_code == 404

    def test_team_detail(self):
        self.team.projects.add(self.project)
        response = self.client.get(self._teams_url("docs"))
        assert response.status_code == 200
        data = response.json()
        assert data["name"] == "Docs"
        assert data["slug"] == "docs"
        assert data["access"] == "readonly"
        assert data["projects"] == [self.project.slug]

    def test_team_create(self):
        response = self.client.post(
            self._teams_url(),
            {"name": "Writers", "access": "admin", "projects": [self.project.slug]},
        )
        assert response.status_code == 201
        assert response.json()["slug"] == "writers"
        team = self.organization.teams.get(slug="writers")
        assert team.access == "admin"
        assert list(team.projects.all()) == [self.project]

    def test_team_create_duplicated_name(self):
        response = self.client.post(self._teams_url(), {"name": "Docs", "access": "admin"})
        assert response.status_code == 400
        assert response.json() == {"non_field_errors": ["Team already exists"]}

    def test_team_create_project_from_another_organization(self):
        response = self.client.post(
            self._teams_url(),
            {"name": "Writers", "access": "admin", "projects": [self.others_project.slug]},
        )
        assert response.status_code == 400
        error = response.json()

        response = self.client.post(
            self._teams_url(),
            {"name": "Writers", "access": "admin", "projects": ["not-a-project"]},
        )
        assert response.status_code == 400
        assert response.json() == error
        assert error == {"projects": ["Project does not belong to the organization."]}
        assert not self.organization.teams.filter(slug="writers").exists()

    def test_team_update(self):
        other = fixture.get(Project, slug="other")
        self.organization.projects.add(other)
        self.team.projects.add(self.project)

        response = self.client.patch(self._teams_url("docs"), {"access": "admin"})
        assert response.status_code == 204
        self.team.refresh_from_db()
        assert self.team.access == "admin"
        assert self.team.name == "Docs"
        assert list(self.team.projects.all()) == [self.project]

        response = self.client.patch(self._teams_url("docs"), {"projects": ["other"]})
        assert response.status_code == 204
        assert list(self.team.projects.all()) == [other]

    def test_team_delete(self):
        response = self.client.delete(self._teams_url("docs"))
        assert response.status_code == 204
        assert not self.organization.teams.exists()

    def test_team_from_another_organization(self):
        others_organization = fixture.get(Organization, owners=[self.other])
        fixture.get(Team, organization=others_organization, name="theirs")
        for method in ["get", "patch", "delete"]:
            assert getattr(self.client, method)(self._teams_url("theirs")).status_code == 404
        assert self.client.get(self._members_url(team="theirs")).status_code == 404

    def test_team_members_list(self):
        response = self.client.get(self._members_url())
        assert response.status_code == 200
        assert response.json()["results"] == [{"username": "member"}]

    def test_team_member_add_organization_member(self):
        admins = fixture.get(Team, organization=self.organization, name="admins")
        response = self.client.post(
            self._members_url(team="admins"),
            {"username_or_email": "member"},
        )
        assert response.status_code == 201
        assert response.json() == {"invited": False}
        assert admins.members.filter(username="member").exists()

    def test_team_member_add_invites_users_outside_the_organization(self):
        for value in [self.other.username, "new@example.com"]:
            response = self.client.post(self._members_url(), {"username_or_email": value})
            assert response.status_code == 201
            assert response.json() == {"invited": True}
        assert self.team.members.count() == 1
        assert Invitation.objects.for_object(self.team).count() == 2
        assert len(mail.outbox) == 2

    def test_team_member_add_errors(self):
        for value, error in [
            ("member", "User is already a team member"),
            ("nobody", "User nobody does not exist"),
        ]:
            response = self.client.post(self._members_url(), {"username_or_email": value})
            assert response.status_code == 400
            assert response.json() == {"username_or_email": [error]}

    def test_team_member_delete(self):
        response = self.client.delete(self._members_url("member"))
        assert response.status_code == 204
        assert not self.team.members.exists()

    def test_owners_list(self):
        response = self.client.get(self._owners_url())
        assert response.status_code == 200
        assert response.json()["results"] == [{"username": self.me.username}]

    def test_owner_add_sends_an_invitation(self):
        response = self.client.post(self._owners_url(), {"username_or_email": "member"})
        assert response.status_code == 201
        assert response.json() == {"invited": True}
        assert self.organization.owners.count() == 1
        assert Invitation.objects.for_object(self.organization).count() == 1

    def test_owner_add_errors(self):
        for value, error in [
            (self.me.username, f"User {self.me.username} is already an owner"),
            ("nobody", "User nobody does not exist"),
        ]:
            response = self.client.post(self._owners_url(), {"username_or_email": value})
            assert response.status_code == 400
            assert response.json() == {"username_or_email": [error]}

    def test_owner_delete(self):
        self.organization.owners.add(self.member)
        response = self.client.delete(self._owners_url("member"))
        assert response.status_code == 204
        assert list(self.organization.owners.all()) == [self.me]

    def test_last_owner_cant_be_deleted(self):
        response = self.client.delete(self._owners_url(self.me.username))
        assert response.status_code == 400
        assert list(self.organization.owners.all()) == [self.me]
