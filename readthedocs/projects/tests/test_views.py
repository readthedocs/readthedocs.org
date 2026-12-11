import csv
from unittest import mock

from allauth.account.models import EmailAddress
from django.contrib.auth.models import User
from django.contrib.messages import get_messages
from django.http import HttpResponse
from django.test import TestCase, override_settings
from django.urls import reverse
from django_dynamic_fixture import get

from readthedocs.analytics.models import PageView
from readthedocs.builds.models import Build
from readthedocs.integrations.models import Integration
from readthedocs.invitations.models import Invitation
from readthedocs.oauth.constants import GITHUB_APP
from readthedocs.oauth.models import GitHubAppInstallation, RemoteRepository
from readthedocs.organizations.models import Organization
from readthedocs.projects.constants import (
    DOWNLOADABLE_MEDIA_TYPES,
    MEDIA_TYPE_HTMLZIP,
    PUBLIC,
)
from readthedocs.projects.models import Project
from readthedocs.projects.views.private import ProjectSettingsOverview


@override_settings(RTD_ALLOW_ORGANIZATIONS=False)
class TestExternalBuildOption(TestCase):
    def setUp(self):
        self.user = get(User)
        self.project = get(Project, users=[self.user])
        self.integration = get(
            Integration,
            integration_type=Integration.GITHUB_WEBHOOK,
            project=self.project,
        )
        self.url = reverse("projects_edit", args=[self.project.slug])
        self.client.force_login(self.user)

    def test_unsuported_integration(self):
        self.integration.delete()
        resp = self.client.get(self.url)
        field = resp.context["form"].fields["external_builds_enabled"]
        self.assertTrue(field.disabled)
        self.assertTrue(
            field.help_text.startswith(
                "To build from pull requests you need a GitHub or GitLab"
            )
        )

        get(
            Integration,
            project=self.project,
            integration_type=Integration.BITBUCKET_WEBHOOK,
        )
        resp = self.client.get(self.url)
        field = resp.context["form"].fields["external_builds_enabled"]
        self.assertTrue(field.disabled)
        self.assertTrue(
            field.help_text.startswith(
                "To build from pull requests you need a GitHub or GitLab"
            )
        )

    def test_github_integration(self):
        self.integration.provider_data = {}
        self.integration.save()

        resp = self.client.get(self.url)
        field = resp.context["form"].fields["external_builds_enabled"]
        self.assertFalse(field.disabled)
        self.assertTrue(field.help_text.startswith("More information in"))

        self.integration.provider_data = {"events": ["pull_request"]}
        self.integration.save()
        resp = self.client.get(self.url)
        field = resp.context["form"].fields["external_builds_enabled"]
        self.assertFalse(field.disabled)
        self.assertTrue(field.help_text.startswith("More information in"))

        self.integration.provider_data = {"events": []}
        self.integration.save()
        resp = self.client.get(self.url)
        field = resp.context["form"].fields["external_builds_enabled"]
        self.assertTrue(field.disabled)
        self.assertTrue(
            field.help_text.startswith(
                "To build from pull requests your repository's webhook needs to send pull request events."
            )
        )

    def test_github_app_integration(self):
        Integration.objects.all().delete()
        github_app_installation = get(
            GitHubAppInstallation,
        )
        remote_repository = get(
            RemoteRepository,
            vcs_provider=GITHUB_APP,
            github_app_installation=github_app_installation,
        )
        self.project.remote_repository = remote_repository
        self.project.save()

        resp = self.client.get(self.url)
        field = resp.context["form"].fields["external_builds_enabled"]
        assert not field.disabled
        assert field.help_text.startswith("More information in")

    def test_gitlab_integration(self):
        self.integration.integration_type = Integration.GITLAB_WEBHOOK
        self.integration.provider_data = {}
        self.integration.save()

        resp = self.client.get(self.url)
        field = resp.context["form"].fields["external_builds_enabled"]
        self.assertFalse(field.disabled)
        self.assertTrue(field.help_text.startswith("More information in"))

        self.integration.provider_data = {"merge_requests_events": True}
        self.integration.save()
        resp = self.client.get(self.url)
        field = resp.context["form"].fields["external_builds_enabled"]
        self.assertFalse(field.disabled)
        self.assertTrue(field.help_text.startswith("More information in"))

        self.integration.provider_data = {"merge_requests_events": False}
        self.integration.save()
        resp = self.client.get(self.url)
        field = resp.context["form"].fields["external_builds_enabled"]
        self.assertTrue(field.disabled)
        self.assertTrue(
            field.help_text.startswith(
                "To build from pull requests your repository's webhook needs to send pull request events."
            )
        )

    @override_settings(ALLOW_PRIVATE_REPOS=True)
    def test_privacy_level_pr_previews_match_remote_repository_if_public(self):
        remote_repository = get(RemoteRepository, private=False)
        self.project.remote_repository = remote_repository
        self.project.save()

        resp = self.client.get(self.url)
        field = resp.context["form"].fields["external_builds_privacy_level"]
        self.assertTrue(field.disabled)
        self.assertIn("We have detected that this project is public", field.help_text)
        self.assertEqual(self.project.external_builds_privacy_level, PUBLIC)

        remote_repository.private = True
        remote_repository.save()
        self.project.save()

        resp = self.client.get(self.url)
        field = resp.context["form"].fields["external_builds_privacy_level"]
        self.assertFalse(field.disabled)
        self.assertEqual(self.project.external_builds_privacy_level, PUBLIC)


