"""Models for the builds app."""

import datetime
import json
import os.path
import re
from functools import cached_property
from functools import partial
from io import BytesIO

import structlog
from django.conf import settings
from django.contrib.contenttypes.fields import GenericRelation
from django.db import models
from django.urls import reverse
from django.utils import timezone
from django.utils.translation import gettext_lazy as _
from django_extensions.db.models import TimeStampedModel

from readthedocs.builds.constants import BRANCH
from readthedocs.builds.constants import BUILD_FINAL_STATES
from readthedocs.builds.constants import BUILD_STATE
from readthedocs.builds.constants import BUILD_STATE_CANCELLED
from readthedocs.builds.constants import BUILD_STATE_FINISHED
from readthedocs.builds.constants import BUILD_STATE_TRIGGERED
from readthedocs.builds.constants import BUILD_STATUS_CHOICES
from readthedocs.builds.constants import BUILD_TYPES
from readthedocs.builds.constants import EXTERNAL
from readthedocs.builds.constants import EXTERNAL_VERSION_STATES
from readthedocs.builds.constants import INTERNAL
from readthedocs.builds.constants import LATEST
from readthedocs.builds.constants import MAX_BUILD_COMMAND_SIZE
from readthedocs.builds.constants import STABLE
from readthedocs.builds.constants import VERSION_TYPES
from readthedocs.builds.managers import BuildConfigManager
from readthedocs.builds.managers import ExternalBuildManager
from readthedocs.builds.managers import ExternalVersionManager
from readthedocs.builds.managers import InternalBuildManager
from readthedocs.builds.managers import InternalVersionManager
from readthedocs.builds.managers import VersionManager
from readthedocs.builds.querysets import BuildQuerySet
from readthedocs.builds.querysets import RelatedBuildQuerySet
from readthedocs.builds.querysets import VersionQuerySet
from readthedocs.builds.signals import version_changed
from readthedocs.builds.utils import external_version_name
from readthedocs.builds.utils import get_bitbucket_username_repo
from readthedocs.builds.utils import get_github_username_repo
from readthedocs.builds.utils import get_gitlab_username_repo
from readthedocs.builds.utils import get_vcs_url
from readthedocs.builds.version_slug import generate_unique_version_slug
from readthedocs.builds.version_slug import version_slug_validator
from readthedocs.core.resolver import Resolver
from readthedocs.core.utils import extract_valid_attributes_for_model
from readthedocs.core.utils import trigger_build
from readthedocs.notifications.models import Notification
from readthedocs.projects.constants import BITBUCKET_COMMIT_URL
from readthedocs.projects.constants import DOCTYPE_CHOICES
from readthedocs.projects.constants import DOWNLOADABLE_MEDIA_TYPES
from readthedocs.projects.constants import GITHUB_COMMIT_URL
from readthedocs.projects.constants import GITHUB_PULL_REQUEST_COMMIT_URL
from readthedocs.projects.constants import GITLAB_COMMIT_URL
from readthedocs.projects.constants import GITLAB_MERGE_REQUEST_COMMIT_URL
from readthedocs.projects.constants import MEDIA_TYPES
from readthedocs.projects.constants import MKDOCS
from readthedocs.projects.constants import MKDOCS_HTML
from readthedocs.projects.constants import PRIVACY_CHOICES
from readthedocs.projects.constants import PRIVATE
from readthedocs.projects.constants import SPHINX
from readthedocs.projects.constants import SPHINX_HTMLDIR
from readthedocs.projects.constants import SPHINX_SINGLEHTML
from readthedocs.projects.models import APIProject
from readthedocs.projects.models import Project
from readthedocs.projects.notifications import MESSAGE_PROJECT_VERSION_SLUG_CHANGED
from readthedocs.projects.validators import validate_build_config_file
from readthedocs.projects.version_handling import determine_stable_version
from readthedocs.redirects.constants import EXACT_REDIRECT
from readthedocs.redirects.constants import SPLAT_PLACEHOLDER
from readthedocs.storage import build_commands_storage
from readthedocs.storage import build_media_storage


log = structlog.get_logger(__name__)


