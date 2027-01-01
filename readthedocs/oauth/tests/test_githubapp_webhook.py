import json
from unittest import mock

from readthedocs.builds.constants import ALL_VERSIONS
from readthedocs.projects.models import AutomationRule
import requests_mock
from allauth.socialaccount.models import SocialAccount
from django.conf import settings
from django.contrib.auth.models import User
from django.test import TestCase
from django.urls import reverse
from django_dynamic_fixture import get

from readthedocs.allauth.providers.githubapp.provider import GitHubAppProvider
from readthedocs.api.v2.views.integrations import (
    GITHUB_EVENT_HEADER,
    GITHUB_SIGNATURE_HEADER,
    WebhookMixin,
)
from readthedocs.builds.constants import (
    BRANCH,
    CUSTOM_MATCH,
    EXTERNAL,
    EXTERNAL_VERSION_STATE_CLOSED,
    EXTERNAL_VERSION_STATE_OPEN,
    LATEST,
    TAG,
)
from readthedocs.builds.models import Build
from readthedocs.builds.models import Version
from readthedocs.integrations.models import Integration
from readthedocs.oauth.models import (
    GitHubAccountType,
    GitHubAppInstallation,
    RemoteOrganization,
    RemoteRepository,
)
from readthedocs.notifications.models import Notification
from readthedocs.oauth.constants import GITHUB_APP
from readthedocs.oauth.notifications import MESSAGE_OAUTH_GITHUB_APP_REPOSITORY_ACCESS_LOST
from readthedocs.oauth.services import GitHubAppService
from readthedocs.projects.models import Project


def get_signature(payload):
    if not isinstance(payload, str):
        payload = json.dumps(payload)
    return "sha256=" + WebhookMixin.get_digest(
        secret=settings.GITHUB_APP_WEBHOOK_SECRET,
        msg=payload,
    )


