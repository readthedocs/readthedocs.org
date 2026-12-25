import datetime
import json

import requests
import structlog
from django.conf import settings
from django.contrib.contenttypes.models import ContentType
from django.core.cache import cache
from django.db.models import Exists
from django.db.models import OuterRef
from django.urls import reverse
from django.utils import timezone
from django.utils.translation import gettext_lazy as _

from readthedocs import __version__
from readthedocs.api.v2.utils import delete_versions_from_db
from readthedocs.api.v2.utils import get_deleted_active_versions
from readthedocs.api.v2.utils import run_version_automation_rules
from readthedocs.api.v2.utils import sync_versions_to_db
from readthedocs.builds.constants import ADMIT_LOCK_EXPIRE
from readthedocs.builds.constants import ARCHIVE_LOCK_EXPIRE
from readthedocs.builds.constants import BRANCH
from readthedocs.builds.constants import BUILD_FINAL_STATES
from readthedocs.builds.constants import BUILD_STATE_CANCELLED
from readthedocs.builds.constants import BUILD_STATE_TRIGGERED
from readthedocs.builds.constants import BUILD_STATUS_FAILURE
from readthedocs.builds.constants import BUILD_STATUS_SKIPPED
from readthedocs.builds.constants import BUILD_STATUS_SUCCESS
from readthedocs.builds.constants import EXTERNAL
from readthedocs.builds.constants import EXTERNAL_VERSION_STATE_CLOSED
from readthedocs.builds.constants import TAG
from readthedocs.builds.ec2 import ensure_warm_buffer
from readthedocs.builds.models import Build
from readthedocs.builds.models import BuildConfig
from readthedocs.builds.models import Version
from readthedocs.builds.reporting import get_build_overview
from readthedocs.builds.utils import memcache_lock
from readthedocs.core.utils import admit_project_builds
from readthedocs.core.utils import send_email
from readthedocs.core.utils import sync_running_cache_key
from readthedocs.core.utils import trigger_build
from readthedocs.core.utils import trigger_sync_versions_isolated
from readthedocs.core.utils import webhook_skipped_cache_key
from readthedocs.core.utils.db import delete_in_batches
from readthedocs.doc_builder.exceptions import BuildAppError
from readthedocs.doc_builder.exceptions import BuildUserError
from readthedocs.integrations.models import HttpExchange
from readthedocs.notifications.constants import ERROR
from readthedocs.notifications.models import Notification
from readthedocs.oauth.constants import GITHUB
from readthedocs.oauth.notifications import MESSAGE_OAUTH_BUILD_STATUS_FAILURE
from readthedocs.oauth.notifications import MESSAGE_OAUTH_BUILD_STATUS_FAILURE_GITHUB
from readthedocs.projects.models import Project
from readthedocs.projects.models import WebHookEvent
from readthedocs.storage import build_commands_storage
from readthedocs.worker import app


log = structlog.get_logger(__name__)


@app.task(queue="autoscaling", bind=True)
def set_build_isolated_desired_capacity(self):
    """
    Keep the build-isolated fleet's desired capacity at "dispatched builds + buffer".

    Runs every few seconds from beat.
    """
    lock_id = f"{self.name}-lock"
    with memcache_lock(lock_id, lock_expire=10, app_identifier=self.app.oid) as acquired:
        if not acquired:
            log.warning("Build-isolated desired capacity task still locked.")
            return False
        ensure_warm_buffer()
    return True


@app.task(queue="web", bind=True)
def archive_builds_task(self, days=14, limit=200):
    """
    Task to archive old builds to cold storage.

    :arg days: Find builds older than `days` days.
    :arg delete: If True, deletes BuildCommand objects after archiving them
    """
    if not settings.RTD_SAVE_BUILD_COMMANDS_TO_STORAGE:
        return

    lock_id = "{0}-lock".format(self.name)
    with memcache_lock(lock_id, ARCHIVE_LOCK_EXPIRE, self.app.oid) as acquired:
        if not acquired:
            log.warning("Archive Builds Task still locked")
            return False

        max_date = timezone.now() - timezone.timedelta(days=days)
        queryset = (
            Build.objects.exclude(cold_storage=True)
            .filter(
                date__lt=max_date,
                date__gt=max_date - timezone.timedelta(days=90),
            )
            .prefetch_related("commands")
            .only("date", "cold_storage")[:limit]
        )
        for build in queryset:
            build.move_to_cold_storage()


