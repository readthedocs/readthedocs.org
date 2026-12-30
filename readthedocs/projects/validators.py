"""Validators for projects app."""

import re
from urllib.parse import urlparse

from django.conf import settings
from django.core.exceptions import ValidationError
from django.core.validators import RegexValidator
from django.db.models import Sum
from django.db.models.functions import Length
from django.utils.deconstruct import deconstructible
from django.utils.html import format_html
from django.utils.translation import gettext_lazy as _

from readthedocs.builds.constants import CUSTOM_MATCH
from readthedocs.builds.constants import UNKNOWN
from readthedocs.builds.constants import VERSION_TYPES
from readthedocs.projects.constants import LANGUAGES


MAX_SIZE_ENV_VARS_PER_PROJECT = 256000


@deconstructible
class DomainNameValidator(RegexValidator):
    message = _("Enter a valid plain or internationalized domain name value")
    # Based on the domain name pattern from https://api.cloudflare.com/#zone-list-zones.
    regex = re.compile(r"^([a-zA-Z0-9]([a-zA-Z0-9-]*[a-zA-Z0-9])?\.)+[a-zA-Z0-9-]{2,20}$")


validate_domain_name = DomainNameValidator()


@deconstructible
class NoIPValidator(RegexValidator):
    message = _("The domain name can't be an IP address.")
    regex = re.compile(r"^(\d+\.)+\d+$")
    inverse_match = True


validate_no_ip = NoIPValidator()


@deconstructible
class RepositoryURLValidator:
    # Pattern for ``git@github.com:user/repo`` pattern
    re_git_user = re.compile(r"^[\w]+@.+")

    def __call__(self, value):
        public_schemes = ["https", "http"]
        private_schemes = ["ssh", "ssh+git"]
        # ``git://`` is unauthenticated and unencrypted, only allow it in dev
        # so a local repository can be served with ``git daemon``.
        local_schemes = ["file", "git"]
        valid_schemes = list(public_schemes)
        if settings.ALLOW_PRIVATE_REPOS:
            valid_schemes += private_schemes
        if settings.DEBUG:
            valid_schemes += local_schemes
        url = urlparse(value)

        # Malicious characters go first
        if "&&" in value or "|" in value:
            raise ValidationError(_("Invalid character in the URL"))
        if url.scheme in valid_schemes:
            return value

        # Repo URL is not a supported scheme at this point, but there are
        # several cases where we might support it
        # Launchpad
        if value.startswith("lp:"):
            return value

        # SSH cloning and ``git@github.com:user/project.git``
        if self.re_git_user.search(value) or url.scheme in private_schemes:
            if settings.ALLOW_PRIVATE_REPOS:
                return value

            # Throw a more helpful error message
            raise ValidationError("Manual cloning via SSH is not supported")

        # No more valid URLs without supported URL schemes
        raise ValidationError(_("Invalid scheme for URL"))


validate_repository_url = RepositoryURLValidator()


def validate_build_config_file(path):
    """
    Validate that user input is a good relative repository path.

    By 'good', we mean that it's a valid unix path,
    but not all valid unix paths are good repository paths.

    This validator checks for common mistakes.
    """
    invalid_characters = "[]{}()`'\"\\%&<>|,"
    valid_filenames = [".readthedocs.yaml"]

    if path.startswith("/"):
        raise ValidationError(
            _(
                "Use a relative path. It should not begin with '/'. "
                "The path is relative to the root of your repository."
            ),
            code="path_invalid",
        )
    if path.endswith("/"):
        raise ValidationError(
            _("The path cannot end with '/', as it cannot be a directory."),
            code="path_invalid",
        )
    if ".." in path:
        raise ValidationError(
            _("Found invalid sequence in path: '..'"),
            code="path_invalid",
        )
    if any(ch in path for ch in invalid_characters):
        raise ValidationError(
            format_html(
                _(
                    "Found invalid character. Avoid these characters: "
                    "<code>{invalid_characters}</code>"
                ),
                invalid_characters=invalid_characters,
            ),
            code="path_invalid",
        )

    is_valid = any(fn == path for fn in valid_filenames) or any(
        path.endswith(f"/{fn}") for fn in valid_filenames
    )
    if not is_valid and len(valid_filenames) == 1:
        raise ValidationError(
            format_html(
                _("The only allowed filename is <code>{filename}</code>."),
                filename=valid_filenames[0],
            ),
            code="path_invalid",
        )
    if not is_valid:
        raise ValidationError(
            format_html(
                _("The only allowed filenames are <code>{filenames}</code>."),
                filenames=", ".join(valid_filenames),
            ),
            code="path_invalid",
        )


