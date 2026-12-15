from django.contrib.auth.models import AnonymousUser
from django.contrib.auth.models import User
from django.test import override_settings
from django.utils import timezone
import django_dynamic_fixture as fixture
import pytest

from readthedocs.builds.constants import BRANCH
from readthedocs.builds.constants import EXTERNAL
from readthedocs.builds.models import Build
from readthedocs.builds.models import BuildCommandResult
from readthedocs.builds.models import Version
from readthedocs.organizations.models import Organization
from readthedocs.projects.constants import PRIVATE
from readthedocs.projects.constants import PUBLIC
from readthedocs.projects.models import Project
from readthedocs.subscriptions.constants import TYPE_CONCURRENT_BUILDS
from readthedocs.subscriptions.products import RTDProductFeature


@pytest.mark.django_db
class TestBuildQuerySet:
    @pytest.fixture(autouse=True)
    def setup_method(self, settings):
        settings.RTD_DEFAULT_FEATURES = dict(
            [RTDProductFeature(type=TYPE_CONCURRENT_BUILDS, value=4).to_item()]
        )

    def test_concurrent_builds(self):
        project = fixture.get(
            Project,
            max_concurrent_builds=None,
            main_language_project=None,
        )
        for state in ("triggered", "building", "cloning", "finished", "cancelled"):
            fixture.get(
                Build,
                project=project,
                state=state,
            )
        assert (False, 2, 4) == Build.objects.concurrent(project)
        for state in ("building", "cloning"):
            fixture.get(
                Build,
                project=project,
                state=state,
            )
        assert (True, 4, 4) == Build.objects.concurrent(project)

    def test_concurrent_builds_dispatched_triggered_counts(self):
        """
        A dispatched isolated build counts even while still ``triggered``.

        Once ``admit_project_builds`` dispatches a build to the
        build-isolated fleet (``dispatched_date`` set), it occupies a slot
        even while it waits in ``triggered`` for a builder to pick it up. A
        build still genuinely queued (no ``dispatched_date``) does not count.
        """
        project = fixture.get(
            Project,
            max_concurrent_builds=None,
            main_language_project=None,
        )
        # Genuinely queued: triggered, not yet dispatched -> does not count.
        fixture.get(
            Build,
            project=project,
            state="triggered",
            dispatched_date=None,
        )
        assert (False, 0, 4) == Build.objects.concurrent(project)

        # Dispatched to the fleet but not yet picked up: still triggered,
        # but it now occupies a slot.
        fixture.get(
            Build,
            project=project,
            state="triggered",
            dispatched_date=timezone.now(),
        )
        assert (False, 1, 4) == Build.objects.concurrent(project)

    def test_concurrent_builds_project_limited(self):
        project = fixture.get(
            Project,
            max_concurrent_builds=2,
            main_language_project=None,
        )
        for state in ("triggered", "building", "cloning", "finished", "cancelled"):
            fixture.get(
                Build,
                project=project,
                state=state,
            )
        assert (True, 2, 2) == Build.objects.concurrent(project)

    def test_concurrent_builds_translations(self):
        project = fixture.get(
            Project,
            max_concurrent_builds=None,
            main_language_project=None,
        )
        translation = fixture.get(
            Project,
            max_concurrent_builds=None,
            main_language_project=project,
        )
        for state in ("triggered", "building", "cloning", "finished", "cancelled"):
            fixture.get(
                Build,
                project=project,
                state=state,
            )
        assert (False, 2, 4) == Build.objects.concurrent(translation)

        for state in ("building", "cloning"):
            fixture.get(
                Build,
                project=translation,
                state=state,
            )
        assert (True, 4, 4) == Build.objects.concurrent(translation)
        assert (True, 4, 4) == Build.objects.concurrent(project)

    @override_settings(RTD_ALLOW_ORGANIZATIONS=True)
    def test_concurrent_builds_organization(self):
        organization = fixture.get(
            Organization,
            max_concurrent_builds=None,
        )

        for _ in range(2):
            project = fixture.get(
                Project,
                max_concurrent_builds=None,
                main_language_project=None,
            )
            organization.projects.add(project)

        for project in organization.projects.all():
            for state in ("triggered", "building", "cloning", "finished", "cancelled"):
                fixture.get(
                    Build,
                    project=project,
                    state=state,
                )

        project = organization.projects.first()
        assert (True, 4, 4) == Build.objects.concurrent(project)
        for state in ("building", "cloning"):
            fixture.get(
                Build,
                project=project,
                state=state,
            )
        assert (True, 6, 4) == Build.objects.concurrent(project)

    @override_settings(RTD_ALLOW_ORGANIZATIONS=True)
    def test_concurrent_builds_organization_limited(self):
        organization = fixture.get(
            Organization,
            max_concurrent_builds=10,
        )
        project_with_builds = fixture.get(
            Project,
            max_concurrent_builds=None,
            main_language_project=None,
        )
        project_without_builds = fixture.get(
            Project,
            max_concurrent_builds=None,
            main_language_project=None,
        )
        organization.projects.add(project_with_builds)
        organization.projects.add(project_without_builds)
        for state in ("triggered", "building", "cloning", "finished", "cancelled"):
            fixture.get(
                Build,
                project=project_with_builds,
                state=state,
            )
        # Calling it with ``project_without_builds`` should count the builds
        # from ``project_with_builds`` as well
        assert (False, 2, 10) == Build.objects.concurrent(project_without_builds)

    @override_settings(RTD_ALLOW_ORGANIZATIONS=True)
    def test_concurrent_builds_organization_and_project_limited(self):
        organization = fixture.get(
            Organization,
            max_concurrent_builds=10,
        )
        project_limited = fixture.get(
            Project,
            max_concurrent_builds=2,
            main_language_project=None,
        )
        project_not_limited = fixture.get(
            Project,
            max_concurrent_builds=None,
            main_language_project=None,
        )
        organization.projects.add(project_limited)
        organization.projects.add(project_not_limited)
        for state in ("triggered", "building", "cloning", "finished", "cancelled"):
            fixture.get(
                Build,
                project=project_limited,
                state=state,
            )
        assert (True, 2, 2) == Build.objects.concurrent(project_limited)
        assert (False, 2, 10) == Build.objects.concurrent(project_not_limited)

    def test_build_commands_public_same_as_builds(self):
        public_project = fixture.get(
            Project,
            privacy_level=PUBLIC,
            external_builds_privacy_level=PUBLIC,
        )
        private_project = fixture.get(
            Project,
            privacy_level=PRIVATE,
            external_builds_privacy_level=PRIVATE,
        )
        for project in (public_project, private_project):
            for version_type, privacy_level in (
                (BRANCH, PUBLIC),
                (BRANCH, PRIVATE),
                (EXTERNAL, PUBLIC),
            ):
                version = fixture.get(
                    Version,
                    project=project,
                    type=version_type,
                    privacy_level=privacy_level,
                )
                build = fixture.get(Build, project=project, version=version)
                fixture.get(BuildCommandResult, build=build)

        public_builds = Build.objects.public()
        assert public_builds.count() == 2
        assert set(
            BuildCommandResult.objects.public().values_list("build", flat=True)
        ) == set(public_builds.values_list("pk", flat=True))

    @pytest.mark.parametrize("allow_organizations", [True, False])
    @pytest.mark.parametrize("project_privacy", [PUBLIC, PRIVATE])
    @pytest.mark.parametrize("external_privacy", [PUBLIC, PRIVATE])
    def test_public_from_project_matches_public(
        self, settings, external_privacy, project_privacy, allow_organizations
    ):
        settings.RTD_ALLOW_ORGANIZATIONS = allow_organizations
        owner = fixture.get(User)
        project = fixture.get(
            Project,
            users=[owner],
            privacy_level=project_privacy,
            external_builds_privacy_level=external_privacy,
            versions=[],
        )
        fixture.get(Organization, owners=[owner], projects=[project])
        for version_type in (BRANCH, EXTERNAL):
            for privacy_level in (PUBLIC, PRIVATE):
                version = fixture.get(
                    Version,
                    project=project,
                    type=version_type,
                    privacy_level=privacy_level,
                )
                fixture.get(Build, project=project, version=version)
        fixture.get(Build, project=project, version=None)
        fixture.get(Build)

        superuser = fixture.get(User, is_superuser=True)
        for user in (None, AnonymousUser(), fixture.get(User), owner, superuser):
            expected = set(Build.objects.public(user=user).filter(project=project))
            assert set(Build.objects.public(user=user, project=project)) == expected

        assert Build.objects.public(user=owner, project=project).count() == 5