class Version(TimeStampedModel):
    """Version of a ``Project``."""

    project = models.ForeignKey(
        Project,
        verbose_name=_("Project"),
        related_name="versions",
        on_delete=models.CASCADE,
        # Covered by the unique index on (project, slug).
        db_index=False,
    )
    type = models.CharField(
        _("Type"),
        max_length=20,
        choices=VERSION_TYPES,
        default="unknown",
        db_index=True,
    )
    # used by the vcs backend

    #: The identifier is the ID for the revision this is version is for.
    #: This is the commit hash (e.g. in Git).
    #: If the this version is pointing to a branch,
    #: then ``identifier`` will contain the branch name.
    #: `None`/`null` means it will use the VCS default branch.
    identifier = models.CharField(_("Identifier"), max_length=255, null=True, blank=True)

    #: This is the actual name that we got for the commit stored in
    #: ``identifier``. This might be the tag or branch name like ``"v1.0.4"``.
    #: However this might also hold special version names like ``"latest"``
    #: and ``"stable"``.
    verbose_name = models.CharField(_("Verbose Name"), max_length=255)

    #: The slug is the slugified version of ``verbose_name`` that can be used
    #: in the URL to identify this version in a project. It's also used in the
    #: filesystem to determine how the paths for this version are called. It
    #: must not be used for any other identifying purposes.
    slug = models.CharField(
        _("Slug"),
        max_length=255,
        validators=[version_slug_validator],
        db_index=True,
        help_text=_(
            "A unique identifier used in the URL and links for this version. It can contain lowercase letters, numbers, dots, dashes or underscores. It must start with a lowercase letter or a number."
        ),
    )

    # TODO: this field (`supported`) could be removed. It's returned only on
    # the footer API response but I don't think anybody is using this field at
    # all.
    supported = models.BooleanField(_("Supported"), default=True)

    active = models.BooleanField(_("Active"), default=False)
    state = models.CharField(
        _("State"),
        max_length=20,
        choices=EXTERNAL_VERSION_STATES,
        null=True,
        blank=True,
        help_text=_("State of the PR/MR associated to this version."),
    )
    built = models.BooleanField(_("Built"), default=False)

    privacy_level = models.CharField(
        _("Privacy Level"),
        max_length=20,
        choices=PRIVACY_CHOICES,
        default=settings.DEFAULT_VERSION_PRIVACY_LEVEL,
        help_text=_("Level of privacy for this Version."),
    )
    hidden = models.BooleanField(
        _("Hidden"),
        default=False,
        help_text=_("Hide this version from the version (flyout) menu and search results?"),
    )
    machine = models.BooleanField(_("Machine Created"), default=False)

    # Whether the latest successful build for this version contains certain media types
    has_pdf = models.BooleanField(_("Has PDF"), default=False)
    has_epub = models.BooleanField(_("Has ePub"), default=False)
    has_htmlzip = models.BooleanField(_("Has HTML Zip"), default=False)

    documentation_type = models.CharField(
        _("Documentation type"),
        max_length=20,
        choices=DOCTYPE_CHOICES,
        default=SPHINX,
        help_text=_("Type of documentation the version was built with."),
    )

    # NOTE: we can also do a normalization, and have a build attribute
    # that links to the latest successful build of the version.
    is_uploaded = models.BooleanField(
        _("Artifacts uploaded using the upload API"),
        default=False,
        db_default=False,
    )

    build_data = models.JSONField(
        _("Data generated at build time by the doctool (`readthedocs-build.yaml`)."),
        default=None,
        null=True,
        blank=True,
    )

    addons = models.BooleanField(
        _("Inject new addons js library for this version"),
        null=True,
        blank=True,
        default=False,
    )

    objects = VersionManager.from_queryset(VersionQuerySet)()
    # Only include BRANCH, TAG, UNKNOWN type Versions.
    internal = InternalVersionManager.from_queryset(partial(VersionQuerySet, internal_only=True))()
    # Only include EXTERNAL type Versions.
    external = ExternalVersionManager.from_queryset(partial(VersionQuerySet, external_only=True))()

    class Meta:
        unique_together = [("project", "slug")]
        ordering = ["verbose_name"]
        constraints = [
            # One version per pull request: ``verbose_name`` is the PR number.
            # Stops concurrent webhooks from creating the same version twice.
            models.UniqueConstraint(
                fields=["project", "verbose_name"],
                condition=models.Q(type=EXTERNAL),
                name="builds_version_unique_external_verbose_name",
            ),
        ]

    def __str__(self):
        return self.verbose_name

    @property
    def is_private(self):
        """
        Check if the version is private (taking external versions into consideration).

        The privacy level of an external version is given by
        the value of ``project.external_builds_privacy_level``.
        """
        if self.is_external:
            return self.project.external_builds_privacy_level == PRIVATE
        return self.privacy_level == PRIVATE

    @property
    def is_public(self):
        """
        Check if the version is public (taking external versions into consideration).

        This is basically ``is_private`` negated,
        ``is_private`` understands both normal and external versions
        """
        return not self.is_private

    @property
    def is_external(self):
        return self.type == EXTERNAL

    @property
    def is_machine_latest(self):
        return self.machine and self.slug == LATEST

    @property
    def explicit_name(self):
        """
        Version name that is explicit about external origins.

        For example, if a version originates from GitHub pull request #4, then
        ``version.explicit_name == "#4 (PR)"``.

        On the other hand, Versions associated with regular RTD builds
        (e.g. new tags or branches), simply return :obj:`~.verbose_name`.
        This means that a regular git tag named **v4** will correspond to
        ``version.explicit_name == "v4"``.
        """
        if not self.is_external:
            return self.verbose_name

        template = "#{name} ({abbrev})"
        external_origin = external_version_name(self)
        abbrev = "".join(word[0].upper() for word in external_origin.split())
        return template.format(name=self.verbose_name, abbrev=abbrev)

    @property
    def external_version_name(self):
        return external_version_name(self)

    @property
    def ref(self):
        """
        The version slug where the ``stable`` version points to.

        It returns None when the version is not stable (machine created).
        """
        if self.slug == STABLE and self.machine:
            stable = determine_stable_version(self.project.versions(manager=INTERNAL).all())
            if stable:
                return stable.slug

    @property
    def vcs_url(self):
        return get_vcs_url(
            project=self.project,
            version_type=self.type,
            version_name=self.git_identifier,
        )

    @property
    def last_build(self):
        # TODO deprecated in favor of `latest_build`, which matches naming on
        # the Project model
        return self.latest_build

    @cached_property
    def latest_build(self):
        # Cached on the instance: the version list template reads this several
        # times per row, and each read was a query.
        return self.builds.order_by("-date").first()

    @cached_property
    def latest_successful_build(self):
        return (
            self.builds.filter(
                state=BUILD_STATE_FINISHED,
                success=True,
            )
            .order_by("-date")
            .first()
        )

    @property
    def config(self):
        """
        Proxy to the configuration of the build.

        :returns: The configuration used in the last successful build.
        :rtype: dict
        """
        last_successful_build_config = (
            self.builds.filter(
                state=BUILD_STATE_FINISHED,
                success=True,
            )
            .order_by("-date")
            .values_list("readthedocs_yaml_config__data", flat=True)
            .first()
        )
        if last_successful_build_config:
            return last_successful_build_config
        return None

    @property
    def git_identifier(self):
        """
        Return the branch or tag name of the version.

        The result could be used as ref in a git repo, e.g. for linking to
        GitHub, Bitbucket or GitLab.

        - If the version is latest (machine created), we resolve to the default branch of the project.
        - If the version is stable (machine created), we resolve to the branch that the stable version points to.
        - If the version is external, we return the PR identifier, since we don't have access to the name of the branch.
        """
        # Latest is special as it doesn't contain the actual name in verbose_name,
        # but in the identifier field.
        if self.slug == LATEST and self.machine:
            return self.identifier

        # Stable is special as it doesn't contain the actual name in verbose_name.
        if self.slug == STABLE and self.machine:
            original_stable = self.project.get_original_stable_version()
            # NOTE: we no longer save branch names with the "origin/" prefix,
            # but we remove it for old versions.
            if original_stable:
                return original_stable.verbose_name.removeprefix("origin/")
            return self.identifier.removeprefix("origin/")

        # For all other cases, verbose_name contains the actual name of the branch/tag.
        return self.verbose_name

    def get_absolute_url(self):
        """
        Get the absolute URL to the docs of the version.

        For external versions (PR builds), if the version is not built, we return the
        build detail page since these versions are ephemeral and read-only.

        For internal versions, if not built, we return the project's version dashboard page.

        Because documentation projects can be hosted on separate domains, this function ALWAYS
        returns with a full "http(s)://<domain>/" prefix.
        """
        if not self.built:
            # External versions (PR builds) should link to the build detail page
            # since they're read-only and we can't "edit" them
            if self.type == EXTERNAL:
                latest_build = self.latest_build
                if latest_build:
                    return latest_build.get_full_url()

            # For internal versions, fall back to the project version detail page
            # TODO: Stop assuming protocol based on settings.DEBUG
            # (this pattern is also used in builds.tasks for sending emails)
            protocol = "http" if settings.DEBUG else "https"
            return "{}://{}{}".format(
                protocol,
                settings.PRODUCTION_DOMAIN,
                reverse(
                    "project_version_detail",
                    kwargs={
                        "project_slug": self.project.slug,
                        "version_slug": self.slug,
                    },
                ),
            )
        external = self.type == EXTERNAL
        return self.project.get_docs_url(
            version_slug=self.slug,
            external=external,
        )

    def delete(self, *args, **kwargs):
        from readthedocs.builds.tasks import remove_build_commands_storage_paths
        from readthedocs.projects.tasks.utils import clean_project_resources

        # Remove build artifacts from storage for cold storage builds.
        # Send paths in batches to avoid high memory usage and
        # oversized Celery broker messages for projects with many builds.
        batch_size = 1000
        paths_to_delete = []
        for build in self.builds.filter(cold_storage=True).iterator():
            paths_to_delete.append(build.storage_path)
            if len(paths_to_delete) >= batch_size:
                remove_build_commands_storage_paths.delay(paths_to_delete)
                paths_to_delete = []

        if paths_to_delete:
            remove_build_commands_storage_paths.delay(paths_to_delete)

        log.info("Removing files for version.", version_slug=self.slug)
        clean_project_resources(self.project, self)
        super().delete(*args, **kwargs)

    def clean_resources(self, version_slug=None):
        """
        Remove all resources from this version.

        This includes:

        - Files from storage
        - Search index
        - Imported files

        :param version_slug: The version slug to use.
         Version resources are stored using the version's slug,
         since slugs can change, we need to be able to provide a different slug
         sometimes to clean old resources.
        """
        from readthedocs.projects.tasks.utils import clean_project_resources

        log.info(
            "Removing files for version.",
            project_slug=self.project.slug,
            version_slug=self.slug,
        )
        clean_project_resources(
            project=self.project,
            version=self,
            version_slug=version_slug,
        )
        self.built = False
        self.save()
        self.purge_cdn(version_slug=version_slug)

    def notify_slug_changed(self, from_slug):
        """Attach a notification to the project suggesting a redirect from the old slug."""
        if not self.project.supports_multiple_versions:
            return

        resolver = Resolver()
        from_url = resolver.resolve_path(self.project, version_slug=from_slug) + "*"
        to_url = resolver.resolve_path(self.project, version_slug=self.slug) + SPLAT_PLACEHOLDER
        query = {
            "redirect_type": EXACT_REDIRECT,
            "from_url": from_url,
            "to_url": to_url,
            "http_status": 301,
        }
        redirect_url = reverse("projects_redirects_create", args=[self.project.slug], query=query)
        Notification.objects.add(
            attached_to=self.project,
            message_id=MESSAGE_PROJECT_VERSION_SLUG_CHANGED,
            dismissable=True,
            send_email=True,
            format_values={
                "from_slug": from_slug,
                "to_slug": self.slug,
                "redirect_url": redirect_url,
            },
        )

    def save(self, *args, **kwargs):
        if not self.slug:
            self.slug = generate_unique_version_slug(self.verbose_name, self)
        super().save(*args, **kwargs)

    def post_save(self, was_active=False, was_uploaded=False):
        """
        Run extra steps after updating a version.

        This method isn't called automatically by a signal but is called explicitly
        from other processes.

        Useful to run after the version has been saved/updated
        by the user, like from a form or API.

        - When a version is deactivated, we need to clean up its
          files from storage, and search index.
          Uploaded versions are deleted instead, a new upload recreates them.
        - When a version is activated, we need to trigger a build.
        - When an uploaded version is handed back to Read the Docs builds,
          its uploaded files are removed and a build is triggered.
        - We also need to purge the cache from the CDN,
          since the version could have been activated/deactivated,
          or its privacy level could have changed.

        :param was_active: whether the version was active before the save.
        :param was_uploaded: whether the version was uploaded before the save.
        """
        # If the version is deactivated, we need to clean up the files.
        if was_active and not self.active:
            # Uploaded versions have no inactive state: they are deleted,
            # and a new upload recreates them.
            if self.is_uploaded:
                log.info(
                    "Deleting deactivated uploaded version.",
                    project_slug=self.project.slug,
                    version_slug=self.slug,
                )
                self.delete()
                return
            self.clean_resources()
            return
        # If the version is activated, we need to trigger a build.
        if not was_active and self.active:
            trigger_build(project=self.project, version=self)
        # Handing an uploaded version back to Read the Docs: the uploaded files go away
        # and a build is triggered, so a failed build never leaves them being served.
        # A version activated at the same time has no files and was built above.
        elif was_uploaded and not self.is_uploaded and self.active:
            self.clean_resources()
            trigger_build(project=self.project, version=self)
        # Purge the cache from the CDN for any other changes.
        self.purge_cdn()

    def purge_cdn(self, version_slug=None):
        """
        Purge the cache from the CDN.

        :param version_slug: The version slug to use.
         Version resources are stored using the version's slug,
         since slugs can change, we need to be able to provide a different slug
         sometimes to clean old resources.
        """
        version_changed.send(sender=self.__class__, version=self, version_slug=version_slug)

    @property
    def identifier_friendly(self):
        """Return display friendly identifier."""
        if not self.identifier:
            # Text shown to user when we don't know yet what's the ``identifier`` for this version.
            # This usually happens when we haven't pulled the ``default_branch`` for LATEST.
            return "Unknown yet"

        if re.fullmatch(r"[0-9a-f]{40}|[0-9a-f]{64}", self.identifier, re.I):
            return self.identifier[:8]
        return self.identifier

    @property
    def is_editable(self):
        return self.type == BRANCH

    @property
    def is_sphinx_type(self):
        return self.documentation_type in {SPHINX, SPHINX_HTMLDIR, SPHINX_SINGLEHTML}

    @property
    def is_mkdocs_type(self):
        return self.documentation_type in {MKDOCS, MKDOCS_HTML}

    def get_subdomain_url(self):
        external = self.type == EXTERNAL
        return self.project.get_docs_url(
            version_slug=self.slug,
            lang_slug=self.project.language,
            external=external,
        )

    def get_downloads(self, pretty=False, resolver=None):
        project = self.project
        data = {}

        def prettify(k):
            return k if pretty else k.lower()

        if self.has_pdf:
            data[prettify("PDF")] = project.get_production_media_url(
                "pdf",
                self.slug,
                resolver=resolver,
            )

        if self.has_htmlzip:
            data[prettify("HTML")] = project.get_production_media_url(
                "htmlzip",
                self.slug,
                resolver=resolver,
            )
        if self.has_epub:
            data[prettify("Epub")] = project.get_production_media_url(
                "epub",
                self.slug,
                resolver=resolver,
            )
        return data

    def get_conf_py_path(self):
        conf_py_path = self.project.conf_dir(self.slug)
        checkout_prefix = self.project.checkout_path(self.slug)
        conf_py_path = os.path.relpath(conf_py_path, checkout_prefix)
        return conf_py_path

    def get_storage_paths(self, version_slug=None):
        """
        Return a list of all build artifact storage paths for this version.

        :param version_slug: The version slug to use.
         Version resources are stored using the version's slug,
         since slugs can change, we need to be able to provide a different slug
         sometimes to clean old resources.
        :rtype: list
        """
        return [
            self.get_storage_path(media_type=media_type, version_slug=version_slug)
            for media_type in MEDIA_TYPES
        ]

    def get_storage_path(self, media_type, filename=None, version_slug=None):
        """
        Get a path in storage for a given media type and filename for this version.

        :param media_type: The type of media (e.g. "pdf", "epub", "htmlzip").
        :param filename: Optional filename to append to the path.
         If not provided, the directory path for the media type will be returned.
        :param version_slug: Override the version slug to use in the path.
         This is useful when the version slug has changed but we need to access old resources.
        """
        if media_type not in MEDIA_TYPES:
            raise ValueError("Invalid type.")

        version_slug = version_slug or self.slug

        path = media_type
        if self.is_external:
            path = f"{EXTERNAL}/{media_type}"

        # Version slug may come from an untrusted input,
        # so we use join to avoid any path traversal.
        # All other values are already validated.
        path = build_media_storage.join(f"{path}/{self.project.slug}", version_slug)

        # If the filename starts with `/`, the join will fail,
        # so we strip it before joining it.
        filename = (filename or "").lstrip("/")
        if not filename:
            return path

        return build_media_storage.join(path, filename)

    def get_download_storage_path(self, media_type):
        """
        Get the storage path for a downloadable artifact of this version.

        This is basically a shortcut to `get_storage_path` that also adds the
        filename based on the version slug and media type.

        :param media_type: The type of media (e.g. "pdf", "epub", "htmlzip").
        """
        if media_type not in DOWNLOADABLE_MEDIA_TYPES:
            raise ValueError("Invalid type for downloadable file.")

        extension = media_type.replace("htmlzip", "zip")
        filename = f"{self.project.slug}.{extension}"
        return self.get_storage_path(media_type=media_type, filename=filename)