@app.task(queue="web")
def delete_closed_external_versions(limit=200, days=30 * 3):
    """
    Delete external versions that have been marked as closed after ``days``.

    The commit status is not re-sent. GitHub statuses belong to the commit, not
    the PR, and are immutable once created, so the original one stays after the
    PR is closed. Re-sending it months later only re-triggers other integrations.

    See https://github.com/readthedocs/readthedocs.org/issues/13372 and
    https://github.blog/news-insights/the-library/commit-status-api/
    """
    days_ago = timezone.now() - timezone.timedelta(days=days)
    queryset = Version.external.filter(
        state=EXTERNAL_VERSION_STATE_CLOSED,
        modified__lte=days_ago,
    ).order_by("modified")[:limit]
    for version in queryset:
        log.info(
            "Removing external version.",
            project_slug=version.project.slug,
            version_slug=version.slug,
        )
        version.delete()


def finish_inactive_build(build):
    """
    Finish a build that has been detected as inactive.

    The state of the build is set to cancelled, and a notification is attached
    to the build to inform the user why it was terminated.

    In case the build is still running, we also revoke the Celery task to cancel it.
    """
    # Decide the message before touching the build, since cancelling changes its state.
    # An uploaded build still in the triggered state with no task is one whose
    # complete call never came (see ``BuildQuerySet.pending_upload``),
    # so the upload is what went missing, not the build.
    message_id = BuildAppError.BUILD_TERMINATED_DUE_INACTIVITY
    if build.is_uploaded and build.state == BUILD_STATE_TRIGGERED and not build.task_id:
        message_id = BuildUserError.BUILD_ARTIFACTS_ZIP_NEVER_UPLOADED
    log.info(
        "Finishing inactive build.",
        build_id=build.pk,
        project_slug=build.project.slug,
        version_slug=build.version_slug,
    )
    build.success = False
    build.state = BUILD_STATE_CANCELLED
    build.save()

    # Tell Celery to cancel this task in case it's in a zombie state.
    if build.task_id:
        app.control.revoke(build.task_id, signal="SIGINT", terminate=True)

    Notification.objects.add(
        message_id=message_id,
        attached_to=build,
    )


@app.task(queue="web")
def finish_inactive_uploaded_builds():
    """
    Finish builds created using the upload API that are inactive.

    - Finish builds that were never uploaded, and have been inactive past the expiration time.
    - Finish builds where a post-upload task was triggered, but never finished.
    """
    expired = timezone.now() - datetime.timedelta(
        seconds=settings.RTD_UPLOAD_API_UPLOAD_URL_EXPIRATION_TIME
    )
    # Finish builds where the upload was never completed.
    # NOTE: select related on project, since finish_inactive_build uses it for logging.
    expired_builds = (
        Build.objects.pending_upload().filter(date__lt=expired).select_related("project")
    )
    for build in expired_builds:
        finish_inactive_build(build)

    # Finish builds that were uploaded, but didn't finish.
    # NOTE: select related on project, since finish_inactive_build uses it for logging.
    inactive_builds = (
        Build.objects.filter(
            is_uploaded=True,
            # We don't have a health check for builds using the upload API,
            # so finish any builds that haven't finished after 6 hours.
            date__lt=timezone.now() - datetime.timedelta(hours=6),
            # Limit to recent builds, so the query uses the index on ``date``.
            date__gt=timezone.now() - datetime.timedelta(days=3),
        )
        .exclude(state__in=BUILD_FINAL_STATES)
        .select_related("project")
    )
    for build in inactive_builds:
        finish_inactive_build(build)