@override_settings(RTD_ALLOW_ORGANIZATIONS=True)
class TestExternalBuildOptionWithOrganizations(TestExternalBuildOption):
    def setUp(self):
        super().setUp()
        self.organization = get(
            Organization,
            projects=[self.project],
            owners=[self.user],
        )


@override_settings(RTD_ALLOW_ORGANIZATIONS=False)
class TestProjectUsersViews(TestCase):
    def setUp(self):
        self.user = get(User)
        get(EmailAddress, email=self.user.email, user=self.user, verified=True)
        self.project = get(Project, users=[self.user])
        self.another_user = get(User)
        get(
            EmailAddress,
            email=self.another_user.email,
            user=self.another_user,
            verified=True,
        )

    def test_invite_by_username(self):
        url = reverse("projects_users_create", args=[self.project.slug])
        self.client.force_login(self.user)
        resp = self.client.post(
            url,
            data={
                "username_or_email": self.another_user.username,
            },
        )
        self.assertEqual(resp.status_code, 302)
        self.assertNotIn(self.another_user, self.project.users.all())

        invitation = Invitation.objects.for_object(self.project).get()
        self.assertFalse(invitation.expired)
        self.assertEqual(invitation.object, self.project)
        self.assertEqual(invitation.from_user, self.user)
        self.assertEqual(invitation.to_user, self.another_user)
        self.assertEqual(invitation.to_email, None)

    def test_invite_by_email(self):
        url = reverse("projects_users_create", args=[self.project.slug])
        self.client.force_login(self.user)
        resp = self.client.post(
            url,
            data={
                "username_or_email": self.another_user.email,
            },
        )
        self.assertEqual(resp.status_code, 302)
        self.assertNotIn(self.another_user, self.project.users.all())

        invitation = Invitation.objects.for_object(self.project).get()
        self.assertFalse(invitation.expired)
        self.assertEqual(invitation.object, self.project)
        self.assertEqual(invitation.from_user, self.user)
        self.assertEqual(invitation.to_user, self.another_user)
        self.assertEqual(invitation.to_email, None)

    def test_invite_existing_maintainer_by_username(self):
        self.project.users.add(self.another_user)
        url = reverse("projects_users_create", args=[self.project.slug])
        self.client.force_login(self.user)
        resp = self.client.post(
            url,
            data={
                "username_or_email": self.another_user.username,
            },
        )
        self.assertEqual(resp.status_code, 200)
        form = resp.context_data["form"]
        self.assertFalse(form.is_valid())
        self.assertIn("is already a maintainer", form.errors["username_or_email"][0])
        self.assertFalse(Invitation.objects.for_object(self.project).exists())

    def test_invite_existing_maintainer_by_email(self):
        self.project.users.add(self.another_user)
        url = reverse("projects_users_create", args=[self.project.slug])
        self.client.force_login(self.user)
        resp = self.client.post(
            url,
            data={
                "username_or_email": self.another_user.email,
            },
        )
        self.assertEqual(resp.status_code, 200)
        form = resp.context_data["form"]
        self.assertFalse(form.is_valid())
        self.assertIn("is already a maintainer", form.errors["username_or_email"][0])
        self.assertFalse(Invitation.objects.for_object(self.project).exists())

    def test_invite_with_username_matching_other_user_email(self):
        get(User, username="victim@example.com")
        victim = get(User, username="victim")
        get(EmailAddress, user=victim, email="victim@example.com", verified=True)

        url = reverse("projects_users_create", args=[self.project.slug])
        self.client.force_login(self.user)
        resp = self.client.post(
            url, data={"username_or_email": "victim@example.com"}
        )
        assert resp.status_code == 302

        invitation = Invitation.objects.for_object(self.project).get()
        assert invitation.to_user == victim
        assert invitation.to_email is None

    def test_invite_with_username_matching_unverified_email(self):
        get(User, username="victim@example.com")

        url = reverse("projects_users_create", args=[self.project.slug])
        self.client.force_login(self.user)
        resp = self.client.post(
            url, data={"username_or_email": "victim@example.com"}
        )
        assert resp.status_code == 200
        form = resp.context_data["form"]
        assert not form.is_valid()
        assert "does not exist" in form.errors["username_or_email"][0]
        assert not Invitation.objects.for_object(self.project).exists()

    def test_invite_unknown_user(self):
        url = reverse("projects_users_create", args=[self.project.slug])
        self.client.force_login(self.user)
        resp = self.client.post(
            url,
            data={
                "username_or_email": "foobar",
            },
        )
        self.assertEqual(resp.status_code, 200)
        form = resp.context_data["form"]
        self.assertFalse(form.is_valid())
        self.assertIn("does not exist", form.errors["username_or_email"][0])
        self.assertNotIn(self.another_user, self.project.users.all())
        self.assertFalse(Invitation.objects.for_object(self.project).exists())

    def test_delete_maintainer(self):
        self.project.users.add(self.another_user)
        url = reverse("projects_users_delete", args=[self.project.slug])
        self.client.force_login(self.user)
        resp = self.client.post(
            url,
            data={
                "username": self.user.username,
            },
        )
        self.assertEqual(resp.status_code, 302)
        self.assertNotIn(self.user, self.project.users.all())

        # Ensure a message is shown
        messages = list(get_messages(resp.wsgi_request))
        self.assertEqual(len(messages), 1)
        self.assertEqual(str(messages[0]), "User deleted")

    def test_delete_last_maintainer(self):
        url = reverse("projects_users_delete", args=[self.project.slug])
        self.client.force_login(self.user)
        resp = self.client.post(
            url,
            data={
                "username": self.user.username,
            },
        )
        self.assertEqual(resp.status_code, 400)
        self.assertIn(self.user, self.project.users.all())


