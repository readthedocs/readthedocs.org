import io
import json
from unittest import mock

import django_dynamic_fixture as fixture
from django.test import override_settings
from django.urls import reverse

from readthedocs.builds.constants import EXTERNAL
from readthedocs.builds.models import Build
from readthedocs.projects.constants import PRIVATE
from readthedocs.projects.constants import PUBLIC
from readthedocs.subscriptions.constants import TYPE_CONCURRENT_BUILDS
from readthedocs.subscriptions.products import RTDProductFeature

from .mixins import APIEndpointMixin


@override_settings(
    RTD_ALLOW_ORGANIZATIONS=False,
    ALLOW_PRIVATE_REPOS=False,
    RTD_DEFAULT_FEATURES=dict([RTDProductFeature(TYPE_CONCURRENT_BUILDS, value=4).to_item()]),
)
@mock.patch("readthedocs.projects.tasks.builds.update_docs_task", mock.MagicMock())
class BuildsEndpointTests(APIEndpointMixin):
    def test_projects_builds_list_anonymous_user(self):
        url = reverse(
            "projects-builds-list",
            kwargs={
                "parent_lookup_project__slug": self.project.slug,
            },
        )
        expected_response = self._get_response_dict("projects-builds-list")
        expected_empty_response = self._get_response_dict("projects-list-empty")

        self.client.logout()

        # Project and version are public.
        response = self.client.get(url)
        self.assertEqual(response.status_code, 200)
        self.assertDictEqual(response.json(), expected_response)

        # Project is private, version is public.
        self.project.privacy_level = PRIVATE
        self.project.save()
        self.version.privacy_level = PUBLIC
        self.version.save()
        response = self.client.get(url)
        self.assertEqual(response.status_code, 200)
        self.assertDictEqual(response.json(), expected_empty_response)

        # Project and version are private.
        self.project.privacy_level = PRIVATE
        self.project.save()
        self.version.privacy_level = PRIVATE
        self.version.save()
        response = self.client.get(url)
        self.assertEqual(response.status_code, 200)
        self.assertDictEqual(response.json(), expected_empty_response)

        # Project is public, but version is private.
        self.project.privacy_level = PUBLIC
        self.project.save()
        self.version.privacy_level = PRIVATE
        self.version.save()
        response = self.client.get(url)
        self.assertEqual(response.status_code, 200)
        self.assertDictEqual(response.json(), expected_empty_response)

    def test_projects_builds_list(self):
        url = reverse(
            "projects-builds-list",
            kwargs={
                "parent_lookup_project__slug": self.project.slug,
            },
        )
        expected_response = self._get_response_dict("projects-builds-list")

        self.client.logout()
        self.client.credentials(HTTP_AUTHORIZATION=f"Token {self.token.key}")

        # Project and version are public.
        response = self.client.get(url)
        self.assertEqual(response.status_code, 200)
        self.assertDictEqual(response.json(), expected_response)

        # Project is private, version is public.
        self.project.privacy_level = PRIVATE
        self.project.save()
        self.version.privacy_level = PUBLIC
        self.version.save()
        response = self.client.get(url)
        self.assertEqual(response.status_code, 200)
        self.assertDictEqual(response.json(), expected_response)

        # Project and version are private.
        self.project.privacy_level = PRIVATE
        self.project.save()
        self.version.privacy_level = PRIVATE
        self.version.save()
        response = self.client.get(url)
        self.assertEqual(response.status_code, 200)
        self.assertDictEqual(response.json(), expected_response)

        # Project is public, but version is private.
        self.project.privacy_level = PUBLIC
        self.project.save()
        self.version.privacy_level = PRIVATE
        self.version.save()
        response = self.client.get(url)
        self.assertEqual(response.status_code, 200)
        self.assertDictEqual(response.json(), expected_response)

    def test_projects_builds_list_other_user(self):
        url = reverse(
            "projects-builds-list",
            kwargs={
                "parent_lookup_project__slug": self.project.slug,
            },
        )
        expected_response = self._get_response_dict("projects-builds-list")
        expected_empty_response = self._get_response_dict("projects-list-empty")

        self.client.logout()
        self.client.credentials(HTTP_AUTHORIZATION=f"Token {self.others_token.key}")

        # Project and version are public.
        response = self.client.get(url)
        self.assertEqual(response.status_code, 200)
        self.assertDictEqual(response.json(), expected_response)

        # Project is private, version is public.
        self.project.privacy_level = PRIVATE
        self.project.save()
        self.version.privacy_level = PUBLIC
        self.version.save()
        response = self.client.get(url)
        self.assertEqual(response.status_code, 200)
        self.assertDictEqual(response.json(), expected_empty_response)

        # Project and version are private.
        self.project.privacy_level = PRIVATE
        self.project.save()
        self.version.privacy_level = PRIVATE
        self.version.save()
        response = self.client.get(url)
        self.assertEqual(response.status_code, 200)
        self.assertDictEqual(response.json(), expected_empty_response)

        # Project is public, but version is private.
        self.project.privacy_level = PUBLIC
        self.project.save()
        self.version.privacy_level = PRIVATE
        self.version.save()
        response = self.client.get(url)
        self.assertEqual(response.status_code, 200)
        self.assertDictEqual(response.json(), expected_empty_response)

    def test_projects_builds_detail_anoymous_user(self):
        url = reverse(
            "projects-builds-detail",
            kwargs={
                "parent_lookup_project__slug": self.project.slug,
                "build_pk": self.build.pk,
            },
        )
        expected_response = self._get_response_dict("projects-builds-detail")

        self.client.logout()

        # Project and version are public.
        response = self.client.get(url)
        self.assertEqual(response.status_code, 200)
        self.assertDictEqual(response.json(), expected_response)

        # Project is private, version is public.
        self.project.privacy_level = PRIVATE
        self.project.save()
        self.version.privacy_level = PUBLIC
        self.version.save()
        response = self.client.get(url)
        self.assertEqual(response.status_code, 404)

        # Project and version are private.
        self.project.privacy_level = PRIVATE
        self.project.save()
        self.version.privacy_level = PRIVATE
        self.version.save()
        response = self.client.get(url)
        self.assertEqual(response.status_code, 404)

        # Project is public, but version is private.
        self.project.privacy_level = PUBLIC
        self.project.save()
        self.version.privacy_level = PRIVATE
        self.version.save()
        response = self.client.get(url)
        self.assertEqual(response.status_code, 404)

    def test_projects_builds_detail(self):
        url = reverse(
            "projects-builds-detail",
            kwargs={
                "parent_lookup_project__slug": self.project.slug,
                "build_pk": self.build.pk,
            },
        )
        expected_response = self._get_response_dict("projects-builds-detail")

        self.client.logout()
        self.client.credentials(HTTP_AUTHORIZATION=f"Token {self.token.key}")

        # Project and version are public.
        response = self.client.get(url)
        self.assertEqual(response.status_code, 200)
        self.assertDictEqual(response.json(), expected_response)

        # Project is private, version is public.
        self.project.privacy_level = PRIVATE
        self.project.save()
        self.version.privacy_level = PUBLIC
        self.version.save()
        response = self.client.get(url)
        self.assertEqual(response.status_code, 200)
        self.assertDictEqual(response.json(), expected_response)

        # Project and version are private.
        self.project.privacy_level = PRIVATE
        self.project.save()
        self.version.privacy_level = PRIVATE
        self.version.save()
        response = self.client.get(url)
        self.assertEqual(response.status_code, 200)
        self.assertDictEqual(response.json(), expected_response)

        # Project is public, but version is private.
        self.project.privacy_level = PUBLIC
        self.project.save()
        self.version.privacy_level = PRIVATE
        self.version.save()
        response = self.client.get(url)
        self.assertEqual(response.status_code, 200)
        self.assertDictEqual(response.json(), expected_response)

    def test_projects_builds_detail_expand_config(self):
        # ``config`` is always included now, but ``?expand=config`` must keep working.
        url = reverse(
            "projects-builds-detail",
            kwargs={
                "parent_lookup_project__slug": self.project.slug,
                "build_pk": self.build.pk,
            },
        )
        response = self.client.get(f"{url}?expand=config")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["config"], {"property": "test value"})

    def test_projects_builds_list_expand_config(self):
        url = reverse(
            "projects-builds-list",
            kwargs={
                "parent_lookup_project__slug": self.project.slug,
            },
        )
        response = self.client.get(f"{url}?expand=config")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            response.json()["results"][0]["config"],
            {"property": "test value"},
        )

    @override_settings(RTD_SAVE_BUILD_COMMANDS_TO_STORAGE=True)
    @mock.patch("readthedocs.builds.utils.build_commands_storage")
    def test_projects_builds_list_does_not_include_commands(
        self,
        build_commands_storage,
    ):
        self.build.commands.create(
            command="python -m sphinx",
            description="Build docs",
            output="Done",
            exit_code=0,
        )
        self.build.cold_storage = True
        self.build.save()
        url = reverse(
            "projects-builds-list",
            kwargs={
                "parent_lookup_project__slug": self.project.slug,
            },
        )
        response = self.client.get(url, {"expand": "commands"})
        self.assertEqual(response.status_code, 200)
        build = response.json()["results"][0]
        self.assertNotIn("commands", build)
        self.assertEqual(build["config"], {"property": "test value"})
        build_commands_storage.exists.assert_not_called()

    def test_projects_builds_list_queries(self):
        # The number of queries must not depend on the number of builds:
        # count, builds (with project, version and config ``select_related``),
        # and the superproject and canonical domain lookups done by the resolver
        # (cached per project).
        for _ in range(5):
            fixture.get(
                Build,
                version=self.version,
                project=self.project,
                state="finished",
                success=True,
                commit="a1b2c3",
            )
        url = reverse(
            "projects-builds-list",
            kwargs={
                "parent_lookup_project__slug": self.project.slug,
            },
        )
        with self.assertNumQueries(4):
            response = self.client.get(url)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(len(response.json()["results"]), 6)

    def test_projects_builds_detail_includes_build_metadata_and_commands(self):
        self.build.commands.create(
            command="python -m sphinx",
            description="Build docs",
            output="Done",
            exit_code=0,
        )
        url = reverse(
            "projects-builds-detail",
            kwargs={
                "parent_lookup_project__slug": self.project.slug,
                "build_pk": self.build.pk,
            },
        )
        response = self.client.get(url, {"expand": "commands"})
        self.assertEqual(response.status_code, 200)
        data = response.json()
        self.assertEqual(
            data["urls"]["documentation"],
            "http://project.readthedocs.io/en/v1.0/",
        )
        self.assertEqual(
            data["urls"]["commit"],
            "https://github.com/rtfd/project/commit/a1b2c3",
        )
        self.assertEqual(len(data["commands"]), 1)
        self.assertEqual(data["commands"][0]["command"], "python -m sphinx")

    @override_settings(RTD_SAVE_BUILD_COMMANDS_TO_STORAGE=True)
    @mock.patch("readthedocs.builds.utils.build_commands_storage")
    def test_projects_builds_detail_reads_commands_from_cold_storage(
        self,
        build_commands_storage,
    ):
        self.build.commands.create(
            command="db command",
            description="Build docs",
            output="DB output",
            exit_code=0,
        )
        self.build.cold_storage = True
        self.build.save()

        storage_commands = [
            {
                "id": 10,
                "build": self.build.pk,
                "command": "storage command",
                "description": "Build docs",
                "output": "Storage output",
                "exit_code": 0,
                "start_time": None,
                "end_time": None,
                "run_time": 0,
            },
        ]
        build_commands_storage.exists.return_value = True
        build_commands_storage.open.return_value = io.StringIO(json.dumps(storage_commands))

        url = reverse(
            "projects-builds-detail",
            kwargs={
                "parent_lookup_project__slug": self.project.slug,
                "build_pk": self.build.pk,
            },
        )
        response = self.client.get(url, {"expand": "commands"})
        self.assertEqual(response.status_code, 200)
        commands = response.json()["commands"]
        self.assertEqual(len(commands), 1)
        self.assertEqual(commands[0]["command"], "storage command")
        self.assertEqual(commands[0]["output"], "Storage output")
        self.assertNotIn("build", commands[0])
        self.assertNotIn("description", commands[0])
        build_commands_storage.exists.assert_called_once_with(self.build.storage_path)

    @override_settings(RTD_SAVE_BUILD_COMMANDS_TO_STORAGE=True)
    @mock.patch("readthedocs.builds.utils.build_commands_storage")
    def test_projects_builds_detail_does_not_include_commands_by_default(
        self,
        build_commands_storage,
    ):
        self.build.cold_storage = True
        self.build.save()
        url = reverse(
            "projects-builds-detail",
            kwargs={
                "parent_lookup_project__slug": self.project.slug,
                "build_pk": self.build.pk,
            },
        )
        response = self.client.get(url)
        assert response.status_code == 200
        assert "commands" not in response.json()
        build_commands_storage.exists.assert_not_called()

    def test_projects_builds_detail_other_user(self):
        url = reverse(
            "projects-builds-detail",
            kwargs={
                "parent_lookup_project__slug": self.project.slug,
                "build_pk": self.build.pk,
            },
        )
        expected_response = self._get_response_dict("projects-builds-detail")
        self.client.logout()
        self.client.credentials(HTTP_AUTHORIZATION=f"Token {self.others_token.key}")

        # Project and version are public.
        response = self.client.get(url)
        self.assertEqual(response.status_code, 200)
        self.assertDictEqual(response.json(), expected_response)

        # Project is private, version is public.
        self.project.privacy_level = PRIVATE
        self.project.save()
        self.version.privacy_level = PUBLIC
        self.version.save()
        response = self.client.get(url)
        self.assertEqual(response.status_code, 404)

        # Project and version are private.
        self.project.privacy_level = PRIVATE
        self.project.save()
        self.version.privacy_level = PRIVATE
        self.version.save()
        response = self.client.get(url)
        self.assertEqual(response.status_code, 404)

        # Project is public, but version is private.
        self.project.privacy_level = PUBLIC
        self.project.save()
        self.version.privacy_level = PRIVATE
        self.version.save()
        response = self.client.get(url)
        self.assertEqual(response.status_code, 404)

    def test_projects_versions_builds_list_post(self):
        url = reverse(
            "projects-versions-builds-list",
            kwargs={
                "parent_lookup_project__slug": self.project.slug,
                "parent_lookup_version__slug": self.version.slug,
            },
        )

        self.client.logout()
        response = self.client.post(url)
        self.assertEqual(response.status_code, 401)

        self.client.credentials(HTTP_AUTHORIZATION=f"Token {self.others_token.key}")
        response = self.client.post(url)
        self.assertEqual(response.status_code, 403)

        self.client.credentials(HTTP_AUTHORIZATION=f"Token {self.token.key}")
        self.assertEqual(self.project.builds.count(), 1)
        response = self.client.post(url)
        self.assertEqual(response.status_code, 202)
        self.assertEqual(self.project.builds.count(), 2)

        response_json = response.json()
        response_json["build"]["created"] = "2019-04-29T14:00:00Z"
        self.assertDictEqual(
            response_json,
            self._get_response_dict("projects-versions-builds-list_POST"),
        )

    def test_external_version_projects_versions_builds_list_post(self):
        """Build starts using last commit against external version."""
        self.version.type = EXTERNAL
        self.build.commit = "d4e5f6"
        self.version.save()
        self.build.save()
        url = reverse(
            "projects-versions-builds-list",
            kwargs={
                "parent_lookup_project__slug": self.project.slug,
                "parent_lookup_version__slug": self.version.slug,
            },
        )

        self.client.credentials(HTTP_AUTHORIZATION=f"Token {self.token.key}")
        self.assertEqual(self.project.builds.count(), 1)
        response = self.client.post(url)
        self.assertEqual(response.status_code, 202)
        self.assertEqual(self.project.builds.count(), 2)

        response_json = response.json()
        response_json["build"]["created"] = "2019-04-29T14:00:00Z"
        expected = self._get_response_dict("projects-versions-builds-list_POST")
        expected["build"]["commit"] = "d4e5f6"
        expected["build"]["urls"]["documentation"] = (
            "http://project--v1.0.external-builds.readthedocs.io/en/v1.0/"
        )
        expected["build"]["urls"]["commit"] = "https://github.com/rtfd/project/pull/v1.0/commits/d4e5f6"
        expected["version"]["type"] = "external"
        expected["version"]["urls"]["documentation"] = (
            "http://project--v1.0.external-builds.readthedocs.io/en/v1.0/"
        )
        expected["version"]["urls"]["vcs"] = "https://github.com/rtfd/project/pull/v1.0"
        self.assertDictEqual(response_json, expected)

    def test_projects_builds_notifications_list_anonymous_user(self):
        url = reverse(
            "projects-builds-notifications-list",
            kwargs={
                "parent_lookup_project__slug": self.project.slug,
                "parent_lookup_build__id": self.build.pk,
            },
        )
        expected_response = self._get_response_dict("projects-builds-notifications-list")

        self.client.logout()

        # Project and version are public.
        response = self.client.get(url)
        self.assertEqual(response.status_code, 200)
        self.assertDictEqual(response.json(), expected_response)

        # Project is private, version is public.
        self.project.privacy_level = PRIVATE
        self.project.save()
        self.version.privacy_level = PUBLIC
        self.version.save()
        response = self.client.get(url)
        self.assertEqual(response.status_code, 404)

        # Project and version are private.
        self.project.privacy_level = PRIVATE
        self.project.save()
        self.version.privacy_level = PRIVATE
        self.version.save()
        response = self.client.get(url)
        self.assertEqual(response.status_code, 404)

        # Project is public, but version is private.
        self.project.privacy_level = PUBLIC
        self.project.save()
        self.version.privacy_level = PRIVATE
        self.version.save()
        response = self.client.get(url)
        self.assertEqual(response.status_code, 404)

    def test_projects_builds_notifications_list(self):
        url = reverse(
            "projects-builds-notifications-list",
            kwargs={
                "parent_lookup_project__slug": self.project.slug,
                "parent_lookup_build__id": self.build.pk,
            },
        )
        expected_response = self._get_response_dict("projects-builds-notifications-list")

        self.client.logout()

        self.client.credentials(HTTP_AUTHORIZATION=f"Token {self.token.key}")
        response = self.client.get(url)

        # Project and version are public.
        self.assertEqual(response.status_code, 200)
        self.assertDictEqual(response.json(), expected_response)

        # Project is private, version is public.
        self.project.privacy_level = PRIVATE
        self.project.save()
        self.version.privacy_level = PUBLIC
        self.version.save()
        response = self.client.get(url)
        self.assertEqual(response.status_code, 200)
        self.assertDictEqual(response.json(), expected_response)

        # Project and version are private.
        self.project.privacy_level = PRIVATE
        self.project.save()
        self.version.privacy_level = PRIVATE
        self.version.save()
        response = self.client.get(url)
        self.assertEqual(response.status_code, 200)
        self.assertDictEqual(response.json(), expected_response)

        # Project is public, but version is private.
        self.project.privacy_level = PUBLIC
        self.project.save()
        self.version.privacy_level = PRIVATE
        self.version.save()
        response = self.client.get(url)
        self.assertEqual(response.status_code, 200)
        self.assertDictEqual(response.json(), expected_response)

    def test_projects_builds_notifications_list_other_user(self):
        url = reverse(
            "projects-builds-notifications-list",
            kwargs={
                "parent_lookup_project__slug": self.project.slug,
                "parent_lookup_build__id": self.build.pk,
            },
        )
        expected_response = self._get_response_dict("projects-builds-notifications-list")
        self.client.logout()
        self.client.credentials(HTTP_AUTHORIZATION=f"Token {self.others_token.key}")

        # Project and version are public.
        response = self.client.get(url)
        self.assertEqual(response.status_code, 200)
        self.assertDictEqual(response.json(), expected_response)

        # Project is private, version is public.
        self.project.privacy_level = PRIVATE
        self.project.save()
        self.version.privacy_level = PUBLIC
        self.version.save()
        response = self.client.get(url)
        self.assertEqual(response.status_code, 404)

        # Project and version are private.
        self.project.privacy_level = PRIVATE
        self.project.save()
        self.version.privacy_level = PRIVATE
        self.version.save()
        response = self.client.get(url)
        self.assertEqual(response.status_code, 404)

        # Project is public, but version is private.
        self.project.privacy_level = PUBLIC
        self.project.save()
        self.version.privacy_level = PRIVATE
        self.version.save()
        response = self.client.get(url)
        self.assertEqual(response.status_code, 404)

        # User can see their own notifications.
        url = reverse(
            "projects-builds-notifications-list",
            kwargs={
                "parent_lookup_project__slug": self.others_project.slug,
                "parent_lookup_build__id": self.others_build.pk,
            },
        )
        response = self.client.get(url)
        self.assertEqual(response.status_code, 200)

        # User can't see notifications from other users through his project.
        url = reverse(
            "projects-builds-notifications-list",
            kwargs={
                "parent_lookup_project__slug": self.others_project.slug,
                "parent_lookup_build__id": self.build.pk,
            },
        )
        response = self.client.get(url)
        self.assertEqual(response.status_code, 404)

    def test_projects_builds_notifications_list_post(self):
        url = reverse(
            "projects-builds-notifications-list",
            kwargs={
                "parent_lookup_project__slug": self.project.slug,
                "parent_lookup_build__id": self.build.pk,
            },
        )

        self.client.logout()
        response = self.client.post(url)
        self.assertEqual(response.status_code, 401)

        self.client.credentials(HTTP_AUTHORIZATION=f"Token {self.token.key}")
        self.assertEqual(self.project.builds.count(), 1)
        response = self.client.post(url)

        # We don't allow POST on this endpoint
        self.assertEqual(response.status_code, 405)

    def test_projects_builds_notifitications_detail_anonymous_user(self):
        url = reverse(
            "projects-builds-notifications-detail",
            kwargs={
                "parent_lookup_project__slug": self.project.slug,
                "parent_lookup_build__id": self.build.pk,
                "notification_pk": self.notification_build.pk,
            },
        )
        expected_response = self._get_response_dict("projects-builds-notifications-detail")
        self.client.logout()

        # Project and version are public.
        response = self.client.get(url)
        self.assertEqual(response.status_code, 200)
        self.assertDictEqual(response.json(), expected_response)

        # Project is private, version is public.
        self.project.privacy_level = PRIVATE
        self.project.save()
        self.version.privacy_level = PUBLIC
        self.version.save()
        response = self.client.get(url)
        self.assertEqual(response.status_code, 404)

        # Project and version are private.
        self.project.privacy_level = PRIVATE
        self.project.save()
        self.version.privacy_level = PRIVATE
        self.version.save()
        response = self.client.get(url)
        self.assertEqual(response.status_code, 404)

        # Project is public, but version is private.
        self.project.privacy_level = PUBLIC
        self.project.save()
        self.version.privacy_level = PRIVATE
        self.version.save()
        response = self.client.get(url)
        self.assertEqual(response.status_code, 404)

    def test_projects_builds_notifitications_detail(self):
        url = reverse(
            "projects-builds-notifications-detail",
            kwargs={
                "parent_lookup_project__slug": self.project.slug,
                "parent_lookup_build__id": self.build.pk,
                "notification_pk": self.notification_build.pk,
            },
        )
        expected_response = self._get_response_dict("projects-builds-notifications-detail")

        self.client.logout()
        self.client.credentials(HTTP_AUTHORIZATION=f"Token {self.token.key}")

        # Project and version are public.
        response = self.client.get(url)
        self.assertEqual(response.status_code, 200)
        self.assertDictEqual(response.json(), expected_response)

        # Project is private, version is public.
        self.project.privacy_level = PRIVATE
        self.project.save()
        self.version.privacy_level = PUBLIC
        self.version.save()
        response = self.client.get(url)
        self.assertEqual(response.status_code, 200)
        self.assertDictEqual(response.json(), expected_response)

        # Project and version are private.
        self.project.privacy_level = PRIVATE
        self.project.save()
        self.version.privacy_level = PRIVATE
        self.version.save()
        response = self.client.get(url)
        self.assertEqual(response.status_code, 200)
        self.assertDictEqual(response.json(), expected_response)

        # Project is public, but version is private.
        self.project.privacy_level = PUBLIC
        self.project.save()
        self.version.privacy_level = PRIVATE
        self.version.save()
        response = self.client.get(url)
        self.assertEqual(response.status_code, 200)
        self.assertDictEqual(response.json(), expected_response)

    def test_projects_builds_notifitications_detail_other_user(self):
        url = reverse(
            "projects-builds-notifications-detail",
            kwargs={
                "parent_lookup_project__slug": self.project.slug,
                "parent_lookup_build__id": self.build.pk,
                "notification_pk": self.notification_build.pk,
            },
        )
        expected_response = self._get_response_dict("projects-builds-notifications-detail")
        self.client.logout()
        self.client.credentials(HTTP_AUTHORIZATION=f"Token {self.others_token.key}")

        # Project and version are public.
        response = self.client.get(url)
        self.assertEqual(response.status_code, 200)
        self.assertDictEqual(response.json(), expected_response)

        # Project is private, version is public.
        self.project.privacy_level = PRIVATE
        self.project.save()
        self.version.privacy_level = PUBLIC
        self.version.save()
        response = self.client.get(url)
        self.assertEqual(response.status_code, 404)

        # Project and version are private.
        self.project.privacy_level = PRIVATE
        self.project.save()
        self.version.privacy_level = PRIVATE
        self.version.save()
        response = self.client.get(url)
        self.assertEqual(response.status_code, 404)

        # Project is public, but version is private.
        self.project.privacy_level = PUBLIC
        self.project.save()
        self.version.privacy_level = PRIVATE
        self.version.save()
        response = self.client.get(url)
        self.assertEqual(response.status_code, 404)

    def test_projects_builds_notifitications_detail_post(self):
        url = reverse(
            "projects-builds-notifications-detail",
            kwargs={
                "parent_lookup_project__slug": self.project.slug,
                "parent_lookup_build__id": self.build.pk,
                "notification_pk": self.notification_build.pk,
            },
        )
        data = {"state": "read"}

        self.client.logout()
        response = self.client.patch(url, data)
        self.assertEqual(response.status_code, 401)

        self.client.credentials(HTTP_AUTHORIZATION=f"Token {self.others_token.key}")
        response = self.client.patch(url, data)
        self.assertEqual(response.status_code, 403)

        self.client.credentials(HTTP_AUTHORIZATION=f"Token {self.token.key}")
        response = self.client.patch(url, data)
        self.assertEqual(response.status_code, 204)
        self.assertEqual(self.build.notifications.first().state, "read")

    def test_projects_builds_detail_polling_is_not_throttled_as_anonymous(self):
        url = reverse(
            "projects-builds-detail",
            kwargs={
                "parent_lookup_project__slug": self.project.slug,
                "build_pk": self.build.pk,
            },
        )
        self.client.logout()

        # The default anonymous rate is 5/minute, polling allows more.
        for _ in range(10):
            response = self.client.get(url)
            assert response.status_code == 200