@app.task(max_retries=1, default_retry_delay=60, queue="web")
def sync_versions_task(project_pk, tags_data, branches_data, **kwargs):
    """
    Sync the version data in the repo (from build server) into our database.

    Creates new Version objects for tags/branches that aren't tracked in the database,
    and deletes Version objects for tags/branches that don't exists in the repository.

    :param tags_data: List of dictionaries with ``verbose_name`` and ``identifier``
                      Example: [
                          {"verbose_name": "v1.0.0",
                           "identifier": "67a9035990f44cb33091026d7453d51606350519"},
                      ].
    :param branches_data: Same as ``tags_data`` but for branches (branch name, branch identifier).
                      Example: [
                          {"verbose_name": "latest",
                           "identifier": "main"},
                      ].
    :returns: `True` or `False` if the task succeeded.
    """
    project = Project.objects.get(pk=project_pk)
    # Syncs for a project run one at a time, and webhooks that arrive
    # while one is running share a single follow-up sync:
    #
    # 1. A webhook arrives and no sync is running: a sync is dispatched.
    # 2. More webhooks arrive while it runs: nothing is dispatched,
    #    they are only noted as skipped.
    # 3. The sync ends here. If a webhook was skipped, start again from step 1.
    #
    # The running sync may have read the repository before a skipped webhook's change,
    # the follow-up sync reads it after, so the last webhook is always covered.
    try:
        return _sync_versions(project, tags_data, branches_data)
    finally:
        webhook_skipped_key = webhook_skipped_cache_key(project)
        webhook_was_skipped = cache.get(webhook_skipped_key)
        cache.delete(webhook_skipped_key)
        cache.delete(sync_running_cache_key(project))
        if webhook_was_skipped:
            trigger_sync_versions_isolated(project)


def _sync_versions(project, tags_data, branches_data):
    # If the currently highest non-prerelease version is active, then make
    # the new latest version active as well.
    current_stable = project.get_original_stable_version()
    if current_stable is not None:
        activate_new_stable = current_stable.active
    else:
        activate_new_stable = False

    try:
        # Update All Versions
        added_versions = set()
        result = sync_versions_to_db(
            project=project,
            versions=tags_data,
            type=TAG,
        )
        added_versions.update(result)

        result = sync_versions_to_db(
            project=project,
            versions=branches_data,
            type=BRANCH,
        )
        added_versions.update(result)

        delete_versions_from_db(
            project=project,
            tags_data=tags_data,
            branches_data=branches_data,
        )
        deleted_active_versions = get_deleted_active_versions(
            project=project,
            tags_data=tags_data,
            branches_data=branches_data,
        )
    except Exception:
        log.exception("Sync Versions Error")
        return False

    try:
        # The order of added_versions isn't deterministic.
        # We don't track the commit time or any other metadata.
        # We usually have one version added per webhook.
        run_version_automation_rules(project, added_versions, deleted_active_versions)
    except Exception:
        # Don't interrupt the request if something goes wrong
        # in the automation rules.
        log.exception(
            "Failed to execute automation rules.",
            project_slug=project.slug,
            versions=added_versions,
        )

    # Sync latest and stable to match the correct type and identifier.
    project.update_latest_version()
    # TODO: move this to an automation rule
    promoted_version = project.update_stable_version()
    new_stable = project.get_stable_version()
    if promoted_version and new_stable and new_stable.active:
        log.info(
            "Triggering new stable build.",
            project_slug=project.slug,
            version_identifier=new_stable.identifier,
        )
        trigger_build(project=project, version=new_stable)

        # Marking the tag that is considered the new stable version as
        # active and building it if it was just added.
        if activate_new_stable and promoted_version.slug in added_versions:
            promoted_version.active = True
            promoted_version.save()
            trigger_build(project=project, version=promoted_version)
    return True


