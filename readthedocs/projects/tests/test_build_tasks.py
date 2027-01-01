import io
import os
import pathlib
import textwrap
import uuid
from pathlib import Path
from unittest import mock

import django_dynamic_fixture as fixture
from django_dynamic_fixture import get
import pytest
from django.conf import settings
from django.test.utils import override_settings

from readthedocs.allauth.providers.githubapp.provider import GitHubAppProvider
from readthedocs.api.v2.serializers import BuildAdminReadOnlySerializer
from readthedocs.api.v2.serializers import BuildAdminSerializer
from readthedocs.api.v2.serializers import VersionAdminSerializer
from readthedocs.builds.constants import (
    BRANCH,
    BUILD_STATE_FINISHED,
    BUILD_STATUS_FAILURE,
    BUILD_STATUS_SUCCESS,
    EXTERNAL,
)
from readthedocs.builds.models import Build
from readthedocs.config import ALL
from readthedocs.config.config import BuildConfigV2
from readthedocs.config.exceptions import ConfigError
from readthedocs.config.tests.test_config import get_build_config
from readthedocs.doc_builder.exceptions import (
    BuildAlreadyFinished,
    BuildCancelled,
    BuildUserError,
)
from readthedocs.oauth.models import GitHubAccountType, GitHubAppInstallation, RemoteRepository
from readthedocs.oauth.services import GitHubAppService
from readthedocs.projects.exceptions import RepositoryError
from readthedocs.projects.models import EnvironmentVariable, Feature, Project, WebHookEvent
from readthedocs.projects.tasks.builds import sync_repository_task, update_docs_task
from readthedocs.telemetry.models import BuildData

from .mockers import PROJECT_REPOSITORY_PATH, BuildEnvironmentMocker


@pytest.mark.django_db(databases="__all__")
class BuildEnvironmentBase:
    # NOTE: `load_yaml_config` maybe be moved to the setup and assign to self.

    @pytest.fixture(autouse=True)
    def setup(self, requests_mock):
        # Save the reference to query it from inside the test
        self.requests_mock = requests_mock

        self.project = self._get_project()
        self.version = self.project.versions.get(slug="latest")
        self.build = fixture.get(
            Build,
            version=self.version,
            commit="a1b2c3",
        )

        self.mocker = BuildEnvironmentMocker(
            self.project,
            self.version,
            self.build,
            self.requests_mock,
        )
        self.mocker.start()

        yield

        # tearDown
        self.mocker.stop()

    def _get_project(self):
        return fixture.get(
            Project,
            slug="project",
        )

    def _trigger_update_docs_task(self):
        # NOTE: is it possible to replace calling this directly by `trigger_build` instead? :)
        return update_docs_task.delay(
            self.version.pk,
            self.build.pk,
            build_api_key="1234",
            build_commit=self.build.commit,
        )


class TestCustomConfigFile(BuildEnvironmentBase):
    # Relative path to where a custom config file is assumed to exist in repo
    config_file_name = "unique.yaml"

    def _get_project(self):
        return fixture.get(
            Project,
            slug="project",
            readthedocs_yaml_path=self.config_file_name,
        )

    @mock.patch("readthedocs.doc_builder.director.load_yaml_config")
    @mock.patch("readthedocs.doc_builder.director.BuildDirector.build_docs_class")
    def test_config_is_stored(self, build_docs_class, load_yaml_config):
        """Test that a custom config file is stored"""

        # We add the PDF format to this config so we can check that the
        # config file is in use
        config = get_build_config(
            {
                "version": 2,
                "formats": ["pdf"],
                "sphinx": {
                    "configuration": "docs/conf.py",
                },
            },
            source_file=self.config_file_name,
            validate=True,
        )
        load_yaml_config.return_value = config
        build_docs_class.return_value = True  # success

        assert not BuildData.objects.all().exists()

        self._trigger_update_docs_task()

        # Assert that the director tries to load the custom config file
        load_yaml_config.assert_called_once_with(
            version=mock.ANY, readthedocs_yaml_path=self.config_file_name
        )

        # Assert that we are building a PDF, since that is what our custom config file says
        build_docs_class.assert_called_with("sphinx_pdf")

    @mock.patch("readthedocs.core.utils.filesystem.assert_path_is_inside_docroot")
    @mock.patch("readthedocs.doc_builder.director.BuildDirector.build_docs_class")
    def test_config_file_is_loaded(
        self, build_docs_class, assert_path_is_inside_docroot
    ):
        """Test that a custom config file is loaded

        The readthedocs_yaml_path field on Project should be loading the file that we add
        to the repo."""

        # While testing, we are unsure if temporary test files exist in the docroot
        assert_path_is_inside_docroot.return_value = True

        self.mocker.add_file_in_repo_checkout(
            self.config_file_name,
            textwrap.dedent(
                """
                version: 2
                build:
                  os: "ubuntu-22.04"
                  tools:
                    python: "3"
                formats: [pdf]
                sphinx:
                  configuration: docs/conf.py
        """
            ),
        )

        self._trigger_update_docs_task()

        # Assert that we are building a PDF, since that is what our custom config file says
        build_docs_class.assert_called_with("sphinx_pdf")


