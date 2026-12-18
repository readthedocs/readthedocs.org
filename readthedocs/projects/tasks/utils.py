import datetime
import os
import re
import socket
from pathlib import Path

import boto3
import structlog
from botocore.exceptions import ClientError
from celery.worker.request import Request
from django.conf import settings
from django.core.exceptions import SuspiciousFileOperation
from django.core.exceptions import ValidationError
from django.db.models import Q
from django.utils import timezone
from docker import APIClient

from readthedocs.builds.constants import BUILD_FINAL_STATES
from readthedocs.builds.constants import BUILD_STATE_TRIGGERED
from readthedocs.builds.constants import BUILD_STATE_UPLOADING
from readthedocs.builds.constants import EXTERNAL
from readthedocs.builds.models import Build
from readthedocs.builds.models import Version
from readthedocs.builds.tasks import finish_inactive_build
from readthedocs.builds.tasks import send_build_status
from readthedocs.core.utils.filesystem import assert_path_is_inside_docroot
from readthedocs.core.utils.filesystem import safe_rmtree
from readthedocs.doc_builder.constants import DOCKER_SOCKET
from readthedocs.doc_builder.constants import DOCKER_VERSION
from readthedocs.projects.models import Project
from readthedocs.projects.signals import files_changed
from readthedocs.storage import build_media_storage
from readthedocs.worker import app


log = structlog.get_logger(__name__)


# Maximum time to wait for the container that removes the build files as root.
# 3 minutes in seconds.
CLEAN_BUILD_CONTAINER_TIMEOUT = 3 * 60
# Uploads run on the host after the build container, which sends the healthchecks, is gone.
UPLOAD_HEALTHCHECK_TIMEOUT = 10 * 60


def clean_build(version=None):
    """
    Remove the files used by builds.

    If a version is given, all the files of its project are removed
    (``Project.doc_path``, the directory mounted into the build container),
    not only the ones from this version, since builds can write anywhere in that directory.
    Otherwise, DOCROOT (e.g. ``user_builds/``) is removed completely.

    Builders run a single build at a time,
    so there are no other builds using these files.

    :returns: ``True`` if all the files were removed.
    """
    path = version.project.doc_path if version else settings.DOCROOT
    log.info("Removing build files.", path=path)
    safe_rmtree(path, ignore_errors=True)

    # SECURITY: builds can leave files that can't be removed by the user running
    # the builder (e.g. owned by root, or without permissions).
    # Those files must never be accessible from other builds.
    # lexists() doesn't follow symlinks.
    if os.path.lexists(path):
        # Log so we keep a watch on this.
        log.error("Build files couldn't be removed, trying to remove them as root.", path=path)
        try:
            _remove_as_root(path)
        except SuspiciousFileOperation:
            # Already logged, the path is checked below.
            pass
        safe_rmtree(path, ignore_errors=True)

        # The directory itself could be owned by root without permissions
        # for the user running the builder (e.g. ``chmod 700``).
        # It can still be removed once it's empty,
        # since that only requires permissions on its parent directory.
        if os.path.isdir(path) and not os.path.islink(path):
            try:
                os.rmdir(path)
            except OSError:
                # Not empty, the path is checked below.
                pass

    # NOTE: This should never happen, unless we missed something.
    if os.path.lexists(path):
        log.error("Build files couldn't be removed.", path=path)
        return False
    return True


