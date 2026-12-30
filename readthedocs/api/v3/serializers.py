import datetime
import json
import re
import urllib

from django.conf import settings
from django.contrib.auth.models import User
from django.db.models import Q
from django.urls import reverse
from django.utils.translation import gettext as _
from rest_flex_fields import FlexFieldsModelSerializer
from rest_flex_fields.serializers import FlexFieldsSerializerMixin
from rest_framework import serializers
from taggit.serializers import TaggitSerializer
from taggit.serializers import TagListSerializerField

from readthedocs.builds.constants import CUSTOM_MATCH
from readthedocs.builds.constants import INTERNAL
from readthedocs.builds.constants import LATEST
from readthedocs.builds.constants import STABLE
from readthedocs.builds.constants import UNKNOWN
from readthedocs.builds.constants import VERSION_TYPES
from readthedocs.builds.models import Build
from readthedocs.builds.models import BuildCommandResult
from readthedocs.builds.models import Version
from readthedocs.builds.utils import get_build_commands_from_storage
from readthedocs.builds.utils import normalize_build_command
from readthedocs.builds.version_slug import validate_version_slug
from readthedocs.core.permissions import AdminPermission
from readthedocs.core.resolver import Resolver
from readthedocs.core.utils import slugify
from readthedocs.core.utils.extend import SettingsOverrideObject
from readthedocs.integrations.models import Integration
from readthedocs.notifications.messages import registry
from readthedocs.notifications.models import Notification
from readthedocs.oauth.models import RemoteOrganization
from readthedocs.oauth.models import RemoteRepository
from readthedocs.organizations.models import Organization
from readthedocs.organizations.models import Team
from readthedocs.projects.constants import ADDONS_FLYOUT_SORTING_CUSTOM_PATTERN
from readthedocs.projects.constants import LANGUAGES
from readthedocs.projects.constants import PROGRAMMING_LANGUAGES
from readthedocs.projects.forms import DomainForm
from readthedocs.projects.forms import TranslationForm
from readthedocs.projects.forms import WebHookForm
from readthedocs.projects.models import AddonsConfig
from readthedocs.projects.models import AutomationRule
from readthedocs.projects.models import Domain
from readthedocs.projects.models import EmailHook
from readthedocs.projects.models import EnvironmentVariable
from readthedocs.projects.models import Project
from readthedocs.projects.models import ProjectRelationship
from readthedocs.projects.models import WebHook
from readthedocs.projects.models import WebHookEvent
from readthedocs.projects.validators import validate_environment_variable_size
from readthedocs.projects.validators import validate_subproject_alias
from readthedocs.redirects.constants import TYPE_CHOICES as REDIRECT_TYPE_CHOICES
from readthedocs.redirects.models import Redirect
from readthedocs.redirects.validators import validate_redirect
from readthedocs.subscriptions.constants import TYPE_CNAME
from readthedocs.subscriptions.products import get_feature


class UserSerializer(serializers.ModelSerializer):
    class Meta:
        model = User
        fields = [
            "username",
        ]


class BaseLinksSerializer(serializers.Serializer):
    def _absolute_url(self, path):
        scheme = "http" if settings.DEBUG else "https"
        domain = settings.PRODUCTION_DOMAIN
        return urllib.parse.urlunparse((scheme, domain, path, "", "", ""))


class BuildCreateSerializer(serializers.ModelSerializer):
    """
    Used when triggering (create action) a ``Build`` for a specific ``Version``.

    This serializer validates that no field is sent at all in the request.
    """

    class Meta:
        model = Build
        fields = []


class NotificationLinksSerializer(BaseLinksSerializer):
    _self = serializers.SerializerMethodField()

    def get__self(self, obj):
        path = obj.get_absolute_url()
        return self._absolute_url(path)


class BuildLinksSerializer(BaseLinksSerializer):
    _self = serializers.SerializerMethodField()
    version = serializers.SerializerMethodField()
    project = serializers.SerializerMethodField()
    notifications = serializers.SerializerMethodField()

    def get__self(self, obj):
        path = reverse(
            "projects-builds-detail",
            kwargs={
                "parent_lookup_project__slug": obj.project.slug,
                "build_pk": obj.pk,
            },
        )
        return self._absolute_url(path)

    def get_version(self, obj):
        if obj.version:
            path = reverse(
                "projects-versions-detail",
                kwargs={
                    "parent_lookup_project__slug": obj.project.slug,
                    "version_slug": obj.version.slug,
                },
            )
            return self._absolute_url(path)
        return None

    def get_project(self, obj):
        path = reverse(
            "projects-detail",
            kwargs={
                "project_slug": obj.project.slug,
            },
        )
        return self._absolute_url(path)

    def get_notifications(self, obj):
        path = reverse(
            "projects-builds-notifications-list",
            kwargs={
                "parent_lookup_project__slug": obj.project.slug,
                "parent_lookup_build__id": obj.pk,
            },
        )
        return self._absolute_url(path)


class BuildURLsSerializer(BaseLinksSerializer, serializers.Serializer):
    build = serializers.URLField(source="get_full_url")
    project = serializers.SerializerMethodField()
    version = serializers.SerializerMethodField()
    documentation = serializers.SerializerMethodField()
    commit = serializers.SerializerMethodField()

    def get_project(self, obj):
        path = reverse("projects_detail", kwargs={"project_slug": obj.project.slug})
        return self._absolute_url(path)

    def get_version(self, obj):
        if obj.version:
            path = reverse(
                "project_version_detail",
                kwargs={
                    "project_slug": obj.project.slug,
                    "version_slug": obj.version.slug,
                },
            )
            return self._absolute_url(path)
        return None

    def get_documentation(self, obj):
        if not obj.version:
            return None
        resolver = getattr(self.parent, "resolver", None) or Resolver()
        return resolver.resolve_version(project=obj.project, version=obj.version)

    def get_commit(self, obj):
        if obj.commit:
            return obj.get_commit_url()
        return None


class BuildCommandSerializer(serializers.ModelSerializer):
    run_time = serializers.ReadOnlyField()

    class Meta:
        model = BuildCommandResult
        fields = [
            "id",
            "command",
            "output",
            "exit_code",
            "start_time",
            "end_time",
            "run_time",
        ]