@override_settings(RTD_ALLOW_ORGANIZATIONS=False)
class TestProjectDownloads(TestCase):
    def setUp(self):
        self.user = get(User)
        self.project = get(Project, slug="project", users=[self.user])
        self.version = self.project.versions.first()
        self.version.privacy_level = PUBLIC
        self.version.save()

    def test_download_files(self):
        for type_ in DOWNLOADABLE_MEDIA_TYPES:
            resp = self.client.get(
                reverse(
                    "project_download_media",
                    args=[self.project.slug, type_, self.version.slug],
                ),
                headers={"host": "project.dev.readthedocs.io"},
            )
            self.assertEqual(resp.status_code, 200)
            extension = "zip" if type_ == MEDIA_TYPE_HTMLZIP else type_
            self.assertEqual(
                resp["X-Accel-Redirect"],
                f"/proxito/media/{type_}/project/latest/project.{extension}",
            )


@override_settings(
    RTD_ALLOW_ORGANIZATIONS=False,
    ALLOW_PRIVATE_REPOS=False,
)
class TestProjectEditView(TestCase):
    def setUp(self):
        self.user = get(User)
        self.project = get(Project, slug="project", users=[self.user], repo="https://github.com/user/repo")
        self.url = reverse("projects_edit", args=[self.project.slug])
        self.client.force_login(self.user)

    @mock.patch("readthedocs.projects.forms.trigger_build")
    @mock.patch("readthedocs.projects.forms.index_project")
    def test_search_indexing_enabled(self, index_project, trigger_build):
        resp = self.client.get(self.url)
        assert resp.status_code == 200
        form = resp.context["form"]
        assert "search_indexing_enabled" not in form.fields

        self.project.search_indexing_enabled = False
        self.project.save()

        resp = self.client.get(self.url)
        assert resp.status_code == 200
        form = resp.context["form"]
        assert "search_indexing_enabled" in form.fields

        data = {
            "name": self.project.name,
            "repo": self.project.repo,
            "language": self.project.language,
            "default_version": self.project.default_version,
            "versioning_scheme": self.project.versioning_scheme,
        }

        data["search_indexing_enabled"] = False
        resp = self.client.post(
            self.url,
            data=data,
        )
        assert resp.status_code == 302
        self.project.refresh_from_db()
        assert not self.project.search_indexing_enabled
        index_project.delay.assert_not_called()

        data["search_indexing_enabled"] = True
        resp = self.client.post(
            self.url,
            data=data,
        )
        assert resp.status_code == 302
        self.project.refresh_from_db()
        assert self.project.search_indexing_enabled
        index_project.delay.assert_called_once_with(project_slug=self.project.slug)


