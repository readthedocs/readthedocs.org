"""Common utility functions."""

import datetime
import re
import uuid

import structlog
from django.conf import settings
from django.core.cache import cache
from django.core.mail import EmailMessage
from django.core.mail import EmailMultiAlternatives
from django.template.loader import render_to_string
from django.utils import timezone
from django.utils.functional import keep_lazy
from django.utils.safestring import SafeText
from django.utils.safestring import mark_safe
from django.utils.text import slugify as slugify_base

from readthedocs.builds.constants import BUILD_FINAL_STATES
from readthedocs.builds.constants import BUILD_STATE_CANCELLED
from readthedocs.builds.constants import BUILD_STATE_TRIGGERED
from readthedocs.builds.constants import BUILD_STATE_UPLOADING
from readthedocs.builds.constants import BUILD_STATUS_PENDING
from readthedocs.builds.constants import EXTERNAL
from readthedocs.doc_builder.exceptions import BuildCancelled
from readthedocs.doc_builder.exceptions import BuildMaxConcurrencyError
from readthedocs.notifications.models import Notification
from readthedocs.worker import app


log = structlog.get_logger(__name__)


def prepare_build(
    project,
    version=None,
    commit=None,
    is_uploaded=False,
    immutable=True,
):
    """
    Prepare a build in a Celery task for project and version.

    If project has a ``build_queue``, execute the task on this build queue. If
    project has ``skip=True``, the build is not triggered.

    :param project: project's documentation to be built
    :param version: version of the project to be built. Default: ``project.get_default_version()``
    :param commit: commit sha of the version required for sending build status reports
    :param immutable: whether or not create an immutable Celery signature
    :param is_uploaded: whether or not the build is using the upload API.
    :returns: Celery signature of update_docs_task and Build instance
    :rtype: tuple
    """
    # Avoid circular import
    from readthedocs.api.v2.models import BuildAPIKey
    from readthedocs.builds.models import Build
    from readthedocs.builds.tasks import send_build_notifications
    from readthedocs.projects.models import Feature
    from readthedocs.projects.models import Project
    from readthedocs.projects.models import WebHookEvent
    from readthedocs.projects.tasks.builds import update_docs_task
    from readthedocs.projects.tasks.utils import send_external_build_status

    structlog.contextvars.bind_contextvars(project_slug=project.slug)

    if not Project.objects.is_active(project):
        log.warning(
            "Build not triggered because project is not active.",
        )
        return (None, None)

    # Direct upload projects are never built by Read the Docs.
    # Checked before resolving the default version, since these projects may not have one yet.
    if project.is_direct_upload and not is_uploaded:
        log.info("Build not triggered because project uses direct upload.")
        return (None, None)

    if not version:
        default_version = project.get_default_version()
        version = project.versions.get(slug=default_version)

    if version.is_uploaded and not is_uploaded:
        log.info(
            "Build not triggered because version is uploaded.",
            version_slug=version.slug,
        )
        return (None, None)

    build = Build.objects.create(
        project=project,
        version=version,
        type="html",
        state=BUILD_STATE_TRIGGERED,
        success=True,
        commit=commit,
        is_uploaded=is_uploaded,
    )

    structlog.contextvars.bind_contextvars(
        build_id=build.id,
        version_slug=version.slug,
    )

    options = {}
    if project.build_queue:
        options["queue"] = project.build_queue

    # Set per-task time limit
    time_limit = project.container_time_limit or settings.BUILD_TIME_LIMIT

    # Add 20% overhead to task, to ensure the build can timeout and the task
    # will cleanly finish.
    options["soft_time_limit"] = time_limit
    options["time_limit"] = int(time_limit * 1.2)

    if commit:
        structlog.contextvars.bind_contextvars(commit=commit)

        # Send pending Build Status using Git Status API for External Builds.
        send_external_build_status(
            version_type=version.type,
            build_pk=build.id,
            commit=commit,
            status=BUILD_STATUS_PENDING,
        )

    if version.type != EXTERNAL:
        # Send notifications for build triggered.
        send_build_notifications.delay(
            version_pk=version.pk,
            build_pk=build.pk,
            event=WebHookEvent.BUILD_TRIGGERED,
        )

    # Reduce overhead when doing multiple push on the same version.
    # Only older builds, so builds triggered at the same time don't cancel each other.
    running_builds = version.builds.exclude(state__in=BUILD_FINAL_STATES).filter(pk__lt=build.pk)
    if running_builds.count() > 0:
        log.warning(
            "Canceling running builds automatically due a new one arrived.",
            running_builds=running_builds.count(),
        )

    # If there are builds triggered/running for this particular project and version,
    # we cancel all of them and trigger a new one for the latest commit received.
    for running_build in running_builds:
        cancel_build(running_build, message_id=BuildCancelled.CANCELLED_BY_NEWER_BUILD)

    # Start the build in X minutes and mark it as limited.
    # The build-isolated path enforces concurrency on the web side instead
    # (see :func:`admit_project_builds`), so this only applies to the legacy path.
    limit_reached, _, max_concurrent_builds = Build.objects.concurrent(project)
    if limit_reached and not project.has_feature(Feature.USE_BUILD_ISOLATED):
        log.warning(
            "Delaying tasks at trigger step due to concurrency limit.",
        )
        # Delay the start of the build for the build retry delay.
        # We're still triggering the task, but it won't run immediately,
        # and the user will be alerted in the UI from the Error below.
        options["countdown"] = settings.RTD_BUILDS_RETRY_DELAY
        options["max_retries"] = settings.RTD_BUILDS_MAX_RETRIES

        Notification.objects.add(
            message_id=BuildMaxConcurrencyError.LIMIT_REACHED,
            attached_to=build,
            dismissable=False,
            format_values={"limit": max_concurrent_builds},
        )

    _, build_api_key = BuildAPIKey.objects.create_key(project=project)

    # Disable ``ACKS_LATE`` for this particular build task to try out running builders longer than 1h.
    # At 1h exactly, the task is grabbed by another worker and re-executed,
    # even while it's still running on the original worker.
    # https://github.com/readthedocs/readthedocs.org/issues/12317
    if (
        project.has_feature(Feature.BUILD_NO_ACKS_LATE)
        or project.container_time_limit
        and project.container_time_limit > settings.BUILD_TIME_LIMIT
    ):
        log.info("Disabling ACKS_LATE for this particular build.")
        options["acks_late"] = False

    # Log all the extra options passed to the task
    structlog.contextvars.bind_contextvars(**options)

    # NOTE: call this log here as well to log all the context variables added
    # inside this function. This is useful when debugging.
    log.info("Build created and ready to be executed.")

    return (
        update_docs_task.signature(
            args=(
                version.pk,
                build.pk,
            ),
            kwargs={
                "build_commit": commit,
                "build_api_key": build_api_key,
            },
            options=options,
            immutable=True,
        ),
        build,
    )