class APIVersion(Version):
    """
    Version proxy model for API data deserialization.

    This replaces the pattern where API data was deserialized into a mocked
    :py:class:`Version` object.
    This pattern was confusing, as it was not explicit
    as to what form of object you were working with -- API backed or database
    backed.

    This model preserves the Version model methods, allowing for overrides on
    model field differences. This model pattern will generally only be used on
    builder instances, where we are interacting solely with API data.
    """

    project = None
    # This is a property in the original model, in order to
    # be able to assign it a value in the constructor, we need to re-declare it
    # as an attribute here.
    git_identifier = None

    class Meta:
        proxy = True

    def __init__(self, *args, **kwargs):
        self.project = APIProject(**kwargs.pop("project", {}))
        self.canonical_url = kwargs.pop("canonical_url", None)
        self.git_identifier = kwargs.pop("git_identifier", None)
        self.base_commit = kwargs.pop("base_commit", None)
        # These fields only exist on the API return, not on the model, so we'll
        # remove them to avoid throwing exceptions due to unexpected fields
        for key in ["resource_uri", "absolute_url", "downloads"]:
            try:
                del kwargs[key]
            except KeyError:
                pass
        valid_attributes, invalid_attributes = extract_valid_attributes_for_model(
            model=Version,
            attributes=kwargs,
        )
        if invalid_attributes:
            log.warning(
                "APIVersion got unexpected attributes.",
                invalid_attributes=invalid_attributes,
            )

        super().__init__(*args, **valid_attributes)

    def save(self, *args, **kwargs):
        return 0