class TestBuildTask(BuildEnvironmentBase):
    def test_published_build(self):
        build = fixture.get(Build, project=self.project, version=self.version, success=True)
        snapshot = BuildAdminReadOnlySerializer(build).data
        assert snapshot["artifact_formats"] is None
        serializer = VersionAdminSerializer(
            self.version,
            data={"built": True, "build": build.pk, "has_pdf": True},
            partial=True,
        )
        serializer.is_valid(raise_exception=True)
        serializer.save()
        self.version.refresh_from_db()
        assert self.version.build == build
        assert self.version.build.artifact_formats == ["html", "pdf"]

        # The runner reports its final state using the snapshot it took before publishing.
        build.refresh_from_db()
        final = BuildAdminSerializer(
            build,
            data={"state": BUILD_STATE_FINISHED, "artifact_formats": snapshot["artifact_formats"]},
            partial=True,
        )
        final.is_valid(raise_exception=True)
        final.save()
        build.refresh_from_db()
        assert build.state == BUILD_STATE_FINISHED
        assert build.artifact_formats == ["html", "pdf"]

        # A runner that doesn't send a build ID must clear the old reference.
        serializer = VersionAdminSerializer(self.version, data={"built": True}, partial=True)
        serializer.is_valid(raise_exception=True)
        serializer.save()
        self.version.refresh_from_db()
        assert self.version.build is None

    def test_reject_invalid_build(self):
        other = fixture.get(Build, project=self.project, version=None)
        failed = fixture.get(
            Build, project=self.project, version=self.version, state=BUILD_STATE_FINISHED, success=False
        )
        for build in (other, failed):
            serializer = VersionAdminSerializer(
                self.version, data={"built": True, "build": build.pk}, partial=True
            )
            assert not serializer.is_valid()
            assert "build" in serializer.errors


    @pytest.mark.parametrize(
        "formats,builders",
        (
            (["pdf"], ["latex"]),
            (["htmlzip"], ["singlehtml"]),
            (["epub"], ["epub"]),
            (
                ["pdf", "htmlzip", "epub"],
                ["latex", "singlehtml", "epub"],
            ),
            ("all", ["latex", "singlehtml", "epub"]),
        ),
    )
    @mock.patch("readthedocs.doc_builder.director.load_yaml_config")
    @pytest.mark.skip
    def test_build_sphinx_formats(self, load_yaml_config, formats, builders):
        load_yaml_config.return_value = get_build_config(
            {
                "version": 2,
                "formats": formats,
                "sphinx": {
                    "configuration": "docs/conf.py",
                },
            },
            validate=True,
        )

        self._trigger_update_docs_task()

        self.mocker.mocks["environment.run"].assert_any_call(
            mock.call(
                mock.ANY,
                "-m",
                "sphinx",
                "-T",
                "-b",
                "html",
                "-d",
                "_build/doctrees",
                "-D",
                "language=en",
                ".",
                "$READTHEDOCS_OUTPUT/html",
                cwd=mock.ANY,
                bin_path=mock.ANY,
            )
        )

        for builder in builders:
            self.mocker.mocks["environment.run"].assert_any_call(
                mock.call(
                    mock.ANY,
                    "-m",
                    "sphinx",
                    "-T",
                    "-b",
                    builder,
                    "-d",
                    "_build/doctrees",
                    "-D",
                    "language=en",
                    ".",
                    "$READTHEDOCS_OUTPUT/html",
                    cwd=mock.ANY,
                    bin_path=mock.ANY,
                )
            )

    @mock.patch("readthedocs.doc_builder.director.load_yaml_config")
    @mock.patch("readthedocs.doc_builder.director.BuildDirector.build_docs_class")
    def test_build_formats_only_html_for_external_versions(
        self, build_docs_class, load_yaml_config
    ):
        load_yaml_config.return_value = get_build_config(
            {
                "version": 2,
                "formats": "all",
            },
            validate=True,
        )
        build_docs_class.return_value = True

        # Make the version external
        self.version.type = EXTERNAL
        self.version.save()

        self._trigger_update_docs_task()

        build_docs_class.assert_called_once_with("sphinx")  # HTML builder

    def _mock_external_version_with_base_commit(self, base_commit="base123"):
        self.version.type = EXTERNAL
        self.version.save()
        self.requests_mock.get(
            f"{settings.SLUMBER_API_HOST}/api/v2/version/{self.version.pk}/",
            json={**VersionAdminSerializer(self.version).data, "base_commit": base_commit},
            headers={"Content-Type": "application/json"},
        )

    def _build_patch_payloads(self):
        return [
            request.json()
            for request in self.requests_mock.request_history
            if request._request.method == "PATCH"
            and request.path == f"/api/v2/build/{self.build.pk}/"
        ]

    @mock.patch("readthedocs.doc_builder.director.load_yaml_config")
    @mock.patch("readthedocs.doc_builder.director.BuildDirector.build_docs_class")
    def test_build_reports_the_base_commit_when_the_pr_merged_it_in(
        self, build_docs_class, load_yaml_config
    ):
        load_yaml_config.return_value = get_build_config({"version": 2}, validate=True)
        build_docs_class.return_value = True
        self._mock_external_version_with_base_commit()
        # ``git merge-base --is-ancestor`` exits 0: the base commit is in the PR's history.
        self.mocker.mocks["git.Backend.run"].return_value = (0, "", "")

        self._trigger_update_docs_task()

        assert self._build_patch_payloads()[-1]["base_commit"] == "base123"

    @mock.patch("readthedocs.doc_builder.director.load_yaml_config")
    @mock.patch("readthedocs.doc_builder.director.BuildDirector.build_docs_class")
    def test_build_skips_the_base_commit_when_the_pr_did_not_merge_it_in(
        self, build_docs_class, load_yaml_config
    ):
        load_yaml_config.return_value = get_build_config({"version": 2}, validate=True)
        build_docs_class.return_value = True
        self._mock_external_version_with_base_commit()
        # Exit 1: not an ancestor. Stay pinned.
        self.mocker.mocks["git.Backend.run"].return_value = (1, "", "")

        self._trigger_update_docs_task()

        assert all("base_commit" not in payload for payload in self._build_patch_payloads())

    @mock.patch("readthedocs.projects.tasks.builds.UpdateDocsTask.sync_versions")
    @mock.patch("readthedocs.doc_builder.director.load_yaml_config")
    def test_sync_versions_called_for_internal_versions(self, load_yaml_config, sync_versions):
        load_yaml_config.return_value = get_build_config({}, validate=True)

        self.version.type = BRANCH
        self.version.save()

        self._trigger_update_docs_task()
        sync_versions.assert_called_once()

    @mock.patch("readthedocs.projects.tasks.builds.UpdateDocsTask.sync_versions")
    @mock.patch("readthedocs.doc_builder.director.load_yaml_config")
    def test_sync_versions_not_called_for_external_versions(self, load_yaml_config, sync_versions):
        load_yaml_config.return_value = get_build_config({}, validate=True)

        self.version.type = EXTERNAL
        self.version.save()

        self._trigger_update_docs_task()
        sync_versions.assert_not_called()

    @mock.patch("readthedocs.doc_builder.director.BuildDirector.run_build_job")
    @mock.patch("readthedocs.projects.tasks.builds.UpdateDocsTask.sync_versions")
    @mock.patch("readthedocs.doc_builder.director.load_yaml_config")
    def test_post_checkout_runs_after_sync_versions(
        self, load_yaml_config, sync_versions, run_build_job
    ):
        load_yaml_config.return_value = get_build_config({}, validate=True)

        # Attach both mocks to a single parent to record the order of the calls.
        manager = mock.Mock()
        manager.attach_mock(sync_versions, "sync_versions")
        manager.attach_mock(run_build_job, "run_build_job")

        self._trigger_update_docs_task()

        calls = manager.mock_calls
        sync_versions_index = calls.index(mock.call.sync_versions(mock.ANY))
        post_checkout_index = calls.index(mock.call.run_build_job("post_checkout"))
        assert sync_versions_index < post_checkout_index

    @mock.patch("readthedocs.doc_builder.director.load_yaml_config")
    @mock.patch("readthedocs.doc_builder.director.BuildDirector.build_docs_class")
    def test_build_respects_formats_mkdocs(self, build_docs_class, load_yaml_config):
        load_yaml_config.return_value = get_build_config(
            {
                "version": 2,
                "mkdocs": {
                    "configuration": "mkdocs.yml",
                },
                "formats": ["epub", "pdf"],
            },
            validate=True,
        )

        self._trigger_update_docs_task()

        build_docs_class.assert_called_once_with("mkdocs")  # HTML builder

    @override_settings(DOCROOT=f"{PROJECT_REPOSITORY_PATH}/")
    @mock.patch("readthedocs.doc_builder.director.load_yaml_config")
    def test_build_updates_documentation_type(self, load_yaml_config):
        assert self.version.documentation_type == "sphinx"
        load_yaml_config.return_value = get_build_config(
            {
                "version": 2,
                "mkdocs": {
                    "configuration": "mkdocs.yml",
                },
                "formats": ["epub", "pdf"],
            },
            validate=True,
        )

        # Create the artifact paths, so that `store_build_artifacts`
        # properly runs: https://github.com/readthedocs/readthedocs.org/blob/faa611fad689675f81101ea643770a6b669bf529/readthedocs/projects/tasks/builds.py#L798-L804
        os.makedirs(self.project.artifact_path(version=self.version.slug, type_="html"))
        for f in ("epub", "pdf"):
            os.makedirs(self.project.artifact_path(version=self.version.slug, type_=f))
            pathlib.Path(
                os.path.join(
                    self.project.artifact_path(version=self.version.slug, type_=f),
                    f"{self.project.slug}.{f}",
                )
            ).touch()

        # Create an "index.html" at root to avoid failing the builds
        pathlib.Path(
            os.path.join(
                self.project.artifact_path(version=self.version.slug, type_="html"),
                "index.html",
            )
        ).touch()

        # Create "mkdocs.yml" for the "cat" command to find it
        pathlib.Path(
            os.path.join(
                self.project.checkout_path(self.version.slug),
                "mkdocs.yml",
            )
        ).touch()

        self._trigger_update_docs_task()

        # Update version state
        assert self.requests_mock.request_history[10]._request.method == "PATCH"
        assert self.requests_mock.request_history[10].path == "/api/v2/version/1/"
        assert self.requests_mock.request_history[10].json() == {
            "addons": False,
            "build_data": None,
            "built": True,
            "build": self.build.pk,
            "documentation_type": "mkdocs",
            "has_pdf": True,
            "has_epub": True,
            "has_htmlzip": False,
            "identifier": mock.ANY,
            "type": "branch",
        }

    @pytest.mark.parametrize(
        "config",
        [
            {
                "version": 2,
            },
            {
                "version": 2,
                "build": {
                    "os": "ubuntu-22.04",
                    "tools": {
                        "python": "3.10",
                    },
                    "commands": [
                        "echo Hello > index.html",
                    ],
                },
            },
        ],
    )
    @pytest.mark.parametrize("external", [True, False])
    @mock.patch("readthedocs.projects.tasks.builds.LocalBuildEnvironment")
    @mock.patch("readthedocs.doc_builder.director.load_yaml_config")
    def test_get_env_vars(self, load_yaml_config, build_environment, config, external):
        load_yaml_config.return_value = get_build_config(config, validate=True)

        if external:
            self.version.type = EXTERNAL
            self.version.save()

        fixture.get(
            EnvironmentVariable,
            name="PRIVATE_TOKEN",
            value="a1b2c3",
            project=self.project,
            public=False,
        )
        fixture.get(
            EnvironmentVariable,
            name="PUBLIC_TOKEN",
            value="a1b2c3",
            project=self.project,
            public=True,
        )

        common_env_vars = {
            "READTHEDOCS": "True",
            "READTHEDOCS_VERSION": self.version.slug,
            "READTHEDOCS_VERSION_TYPE": self.version.type,
            "READTHEDOCS_VERSION_NAME": self.version.verbose_name,
            "READTHEDOCS_PROJECT": self.project.slug,
            "READTHEDOCS_LANGUAGE": self.project.language,
            "READTHEDOCS_REPOSITORY_PATH": os.path.join(
                self.project.checkout_path(self.version.slug),
            ),
            "READTHEDOCS_OUTPUT": os.path.join(
                self.project.checkout_path(self.version.slug), "_readthedocs/"
            ),
            "READTHEDOCS_GIT_CLONE_URL": self.project.repo,
            "READTHEDOCS_GIT_IDENTIFIER": self.version.git_identifier,
            "READTHEDOCS_GIT_COMMIT_HASH": self.build.commit,
            "READTHEDOCS_PRODUCTION_DOMAIN": settings.PRODUCTION_DOMAIN,
        }

        if settings.ALLOW_PRIVATE_REPOS:
            common_env_vars.update({
                "GIT_SSH_COMMAND": "ssh -o StrictHostKeyChecking=no -o UserKnownHostsFile=/dev/null",
            })

        self._trigger_update_docs_task()

        vcs_env_vars = build_environment.call_args_list[0][1]["environment"]
        expected_vcs_env_vars = dict(**common_env_vars, GIT_TERMINAL_PROMPT="0", READTHEDOCS_GIT_CLONE_TOKEN=None)
        assert vcs_env_vars == expected_vcs_env_vars

        build_env_vars = build_environment.call_args_list[1][1]["environment"]
        expected_build_env_vars = dict(
            **common_env_vars,
            NO_COLOR="1",
            BIN_PATH=os.path.join(
                self.project.doc_path,
                "envs",
                self.version.slug,
                "bin",
            ),
            PUBLIC_TOKEN="a1b2c3",
            # Local and Circle are different values.
            # We only check it's present, but not its value.
            READTHEDOCS_VIRTUALENV_PATH=mock.ANY,
            READTHEDOCS_CANONICAL_URL=self.project.get_docs_url(
                lang_slug=self.project.language,
                version_slug=self.version.slug,
                external=external,
            ),
        )
        if not external:
            expected_build_env_vars["PRIVATE_TOKEN"] = "a1b2c3"
        assert build_env_vars == expected_build_env_vars

    @mock.patch("readthedocs.projects.tasks.builds.LocalBuildEnvironment")
    @mock.patch("readthedocs.doc_builder.director.load_yaml_config")
    def test_get_env_vars_using_uv(self, load_yaml_config, build_environment):
        config = {
            "version": 2,
            "build": {
                "os": "ubuntu-22.04",
                "tools": {
                    "python": "3.10",
                },
            },
            "python": {
                "install": [
                    {
                        "method": "uv",
                        "command": "sync",
                    },
                ],
            },
        }
        load_yaml_config.return_value = get_build_config(config, validate=True)

        self._trigger_update_docs_task()

        build_env_vars = build_environment.call_args_list[1][1]["environment"]

        venv_path = os.path.join(
            self.project.doc_path,
            "envs",
            self.version.slug,
        )
        # `READTHEDOCS_VIRTUALENV_PATH` must be defined even when building with `uv`,
        # and it must match `UV_PROJECT_ENVIRONMENT`.
        assert build_env_vars["READTHEDOCS_VIRTUALENV_PATH"] == venv_path
        assert build_env_vars["UV_PROJECT_ENVIRONMENT"] == venv_path

    @override_settings(
        DOCROOT=f"{PROJECT_REPOSITORY_PATH}/",
        RTD_BUILD_MEDIA_STORAGE = "readthedocs.storage.s3_storage.S3BuildMediaStorage",
        S3_MEDIA_STORAGE_BUCKET="readthedocs-test",
    )
    @mock.patch("readthedocs.projects.tasks.builds.shutil")
    @mock.patch("readthedocs.projects.tasks.builds.purge_docs_cdn")
    @mock.patch("readthedocs.projects.tasks.builds.index_build")
    @mock.patch("readthedocs.projects.tasks.builds.send_external_build_status")
    @mock.patch("readthedocs.projects.tasks.builds.UpdateDocsTask.send_notifications")
    @mock.patch("readthedocs.projects.tasks.builds.clean_build", return_value=True)
    @mock.patch("readthedocs.doc_builder.director.load_yaml_config")
    def test_successful_build(
        self,
        load_yaml_config,
        clean_build,
        send_notifications,
        send_external_build_status,
        index_build,
        purge_docs_cdn,
        shutilmock,
    ):
        load_yaml_config.return_value = get_build_config(
            {
                "formats": "all",
                "sphinx": {
                    "configuration": "docs/conf.py",
                },
            },
            validate=True,
        )

        assert not BuildData.objects.all().exists()

        # Create the artifact paths, so it's detected by the builder
        os.makedirs(self.project.artifact_path(version=self.version.slug, type_="html"))
        os.makedirs(self.project.artifact_path(version=self.version.slug, type_="json"))
        filename = str(uuid.uuid4())
        for f in ("htmlzip", "epub", "pdf"):
            extension = "zip" if f == "htmlzip" else f
            os.makedirs(self.project.artifact_path(version=self.version.slug, type_=f))
            pathlib.Path(
                os.path.join(
                    self.project.artifact_path(version=self.version.slug, type_=f),
                    # Use a random name for the offline format.
                    # We will automatically rename this file to filename El Proxito expects.
                    f"{filename}.{extension}",
                )
            ).touch()

        # Create an "index.html" at root to avoid failing the builds
        pathlib.Path(
            os.path.join(
                self.project.artifact_path(version=self.version.slug, type_="html"),
                "index.html",
            )
        ).touch()

        self._trigger_update_docs_task()

        # Offline formats were renamed to the correct filename.
        shutilmock.move.assert_has_calls(
            [
                mock.call(
                    Path(
                        f"{PROJECT_REPOSITORY_PATH}/_readthedocs/htmlzip/{filename}.zip"
                    ),
                    Path(
                        f"{PROJECT_REPOSITORY_PATH}/_readthedocs/htmlzip/{self.project.slug}.zip"
                    ),
                ),
                mock.call(
                    Path(
                        f"{PROJECT_REPOSITORY_PATH}/_readthedocs/pdf/{filename}.pdf"
                    ),
                    Path(
                        f"{PROJECT_REPOSITORY_PATH}/_readthedocs/pdf/{self.project.slug}.pdf"
                    ),
                ),
                mock.call(
                    Path(
                        f"{PROJECT_REPOSITORY_PATH}/_readthedocs/epub/{filename}.epub"
                    ),
                    Path(
                        f"{PROJECT_REPOSITORY_PATH}/_readthedocs/epub/{self.project.slug}.epub"
                    ),
                ),
            ]
        )

        # It has to be called twice, ``before_start`` and ``after_return``
        clean_build.assert_has_calls(
            [mock.call(mock.ANY), mock.call(mock.ANY)]  # the argument is an APIVersion
        )

        # TODO: mock `build_tasks.send_build_notifications` instead and add
        # another tests to check that they are not sent for EXTERNAL versions
        send_notifications.assert_called_once_with(
            version_pk=self.version.pk,
            build_pk=self.build.pk,
            event=WebHookEvent.BUILD_PASSED,
        )

        send_external_build_status.assert_called_once_with(
            version_type=self.version.type,
            build_pk=self.build.pk,
            commit=self.build.commit,
            status=BUILD_STATUS_SUCCESS,
        )

        index_build.delay.assert_called_once_with(build_id=self.build.pk)

        purge_docs_cdn.delay.assert_called_once_with(version_id=self.version.pk)

        # TODO: assert the verb and the path for each API call as well

        # Build reset
        assert self.requests_mock.request_history[3]._request.method == "POST"
        assert self.requests_mock.request_history[3].path == "/api/v2/build/1/reset/"

        # Update build state: cloning
        assert self.requests_mock.request_history[4].json() == {
            "id": 1,
            "state": "cloning",
            "commit": "a1b2c3",
            "builder": mock.ANY,
            "task_executed_at": mock.ANY,
        }

        # Update build state: installing
        assert self.requests_mock.request_history[5].json() == {
            "id": 1,
            "state": "installing",
            "commit": "a1b2c3",
            "builder": mock.ANY,
            "task_executed_at": mock.ANY,
            "readthedocs_yaml_path": None,
            # We update the `config` field at the same time we send the
            # `installing` state, to reduce one API call
            "config": {
                "version": "2",
                "formats": ["htmlzip", "pdf", "epub"],
                "python": {
                    "install": [],
                },
                "conda": None,
                "build": {
                    "os": "ubuntu-22.04",
                    "commands": [],
                    "jobs": {
                        "pre_checkout": [],
                        "post_checkout": [],
                        "pre_system_dependencies": [],
                        "post_system_dependencies": [],
                        "pre_create_environment": [],
                        "create_environment": None,
                        "post_create_environment": [],
                        "pre_install": [],
                        "install": None,
                        "post_install": [],
                        "pre_build": [],
                        "build": {
                            "html": None,
                            "pdf": None,
                            "epub": None,
                            "htmlzip": None,
                        },
                        "post_build": [],
                    },
                    "tools": {
                        "python": {
                            "full_version": "3.14.6",
                            "version": "3",
                        }
                    },
                    "apt_packages": [],
                },
                "doctype": "sphinx",
                "sphinx": {
                    "builder": "sphinx",
                    "configuration": "docs/conf.py",
                    "fail_on_warning": False,
                },
                "mkdocs": None,
                "submodules": {
                    "include": [],
                    "exclude": "all",
                    "recursive": False,
                },
                "search": {
                    "ranking": {},
                    "ignore": [
                        "search.html",
                        "search/index.html",
                        "404.html",
                        "404/index.html",
                    ],
                },
            },
        }

        # Get temporary credentials
        assert self.requests_mock.request_history[6]._request.method == "POST"
        assert self.requests_mock.request_history[6].path == "/api/v2/build/1/credentials/storage/"
        assert self.requests_mock.request_history[6].json() == {
            "type": "build_tools",
        }

        # Update build state: building
        assert self.requests_mock.request_history[7].json() == {
            "id": 1,
            "state": "building",
            "commit": "a1b2c3",
            "readthedocs_yaml_path": None,
            "config": mock.ANY,
            "builder": mock.ANY,
            "task_executed_at": mock.ANY,
        }
        # Update build state: uploading
        assert self.requests_mock.request_history[8].json() == {
            "id": 1,
            "state": "uploading",
            "commit": "a1b2c3",
            "readthedocs_yaml_path": None,
            "config": mock.ANY,
            "builder": mock.ANY,
            "task_executed_at": mock.ANY,
        }

        # Get temporary credentials
        assert self.requests_mock.request_history[9]._request.method == "POST"
        assert self.requests_mock.request_history[9].path == "/api/v2/build/1/credentials/storage/"
        assert self.requests_mock.request_history[9].json() == {
            "type": "build_media",
        }

        # Update version state
        assert self.requests_mock.request_history[10]._request.method == "PATCH"
        assert self.requests_mock.request_history[10].path == "/api/v2/version/1/"
        assert self.requests_mock.request_history[10].json() == {
            "addons": False,
            "build_data": None,
            "built": True,
            "build": self.build.pk,
            "documentation_type": "sphinx",
            "has_pdf": True,
            "has_epub": True,
            "has_htmlzip": True,
            "identifier": mock.ANY,
            "type": "branch",
        }
        # Update build state: finished, success and builder
        assert self.requests_mock.request_history[11].json() == {
            "id": 1,
            "state": "finished",
            "commit": "a1b2c3",
            "readthedocs_yaml_path": None,
            "config": mock.ANY,
            "builder": mock.ANY,
            "task_executed_at": mock.ANY,
            "length": mock.ANY,
            "success": True,
        }

        assert self.requests_mock.request_history[12]._request.method == "POST"
        assert self.requests_mock.request_history[12].path == "/api/v2/revoke/"

        assert BuildData.objects.all().exists()

        self.mocker.mocks["get_build_media_storage_class"]()().rclone_sync_directory.assert_has_calls(
            [
                mock.call(mock.ANY, "html/project/latest"),
                mock.call(mock.ANY, "json/project/latest"),
                mock.call(mock.ANY, "htmlzip/project/latest"),
                mock.call(mock.ANY, "pdf/project/latest"),
                mock.call(mock.ANY, "epub/project/latest"),
            ]
        )

    @mock.patch("readthedocs.projects.tasks.builds.send_external_build_status")
    @mock.patch("readthedocs.projects.tasks.builds.UpdateDocsTask.execute")
    @mock.patch("readthedocs.projects.tasks.builds.UpdateDocsTask.send_notifications")
    @mock.patch("readthedocs.projects.tasks.builds.clean_build", return_value=True)
    def test_failed_build(
        self,
        clean_build,
        send_notifications,
        execute,
        send_external_build_status,
    ):
        assert not BuildData.objects.all().exists()

        # Force an exception from the execution of the task. We don't really
        # care "where" it was raised: setup, build, syncing directories, etc
        execute.side_effect = BuildUserError(message_id=BuildUserError.GENERIC)

        self._trigger_update_docs_task()

        # It has to be called twice, ``before_start`` and ``after_return``
        clean_build.assert_has_calls(
            [mock.call(mock.ANY), mock.call(mock.ANY)]  # the argument is an APIVersion
        )

        send_notifications.assert_called_once_with(
            version_pk=self.version.pk,
            build_pk=self.build.pk,
            event=WebHookEvent.BUILD_FAILED,
        )

        send_external_build_status.assert_called_once_with(
            version_type=self.version.type,
            build_pk=self.build.pk,
            commit=self.build.commit,
            status=BUILD_STATUS_FAILURE,
        )

        # The build data is None (we are failing the build before the environment is created)
        # and the task won't be run.
        assert not BuildData.objects.all().exists()

        notification_request = self.requests_mock.request_history[-3]
        assert notification_request._request.method == "POST"
        assert notification_request.path == "/api/v2/notifications/"
        assert notification_request.json() == {
            "attached_to": f"build/{self.build.pk}",
            "message_id": BuildUserError.GENERIC,
            "format_values": {},
        }

        # Test we are updating the DB by calling the API with the updated build object
        # The second last one should be the PATCH for the build
        build_status_request = self.requests_mock.request_history[-2]
        assert build_status_request._request.method == "PATCH"
        assert build_status_request.path == "/api/v2/build/1/"
        assert build_status_request.json() == {
            "builder": mock.ANY,
            "task_executed_at": mock.ANY,
            "commit": self.build.commit,
            "id": self.build.pk,
            "length": mock.ANY,
            "state": "finished",
            "success": False,
        }

        # The last request is to revoke the API build key.
        revoke_key_request = self.requests_mock.request_history[-1]
        assert revoke_key_request._request.method == "POST"
        assert revoke_key_request.path == "/api/v2/revoke/"

    @mock.patch("readthedocs.projects.tasks.builds.send_external_build_status")
    @mock.patch("readthedocs.projects.tasks.builds.UpdateDocsTask.execute")
    def test_cancelled_build(
        self,
        execute,
        send_external_build_status,
    ):
        # Force an exception from the execution of the task. We don't really
        # care "where" it was raised: setup, build, syncing directories, etc
        execute.side_effect = BuildCancelled(
            message_id=BuildCancelled.CANCELLED_BY_USER
        )

        self._trigger_update_docs_task()

        send_external_build_status.assert_called_once_with(
            version_type=self.version.type,
            build_pk=self.build.pk,
            commit=self.build.commit,
            status=BUILD_STATUS_FAILURE,
        )

        notification_request = self.requests_mock.request_history[-3]
        assert notification_request._request.method == "POST"
        assert notification_request.path == "/api/v2/notifications/"
        assert notification_request.json() == {
            "attached_to": f"build/{self.build.pk}",
            "message_id": BuildCancelled.CANCELLED_BY_USER,
            "format_values": {},
        }

        # Test we are updating the DB by calling the API with the updated build object
        # The second last one should be the PATCH for the build
        build_status_request = self.requests_mock.request_history[-2]
        assert build_status_request._request.method == "PATCH"
        assert build_status_request.path == "/api/v2/build/1/"
        assert build_status_request.json() == {
            "builder": mock.ANY,
            "task_executed_at": mock.ANY,
            "commit": self.build.commit,
            "id": self.build.pk,
            "length": mock.ANY,
            "state": "cancelled",
            "success": False,
        }

    @mock.patch("readthedocs.doc_builder.director.load_yaml_config")
    def test_build_commands_executed_latest_version(
        self,
        load_yaml_config,
    ):
        load_yaml_config.return_value = get_build_config(
            {
                "version": 2,
                "formats": "all",
                "sphinx": {
                    "configuration": "docs/conf.py",
                },
            },
            validate=True,
        )

        # Create the artifact paths, so it's detected by the builder
        os.makedirs(self.project.artifact_path(version=self.version.slug, type_="html"))
        os.makedirs(self.project.artifact_path(version=self.version.slug, type_="json"))
        os.makedirs(
            self.project.artifact_path(version=self.version.slug, type_="htmlzip")
        )
        os.makedirs(self.project.artifact_path(version=self.version.slug, type_="epub"))
        os.makedirs(self.project.artifact_path(version=self.version.slug, type_="pdf"))

        self._trigger_update_docs_task()

        self.mocker.mocks["git.Backend.run"].assert_has_calls(
            [
                mock.call("git", "clone", "--depth", "1", mock.ANY, "."),
                mock.call(
                    "git",
                    "fetch",
                    "origin",
                    "--force",
                    "--prune",
                    "--prune-tags",
                    "--depth",
                    "50",
                    "HEAD",
                ),
                mock.call(
                    "git",
                    "symbolic-ref",
                    "--short",
                    "refs/remotes/origin/HEAD",
                    demux=True,
                    record=False,
                ),
                mock.call(
                    "git",
                    "ls-remote",
                    "--tags",
                    "--heads",
                    mock.ANY,
                    demux=True,
                    record=False,
                ),
            ]
        )

        python_version = settings.RTD_DOCKER_BUILD_SETTINGS["tools"]["python"]["3"]
        self.mocker.mocks["environment.run"].assert_has_calls(
            [
                # TODO: check for this in the VCS environment.
                # We can't check it here because this is the build environment.
                #
                # mock.call(
                #     "cat",
                #     "readthedocs.yml",
                #     cwd="/tmp/readthedocs-tests/git-repository",
                # ),
                mock.call("asdf", "install", "python", python_version),
                mock.call("asdf", "global", "python", python_version),
                mock.call("asdf", "reshim", "python", record=False),
                mock.call(
                    "python",
                    "-mpip",
                    "install",
                    "-U",
                    "virtualenv",
                    "setuptools",
                ),
                mock.call(
                    "python",
                    "-mvirtualenv",
                    "$READTHEDOCS_VIRTUALENV_PATH",
                    bin_path=None,
                    cwd=None,
                ),
                mock.call(
                    mock.ANY,
                    "-m",
                    "pip",
                    "install",
                    "--upgrade",
                    "--no-cache-dir",
                    "pip",
                    "setuptools",
                    bin_path=mock.ANY,
                    cwd=mock.ANY,
                ),
                mock.call(
                    mock.ANY,
                    "-m",
                    "pip",
                    "install",
                    "--upgrade",
                    "--no-cache-dir",
                    "sphinx",
                    bin_path=mock.ANY,
                    cwd=mock.ANY,
                ),
                # FIXME: shouldn't this one be present here? It's not now because
                # we are mocking `append_conf` which is the one that triggers this
                # command.
                #
                # mock.call(
                #     'cat',
                #     'docs/conf.py',
                #     cwd=mock.ANY,
                # ),
                mock.call(
                    mock.ANY,
                    "-m",
                    "sphinx",
                    "-T",
                    "-b",
                    "html",
                    "-d",
                    "_build/doctrees",
                    "-D",
                    "language=en",
                    ".",
                    "$READTHEDOCS_OUTPUT/html",
                    cwd=mock.ANY,
                    bin_path=mock.ANY,
                ),
                mock.call(
                    mock.ANY,
                    "-m",
                    "sphinx",
                    "-T",
                    "-b",
                    "singlehtml",
                    "-d",
                    "_build/doctrees",
                    "-D",
                    "language=en",
                    ".",
                    "$READTHEDOCS_OUTPUT/htmlzip",
                    cwd=mock.ANY,
                    bin_path=mock.ANY,
                ),
                mock.call(
                    "mktemp",
                    "--directory",
                    record=False,
                ),
                mock.call(
                    "mv",
                    mock.ANY,
                    mock.ANY,
                    cwd=mock.ANY,
                    record=False,
                ),
                mock.call(
                    "mkdir",
                    "--parents",
                    mock.ANY,
                    cwd=mock.ANY,
                    record=False,
                ),
                mock.call(
                    "zip",
                    "--recurse-paths",
                    "--symlinks",
                    mock.ANY,
                    mock.ANY,
                    cwd=mock.ANY,
                    record=False,
                ),
                mock.call(
                    mock.ANY,
                    "-m",
                    "sphinx",
                    "-T",
                    "-b",
                    "latex",
                    "-d",
                    "_build/doctrees",
                    "-D",
                    "language=en",
                    ".",
                    "$READTHEDOCS_OUTPUT/pdf",
                    cwd=mock.ANY,
                    bin_path=mock.ANY,
                ),
                mock.call("cat", "latexmkrc", cwd=mock.ANY),
                # NOTE: pdf `mv` commands and others are not here because the
                # PDF resulting file is not found in the process (`_post_build`)
                mock.call(
                    mock.ANY,
                    "-m",
                    "sphinx",
                    "-T",
                    "-b",
                    "epub",
                    "-d",
                    "_build/doctrees",
                    "-D",
                    "language=en",
                    ".",
                    "$READTHEDOCS_OUTPUT/epub",
                    cwd=mock.ANY,
                    bin_path=mock.ANY,
                ),
                mock.call(
                    "mv",
                    mock.ANY,
                    "/tmp/project-latest.epub",
                    cwd=mock.ANY,
                    record=False,
                ),
                mock.call(
                    "rm",
                    "--recursive",
                    "$READTHEDOCS_OUTPUT/epub",
                    cwd=mock.ANY,
                    record=False,
                ),
                mock.call(
                    "mkdir",
                    "--parents",
                    "$READTHEDOCS_OUTPUT/epub",
                    cwd=mock.ANY,
                    record=False,
                ),
                mock.call(
                    "mv",
                    "/tmp/project-latest.epub",
                    mock.ANY,
                    cwd=mock.ANY,
                    record=False,
                ),
                mock.call(
                    "test",
                    "-x",
                    "_build/html",
                    record=False,
                    cwd=mock.ANY,
                ),
                # FIXME: I think we are hitting this issue here:
                # https://github.com/pytest-dev/pytest-mock/issues/234
                mock.call("lsb_release", "--description", record=False, demux=True),
                mock.call("python", "--version", record=False, demux=True),
                mock.call(
                    "dpkg-query",
                    "--showformat",
                    "${package} ${version}\\n",
                    "--show",
                    record=False,
                    demux=True,
                ),
                mock.call(
                    "python",
                    "-m",
                    "pip",
                    "list",
                    "--pre",
                    "--local",
                    "--format",
                    "json",
                    record=False,
                    demux=True,
                ),
            ]
        )

    @mock.patch("readthedocs.doc_builder.director.load_yaml_config")
    def test_build_commands_executed_non_machine_version(
        self,
        load_yaml_config,
    ):
        self.version.machine = False
        self.version.save()

        load_yaml_config.return_value = get_build_config(
            {
                "version": 2,
                "formats": "all",
                "sphinx": {
                    "configuration": "docs/conf.py",
                },
            },
            validate=True,
        )

        # Create the artifact paths, so it's detected by the builder
        os.makedirs(self.project.artifact_path(version=self.version.slug, type_="html"))
        os.makedirs(self.project.artifact_path(version=self.version.slug, type_="json"))
        os.makedirs(
            self.project.artifact_path(version=self.version.slug, type_="htmlzip")
        )
        os.makedirs(self.project.artifact_path(version=self.version.slug, type_="epub"))
        os.makedirs(self.project.artifact_path(version=self.version.slug, type_="pdf"))

        self._trigger_update_docs_task()

        self.mocker.mocks["git.Backend.run"].assert_has_calls(
            [
                mock.call("git", "clone", "--depth", "1", mock.ANY, "."),
                mock.call(
                    "git",
                    "fetch",
                    "origin",
                    "--force",
                    "--prune",
                    "--prune-tags",
                    "--depth",
                    "50",
                    "refs/heads/latest:refs/remotes/origin/latest",
                ),
                mock.call(
                    "git",
                    "show-ref",
                    "--verify",
                    "--quiet",
                    "--",
                    "refs/remotes/origin/a1b2c3",
                    record=False,
                ),
                mock.call("git", "checkout", "--force", "origin/a1b2c3"),
                mock.call(
                    "git",
                    "ls-remote",
                    "--tags",
                    "--heads",
                    mock.ANY,
                    demux=True,
                    record=False,
                ),
            ]
        )

        python_version = settings.RTD_DOCKER_BUILD_SETTINGS["tools"]["python"]["3"]
        self.mocker.mocks["environment.run"].assert_has_calls(
            [
                mock.call("asdf", "install", "python", python_version),
                mock.call("asdf", "global", "python", python_version),
                mock.call("asdf", "reshim", "python", record=False),
                mock.call(
                    "python",
                    "-mpip",
                    "install",
                    "-U",
                    "virtualenv",
                    "setuptools",
                ),
                mock.call(
                    "python",
                    "-mvirtualenv",
                    "$READTHEDOCS_VIRTUALENV_PATH",
                    bin_path=None,
                    cwd=None,
                ),
                mock.call(
                    mock.ANY,
                    "-m",
                    "pip",
                    "install",
                    "--upgrade",
                    "--no-cache-dir",
                    "pip",
                    "setuptools",
                    bin_path=mock.ANY,
                    cwd=mock.ANY,
                ),
                mock.call(
                    mock.ANY,
                    "-m",
                    "pip",
                    "install",
                    "--upgrade",
                    "--no-cache-dir",
                    "sphinx",
                    bin_path=mock.ANY,
                    cwd=mock.ANY,
                ),
                mock.call(
                    mock.ANY,
                    "-m",
                    "sphinx",
                    "-T",
                    "-b",
                    "html",
                    "-d",
                    "_build/doctrees",
                    "-D",
                    "language=en",
                    ".",
                    "$READTHEDOCS_OUTPUT/html",
                    cwd=mock.ANY,
                    bin_path=mock.ANY,
                ),
                mock.call(
                    mock.ANY,
                    "-m",
                    "sphinx",
                    "-T",
                    "-b",
                    "singlehtml",
                    "-d",
                    "_build/doctrees",
                    "-D",
                    "language=en",
                    ".",
                    "$READTHEDOCS_OUTPUT/htmlzip",
                    cwd=mock.ANY,
                    bin_path=mock.ANY,
                ),
                mock.call(
                    "mktemp",
                    "--directory",
                    record=False,
                ),
                mock.call(
                    "mv",
                    mock.ANY,
                    mock.ANY,
                    cwd=mock.ANY,
                    record=False,
                ),
                mock.call(
                    "mkdir",
                    "--parents",
                    mock.ANY,
                    cwd=mock.ANY,
                    record=False,
                ),
                mock.call(
                    "zip",
                    "--recurse-paths",
                    "--symlinks",
                    mock.ANY,
                    mock.ANY,
                    cwd=mock.ANY,
                    record=False,
                ),
                mock.call(
                    mock.ANY,
                    "-m",
                    "sphinx",
                    "-T",
                    "-b",
                    "latex",
                    "-d",
                    "_build/doctrees",
                    "-D",
                    "language=en",
                    ".",
                    "$READTHEDOCS_OUTPUT/pdf",
                    cwd=mock.ANY,
                    bin_path=mock.ANY,
                ),
                mock.call("cat", "latexmkrc", cwd=mock.ANY),
                # NOTE: pdf `mv` commands and others are not here because the
                # PDF resulting file is not found in the process (`_post_build`)
                mock.call(
                    mock.ANY,
                    "-m",
                    "sphinx",
                    "-T",
                    "-b",
                    "epub",
                    "-d",
                    "_build/doctrees",
                    "-D",
                    "language=en",
                    ".",
                    "$READTHEDOCS_OUTPUT/epub",
                    cwd=mock.ANY,
                    bin_path=mock.ANY,
                ),
                mock.call(
                    "mv",
                    mock.ANY,
                    "/tmp/project-latest.epub",
                    cwd=mock.ANY,
                    record=False,
                ),
                mock.call(
                    "rm",
                    "--recursive",
                    "$READTHEDOCS_OUTPUT/epub",
                    cwd=mock.ANY,
                    record=False,
                ),
                mock.call(
                    "mkdir",
                    "--parents",
                    "$READTHEDOCS_OUTPUT/epub",
                    cwd=mock.ANY,
                    record=False,
                ),
                mock.call(
                    "mv",
                    "/tmp/project-latest.epub",
                    mock.ANY,
                    cwd=mock.ANY,
                    record=False,
                ),
                mock.call(
                    "test",
                    "-x",
                    "_build/html",
                    record=False,
                    cwd=mock.ANY,
                ),
                mock.call("lsb_release", "--description", record=False, demux=True),
                mock.call("python", "--version", record=False, demux=True),
                mock.call(
                    "dpkg-query",
                    "--showformat",
                    "${package} ${version}\\n",
                    "--show",
                    record=False,
                    demux=True,
                ),
                mock.call(
                    "python",
                    "-m",
                    "pip",
                    "list",
                    "--pre",
                    "--local",
                    "--format",
                    "json",
                    record=False,
                    demux=True,
                ),
            ]
        )

    @mock.patch.object(GitHubAppService, "get_clone_token")
    @mock.patch("readthedocs.doc_builder.director.load_yaml_config")
    def test_build_commands_executed_with_clone_token(
        self,
        load_yaml_config,
        get_clone_token,
    ):
        load_yaml_config.return_value = get_build_config(
            {
                "version": 2,
                "formats": "all",
                "sphinx": {
                    "configuration": "docs/conf.py",
                },
            },
            validate=True,
        )

        # Create the artifact paths, so it's detected by the builder
        os.makedirs(self.project.artifact_path(version=self.version.slug, type_="html"))
        os.makedirs(self.project.artifact_path(version=self.version.slug, type_="json"))
        os.makedirs(
            self.project.artifact_path(version=self.version.slug, type_="htmlzip")
        )
        os.makedirs(self.project.artifact_path(version=self.version.slug, type_="epub"))
        os.makedirs(self.project.artifact_path(version=self.version.slug, type_="pdf"))

        get_clone_token.return_value = "token:1234"
        github_app_installation = get(
            GitHubAppInstallation,
            installation_id=1234,
            target_id=1234,
            target_type=GitHubAccountType.USER,
        )
        remote_repository = get(
            RemoteRepository,
            github_app_installation=github_app_installation,
            clone_url="https://github.com/readthedocs/readthedocs.org",
            vcs_provider=GitHubAppProvider.id,
            private=True,
        )
        self.project.remote_repository = remote_repository
        self.project.save()

        self._trigger_update_docs_task()

        self.mocker.mocks["git.Backend.run"].assert_has_calls(
            [
                mock.call("git", "clone", "--depth", "1", "https://$READTHEDOCS_GIT_CLONE_TOKEN@github.com/readthedocs/readthedocs.org", "."),
                mock.call(
                    "git",
                    "fetch",
                    "origin",
                    "--force",
                    "--prune",
                    "--prune-tags",
                    "--depth",
                    "50",
                    "HEAD",
                ),
                mock.call(
                    "git",
                    "symbolic-ref",
                    "--short",
                    "refs/remotes/origin/HEAD",
                    demux=True,
                    record=False,
                ),
                mock.call(
                    "git",
                    "ls-remote",
                    "--tags",
                    "--heads",
                    mock.ANY,
                    demux=True,
                    record=False,
                ),
            ]
        )

        python_version = settings.RTD_DOCKER_BUILD_SETTINGS["tools"]["python"]["3"]
        self.mocker.mocks["environment.run"].assert_has_calls(
            [
                mock.call("asdf", "install", "python", python_version),
                mock.call("asdf", "global", "python", python_version),
                mock.call("asdf", "reshim", "python", record=False),
                mock.call(
                    "python",
                    "-mpip",
                    "install",
                    "-U",
                    "virtualenv",
                    "setuptools",
                ),
                mock.call(
                    "python",
                    "-mvirtualenv",
                    "$READTHEDOCS_VIRTUALENV_PATH",
                    bin_path=None,
                    cwd=None,
                ),
                mock.call(
                    mock.ANY,
                    "-m",
                    "pip",
                    "install",
                    "--upgrade",
                    "--no-cache-dir",
                    "pip",
                    "setuptools",
                    bin_path=mock.ANY,
                    cwd=mock.ANY,
                ),
                mock.call(
                    mock.ANY,
                    "-m",
                    "pip",
                    "install",
                    "--upgrade",
                    "--no-cache-dir",
                    "sphinx",
                    bin_path=mock.ANY,
                    cwd=mock.ANY,
                ),
                mock.call(
                    mock.ANY,
                    "-m",
                    "sphinx",
                    "-T",
                    "-b",
                    "html",
                    "-d",
                    "_build/doctrees",
                    "-D",
                    "language=en",
                    ".",
                    "$READTHEDOCS_OUTPUT/html",
                    cwd=mock.ANY,
                    bin_path=mock.ANY,
                ),
                mock.call(
                    mock.ANY,
                    "-m",
                    "sphinx",
                    "-T",
                    "-b",
                    "singlehtml",
                    "-d",
                    "_build/doctrees",
                    "-D",
                    "language=en",
                    ".",
                    "$READTHEDOCS_OUTPUT/htmlzip",
                    cwd=mock.ANY,
                    bin_path=mock.ANY,
                ),
                mock.call(
                    "mktemp",
                    "--directory",
                    record=False,
                ),
                mock.call(
                    "mv",
                    mock.ANY,
                    mock.ANY,
                    cwd=mock.ANY,
                    record=False,
                ),
                mock.call(
                    "mkdir",
                    "--parents",
                    mock.ANY,
                    cwd=mock.ANY,
                    record=False,
                ),
                mock.call(
                    "zip",
                    "--recurse-paths",
                    "--symlinks",
                    mock.ANY,
                    mock.ANY,
                    cwd=mock.ANY,
                    record=False,
                ),
                mock.call(
                    mock.ANY,
                    "-m",
                    "sphinx",
                    "-T",
                    "-b",
                    "latex",
                    "-d",
                    "_build/doctrees",
                    "-D",
                    "language=en",
                    ".",
                    "$READTHEDOCS_OUTPUT/pdf",
                    cwd=mock.ANY,
                    bin_path=mock.ANY,
                ),
                mock.call("cat", "latexmkrc", cwd=mock.ANY),
                # NOTE: pdf `mv` commands and others are not here because the
                # PDF resulting file is not found in the process (`_post_build`)
                mock.call(
                    mock.ANY,
                    "-m",
                    "sphinx",
                    "-T",
                    "-b",
                    "epub",
                    "-d",
                    "_build/doctrees",
                    "-D",
                    "language=en",
                    ".",
                    "$READTHEDOCS_OUTPUT/epub",
                    cwd=mock.ANY,
                    bin_path=mock.ANY,
                ),
                mock.call(
                    "mv",
                    mock.ANY,
                    "/tmp/project-latest.epub",
                    cwd=mock.ANY,
                    record=False,
                ),
                mock.call(
                    "rm",
                    "--recursive",
                    "$READTHEDOCS_OUTPUT/epub",
                    cwd=mock.ANY,
                    record=False,
                ),
                mock.call(
                    "mkdir",
                    "--parents",
                    "$READTHEDOCS_OUTPUT/epub",
                    cwd=mock.ANY,
                    record=False,
                ),
                mock.call(
                    "mv",
                    "/tmp/project-latest.epub",
                    mock.ANY,
                    cwd=mock.ANY,
                    record=False,
                ),
                mock.call(
                    "test",
                    "-x",
                    "_build/html",
                    record=False,
                    cwd=mock.ANY,
                ),
                mock.call("lsb_release", "--description", record=False, demux=True),
                mock.call("python", "--version", record=False, demux=True),
                mock.call(
                    "dpkg-query",
                    "--showformat",
                    "${package} ${version}\\n",
                    "--show",
                    record=False,
                    demux=True,
                ),
                mock.call(
                    "python",
                    "-m",
                    "pip",
                    "list",
                    "--pre",
                    "--local",
                    "--format",
                    "json",
                    record=False,
                    demux=True,
                ),
            ]
        )

    @mock.patch("readthedocs.doc_builder.director.load_yaml_config")
    def test_project_with_custom_git_checkout_command(self, load_yaml_config):
        git_checkout_command = [
            "env",
            "echo $READTHEDOCS_GIT_CLONE_URL",
            "git clone --no-checkout --no-tag --filter=blob:none --depth 1 $READTHEDOCS_GIT_CLONE_URL .",
            "git sparse-checkout init --cone",
            "git sparse-checkout set projects/project",
            "git checkout $READTHEDOCS_GIT_IDENTIFIER" ,
        ]
        self.project.git_checkout_command = git_checkout_command
        self.project.save()

        config = BuildConfigV2(
            {
                "version": 2,
                "build": {
                    "os": "ubuntu-22.04",
                    "tools": {
                        "python": "3",
                    },
                },
            },
            source_file="readthedocs.yml",
        )
        config.validate()
        load_yaml_config.return_value = config

        self._trigger_update_docs_task()

        self.mocker.mocks["git.Backend.run"].assert_has_calls(
            [
                mock.call(*cmd.split(), escape_command=False) for cmd in git_checkout_command
            ]
        )

    @mock.patch("readthedocs.doc_builder.director.load_yaml_config")
    def test_install_apt_packages(self, load_yaml_config):
        config = BuildConfigV2(
            {
                "version": 2,
                "build": {
                    "os": "ubuntu-22.04",
                    "tools": {
                        "python": "3",
                    },
                    "apt_packages": [
                        "clangd",
                        "cmatrix",
                    ],
                },
            },
            source_file="readthedocs.yml",
        )
        config.validate()
        load_yaml_config.return_value = config

        self._trigger_update_docs_task()

        self.mocker.mocks["environment.run"].assert_has_calls(
            [
                mock.call(
                    "apt-get",
                    "update",
                    "--assume-yes",
                    "--quiet",
                    user="root:root",
                ),
                mock.call(
                    "apt-get",
                    "install",
                    "--assume-yes",
                    "--quiet",
                    "--",
                    "clangd",
                    "cmatrix",
                    user="root:root",
                ),
            ]
        )

    @mock.patch("readthedocs.doc_builder.director.load_yaml_config")
    def test_build_tools(self, load_yaml_config):
        config = BuildConfigV2(
            {
                "version": 2,
                "build": {
                    "os": "ubuntu-26.04",
                    "tools": {
                        "python": "3.10",
                        "nodejs": "16",
                        "rust": "1.55",
                        "golang": "1.17",
                    },
                },
            },
            source_file="readthedocs.yml",
        )
        config.validate()
        load_yaml_config.return_value = config

        self._trigger_update_docs_task()

        python_version = settings.RTD_DOCKER_BUILD_SETTINGS["tools"]["python"]["3.10"]
        nodejs_version = settings.RTD_DOCKER_BUILD_SETTINGS["tools"]["nodejs"]["16"]
        rust_version = settings.RTD_DOCKER_BUILD_SETTINGS["tools"]["rust"]["1.55"]
        golang_version = settings.RTD_DOCKER_BUILD_SETTINGS["tools"]["golang"]["1.17"]
        self.mocker.mocks["environment.run"].assert_has_calls(
            [
                mock.call("asdf", "install", "python", python_version),
                mock.call("asdf", "global", "python", python_version),
                mock.call("asdf", "reshim", "python", record=False),
                mock.call(
                    "python",
                    "-mpip",
                    "install",
                    "-U",
                    "virtualenv",
                    "setuptools",
                ),
                mock.call("asdf", "install", "nodejs", nodejs_version),
                mock.call("asdf", "global", "nodejs", nodejs_version),
                mock.call("asdf", "reshim", "nodejs", record=False),
                mock.call("asdf", "install", "rust", rust_version),
                mock.call("asdf", "global", "rust", rust_version),
                mock.call("asdf", "reshim", "rust", record=False),
                mock.call("asdf", "install", "golang", golang_version),
                mock.call("asdf", "global", "golang", golang_version),
                mock.call("asdf", "reshim", "golang", record=False),
                mock.ANY,
            ]
        )

    @mock.patch("readthedocs.doc_builder.director.load_yaml_config")
    def test_build_jobs(self, load_yaml_config):
        config = BuildConfigV2(
            {
                "version": 2,
                "build": {
                    "os": "ubuntu-26.04",
                    "tools": {"python": "3.7"},
                    "jobs": {
                        "post_checkout": ["git fetch --unshallow"],
                        "pre_build": ["echo `date`"],
                    },
                },
            },
            source_file="readthedocs.yml",
        )
        config.validate()
        load_yaml_config.return_value = config

        self._trigger_update_docs_task()

        self.mocker.mocks["environment.run"].assert_has_calls(
            [
                # NOTE: when running commands from `build.jobs` or
                # `build.commands` they are not split to allow multi-line
                # scripts
                mock.call("git fetch --unshallow", escape_command=False, cwd=mock.ANY),
                mock.call("echo `date`", escape_command=False, cwd=mock.ANY),
            ],
            any_order=True,
        )

    @mock.patch("readthedocs.doc_builder.director.load_yaml_config")
    def test_build_jobs_partial_build_override(self, load_yaml_config):
        config = BuildConfigV2(
            {
                "version": 2,
                "formats": ["pdf", "epub", "htmlzip"],
                "build": {
                    "os": "ubuntu-26.04",
                    "tools": {"python": "3.12"},
                    "jobs": {
                        "create_environment": ["echo create_environment"],
                        "install": ["echo install"],
                        "build": {
                            "html": ["echo build html"],
                            "pdf": ["echo build pdf"],
                            "epub": ["echo build epub"],
                            "htmlzip": ["echo build htmlzip"],
                        },
                        "post_build": ["echo end of build"],
                    },
                },
            },
            source_file="readthedocs.yml",
        )
        config.validate()
        load_yaml_config.return_value = config
        self._trigger_update_docs_task()

        python_version = settings.RTD_DOCKER_BUILD_SETTINGS["tools"]["python"]["3.12"]
        self.mocker.mocks["environment.run"].assert_has_calls(
            [
                mock.call("asdf", "install", "python", python_version),
                mock.call("asdf", "global", "python", python_version),
                mock.call("asdf", "reshim", "python", record=False),
                mock.call(
                    "python",
                    "-mpip",
                    "install",
                    "-U",
                    "virtualenv",
                    "setuptools",
                ),
                mock.call(
                    "echo create_environment",
                    escape_command=False,
                    cwd=mock.ANY,
                ),
                mock.call(
                    "echo install",
                    escape_command=False,
                    cwd=mock.ANY,
                ),
                mock.call(
                    "echo build html",
                    escape_command=False,
                    cwd=mock.ANY,
                ),
                mock.call(
                    "echo build htmlzip",
                    escape_command=False,
                    cwd=mock.ANY,
                ),
                mock.call(
                    "echo build pdf",
                    escape_command=False,
                    cwd=mock.ANY,
                ),
                mock.call(
                    "echo build epub",
                    escape_command=False,
                    cwd=mock.ANY,
                ),
                mock.call(
                    "echo end of build",
                    escape_command=False,
                    cwd=mock.ANY,
                ),
            ]
        )

    @mock.patch("readthedocs.doc_builder.director.load_yaml_config")
    def test_build_jobs_partial_build_override_without_sphinx(self, load_yaml_config):
        config = BuildConfigV2(
            {
                "version": 2,
                "formats": ["pdf", "epub", "htmlzip"],
                "build": {
                    "os": "ubuntu-26.04",
                    "tools": {"python": "3.12"},
                    "jobs": {
                        "build": {
                            "html": ["echo build html"],
                        },
                        "post_build": ["echo end of build"],
                    },
                },
            },
            source_file="readthedocs.yml",
        )
        config.validate()
        load_yaml_config.return_value = config
        self._trigger_update_docs_task()

        python_version = settings.RTD_DOCKER_BUILD_SETTINGS["tools"]["python"]["3.12"]
        self.mocker.mocks["environment.run"].assert_has_calls(
            [
                mock.call("asdf", "install", "python", python_version),
                mock.call("asdf", "global", "python", python_version),
                mock.call("asdf", "reshim", "python", record=False),
                mock.call(
                    "python",
                    "-mpip",
                    "install",
                    "-U",
                    "virtualenv",
                    "setuptools",
                ),
                mock.call(
                    "echo build html",
                    escape_command=False,
                    cwd=mock.ANY,
                ),
                mock.call(
                    "echo end of build",
                    escape_command=False,
                    cwd=mock.ANY,
                ),
            ]
        )

    @mock.patch("readthedocs.doc_builder.director.load_yaml_config")
    def test_build_jobs_partial_build_override_without_sphinx_using_uv(self, load_yaml_config):
        """The uv environment is created and synced even when the builder is generic."""
        config = BuildConfigV2(
            {
                "version": 2,
                "build": {
                    "os": "ubuntu-26.04",
                    "tools": {"python": "3.12"},
                    "jobs": {
                        "build": {
                            "html": ["uv run zensical build --clean"],
                        },
                    },
                },
                "python": {
                    "install": [
                        {
                            "method": "uv",
                            "command": "sync",
                            "groups": ["docs"],
                        },
                    ],
                },
            },
            source_file="readthedocs.yml",
        )
        config.validate()
        load_yaml_config.return_value = config
        self._trigger_update_docs_task()

        python_version = settings.RTD_DOCKER_BUILD_SETTINGS["tools"]["python"]["3.12"]
        self.mocker.mocks["environment.run"].assert_has_calls(
            [
                mock.call("asdf", "install", "python", python_version),
                mock.call("asdf", "global", "python", python_version),
                mock.call("asdf", "reshim", "python", record=False),
                mock.call("asdf", "plugin", "add", "uv", record=True),
                mock.call("asdf", "install", "uv", "latest", record=True),
                mock.call("asdf", "global", "uv", "latest", record=True),
                mock.call(
                    "python",
                    "-mpip",
                    "install",
                    "-U",
                    "virtualenv",
                    "setuptools",
                ),
                mock.call(
                    "uv",
                    "venv",
                    "$READTHEDOCS_VIRTUALENV_PATH",
                    bin_path=None,
                    cwd=None,
                ),
                mock.call(
                    "uv",
                    "sync",
                    "--group",
                    "docs",
                    cwd=mock.ANY,
                    bin_path=mock.ANY,
                ),
                mock.call(
                    "uv run zensical build --clean",
                    escape_command=False,
                    cwd=mock.ANY,
                ),
            ]
        )

    @mock.patch("readthedocs.doc_builder.director.load_yaml_config")
    def test_build_jobs_partial_build_override_sphinx(self, load_yaml_config):
        config = BuildConfigV2(
            {
                "version": 2,
                "sphinx": {
                    "configuration": "docs/conf.py",
                },
                "build": {
                    "os": "ubuntu-26.04",
                    "tools": {"python": "3.12"},
                    "jobs": {
                        "build": {
                            "html": ["echo build html"],
                        },
                        "post_build": ["echo end of build"],
                    },
                },
            },
            source_file="readthedocs.yml",
        )
        config.validate()
        load_yaml_config.return_value = config
        self._trigger_update_docs_task()

        python_version = settings.RTD_DOCKER_BUILD_SETTINGS["tools"]["python"]["3.12"]
        self.mocker.mocks["environment.run"].assert_has_calls(
            [
                mock.call("asdf", "install", "python", python_version),
                mock.call("asdf", "global", "python", python_version),
                mock.call("asdf", "reshim", "python", record=False),
                mock.call(
                    "python",
                    "-mpip",
                    "install",
                    "-U",
                    "virtualenv",
                    "setuptools",
                ),
                mock.call(
                    "python",
                    "-mvirtualenv",
                    "$READTHEDOCS_VIRTUALENV_PATH",
                    bin_path=None,
                    cwd=None,
                ),
                mock.call(
                    mock.ANY,
                    "-m",
                    "pip",
                    "install",
                    "--upgrade",
                    "--no-cache-dir",
                    "pip",
                    "setuptools",
                    bin_path=mock.ANY,
                    cwd=mock.ANY,
                ),
                mock.call(
                    mock.ANY,
                    "-m",
                    "pip",
                    "install",
                    "--upgrade",
                    "--no-cache-dir",
                    "sphinx",
                    bin_path=mock.ANY,
                    cwd=mock.ANY,
                ),
                mock.call(
                    "echo build html",
                    escape_command=False,
                    cwd=mock.ANY,
                ),
                mock.call(
                    "echo end of build",
                    escape_command=False,
                    cwd=mock.ANY,
                ),
            ]
        )

    @mock.patch("readthedocs.doc_builder.director.load_yaml_config")
    def test_build_jobs_partial_build_override_mkdocs(self, load_yaml_config):
        config = BuildConfigV2(
            {
                "version": 2,
                "formats": ["pdf", "epub", "htmlzip"],
                "mkdocs": {
                    "configuration": "mkdocs.yml",
                },
                "build": {
                    "os": "ubuntu-26.04",
                    "tools": {"python": "3.12"},
                    "jobs": {
                        "build": {
                            "html": ["echo build html"],
                        },
                        "post_build": ["echo end of build"],
                    },
                },
            },
            source_file="readthedocs.yml",
        )
        config.validate()
        load_yaml_config.return_value = config
        self._trigger_update_docs_task()

        python_version = settings.RTD_DOCKER_BUILD_SETTINGS["tools"]["python"]["3.12"]
        self.mocker.mocks["environment.run"].assert_has_calls(
            [
                mock.call("asdf", "install", "python", python_version),
                mock.call("asdf", "global", "python", python_version),
                mock.call("asdf", "reshim", "python", record=False),
                mock.call(
                    "python",
                    "-mpip",
                    "install",
                    "-U",
                    "virtualenv",
                    "setuptools",
                ),
                mock.call(
                    "python",
                    "-mvirtualenv",
                    "$READTHEDOCS_VIRTUALENV_PATH",
                    bin_path=None,
                    cwd=None,
                ),
                mock.call(
                    mock.ANY,
                    "-m",
                    "pip",
                    "install",
                    "--upgrade",
                    "--no-cache-dir",
                    "pip",
                    "setuptools",
                    bin_path=mock.ANY,
                    cwd=mock.ANY,
                ),
                mock.call(
                    mock.ANY,
                    "-m",
                    "pip",
                    "install",
                    "--upgrade",
                    "--no-cache-dir",
                    "mkdocs",
                    bin_path=mock.ANY,
                    cwd=mock.ANY,
                ),
                mock.call(
                    "echo build html",
                    escape_command=False,
                    cwd=mock.ANY,
                ),
                mock.call(
                    "echo end of build",
                    escape_command=False,
                    cwd=mock.ANY,
                ),
            ]
        )

    @mock.patch("readthedocs.doc_builder.director.load_yaml_config")
    def test_build_jobs_partial_build_override_empty_commands(self, load_yaml_config):
        config = BuildConfigV2(
            {
                "version": 2,
                "formats": ["pdf"],
                "build": {
                    "os": "ubuntu-26.04",
                    "tools": {"python": "3.12"},
                    "jobs": {
                        "create_environment": [],
                        "install": [],
                        "build": {
                            "html": [],
                            "pdf": [],
                        },
                        "post_build": ["echo end of build"],
                    },
                },
            },
            source_file="readthedocs.yml",
        )
        config.validate()
        load_yaml_config.return_value = config
        self._trigger_update_docs_task()

        python_version = settings.RTD_DOCKER_BUILD_SETTINGS["tools"]["python"]["3.12"]
        self.mocker.mocks["environment.run"].assert_has_calls(
            [
                mock.call("asdf", "install", "python", python_version),
                mock.call("asdf", "global", "python", python_version),
                mock.call("asdf", "reshim", "python", record=False),
                mock.call(
                    "python",
                    "-mpip",
                    "install",
                    "-U",
                    "virtualenv",
                    "setuptools",
                ),
                mock.call("echo end of build", escape_command=False, cwd=mock.ANY),
            ]
        )

    @mock.patch("readthedocs.projects.tasks.storage._get_build_tools_storage_class")
    @mock.patch("readthedocs.doc_builder.director.load_yaml_config")
    def test_build_tools_cached(self, load_yaml_config, get_build_tools_storage_class):
        config = BuildConfigV2(
            {
                "version": 2,
                "build": {
                    "os": "ubuntu-26.04",
                    "tools": {
                        "python": "3.10",
                        "nodejs": "16",
                        "rust": "1.55",
                        "golang": "1.17",
                    },
                },
            },
            source_file="readthedocs.yml",
        )
        config.validate()
        load_yaml_config.return_value = config

        get_build_tools_storage_class()().open.side_effect = lambda *args, **kwargs: io.BytesIO(
            b"data"
        )
        get_build_tools_storage_class()().exists.return_value = True

        self._trigger_update_docs_task()

        python_version = settings.RTD_DOCKER_BUILD_SETTINGS["tools"]["python"]["3.10"]
        nodejs_version = settings.RTD_DOCKER_BUILD_SETTINGS["tools"]["nodejs"]["16"]
        rust_version = settings.RTD_DOCKER_BUILD_SETTINGS["tools"]["rust"]["1.55"]
        golang_version = settings.RTD_DOCKER_BUILD_SETTINGS["tools"]["golang"]["1.17"]
        self.mocker.mocks["environment.run"].assert_has_calls(
            [
                mock.call(
                    "tar",
                    "-xzf",
                    mock.ANY,
                    "-C",
                    "/home/docs/.asdf/installs/python",
                    record=False,
                ),
                mock.call("asdf", "global", "python", python_version),
                mock.call("asdf", "reshim", "python", record=False),
                mock.call(
                    "tar",
                    "-xzf",
                    mock.ANY,
                    "-C",
                    "/home/docs/.asdf/installs/nodejs",
                    record=False,
                ),
                mock.call("asdf", "global", "nodejs", nodejs_version),
                mock.call("asdf", "reshim", "nodejs", record=False),
                mock.call(
                    "tar",
                    "-xzf",
                    mock.ANY,
                    "-C",
                    "/home/docs/.asdf/installs/rust",
                    record=False,
                ),
                mock.call("asdf", "global", "rust", rust_version),
                mock.call("asdf", "reshim", "rust", record=False),
                mock.call(
                    "tar",
                    "-xzf",
                    mock.ANY,
                    "-C",
                    "/home/docs/.asdf/installs/golang",
                    record=False,
                ),
                mock.call("asdf", "global", "golang", golang_version),
                mock.call("asdf", "reshim", "golang", record=False),
                mock.ANY,
            ]
        )

    @mock.patch("readthedocs.doc_builder.director.load_yaml_config")
    def test_build_commands(self, load_yaml_config):
        config = BuildConfigV2(
            {
                "version": 2,
                "build": {
                    "os": "ubuntu-22.04",
                    "tools": {
                        "python": "3.10",
                    },
                    "commands": [
                        "pip install pelican[markdown]",
                        "pelican --settings docs/pelicanconf.py --output $READTHEDOCS_OUTPUT/html/ docs/",
                    ],
                },
            },
            source_file="readthedocs.yml",
        )
        config.validate()
        load_yaml_config.return_value = config

        self._trigger_update_docs_task()

        python_version = settings.RTD_DOCKER_BUILD_SETTINGS["tools"]["python"]["3.10"]
        self.mocker.mocks["environment.run"].assert_has_calls(
            [
                mock.call("asdf", "install", "python", python_version),
                mock.call("asdf", "global", "python", python_version),
                mock.call("asdf", "reshim", "python", record=False),
                mock.call(
                    "python",
                    "-mpip",
                    "install",
                    "-U",
                    "virtualenv",
                    "setuptools",
                ),
                # NOTE: when running commands from `build.jobs` or
                # `build.commands` they are not split to allow multi-line
                # scripts
                mock.call(
                    "pip install pelican[markdown]",
                    escape_command=False,
                    cwd=mock.ANY,
                ),
                mock.call(
                    "asdf",
                    "reshim",
                    "python",
                    escape_command=False,
                    record=False,
                    cwd=mock.ANY,
                ),
                mock.call(
                    "pelican --settings docs/pelicanconf.py --output $READTHEDOCS_OUTPUT/html/ docs/",
                    escape_command=False,
                    cwd=mock.ANY,
                ),
            ]
        )

    @mock.patch("readthedocs.doc_builder.director.load_yaml_config")
    def test_reshim_rust(self, load_yaml_config):
        config = BuildConfigV2(
            {
                "version": 2,
                "build": {
                    "os": "ubuntu-22.04",
                    "tools": {
                        "rust": "latest",
                    },
                    "commands": [
                        "cargo install mdbook",
                        "mdbook build",
                    ],
                },
            },
            source_file="readthedocs.yml",
        )
        config.validate()
        load_yaml_config.return_value = config

        self._trigger_update_docs_task()

        rust_version = settings.RTD_DOCKER_BUILD_SETTINGS["tools"]["rust"]["latest"]
        self.mocker.mocks["environment.run"].assert_has_calls(
            [
                mock.call("asdf", "install", "rust", rust_version),
                mock.call("asdf", "global", "rust", rust_version),
                mock.call("asdf", "reshim", "rust", record=False),
                mock.call(
                    "cargo install mdbook",
                    escape_command=False,
                    cwd=mock.ANY,
                ),
                mock.call(
                    "asdf",
                    "reshim",
                    "rust",
                    escape_command=False,
                    record=False,
                    cwd=mock.ANY,
                ),
                mock.call(
                    "mdbook build",
                    escape_command=False,
                    cwd=mock.ANY,
                ),
            ]
        )

    @mock.patch("readthedocs.doc_builder.director.load_yaml_config")
    def test_requirements_from_config_file_installed(self, load_yaml_config):
        load_yaml_config.return_value = get_build_config(
            {
                "version": 2,
                "python": {
                    "install": [
                        {
                            "requirements": "requirements.txt",
                        }
                    ],
                },
            },
            validate=True,
        )

        self._trigger_update_docs_task()

        self.mocker.mocks["environment.run"].assert_has_calls(
            [
                mock.call(
                    mock.ANY,
                    "-m",
                    "pip",
                    "install",
                    "--exists-action=w",
                    "--no-cache-dir",
                    "-r",
                    "requirements.txt",
                    cwd=mock.ANY,
                    bin_path=mock.ANY,
                ),
            ]
        )

    @mock.patch("readthedocs.core.utils.filesystem.assert_path_is_inside_docroot")
    @mock.patch("readthedocs.doc_builder.director.load_yaml_config")
    def test_conda_config_calls_conda_command(
        self, load_yaml_config, assert_path_is_inside_docroot
    ):
        # While testing, we are unsure if temporary test files exist in the docroot.
        assert_path_is_inside_docroot.return_value = True
        load_yaml_config.return_value = get_build_config(
            {
                "version": 2,
                "build": {
                    "os": "ubuntu-22.04",
                    "tools": {
                        "python": "miniconda3-4.7",
                    },
                },
                "conda": {
                    "environment": "environment.yaml",
                },
            },
            validate=True,
        )

        self._trigger_update_docs_task()

        # TODO: check we are saving the `conda.environment` in the config file
        # via the API call

        python_version = settings.RTD_DOCKER_BUILD_SETTINGS["tools"]["python"][
            "miniconda3-4.7"
        ]
        self.mocker.mocks["environment.run"].assert_has_calls(
            [
                # TODO: check for this in the VCS environment.
                # We can't check it here because this is the build environment.
                #
                # mock.call("cat", "readthedocs.yml", cwd=mock.ANY),
                mock.call("asdf", "install", "python", python_version),
                mock.call("asdf", "global", "python", python_version),
                mock.call("asdf", "reshim", "python", record=False),
                # ``_append_core_requirements`` checks the file exists, then
                # reads it in the container before rewriting it, instead of
                # opening it on the host.
                mock.call("test", "-e", "environment.yaml", cwd=mock.ANY, record=False),
                mock.call(
                    "cat",
                    "--",
                    "environment.yaml",
                    record=False,
                    demux=True,
                    cwd=mock.ANY,
                    user=None,
                ),
                mock.call(
                    "cat",
                    "environment.yaml",
                    cwd=mock.ANY,
                ),
                mock.call(
                    "conda",
                    "env",
                    "create",
                    "--quiet",
                    "--name",
                    self.version.slug,
                    "--file",
                    "environment.yaml",
                    cwd=mock.ANY,
                    bin_path=mock.ANY,
                ),
                mock.call("test", "-x", "_build/html", cwd=mock.ANY, record=False),
                mock.call("lsb_release", "--description", record=False, demux=True),
                mock.call("python", "--version", record=False, demux=True),
                mock.call(
                    "dpkg-query",
                    "--showformat",
                    "${package} ${version}\\n",
                    "--show",
                    record=False,
                    demux=True,
                ),
                mock.call(
                    "conda",
                    "list",
                    "--json",
                    "--name",
                    "latest",
                    record=False,
                    demux=True,
                ),
                mock.call(
                    "python",
                    "-m",
                    "pip",
                    "list",
                    "--pre",
                    "--local",
                    "--format",
                    "json",
                    record=False,
                    demux=True,
                ),
            ],
        )

    @mock.patch("readthedocs.core.utils.filesystem.assert_path_is_inside_docroot")
    @mock.patch("readthedocs.doc_builder.director.load_yaml_config")
    def test_python_mamba_commands(
        self, load_yaml_config, assert_path_is_inside_docroot
    ):
        # While testing, we are unsure if temporary test files exist in the docroot.
        assert_path_is_inside_docroot.return_value = True
        load_yaml_config.return_value = get_build_config(
            {
                "version": 2,
                "build": {
                    "os": "ubuntu-26.04",
                    "tools": {
                        "python": "mambaforge-4.10",
                    },
                },
                "conda": {
                    "environment": "environment.yaml",
                },
            },
            validate=True,
        )

        self._trigger_update_docs_task()

        self.mocker.mocks["environment.run"].assert_has_calls(
            [
                # TODO: check for this in the VCS environment.
                # We can't check it here because this is the build environment.
                #
                # mock.call("cat", "readthedocs.yml", cwd=mock.ANY),
                mock.call("asdf", "install", "python", "mambaforge-4.10.3-10"),
                mock.call("asdf", "global", "python", "mambaforge-4.10.3-10"),
                mock.call("asdf", "reshim", "python", record=False),
                # ``_append_core_requirements`` checks the file exists, then
                # reads it in the container before rewriting it, instead of
                # opening it on the host.
                mock.call("test", "-e", "environment.yaml", cwd=mock.ANY, record=False),
                mock.call(
                    "cat",
                    "--",
                    "environment.yaml",
                    record=False,
                    demux=True,
                    cwd=mock.ANY,
                    user=None,
                ),
                mock.call(
                    "cat",
                    "environment.yaml",
                    cwd=mock.ANY,
                ),
                mock.call(
                    "mamba",
                    "env",
                    "create",
                    "--quiet",
                    "--name",
                    "latest",
                    "--file",
                    "environment.yaml",
                    bin_path=None,
                    cwd=mock.ANY,
                ),
                mock.call("test", "-x", "_build/html", cwd=mock.ANY, record=False),
            ]
        )

    @mock.patch("readthedocs.doc_builder.director.load_yaml_config")
    def test_sphinx_normalized_language(self, load_yaml_config):
        load_yaml_config.return_value = get_build_config(
            {
                "sphinx": {
                    "configuration": "docs/conf.py",
                    "fail_on_warning": True,
                },
            },
            validate=True,
        )
        self.project.language = "es-mx"
        self.project.save()

        self._trigger_update_docs_task()

        self.mocker.mocks["environment.run"].assert_has_calls(
            [
                mock.call(
                    mock.ANY,
                    "-m",
                    "sphinx",
                    "-T",
                    "-W",  # fail on warning flag
                    "--keep-going",  # fail on warning flag
                    "-b",
                    "html",
                    "-d",
                    "_build/doctrees",
                    "-D",
                    "language=es_MX",
                    ".",
                    "$READTHEDOCS_OUTPUT/html",
                    cwd=mock.ANY,
                    bin_path=mock.ANY,
                ),
            ]
        )

    @mock.patch("readthedocs.doc_builder.director.load_yaml_config")
    def test_sphinx_fail_on_warning(self, load_yaml_config):
        load_yaml_config.return_value = get_build_config(
            {
                "version": 2,
                "sphinx": {
                    "configuration": "docs/conf.py",
                    "fail_on_warning": True,
                },
            },
            validate=True,
        )

        self._trigger_update_docs_task()

        self.mocker.mocks["environment.run"].assert_has_calls(
            [
                mock.call(
                    mock.ANY,
                    "-m",
                    "sphinx",
                    "-T",
                    "-W",  # fail on warning flag
                    "--keep-going",  # fail on warning flag
                    "-b",
                    "html",
                    "-d",
                    "_build/doctrees",
                    "-D",
                    "language=en",
                    ".",
                    "$READTHEDOCS_OUTPUT/html",
                    cwd=mock.ANY,
                    bin_path=mock.ANY,
                ),
            ]
        )

    @mock.patch("readthedocs.doc_builder.director.load_yaml_config")
    def test_mkdocs_fail_on_warning(self, load_yaml_config):
        load_yaml_config.return_value = get_build_config(
            {
                "version": 2,
                "mkdocs": {
                    "configuration": "docs/mkdocs.yaml",
                    "fail_on_warning": True,
                },
            },
            validate=True,
        )

        # Create "mkdocs.yaml" for the "cat" command to find it
        os.makedirs(os.path.join(self.project.checkout_path(version=self.version.slug), "docs"))
        pathlib.Path(
            os.path.join(
                self.project.checkout_path(self.version.slug),
                "docs",
                "mkdocs.yaml",
            )
        ).touch()

        self._trigger_update_docs_task()

        self.mocker.mocks["environment.run"].assert_has_calls(
            [
                mock.call(
                    mock.ANY,
                    "-m",
                    "mkdocs",
                    "build",
                    "--clean",
                    "--site-dir",
                    "$READTHEDOCS_OUTPUT/html",
                    "--config-file",
                    "docs/mkdocs.yaml",
                    "--strict",  # fail on warning flag
                    cwd=mock.ANY,
                    bin_path=mock.ANY,
                )
            ]
        )

    @mock.patch("readthedocs.doc_builder.director.load_yaml_config")
    def test_python_install_setuptools(self, load_yaml_config):
        load_yaml_config.return_value = get_build_config(
            {
                "version": 2,
                "python": {
                    "install": [
                        {
                            "path": ".",
                            "method": "setuptools",
                        }
                    ],
                },
            },
            validate=True,
        )

        self._trigger_update_docs_task()

        self.mocker.mocks["environment.run"].assert_has_calls(
            [
                mock.call(
                    mock.ANY,
                    "./setup.py",
                    "install",
                    "--force",
                    cwd=mock.ANY,
                    bin_path=mock.ANY,
                )
            ]
        )

    @mock.patch("readthedocs.doc_builder.director.load_yaml_config")
    def test_python_install_pip(self, load_yaml_config):
        load_yaml_config.return_value = get_build_config(
            {
                "version": 2,
                "python": {
                    "install": [
                        {
                            "path": ".",
                            "method": "pip",
                        }
                    ],
                },
            },
            validate=True,
        )

        self._trigger_update_docs_task()

        self.mocker.mocks["environment.run"].assert_has_calls(
            [
                mock.call(
                    mock.ANY,
                    "-m",
                    "pip",
                    "install",
                    "--upgrade",
                    "--upgrade-strategy",
                    "only-if-needed",
                    "--no-cache-dir",
                    ".",
                    cwd=mock.ANY,
                    bin_path=mock.ANY,
                )
            ]
        )

    @mock.patch("readthedocs.doc_builder.director.load_yaml_config")
    def test_python_install_pip_extras(self, load_yaml_config):
        # FIXME: the test passes but in the logs there is an error related to
        # `backends/sphinx.py` not finding a file.
        #
        # TypeError('expected str, bytes or os.PathLike object, not NoneType')
        load_yaml_config.return_value = get_build_config(
            {
                "version": 2,
                "python": {
                    "install": [
                        {
                            "path": ".",
                            "method": "pip",
                            "extra_requirements": ["docs"],
                        }
                    ],
                },
            },
            validate=True,
        )

        self._trigger_update_docs_task()

        self.mocker.mocks["environment.run"].assert_has_calls(
            [
                mock.call(
                    mock.ANY,
                    "-m",
                    "pip",
                    "install",
                    "--upgrade",
                    "--upgrade-strategy",
                    "only-if-needed",
                    "--no-cache-dir",
                    ".[docs]",
                    cwd=mock.ANY,
                    bin_path=mock.ANY,
                )
            ]
        )

    @mock.patch("readthedocs.doc_builder.director.load_yaml_config")
    def test_python_install_pip_several_options(self, load_yaml_config):
        load_yaml_config.return_value = get_build_config(
            {
                "version": 2,
                "python": {
                    "install": [
                        {
                            "path": ".",
                            "method": "pip",
                            "extra_requirements": ["docs"],
                        },
                        {
                            "path": "two",
                            "method": "setuptools",
                        },
                        {
                            "requirements": "three.txt",
                        },
                    ],
                },
            },
            validate=True,
        )

        self._trigger_update_docs_task()

        self.mocker.mocks["environment.run"].assert_has_calls(
            [
                mock.call(
                    mock.ANY,
                    "-m",
                    "pip",
                    "install",
                    "--upgrade",
                    "--upgrade-strategy",
                    "only-if-needed",
                    "--no-cache-dir",
                    ".[docs]",
                    cwd=mock.ANY,
                    bin_path=mock.ANY,
                ),
                mock.call(
                    mock.ANY,
                    "two/setup.py",
                    "install",
                    "--force",
                    cwd=mock.ANY,
                    bin_path=mock.ANY,
                ),
                mock.call(
                    mock.ANY,
                    "-m",
                    "pip",
                    "install",
                    "--exists-action=w",
                    "--no-cache-dir",
                    "-r",
                    "three.txt",
                    cwd=mock.ANY,
                    bin_path=mock.ANY,
                ),
            ]
        )

    @pytest.mark.parametrize(
        "value,expected",
        [
            (ALL, []),
            (["one", "two"], ["one", "two"]),
        ],
    )
    @mock.patch("readthedocs.doc_builder.director.load_yaml_config")
    def test_submodules_include(self, load_yaml_config, value, expected):
        load_yaml_config.return_value = get_build_config(
            {
                "version": 2,
                "submodules": {
                    "include": value,
                },
            },
            validate=True,
        )

        self._trigger_update_docs_task()

        self.mocker.mocks["git.Backend.run"].assert_has_calls(
            [
                mock.call("git", "submodule", "sync"),
                mock.call(
                    "git", "submodule", "update", "--init", "--force", "--", *expected
                ),
            ]
        )

    @mock.patch("readthedocs.doc_builder.director.load_yaml_config")
    def test_submodules_exclude(self, load_yaml_config):
        load_yaml_config.return_value = get_build_config(
            {
                "version": 2,
                "submodules": {"exclude": ["one"], "recursive": True},
            },
            validate=True,
        )

        self._trigger_update_docs_task()

        self.mocker.mocks["git.Backend.run"].assert_has_calls(
            [
                mock.call("git", "submodule", "sync"),
                mock.call(
                    "git",
                    "submodule",
                    "update",
                    "--init",
                    "--force",
                    "--recursive",
                    "--",
                    "two",
                    "three",
                ),
            ]
        )

    @mock.patch("readthedocs.doc_builder.director.load_yaml_config")
    def test_submodules_exclude_all(self, load_yaml_config):
        load_yaml_config.return_value = get_build_config(
            {
                "version": 2,
                "submodules": {"exclude": ALL, "recursive": True},
            },
            validate=True,
        )

        self._trigger_update_docs_task()

        # TODO: how do we do a assert_not_has_calls?
        # mock.call('git', 'submodule', 'sync'),
        # mock.call('git', 'submodule', 'update', '--init', '--force', 'one', 'two', 'three'),

        for call in self.mocker.mocks["git.Backend.run"].mock_calls:
            if "submodule" in call.args:
                assert False, "git submodule command found"

    @pytest.mark.parametrize(
        "value,command",
        [
            ("html", "html"),
            ("htmldir", "dirhtml"),
            ("dirhtml", "dirhtml"),
            ("singlehtml", "singlehtml"),
        ],
    )
    @mock.patch("readthedocs.doc_builder.director.load_yaml_config")
    def test_sphinx_builder(self, load_yaml_config, value, command):
        load_yaml_config.return_value = get_build_config(
            {
                "version": 2,
                "sphinx": {
                    "builder": value,
                    "configuration": "docs/conf.py",
                },
            },
            validate=True,
        )

        self._trigger_update_docs_task()

        self.mocker.mocks["environment.run"].assert_has_calls(
            [
                mock.call(
                    mock.ANY,
                    "-m",
                    "sphinx",
                    "-T",
                    "-b",
                    command,
                    "-d",
                    "_build/doctrees",
                    "-D",
                    "language=en",
                    ".",
                    "$READTHEDOCS_OUTPUT/html",
                    cwd=mock.ANY,
                    bin_path=mock.ANY,
                ),
            ]
        )