def trigger_build(project, version=None, commit=None, from_webhook=False):
    """
    Trigger a Build.

    Helper that calls ``prepare_build`` and just effectively trigger the Celery
    task to be executed by a worker.

    When the project has ``Feature.USE_BUILD_ISOLATED`` enabled,
    the build is sent directly to a ``build:isolated*`` Celery queue
    (via :func:`submit_to_build_isolated` below). A worker on a
    dedicated EC2 instance picks it up and fetches build/project data from
    the API. Like the legacy builder, it runs the build code on the host and
    ``docker exec``s each command into a build container: one to clone the
    repository, then a ``readthedocs/build:<build.os>`` one to build the docs.
    See the ``readthedocs-builder`` repository for the broader design.

    :param project: project's documentation to be built
    :param version: version of the project to be built. Default: ``latest``
    :param commit: commit sha of the version required for sending build status reports
    :returns: Celery AsyncResult promise and Build instance
    :rtype: tuple
    """
    # Avoid circular import.
    from readthedocs.projects.models import Feature

    structlog.contextvars.bind_contextvars(
        project_slug=project.slug,
        version_slug=version.slug if version else None,
        version_type=version.type if version else None,
        commit=commit,
    )
    log.info("Triggering build.")

    if from_webhook and not project.has_valid_webhook:
        project.has_valid_webhook = True
        project.save()

    update_docs_task, build = prepare_build(
        project=project,
        version=version,
        commit=commit,
        immutable=True,
    )

    if (update_docs_task, build) == (None, None):
        # Build was skipped
        return (None, None)

    # Feature-flag dispatch: build-isolated path vs legacy Celery path.
    if project.has_feature(Feature.USE_BUILD_ISOLATED):
        # Call `admit_project_builds` to dispatch immediately if there is a slot free
        admit_project_builds(project)
        return None, build

    task = update_docs_task.apply_async()

    # FIXME: I'm using `isinstance` here because I wasn't able to mock this
    # properly when running tests and it fails when trying to save a
    # `mock.Mock` object in the database.
    #
    # Store the task_id in the build object to be able to cancel it later.
    if isinstance(task.id, (str, int)):
        build.task_id = task.id
        build.save()

    return task, build