class BuildConfigSerializer(FlexFieldsSerializerMixin, serializers.Serializer):
    """
    Render ``Build.config`` property without modifying it.

    .. note::

       Any change on the output of that property will be reflected here,
       which may produce incompatible changes in the API.
    """

    def to_representation(self, instance):
        # For now, we want to return the ``config`` object as it is without
        # manipulating it.
        return instance


class BuildStateSerializer(serializers.Serializer):
    code = serializers.CharField(source="state")
    name = serializers.SerializerMethodField()

    def get_name(self, obj):
        return obj.state.title()


class BuildSerializer(FlexFieldsModelSerializer):
    project = serializers.SlugRelatedField(slug_field="slug", read_only=True)
    version = serializers.SlugRelatedField(slug_field="slug", read_only=True)
    created = serializers.DateTimeField(source="date")
    finished = serializers.SerializerMethodField()
    success = serializers.SerializerMethodField()
    duration = serializers.IntegerField(source="length")
    state = BuildStateSerializer(source="*")
    # ``Build.config`` only reads the ``readthedocs_yaml_config`` FK
    # (``select_related`` on the view), so it's cheap to always include it.
    # It used to be an expandable field, ``?expand=config`` is still accepted.
    config = BuildConfigSerializer(read_only=True)
    _links = BuildLinksSerializer(source="*")
    urls = BuildURLsSerializer(source="*")
    # Kept for backward compatibility. The field was removed from the model,
    # but we still return it as an empty string to avoid breaking API clients.
    error = serializers.SerializerMethodField()

    class Meta:
        model = Build
        fields = [
            "id",
            "version",
            "project",
            "created",
            "finished",
            "duration",
            "state",
            "success",
            "error",
            "commit",
            "config",
            "_links",
            "urls",
        ]

        # Commands include their full output, so they are opt-in.
        expandable_fields = {"commands": (BuildCommandSerializer, {"many": True})}

    def __init__(self, *args, resolver=None, **kwargs):
        # Use a shared resolver to reduce DB queries when building URLs that
        # need a domain lookup (e.g. ``urls.documentation``).
        # The resolver caches these lookups per project,
        # so one instance is shared by all the builds of a listing.
        self.resolver = resolver or Resolver()
        super().__init__(*args, **kwargs)

    def to_representation(self, instance):
        data = super().to_representation(instance)
        # ``commands`` is only present when requested with ``?expand=commands``.
        if "commands" in data:
            data["commands"] = self._get_commands(instance, data["commands"])
        return data

    def _get_commands(self, build, commands):
        """Return the build commands from cold storage, or the normalized ones from the DB."""
        stored_commands = get_build_commands_from_storage(build)
        if stored_commands is not None:
            # Storage holds the API v2 command fields, return only the v3 ones.
            fields = BuildCommandSerializer.Meta.fields
            return [{field: cmd.get(field) for field in fields} for cmd in stored_commands]

        # Normalize here instead of in ``BuildCommandSerializer``,
        # to avoid a lookup back to the project and version per command.
        project_slug = build.project.slug
        version_slug = build.get_version_slug()
        for cmd in commands:
            cmd["command"] = normalize_build_command(cmd["command"], project_slug, version_slug)
        return commands

    def get_error(self, obj):
        return ""

    def get_finished(self, obj):
        if obj.date and obj.length:
            return obj.date + datetime.timedelta(seconds=obj.length)

    def get_success(self, obj):
        """
        Return ``None`` if the build is not finished.

        This is needed because ``default=True`` in the model field.
        """
        if obj.finished:
            return obj.success

        return None


class NotificationMessageSerializer(serializers.Serializer):
    id = serializers.SlugField()
    header = serializers.CharField(source="get_rendered_header")
    body = serializers.CharField(source="get_rendered_body")
    type = serializers.CharField()
    icon_classes = serializers.CharField(source="get_display_icon_classes")

    class Meta:
        fields = [
            "id",
            "header",
            "body",
            "type",
            "icon_classes",
        ]


class NotificationCreateSerializer(serializers.ModelSerializer):
    message_id = serializers.ChoiceField(choices=sorted([(key, key) for key in registry.messages]))

    class Meta:
        model = Notification
        fields = [
            "message_id",
            "dismissable",
            "news",
            "state",
        ]


class NotificationSerializer(serializers.ModelSerializer):
    message = NotificationMessageSerializer(source="get_message", read_only=True)
    attached_to_content_type = serializers.SerializerMethodField()
    _links = NotificationLinksSerializer(source="*", read_only=True)
    attached_to_id = serializers.IntegerField(read_only=True)

    class Meta:
        model = Notification
        fields = [
            "id",
            "state",
            "dismissable",
            "news",
            "attached_to_content_type",
            "attached_to_id",
            "message",
            "_links",
        ]
        read_only_fields = ["dismissable", "news"]

    def get_attached_to_content_type(self, obj):
        # NOTE: Don't use name, because it can change based on the current language.
        return obj.attached_to_content_type.model


class VersionLinksSerializer(BaseLinksSerializer):
    _self = serializers.SerializerMethodField()
    builds = serializers.SerializerMethodField()
    project = serializers.SerializerMethodField()

    def get__self(self, obj):
        path = reverse(
            "projects-versions-detail",
            kwargs={
                "parent_lookup_project__slug": obj.project.slug,
                "version_slug": obj.slug,
            },
        )
        return self._absolute_url(path)

    def get_builds(self, obj):
        path = reverse(
            "projects-versions-builds-list",
            kwargs={
                "parent_lookup_project__slug": obj.project.slug,
                "parent_lookup_version__slug": obj.slug,
            },
        )
        return self._absolute_url(path)

    def get_project(self, obj):
        path = reverse(
            "projects-detail",
            kwargs={
                "project_slug": obj.project.slug,
            },
        )
        return self._absolute_url(path)


class VersionDashboardURLsSerializer(BaseLinksSerializer, serializers.Serializer):
    edit = serializers.SerializerMethodField()

    def get_edit(self, obj):
        path = reverse(
            "project_version_detail",
            kwargs={
                "project_slug": obj.project.slug,
                "version_slug": obj.slug,
            },
        )
        return self._absolute_url(path)


class VersionURLsSerializer(BaseLinksSerializer, serializers.Serializer):
    documentation = serializers.SerializerMethodField()
    vcs = serializers.URLField(source="vcs_url")
    dashboard = VersionDashboardURLsSerializer(source="*")

    def get_documentation(self, obj):
        resolver = getattr(self.parent, "resolver", None) or Resolver()
        return resolver.resolve_version(
            project=obj.project,
            version=obj,
        )