@app.task(max_retries=3, default_retry_delay=60, queue="web")
def send_build_status(build_pk, commit, status):
    """
    Send build status to GitHub/GitLab for a given build/commit.

    :param build_pk: Build primary key
    :param commit: commit sha of the pull/merge request
    :param status: build status failed, pending, success, or skipped to be sent.
    """
    build = Build.objects.filter(pk=build_pk).select_related("version").first()
    # Builds without a version shouldn't send status, it can happen when
    # a build from a deleted version is being processed (race condition).
    # Builds without a commit failed before checking out the repository,
    # so there is no commit to report the status on.
    if not build or not build.version or not commit:
        return

    structlog.contextvars.bind_contextvars(
        build_id=build.pk,
        project_slug=build.project.slug,
        commit=commit,
        status=status,
    )

    log.debug("Sending build status.")

    # Get the service class for the project e.g: GitHubService.
    # We fallback to guess the service from the repo,
    # in the future we should only consider projects that have a remote repository.
    service_class = build.project.get_git_service_class(fallback_to_clone_url=True)
    if not service_class:
        log.info("Project isn't connected to a Git service, not sending build status.")
        return False

    if not service_class.supports_build_status:
        log.info("Git service doesn't support build status.")
        return False

    for service in service_class.for_project(build.project):
        success = service.send_build_status(
            build=build,
            commit=commit,
            status=status,
        )
        if success:
            log.debug("Build status report sent correctly.")
            return True

    message_id = MESSAGE_OAUTH_BUILD_STATUS_FAILURE
    if service_class.vcs_provider_slug == GITHUB:
        message_id = MESSAGE_OAUTH_BUILD_STATUS_FAILURE_GITHUB
    Notification.objects.add(
        message_id=message_id,
        attached_to=build.project,
        format_values={
            "provider_name": service_class.allauth_provider.name,
            "url_connect_account": reverse("socialaccount_connections"),
        },
        dismissable=True,
        send_email=True,
    )

    log.info("No social account or repository permission available, no build status sent.")
    return False


@app.task(max_retries=3, default_retry_delay=60, queue="web")
def post_build_overview(build_pk):
    """
    Post an overview about the build to the project's Git service.

    The overview contains information about the build,
    and the list of files that were changed in the build.

    If no files changed in the build,
    we only update the build overview if there is an existing comment.

    Only GitHub is supported at the moment.
    """
    build = Build.objects.filter(pk=build_pk).first()
    if not build:
        return

    version = build.version
    structlog.contextvars.bind_contextvars(
        build_id=build.pk,
        project_slug=build.project.slug,
        version_slug=version.slug,
    )

    if not version.is_external:
        log.debug("Build is not for an external version, skipping build overview.")
        return

    service_class = build.project.get_git_service_class()
    if not service_class:
        log.debug("Project isn't connected to a Git service, skipping build overview.")
        return

    if not service_class.supports_commenting:
        log.debug("Git service doesn't support creating comments.")
        return

    build_overview = get_build_overview(build)
    if not build_overview:
        log.debug("No build overview available, skipping posting comment.")
        return

    for service in service_class.for_project(build.project):
        service.post_comment(
            build=build,
            comment=build_overview.content,
            create_new=bool(build_overview.diff.files),
        )
        log.debug("PR comment posted successfully.")
        return

    log.debug("No service available, no build overview posted.")


@app.task(queue="web")
def send_build_notifications(version_pk, build_pk, event):
    version = Version.objects.get_object_or_log(pk=version_pk)
    if not version or version.type == EXTERNAL:
        return

    build = Build.objects.filter(pk=build_pk).first()
    if not build:
        return

    # NOTE: this class is used to send email/webhook notification on build success/failure
    sender = BuildNotificationSender(
        version=version,
        build=build,
        event=event,
    )
    sender.send()