class TestGitHubAppWebhook(TestCase):
    def setUp(self):
        self.user = get(User)
        self.project = get(Project, users=[self.user], default_branch="main")
        self.version_latest = self.project.versions.get(slug=LATEST)
        self.version = get(
            Version, project=self.project, verbose_name="1.0", type=BRANCH, active=True
        )
        self.version_main = get(
            Version, project=self.project, verbose_name="main", type=BRANCH, active=True
        )
        self.version_tag = get(
            Version, project=self.project, verbose_name="2.0", type=TAG, active=True
        )
        self.socialaccount = get(
            SocialAccount, user=self.user, provider=GitHubAppProvider.id
        )
        self.installation = get(
            GitHubAppInstallation,
            installation_id=1111,
            target_id=1111,
            target_type=GitHubAccountType.USER,
        )

        self.remote_repository = get(
            RemoteRepository,
            remote_id="1234",
            name="repo",
            full_name="user/repo",
            vcs_provider=GitHubAppProvider.id,
            github_app_installation=self.installation,
        )
        self.project.remote_repository = self.remote_repository
        self.project.save()
        self.url = reverse("github_app_webhook")

    def post_webhook(self, event, payload):
        headers = {
            GITHUB_EVENT_HEADER: event,
            GITHUB_SIGNATURE_HEADER: get_signature(payload),
        }
        return self.client.post(
            self.url, data=payload, content_type="application/json", headers=headers
        )

    @mock.patch("readthedocs.oauth.views.handle_github_app_webhook")
    def test_unsupported_event(self, handle_github_app_webhook):
        r = self.post_webhook("check_suite", {"action": "completed"})
        assert r.status_code == 200
        assert r.json() == {"detail": "Unsupported event: check_suite"}
        handle_github_app_webhook.delay.assert_not_called()

    @mock.patch.object(GitHubAppService, "sync")
    def test_installation_created(self, sync):
        new_installation_id = 2222
        assert not GitHubAppInstallation.objects.filter(
            installation_id=new_installation_id
        ).exists()
        payload = {
            "action": "created",
            "installation": {
                "id": new_installation_id,
                "target_id": 2222,
                "target_type": GitHubAccountType.USER,
                "repository_selection": "all",
                "account": {
                    "login": "user",
                },
            },
        }
        r = self.post_webhook("installation", payload)
        assert r.status_code == 200

        installation = GitHubAppInstallation.objects.get(
            installation_id=new_installation_id
        )
        assert installation.target_id == 2222
        assert installation.target_type == GitHubAccountType.USER
        assert installation.all_repositories_selected
        assert installation.target_login == "user"
        sync.assert_called_once()

    @mock.patch.object(GitHubAppService, "sync")
    def test_installation_created_with_existing_installation(self, sync):
        paylod = {
            "action": "created",
            "installation": {
                "id": self.installation.installation_id,
                "target_id": self.installation.target_id,
                "target_type": self.installation.target_type,
                "repository_selection": "all",
                "account": {
                    "login": "user",
                },
            },
        }
        r = self.post_webhook("installation", paylod)
        assert r.status_code == 200
        sync.assert_called_once()
        self.installation.refresh_from_db()
        assert self.installation.target_id == 1111
        assert self.installation.target_type == GitHubAccountType.USER
        assert self.installation.all_repositories_selected
        assert self.installation.target_login == "user"
        assert GitHubAppInstallation.objects.count() == 1

    @mock.patch.object(GitHubAppService, "sync")
    def test_installation_unsuspended(self, sync):
        new_installation_id = 2222
        assert GitHubAppInstallation.objects.count() == 1
        assert not GitHubAppInstallation.objects.filter(
            installation_id=new_installation_id
        ).exists()
        payload = {
            "action": "unsuspended",
            "installation": {
                "id": new_installation_id,
                "target_id": 2222,
                "target_type": GitHubAccountType.USER,
            },
        }
        r = self.post_webhook("installation", payload)
        assert r.status_code == 200

        installation = GitHubAppInstallation.objects.get(
            installation_id=new_installation_id
        )
        assert installation.target_id == 2222
        assert installation.target_type == GitHubAccountType.USER
        sync.assert_called_once()
        assert GitHubAppInstallation.objects.count() == 2

    @mock.patch.object(GitHubAppService, "sync")
    def test_installation_unsuspended_with_existing_installation(self, sync):
        paylod = {
            "action": "unsuspended",
            "installation": {
                "id": self.installation.installation_id,
                "target_id": self.installation.target_id,
                "target_type": self.installation.target_type,
            },
        }
        r = self.post_webhook("installation", paylod)
        assert r.status_code == 200
        sync.assert_called_once()
        self.installation.refresh_from_db()
        assert self.installation.target_id == 1111
        assert self.installation.target_type == GitHubAccountType.USER
        assert GitHubAppInstallation.objects.count() == 1

    def test_installation_deleted(self):
        payload = {
            "action": "deleted",
            "installation": {
                "id": self.installation.installation_id,
                "target_id": self.installation.target_id,
                "target_type": self.installation.target_type,
            },
        }
        r = self.post_webhook("installation", payload)
        assert r.status_code == 200
        assert not GitHubAppInstallation.objects.filter(
            installation_id=self.installation.installation_id
        ).exists()

    def test_installation_deleted_with_non_existing_installation(self):
        install_id = 2222
        assert not GitHubAppInstallation.objects.filter(
            installation_id=install_id
        ).exists()
        payload = {
            "action": "deleted",
            "installation": {
                "id": install_id,
                "target_id": 2222,
                "target_type": GitHubAccountType.USER,
            },
        }
        r = self.post_webhook("installation", payload)
        assert r.status_code == 200
        assert not GitHubAppInstallation.objects.filter(installation_id=2222).exists()

    def test_installation_suspended(self):
        assert GitHubAppInstallation.objects.filter(
            installation_id=self.installation.installation_id
        ).exists()
        payload = {
            "action": "suspended",
            "installation": {
                "id": self.installation.installation_id,
                "target_id": self.installation.target_id,
                "target_type": self.installation.target_type,
            },
        }
        r = self.post_webhook("installation", payload)
        assert r.status_code == 200
        assert not GitHubAppInstallation.objects.filter(
            installation_id=self.installation.installation_id
        ).exists()

    def test_installation_suspended_with_non_existing_installation(self):
        install_id = 2222
        assert not GitHubAppInstallation.objects.filter(
            installation_id=install_id
        ).exists()
        payload = {
            "action": "suspended",
            "installation": {
                "id": install_id,
                "target_id": 2222,
                "target_type": GitHubAccountType.USER,
            },
        }
        r = self.post_webhook("installation", payload)
        assert r.status_code == 200
        assert not GitHubAppInstallation.objects.filter(installation_id=2222).exists()

    def test_installation_new_permissions_accepted(self):
        payload = {
            "action": "new_permissions_accepted",
            "installation": {
                "id": self.installation.installation_id,
                "target_id": self.installation.target_id,
                "target_type": self.installation.target_type,
            },
        }
        r = self.post_webhook("installation", payload)
        assert r.status_code == 200

    @mock.patch.object(GitHubAppService, "update_or_create_repositories")
    def test_installation_repositories_added(self, update_or_create_repositories):
        payload = {
            "action": "added",
            "installation": {
                "id": self.installation.installation_id,
                "target_id": self.installation.target_id,
                "target_type": self.installation.target_type,
            },
            "repository_selection": "selected",
            "repositories_added": [
                {
                    "id": 1234,
                    "name": "repo1",
                    "full_name": "user/repo1",
                    "private": False,
                },
                {
                    "id": 5678,
                    "name": "repo2",
                    "full_name": "user/repo2",
                    "private": True,
                },
            ],
        }
        r = self.post_webhook("installation_repositories", payload)
        assert r.status_code == 200
        update_or_create_repositories.assert_called_once_with([1234, 5678])

    @mock.patch.object(GitHubAppService, "update_or_create_repositories")
    def test_installation_repositories_added_all(self, update_or_create_repositories):
        payload = {
            "action": "added",
            "installation": {
                "id": self.installation.installation_id,
                "target_id": self.installation.target_id,
                "target_type": self.installation.target_type,
            },
            "repository_selection": "all",
            "repositories_added": [
                {
                    "id": 1234,
                    "name": "repo1",
                    "full_name": "user/repo1",
                    "private": False,
                },
                {
                    "id": 5678,
                    "name": "repo2",
                    "full_name": "user/repo2",
                    "private": True,
                },
            ],
        }
        r = self.post_webhook("installation_repositories", payload)
        assert r.status_code == 200
        update_or_create_repositories.assert_called_once_with([1234, 5678])

    @mock.patch("readthedocs.notifications.email.send_email")
    def test_installation_repositories_removed(self, send_email):
        assert self.installation.repositories.count() == 1
        payload = {
            "action": "removed",
            "installation": {
                "id": self.installation.installation_id,
                "target_id": self.installation.target_id,
                "target_type": self.installation.target_type,
            },
            "repository_selection": "selected",
            "repositories_removed": [
                {
                    "id": 1234,
                    "name": "repo1",
                    "full_name": "user/repo1",
                    "private": False,
                },
                {
                    "id": 5678,
                    "name": "repo2",
                    "full_name": "user/repo2",
                    "private": True,
                },
            ],
        }
        r = self.post_webhook("installation_repositories", payload)
        assert r.status_code == 200
        assert self.installation.repositories.count() == 0

        # The project lost its repository, and its users are told about it.
        self.project.refresh_from_db()
        assert not self.project.remote_repository
        notification = Notification.objects.for_user(self.user, resource=self.project).get()
        assert notification.message_id == MESSAGE_OAUTH_GITHUB_APP_REPOSITORY_ACCESS_LOST
        body = notification.get_message().get_rendered_body()
        assert "no longer has access" in body
        assert f"https://github.com/apps/{settings.GITHUB_APP_NAME}/installations/new" in body
        send_email.assert_called_once()

        # Connecting a repository again cancels the notification.
        self.project.remote_repository = get(
            RemoteRepository,
            vcs_provider=GITHUB_APP,
            github_app_installation=self.installation,
        )
        self.project.save()
        assert not Notification.objects.for_user(self.user, resource=self.project).exists()

    @mock.patch.object(GitHubAppService, "sync")
    def test_installation_target(self, sync):
        payload = {
            "action": "renamed",
            "installation": {
                "id": self.installation.installation_id,
                "target_id": self.installation.target_id,
                "target_type": self.installation.target_type,
            },
        }
        r = self.post_webhook("installation_target", payload)
        assert r.status_code == 200
        sync.assert_called_once()

    @mock.patch("readthedocs.core.views.hooks.sync_repository_task")
    def test_push_branch_created(self, sync_repository_task):
        payload = {
            "installation": {
                "id": self.installation.installation_id,
                "target_id": self.installation.target_id,
                "target_type": self.installation.target_type,
            },
            "created": True,
            "deleted": False,
            "ref": "refs/heads/branch",
            "repository": {
                "id": self.remote_repository.remote_id,
                "full_name": self.remote_repository.full_name,
            },
        }
        r = self.post_webhook("push", payload)
        assert r.status_code == 200
        sync_repository_task.apply_async.assert_called_once_with(
            args=[self.version_latest.pk],
            kwargs={"build_api_key": mock.ANY},
        )

    @mock.patch("readthedocs.core.views.hooks.sync_repository_task")
    def test_push_tag_created(self, sync_repository_task):
        payload = {
            "installation": {
                "id": self.installation.installation_id,
                "target_id": self.installation.target_id,
                "target_type": self.installation.target_type,
            },
            "created": True,
            "deleted": False,
            "ref": "refs/tags/tag",
            "repository": {
                "id": self.remote_repository.remote_id,
                "full_name": self.remote_repository.full_name,
            },
        }
        r = self.post_webhook("push", payload)
        assert r.status_code == 200
        sync_repository_task.apply_async.assert_called_once_with(
            args=[self.version_latest.pk],
            kwargs={"build_api_key": mock.ANY},
        )

    @mock.patch("readthedocs.core.views.hooks.sync_repository_task")
    def test_push_branch_deleted(self, sync_repository_task):
        payload = {
            "installation": {
                "id": self.installation.installation_id,
                "target_id": self.installation.target_id,
                "target_type": self.installation.target_type,
            },
            "created": False,
            "deleted": True,
            "ref": "refs/heads/branch",
            "repository": {
                "id": self.remote_repository.remote_id,
                "full_name": self.remote_repository.full_name,
            },
        }
        r = self.post_webhook("push", payload)
        assert r.status_code == 200
        sync_repository_task.apply_async.assert_called_once_with(
            args=[self.version_latest.pk],
            kwargs={"build_api_key": mock.ANY},
        )

    @mock.patch("readthedocs.core.views.hooks.sync_repository_task")
    def test_push_tag_deleted(self, sync_repository_task):
        payload = {
            "installation": {
                "id": self.installation.installation_id,
                "target_id": self.installation.target_id,
                "target_type": self.installation.target_type,
            },
            "created": False,
            "deleted": True,
            "ref": "refs/tags/tag",
            "repository": {
                "id": self.remote_repository.remote_id,
                "full_name": self.remote_repository.full_name,
            },
        }
        r = self.post_webhook("push", payload)
        assert r.status_code == 200
        sync_repository_task.apply_async.assert_called_once_with(
            args=[self.version_latest.pk],
            kwargs={"build_api_key": mock.ANY},
        )

    @mock.patch(
        "readthedocs.core.views.hooks.trigger_build", return_value=(None, mock.sentinel.build)
    )
    def test_push_branch(self, trigger_build):
        payload = {
            "installation": {
                "id": self.installation.installation_id,
                "target_id": self.installation.target_id,
                "target_type": self.installation.target_type,
            },
            "created": False,
            "deleted": False,
            "ref": "refs/heads/main",
            "repository": {
                "id": self.remote_repository.remote_id,
                "full_name": self.remote_repository.full_name,
            },
        }
        r = self.post_webhook("push", payload)
        assert r.status_code == 200
        trigger_build.assert_has_calls(
            [
                mock.call(project=self.project, version=self.version_main, from_webhook=True),
                mock.call(project=self.project, version=self.version_latest, from_webhook=True),
            ],
            any_order=True,
        )

        integration = self.project.integrations.get(integration_type=Integration.GITHUBAPP)
        exchange = integration.exchanges.get()
        assert exchange.request_headers["X-GitHub-Event"] == "push"
        version_slugs = ", ".join(sorted([self.version_main.slug, self.version_latest.slug]))
        assert exchange.response_detail == f"Build triggered for {version_slugs} after push to main."

    @mock.patch("readthedocs.core.views.hooks.trigger_build", return_value=(None, None))
    def test_push_branch_build_skipped(self, trigger_build):
        payload = {
            "installation": {
                "id": self.installation.installation_id,
                "target_id": self.installation.target_id,
                "target_type": self.installation.target_type,
            },
            "created": False,
            "deleted": False,
            "ref": "refs/heads/main",
            "repository": {
                "id": self.remote_repository.remote_id,
                "full_name": self.remote_repository.full_name,
            },
        }
        r = self.post_webhook("push", payload)
        assert r.status_code == 200

        integration = self.project.integrations.get(integration_type=Integration.GITHUBAPP)
        version_slugs = ", ".join(sorted([self.version_main.slug, self.version_latest.slug]))
        assert (
            integration.exchanges.get().response_detail
            == f"Build skipped for {version_slugs} after push to main."
        )

    @mock.patch("readthedocs.core.views.hooks.trigger_build")
    def test_push_inactive_branch_is_not_recorded(self, trigger_build):
        self.project.versions.update(active=False)
        payload = {
            "installation": {
                "id": self.installation.installation_id,
                "target_id": self.installation.target_id,
                "target_type": self.installation.target_type,
            },
            "created": False,
            "deleted": False,
            "ref": "refs/heads/main",
            "repository": {
                "id": self.remote_repository.remote_id,
                "full_name": self.remote_repository.full_name,
            },
        }
        r = self.post_webhook("push", payload)
        assert r.status_code == 200

        trigger_build.assert_not_called()
        integration = self.project.integrations.get(integration_type=Integration.GITHUBAPP)
        assert not integration.exchanges.exists()

    @mock.patch("readthedocs.core.views.hooks.trigger_build", side_effect=Exception)
    def test_push_branch_failed(self, trigger_build):
        payload = {
            "installation": {
                "id": self.installation.installation_id,
                "target_id": self.installation.target_id,
                "target_type": self.installation.target_type,
            },
            "created": False,
            "deleted": False,
            "ref": "refs/heads/main",
            "repository": {
                "id": self.remote_repository.remote_id,
                "full_name": self.remote_repository.full_name,
            },
        }
        self.post_webhook("push", payload)

        integration = self.project.integrations.get(integration_type=Integration.GITHUBAPP)
        exchange = integration.exchanges.get()
        assert exchange.status_code == 500
        assert exchange.response_detail == "Failed to handle push to main."

    @mock.patch(
        "readthedocs.core.views.hooks.trigger_build", return_value=(None, mock.sentinel.build)
    )
    def test_push_tag(self, trigger_build):
        payload = {
            "installation": {
                "id": self.installation.installation_id,
                "target_id": self.installation.target_id,
                "target_type": self.installation.target_type,
            },
            "created": False,
            "deleted": False,
            "ref": "refs/tags/2.0",
            "repository": {
                "id": self.remote_repository.remote_id,
                "full_name": self.remote_repository.full_name,
            },
        }
        r = self.post_webhook("push", payload)
        assert r.status_code == 200
        trigger_build.assert_called_once_with(
            project=self.project,
            version=self.version_tag,
            from_webhook=True,
        )

    @mock.patch("readthedocs.oauth.tasks.trigger_build")
    def test_pull_request_opened(self, trigger_build):
        self.project.external_builds_enabled = True
        self.project.save()
        build = get(Build, project=self.project)
        trigger_build.return_value = (None, build)
        payload = {
            "installation": {
                "id": self.installation.installation_id,
                "target_id": self.installation.target_id,
                "target_type": self.installation.target_type,
            },
            "action": "opened",
            "pull_request": {
                "number": 1,
                "head": {
                    "ref": "new-feature",
                    "sha": "1234abcd",
                },
                "base": {
                    "ref": "main",
                },
            },
            "repository": {
                "id": self.remote_repository.remote_id,
                "full_name": self.remote_repository.full_name,
            },
        }
        r = self.post_webhook("pull_request", payload)
        assert r.status_code == 200
        external_version = self.project.versions.get(verbose_name="1", type=EXTERNAL)
        assert external_version.identifier == "1234abcd"
        assert external_version.state == EXTERNAL_VERSION_STATE_OPEN
        assert external_version.active
        trigger_build.assert_called_once_with(
            project=self.project,
            version=external_version,
            commit=external_version.identifier,
            from_webhook=True,
        )

        integration = self.project.integrations.get(integration_type=Integration.GITHUBAPP)
        exchange = integration.exchanges.get()
        assert exchange.request_headers["X-GitHub-Event"] == "pull_request"
        assert json.loads(exchange.request_body) == payload
        assert exchange.response_detail == f"Build {build.pk} triggered for pull request #1."

    @mock.patch("readthedocs.oauth.tasks.trigger_build")
    def test_pull_request_opened_pr_previews_disabled(self, trigger_build):
        self.project.external_builds_enabled = False
        self.project.save()
        payload = {
            "installation": {
                "id": self.installation.installation_id,
                "target_id": self.installation.target_id,
                "target_type": self.installation.target_type,
            },
            "action": "opened",
            "pull_request": {
                "number": 1,
                "head": {
                    "ref": "new-feature",
                    "sha": "1234abcd",
                },
                "base": {
                    "ref": "main",
                },
            },
            "repository": {
                "id": self.remote_repository.remote_id,
                "full_name": self.remote_repository.full_name,
            },
        }
        r = self.post_webhook("pull_request", payload)
        assert r.status_code == 200
        assert not self.project.versions.filter(verbose_name="1", type=EXTERNAL).exists()
        trigger_build.assert_not_called()

        integration = self.project.integrations.get(integration_type=Integration.GITHUBAPP)
        exchange = integration.exchanges.get()
        assert (
            exchange.response_detail == "Build skipped for pull request #1, pull request previews are disabled."
        )

    @mock.patch("readthedocs.oauth.tasks.trigger_build")
    def test_pull_request_opened_direct_upload_project(self, trigger_build):
        self.project.is_direct_upload = True
        self.project.save()
        payload = {
            "installation": {
                "id": self.installation.installation_id,
                "target_id": self.installation.target_id,
                "target_type": self.installation.target_type,
            },
            "action": "opened",
            "pull_request": {
                "number": 1,
                "head": {
                    "ref": "new-feature",
                    "sha": "1234abcd",
                },
                "base": {
                    "ref": "main",
                },
            },
            "repository": {
                "id": self.remote_repository.remote_id,
                "full_name": self.remote_repository.full_name,
            },
        }
        r = self.post_webhook("pull_request", payload)
        assert r.status_code == 200
        # The preview is created by the upload API, not by the webhook.
        assert not self.project.versions.filter(verbose_name="1", type=EXTERNAL).exists()
        trigger_build.assert_not_called()

    @mock.patch("readthedocs.oauth.tasks.trigger_build")
    def test_pull_request_reopened(self, trigger_build):
        self.project.external_builds_enabled = True
        self.project.save()
        external_version = get(
            Version,
            project=self.project,
            verbose_name="1",
            type=EXTERNAL,
            active=True,
            identifier="1234changeme",
            state=EXTERNAL_VERSION_STATE_CLOSED,
        )
        payload = {
            "installation": {
                "id": self.installation.installation_id,
                "target_id": self.installation.target_id,
                "target_type": self.installation.target_type,
            },
            "action": "reopened",
            "pull_request": {
                "number": 1,
                "head": {
                    "ref": "new-feature",
                    "sha": "1234abcd",
                },
                "base": {
                    "ref": "main",
                },
            },
            "repository": {
                "id": self.remote_repository.remote_id,
                "full_name": self.remote_repository.full_name,
            },
        }
        r = self.post_webhook("pull_request", payload)
        assert r.status_code == 200

        external_version.refresh_from_db()
        assert external_version.identifier == "1234abcd"
        assert external_version.state == EXTERNAL_VERSION_STATE_OPEN
        assert external_version.active
        trigger_build.assert_called_once_with(
            project=self.project,
            version=external_version,
            commit=external_version.identifier,
            from_webhook=True,
        )

    @mock.patch("readthedocs.oauth.tasks.trigger_build")
    def test_pull_request_reopened_pr_previews_disabled(self, trigger_build):
        self.project.external_builds_enabled = False
        self.project.save()
        external_version = get(
            Version,
            project=self.project,
            verbose_name="1",
            type=EXTERNAL,
            active=True,
            identifier="1234changeme",
            state=EXTERNAL_VERSION_STATE_CLOSED,
        )
        payload = {
            "installation": {
                "id": self.installation.installation_id,
                "target_id": self.installation.target_id,
                "target_type": self.installation.target_type,
            },
            "action": "reopened",
            "pull_request": {
                "number": 1,
                "head": {
                    "ref": "new-feature",
                    "sha": "1234abcd",
                },
                "base": {
                    "ref": "main",
                },
            },
            "repository": {
                "id": self.remote_repository.remote_id,
                "full_name": self.remote_repository.full_name,
            },
        }
        r = self.post_webhook("pull_request", payload)
        assert r.status_code == 200

        external_version.refresh_from_db()
        assert external_version.identifier == "1234changeme"
        assert external_version.state == EXTERNAL_VERSION_STATE_CLOSED
        assert external_version.active
        trigger_build.assert_not_called()

    @mock.patch("readthedocs.oauth.tasks.trigger_build")
    def test_pull_request_synchronize(self, trigger_build):
        self.project.external_builds_enabled = True
        self.project.save()
        external_version = get(
            Version,
            project=self.project,
            verbose_name="1",
            type=EXTERNAL,
            active=True,
            identifier="1234changeme",
        )
        payload = {
            "installation": {
                "id": self.installation.installation_id,
                "target_id": self.installation.target_id,
                "target_type": self.installation.target_type,
            },
            "action": "synchronize",
            "pull_request": {
                "number": 1,
                "head": {
                    "ref": "new-feature",
                    "sha": "1234abcd",
                },
                "base": {
                    "ref": "main",
                },
            },
            "repository": {
                "id": self.remote_repository.remote_id,
                "full_name": self.remote_repository.full_name,
            },
        }
        r = self.post_webhook("pull_request", payload)
        assert r.status_code == 200

        external_version.refresh_from_db()
        assert external_version.identifier == "1234abcd"
        assert external_version.state == EXTERNAL_VERSION_STATE_OPEN
        assert external_version.active
        trigger_build.assert_called_once_with(
            project=self.project,
            version=external_version,
            commit=external_version.identifier,
            from_webhook=True,
        )

    @mock.patch("readthedocs.oauth.tasks.trigger_build")
    def test_pull_request_synchronize_pr_previews_disabled(self, trigger_build):
        self.project.external_builds_enabled = False
        self.project.save()
        external_version = get(
            Version,
            project=self.project,
            verbose_name="1",
            type=EXTERNAL,
            active=True,
            identifier="1234changeme",
            state=EXTERNAL_VERSION_STATE_OPEN,
        )
        payload = {
            "installation": {
                "id": self.installation.installation_id,
                "target_id": self.installation.target_id,
                "target_type": self.installation.target_type,
            },
            "action": "synchronize",
            "pull_request": {
                "number": 1,
                "head": {
                    "ref": "new-feature",
                    "sha": "1234abcd",
                },
                "base": {
                    "ref": "main",
                },
            },
            "repository": {
                "id": self.remote_repository.remote_id,
                "full_name": self.remote_repository.full_name,
            },
        }
        r = self.post_webhook("pull_request", payload)
        assert r.status_code == 200

        external_version.refresh_from_db()
        assert external_version.identifier == "1234changeme"
        assert external_version.state == EXTERNAL_VERSION_STATE_OPEN
        assert external_version.active
        trigger_build.assert_not_called()

    def test_pull_request_closed(self):
        self.project.external_builds_enabled = True
        self.project.save()
        external_version = get(
            Version,
            project=self.project,
            verbose_name="1",
            type=EXTERNAL,
            active=True,
            identifier="1234abcd",
        )
        payload = {
            "installation": {
                "id": self.installation.installation_id,
                "target_id": self.installation.target_id,
                "target_type": self.installation.target_type,
            },
            "action": "closed",
            "pull_request": {
                "number": 1,
                "head": {
                    "ref": "new-feature",
                    "sha": "1234abcd",
                },
                "base": {
                    "ref": "main",
                },
            },
            "repository": {
                "id": self.remote_repository.remote_id,
                "full_name": self.remote_repository.full_name,
            },
        }
        r = self.post_webhook("pull_request", payload)
        assert r.status_code == 200

        external_version.refresh_from_db()
        assert external_version.identifier == "1234abcd"
        assert external_version.state == EXTERNAL_VERSION_STATE_CLOSED
        assert external_version.active

    def test_pull_request_closed_pr_previews_disabled(self):
        self.project.external_builds_enabled = False
        self.project.save()
        external_version = get(
            Version,
            project=self.project,
            verbose_name="1",
            type=EXTERNAL,
            active=True,
            identifier="1234abcd",
        )
        payload = {
            "installation": {
                "id": self.installation.installation_id,
                "target_id": self.installation.target_id,
                "target_type": self.installation.target_type,
            },
            "action": "closed",
            "pull_request": {
                "number": 1,
                "head": {
                    "ref": "new-feature",
                    "sha": "1234abcd",
                },
                "base": {
                    "ref": "main",
                },
            },
            "repository": {
                "id": self.remote_repository.remote_id,
                "full_name": self.remote_repository.full_name,
            },
        }
        r = self.post_webhook("pull_request", payload)
        assert r.status_code == 200

        external_version.refresh_from_db()
        assert external_version.identifier == "1234abcd"
        assert external_version.state == EXTERNAL_VERSION_STATE_CLOSED
        assert external_version.active

    def test_pull_request_edited(self):
        payload = {
            "installation": {
                "id": self.installation.installation_id,
                "target_id": self.installation.target_id,
                "target_type": self.installation.target_type,
            },
            "action": "edited",
            "pull_request": {
                "number": 1,
                "head": {
                    "ref": "new-feature",
                    "sha": "1234abcd",
                },
                "base": {
                    "ref": "main",
                },
            },
            "repository": {
                "id": self.remote_repository.remote_id,
                "full_name": self.remote_repository.full_name,
            },
        }
        r = self.post_webhook("pull_request", payload)
        assert r.status_code == 200

    @mock.patch.object(GitHubAppService, "update_or_create_repositories")
    def test_repository_edited(self, update_or_create_repositories):
        actions = ["edited", "renamed", "transferred", "privatized", "publicized"]
        for action in actions:
            update_or_create_repositories.reset_mock()
            payload = {
                "installation": {
                    "id": self.installation.installation_id,
                    "target_id": self.installation.target_id,
                    "target_type": self.installation.target_type,
                },
                "action": action,
                "changes": {},
                "repository": {
                    "id": self.remote_repository.remote_id,
                    "full_name": self.remote_repository.full_name,
                },
            }
            r = self.post_webhook("repository", payload)
            assert r.status_code == 200
            update_or_create_repositories.assert_called_once_with(
                [self.remote_repository.remote_id]
            )

    def test_repository_created(self):
        payload = {
            "installation": {
                "id": self.installation.installation_id,
                "target_id": self.installation.target_id,
                "target_type": self.installation.target_type,
            },
            "action": "created",
            "repository": {
                "id": 5678,
                "full_name": "user/repo2",
            },
        }
        r = self.post_webhook("repository", payload)
        assert r.status_code == 200

    @mock.patch.object(GitHubAppService, "sync")
    def test_organization_member_added(self, sync):
        payload = {
            "installation": {
                "id": self.installation.installation_id,
                "target_id": self.installation.target_id,
                "target_type": self.installation.target_type,
            },
            "action": "member_added",
        }
        r = self.post_webhook("organization", payload)
        assert r.status_code == 200
        sync.assert_called_once()

    @mock.patch.object(GitHubAppService, "sync")
    def test_organization_member_removed(self, sync):
        payload = {
            "installation": {
                "id": self.installation.installation_id,
                "target_id": self.installation.target_id,
                "target_type": self.installation.target_type,
            },
            "action": "member_removed",
        }
        r = self.post_webhook("organization", payload)
        assert r.status_code == 200
        sync.assert_called_once()

    @mock.patch.object(GitHubAppService, "sync")
    def test_organization_renamed(self, sync):
        payload = {
            "installation": {
                "id": self.installation.installation_id,
                "target_id": self.installation.target_id,
                "target_type": self.installation.target_type,
            },
            "action": "renamed",
        }
        r = self.post_webhook("organization", payload)
        assert r.status_code == 200
        sync.assert_called_once()

    def test_organization_deleted(self):
        organization_id = 1234
        self.remote_repository.organization = get(
            RemoteOrganization,
            remote_id=str(organization_id),
            name="org",
            vcs_provider=GitHubAppProvider.id,
        )
        self.remote_repository.save()
        payload = {
            "installation": {
                "id": self.installation.installation_id,
                "target_id": self.installation.target_id,
                "target_type": self.installation.target_type,
            },
            "action": "deleted",
            "organization": {
                "id": organization_id,
                "login": "org",
            },
        }
        r = self.post_webhook("organization", payload)
        assert r.status_code == 200
        assert not RemoteOrganization.objects.filter(
            remote_id=str(organization_id)
        ).exists()

        # The organization's repositories are deleted, and their projects notified.
        assert not self.installation.repositories.exists()
        notification = Notification.objects.for_user(self.user, resource=self.project).get()
        assert notification.message_id == MESSAGE_OAUTH_GITHUB_APP_REPOSITORY_ACCESS_LOST

    def test_organization_member_invited(self):
        payload = {
            "installation": {
                "id": self.installation.installation_id,
                "target_id": self.installation.target_id,
                "target_type": self.installation.target_type,
            },
            "action": "member_invited",
        }
        r = self.post_webhook("organization", payload)
        assert r.status_code == 200

    @mock.patch.object(GitHubAppService, "update_or_create_repositories")
    def test_member_added(self, update_or_create_repositories):
        payload = {
            "installation": {
                "id": self.installation.installation_id,
                "target_id": self.installation.target_id,
                "target_type": self.installation.target_type,
            },
            "action": "added",
            "repository": {
                "id": self.remote_repository.remote_id,
                "full_name": self.remote_repository.full_name,
            },
        }
        r = self.post_webhook("member", payload)
        assert r.status_code == 200
        update_or_create_repositories.assert_called_once_with(
            [self.remote_repository.remote_id]
        )

    @mock.patch.object(GitHubAppService, "update_or_create_repositories")
    def test_member_edited(self, update_or_create_repositories):
        payload = {
            "installation": {
                "id": self.installation.installation_id,
                "target_id": self.installation.target_id,
                "target_type": self.installation.target_type,
            },
            "action": "edited",
            "repository": {
                "id": self.remote_repository.remote_id,
                "full_name": self.remote_repository.full_name,
            },
        }
        r = self.post_webhook("member", payload)
        assert r.status_code == 200
        update_or_create_repositories.assert_called_once_with(
            [self.remote_repository.remote_id]
        )

    @mock.patch.object(GitHubAppService, "update_or_create_repositories")
    def test_member_removed(self, update_or_create_repositories):
        payload = {
            "installation": {
                "id": self.installation.installation_id,
                "target_id": self.installation.target_id,
                "target_type": self.installation.target_type,
            },
            "action": "removed",
            "repository": {
                "id": self.remote_repository.remote_id,
                "full_name": self.remote_repository.full_name,
            },
        }
        r = self.post_webhook("member", payload)
        assert r.status_code == 200
        update_or_create_repositories.assert_called_once_with(
            [self.remote_repository.remote_id]
        )

    def test_github_app_authorization(self):
        payload = {
            "action": "revoked",
            "sender": {
                "login": "user",
            },
        }
        r = self.post_webhook("github_app_authorization", payload)
        assert r.status_code == 200