class VersionSerializer(serializers.ModelSerializer):
    aliases = serializers.SerializerMethodField()
    ref = serializers.CharField()
    downloads = serializers.SerializerMethodField()
    urls = VersionURLsSerializer(source="*")
    _links = VersionLinksSerializer(source="*")

    class Meta:
        model = Version
        fields = [
            "aliases",
            "id",
            "slug",
            "verbose_name",
            "identifier",
            "ref",
            "built",
            "active",
            "hidden",
            "type",
            "downloads",
            "urls",
            "_links",
            "privacy_level",
        ]

    def __init__(self, *args, resolver=None, **kwargs):
        # Use a shared resolver to reduce the amount of DB queries while
        # resolving version URLs.
        self.resolver = resolver or Resolver()
        super().__init__(*args, **kwargs)

    def get_downloads(self, obj):
        downloads = obj.get_downloads(resolver=self.resolver)
        data = {}

        for k, v in downloads.items():
            if k in ("html", "pdf", "epub"):
                # Keep backward compatibility
                if k == "html":
                    k = "htmlzip"

                data[k] = ("http:" if settings.DEBUG else "https:") + v

        return data

    def get_aliases(self, obj):
        if obj.machine and obj.slug in (STABLE, LATEST):
            if obj.slug == STABLE:
                alias_version = obj.project.get_original_stable_version()
            if obj.slug == LATEST:
                alias_version = obj.project.get_original_latest_version()
            if alias_version and alias_version.active:
                # NOTE: we use __class__, as this serializer can be subclassed.
                return [self.__class__(alias_version).data]
        return []


class VersionUpdateSerializer(serializers.ModelSerializer):
    """
    Used when modifying (update action) a ``Version``.

    It allows to change the version states, slug and privacy level only.
    """

    # ``validate_version_slug`` is stricter than the model's ``version_slug_validator``
    # (it normalizes the slug and compares, rather than matching a regex), and its error
    # suggests a valid slug. We drop the model validator so it doesn't run first and
    # mask that suggestion, which is also what the dashboard form ends up doing.
    slug = serializers.CharField(max_length=255, required=False, validators=[])

    class Meta:
        model = Version
        fields = [
            "active",
            "hidden",
            "privacy_level",
            "slug",
        ]

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)

        # If privacy levels are not allowed,
        # everything is public, we don't allow changing it.
        if not settings.ALLOW_PRIVATE_REPOS:
            self.fields.pop("privacy_level")

    def validate_slug(self, slug):
        validate_version_slug(slug, self.instance)
        return slug


class LanguageSerializer(serializers.Serializer):
    code = serializers.SerializerMethodField()
    name = serializers.SerializerMethodField()

    def get_code(self, language):
        return language

    def get_name(self, language):
        for code, name in LANGUAGES:
            if code == language:
                return name
        return "Unknown"


class ProgrammingLanguageSerializer(serializers.Serializer):
    code = serializers.SerializerMethodField()
    name = serializers.SerializerMethodField()

    def get_code(self, programming_language):
        return programming_language

    def get_name(self, programming_language):
        for code, name in PROGRAMMING_LANGUAGES:
            if code == programming_language:
                return name
        return "Unknown"


class ProjectURLsSerializer(BaseLinksSerializer, serializers.Serializer):
    """Serializer with all the user-facing URLs under Read the Docs."""

    documentation = serializers.SerializerMethodField()

    home = serializers.SerializerMethodField()
    builds = serializers.SerializerMethodField()
    versions = serializers.SerializerMethodField()
    downloads = serializers.SerializerMethodField()

    def get_home(self, obj):
        path = reverse("projects_detail", kwargs={"project_slug": obj.slug})
        return self._absolute_url(path)

    def get_builds(self, obj):
        path = reverse("builds_project_list", kwargs={"project_slug": obj.slug})
        return self._absolute_url(path)

    def get_versions(self, obj):
        path = reverse("project_version_list", kwargs={"project_slug": obj.slug})
        return self._absolute_url(path)

    def get_downloads(self, obj):
        # We are deprecating this field.
        # The URL for the page returned was deleted in ext-theme.
        # We are returning `None` just to not delete the field.
        return None

    def get_documentation(self, obj):
        version = getattr(self.parent, "version", None)
        resolver = getattr(self.parent, "resolver", None) or Resolver()
        return resolver.resolve_version(project=obj, version=version)


class RepositorySerializer(serializers.ModelSerializer):
    class Meta:
        model = Project
        fields = [
            "url",
            "type",
        ]
        # NOTE: rename fields using extra kwargs instead of re-defining them,
        # to keep other attributes like validators, help_text, etc.
        extra_kwargs = {
            "url": {"source": "repo"},
            "type": {"source": "repo_type"},
        }


class ProjectLinksSerializer(BaseLinksSerializer):
    _self = serializers.SerializerMethodField()

    versions = serializers.SerializerMethodField()
    builds = serializers.SerializerMethodField()
    environmentvariables = serializers.SerializerMethodField()
    redirects = serializers.SerializerMethodField()
    subprojects = serializers.SerializerMethodField()
    superproject = serializers.SerializerMethodField()
    translations = serializers.SerializerMethodField()
    notifications = serializers.SerializerMethodField()
    sync_versions = serializers.SerializerMethodField()

    def get__self(self, obj):
        path = reverse("projects-detail", kwargs={"project_slug": obj.slug})
        return self._absolute_url(path)

    def get_versions(self, obj):
        path = reverse(
            "projects-versions-list",
            kwargs={
                "parent_lookup_project__slug": obj.slug,
            },
        )
        return self._absolute_url(path)

    def get_environmentvariables(self, obj):
        path = reverse(
            "projects-environmentvariables-list",
            kwargs={
                "parent_lookup_project__slug": obj.slug,
            },
        )
        return self._absolute_url(path)

    def get_redirects(self, obj):
        path = reverse(
            "projects-redirects-list",
            kwargs={
                "parent_lookup_project__slug": obj.slug,
            },
        )
        return self._absolute_url(path)

    def get_builds(self, obj):
        path = reverse(
            "projects-builds-list",
            kwargs={
                "parent_lookup_project__slug": obj.slug,
            },
        )
        return self._absolute_url(path)

    def get_subprojects(self, obj):
        path = reverse(
            "projects-subprojects-list",
            kwargs={
                "parent_lookup_parent__slug": obj.slug,
            },
        )
        return self._absolute_url(path)

    def get_superproject(self, obj):
        path = reverse(
            "projects-superproject",
            kwargs={
                "project_slug": obj.slug,
            },
        )
        return self._absolute_url(path)

    def get_sync_versions(self, obj):
        path = reverse(
            "projects-sync-versions",
            kwargs={
                "project_slug": obj.slug,
            },
        )
        return self._absolute_url(path)

    def get_translations(self, obj):
        path = reverse(
            "projects-translations-list",
            kwargs={
                "parent_lookup_main_language_project__slug": obj.slug,
            },
        )
        return self._absolute_url(path)

    def get_notifications(self, obj):
        path = reverse(
            "projects-notifications-list",
            kwargs={
                "parent_lookup_project__slug": obj.slug,
            },
        )
        return self._absolute_url(path)


