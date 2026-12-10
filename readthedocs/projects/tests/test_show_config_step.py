from types import SimpleNamespace
from unittest import mock

from django.contrib.auth.models import User
from django.test import RequestFactory
from django.test import TestCase
from django_dynamic_fixture import get
from github import GithubException

from readthedocs.oauth.constants import GITHUB_APP
from readthedocs.oauth.constants import GITLAB
from readthedocs.oauth.models import GitHubAccountType
from readthedocs.oauth.models import GitHubAppInstallation
from readthedocs.oauth.models import RemoteRepository
from readthedocs.oauth.services import GitHubAppService
from readthedocs.projects.views.private import show_config_step


@mock.patch("readthedocs.projects.views.private.messages")
@mock.patch.object(GitHubAppService, "installation_client", new_callable=mock.PropertyMock)
class ShowConfigStepGitHubAppTests(TestCase):
    def setUp(self):
        self.remote_repository = get(
            RemoteRepository,
            vcs_provider=GITHUB_APP,
            remote_id="1234",
            full_name="user/repo",
            default_branch="main",
            github_app_installation=get(
                GitHubAppInstallation,
                installation_id=1111,
                target_id=1111,
                target_type=GitHubAccountType.USER,
            ),
        )

    def _wizard(self, remote_repository):
        request = RequestFactory().get("/")
        request.user = get(User)
        wizard = mock.Mock(spec=["get_cleaned_data_for_step", "request"])
        wizard.request = request
        wizard.get_cleaned_data_for_step.return_value = {
            "repo": "https://github.com/user/repo",
            "remote_repository": remote_repository,
        }
        return wizard

    def _root_files(self, installation_client, *names):
        gh_repo = installation_client.return_value.get_repo.return_value
        gh_repo.get_contents.return_value = [SimpleNamespace(name=name) for name in names]
        return gh_repo

    def test_config_file_found_skips_config_step(self, installation_client, messages):
        gh_repo = self._root_files(installation_client, "README.md", ".readthedocs.yaml")
        assert show_config_step(self._wizard(self.remote_repository)) is False
        gh_repo.get_contents.assert_called_once_with("", ref="main")
        messages.success.assert_called_once()

    def test_config_file_missing_shows_config_step(self, installation_client, messages):
        self._root_files(installation_client, "README.md", "docs")
        assert show_config_step(self._wizard(self.remote_repository)) is True
        messages.success.assert_not_called()

    def test_api_error_shows_config_step(self, installation_client, messages):
        gh_repo = installation_client.return_value.get_repo.return_value
        gh_repo.get_contents.side_effect = GithubException(500)
        assert show_config_step(self._wizard(self.remote_repository)) is True

    def test_other_providers_show_config_step(self, installation_client, messages):
        self.remote_repository.vcs_provider = GITLAB
        assert show_config_step(self._wizard(self.remote_repository)) is True
        installation_client.assert_not_called()
