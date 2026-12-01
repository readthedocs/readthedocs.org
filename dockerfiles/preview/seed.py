"""Seed data for dashboard previews: an admin user and builds in every state."""

from datetime import timedelta

from allauth.account.models import EmailAddress
from django.contrib.auth.models import User
from django.core.management import call_command
from django.utils import timezone

from readthedocs.builds.constants import BUILD_STATE_BUILDING
from readthedocs.builds.constants import BUILD_STATE_CANCELLED
from readthedocs.builds.constants import BUILD_STATE_FINISHED
from readthedocs.builds.constants import BUILD_STATE_TRIGGERED
from readthedocs.builds.constants import EXTERNAL
from readthedocs.builds.models import Build
from readthedocs.builds.models import BuildCommandResult
from readthedocs.builds.models import Version
from readthedocs.projects.models import Project


# The test_data projects belong to user 1, so create the admin first.
admin = User.objects.create_superuser("admin", "admin@example.com", "admin")
EmailAddress.objects.create(user=admin, email=admin.email, verified=True, primary=True)
call_command("loaddata", "test_data")

project = Project.objects.get(slug="read-the-docs")
latest = project.versions.get(slug="latest")
pull_request = Version.objects.create(
    project=project,
    slug="1234",
    verbose_name="1234",
    identifier="a1b2c3d4",
    type=EXTERNAL,
    active=True,
    built=True,
)

now = timezone.now()
builds = [
    (latest, BUILD_STATE_FINISHED, True, 3),
    (latest, BUILD_STATE_FINISHED, False, 2),
    (latest, BUILD_STATE_CANCELLED, False, 1),
    (pull_request, BUILD_STATE_FINISHED, True, 1),
    (latest, BUILD_STATE_BUILDING, False, 0),
    (pull_request, BUILD_STATE_TRIGGERED, False, 0),
]
for version, state, success, days_ago in builds:
    date = now - timedelta(days=days_ago, minutes=5)
    build = Build.objects.create(
        project=project,
        version=version,
        state=state,
        success=success,
        date=date,
        length=95 if state == BUILD_STATE_FINISHED else 0,
        commit="a1b2c3d4e5f6",
    )
    BuildCommandResult.objects.create(
        build=build,
        command="git clone --depth 1 https://github.com/readthedocs/readthedocs.org .",
        output="Cloning into '.'...",
        exit_code=0,
        start_time=date,
        end_time=date + timedelta(seconds=3),
    )
    if state == BUILD_STATE_FINISHED:
        BuildCommandResult.objects.create(
            build=build,
            command="python -m sphinx -T -b html -d _build/doctrees docs $READTHEDOCS_OUTPUT/html",
            output="build succeeded."
            if success
            else "Extension error: could not import extension foo",
            exit_code=0 if success else 2,
            start_time=date + timedelta(seconds=10),
            end_time=date + timedelta(seconds=90),
        )