def validate_custom_prefix(project, prefix):
    """
    Validate and clean the custom path prefix for a project.

    We validate that the prefix is defined in the correct project.
    Prefixes must be defined in the main project if the project is a translation.

    Raises ``ValidationError`` if the prefix is invalid.

    :param project: Project to validate the prefix
    :param prefix: Prefix to validate
    """
    if not prefix:
        return

    if project.main_language_project:
        raise ValidationError(
            "This project is a translation of another project, "
            "the custom prefix must be defined in the main project.",
            code="invalid_project",
        )

    return _clean_prefix(prefix)


def validate_custom_subproject_prefix(project, prefix):
    """
    Validate and clean the custom subproject prefix for a project.

    We validate that the subproject prefix is defined in a super project,
    not in a subproject.

    Raises ``ValidationError`` if the prefix is invalid.

    :param project: Project to validate the prefix
    :param prefix: Subproject prefix to validate
    """
    if not prefix:
        return

    main_project = project.main_language_project or project
    if main_project.is_subproject:
        raise ValidationError(
            "This project is a subproject, the subproject prefix must "
            'be defined in the parent project "custom_subproject_prefix" attribute.',
            code="invalid_project",
        )

    prefix = _clean_prefix(prefix)

    project_prefix = project.custom_prefix or "/"
    # If the custom project prefix and subproject prefix overlap,
    # we need to check that the first non-overlapping component isn't a valid language.
    # Since this will result in an ambiguous path that can't be resolved as a subproject.
    # This check is only needed if the project supports translations.
    if project.supports_translations and prefix.startswith(project_prefix):
        first_component = prefix.removeprefix(project_prefix).split("/")[0]
        valid_languages = [language[0] for language in LANGUAGES]
        if first_component in valid_languages:
            raise ValidationError(
                "Ambiguous path from overlapping prefixes. The component after "
                f"{project_prefix} from the custom subproject prefix can't be a language.",
                code="ambiguous_path",
            )
    return prefix


def _clean_prefix(prefix):
    """
    Validate and clean a prefix.

    Prefixes must:

    - Start and end with a slash

    :param prefix: Prefix to clean and validate
    """
    # TODO we could validate that only alphanumeric characters are used?
    prefix = prefix.strip("/")
    if not prefix:
        return "/"
    return f"/{prefix}/"


def validate_environment_variable_size(project, new_env_value, error_class=ValidationError):
    existing_size = (
        project.environmentvariable_set.annotate(size=Length("value")).aggregate(
            total_size=Sum("size")
        )["total_size"]
        or 0
    )
    if existing_size + len(new_env_value) > MAX_SIZE_ENV_VARS_PER_PROJECT:
        raise error_class(
            _("The total size of all environment variables in the project cannot exceed 256 KB.")
        )


def validate_subproject_alias(parent_project, alias, error_class=ValidationError):
    """
    Validate that a subproject alias is valid.

    This is an extra validation on top of the regex validation,
    to ensure that slashes are not allowed in subproject aliases
    for projects that don't have the feature enabled.
    """
    from readthedocs.projects.models import Feature

    if "/" in alias and not parent_project.has_feature(Feature.ALLOW_SLASHES_IN_SUBPROJECT_ALIAS):
        raise error_class(
            _("Aliases can't contain slashes."),
        )


# Automation rules validation, shared by the dashboard form and API v3.
# Each function takes already-parsed Python values and returns the normalized value.

# Version types a rule can apply to.
AUTOMATION_RULE_VERSION_TYPES = [(value, name) for value, name in VERSION_TYPES if value != UNKNOWN]

AUTOMATION_RULE_MATCH_REQUIRED_MESSAGE = _(
    "You should use either a predefined match or a custom match."
)


def validate_automation_rule_version_types(version_types):
    if not version_types:
        raise ValidationError(_("At least one version type must be selected."))
    return version_types


def validate_automation_rule_regex(value):
    """Check that ``value`` is a valid Python regex, empty values are normalized to ``None``."""
    if not value:
        return None
    try:
        re.compile(value)
    except Exception:
        raise ValidationError(_("Invalid Python regular expression."))
    return value


def validate_automation_rule_version_match_pattern(version_predefined_match_pattern, value):
    """Check that a custom pattern is given when the custom match is used."""
    if version_predefined_match_pattern == CUSTOM_MATCH and not value:
        raise ValidationError(AUTOMATION_RULE_MATCH_REQUIRED_MESSAGE)
    return validate_automation_rule_regex(value)


def clean_automation_rule_files_match_pattern(patterns):
    """Strip each file pattern and drop the empty ones, an empty list is normalized to ``None``."""
    patterns = [pattern.strip() for pattern in patterns or [] if pattern.strip()]
    return patterns or None