@override_settings(
    RTD_ALLOW_ORGANIZATIONS=False,
    ALLOW_PRIVATE_REPOS=False,
)
class TestGitCheckoutCommandField(TestCase):
    """Tests for the git_checkout_command form field."""

    def setUp(self):
        self.user = get(User)
        self.project = get(
            Project,
            users=[self.user],
            repo="https://github.com/user/repo"
        )
        self.url = reverse("projects_edit", args=[self.project.slug])
        self.client.force_login(self.user)

    def test_git_checkout_command_field_appears_in_form(self):
        """Test that git_checkout_command field is present in the form."""
        resp = self.client.get(self.url)
        self.assertEqual(resp.status_code, 200)
        self.assertIn("git_checkout_command", resp.context["form"].fields)

    @mock.patch("readthedocs.projects.forms.trigger_build")
    def test_git_checkout_command_save_valid_json(self, trigger_build):
        """Test that multiline input can be saved to git_checkout_command."""
        commands = [
            "git clone --no-checkout --no-tag --filter=blob:none --depth 1 $READTHEDOCS_GIT_CLONE_URL",
            "git checkout $READTHEDOCS_GIT_IDENTIFIER"
        ]
        data = {
            "name": self.project.name,
            "repo": self.project.repo,
            "language": self.project.language,
            "default_version": self.project.default_version,
            "versioning_scheme": self.project.versioning_scheme,
            "git_checkout_command": "\n".join(commands),
        }

        resp = self.client.post(self.url, data=data)
        self.assertEqual(resp.status_code, 302)

        self.project.refresh_from_db()
        self.assertEqual(self.project.git_checkout_command, commands)

    @mock.patch("readthedocs.projects.forms.trigger_build")
    def test_git_checkout_command_empty_value(self, trigger_build):
        """Test that empty value sets git_checkout_command to None."""
        data = {
            "name": self.project.name,
            "repo": self.project.repo,
            "language": self.project.language,
            "default_version": self.project.default_version,
            "versioning_scheme": self.project.versioning_scheme,
            "git_checkout_command": "",
        }

        resp = self.client.post(self.url, data=data)
        self.assertEqual(resp.status_code, 302)

        self.project.refresh_from_db()
        self.assertIsNone(self.project.git_checkout_command)

    @mock.patch("readthedocs.projects.forms.trigger_build")
    def test_git_checkout_command_display_existing_value(self, trigger_build):
        """Test that existing git_checkout_command is displayed as formatted JSON."""
        commands = [
            "git clone --depth 1 $READTHEDOCS_GIT_CLONE_URL",
            "git checkout $READTHEDOCS_GIT_IDENTIFIER"
        ]
        self.project.git_checkout_command = commands
        self.project.save()

        resp = self.client.get(self.url)
        self.assertEqual(resp.status_code, 200)

        # The field should have the initial value as formatted JSON
        initial = resp.context["form"].initial["git_checkout_command"]
        expected_json = "\n".join(commands)
        self.assertEqual(initial, expected_json)