class TestBuildTaskExceptionHandler(BuildEnvironmentBase):
    @mock.patch("readthedocs.doc_builder.director.load_yaml_config")
    def test_config_file_exception(self, load_yaml_config):
        load_yaml_config.side_effect = ConfigError(
            message_id=ConfigError.INVALID_VERSION,
        )
        self._trigger_update_docs_task()

        # This is a known exceptions. We hit the notification API to attach a
        # notification to this particular build.
        notification_request = self.requests_mock.request_history[-3]
        assert notification_request._request.method == "POST"
        assert notification_request.path == "/api/v2/notifications/"
        assert notification_request.json() == {
            "attached_to": f"build/{self.build.pk}",
            "message_id": ConfigError.INVALID_VERSION,
            "format_values": {},
        }

        build_status_request = self.requests_mock.request_history[-2]
        assert build_status_request._request.method == "PATCH"
        assert build_status_request.path == "/api/v2/build/1/"
        assert build_status_request.json() == {
            "id": 1,
            "state": "finished",
            "commit": "a1b2c3",
            "success": False,
            "builder": mock.ANY,
            "task_executed_at": mock.ANY,
            "length": 0,
        }

        revoke_key_request = self.requests_mock.request_history[-1]
        assert revoke_key_request._request.method == "POST"
        assert revoke_key_request.path == "/api/v2/revoke/"