def _remove_as_root(path):
    """
    Remove the content of ``path`` from a Docker container running as root.

    If a build was able to create files that can't be removed by the user running the builder,
    we should be able to remove them from a container running as root.
    """
    # The builder paths aren't paths on the Docker host.
    if not settings.DOCKER_ENABLE or settings.RTD_DOCKER_COMPOSE:
        log.info("Skipping removing build files as root.", path=path)
        return

    # NOTE: this should never happen, unless our assumption are wrong.
    if os.path.islink(path):
        log.error("Not removing build files as root, path is a symlink.", path=path)
        raise SuspiciousFileOperation(path)

    assert_path_is_inside_docroot(Path(path))

    log.info("Removing build files as root.", path=path)
    client = APIClient(base_url=DOCKER_SOCKET, version=DOCKER_VERSION)
    container = None
    try:
        container = client.create_container(
            image=settings.RTD_DOCKER_CLONE_IMAGE,
            # `find` doesn't follow symlinks, it removes the symlinks themselves.
            command=[
                "find",
                "/cleanup",
                # Don't remove the root of the cleanup directory, only its content.
                "-mindepth",
                "1",
                "-delete",
            ],
            user="root",
            network_disabled=True,
            host_config=client.create_host_config(
                binds={path: {"bind": "/cleanup", "mode": "rw"}},
                network_mode="none",
            ),
        )
        client.start(container=container)
        client.wait(container=container, timeout=CLEAN_BUILD_CONTAINER_TIMEOUT)
    except Exception:
        log.exception("Error removing build files as root.", path=path)
    finally:
        if container:
            try:
                client.remove_container(container=container, force=True)
            except Exception:
                log.exception("Error removing the container used to remove build files.")


def retire_builder(build_id=None):
    """
    Stop this builder from running more tasks, and terminate its instance.

    :returns: ``True`` if this worker stopped consuming new tasks.
    """
    if settings.RTD_DOCKER_COMPOSE:
        log.info("Running development environment. Skipping builder retirement.")
        return False

    # Stop consuming new tasks first so this worker doesn't grab a
    # build that would be killed mid-flight when the instance is
    # terminated.
    log.info("Retiring builder. Stopping this worker from consuming new tasks.")
    return stop_consuming_tasks_and_terminate(build_id=build_id)


@app.task(queue="web")
def remove_build_storage_paths(paths):
    """
    Remove artifacts from build media storage (cloud or local storage).

    :param paths: list of paths in build media storage to delete
    """
    log.info("Removing path from media storage.", paths=paths)
    for storage_path in paths:
        build_media_storage.delete_directory(storage_path)


def clean_project_resources(project, version=None, version_slug=None):
    """
    Delete all extra resources used by `version` of `project`.

    It removes:

    - Artifacts from storage.
    - Search indexes from ES.
    - Imported files.

    :param version: Version instance. If isn't given,
     all resources of `project` will be deleted.
    :param version_slug: The version slug to use.
     Version resources are stored using the version's slug,
     since slugs can change, we need to be able to provide a different slug
     sometimes to clean old resources.

    .. note::

       This function shouldn't delete objects that can't be recreated
       by re-activating the version (e.g. page views, search queries),
       as it's used when a version is deactivated.

    .. note::

       This function is usually called just before deleting project.
       Make sure to not depend on the project object inside the tasks.
    """
    version_slug = version_slug or version.slug if version else None

    # Remove storage paths
    storage_paths = []
    if version:
        storage_paths = version.get_storage_paths(version_slug=version_slug)
    else:
        storage_paths = project.get_storage_paths()
    remove_build_storage_paths.delay(storage_paths)

    # Remove indexes
    from .search import remove_search_indexes  # noqa

    remove_search_indexes.delay(
        project_slug=project.slug,
        version_slug=version_slug,
    )

    # NOTE: We use _raw_delete to avoid Django fetching all objects
    # before the deletion. Be careful when using _raw_delete, signals
    # won't be sent, and can cause integrity problems if the model
    # has relations with other models.
    if version:
        qs = version.imported_files.all()
        qs._raw_delete(qs.db)
    else:
        qs = project.imported_files.all()
        qs._raw_delete(qs.db)


