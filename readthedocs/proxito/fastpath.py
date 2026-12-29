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
Redirects, 404s, private versions and anything unusual fall back to Django.
"""

import re
import time
from html import escape

import structlog
from django.conf import settings
from django.core.cache import cache
from django.core.exceptions import DisallowedHost
from django.core.handlers.wsgi import WSGIRequest
from django.utils.encoding import iri_to_uri

from readthedocs.builds.constants import INTERNAL
from readthedocs.projects.constants import OLD_LANGUAGES_CODE_MAPPING
from readthedocs.projects.constants import PUBLIC
from readthedocs.projects.constants import SINGLE_VERSION_WITHOUT_TRANSLATIONS
from readthedocs.proxito.views.mixins import InvalidPathError
from readthedocs.proxito.views.mixins import ServeDocsMixin
from readthedocs.storage import build_media_storage


try:
    import newrelic.agent as newrelic
except ImportError:
    # It's only installed in production.
    newrelic = None

log = structlog.get_logger(__name__)

# WSGI environ keys: the cache key of the record the fast path didn't find,
# and the record ``ProxitoMiddleware`` built for it.
CACHE_KEY = "proxito.fast_path.cache_key"
RECORD = "proxito.fast_path.record"

VERSION_AND_FILE = re.compile(r"^/(?P<version>[a-z0-9A-Z][-._a-z0-9A-Z]*?)/(?P<filename>.*)\Z")
# Paths with a view of their own in ``readthedocs.proxito.urls``.
NOT_A_PAGE = re.compile(
    r"^/(_/|_proxito_404_|robots\.txt$|sitemap\.xml$|llms\.txt$|llms-full\.txt$|page/)"
)
# Empty, ``.`` and ``..`` path segments.
ODD_PATH = re.compile(r"//|/\.\.?(/|$)")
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
    What the fast path needs to find the pages of the project this request was for.

    Returns the path all its pages start with, such as ``/en/`` or ``/projects/sub/en/``,
    and the record, or ``None`` when Django has to answer every request under that path.
    Returns nothing when the request says nothing about other pages.
    """
    unresolved = request.unresolved_url
    project, version = unresolved.project, unresolved.version
    # A translation is served under the URLs of its main language project.
    scheme = (project.main_language_project or project).versioning_scheme
    single_version = scheme == SINGLE_VERSION_WITHOUT_TRANSLATIONS
    page = unresolved.filename[1:] if single_version else version.slug + unresolved.filename
    path = request.path_info
    if not path.endswith("/" + page) or version.privacy_level != PUBLIC:
        return
    prefix = path[: len(path) - len(page)]
    if (
        settings.RTD_ALLOW_ORGANIZATIONS
        or settings.ALLOW_PRIVATE_REPOS
        or request.unresolved_domain.is_from_external_domain
    ):
        return "", None
    parent = unresolved.parent_project
    if (
        parent.custom_prefix
        or parent.custom_subproject_prefix
        or project.language in OLD_LANGUAGES_CODE_MAPPING
        or project.redirects.filter(force=True, enabled=True).exists()
    ):
        return prefix, None
    versions = project.versions(manager=INTERNAL).filter(active=True, privacy_level=PUBLIC)
    versions = [version.slug] if single_version else list(versions.values_list("slug", flat=True))
    return prefix, {"slug": project.slug, "single_version": single_version, "versions": versions}


def with_headers(record, headers):
    """Add the headers of Django's response to a page that every other page gets too."""
    if record:
        headers = [(name, value) for name, value in headers if name.lower() not in PAGE_HEADERS]
        return {**record, "headers": headers}


def serve(record, request):
    """
    Return the headers of the response to a page request.

    Raises ``Fallback`` unless the request is for a file of a public version.
    """
    version, filename = record["versions"][0], request.path_info
    if not record["single_version"]:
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
            if newrelic:
                # Count these requests as one transaction, instead of one for each URL.
                newrelic.set_transaction_name("readthedocs.proxito.fastpath:FastPath")
            # nginx serves the file named in ``X-Accel-Redirect``.
            start_response("200 OK", headers)
            return []

        def cache_record(status, headers, exc_info=None):
            try:
                self.cache_record(environ, status, headers)
            except Exception:
                log.exception("Fast path could not cache a record.")
            return start_response(status, headers, exc_info)

        return self.application(environ, cache_record)

    def cache_record(self, environ, status, headers):
        """Keep what Django's response to a page says about the other pages of its project."""
        served = status.startswith("200") and "X-Accel-Redirect" in dict(headers)
        if served and environ.get(RECORD):
            prefix, record = environ[RECORD]
            # Adding a project doesn't make the records of the others live longer.
            timeout = settings.RTD_PROXITO_FAST_PATH_CACHE_TIMEOUT
            expires, records = cache.get(environ[CACHE_KEY]) or (time.time() + timeout, {})
            records[prefix] = with_headers(record, headers)
            cache.set(environ[CACHE_KEY], (expires, records), timeout=expires - time.time())

    def get_headers(self, environ):
        request = WSGIRequest(environ)
        path = request.path_info
        if (
            request.method not in ("GET", "HEAD")
            or "HTTP_X_RTD_SLUG" in environ
            or NOT_A_PAGE.match(path)
            or ODD_PATH.search(path)
        ):
            raise Fallback
        # The records of a domain, by the path the pages of each project start with.
        cache_key = f"proxito:fast-path:{request.scheme}:{request.get_host().lower()}"
        _, records = cache.get(cache_key) or (None, {})
        prefix = max((prefix for prefix in records if path.startswith(prefix)), key=len, default="")
        request.path_info = path[len(prefix) - 1 :] if prefix else path
        if prefix not in records or request.path_info.startswith("/projects/"):
            # A project that Django hasn't served a page of yet.
            environ[CACHE_KEY] = cache_key
            raise Fallback
        if not records[prefix] or NOT_A_PAGE.match(request.path_info):
            raise Fallback
        return serve(records[prefix], request)