class TestGitHubAppWebhookWithAutomationRules(TestCase):
    """Tests for webhook filtering with AutomationRule."""

    def setUp(self):
        self.user = get(User)
        self.project = get(Project, users=[self.user], default_branch="main")
        self.version_latest = self.project.versions.get(slug=LATEST)
        self.version_main = get(
            Version, project=self.project, verbose_name="main", type=BRANCH, active=True
        )
        self.socialaccount = get(
            SocialAccount, user=self.user, provider=GitHubAppProvider.id
        )
        self.installation = get(
            GitHubAppInstallation,
            installation_id=1111,
            target_id=1111,
            target_type=GitHubAccountType.USER,
        )
        self.remote_repository = get(
            RemoteRepository,
            remote_id="1234",
            name="repo",
            full_name="user/repo",
            vcs_provider=GitHubAppProvider.id,
            github_app_installation=self.installation,
        )
        self.project.remote_repository = self.remote_repository
        self.project.save()
        self.url = reverse("github_app_webhook")

    def post_webhook(self, event, payload):
        headers = {
            GITHUB_EVENT_HEADER: event,
            GITHUB_SIGNATURE_HEADER: get_signature(payload),
        }
        return self.client.post(
            self.url, data=payload, content_type="application/json", headers=headers
        )

    @mock.patch("readthedocs.builds.automation_actions.trigger_build")
    def test_push_branch_with_matching_webhook_rule(self, trigger_build):
        """Test that push triggers build when AutomationRule matches."""

        # Create a webhook automation rule that matches docs files
        rule = get(
            AutomationRule,
            project=self.project,
            priority=0,
            version_predefined_match_pattern=ALL_VERSIONS,
            webhook_files_match_pattern=["docs/*.rst"],
            action=AutomationRule.TRIGGER_BUILD_ACTION,
            version_types=[BRANCH],
        )

        payload = {
            "installation": {
                "id": self.installation.installation_id,
                "target_id": self.installation.target_id,
                "target_type": self.installation.target_type,
            },
            "created": False,
            "deleted": False,
            "ref": "refs/heads/main",
            "repository": {
                "id": self.remote_repository.remote_id,
                "full_name": self.remote_repository.full_name,
            },
            "head_commit": {
                "message": "Update docs",
            },
            "commits": [
                {
                    "added": ["docs/index.rst"],
                    "modified": [],
                    "removed": [],
                }
            ],
        }
        r = self.post_webhook("push", payload)
        assert r.status_code == 200

        # Should trigger build because docs/index.rst matches docs/*.rst
        assert trigger_build.call_count >= 1

    @mock.patch("readthedocs.builds.automation_actions.trigger_build")
    def test_push_branch_with_non_matching_webhook_rule(self, trigger_build):
        """Test that push does not trigger build when AutomationRule doesn't match."""

        # Create a webhook automation rule that matches docs files
        rule = get(
            AutomationRule,
            project=self.project,
            priority=0,
            version_predefined_match_pattern=ALL_VERSIONS,
            webhook_files_match_pattern=["docs/*.rst"],
            action=AutomationRule.TRIGGER_BUILD_ACTION,
            version_types=[BRANCH],
        )

        payload = {
            "installation": {
                "id": self.installation.installation_id,
                "target_id": self.installation.target_id,
                "target_type": self.installation.target_type,
            },
            "created": False,
            "deleted": False,
            "ref": "refs/heads/main",
            "repository": {
                "id": self.remote_repository.remote_id,
                "full_name": self.remote_repository.full_name,
            },
            "commits": [
                {
                    "added": ["src/code.py"],
                    "modified": [],
                    "removed": [],
                }
            ],
        }
        r = self.post_webhook("push", payload)
        assert r.status_code == 200

        # Should NOT trigger build because src/code.py doesn't match docs/*.rst
        trigger_build.assert_not_called()

    @mock.patch("readthedocs.builds.automation_actions.trigger_build")
    def test_push_branch_with_matching_commit_message_rule(self, trigger_build):
        """Test that push triggers build when commit message pattern matches."""

        get(
            AutomationRule,
            project=self.project,
            priority=0,
            version_predefined_match_pattern=ALL_VERSIONS,
            webhook_commit_message_match_pattern=r"^docs:",
            action=AutomationRule.TRIGGER_BUILD_ACTION,
            version_types=[BRANCH],
        )

        payload = {
            "installation": {
                "id": self.installation.installation_id,
                "target_id": self.installation.target_id,
                "target_type": self.installation.target_type,
            },
            "created": False,
            "deleted": False,
            "ref": "refs/heads/main",
            "repository": {
                "id": self.remote_repository.remote_id,
                "full_name": self.remote_repository.full_name,
            },
            "head_commit": {
                "message": "docs: update intro",
            },
            "commits": [
                {
                    "added": ["src/code.py"],
                    "modified": [],
                    "removed": [],
                }
            ],
        }
        r = self.post_webhook("push", payload)
        assert r.status_code == 200

        # Should trigger build because commit message matches '^docs:'
        trigger_build.assert_has_calls(
            [
                mock.call(project=self.project, version=self.version_main, commit=None, from_webhook=True),
                mock.call(project=self.project, version=self.version_latest, commit=None, from_webhook=True),
            ],
            any_order=True,
        )

    @mock.patch("readthedocs.builds.automation_actions.trigger_build")
    def test_push_branch_with_non_matching_version_pattern_rule(self, trigger_build):
        """Test that push does not trigger when version pattern does not match."""

        get(
            AutomationRule,
            project=self.project,
            priority=0,
            version_predefined_match_pattern=CUSTOM_MATCH,
            version_match_pattern=r"^release-.*$",
            webhook_files_match_pattern=["docs/*.rst"],
            action=AutomationRule.TRIGGER_BUILD_ACTION,
            version_types=[BRANCH],
        )

        payload = {
            "installation": {
                "id": self.installation.installation_id,
                "target_id": self.installation.target_id,
                "target_type": self.installation.target_type,
            },
            "created": False,
            "deleted": False,
            "ref": "refs/heads/main",
            "repository": {
                "id": self.remote_repository.remote_id,
                "full_name": self.remote_repository.full_name,
            },
            "head_commit": {
                "message": "docs: update intro",
            },
            "commits": [
                {
                    "added": ["docs/index.rst"],
                    "modified": [],
                    "removed": [],
                }
            ],
        }
        r = self.post_webhook("push", payload)
        assert r.status_code == 200

        # Should NOT trigger because branch 'main' doesn't match '^release-.*$'
        trigger_build.assert_not_called()

    @mock.patch(
        "readthedocs.core.views.hooks.trigger_build", return_value=(None, mock.sentinel.build)
    )
    def test_push_branch_without_webhook_rules(self, trigger_build):
        """Test that push triggers build normally when no AutomationRules exist."""
        # No automation rules - should trigger build as usual
        payload = {
            "installation": {
                "id": self.installation.installation_id,
                "target_id": self.installation.target_id,
                "target_type": self.installation.target_type,
            },
            "created": False,
            "deleted": False,
            "ref": "refs/heads/main",
            "repository": {
                "id": self.remote_repository.remote_id,
                "full_name": self.remote_repository.full_name,
            },
            "commits": [
                {
                    "added": ["src/code.py"],
                    "modified": [],
                    "removed": [],
                }
            ],
        }
        r = self.post_webhook("push", payload)
        assert r.status_code == 200

        # Should trigger build normally (backwards compatibility)
        trigger_build.assert_has_calls(
            [
                mock.call(project=self.project, version=self.version_main, from_webhook=True),
                mock.call(project=self.project, version=self.version_latest, from_webhook=True),
            ],
            any_order=True,
        )

    @mock.patch("readthedocs.builds.automation_actions.trigger_build")
    @requests_mock.Mocker(kw="request")
    def test_pull_request_with_matching_webhook_rule(self, trigger_build, request):
        """Test that PR triggers build when AutomationRule matches."""

        self.project.external_builds_enabled = True
        self.project.save()

        # Create a webhook automation rule for external versions (PRs)
        rule = get(
            AutomationRule,
            project=self.project,
            priority=0,
            version_predefined_match_pattern=ALL_VERSIONS,
            webhook_files_match_pattern=["docs/**"],
            action=AutomationRule.TRIGGER_BUILD_ACTION,
            version_types=[EXTERNAL],
        )

        # Mock the GitHub API call to get PR files
        api_url = "https://api.github.com:443"
        request.post(
            f"{api_url}/app/installations/{self.installation.installation_id}/access_tokens",
            json={
                "token": "ghs_16C7e42F292c6912E7710c838347Ae178B4a",
                "expires_at": "2016-07-11T22:14:10Z",
                "permissions": {"issues": "write", "contents": "read"},
            }
        )
        request.get(
            f"{api_url}/repositories/{self.remote_repository.remote_id}/commits/1234abcd",
            json={
                "commit": {
                    "message": "Update docs",
                },
            }
        )

        request.get(
            f"{api_url}/repositories/{self.remote_repository.remote_id}/pulls/1/files",
            json=[
                {
                    "filename": "docs/index.rst",
                }
            ],
        )

        commit = "1234abcd"
        payload = {
            "installation": {
                "id": self.installation.installation_id,
                "target_id": self.installation.target_id,
                "target_type": self.installation.target_type,
            },
            "action": "opened",
            "pull_request": {
                "number": 1,
                "head": {
                    "ref": "new-feature",
                    "sha": commit,
                },
                "base": {
                    "ref": "main",
                },
                "labels": [
                    {
                        "name": "bug",
                    },
                ],
            },
            "repository": {
                "id": self.remote_repository.remote_id,
                "full_name": self.remote_repository.full_name,
            },
        }
        r = self.post_webhook("pull_request", payload)
        assert r.status_code == 200

        external_version = self.project.versions.get(verbose_name="1", type=EXTERNAL)
        # Should trigger build because docs/index.rst matches docs/**
        trigger_build.assert_called_once_with(
            project=self.project,
            version=external_version,
            commit=commit,
            from_webhook=True,
        )

    @mock.patch("readthedocs.builds.automation_actions.trigger_build")
    @requests_mock.Mocker(kw="request")
    def test_pull_request_with_non_matching_webhook_rule(self, trigger_build, request):
        """Test that PR does not trigger build when AutomationRule doesn't match."""

        self.project.external_builds_enabled = True
        self.project.save()

        # Create a webhook automation rule for external versions (PRs)
        rule = get(
            AutomationRule,
            project=self.project,
            priority=0,
            version_predefined_match_pattern=ALL_VERSIONS,
            webhook_files_match_pattern=["docs/**"],
            action=AutomationRule.TRIGGER_BUILD_ACTION,
            version_types=[EXTERNAL],
        )

        # Mock the GitHub API call to get PR files
        api_url = "https://api.github.com:443"
        request.post(
            f"{api_url}/app/installations/{self.installation.installation_id}/access_tokens",
            json={
                "token": "ghs_16C7e42F292c6912E7710c838347Ae178B4a",
                "expires_at": "2016-07-11T22:14:10Z",
                "permissions": {"issues": "write", "contents": "read"},
            }
        )
        request.get(
            f"{api_url}/repositories/{self.remote_repository.remote_id}/pulls/1/files",
            json=[{"filename": "src/code.py"}],
        )

        payload = {
            "installation": {
                "id": self.installation.installation_id,
                "target_id": self.installation.target_id,
                "target_type": self.installation.target_type,
            },
            "action": "opened",
            "pull_request": {
                "number": 1,
                "head": {
                    "ref": "new-feature",
                    "sha": "1234abcd",
                },
                "base": {
                    "ref": "main",
                },
            },
            "repository": {
                "id": self.remote_repository.remote_id,
                "full_name": self.remote_repository.full_name,
            },
        }
        r = self.post_webhook("pull_request", payload)
        assert r.status_code == 200

        # Should NOT trigger build because src/code.py doesn't match docs/**
        trigger_build.assert_not_called()

    @mock.patch("readthedocs.builds.automation_actions.trigger_build")
    @requests_mock.Mocker(kw="request")
    def test_pull_request_with_matching_labels_rule(self, trigger_build, request):
        """Test that PR triggers build when labels pattern matches."""

        self.project.external_builds_enabled = True
        self.project.save()

        get(
            AutomationRule,
            project=self.project,
            priority=0,
            version_predefined_match_pattern=ALL_VERSIONS,
            webhook_labels_match_pattern=r"docs|bug",
            action=AutomationRule.TRIGGER_BUILD_ACTION,
            version_types=[EXTERNAL],
        )

        api_url = "https://api.github.com:443"
        request.post(
            f"{api_url}/app/installations/{self.installation.installation_id}/access_tokens",
            json={
                "token": "ghs_16C7e42F292c6912E7710c838347Ae178B4a",
                "expires_at": "2016-07-11T22:14:10Z",
                "permissions": {"issues": "write", "contents": "read"},
            },
        )
        request.get(
            f"{api_url}/repositories/{self.remote_repository.remote_id}/pulls/1/files",
            json=[
                {
                    "filename": "src/code.py",
                }
            ],
        )
        request.get(
            f"{api_url}/repositories/{self.remote_repository.remote_id}/commits/1234abcd",
            json={
                "commit": {
                    "message": "regular commit",
                },
            },
        )

        commit = "1234abcd"
        payload = {
            "installation": {
                "id": self.installation.installation_id,
                "target_id": self.installation.target_id,
                "target_type": self.installation.target_type,
            },
            "action": "opened",
            "pull_request": {
                "number": 1,
                "head": {
                    "ref": "new-feature",
                    "sha": commit,
                },
                "base": {
                    "ref": "main",
                },
                "labels": [
                    {
                        "name": "docs",
                    },
                ],
            },
            "repository": {
                "id": self.remote_repository.remote_id,
                "full_name": self.remote_repository.full_name,
            },
        }
        r = self.post_webhook("pull_request", payload)
        assert r.status_code == 200

        external_version = self.project.versions.get(verbose_name="1", type=EXTERNAL)
        trigger_build.assert_called_once_with(
            project=self.project,
            version=external_version,
            commit=commit,
            from_webhook=True,
        )

    @mock.patch("readthedocs.builds.automation_actions.trigger_build")
    @requests_mock.Mocker(kw="request")
    def test_pull_request_combined_filters_require_all_to_match(self, trigger_build, request):
        """Test that PR doesn't trigger when one configured webhook filter fails."""

        self.project.external_builds_enabled = True
        self.project.save()

        get(
            AutomationRule,
            project=self.project,
            priority=0,
            version_predefined_match_pattern=ALL_VERSIONS,
            webhook_files_match_pattern=["docs/**"],
            webhook_labels_match_pattern=r"docs",
            webhook_commit_message_match_pattern=r"^docs:",
            action=AutomationRule.TRIGGER_BUILD_ACTION,
            version_types=[EXTERNAL],
        )

        api_url = "https://api.github.com:443"
        request.post(
            f"{api_url}/app/installations/{self.installation.installation_id}/access_tokens",
            json={
                "token": "ghs_16C7e42F292c6912E7710c838347Ae178B4a",
                "expires_at": "2016-07-11T22:14:10Z",
                "permissions": {"issues": "write", "contents": "read"},
            },
        )
        request.get(
            f"{api_url}/repositories/{self.remote_repository.remote_id}",
            json={
                "url": f"https://api.github.com/repos/{self.remote_repository.full_name}",
            },
        )
        request.get(
            f"{api_url}/repos/{self.remote_repository.full_name}/pulls/1",
            json={
                "url": f"https://api.github.com/repos/{self.remote_repository.full_name}/pulls/1",
            },
        )
        request.get(
            f"{api_url}/repositories/{self.remote_repository.remote_id}/pulls/1",
            json={
                "url": f"https://api.github.com/repos/{self.remote_repository.full_name}/pulls/1",
                "issue_url": f"https://api.github.com/repos/{self.remote_repository.full_name}/issues/1",
            },
        )
        request.get(
            f"{api_url}/repos/{self.remote_repository.full_name}/pulls/1/files",
            json=[
                {
                    "filename": "docs/index.rst",
                }
            ],
        )
        request.get(
            f"{api_url}/repositories/{self.remote_repository.remote_id}/commits/1234abcd",
            json={
                "commit": {
                    "message": "chore: update docs",
                },
            },
        )

        payload = {
            "installation": {
                "id": self.installation.installation_id,
                "target_id": self.installation.target_id,
                "target_type": self.installation.target_type,
            },
            "action": "opened",
            "pull_request": {
                "number": 1,
                "head": {
                    "ref": "new-feature",
                    "sha": "1234abcd",
                },
                "base": {
                    "ref": "main",
                },
                "labels": [
                    {
                        "name": "docs",
                    },
                ],
            },
            "repository": {
                "id": self.remote_repository.remote_id,
                "full_name": self.remote_repository.full_name,
            },
        }
        r = self.post_webhook("pull_request", payload)
        assert r.status_code == 200

        # files + labels match, but commit message does not, so no trigger.
        trigger_build.assert_not_called()

    @mock.patch("readthedocs.oauth.tasks.trigger_build")
    def test_pull_request_without_webhook_rules(self, trigger_build):
        """Test that PR triggers build normally when no AutomationRules exist."""
        self.project.external_builds_enabled = True
        self.project.save()

        payload = {
            "installation": {
                "id": self.installation.installation_id,
                "target_id": self.installation.target_id,
                "target_type": self.installation.target_type,
            },
            "action": "opened",
            "pull_request": {
                "number": 1,
                "head": {
                    "ref": "new-feature",
                    "sha": "1234abcd",
                },
                "base": {
                    "ref": "main",
                },
            },
            "repository": {
                "id": self.remote_repository.remote_id,
                "full_name": self.remote_repository.full_name,
            },
        }
        r = self.post_webhook("pull_request", payload)
        assert r.status_code == 200

        # Should trigger build normally (backwards compatibility)
        external_version = self.project.versions.get(verbose_name="1", type=EXTERNAL)
        trigger_build.assert_called_once_with(
            project=self.project,
            version=external_version,
            commit=external_version.identifier,
            from_webhook=True,
        )

    @mock.patch(
        "readthedocs.core.views.hooks.trigger_build", return_value=(None, mock.sentinel.build)
    )
    def test_push_branch_with_pr_only_webhook_rule(self, trigger_build):
        """Test that a rule for PRs (EXTERNAL) doesn't skip push builds for branches."""
        # Create a webhook automation rule that only matches PRs (EXTERNAL),
        # not branches or tags.
        get(
            AutomationRule,
            project=self.project,
            priority=0,
            version_predefined_match_pattern=ALL_VERSIONS,
            webhook_files_match_pattern=["docs/*.rst"],
            action=AutomationRule.TRIGGER_BUILD_ACTION,
            version_types=[EXTERNAL],
        )

        payload = {
            "installation": {
                "id": self.installation.installation_id,
                "target_id": self.installation.target_id,
                "target_type": self.installation.target_type,
            },
            "created": False,
            "deleted": False,
            "ref": "refs/heads/main",
            "repository": {
                "id": self.remote_repository.remote_id,
                "full_name": self.remote_repository.full_name,
            },
            "commits": [
                {
                    "added": ["src/code.py"],
                    "modified": [],
                    "removed": [],
                }
            ],
        }
        r = self.post_webhook("push", payload)
        assert r.status_code == 200

        # Should trigger build normally since the rule is for PRs only, not branches.
        trigger_build.assert_has_calls(
            [
                mock.call(project=self.project, version=self.version_main, from_webhook=True),
                mock.call(project=self.project, version=self.version_latest, from_webhook=True),
            ],
            any_order=True,
        )

    @mock.patch("readthedocs.oauth.tasks.trigger_build")
    def test_pull_request_with_branch_only_webhook_rule(self, trigger_build):
        """Test that a rule for branches (BRANCH) doesn't skip PR builds."""
        self.project.external_builds_enabled = True
        self.project.save()

        # Create a webhook automation rule that only matches branches, not PRs.
        get(
            AutomationRule,
            project=self.project,
            priority=0,
            version_predefined_match_pattern=ALL_VERSIONS,
            webhook_files_match_pattern=["docs/*.rst"],
            action=AutomationRule.TRIGGER_BUILD_ACTION,
            version_types=[BRANCH],
        )

        payload = {
            "installation": {
                "id": self.installation.installation_id,
                "target_id": self.installation.target_id,
                "target_type": self.installation.target_type,
            },
            "action": "opened",
            "pull_request": {
                "number": 1,
                "head": {
                    "ref": "new-feature",
                    "sha": "1234abcd",
                },
                "base": {
                    "ref": "main",
                },
            },
            "repository": {
                "id": self.remote_repository.remote_id,
                "full_name": self.remote_repository.full_name,
            },
        }
        r = self.post_webhook("pull_request", payload)
        assert r.status_code == 200

        # Should trigger build normally since the rule is for branches only, not PRs.
        external_version = self.project.versions.get(verbose_name="1", type=EXTERNAL)
        trigger_build.assert_called_once_with(
            project=self.project,
            version=external_version,
            commit=external_version.identifier,
            from_webhook=True,
        )