@app.task()
def finish_unhealthy_builds():
    """
    Finish builds that will never complete on their own.

    Two cases, both marked ``success=False`` and ``state=CANCELLED`` with an
    ``error`` communicated to the user:

    - **Inactive:** a running build whose last healthcheck was more than
      ``RTD_BUILD_HEALTHCHECK_TIMEOUT`` seconds ago (its builder went silent).
      Uploading builds get ``UPLOAD_HEALTHCHECK_TIMEOUT`` instead,
      since the container sending the healthchecks is gone by then.

    - **Lost:** an build-isolated build that was dispatched to the fleet more
      than ``RTD_BUILD_DISPATCH_TIMEOUT`` seconds ago but no builder ever picked
      it up (still ``triggered``). ``dispatched_date`` is only set on the
      isolated path, so this never touches legacy builds.
    """
    log.debug("Running task to finish unhealthy builds.")
    healthcheck_delta = datetime.timedelta(seconds=settings.RTD_BUILD_HEALTHCHECK_TIMEOUT)
    dispatch_delta = datetime.timedelta(seconds=settings.RTD_BUILD_DISPATCH_TIMEOUT)
    # Grab 3 days old at most to use a fast DB index
    recent = Q(date__gt=timezone.now() - datetime.timedelta(days=3))
    upload_delta = datetime.timedelta(seconds=UPLOAD_HEALTHCHECK_TIMEOUT)
    inactive = ~Q(state__in=[*BUILD_FINAL_STATES, BUILD_STATE_UPLOADING]) & Q(
        healthcheck__lt=timezone.now() - healthcheck_delta
    )
    inactive_uploading = Q(state=BUILD_STATE_UPLOADING) & Q(
        healthcheck__lt=timezone.now() - upload_delta
    )
    lost = Q(state=BUILD_STATE_TRIGGERED) & Q(dispatched_date__lt=timezone.now() - dispatch_delta)
    # NOTE: Builds created using the upload API are omitted from this query since they don't have healthchecks.
    # They are terminated in a different task (finish_inactive_uploaded_builds).
    not_upload = ~Q(is_uploaded=True)
    query = recent & not_upload & (inactive | inactive_uploading | lost)

    projects_finished = set()
    builds_finished = []
    builds = Build.objects.filter(query)[:50]
    for build in builds:
        finish_inactive_build(build)
        builds_finished.append(build.pk)
        projects_finished.add(build.project.slug)

    if builds_finished:
        log.info(
            'Builds marked as "Terminated due inactivity" (not healthcheck received).',
            count=len(builds_finished),
            project_slugs=projects_finished,
            build_pks=builds_finished,
        )


@app.task(queue="web")
def purge_docs_cdn(version_id):
    """
    Purge the docs of the given version from the CDN.

    Triggered as soon as a build finishes uploading its artifacts, so users
    see the new docs right away, without waiting for search indexing
    (``index_build``), which runs on the ``reindex`` queue,
    where a backlog can delay it long after the build has finished.

    Not to be confused with ``Version.purge_cdn``,
    which signals version *metadata* changes (``version_changed``).
    """
    version = Version.objects.filter(pk=version_id).select_related("project").first()
    if not version:
        log.debug("Skipping CDN purge. Version doesn't exist.", version_id=version_id)
        return

    files_changed.send(
        sender=Project,
        project=version.project,
        version=version,
    )


def send_external_build_status(version_type, build_pk, commit, status):
    """
    Check if build is external and Send Build Status for project external versions.

     :param version_type: Version type e.g EXTERNAL, BRANCH, TAG
     :param build_pk: Build pk
     :param commit: commit sha of the pull/merge request
     :param status: build status failed, pending, success, or skipped to be sent.
    """

    # Send status reports for only External (pull/merge request) Versions.
    if version_type == EXTERNAL:
        # call the task that actually send the build status.
        send_build_status.delay(build_pk, commit, status)


