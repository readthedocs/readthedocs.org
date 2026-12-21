"""
Serving records: what the fast path needs to know about a project.

A record is built from a project with the same code Django serves docs with,
and stored as one JSON row.
It's deleted when the project changes and built again on the next request,
and ignored once it's older than ``RTD_PROXITO_FAST_PATH_MAX_AGE``.
"""

from django.conf import settings
from django.db import transaction
from django.db.models import Q

from readthedocs.builds.constants import INTERNAL
from readthedocs.core.resolver import Resolver
from readthedocs.projects.constants import OLD_LANGUAGES_CODE_MAPPING
from readthedocs.projects.constants import PUBLIC
from readthedocs.projects.models import AddonsConfig
from readthedocs.projects.models import Project
from readthedocs.projects.models import ServingRecord
from readthedocs.proxito.middleware import ProxitoMiddleware


def get_fallback_reason(project):
    """Why Django has to answer every request to this project, if it does."""
    if settings.RTD_ALLOW_ORGANIZATIONS or settings.ALLOW_PRIVATE_REPOS:
        return "organizations and private docs"
    if project.language in OLD_LANGUAGES_CODE_MAPPING:
        return "old language code"
    if project.redirects.filter(force=True, enabled=True).exists():
        return "forced redirects"
    if "readthedocsext.spamfighting" in settings.INSTALLED_APPS:
        from readthedocsext.spamfighting.utils import is_serve_docs_denied  # noqa

        if is_serve_docs_denied(project):
            return "spam"
    return None


def build_domain(domain):
    hsts = []
    if domain.hsts_max_age:
        hsts.append(f"max-age={domain.hsts_max_age}")
        if domain.hsts_include_subdomains:
            hsts.append("includeSubDomains")
        if domain.hsts_preload:
            hsts.append("preload")
    return {
        "https": domain.https,
        "hsts": "; ".join(hsts),
        "headers": [
            [header.name, header.value, header.only_if_secure_request]
            for header in domain.http_headers.all()
        ],
    }


def build_record(project):
    canonical_domain = project.canonical_custom_domain
    addons = AddonsConfig.objects.filter(project=project).first()
    versions = project.versions(manager=INTERNAL).filter(active=True, privacy_level=PUBLIC)
    return {
        "slug": project.slug,
        "language": project.language,
        "versioning_scheme": project.versioning_scheme,
        "custom_prefix": project.custom_prefix,
        "custom_subproject_prefix": project.custom_subproject_prefix,
        "default_version": project.get_default_version(),
        "versions": list(versions.values_list("slug", flat=True)),
        "translations": dict(project.translations.values_list("language", "slug")),
        "subprojects": dict(project.subprojects.values_list("alias", "child__slug")),
        "is_subproject": project.is_subproject,
        "canonical_domain_uses_https": bool(
            canonical_domain and canonical_domain.https and Resolver()._use_cname(project)
        ),
        "domains": {domain.domain: build_domain(domain) for domain in project.domains.all()},
        "noindex": ProxitoMiddleware._is_search_engine_denied(project),
        "addons": bool(addons and addons.enabled),
        "fallback": get_fallback_reason(project),
    }


def save_record(project):
    """
    Build and store the record of a project.

    The row is locked first, so a change that deletes the record
    while it's being built waits and then deletes the new one.
    """
    with transaction.atomic():
        ServingRecord.objects.get_or_create(project=project)
        record = ServingRecord.objects.select_for_update().get(project=project)
        record.data = build_record(project)
        record.save()


def delete_records(project_ids):
    """Delete the records of some projects, so the next request builds them again."""
    ServingRecord.objects.filter(project__in=project_ids).delete()


def delete_family_records(project):
    """Delete the records of a project, its translations, its subprojects and their parents."""
    family = Project.objects.filter(
        Q(pk=project.pk)
        | Q(pk=project.main_language_project_id)
        | Q(main_language_project=project)
        | Q(subprojects__child=project)
        | Q(superprojects__parent=project)
    )
    delete_records(family)
