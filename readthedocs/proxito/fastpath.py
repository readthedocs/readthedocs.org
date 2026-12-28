"""
Answer page requests before they reach Django.

Most requests to El Proxito are for a page of a public version,
and the answer is an ``X-Accel-Redirect`` to its path in storage plus a few headers.
``FastPath`` wraps the WSGI application and gives that answer from a cached record
of what the domain serves, without the middleware, the URL resolver or the ORM.

The record is taken from Django's own response to a page of the domain:
what ``ProxitoMiddleware`` says the project serves (``build_record``),
and the response headers that are the same for every page.

It answers only when it is sure of the response.
Redirects, 404s, translations, subprojects, private versions and anything unusual
fall back to Django.
"""

import re
from html import escape

import structlog
from django.conf import settings
from django.core.cache import cache
from django.core.exceptions import DisallowedHost
from django.core.handlers.wsgi import WSGIRequest
from django.utils.encoding import iri_to_uri

from readthedocs.builds.constants import INTERNAL
from readthedocs.projects.constants import MULTIPLE_VERSIONS_WITH_TRANSLATIONS
from readthedocs.projects.constants import OLD_LANGUAGES_CODE_MAPPING
from readthedocs.projects.constants import PUBLIC
from readthedocs.projects.constants import SINGLE_VERSION_WITHOUT_TRANSLATIONS
from readthedocs.proxito.views.mixins import InvalidPathError
from readthedocs.proxito.views.mixins import ServeDocsMixin
from readthedocs.storage import build_media_storage


log = structlog.get_logger(__name__)

# WSGI environ keys: the cache key of the record the fast path didn't find,
# and the record ``ProxitoMiddleware`` built for it.
CACHE_KEY = "proxito.fast_path.cache_key"
RECORD = "proxito.fast_path.record"

VERSION_AND_FILE = re.compile(r"^/(?P<version>[a-z0-9A-Z][-._a-z0-9A-Z]*?)/(?P<filename>.*)\Z")
# Paths with a view of their own in ``readthedocs.proxito.urls``, and subprojects.
NOT_A_PAGE = re.compile(
    r"^/(_/|_proxito_404_|robots\.txt$|sitemap\.xml$|llms\.txt$|llms-full\.txt$|page/|projects/)"
)
# Response headers that depend on the page. The rest are the same for every page of a domain.
PAGE_HEADERS = {
    "cache-tag",
    "content-encoding",
    "content-length",
    "content-type",
    "set-cookie",
    "x-accel-redirect",
    "x-rtd-path",
    "x-rtd-resolver-filename",
    "x-rtd-version",
}

file_server = ServeDocsMixin()


class Fallback(Exception):
    """Django has to answer this request."""


def build_record(request):
    """
    What the fast path needs to find the pages of the domain of this request.

    ``None`` when Django has to answer every request to the domain.
    """
    unresolved_domain = request.unresolved_domain
    project = unresolved_domain.project
    versions = project.versions(manager=INTERNAL).filter(active=True, privacy_level=PUBLIC)
    versions = list(versions.values_list("slug", flat=True))
    if (
        settings.RTD_ALLOW_ORGANIZATIONS
        or settings.ALLOW_PRIVATE_REPOS
        or unresolved_domain.is_from_external_domain
        or request.path_version_slug not in versions
        or project.custom_prefix
        or project.custom_subproject_prefix
        or project.language in OLD_LANGUAGES_CODE_MAPPING
        or project.redirects.filter(force=True, enabled=True).exists()
    ):
        return None
    return {
        "slug": project.slug,
        "language": project.language,
        "versioning_scheme": project.versioning_scheme,
        "default_version": project.get_default_version(),
        "versions": versions,
    }


def with_headers(record, headers):
    """Add the headers of Django's response to a page that every other page gets too."""
    if record:
        headers = [(name, value) for name, value in headers if name.lower() not in PAGE_HEADERS]
        return {**record, "headers": headers}


def serve(record, request):
    """
    Return the headers of the response to a page request.

    Raises ``Fallback`` unless the request is for a file of a public version
    of the domain's own project.
    """
    version, filename = record["default_version"], request.path_info
    if record["versioning_scheme"] == MULTIPLE_VERSIONS_WITH_TRANSLATIONS:
        language, _, filename = filename[1:].partition("/")
        if language != record["language"]:
            raise Fallback
        filename = "/" + filename
    if record["versioning_scheme"] != SINGLE_VERSION_WITHOUT_TRANSLATIONS:
        match = VERSION_AND_FILE.match(filename)
        if not match:
            raise Fallback
        version, filename = match["version"], "/" + match["filename"]
    if version not in record["versions"]:
        raise Fallback

    slug = record["slug"]
    try:
        storage_path = build_media_storage.join(
            f"html/{slug}/{version}",
            (filename + "index.html" if filename.endswith("/") else filename).lstrip("/"),
        )
        storage_url = file_server._get_storage_url(
            request=request,
            storage_path=storage_path,
            storage_backend=build_media_storage,
        )
    except ValueError, InvalidPathError:
        raise Fallback
    response = file_server._serve_file_from_nginx(
        storage_url, root_path=build_media_storage.internal_redirect_root_path
    )
    return [
        *record["headers"],
        *response.items(),
        ("Cache-Tag", f"{slug},{slug}:{version}"),
        ("X-RTD-Version", version),
        ("X-RTD-Path", response.proxito_path),
        ("X-RTD-Resolver-Filename", escape(iri_to_uri(filename))),
    ]


class FastPath:
    """WSGI middleware that answers page requests and passes the rest to Django."""

    def __init__(self, application):
        self.application = application

    def __call__(self, environ, start_response):
        try:
            headers = self.get_headers(environ)
        except Fallback, DisallowedHost:
            pass
        except Exception:
            log.exception("Fast path failed, falling back to Django.")
        else:
            # nginx serves the file named in ``X-Accel-Redirect``.
            start_response("200 OK", headers)
            return []

        def cache_record(status, headers, exc_info=None):
            if (
                RECORD in environ
                and status.startswith("200")
                and "X-Accel-Redirect" in dict(headers)
            ):
                cache.set(
                    environ[CACHE_KEY],
                    with_headers(environ[RECORD], headers),
                    timeout=settings.RTD_PROXITO_FAST_PATH_CACHE_TIMEOUT,
                )
            return start_response(status, headers, exc_info)

        return self.application(environ, cache_record)

    def get_headers(self, environ):
        request = WSGIRequest(environ)
        path = request.path_info
        if (
            request.method not in ("GET", "HEAD")
            or "HTTP_X_RTD_SLUG" in environ
            or NOT_A_PAGE.match(path)
            or "//" in path
        ):
            raise Fallback
        cache_key = f"proxito:fast-path:{request.scheme}:{request.get_host().lower()}"
        record = cache.get(cache_key, False)
        if record is False:
            environ[CACHE_KEY] = cache_key
        if not record:
            raise Fallback
        return serve(record, request)
