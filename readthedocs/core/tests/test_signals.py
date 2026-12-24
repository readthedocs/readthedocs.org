import pytest
from allauth.account.models import EmailAddress
from django.contrib.auth.models import User
from django_dynamic_fixture import get

from readthedocs.builds.models import Version
from readthedocs.organizations.models import Organization, Team, TeamMember
from readthedocs.projects.models import EmailHook, Project


@pytest.mark.django_db
class TestProjectOrganizationSignal:
    def test_delete_user_deletes_projects(self):
        """When deleting a user, delete projects where it's the only owner."""
        user = get(User)
        another_user = get(User)
        project_one = get(Project, slug="one", users=[user])
        project_two = get(Project, slug="two", users=[user])
        project_three = get(Project, slug="three", users=[another_user])
        project_four = get(Project, slug="four", users=[user, another_user])

        project_five = get(
            Project,
            slug="five",
            users=[],
        )
        assert Project.objects.all().count() == 5
        assert Version.objects.all().count() == 5

        user.delete()
        assert {project_three, project_four, project_five} == set(Project.objects.all())
        assert Version.objects.all().count() == 3

    def test_delete_user_deletes_organizations(self):
        """When deleting a user, delete organizations where it's the only owner."""
        user = get(User)
        member = get(User)
        another_user = get(User)
        project_one = get(Project, slug="one")
        project_two = get(Project, slug="two")
        project_three = get(Project, slug="three")
        org_one = get(Organization, slug="one", owners=[user], projects=[project_one])
        org_two = get(
            Organization,
            slug="two",
            owners=[user, another_user],
            projects=[project_two],
        )
        org_three = get(
            Organization, slug="three", owners=[another_user], projects=[project_three]
        )

        team_one = get(
            Team, organization=org_one, members=[member, user], projects=[project_one]
        )
        team_two = get(
            Team,
            organization=org_three,
            members=[another_user],
            projects=[project_three],
        )

        assert Organization.objects.all().count() == 3
        assert Project.objects.all().count() == 3
        assert Version.objects.all().count() == 3
        assert Team.objects.all().count() == 2
        assert TeamMember.objects.all().count() == 3
        assert User.objects.all().count() == 3

        user.delete()

        assert {org_two, org_three} == set(Organization.objects.all())
        assert {project_two, project_three} == set(Project.objects.all())
        assert Version.objects.all().count() == 2
        assert {team_two} == set(Team.objects.all())
        assert TeamMember.objects.all().count() == 1
        assert User.objects.all().count() == 2
    def test_delete_user_deletes_email_hooks(self):
        """When deleting a user, delete build email notifications for their verified emails."""
        user = get(User, email="alice@example.com")
        another_user = get(User, email="bob@example.com")
        get(
            EmailAddress,
            user=user,
            email="alice@example.com",
            verified=True,
            primary=True,
        )
        get(
            EmailAddress,
            user=user,
            email="alice-alt@example.com",
            verified=True,
            primary=False,
        )
        get(
            EmailAddress,
            user=user,
            email="unverified@example.com",
            verified=False,
            primary=False,
        )

        shared_project = get(Project, slug="shared", users=[user, another_user])
        other_project = get(Project, slug="other", users=[another_user])

        get(EmailHook, project=shared_project, email="alice@example.com")
        get(EmailHook, project=other_project, email="Alice-Alt@Example.com")
        kept_other_user = get(
            EmailHook, project=shared_project, email="bob@example.com"
        )
        kept_unverified = get(
            EmailHook, project=other_project, email="unverified@example.com"
        )

        user.delete()

        assert set(EmailHook.objects.all()) == {kept_other_user, kept_unverified}

    def test_delete_user_without_email_address_deletes_primary_email_hook(self):
        """Users without EmailAddress rows still have hooks for user.email removed."""
        user = get(User, email="legacy@example.com")
        another_user = get(User, email="bob@example.com")
        project = get(Project, slug="shared", users=[user, another_user])

        get(EmailHook, project=project, email="legacy@example.com")
        kept = get(EmailHook, project=project, email="bob@example.com")

        user.delete()

        assert set(EmailHook.objects.all()) == {kept}

    def test_delete_user_unverified_primary_email_keeps_email_hook(self):
        """An unverified primary email must not remove existing EmailHooks."""
        user = get(User, email="unverified@example.com")
        get(
            EmailAddress,
            user=user,
            email="unverified@example.com",
            verified=False,
            primary=True,
        )
        another_user = get(User, email="owner@example.com")
        project = get(Project, slug="other", users=[another_user])

        kept = get(EmailHook, project=project, email="unverified@example.com")

        user.delete()

        assert set(EmailHook.objects.all()) == {kept}

    def test_delete_user_empty_email_keeps_email_hooks(self):
        """A user with an empty email does not remove any EmailHooks."""
        user = get(User, email="")
        another_user = get(User, email="bob@example.com")
        project = get(Project, slug="other", users=[another_user])

        kept = get(EmailHook, project=project, email="bob@example.com")

        user.delete()

        assert set(EmailHook.objects.all()) == {kept}