@mock.patch.object(ProjectSettingsOverview, "render_to_response", return_value=HttpResponse())
class TestProjectSettingsOverview(TestCase):
    def setUp(self):
        self.user = get(User)
        self.project = get(
            Project,
            slug="project",
            users=[self.user],
            repo="https://example.com/user/repo",
            remote_repository=None,
            is_direct_upload=False,
            external_builds_enabled=False,
            show_build_overview_in_comment=True,
        )
        self.url = reverse("projects_overview_settings", args=[self.project.slug])

    def _get_context(self, render_to_response):
        self.client.force_login(self.user)
        resp = self.client.get(self.url)
        assert resp.status_code == 200
        return render_to_response.call_args.args[0]

    def test_admin(self, render_to_response):
        context = self._get_context(render_to_response)
        assert context["project"] == self.project
        assert context["allow_private_repos"] is False
        assert context["custom_domains_enabled"]
        assert context["max_concurrent_builds"] == Project.objects.max_concurrent_builds(self.project)

    def test_setup_steps_new_project(self, render_to_response):
        context = self._get_context(render_to_response)
        assert context["setup_steps"] == {"repository": False, "build": False}
        assert context["show_setup_checklist"]

    def test_dismiss_setup_checklist(self, render_to_response):
        self.client.force_login(self.user)
        resp = self.client.post(self.url)
        assert resp.status_code == 302
        assert resp["location"] == self.url
        self.project.refresh_from_db()
        assert self.project.setup_checklist_dismissed

        context = self._get_context(render_to_response)
        assert not context["show_setup_checklist"]

    def test_setup_steps_github_app_project(self, render_to_response):
        installation = get(GitHubAppInstallation, installation_id=1, target_id=1)
        self.project.remote_repository = get(
            RemoteRepository,
            vcs_provider=GITHUB_APP,
            github_app_installation=installation,
            clone_url="https://github.com/user/repo",
        )
        self.project.repo = "https://github.com/user/repo"
        self.project.external_builds_enabled = True
        self.project.save()
        get(Build, project=self.project, version=self.project.versions.first(), success=True)

        context = self._get_context(render_to_response)
        assert context["setup_steps"] == {
            "repository": True,
            "build": True,
            "pull_request_builds": True,
            "pull_request_comments": True,
        }
        assert not context["show_setup_checklist"]

    def test_setup_steps_legacy_github_project(self, render_to_response):
        self.project.repo = "https://github.com/user/repo"
        self.project.save()
        context = self._get_context(render_to_response)
        assert context["setup_steps"] == {
            "repository": False,
            "build": False,
            "pull_request_builds": False,
            "pull_request_comments": False,
        }

    def test_setup_steps_direct_upload_project(self, render_to_response):
        self.project.is_direct_upload = True
        self.project.repo = ""
        self.project.save()
        context = self._get_context(render_to_response)
        assert context["setup_steps"] == {"token": False, "upload": True}

    def test_not_admin(self, render_to_response):
        self.client.force_login(get(User))
        resp = self.client.get(self.url)
        assert resp.status_code == 404


class TestProjectDetailView(TestCase):

    def setUp(self):
        self.user = get(User)
        self.project = get(Project, users=[self.user], privacy_level=PUBLIC)

    def test_view(self):
        url = reverse("projects_detail", args=[self.project.slug])
        resp = self.client.get(url)
        assert resp.status_code == 200

        assert "badge_url" in resp.context
        assert "site_url" in resp.context

    def test_project_detail_view_no_valid_default_version(self):
        self.project.default_version = "404"
        self.project.save()
        self.project.versions.all().delete()

        url = reverse("projects_detail", args=[self.project.slug])
        resp = self.client.get(url)

        # Should return 200 and not error
        assert resp.status_code == 200

        # badge_url and site_url should not be in context when default version doesn't exist
        assert "badge_url" not in resp.context
        assert "site_url" not in resp.context