@app.task(queue="web")
def set_builder_scale_in_protection(builder, protected_from_scale_in, build_id=None):
    """
    Set scale-in protection on this builder ``builder``.

    This way, AWS will not scale-in this builder while it's building the documentation.
    This is pretty useful for long running tasks.
    """
    structlog.contextvars.bind_contextvars(
        build_id=build_id,
        builder=builder,
        protected_from_scale_in=protected_from_scale_in,
    )

    if settings.DEBUG or settings.RTD_DOCKER_COMPOSE:
        log.info(
            "Running development environment. Skipping scale-in protection.",
        )
        return

    asg = boto3.client(
        "autoscaling",
        aws_access_key_id=settings.RTD_AWS_SCALE_IN_ACCESS_KEY,
        aws_secret_access_key=settings.RTD_AWS_SCALE_IN_SECRET_ACCESS_KEY,
        region_name=settings.RTD_AWS_SCALE_IN_REGION_NAME,
    )

    # web-extra-i-0c3e866c4e323928f
    hostname_match = re.match(r"([a-z\-]+)-(i-[a-f0-9]+)", builder)
    if not hostname_match:
        log.warning(
            "Unable to set scale-in protection. Hostname name matching not found.",
        )
        return
    scaling_group, instance_id = hostname_match.groups()

    # Set protection on instance
    try:
        asg.set_instance_protection(
            InstanceIds=[instance_id],
            AutoScalingGroupName=scaling_group,
            ProtectedFromScaleIn=protected_from_scale_in,
        )
    except ValidationError, ClientError:
        # Don't log these as exceptions,
        # since there isn't much we can do about it here.
        log.info("Failed when trying to set instance protection.")
    except Exception:
        log.exception("Unexpected error when trying to set instance protection.")


def stop_consuming_tasks_and_terminate(build_id):
    """
    Tell this Celery worker to stop fetching new tasks from its queues.

    The currently-running task keeps going until it finishes; the worker
    simply won't pick up anything new. This is used before terminating the
    instance so we don't grab a build that would be killed mid-flight on
    shutdown.

    :returns: ``True`` if this worker stopped consuming new tasks.
    """
    terminate_instance = False
    active_queues = ["build:default", "build:large"]
    hostname = socket.gethostname()
    for queue in active_queues:
        node_name = f"{queue}@{hostname}"
        log.info("Cancelling consumer.", queue=queue, node=node_name)

        reply = app.control.cancel_consumer(queue, destination=[node_name], reply=True)
        if len(reply) > 0 and node_name in reply[0] and "ok" in reply[0][node_name]:
            terminate_instance = True

    if terminate_instance:
        hostname_match = re.match(r"([a-z\-]+)-(i-[a-f0-9]+)", hostname)
        if not hostname_match:
            log.warning(
                "Unable to terminate instance. Hostname name matching not found.",
                hostname=hostname,
                build_id=build_id,
            )
            return terminate_instance

        _, instance_id = hostname_match.groups()
        log.info(
            "Terminating the instance...",
            hostname=hostname,
            instance_id=instance_id,
        )
        terminate_builder_instance.delay(
            instance_id=instance_id,
            build_id=build_id,
        )
    return terminate_instance


@app.task(queue="web")
def terminate_builder_instance(instance_id, build_id=None):
    """
    Terminate the builder instance ``instance_id`` after a build finishes.

    This is used for ephemeral build instances (one build per instance): once
    the build is done, the instance is no longer needed. We let the Auto
    Scaling Group launch a fresh replacement to keep the desired capacity.
    """
    structlog.contextvars.bind_contextvars(
        build_id=build_id,
        builder=instance_id,
    )

    asg = boto3.client(
        "autoscaling",
        aws_access_key_id=settings.RTD_AWS_SCALE_IN_ACCESS_KEY,
        aws_secret_access_key=settings.RTD_AWS_SCALE_IN_SECRET_ACCESS_KEY,
        region_name=settings.RTD_AWS_SCALE_IN_REGION_NAME,
    )

    try:
        asg.terminate_instance_in_auto_scaling_group(
            InstanceId=instance_id,
            ShouldDecrementDesiredCapacity=False,
        )
    except ValidationError, ClientError:
        # Don't log these as exceptions,
        # since there isn't much we can do about it here.
        log.info("Failed when trying to terminate instance.", instance_id=instance_id)
    except Exception:
        log.exception(
            "Unexpected error when trying to terminate instance.", instance_id=instance_id
        )


class BuildRequest(Request):
    def on_timeout(self, soft, timeout):
        super().on_timeout(soft, timeout)

        structlog.contextvars.bind_contextvars(
            task_name=self.task.name,
            project_slug=self.task.data.project.slug,
            build_id=self.task.data.build["id"],
            timeout=timeout,
            soft=soft,
        )
        if soft:
            log.warning("Build is taking too much time. Risk to be killed soon.")
        else:
            log.warning("A timeout was enforced for task.")