class BuildNotificationSender:
    webhook_timeout = 2

    def __init__(self, version, build, event):
        self.version = version
        self.build = build
        self.project = version.project
        self.event = event

    def send(self):
        """
        Send email and webhook notifications for `project` about the `build`.

        Email notifications are only send for build:failed events.
        Webhooks choose to what events they subscribe to.
        """
        if self.event == WebHookEvent.BUILD_FAILED:
            email_addresses = self.project.emailhook_notifications.all().values_list(
                "email", flat=True
            )
            for email in email_addresses:
                try:
                    self.send_email(email)
                except Exception:
                    log.exception(
                        "Failed to send email notification.",
                        email=email,
                        project_slug=self.project.slug,
                        version_slug=self.version.slug,
                        build_id=self.build.id,
                    )

        webhooks = self.project.webhook_notifications.filter(events__name=self.event)
        for webhook in webhooks:
            try:
                self.send_webhook(webhook)
            except Exception:
                log.exception(
                    "Failed to send webhook.",
                    webhook_id=webhook.id,
                    project_slug=self.project.slug,
                    version_slug=self.version.slug,
                    build_id=self.build.id,
                )

    def _get_error(self):
        """Return the rendered error notification attached to the build, if any."""
        try:
            for notification in self.build.notifications.order_by("-created"):
                message = notification.get_message()
                if message and message.type == ERROR:
                    return {
                        "header": message.get_rendered_header(),
                        "body": message.get_rendered_body(),
                    }
        except Exception:
            # Send the email without the error rather than not at all.
            log.exception("Failed to render build error for email.", build_id=self.build.pk)
        return None

    def send_email(self, email):
        """Send email notifications for build failures."""
        protocol = "http" if settings.DEBUG else "https"
        context = {
            "version": {
                "verbose_name": self.version.verbose_name,
            },
            "project": {
                "name": self.project.name,
            },
            "build": {
                "pk": self.build.pk,
                "commit": self.build.commit[:8] if self.build.commit else None,
                "commit_url": self.build.get_commit_url() if self.build.commit else None,
            },
            "error": self._get_error(),
            "build_url": "{}://{}{}".format(
                protocol,
                settings.PRODUCTION_DOMAIN,
                self.build.get_absolute_url(),
            ),
            "build_raw": "{}://{}{}".format(
                protocol,
                settings.PRODUCTION_DOMAIN,
                reverse("build-detail", args=[self.build.pk, "txt"]),
            ),
            "unsubscribe_url": "{}://{}{}".format(
                protocol,
                settings.PRODUCTION_DOMAIN,
                reverse("projects_notifications", args=[self.project.slug]),
            ),
        }

        title = _("Build failed: {project[name]} ({version[verbose_name]})").format(**context)

        log.info(
            "Sending email notification.",
            email=email,
            project_slug=self.project.slug,
            version_slug=self.version.slug,
            build_id=self.build.id,
        )
        send_email(
            email,
            title,
            template="projects/email/build_failed.txt",
            template_html="projects/email/build_failed.html",
            context=context,
        )

    def send_webhook(self, webhook):
        """
        Send webhook notification.

        The payload is signed using HMAC-SHA256,
        for users to be able to verify the authenticity of the request.

        Webhooks that don't have a payload,
        are from the old implementation, for those we keep sending the
        old default payload.

        An HttpExchange object is created for each transaction.
        """
        payload = webhook.get_payload(
            version=self.version,
            build=self.build,
            event=self.event,
        )
        if not payload:
            # Default payload from old webhooks.
            payload = json.dumps(
                {
                    "name": self.project.name,
                    "slug": self.project.slug,
                    "build": {
                        "id": self.build.id,
                        "commit": self.build.commit,
                        "state": self.build.state,
                        "success": self.build.success,
                        "date": self.build.date.strftime("%Y-%m-%d %H:%M:%S"),
                    },
                }
            )

        headers = {
            "content-type": "application/json",
            "User-Agent": f"Read-the-Docs/{__version__} ({settings.PRODUCTION_DOMAIN})",
            "X-RTD-Event": self.event,
        }
        if webhook.secret:
            headers["X-Hub-Signature"] = webhook.sign_payload(payload)

        try:
            log.info(
                "Sending webhook notification.",
                webhook_id=webhook.id,
                project_slug=self.project.slug,
                version_slug=self.version.slug,
                build_id=self.build.id,
            )
            response = requests.post(
                webhook.url,
                data=payload,
                headers=headers,
                timeout=self.webhook_timeout,
            )
            HttpExchange.objects.from_requests_exchange(
                response=response,
                related_object=webhook,
            )
        except Exception:
            log.exception(
                "Failed to POST to webhook url.",
                webhook_id=webhook.id,
                webhook_url=webhook.url,
            )


