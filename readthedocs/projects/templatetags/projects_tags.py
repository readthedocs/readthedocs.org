"""Project template tags and filters."""

from django import template

from readthedocs.builds.constants import INTERNAL
from readthedocs.builds.constants import MAX_BUILDS_ANONYMOUS
from readthedocs.core.permissions import AdminPermission
from readthedocs.projects.version_handling import comparable_version


register = template.Library()


@register.filter
def sort_version_aware(versions):
    """Takes a list of versions objects and sort them using version schemes."""
    repo_type = None
    if versions:
        repo_type = versions[0].project.repo_type
    return sorted(
        versions,
        key=lambda version: (
            comparable_version(version.verbose_name, repo_type=repo_type),
            version.verbose_name,
        ),
        reverse=True,
    )


@register.filter
def is_project_user(user, project):
    """Checks if the user has access to the project."""
    return user in AdminPermission.members(project)


@register.simple_tag
def get_project_active_versions(project, user):
    return project.versions(manager=INTERNAL).public(user=user, only_active=True)


@register.filter
def capped_build_count(project):
    """
    Count a project's builds, shown like "500+" past the build list's limit.

    The limit is the number of builds the build list shows to logged out users.
    The database stops counting there, unlike ``project.builds.count``.

    ``order_by()`` clears the default ordering of builds by date. With it,
    the database would sort every build of the project before applying the limit,
    which is as slow as counting them all.
    """
    count = project.builds.order_by().values("pk")[: MAX_BUILDS_ANONYMOUS + 1].count()
    if count > MAX_BUILDS_ANONYMOUS:
        return f"{MAX_BUILDS_ANONYMOUS}+"
    return count