class TestBuildTaskCleanBuild(BuildEnvironmentBase):
    @mock.patch("readthedocs.projects.tasks.builds.retire_builder")
    @mock.patch("readthedocs.projects.tasks.builds.clean_build")
    @mock.patch("readthedocs.projects.tasks.builds.BuildDirector.setup_vcs")
    def test_retire_builder_and_fail_build_if_files_cant_be_removed(
        self, setup_vcs, clean_build, retire_builder
    ):
        clean_build.return_value = False
        self._trigger_update_docs_task()

        setup_vcs.assert_not_called()
        # Only retired from ``after_return``, since the files are still there.
        retire_builder.assert_called_once_with(build_id=self.build.pk)

    @mock.patch("readthedocs.projects.tasks.builds.retire_builder")
    @mock.patch("readthedocs.projects.tasks.builds.clean_build")
    @mock.patch("readthedocs.doc_builder.director.load_yaml_config")
    def test_retire_builder_if_files_cant_be_removed_after_build(
        self, load_yaml_config, clean_build, retire_builder
    ):
        load_yaml_config.return_value = get_build_config({}, validate=True)
        # Clean before the build, files left after the build.
        clean_build.side_effect = [True, False]
        self._trigger_update_docs_task()

        retire_builder.assert_called_once_with(build_id=self.build.pk)

    @mock.patch("readthedocs.projects.tasks.builds.retire_builder")
    @mock.patch("readthedocs.projects.tasks.builds.clean_build")
    @mock.patch("readthedocs.doc_builder.director.load_yaml_config")
    def test_retire_builder_once_if_files_cant_be_removed_and_terminate_on_finish(
        self, load_yaml_config, clean_build, retire_builder
    ):
        fixture.get(
            Feature,
            feature_id=Feature.TERMINATE_INSTANCE_ON_BUILD_FINISH,
            projects=[self.project],
        )
        load_yaml_config.return_value = get_build_config({}, validate=True)
        clean_build.side_effect = [True, False]
        self._trigger_update_docs_task()

        retire_builder.assert_called_once_with(build_id=self.build.pk)

    @mock.patch("readthedocs.projects.tasks.builds.retire_builder")
    @mock.patch("readthedocs.projects.tasks.builds.clean_build")
    @mock.patch("readthedocs.doc_builder.director.load_yaml_config")
    def test_retire_builder_on_finish(self, load_yaml_config, clean_build, retire_builder):
        fixture.get(
            Feature,
            feature_id=Feature.TERMINATE_INSTANCE_ON_BUILD_FINISH,
            projects=[self.project],
        )
        load_yaml_config.return_value = get_build_config({}, validate=True)
        clean_build.return_value = True
        self._trigger_update_docs_task()

        retire_builder.assert_called_once_with(build_id=self.build.pk)

    @mock.patch("readthedocs.projects.tasks.builds.retire_builder")
    @mock.patch("readthedocs.projects.tasks.builds.clean_build")
    @mock.patch("readthedocs.doc_builder.director.load_yaml_config")
    def test_dont_retire_builder_if_files_are_removed(
        self, load_yaml_config, clean_build, retire_builder
    ):
        load_yaml_config.return_value = get_build_config({}, validate=True)
        clean_build.return_value = True
        self._trigger_update_docs_task()
        retire_builder.assert_not_called()