@app.task(queue="web")
def check_and_disable_project_for_consecutive_failed_builds(project_slug, version_slug):
    """
    Check if a project has too many consecutive failed builds and disable it.

    When a project has more than RTD_BUILDS_MAX_CONSECUTIVE_FAILURES consecutive failed builds
    on the default version, we attach a notification to the project and disable builds (skip=True).
    This helps reduce resource consumption from projects that are not being monitored.
    """
    from readthedocs.builds.constants import BUILD_STATE_FINISHED
    from readthedocs.projects.notifications import (
        MESSAGE_PROJECT_BUILDS_DISABLED_DUE_TO_CONSECUTIVE_FAILURES,
    )

    try:
        project = Project.objects.get(slug=project_slug)
    except Project.DoesNotExist:
        return

    # Only check for the default version
    if version_slug != project.get_default_version():
        return

    # Skip if the project is already disabled
    if project.skip or project.n_consecutive_failed_builds:
        return

    # Count consecutive failed builds on the default version
    builds = list(
        Build.objects.filter(
            project=project,
            version_slug=version_slug,
            state=BUILD_STATE_FINISHED,
        )
        .order_by("-date")
        .values_list("success", flat=True)[: settings.RTD_BUILDS_MAX_CONSECUTIVE_FAILURES]
    )
    if not any(builds) and len(builds) >= settings.RTD_BUILDS_MAX_CONSECUTIVE_FAILURES:
        consecutive_failed_builds = builds.count(False)
        log.info(
            "Disabling project due to consecutive failed builds.",
            project_slug=project.slug,
            version_slug=version_slug,
            consecutive_failed_builds=consecutive_failed_builds,
        )

        # Disable the project
        project.n_consecutive_failed_builds = True
        project.save()

        # Attach notification to the project
        Notification.objects.add(
            message_id=MESSAGE_PROJECT_BUILDS_DISABLED_DUE_TO_CONSECUTIVE_FAILURES,
            attached_to=project,
            dismissable=False,
            format_values={
                "consecutive_failed_builds": consecutive_failed_builds,
            },
            send_email=True,
        )


@app.task(queue="web")
def remove_orphan_build_config():
    """Remove BuildConfig objects that are not referenced by any Build."""
    orphan_buildconfigs = BuildConfig.objects.filter(builds=None)
    count = orphan_buildconfigs.count()
    orphan_buildconfigs.delete()
    log.info("Removed orphan BuildConfig objects.", count=count)