def build_isolated_environment():
    """Environment passed to every task we dispatch to the build-isolated fleet."""
    environment = {
        "RTD_API_URL": getattr(settings, "RTD_API_URL", settings.PUBLIC_API_URL),
        "RTD_PRODUCTION_DOMAIN": settings.PRODUCTION_DOMAIN,
        "RTD_HEALTHCHECK_API_HOST": settings.SLUMBER_API_HOST,
        "RTD_ALLOW_PRIVATE_REPOS": str(settings.ALLOW_PRIVATE_REPOS),
    }
    if settings.RTD_DOCKER_COMPOSE:
        # Local dev: rustfs endpoint for storage boto3 calls, and an
        # API-via-nginx override so the worker can reach us on the
        # compose network. The build user defaults to ``docs`` (like
        # production) — the isolated builder has no bind-mounted docroot, so
        # there's no host-uid mismatch to work around.
        environment["AWS_S3_ENDPOINT_URL"] = settings.AWS_S3_ENDPOINT_URL or ""
        # Tells the builder it's running under docker-compose
        environment["RTD_DOCKER_COMPOSE"] = "1"
        # TODO: update ``RTD_API_URL`` in ``docker_compose.py`` once we
        # are fully migrated and remove this override here.
        environment["RTD_API_URL"] = "http://nginx"
    return environment


def sync_running_cache_key(project):
    """Set while a sync dispatched to the builders is running."""
    return f"sync-versions-isolated:{project.pk}:running"


def webhook_skipped_cache_key(project):
    """Set when a webhook didn't dispatch a sync because one was running."""
    return f"sync-versions-isolated:{project.pk}:webhook-skipped"


def trigger_sync_versions_isolated(project):
    """
    Dispatch the version sync to the build-isolated fleet.

    Only one sync per project runs at a time. A webhook that arrives while
    one is running is noted as skipped.

    The sync stops counting as running in ``sync_versions_task``,
    which the builder calls once it has collected the branch and tag names.
    That task also dispatches the follow-up sync if a webhook was skipped.
    """
    # Avoid circular import
    from readthedocs.api.v2.models import BuildAPIKey

    sync_already_running = not cache.add(sync_running_cache_key(project), True, 60)
    if sync_already_running:
        cache.set(webhook_skipped_cache_key(project), True, 60 * 10)
        log.info("Sync already running, skipping. It will sync again when it is done.")
        return

    _, build_api_key = BuildAPIKey.objects.create_key(project=project)
    app.send_task(
        settings.RTD_SYNC_REPOSITORY_ISOLATED_TASK_NAME,
        kwargs={
            "project_pk": project.pk,
            "build_api_key": build_api_key,
            "environment": build_isolated_environment(),
        },
        queue=settings.RTD_BUILD_ISOLATED_QUEUE,
    )


def submit_to_build_isolated(*, project, build):
    """
    Dispatch a build directly to its ``build:isolated*`` Celery queue.

    Called from :func:`trigger_build` when the project has
    ``USE_BUILD_ISOLATED`` set. The dispatched task runs on the
    build-isolated EC2 fleet for the project's ``build_queue``
    (``build:large`` -> ``build:isolated-large``). Worker code lives in the
    ``readthedocs-builder`` repository under ``worker/``.

    What this function does *not* do — deliberately — is any Git
    operation, YAML parsing, or resource resolution against
    ``.readthedocs.yaml``. That all happens in the worker, using the
    ``build_api_key`` we mint here to fetch build / project data from
    the API.
    """
    # Avoid circular import
    from readthedocs.api.v2.models import BuildAPIKey
    from readthedocs.builds.ec2 import get_build_isolated_queue
    from readthedocs.projects.models import Feature

    # TODO: create a build API key that's scoped to the build itself,
    # not the project.
    _, build_api_key = BuildAPIKey.objects.create_key(project=project)

    environment = build_isolated_environment()

    # Debug knob: ``KEEP_BUILD_ISOLATED_INSTANCE`` feature flag asks
    # the worker to skip its post-build self-terminate so the EC2 host
    # stays alive for inspection. Ignored in dev (no instance to keep).
    no_self_terminate = project.has_feature(Feature.KEEP_BUILD_ISOLATED_INSTANCE)

    queue = get_build_isolated_queue(project.build_queue)

    # Save the worker task id so ``cancel_build`` can revoke it, and record the
    # dispatch time so the reaper can spot builds no builder ever picked up.
    #
    # Saved before the task is sent: a builder picks the task up within
    # milliseconds, and admission dispatches again any build it still finds
    # without a task id.
    build.task_id = str(uuid.uuid4())
    build.dispatched_date = timezone.now()
    build.save(update_fields=["task_id", "dispatched_date"])

    log.info("Dispatching build to build-isolated queue.", queue=queue)
    result = app.send_task(
        settings.RTD_BUILD_ISOLATED_TASK_NAME,
        kwargs={
            "build_pk": build.pk,
            "build_api_key": build_api_key,
            "environment": environment,
            "no_self_terminate": no_self_terminate,
        },
        queue=queue,
        task_id=build.task_id,
    )

    return result, build