class ProjectCreateSerializerBase(TaggitSerializer, serializers.ModelSerializer):
    """Serializer used to Import a Project."""

    repository = RepositorySerializer(source="*")
    tags = TagListSerializerField(required=False)

    class Meta:
        model = Project
        fields = (
            "name",
            "language",
            "programming_language",
            "repository",
            "homepage",
            "tags",
            "privacy_level",
            "external_builds_privacy_level",
            "readthedocs_yaml_path",
        )
        # NOTE: rename fields using extra kwargs instead of re-defining them,
        # to keep other attributes like validators, help_text, etc.
        extra_kwargs = {
            "homepage": {"source": "project_url"},
            "show_build_overview_in_comment": {"required": False},
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        # If privacy levels are not allowed,
        # everything is public, we don't allow changing it.
        if not settings.ALLOW_PRIVATE_REPOS:
            self.fields.pop("privacy_level")
            self.fields.pop("external_builds_privacy_level")

    def _validate_remote_repository(self, data):
        """
        Validate connection between `Project` and `RemoteRepository`.

        We don't do anything in community, but we do ensure this relationship
        is possible before creating the `Project` on commercial when the
        organization has VCS SSO enabled.

        If we cannot ensure the relationship here, this method should raise a
        `ValidationError`.
        """

    def validate_name(self, value):
        potential_slug = slugify(value)
        if not potential_slug:
            raise serializers.ValidationError(
                _('Invalid project name "{0}": no slug generated.').format(value),
            )
        if Project.objects.filter(slug=potential_slug).exists():
            raise serializers.ValidationError(
                _('Project with slug "{0}" already exists.').format(potential_slug),
            )
        return value

    def validate(self, data):  # pylint: disable=arguments-renamed
        repo = data.get("repo")
        user = self.context["request"].user
        try:
            # We are looking for an exact match of the repository URL entered
            # by the user and any of the known URLs (ssh, clone, html) we have
            # in our database for this remote repository.
            #
            # If the `RemoteRepository` is found, we save it to link with
            # `Project` object after performing its creating.
            query = Q(ssh_url=repo) | Q(clone_url=repo) | Q(html_url=repo)
            remote_repository = RemoteRepository.objects.for_project_linking(user).get(query)
            data.update(
                {
                    "remote_repository": remote_repository,
                }
            )
        except RemoteRepository.DoesNotExist:
            self._validate_remote_repository(data)

        return data

    def create(self, validated_data):
        remote_repository = validated_data.pop("remote_repository", None)
        project = super().create(validated_data)

        # Link the Project with the RemoteRepository if we found it.
        if remote_repository:
            project.remote_repository = remote_repository
            project.save()

        return project


class ProjectCreateSerializer(SettingsOverrideObject):
    _default_class = ProjectCreateSerializerBase


class ProjectUpdateSerializerBase(TaggitSerializer, serializers.ModelSerializer):
    """Serializer used to modify a Project once imported."""

    repository = RepositorySerializer(source="*")
    tags = TagListSerializerField(required=False)
    git_checkout_command = serializers.ListField(
        child=serializers.CharField(),
        allow_null=True,
        required=False,
    )

    class Meta:
        model = Project
        fields = (
            # Settings
            "name",
            "repository",
            "language",
            "programming_language",
            "homepage",
            "description",
            "tags",
            "git_checkout_command",
            "show_build_overview_in_comment",
            # Advanced Settings -> General Settings
            "default_version",
            "default_branch",
            "analytics_code",
            "analytics_disabled",
            "show_version_warning",
            "versioning_scheme",
            "external_builds_enabled",
            "privacy_level",
            "external_builds_privacy_level",
            "readthedocs_yaml_path",
            # NOTE: we do not allow to change any setting that can be set via
            # the YAML config file.
        )
        # NOTE: rename fields using extra kwargs instead of re-defining them,
        # to keep other attributes like validators, help_text, etc.
        extra_kwargs = {
            "homepage": {"source": "project_url"},
            "show_build_overview_in_comment": {"required": False},
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        # If privacy levels are not allowed,
        # everything is public, we don't allow changing it.
        if not settings.ALLOW_PRIVATE_REPOS:
            self.fields.pop("privacy_level")
            self.fields.pop("external_builds_privacy_level")


class ProjectUpdateSerializer(SettingsOverrideObject):
    _default_class = ProjectUpdateSerializerBase


class ProjectPermissionSerializer(serializers.Serializer):
    admin = serializers.SerializerMethodField()

    def get_admin(self, obj):
        user = self.context.get("request").user
        return AdminPermission.is_admin(user, obj)


class RelatedProjectSerializer(serializers.ModelSerializer):
    """
    Stripped version of the ProjectSerializer to be used when including related projects.

    This serializer is used to avoid leaking information about a private project through
    a public project. Instead of checking if user has access to the project,
    we just show the slug.
    """

    _links = ProjectLinksSerializer(source="*")

    class Meta:
        model = Project
        fields = [
            "slug",
            "_links",
        ]


class ProjectSerializer(FlexFieldsModelSerializer):
    """
    Project serializer.

    .. note::

       When using organizations, projects don't have the concept of users.
       But we have organization.owners.
    """

    homepage = serializers.SerializerMethodField()
    language = LanguageSerializer()
    programming_language = ProgrammingLanguageSerializer()
    repository = RepositorySerializer(source="*")
    urls = ProjectURLsSerializer(source="*")
    subproject_of = serializers.SerializerMethodField()
    translation_of = serializers.SerializerMethodField()
    default_branch = serializers.CharField(source="get_default_branch")
    tags = serializers.StringRelatedField(many=True)
    users = UserSerializer(many=True)
    single_version = serializers.BooleanField(source="is_single_version")

    _links = ProjectLinksSerializer(source="*")

    # TODO: adapt these fields with the proper names in the db and then remove
    # them from here
    created = serializers.DateTimeField(source="pub_date")
    modified = serializers.DateTimeField(source="modified_date")

    related_project_serializer = RelatedProjectSerializer

    class Meta:
        model = Project
        fields = [
            "id",
            "name",
            "slug",
            "created",
            "modified",
            "language",
            "programming_language",
            "homepage",
            "repository",
            "default_version",
            "default_branch",
            "subproject_of",
            "translation_of",
            "urls",
            "tags",
            "privacy_level",
            "readthedocs_yaml_path",
            "external_builds_privacy_level",
            "versioning_scheme",
            # Kept for backwards compatibility,
            # versioning_scheme should be used instead.
            "single_version",
            # NOTE: ``expandable_fields`` must not be included here. Otherwise,
            # they will be tried to be rendered and fail
            # 'active_versions',
            "_links",
            "users",
        ]

        expandable_fields = {
            # NOTE: this has to be a Model method, can't be a
            # ``SerializerMethodField`` as far as I know.
            # NOTE: this lists public versions only.
            "active_versions": (
                VersionSerializer,
                {
                    "many": True,
                },
            ),
            # NOTE: we use a different serializer with just a subset of fields
            # to avoid leaking information about the organization through a public project.
            # Users can use the /api/v3/organizations/ endpoint to get more information
            # about the organization.
            "organization": (
                "readthedocs.api.v3.serializers.RelatedOrganizationSerializer",
                # NOTE: we cannot have a Project with multiple organizations.
                {"source": "organizations.first"},
            ),
            "permissions": (
                ProjectPermissionSerializer,
                {
                    "source": "*",
                },
            ),
        }

    def __init__(self, *args, resolver=None, **kwargs):
        # Receive a `Version` here to build URLs properly
        self.version = kwargs.pop("version", None)

        # Use a shared resolver to reduce the amount of DB queries while
        # resolving version URLs.
        self.resolver = resolver or Resolver()

        super().__init__(*args, **kwargs)
        # When using organizations, projects don't have the concept of users.
        # But we have organization.owners.
        # Set here instead of at the class level,
        # so is easier to test.
        if settings.RTD_ALLOW_ORGANIZATIONS:
            self.fields.pop("users", None)

    def get_homepage(self, obj):
        # Overridden only to return ``None`` when the project_url is ``''``
        return obj.project_url or None

    def get_translation_of(self, obj):
        if obj.main_language_project:
            # Since the related project can be private, we use a restricted serializer.
            return self.related_project_serializer(obj.main_language_project).data
        return None

    def get_subproject_of(self, obj):
        if obj.main_language_project:
            # If the project is a translation, it can't be a subproject,
            # so it doesn't have a superproject.
            return None

        superproject = obj.superproject
        if superproject:
            # Since the related project can be private, we use a restricted serializer.
            return self.related_project_serializer(superproject).data
        return None


class SubprojectCreateSerializer(FlexFieldsModelSerializer):
    """Serializer used to define a Project as subproject of another Project."""

    child = serializers.SlugRelatedField(
        slug_field="slug",
        queryset=Project.objects.none(),
    )

    class Meta:
        model = ProjectRelationship
        fields = [
            "child",
            "alias",
        ]

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.parent_project = self.context["parent"]
        user = self.context["request"].user
        self.fields["child"].queryset = self.parent_project.get_subproject_candidates(user)
        # Give users a better error message.
        self.fields["child"].error_messages["does_not_exist"] = _(
            "Project with {slug_name}={value} is not valid as subproject"
        )

    def validate(self, data):
        self.parent_project.is_valid_as_superproject(serializers.ValidationError)

        # Alias is optional, it defaults to the child's slug when not given.
        alias = data.get("alias") or data["child"].slug

        # Check there is not a subproject with this alias already
        subproject = self.parent_project.subprojects.filter(alias=alias)
        if subproject.exists():
            raise serializers.ValidationError(
                {"alias": _("A subproject with this alias already exists")},
            )

        validate_subproject_alias(
            parent_project=self.parent_project,
            alias=alias,
            error_class=serializers.ValidationError,
        )

        data["alias"] = alias
        return data


class SubprojectLinksSerializer(BaseLinksSerializer):
    _self = serializers.SerializerMethodField()
    parent = serializers.SerializerMethodField()

    def get__self(self, obj):
        path = reverse(
            "projects-subprojects-detail",
            kwargs={
                "parent_lookup_parent__slug": obj.parent.slug,
                "alias_slug": obj.alias,
            },
        )
        return self._absolute_url(path)

    def get_parent(self, obj):
        path = reverse(
            "projects-detail",
            kwargs={
                "project_slug": obj.parent.slug,
            },
        )
        return self._absolute_url(path)


class ChildProjectSerializer(ProjectSerializer):
    """
    Serializer to render a Project when listed under ProjectRelationship.

    It's exactly the same as ``ProjectSerializer`` but without some fields.
    """

    class Meta(ProjectSerializer.Meta):
        fields = [
            field for field in ProjectSerializer.Meta.fields if field not in ["subproject_of"]
        ]


class SubprojectSerializer(serializers.ModelSerializer):
    """Serializer to render a subproject (``ProjectRelationship``)."""

    child = ChildProjectSerializer()
    _links = SubprojectLinksSerializer(source="*")

    class Meta:
        model = ProjectRelationship
        fields = [
            "child",
            "alias",
            "_links",
        ]


class SubprojectDestroySerializer(serializers.ModelSerializer):
    """Serializer used to remove a subproject relationship to a Project."""

    class Meta:
        model = ProjectRelationship
        fields = ("alias",)


class RedirectLinksSerializer(BaseLinksSerializer):
    _self = serializers.SerializerMethodField()
    project = serializers.SerializerMethodField()

    def get__self(self, obj):
        path = reverse(
            "projects-redirects-detail",
            kwargs={
                "parent_lookup_project__slug": obj.project.slug,
                "redirect_pk": obj.pk,
            },
        )
        return self._absolute_url(path)

    def get_project(self, obj):
        path = reverse(
            "projects-detail",
            kwargs={
                "project_slug": obj.project.slug,
            },
        )
        return self._absolute_url(path)


class RedirectSerializerBase(serializers.ModelSerializer):
    project = serializers.SlugRelatedField(slug_field="slug", read_only=True)
    created = serializers.DateTimeField(source="create_dt", read_only=True)
    modified = serializers.DateTimeField(source="update_dt", read_only=True)
    _links = RedirectLinksSerializer(source="*", read_only=True)

    class Meta:
        model = Redirect
        fields = [
            "pk",
            "created",
            "modified",
            "project",
            "type",
            "from_url",
            "to_url",
            "force",
            "enabled",
            "description",
            "http_status",
            "position",
            "_links",
        ]
        # NOTE: rename fields using extra kwargs instead of re-defining them,
        # to keep other attributes like validators, help_text, etc.
        extra_kwargs = {
            "type": {"source": "redirect_type"},
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        # Allow using the old redirect types, so we can raise the proper error in ``validate_type`.
        self._removed_redirects = [
            ("prefix", "Removed, use an `exact` redirect instead."),
            ("sphinx_html", "Renamed, use `clean_url_to_html` instead."),
            ("sphinx_htmldir", "Renamed, use `html_to_clean_url` instead."),
        ]
        self.fields["type"].choices = list(REDIRECT_TYPE_CHOICES) + self._removed_redirects

    def validate_type(self, value):
        blog_link = "https://blog.readthedocs.com/new-improvements-to-redirects/"
        if value == "prefix":
            raise serializers.ValidationError(
                _(
                    f"Prefix redirects have been removed. Please use an exact redirect `/prefix/*` instead. See {blog_link}."
                )
            )
        if value == "sphinx_html":
            raise serializers.ValidationError(
                _(f"sphinx_html redirect has been renamed to clean_url_to_html. See {blog_link}.")
            )
        if value == "sphinx_htmldir":
            raise serializers.ValidationError(
                _(
                    f"sphinx_htmldir redirect has been renamed to html_to_clean_url. See {blog_link}."
                )
            )
        return value

    def create(self, validated_data):
        validate_redirect(
            project=validated_data["project"],
            pk=None,
            redirect_type=validated_data["redirect_type"],
            from_url=validated_data.get("from_url", ""),
            to_url=validated_data.get("to_url", ""),
            error_class=serializers.ValidationError,
        )
        return super().create(validated_data)

    def update(self, instance, validated_data):
        validate_redirect(
            project=instance.project,
            pk=instance.pk,
            redirect_type=validated_data.get("redirect_type", instance.redirect_type),
            from_url=validated_data.get("from_url", instance.from_url),
            to_url=validated_data.get("to_url", instance.to_url),
            error_class=serializers.ValidationError,
        )
        return super().update(instance, validated_data)


class RedirectCreateSerializer(RedirectSerializerBase):
    pass


class RedirectDetailSerializer(RedirectSerializerBase):
    """Override RedirectSerializerBase to sanitize the empty fields."""

    from_url = serializers.SerializerMethodField()
    to_url = serializers.SerializerMethodField()

    def get_from_url(self, obj):
        # Overridden only to return ``None`` when the description is ``''``
        return obj.from_url or None

    def get_to_url(self, obj):
        # Overridden only to return ``None`` when the description is ``''``
        return obj.to_url or None


class EnvironmentVariableLinksSerializer(BaseLinksSerializer):
    _self = serializers.SerializerMethodField()
    project = serializers.SerializerMethodField()

    def get__self(self, obj):
        path = reverse(
            "projects-environmentvariables-detail",
            kwargs={
                "parent_lookup_project__slug": obj.project.slug,
                "environmentvariable_pk": obj.pk,
            },
        )
        return self._absolute_url(path)

    def get_project(self, obj):
        path = reverse(
            "projects-detail",
            kwargs={
                "project_slug": obj.project.slug,
            },
        )
        return self._absolute_url(path)


class EnvironmentVariableSerializer(serializers.ModelSerializer):
    project = serializers.SlugRelatedField(slug_field="slug", read_only=True)
    _links = EnvironmentVariableLinksSerializer(source="*", read_only=True)

    class Meta:
        model = EnvironmentVariable
        fields = [
            "pk",
            "created",
            "modified",
            "name",
            "value",
            "public",
            "project",
            "_links",
        ]
        extra_kwargs = {
            "value": {"write_only": True},
        }

    def create(self, validated_data):
        validate_environment_variable_size(
            project=validated_data["project"],
            new_env_value=validated_data["value"],
            error_class=serializers.ValidationError,
        )
        return super().create(validated_data)

    def update(self, instance, validated_data):
        validate_environment_variable_size(
            project=instance.project,
            new_env_value=validated_data["value"],
            error_class=serializers.ValidationError,
        )
        return super().update(instance, validated_data)


class OrganizationLinksSerializer(BaseLinksSerializer):
    _self = serializers.SerializerMethodField()
    projects = serializers.SerializerMethodField()
    notifications = serializers.SerializerMethodField()

    def get__self(self, obj):
        path = reverse(
            "organizations-detail",
            kwargs={
                "organization_slug": obj.slug,
            },
        )
        return self._absolute_url(path)

    def get_projects(self, obj):
        path = reverse(
            "organizations-projects-list",
            kwargs={
                "parent_lookup_organizations__slug": obj.slug,
            },
        )
        return self._absolute_url(path)

    def get_notifications(self, obj):
        path = reverse(
            "organizations-notifications-list",
            kwargs={
                "parent_lookup_organization__slug": obj.slug,
            },
        )
        return self._absolute_url(path)


class TeamSerializer(FlexFieldsModelSerializer):
    # TODO: add ``projects`` as flex field when we have a
    # /organizations/<slug>/teams/<slug>/projects endpoint

    created = serializers.DateTimeField(source="pub_date")
    modified = serializers.DateTimeField(source="modified_date")

    class Meta:
        model = Team
        fields = (
            "name",
            "slug",
            "created",
            "modified",
            "access",
        )

        expandable_fields = {
            "members": (UserSerializer, {"many": True}),
        }


class OrganizationSerializer(serializers.ModelSerializer):
    created = serializers.DateTimeField(source="pub_date")
    modified = serializers.DateTimeField(source="modified_date")
    owners = UserSerializer(many=True)

    _links = OrganizationLinksSerializer(source="*")

    class Meta:
        model = Organization
        fields = (
            "name",
            "description",
            "url",
            "slug",
            "email",
            "owners",
            "created",
            "modified",
            "disabled",
            "_links",
        )


class RelatedOrganizationSerializer(serializers.ModelSerializer):
    """
    Stripped version of the OrganizationSerializer to be used when listing projects.

    This serializer is used to avoid leaking information about the organization through a public project.
    Instead of checking if user has access to the organization, we just show the name and slug.
    """

    _links = OrganizationLinksSerializer(source="*")

    class Meta:
        model = Organization
        fields = (
            "slug",
            "_links",
        )


class RemoteOrganizationSerializer(serializers.ModelSerializer):
    class Meta:
        model = RemoteOrganization
        fields = [
            "pk",
            "slug",
            "name",
            "avatar_url",
            "url",
            "vcs_provider",
            "created",
            "modified",
        ]
        read_only_fields = fields


class RemoteRepositorySerializer(FlexFieldsModelSerializer):
    admin = serializers.SerializerMethodField("is_admin")
    projects = serializers.SerializerMethodField()

    class Meta:
        model = RemoteRepository
        fields = [
            "pk",
            "name",
            "full_name",
            "description",
            "admin",
            "avatar_url",
            "ssh_url",
            "clone_url",
            "html_url",
            "vcs",
            "vcs_provider",
            "private",
            "default_branch",
            "created",
            "modified",
            "projects",
        ]
        read_only_fields = fields
        expandable_fields = {
            "remote_organization": (
                RemoteOrganizationSerializer,
                {"source": "organization"},
            ),
        }

    def is_admin(self, obj):
        request = self.context["request"]

        # Use annotated value from RemoteRepositoryViewSet queryset
        if hasattr(obj, "_admin"):
            return obj._admin

        return obj.remote_repository_relations.filter(user=request.user, admin=True).exists()

    def get_projects(self, obj):
        request = self.context["request"]
        projects = (
            Project.objects.public(user=request.user)
            .filter(remote_repository=obj)
            .prefetch_related("users")
        )
        return ProjectSerializer(projects, many=True).data


def raise_form_errors(form):
    """Raise the errors of a dashboard form as an API validation error."""
    raise serializers.ValidationError(
        {
            "non_field_errors" if field == "__all__" else field: list(messages)
            for field, messages in form.errors.items()
        }
    )


class ProjectResourceLinksSerializer(BaseLinksSerializer):
    """Links for a resource nested under a project and looked up by its primary key."""

    basename = None
    lookup_url_kwarg = None

    _self = serializers.SerializerMethodField()
    project = serializers.SerializerMethodField()

    def get__self(self, obj):
        path = reverse(
            f"{self.basename}-detail",
            kwargs={
                "parent_lookup_project__slug": obj.project.slug,
                self.lookup_url_kwarg: obj.pk,
            },
        )
        return self._absolute_url(path)

    def get_project(self, obj):
        path = reverse("projects-detail", kwargs={"project_slug": obj.project.slug})
        return self._absolute_url(path)


class AddonsConfigSerializer(serializers.ModelSerializer):
    options_base_version = serializers.SlugRelatedField(
        slug_field="slug",
        queryset=Version.objects.none(),
        allow_null=True,
        required=False,
    )
    filetreediff_ignored_files = serializers.ListField(
        child=serializers.CharField(),
        allow_null=True,
        required=False,
    )

    class Meta:
        model = AddonsConfig
        fields = [
            "enabled",
            "options_root_selector",
            "options_base_version",
            "analytics_enabled",
            "customscript_enabled",
            "customscript_src",
            "doc_diff_enabled",
            "filetreediff_enabled",
            "filetreediff_ignored_files",
            "flyout_enabled",
            "flyout_sorting",
            "flyout_sorting_latest_stable_at_beginning",
            "flyout_sorting_custom_pattern",
            "flyout_position",
            "hotkeys_enabled",
            "search_enabled",
            "search_show_subprojects_filter",
            "linkpreviews_enabled",
            "linkpreviews_selector",
            "notifications_enabled",
            "notifications_show_on_latest",
            "notifications_show_on_non_stable",
            "notifications_show_on_external",
        ]

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["options_base_version"].queryset = self.instance.project.versions(
            manager=INTERNAL
        )
        # Addons can only be disabled completely on Read the Docs for Business.
        if not settings.RTD_ALLOW_ORGANIZATIONS:
            self.fields["enabled"].read_only = True

    def validate(self, attrs):
        sorting = attrs.get("flyout_sorting", self.instance.flyout_sorting)
        pattern = attrs.get(
            "flyout_sorting_custom_pattern", self.instance.flyout_sorting_custom_pattern
        )
        if sorting == ADDONS_FLYOUT_SORTING_CUSTOM_PATTERN and not pattern:
            raise serializers.ValidationError(
                _("The flyout sorting custom pattern is required when selecting a custom pattern.")
            )
        return attrs


class DomainLinksSerializer(ProjectResourceLinksSerializer):
    basename = "projects-domains"
    lookup_url_kwarg = "domain_pk"


class DomainSerializer(serializers.ModelSerializer):
    """
    Custom domain of a project.

    Validation is done by the dashboard form, so both apply the same rules.
    """

    project = serializers.SlugRelatedField(slug_field="slug", read_only=True)
    _links = DomainLinksSerializer(source="*", read_only=True)

    class Meta:
        model = Domain
        fields = [
            "pk",
            "created",
            "modified",
            "project",
            "domain",
            "canonical",
            "https",
            "ssl_status",
            "_links",
        ]
        read_only_fields = ["ssl_status"]
        # The form validates the domain.
        extra_kwargs = {"domain": {"validators": []}}

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        # Like in the dashboard, the domain can't be changed after it's created,
        # and HTTPS can only be changed for existing domains.
        if self.instance is None:
            self.fields["https"].read_only = True
        else:
            self.fields["domain"].read_only = True

    def validate(self, attrs):
        project = self.context["project"]
        if not get_feature(project, feature_type=TYPE_CNAME) or project.superproject:
            raise serializers.ValidationError(_("Custom domains are not allowed on this project."))

        data = attrs
        if self.instance:
            data = {"canonical": self.instance.canonical, "https": self.instance.https, **attrs}
        self.form = DomainForm(data, instance=self.instance, project=project)
        if not self.form.is_valid():
            raise_form_errors(self.form)
        return attrs

    def create(self, validated_data):
        return self.form.save()

    def update(self, instance, validated_data):
        domain = self.form.save()
        domain.restart_validation_process()
        return domain


class EmailNotificationLinksSerializer(ProjectResourceLinksSerializer):
    basename = "projects-email-notifications"
    lookup_url_kwarg = "emailnotification_pk"


class EmailNotificationSerializer(serializers.ModelSerializer):
    project = serializers.SlugRelatedField(slug_field="slug", read_only=True)
    _links = EmailNotificationLinksSerializer(source="*", read_only=True)

    class Meta:
        model = EmailHook
        fields = [
            "pk",
            "created",
            "modified",
            "project",
            "email",
            "_links",
        ]

    def create(self, validated_data):
        # Like the dashboard, adding the same email twice keeps a single notification.
        return EmailHook.objects.get_or_create(**validated_data)[0]


class WebhookLinksSerializer(ProjectResourceLinksSerializer):
    basename = "projects-webhooks"
    lookup_url_kwarg = "webhook_pk"


class WebhookSerializer(serializers.ModelSerializer):
    project = serializers.SlugRelatedField(slug_field="slug", read_only=True)
    events = serializers.SlugRelatedField(
        slug_field="name",
        many=True,
        allow_empty=False,
        queryset=WebHookEvent.objects.all(),
    )
    payload = serializers.CharField(max_length=25000, required=False)
    _links = WebhookLinksSerializer(source="*", read_only=True)

    class Meta:
        model = WebHook
        fields = [
            "pk",
            "created",
            "modified",
            "project",
            "url",
            "events",
            "payload",
            "secret",
            "_links",
        ]
        read_only_fields = ["secret"]

    def validate_payload(self, payload):
        try:
            return json.dumps(json.loads(payload), indent=2)
        except ValueError:
            raise serializers.ValidationError(_("The payload must be a valid JSON object."))

    def create(self, validated_data):
        # Same default as the dashboard's form.
        validated_data.setdefault("payload", WebHookForm().fields["payload"].initial)
        return super().create(validated_data)


class IntegrationLinksSerializer(ProjectResourceLinksSerializer):
    basename = "projects-integrations"
    lookup_url_kwarg = "integration_pk"

    webhook = serializers.SerializerMethodField()

    def get_webhook(self, obj):
        """URL the Git provider sends its events to."""
        if obj.integration_type == Integration.GITHUBAPP:
            return None
        path = reverse(
            "api_webhook",
            kwargs={"project_slug": obj.project.slug, "integration_pk": obj.pk},
        )
        return self._absolute_url(path)


class IntegrationSerializer(serializers.ModelSerializer):
    project = serializers.SlugRelatedField(slug_field="slug", read_only=True)
    type = serializers.ChoiceField(
        source="integration_type",
        choices=Integration.WEBHOOK_INTEGRATIONS,
    )
    _links = IntegrationLinksSerializer(source="*", read_only=True)

    class Meta:
        model = Integration
        fields = [
            "pk",
            "created",
            "modified",
            "project",
            "type",
            "secret",
            "_links",
        ]
        read_only_fields = ["secret"]

    def create(self, validated_data):
        # The manager creates the model of the integration type.
        return Integration.objects.create(**validated_data)


class AutomationRuleLinksSerializer(ProjectResourceLinksSerializer):
    basename = "projects-automation-rules"
    lookup_url_kwarg = "automationrule_pk"


class AutomationRuleSerializer(serializers.ModelSerializer):
    project = serializers.SlugRelatedField(slug_field="slug", read_only=True)
    version_types = serializers.ListField(
        child=serializers.ChoiceField(
            choices=[(value, name) for value, name in VERSION_TYPES if value != UNKNOWN]
        ),
        allow_empty=False,
    )
    webhook_files_match_pattern = serializers.ListField(
        child=serializers.CharField(),
        allow_null=True,
        required=False,
    )
    _links = AutomationRuleLinksSerializer(source="*", read_only=True)

    class Meta:
        model = AutomationRule
        fields = [
            "pk",
            "created",
            "modified",
            "project",
            "priority",
            "enabled",
            "description",
            "version_types",
            "version_predefined_match_pattern",
            "version_match_pattern",
            "webhook_files_match_pattern",
            "webhook_labels_match_pattern",
            "webhook_commit_message_match_pattern",
            "action",
            "_links",
        ]
        # The priority is changed with the ``move`` action.
        read_only_fields = ["priority"]
        extra_kwargs = {"version_predefined_match_pattern": {"required": False}}

    def _validate_regex(self, value):
        if not value:
            return None
        try:
            re.compile(value)
        except re.error:
            raise serializers.ValidationError(_("Invalid Python regular expression."))
        return value

    validate_version_match_pattern = _validate_regex
    validate_webhook_labels_match_pattern = _validate_regex
    validate_webhook_commit_message_match_pattern = _validate_regex

    def validate(self, attrs):
        predefined = attrs.get(
            "version_predefined_match_pattern",
            getattr(self.instance, "version_predefined_match_pattern", None),
        )
        pattern = attrs.get(
            "version_match_pattern",
            getattr(self.instance, "version_match_pattern", None),
        )
        if not predefined:
            if not pattern:
                raise serializers.ValidationError(
                    {"version_predefined_match_pattern": _("This field is required.")}
                )
            attrs["version_predefined_match_pattern"] = CUSTOM_MATCH
        elif predefined == CUSTOM_MATCH and not pattern:
            raise serializers.ValidationError(
                {"version_match_pattern": _("A custom match requires a pattern.")}
            )
        return attrs


class AutomationRuleMoveSerializer(serializers.Serializer):
    steps = serializers.IntegerField(
        help_text=_("Number of positions to move the rule, a negative number moves it up."),
    )


class TranslationCreateSerializer(serializers.Serializer):
    """
    Add a project as a translation of another one.

    Validation is done by the dashboard form, so both apply the same rules.
    """

    project = serializers.SlugField(help_text=_("Slug of the project to add as a translation."))

    def validate(self, attrs):
        self.form = TranslationForm(
            attrs,
            parent=self.context["parent"],
            user=self.context["request"].user,
        )
        if not self.form.is_valid():
            raise_form_errors(self.form)
        return attrs

    def create(self, validated_data):
        self.form.save()
        return self.form.translation