@app.task(queue="web", bind=True)
def delete_old_build_objects(
    self, days=365 * 3, keep_recent=250, limit=20_000, max_projects=5_000, start=None
):
    """
    Delete old Build objects that are not needed anymore.

    We keep the most recent `keep_recent` builds per version,
    and delete builds that are older than `days` days.

    :param limit: Maximum number of builds to delete in one execution.
     Keep our DB from being overwhelmed by deleting too many builds at once.
    :param max_projects: Maximum number of projects to process in one execution.
     Avoids iterating over all projects in one execution.
    :param start: Starting index for processing projects.
     Normally, this value comes from the cache, and is updated after each execution to continue from where it left off.
     But it can also be set to a specific value for manual execution.
    """
    cache_key = "rtd-task:delete_old_build_objects_start"

    def set_cache(value):
        """Helper function to set the cache value for the next execution of the task."""
        cache.set(
            cache_key,
            value,
            # 1 week. We want to make sure the value is there for the next run (default is 5 min).
            timeout=60 * 60 * 24 * 7,
        )

    max_count = Project.objects.count()
    use_cache = start is None
    if use_cache:
        start = cache.get(cache_key, 0)
    if start >= max_count:
        start = 0

    lock_id = "{0}-lock".format(self.name)
    with memcache_lock(lock_id, 60 * 60 * 2, self.app.oid) as acquired:
        if not acquired:
            log.warning("Delete old build objects task still locked")
            return

        cutoff_date = timezone.now() - timezone.timedelta(days=days)
        projects = (
            Project.objects.all().order_by("pub_date").only("pk")[start : start + max_projects]
        )
        for n, project in enumerate(projects, start=1):
            # Delete builds associated with versions, keeping
            # the most recent `keep_recent` builds per version.
            # NOTE: ``.exclude(builds=None)`` makes Postgres scan the whole builds table.
            versions_with_builds = project.versions.filter(
                Exists(Build.objects.filter(version=OuterRef("pk")))
            )
            for version in versions_with_builds.only("pk", "project_id").iterator():
                builds_to_delete = version.builds.filter(date__lt=cutoff_date).order_by("-date")
                n_builds_deleted = _delete_builds(
                    builds_to_delete, start=keep_recent, end=keep_recent + limit
                )
                limit -= n_builds_deleted
                if limit <= 0:
                    if use_cache:
                        set_cache(start + n)
                    return

            # Delete builds that are not associated with any version,
            # keeping the most recent `keep_recent` builds per project.
            builds_to_delete = project.builds.filter(version=None, date__lt=cutoff_date).order_by(
                "-date"
            )
            n_builds_deleted = _delete_builds(
                builds_to_delete, start=keep_recent, end=keep_recent + limit
            )
            limit -= n_builds_deleted
            if limit <= 0:
                if use_cache:
                    set_cache(start + n)
                return

        if use_cache:
            set_cache(start + max_projects)


def _delete_builds(builds, start: int, end: int) -> int:
    """
    Delete builds from the queryset, starting from `start` index and ending at `end` index.

    This also deletes the storage paths associated with the builds if they are in cold storage.

    :returns: The number of builds deleted.
    """
    # NOTE: we can't use a filter over an sliced queryset.
    paths_to_delete = []
    for build in builds[start:end]:
        if build.cold_storage:
            paths_to_delete.append(build.storage_path)

    try:
        _, deleted = delete_in_batches(builds, start=start, end=end)
        return deleted.get("builds.Build", 0)
    finally:
        # If there was an error during deletion, we still want to
        # delete the storage paths, otherwise we end up with orphan
        # files in storage. The builds will be empty, but they are
        # already scheduled for deletion.
        if paths_to_delete:
            remove_build_commands_storage_paths(paths_to_delete)


@app.task(queue="web")
def remove_build_commands_storage_paths(paths):
    """Remove the build commands from storage for the given paths."""
    log.info("Removing paths from build commands storage.", paths=paths[:10])
    try:
        build_commands_storage.delete_paths(paths)
    except Exception:
        log.info("Failed to delete build commands from storage.", exc_info=True)