def _concurrency_lock_id(project):
    """
    Lock scope for build admission.

    The concurrency limit is shared across an organization (and across a
    project's translations), so admission must serialize over that whole scope,
    not just the single project — otherwise two projects in the same
    organization could both read the same free-slot count and over-admit.
    """
    organization = project.organization
    if organization:
        return f"admit-org-{organization.pk}"
    root = project.main_language_project or project
    return f"admit-project-{root.pk}"


def admit_project_builds(project):
    """
    Admit queued isolated builds for ``project`` up to the free-slot count.

    Concurrency for the build-isolated path is enforced here, on the ``web``
    side, rather than inside the build task. Builds sit in ``triggered`` until a
    slot frees; this dispatches the oldest ones to the fleet, FIFO.

    Called from the periodic ``admit_queued_builds`` beat task.
    """
    # Avoid circular import
    from readthedocs.builds.models import Build
    from readthedocs.builds.utils import memcache_lock
    from readthedocs.projects.models import Feature

    # The legacy path enforces concurrency inside the build task itself.
    if not project.has_feature(Feature.USE_BUILD_ISOLATED):
        return

    # Serialize admission across the whole concurrency scope so two passes can't
    # both read the same free-slot count and over-admit. Whoever holds the lock
    # drains the queue; concurrent passes are no-ops (they'd see the updated
    # count anyway once they acquire it).
    lock_expire = 60
    with memcache_lock(_concurrency_lock_id(project), lock_expire, app.oid) as acquired:
        if not acquired:
            return

        _, in_flight, max_concurrent = Build.objects.concurrent(project)
        free = max_concurrent - in_flight

        structlog.contextvars.bind_contextvars(project_slug=project.slug)

        # Only look at recently-triggered builds. A build sitting in
        # ``triggered`` for over a day is stuck, not queued, and the ``date``
        # index keeps this query fast.
        # Upload API builds wait in ``triggered`` for the user's zip, not for a
        # slot; ``complete/`` dispatches them explicitly.
        queued = project.builds.filter(
            state=BUILD_STATE_TRIGGERED,
            task_id__isnull=True,
            is_uploaded=False,
            date__gt=timezone.now() - datetime.timedelta(days=1),
        ).order_by("date")

        for position, build in enumerate(queued):
            with structlog.contextvars.bound_contextvars(build_id=build.pk):
                if position < free:
                    # Admit: clear the "waiting" notification and dispatch.
                    Notification.objects.cancel(
                        message_id=BuildMaxConcurrencyError.LIMIT_REACHED,
                        attached_to=build,
                    )
                    log.info("Admitting queued build.")
                    submit_to_build_isolated(project=project, build=build)
                else:
                    # Blocked by the concurrency limit: surface the wait in the UI.
                    # A later finish hook or the beat sweep will admit it.
                    log.info("Build queued due to concurrency limit.")
                    Notification.objects.add(
                        message_id=BuildMaxConcurrencyError.LIMIT_REACHED,
                        attached_to=build,
                        dismissable=False,
                        format_values={"limit": max_concurrent},
                    )