class BuildConfig(TimeStampedModel):
    """
    Build configuration data.

    Stores the rendered YAML configuration used in builds.
    The unique constraint ensures we don't duplicate identical configs.
    """

    data = models.JSONField(
        _("Configuration data"),
        help_text=_("The rendered YAML configuration used in the build"),
    )

    # Used to quickly identify identical configurations.
    # Using `unique=True` on a JSONField can be problematic due to limitations on its size,
    # so we use a hash instead.
    data_hash = models.CharField(
        unique=True,
        max_length=64,
        null=True,
        editable=False,
    )

    # Manager to handle creation based on data hash uniqueness.
    objects = BuildConfigManager()

    class Meta:
        verbose_name = _("Build configuration")
        verbose_name_plural = _("Build configurations")

    def __str__(self):
        return f"BuildConfig {self.pk}"


class Build(models.Model):
    """Build data."""

    project = models.ForeignKey(
        Project,
        verbose_name=_("Project"),
        related_name="builds",
        on_delete=models.CASCADE,
        # Covered by the index on (project, date).
        db_index=False,
    )
    version = models.ForeignKey(
        Version,
        verbose_name=_("Version"),
        null=True,
        related_name="builds",
        on_delete=models.SET_NULL,
        # Covered by the index on (version, date).
        db_index=False,
    )
    type = models.CharField(
        _("Type"),
        max_length=55,
        choices=BUILD_TYPES,
        default="html",
    )

    # Describe build state as where in the build process the build is. This
    # allows us to show progression to the user in the form of a progress bar
    # or in the build listing
    state = models.CharField(
        _("State"),
        max_length=55,
        choices=BUILD_STATE,
        default=BUILD_STATE_TRIGGERED,
        db_index=True,
    )

    # Describe status as *why* the build is in a particular state. It is
    # helpful for communicating more details about state to the user, but it
    # doesn't help describe progression
    # https://github.com/readthedocs/readthedocs.org/pull/7123#issuecomment-635065807
    status = models.CharField(
        _("Status"),
        choices=BUILD_STATUS_CHOICES,
        max_length=32,
        null=True,
        default=None,
        blank=True,
    )
    date = models.DateTimeField(_("Date"), auto_now_add=True, db_index=True)
    healthcheck = models.DateTimeField(_("Healthcheck"), null=True, blank=True)
    dispatched_date = models.DateTimeField(
        _("Dispatched date"),
        null=True,
        blank=True,
    )
    success = models.BooleanField(_("Success"), default=True)

    # Metadata from were the build happened.
    # This is also used after the version is deleted.
    commit = models.CharField(
        _("Commit"),
        max_length=255,
        null=True,
        blank=True,
    )
    # Set on pull request builds that contain the base version's latest built commit.
    base_commit = models.CharField(
        _("Base commit"),
        max_length=255,
        null=True,
        blank=True,
    )
    version_slug = models.CharField(
        _("Version slug"),
        max_length=255,
        null=True,
        blank=True,
    )
    version_name = models.CharField(
        _("Version name"),
        max_length=255,
        null=True,
        blank=True,
    )
    version_type = models.CharField(
        _("Version type"),
        max_length=32,
        choices=VERSION_TYPES,
        null=True,
        blank=True,
    )

    readthedocs_yaml_config = models.ForeignKey(
        "BuildConfig",
        verbose_name=_("Build configuration data"),
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="builds",
        help_text=_("The rendered YAML configuration used in the build"),
    )
    readthedocs_yaml_path = models.CharField(
        _("Custom build configuration file path used in this build"),
        max_length=1024,
        default=None,
        blank=True,
        null=True,
        validators=[validate_build_config_file],
    )

    length = models.IntegerField(_("Build Length"), null=True, blank=True)

    builder = models.CharField(
        _("Builder"),
        max_length=255,
        null=True,
        blank=True,
    )

    cold_storage = models.BooleanField(
        _("Cold Storage"),
        null=True,
        help_text="Build steps stored outside the database.",
    )

    task_id = models.CharField(
        _("Celery task id"),
        max_length=36,
        null=True,
        blank=True,
    )
    task_executed_at = models.DateTimeField(
        _("Task executed at datetime"),
        null=True,
        blank=True,
    )

    notifications = GenericRelation(
        Notification,
        related_query_name="build",
        content_type_field="attached_to_content_type",
        object_id_field="attached_to_id",
    )

    is_uploaded = models.BooleanField(
        _("Artifacts uploaded using the upload API"),
        default=False,
        db_default=False,
    )

    # Managers
    objects = BuildQuerySet.as_manager()
    # Only include BRANCH, TAG, UNKNOWN type Version builds.
    internal = InternalBuildManager.from_queryset(BuildQuerySet)()
    # Only include EXTERNAL type Version builds.
    external = ExternalBuildManager.from_queryset(BuildQuerySet)()

    class Meta:
        ordering = ["-date"]
        get_latest_by = "date"
        indexes = [
            models.Index(fields=["project", "date"]),
            models.Index(fields=["version", "date"]),
            # Useful for `/_/addons/` API endpoint.
            # Query: ``version.builds.filter(success=True, state=BUILD_STATE_FINISHED)``
            models.Index(fields=["version", "state", "date", "success"]),
        ]

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self._readthedocs_yaml_config = None
        self._readthedocs_yaml_config_changed = False

    @property
    def config(self):
        """
        Helper to get the build config data as a dict.

        Keeping it for backwards compatibility for now.
        We could use `readthedocs_yaml_config` directly instead if we want.
        """
        return self.readthedocs_yaml_config.data if self.readthedocs_yaml_config else {}

    @config.setter
    def config(self, value):
        """
        Helper to create a `BuildConfig` from a dict.

        Keeping it for backwards compatibility for now. We are using it as:

          build.config = {
            "search": {
                "ranking": {
                    "*index.html": 5,
                }
            }
          }

        We could remove this and create `BuildConfig` objects directly instead if we want.
        """
        self._readthedocs_yaml_config = value
        self._readthedocs_yaml_config_changed = True

    def save(self, *args, **kwargs):  # noqa
        if self._readthedocs_yaml_config_changed:
            if self._readthedocs_yaml_config is None:
                self.readthedocs_yaml_config = None
            else:
                build_config, _ = BuildConfig.objects.get_or_create(
                    data=self._readthedocs_yaml_config
                )
                self.readthedocs_yaml_config = build_config
                log.warning(
                    "Creating BuildConfig using `build.config` setter.",
                    build_id=self.id,
                    build_config_data=self._readthedocs_yaml_config,
                    build_config_id=build_config.id,
                )

        if self.version:
            self.version_name = self.version.verbose_name
            self.version_slug = self.version.slug
            self.version_type = self.version.type

        super().save(*args, **kwargs)
        self._readthedocs_yaml_config = None
        self._readthedocs_yaml_config_changed = False

    def delete(self, *args, **kwargs):
        # Delete from storage if the build steps are stored outside the database.
        if self.cold_storage:
            try:
                build_commands_storage.delete(self.storage_path)
            except Exception:
                log.info(
                    "Failed to delete build commands from storage.",
                    build_id=self.id,
                    storage_path=self.storage_path,
                    exc_info=True,
                )
        return super().delete(*args, **kwargs)

    def move_to_cold_storage(self):
        """
        Move build steps to cold storage if they are not already there.

        Build steps are removed from the database and stored in a file in the storage backend.
        This is useful for old builds that are not accessed frequently, to save space in the database.
        """
        from readthedocs.api.v2.serializers import BuildCommandSerializer

        if self.cold_storage:
            return

        commands = BuildCommandSerializer(self.commands, many=True).data
        if commands:
            for cmd in commands:
                if len(cmd["output"]) > MAX_BUILD_COMMAND_SIZE:
                    cmd["output"] = cmd["output"][-MAX_BUILD_COMMAND_SIZE:]
                    cmd["output"] = (
                        "\n\n"
                        "... (truncated) ..."
                        "\n\n"
                        "Command output too long. Truncated to last 1MB."
                        "\n\n" + cmd["output"]
                    )
                    log.debug("Truncating build command for build.", build_id=self.id)
            output = BytesIO(json.dumps(commands).encode("utf8"))
            try:
                build_commands_storage.save(name=self.storage_path, content=output)
                self.commands.all().delete()
            except IOError:
                log.exception("Cold Storage save failure")
                return

        self.cold_storage = True
        self.save()

    @property
    def storage_path(self):
        """
        Storage path where the build commands will be stored.

        The path is in the format: <date>/<build_id>.json

        Example: 2024-01-01/1111.json
        """
        date = self.date.date()
        return f"{date}/{self.id}.json"

    @property
    def uploaded_artifacts_storage_path(self):
        """
        Storage path where the uploaded zip with the build artifacts are stored.

        The path is in the format: <project_slug>/<build_id>/artifacts.zip

        Example: pip/1111/artifacts.zip
        """
        return f"{self.project.slug}/{self.id}/artifacts.zip"

    def get_absolute_url(self):
        return reverse("builds_detail", args=[self.project.slug, self.pk])

    def get_full_url(self):
        """
        Get full url of the build including domain.

        Example: https://readthedocs.org/projects/pip/builds/99999999/
        """
        scheme = "http" if settings.DEBUG else "https"
        full_url = "{scheme}://{domain}{absolute_url}".format(
            scheme=scheme,
            domain=settings.PRODUCTION_DOMAIN,
            absolute_url=self.get_absolute_url(),
        )
        return full_url

    def get_version_name(self):
        if self.version:
            return self.version.verbose_name
        return self.version_name

    def get_version_slug(self):
        if self.version:
            return self.version.slug
        return self.version_slug

    def get_version_type(self):
        if self.version:
            return self.version.type
        return self.version_type

    @property
    def vcs_url(self):
        if self.version:
            return self.version.vcs_url
        return get_vcs_url(
            project=self.project,
            version_type=self.get_version_type(),
            version_name=self.get_version_name(),
        )

    def get_commit_url(self):
        """Return the commit URL."""
        repo_url = self.project.repo
        if self.is_external:
            if "github" in repo_url:
                user, repo = get_github_username_repo(repo_url)
                if not user and not repo:
                    return ""

                return GITHUB_PULL_REQUEST_COMMIT_URL.format(
                    user=user,
                    repo=repo,
                    number=self.get_version_name(),
                    commit=self.commit,
                )
            if "gitlab" in repo_url:
                user, repo = get_gitlab_username_repo(repo_url)
                if not user and not repo:
                    return ""

                return GITLAB_MERGE_REQUEST_COMMIT_URL.format(
                    user=user,
                    repo=repo,
                    number=self.get_version_name(),
                    commit=self.commit,
                )
            # TODO: Add External Version Commit URL for Bitbucket.
        else:
            if "github" in repo_url:
                user, repo = get_github_username_repo(repo_url)
                if not user and not repo:
                    return ""

                return GITHUB_COMMIT_URL.format(user=user, repo=repo, commit=self.commit)
            if "gitlab" in repo_url:
                user, repo = get_gitlab_username_repo(repo_url)
                if not user and not repo:
                    return ""

                return GITLAB_COMMIT_URL.format(user=user, repo=repo, commit=self.commit)
            if "bitbucket" in repo_url:
                user, repo = get_bitbucket_username_repo(repo_url)
                if not user and not repo:
                    return ""

                return BITBUCKET_COMMIT_URL.format(user=user, repo=repo, commit=self.commit)

        return None

    def get_result_display(self):
        """Human-readable build result combining state and success."""
        if self.state == BUILD_STATE_FINISHED:
            if self.success:
                return _("Build passed")
            return _("Build failed")
        if self.state == BUILD_STATE_CANCELLED:
            return _("Build cancelled")
        return _("Building")

    @property
    def finished(self):
        """Return if build has an end state."""
        return self.state in BUILD_FINAL_STATES

    @property
    def is_stale(self):
        """Return if build state is triggered & date more than 5m ago."""
        mins_ago = timezone.now() - datetime.timedelta(minutes=5)
        return self.state == BUILD_STATE_TRIGGERED and self.date < mins_ago

    @property
    def is_external(self):
        type = self.version_type
        if self.version:
            type = self.version.type
        return type == EXTERNAL

    # NOTE: this isn't used
    @property
    def can_rebuild(self):
        """
        Check if external build can be rebuilt.

        Rebuild can be done only if the build is external,
        build version is active and
        it's the latest build for the version.
        see https://github.com/readthedocs/readthedocs.org/pull/6995#issuecomment-852918969
        """
        if self.is_external:
            is_latest_build = (
                self
                == Build.objects.filter(project=self.project, version=self.version)
                .only("id")
                .first()
            )
            return self.version and self.version.active and is_latest_build
        return False

    @property
    def external_version_name(self):
        return external_version_name(self)

    def reset(self):
        """
        Reset the build so it can be re-used when re-trying.

        Dates and states are usually overridden by the build,
        we care more about deleting the commands.
        """
        self.state = BUILD_STATE_TRIGGERED
        self.status = ""
        self.success = True
        self.builder = ""
        self.cold_storage = False
        # A previous attempt's answer doesn't hold for this one.
        self.base_commit = None
        self.commands.all().delete()
        self.notifications.all().delete()
        self.save()