class TestSyncRepositoryTask(BuildEnvironmentBase):
    def _trigger_sync_repository_task(self):
        sync_repository_task.delay(self.version.pk, build_api_key="1234")

    @mock.patch("readthedocs.projects.tasks.builds.retire_builder")
    @mock.patch("readthedocs.projects.tasks.builds.clean_build")
    @mock.patch("readthedocs.projects.tasks.builds.SyncRepositoryTask.execute")
    def test_retire_builder_and_fail_sync_if_files_cant_be_removed(
        self, execute, clean_build, retire_builder
    ):
        clean_build.return_value = False
        self._trigger_sync_repository_task()
        execute.assert_not_called()
        # Only retired from ``after_return``, since the files are still there.
        retire_builder.assert_called_once_with()

    @mock.patch("readthedocs.projects.tasks.builds.retire_builder")
    @mock.patch("readthedocs.projects.tasks.builds.clean_build")
    @mock.patch("readthedocs.projects.tasks.builds.SyncRepositoryTask.execute")
    def test_retire_builder_if_files_cant_be_removed_after_sync(
        self, execute, clean_build, retire_builder
    ):
        clean_build.side_effect = [True, False]
        self._trigger_sync_repository_task()
        execute.assert_called_once()
        retire_builder.assert_called_once_with()

    @mock.patch("readthedocs.projects.tasks.builds.clean_build", return_value=True)
    def test_clean_build_after_sync_repository(self, clean_build):
        self._trigger_sync_repository_task()
        # Called from ``before_start`` and ``after_return``.
        assert clean_build.call_count == 2

    @mock.patch("readthedocs.projects.tasks.builds.SyncRepositoryTask.execute")
    @mock.patch("readthedocs.projects.tasks.builds.clean_build", return_value=True)
    def test_clean_build_after_failure_in_sync_repository(self, clean_build, execute):
        execute.side_effect = Exception("Something weird happen")

        self._trigger_sync_repository_task()
        # Called from ``before_start`` and ``after_return``.
        assert clean_build.call_count == 2

    @pytest.mark.parametrize(
        "verbose_name",
        [
            "stable",
            "latest",
        ],
    )
    @mock.patch("readthedocs.projects.tasks.builds.SyncRepositoryTask.on_failure")
    def test_check_duplicate_reserved_version_latest(self, on_failure, verbose_name):
        # `repository.tags` and `repository.branch` both will return a tag/branch named `latest/stable`
        with mock.patch(
            "readthedocs.vcs_support.backends.git.Backend.lsremote",
            return_value=[
                [mock.MagicMock(identifier="branch/a1b2c3", verbose_name=verbose_name)],
                [mock.MagicMock(identifier="tag/a1b2c3", verbose_name=verbose_name)],
            ],
        ):
            self._trigger_sync_repository_task()

        on_failure.assert_called_once_with(
            # This argument is the exception we are intereste, but I don't know
            # how to assert it here. It's checked in the following assert.
            mock.ANY,
            mock.ANY,
            [self.version.pk],
            {
                "build_api_key": mock.ANY,
            },
            mock.ANY,
        )

        exception = on_failure.call_args[0][0]
        assert isinstance(exception, RepositoryError) == True
        assert exception.message_id == RepositoryError.DUPLICATED_RESERVED_VERSIONS

    @mock.patch("readthedocs.builds.tasks.sync_versions_task")
    @mock.patch("readthedocs.vcs_support.backends.git.Backend.lsremote")
    def test_skip_sync_version_task_if_lsremote_fails(self, lsremote, sync_versions_task):
        lsremote.side_effect = RepositoryError(RepositoryError.FAILED_TO_GET_VERSIONS)
        self._trigger_sync_repository_task()
        sync_versions_task.assert_not_called()

    @override_settings(ALLOW_PRIVATE_REPOS=True)
    @mock.patch("readthedocs.projects.tasks.builds.LocalBuildEnvironment")
    def test_git_ssh_command_set_when_syncing_versions(self, build_environment):
        """Test that GIT_SSH_COMMAND is set when ALLOW_PRIVATE_REPOS is True during sync."""
        self._trigger_sync_repository_task()

        # The environment is created in SyncRepositoryTask.execute()
        # We need to verify it was called with the correct environment variables
        build_environment.assert_called_once()
        call_kwargs = build_environment.call_args[1]
        env_vars = call_kwargs["environment"]

        # Verify GIT_SSH_COMMAND is set with the correct value
        assert "GIT_SSH_COMMAND" in env_vars
        assert env_vars["GIT_SSH_COMMAND"] == "ssh -o StrictHostKeyChecking=no -o UserKnownHostsFile=/dev/null"

        # Also verify the other expected environment variables are set
        assert env_vars["GIT_TERMINAL_PROMPT"] == "0"
        assert "READTHEDOCS_GIT_CLONE_TOKEN" in env_vars

    @override_settings(ALLOW_PRIVATE_REPOS=False)
    @mock.patch("readthedocs.projects.tasks.builds.LocalBuildEnvironment")
    def test_git_ssh_command_not_set_when_syncing_versions(self, build_environment):
        """Test that GIT_SSH_COMMAND is not set when ALLOW_PRIVATE_REPOS is False during sync."""
        self._trigger_sync_repository_task()

        # The environment is created in SyncRepositoryTask.execute()
        build_environment.assert_called_once()
        call_kwargs = build_environment.call_args[1]
        env_vars = call_kwargs["environment"]

        # Verify GIT_SSH_COMMAND is NOT set
        assert "GIT_SSH_COMMAND" not in env_vars

        # But other environment variables should still be set
        assert env_vars["GIT_TERMINAL_PROMPT"] == "0"
        assert "READTHEDOCS_GIT_CLONE_TOKEN" in env_vars