def cancel_build(build, message_id=BuildCancelled.CANCELLED_BY_USER):
    """
    Cancel a triggered/running build.

    The notification explaining why the build was cancelled is attached here,
    because the builder that gets interrupted doesn't know the reason.

    Depending on the current state of the build, it takes one approach or the other:

    - Triggered:
        Update the build status and tells Celery to revoke this task.
        Workers will know about this and will discard it.
    - Running:
        Communicate Celery to force the termination of the current build
        and rely on the worker to update the build's status.
    - Uploading or finished:
        Nothing to cancel. Builders ignore the cancellation while uploading,
        so the documentation is never left half uploaded.
    """
    if build.state in (*BUILD_FINAL_STATES, BUILD_STATE_UPLOADING):
        return

    Notification.objects.add(
        message_id=message_id,
        attached_to=build,
        dismissable=False,
    )

    if build.state == BUILD_STATE_TRIGGERED:
        # Since the task won't be executed at all, we need to update the
        # Build object here.
        build.state = BUILD_STATE_CANCELLED
        build.success = False

        # It is no longer waiting for a slot.
        Notification.objects.cancel(
            message_id=BuildMaxConcurrencyError.LIMIT_REACHED,
            attached_to=build,
        )

        build.length = 0
        build.save()

    if build.task_id:
        log.warning(
            "Canceling build.",
            project_slug=build.project.slug,
            version_slug=build.version.slug,
            build_id=build.pk,
            build_task_id=build.task_id,
        )

        # `terminate=True` is required for the child to attend our call
        # immediately when it's running the build. Otherwise, it finishes the
        # task.
        app.control.revoke(build.task_id, signal="SIGINT", terminate=True)


def send_email_from_object(email: EmailMultiAlternatives | EmailMessage):
    """Given an email object, send it using our send_email_task task."""
    from readthedocs.core.tasks import send_email_task

    html_content = None
    if isinstance(email, EmailMultiAlternatives):
        for content, mimetype in email.alternatives:
            if mimetype == "text/html":
                html_content = content
                break
    send_email_task.delay(
        recipient=email.to[0],
        subject=email.subject,
        content=email.body,
        content_html=html_content,
        from_email=email.from_email,
    )


def send_email(
    recipient,
    subject,
    template,
    template_html,
    context=None,
    request=None,
    from_email=None,
    **kwargs,
):
    """
    Alter context passed in and call email send task.

    .. seealso::

        Task :py:func:`readthedocs.core.tasks.send_email_task`
            Task that handles templating and sending email message
    """
    from ..tasks import send_email_task

    if context is None:
        context = {}
    context["uri"] = "{scheme}://{host}".format(
        scheme="https",
        host=settings.PRODUCTION_DOMAIN,
    )
    content = render_to_string(template, context)
    content_html = None
    if template_html:
        content_html = render_to_string(template_html, context)
    send_email_task.delay(
        recipient=recipient,
        subject=subject,
        content=content,
        content_html=content_html,
        from_email=from_email,
        **kwargs,
    )


@keep_lazy(str, SafeText)
def slugify(value, *args, **kwargs):
    """
    Add a DNS safe option to slugify.

    :param bool dns_safe: Replace special chars like underscores with ``-``.
     And remove trailing ``-``.
    """
    dns_safe = kwargs.pop("dns_safe", True)
    value = slugify_base(value, *args, **kwargs)
    if dns_safe:
        value = re.sub("[-_]+", "-", value)
        # DNS doesn't allow - at the beginning or end of subdomains
        value = mark_safe(value.strip("-"))
    return value


def get_cache_tag(*args):
    """
    Generate a cache tag from the given args.

    The final tag is composed of several parts
    that form a unique tag (like project and version slug).

    All parts are separated using a character that isn't
    allowed in slugs to avoid collisions.
    """
    return ":".join(args)


def extract_valid_attributes_for_model(model, attributes):
    """
    Extract the valid attributes for a model from a dictionary of attributes.

    :param model: Model class to extract the attributes for.
    :param attributes: Dictionary of attributes to extract.
    :returns: Tuple with the valid attributes and the invalid attributes if any.
    """
    attributes = attributes.copy()
    valid_field_names = {field.name for field in model._meta.get_fields()}
    valid_attributes = {}
    # We can't change a dictionary while interating over its keys,
    # so we make a copy of its keys.
    keys = list(attributes.keys())
    for key in keys:
        if key in valid_field_names:
            valid_attributes[key] = attributes.pop(key)
    return valid_attributes, attributes
