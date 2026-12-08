import itertools

import django_dynamic_fixture as fixture
import pytest
from django.contrib.auth.models import AnonymousUser
from django.contrib.auth.models import User
from rest_framework.test import APIClient

from readthedocs.builds.constants import BRANCH
from readthedocs.builds.constants import EXTERNAL
from readthedocs.builds.models import Build
from readthedocs.builds.models import BuildCommandResult
from readthedocs.builds.models import Version
from readthedocs.projects.constants import PRIVATE
from readthedocs.projects.constants import PUBLIC
from readthedocs.projects.models import Project


PRIVACY_LEVELS = (PUBLIC, PRIVATE)


@pytest.mark.django_db
class TestBuildCommandsPrivacy:
    """
    A build command must be visible over API v2 if and only if its build is.

    Build commands are nested in the build response,
    the command endpoint must not expose them when the build is hidden.
    """

    @pytest.fixture(autouse=True)
    def setup(self, settings):
        settings.ALLOW_PRIVATE_REPOS = True

        self.member = fixture.get(User)
        self.other_user = fixture.get(User)
        self.superuser = fixture.get(User, is_superuser=True, is_staff=True)

        self.commands = []
        for project_privacy, external_builds_privacy in itertools.product(
            PRIVACY_LEVELS, PRIVACY_LEVELS
        ):
            project = fixture.get(
                Project,
                privacy_level=project_privacy,
                external_builds_privacy_level=external_builds_privacy,
                users=[self.member],
            )
            for version_type, version_privacy in itertools.product(
                (BRANCH, EXTERNAL), PRIVACY_LEVELS
            ):
                version = fixture.get(
                    Version,
                    project=project,
                    type=version_type,
                    privacy_level=version_privacy,
                )
                build = fixture.get(Build, project=project, version=version)
                command = fixture.get(BuildCommandResult, build=build)
                self.commands.append(command)

    def _client(self, user):
        client = APIClient()
        if user.is_authenticated:
            client.force_authenticate(user=user)
        return client

    def _users(self):
        return {
            "anonymous": AnonymousUser(),
            "other_user": self.other_user,
            "member": self.member,
            "superuser": self.superuser,
        }

    @pytest.mark.parametrize(
        "user_type", ["anonymous", "other_user", "member", "superuser"]
    )
    def test_command_detail_matches_build_detail(self, user_type):
        user = self._users()[user_type]
        client = self._client(user)

        statuses = set()
        for command in self.commands:
            build = command.build
            build_response = client.get(f"/api/v2/build/{build.pk}/")
            command_response = client.get(f"/api/v2/command/{command.pk}/")
            assert build_response.status_code in (200, 404)
            assert command_response.status_code == build_response.status_code, (
                f"{user_type}: build {build_response.status_code}, "
                f"command {command_response.status_code} "
                f"(project={build.project.privacy_level}, "
                f"external_builds={build.project.external_builds_privacy_level}, "
                f"version={build.version.type}/{build.version.privacy_level})"
            )
            statuses.add(build_response.status_code)

        if user_type in ("anonymous", "other_user"):
            # Make sure the matrix covers both visible and hidden builds.
            assert statuses == {200, 404}
        else:
            assert statuses == {200}

    @pytest.mark.parametrize(
        "user_type", ["anonymous", "other_user", "member", "superuser"]
    )
    def test_command_list_matches_build_list(self, user_type):
        user = self._users()[user_type]
        client = self._client(user)

        # The listing endpoints are enabled when ALLOW_PRIVATE_REPOS is True.
        build_response = client.get("/api/v2/build/", {"limit": 100})
        command_response = client.get("/api/v2/command/", {"limit": 100})
        assert build_response.status_code == 200
        assert command_response.status_code == 200

        visible_builds = {build["id"] for build in build_response.data["results"]}
        builds_from_commands = {
            command["build"] for command in command_response.data["results"]
        }
        assert builds_from_commands == visible_builds