class BuildCommandResultMixin:
    """
    Mixin for common command result methods/properties.

    Shared methods between the database model :py:class:`BuildCommandResult` and
    non-model representations of build command results from the API
    """

    @property
    def successful(self):
        """Did the command exit with a successful exit code."""
        return self.exit_code == 0

    @property
    def failed(self):
        """
        Did the command exit with a failing exit code.

        Helper for inverse of :py:meth:`successful`
        """
        return not self.successful

    @property
    def finished(self):
        """
        Check if the command has finished running.

        This is determined by checking if the `end_time` is not None.
        """
        return self.end_time is not None


class BuildCommandResult(BuildCommandResultMixin, models.Model):
    """Build command for a ``Build``."""

    build = models.ForeignKey(
        Build,
        verbose_name=_("Build"),
        related_name="commands",
        on_delete=models.CASCADE,
    )

    command = models.TextField(_("Command"))
    description = models.TextField(_("Description"), blank=True)
    output = models.TextField(_("Command output"), blank=True)
    exit_code = models.IntegerField(_("Command exit code"), null=True, blank=True)

    start_time = models.DateTimeField(_("Start time"), null=True, blank=True)
    end_time = models.DateTimeField(_("End time"), null=True, blank=True)

    class Meta:
        ordering = ["start_time"]
        get_latest_by = "start_time"

    objects = RelatedBuildQuerySet.as_manager()

    @property
    def run_time(self):
        """Total command runtime in seconds."""
        if self.start_time is not None and self.end_time is not None:
            diff = self.end_time - self.start_time
            return diff.seconds