@override_settings(RTD_ALLOW_ORGANIZATIONS=False)
class TestTrafficAnalyticsView(TestCase):
    def setUp(self):
        self.user = get(User)
        self.project = get(Project, users=[self.user])
        self.version = self.project.versions.first()
        self.url = reverse("projects_traffic_analytics", args=[self.project.slug])
        self.client.force_login(self.user)

    def test_download_traffic_200_csv(self):
        PageView.objects.create(
            project=self.project,
            version=self.version,
            path="/en/latest/index.html",
            status=200,
        )
        resp = self.client.get(self.url, {"download": "true", "status": "200"})
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp["Content-Type"], "text/csv")

        content = [
            line.decode() for line in b"".join(resp.streaming_content).splitlines()
        ]
        csv_data = list(csv.reader(content))
        self.assertEqual(csv_data[0], ["Date", "Version", "Path", "Views"])
        paths = [row[2] for row in csv_data[1:]]
        self.assertIn("/en/latest/index.html", paths)
        # filename should be for traffic analytics (200)
        content_disposition = resp["Content-Disposition"]
        self.assertTrue(content_disposition.startswith("attachment; filename="))
        self.assertIn(f"readthedocs_traffic_analytics_{self.project.slug}_http200_", content_disposition)

    def test_download_traffic_404_csv(self):
        PageView.objects.create(
            project=self.project,
            version=self.version,
            path="/en/latest/missing.html",
            status=404,
        )
        resp = self.client.get(self.url, {"download": "true", "status": "404"})
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp["Content-Type"], "text/csv")

        content = [
            line.decode() for line in b"".join(resp.streaming_content).splitlines()
        ]
        csv_data = list(csv.reader(content))
        self.assertEqual(csv_data[0], ["Date", "Version", "Path", "Views"])
        paths = [row[2] for row in csv_data[1:]]
        self.assertIn("/en/latest/missing.html", paths)
        # filename should be for 404 analytics
        content_disposition = resp["Content-Disposition"]
        self.assertTrue(content_disposition.startswith("attachment; filename="))
        self.assertIn(f"readthedocs_traffic_analytics_{self.project.slug}_http404_", content_disposition)

    def test_download_traffic_404_csv_excludes_200_pages(self):
        PageView.objects.create(
            project=self.project,
            version=self.version,
            path="/en/latest/index.html",
            status=200,
        )
        resp = self.client.get(self.url, {"download": "true", "status": "404"})
        self.assertEqual(resp.status_code, 200)

        content = [
            line.decode() for line in b"".join(resp.streaming_content).splitlines()
        ]
        csv_data = list(csv.reader(content))
        # Only header row, no data rows
        self.assertEqual(len(csv_data), 1)

    def test_download_traffic_200_csv_excludes_404_pages(self):
        PageView.objects.create(
            project=self.project,
            version=self.version,
            path="/en/latest/missing.html",
            status=404,
        )
        resp = self.client.get(self.url, {"download": "true", "status": "200"})
        self.assertEqual(resp.status_code, 200)

        content = [
            line.decode() for line in b"".join(resp.streaming_content).splitlines()
        ]
        csv_data = list(csv.reader(content))
        # Only header row, no data rows
        self.assertEqual(len(csv_data), 1)

    def test_filter_by_url(self):
        PageView.objects.create(
            project=self.project,
            version=self.version,
            path="/index.html",
            view_count=10,
            status=200,
        )
        PageView.objects.create(
            project=self.project,
            version=self.version,
            path="/install.html",
            view_count=3,
            status=200,
        )

        resp = self.client.get(self.url)
        assert [page.path for page in resp.context["top_pages_200"]] == [
            "/index.html",
            "/install.html",
        ]
        assert resp.context["filter"].form.fields["url"].choices == [
            ("", "All URLs"),
            ("/index.html", "/index.html"),
            ("/install.html", "/install.html"),
        ]

        resp = self.client.get(self.url, {"url": "/install.html"})
        assert [page.path for page in resp.context["top_pages_200"]] == ["/install.html"]
        assert resp.context["page_data"]["int_data"][-1] == 3


@override_settings(RTD_ALLOW_ORGANIZATIONS=False)
class TestProjectSearchSettingsUpdate(TestCase):
    def setUp(self):
        self.user = get(User)
        self.project = get(Project, users=[self.user])
        self.url = reverse("projects_search_settings", args=[self.project.slug])
        self.client.force_login(self.user)

    def test_get_returns_200_for_admin(self):
        resp = self.client.get(self.url)
        assert resp.status_code == 200

    def test_get_returns_404_for_non_admin(self):
        other_user = get(User)
        self.client.force_login(other_user)
        resp = self.client.get(self.url)
        assert resp.status_code == 404

    def test_get_redirects_unauthenticated_user(self):
        self.client.logout()
        resp = self.client.get(self.url)
        assert resp.status_code == 302
        assert "/accounts/login/" in resp["Location"]

    def test_post_updates_search_settings(self):
        addons = self.project.addons
        assert addons.search_enabled is True
        assert addons.search_show_subprojects_filter is True

        data = {
            "search_enabled": False,
            "search_show_subprojects_filter": False,
        }
        resp = self.client.post(self.url, data=data)
        assert resp.status_code == 302
        assert resp["Location"] == self.url

        addons.refresh_from_db()
        assert addons.search_enabled is False
        assert addons.search_show_subprojects_filter is False

    def test_post_updates_partial_search_settings(self):
        addons = self.project.addons
        addons.search_enabled = False
        addons.search_show_subprojects_filter = True
        addons.save()

        data = {
            "search_enabled": True,
            "search_show_subprojects_filter": False,
        }
        resp = self.client.post(self.url, data=data)
        assert resp.status_code == 302

        addons.refresh_from_db()
        assert addons.search_enabled is True
        assert addons.search_show_subprojects_filter is False