@app.task(queue="web")
def run_post_build_tasks(build_pk):
    """
    Run the post-build work for a build from the build-isolated fleet.

    Triggered from ``BuildViewSet`` when a build reaches a final state —
    see ``perform_update`` there for the gating.

    The Version is *not* updated here: ``built``, ``has_pdf`` and friends are
    derived from the artifacts the build produced, which only the runner can see.
    It PATCHes them itself before finishing.
    """
    # Avoid circular imports: readthedocs.projects.tasks imports from this module.
    from readthedocs.doc_builder.exceptions import BuildCancelled
    from readthedocs.projects.tasks.search import index_build
    from readthedocs.projects.tasks.utils import purge_docs_cdn
    from readthedocs.projects.tasks.utils import send_external_build_status

    build = Build.objects.filter(pk=build_pk).select_related("project", "version").first()
    if not build:
        log.warning("Build not found; skipping post-build tasks.", build_id=build_pk)
        return

    structlog.contextvars.bind_contextvars(
        build_id=build.pk,
        project_slug=build.project.slug,
        version_slug=build.version.slug if build.version else None,
    )

    if build.success:
        if build.is_uploaded and build.version:
            version = build.version
            version.is_uploaded = True
            version.save(update_fields=["is_uploaded"])

        purge_docs_cdn.delay(version_id=build.version_id)
        index_build.delay(build_id=build.pk)

        if "readthedocsext.spamfighting" in settings.INSTALLED_APPS:
            from readthedocsext.spamfighting.tasks import spam_check_after_build_complete  # noqa

            spam_check_after_build_complete.delay(build_id=build.pk)

        send_build_notifications.delay(
            version_pk=build.version_id,
            build_pk=build.pk,
            event=WebHookEvent.BUILD_PASSED,
        )

        if build.commit and build.version:
            send_external_build_status(
                version_type=build.version.type,
                build_pk=build.pk,
                commit=build.commit,
                status=BUILD_STATUS_SUCCESS,
            )
    else:
        notification = (
            Notification.objects.filter(
                attached_to_content_type=ContentType.objects.get_for_model(Build),
                attached_to_id=build.pk,
            )
            .order_by("-modified")
            .first()
        )
        message_id = notification.message_id if notification else None

        cancelled = message_id in (
            BuildCancelled.CANCELLED_BY_USER,
            BuildCancelled.SKIPPED_EXIT_CODE_183,
        )
        if not cancelled:
            send_build_notifications.delay(
                version_pk=build.version_id,
                build_pk=build.pk,
                event=WebHookEvent.BUILD_FAILED,
            )

        if build.commit and build.version:
            status = BUILD_STATUS_FAILURE
            if message_id == BuildCancelled.SKIPPED_EXIT_CODE_183:
                # A build skipped via the magic exit code is reported to the Git
                # provider as a success, so it doesn't block the pull request.
                status = BUILD_STATUS_SKIPPED
            send_external_build_status(
                version_type=build.version.type,
                build_pk=build.pk,
                commit=build.commit,
                status=status,
            )

        # Only community disables projects for repeated failures.
        if not settings.ALLOW_PRIVATE_REPOS and build.version:
            check_and_disable_project_for_consecutive_failed_builds.delay(
                project_slug=build.project.slug,
                version_slug=build.version.slug,
            )


@app.task(queue="web", bind=True)
def admit_queued_builds(self):
    """
    Admit queued isolated builds as concurrency slots free up.

    Runs periodically (every 5s; see the ``admit-queued-builds`` beat schedule).
    For every project with builds waiting in ``triggered``, it runs the admission routine
    (:func:`readthedocs.core.utils.admit_project_builds`), which dispatches as
    many as there are free concurrency slots.
    """
    lock_id = "{0}-lock".format(self.name)
    # Short expiry: a sweep killed mid-run (instance terminated, OOM) must not
    # block admission for long.
    with memcache_lock(lock_id, ADMIT_LOCK_EXPIRE, self.app.oid) as acquired:
        if not acquired:
            # A previous sweep is still running; skip this tick.
            log.warning("Admit queued builds task still locked")
            return

        # Only projects with recently-triggered builds; the ``date`` index keeps
        # this query fast even though it runs every few seconds.
        project_ids = (
            Build.objects.filter(
                state=BUILD_STATE_TRIGGERED,
                task_id__isnull=True,
                is_uploaded=False,
                date__gt=timezone.now() - timezone.timedelta(days=1),
            )
            .values_list("project_id", flat=True)
            .distinct()
        )
        for project in Project.objects.filter(pk__in=project_ids):
            admit_project_builds(project)
