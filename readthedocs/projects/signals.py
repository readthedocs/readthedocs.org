"""Project signals."""

from dataclasses import asdict

import django.dispatch
import structlog
from django.conf import settings
from django.db.models.signals import post_delete
from django.db.models.signals import post_save
from django.dispatch import receiver

from readthedocs.builds.models import Version
from readthedocs.integrations.models import GitHubAppIntegrationProviderData
from readthedocs.integrations.models import Integration
from readthedocs.projects.models import AddonsConfig
from readthedocs.projects.models import Domain
from readthedocs.projects.models import HTTPHeader
from readthedocs.projects.models import Project
from readthedocs.projects.models import ProjectRelationship
from readthedocs.redirects.models import Redirect


log = structlog.get_logger(__name__)


before_vcs = django.dispatch.Signal()

before_build = django.dispatch.Signal()

# Used to purge files from the CDN
files_changed = django.dispatch.Signal()


@receiver(post_save, sender=Project)
def create_integration_on_github_app_project(instance, *args, **kwargs):
    """Create a GitHub App integration when a project is linked to a GitHub App."""
    project = instance
    if not project.is_github_app_project:
        return

    integration, _ = project.integrations.get_or_create(
        integration_type=Integration.GITHUBAPP,
    )
    # Save some metadata about the GitHub App installation and repository,
    # so we can know which repository the project was linked to.
    remote_repo = project.remote_repository
    installation = project.remote_repository.github_app_installation
    integration.provider_data = asdict(
        GitHubAppIntegrationProviderData(
            installation_id=installation.installation_id,
            repository_id=int(remote_repo.remote_id),
            repository_full_name=remote_repo.full_name,
        )
    )
    integration.save()


@receiver([post_save, post_delete], sender=Project)
@receiver([post_save, post_delete], sender=ProjectRelationship)
@receiver([post_save, post_delete], sender=Version)
@receiver([post_save, post_delete], sender=Domain)
@receiver([post_save, post_delete], sender=HTTPHeader)
@receiver([post_save, post_delete], sender=Redirect)
@receiver([post_save, post_delete], sender=AddonsConfig)
def delete_serving_records(sender, instance, origin=None, **kwargs):
    """Delete the serving records that a change makes out of date."""
    if not settings.RTD_PROXITO_FAST_PATH:
        return
    from readthedocs.proxito.records import delete_family_records
    from readthedocs.proxito.records import delete_records

    if sender is Project:
        delete_family_records(instance)
    elif sender is ProjectRelationship:
        delete_records([instance.parent_id, instance.child_id])
    elif isinstance(origin, Project):
        # Deleted together with its project, and so was the record.
        return
    elif sender is HTTPHeader:
        delete_records([instance.domain.project_id])
    else:
        delete_records([instance.project_id])
