"""
Answer page requests before they reach Django.

Most requests to El Proxito are for a page of a public version,
and the answer is an ``X-Accel-Redirect`` to its path in storage plus a few headers.
``FastPath`` wraps the WSGI application and gives that answer
from one serving record per project (see ``readthedocs.proxito.records``),
without the middleware, the URL resolver or the ORM.

It answers only when it is sure of the response.
Redirects, 404s, private versions, pull request builds and anything unusual
raise ``Fallback``, and Django answers the request as it always has.
"""

import json
import re
from datetime import timedelta
from html import escape
from types import SimpleNamespace

import structlog
from django.conf import settings
from django.db import close_old_connections
from django.db import connection
from django.middleware.security import SecurityMiddleware
from django.utils import timezone
from django.utils.encoding import iri_to_uri

from readthedocs.projects.constants import LANGUAGE_CODES
from readthedocs.projects.constants import MULTIPLE_VERSIONS_WITH_TRANSLATIONS
from readthedocs.projects.constants import MULTIPLE_VERSIONS_WITHOUT_TRANSLATIONS
from readthedocs.projects.constants import OLD_LANGUAGES_CODE_MAPPING
from readthedocs.projects.constants import SINGLE_VERSION_WITHOUT_TRANSLATIONS
from readthedocs.proxito.middleware import MISSING_RECORD
from readthedocs.proxito.views.mixins import InvalidPathError
from readthedocs.proxito.views.mixins import ServeDocsMixin
from readthedocs.storage import build_media_storage


log = structlog.get_logger(__name__)

VERSION = r"(?P<version>(?:[a-z0-9A-Z][-._a-z0-9A-Z]*?))"
LANGUAGES = "|".join(
    re.escape(code) for code in [*LANGUAGE_CODES, *OLD_LANGUAGES_CODE_MAPPING.values(), "zh"]
)
WITH_TRANSLATIONS = re.compile(
    rf"^/(?P<language>{LANGUAGES})(/({VERSION}(/(?P<filename>.*))?)?)?\Z"
)
WITHOUT_TRANSLATIONS = re.compile(rf"^/{VERSION}(/(?P<filename>.*))?\Z")
# Paths with a view of their own in ``readthedocs.proxito.urls``.
OTHER_VIEWS = re.compile(
    r"^/(_/|_proxito_404_|robots\.txt$|sitemap\.xml$|llms\.txt$|llms-full\.txt$"
    r"|(projects/[\w-]+(/[\w-]+)*/)?page/)"
)


HOST = re.compile(r"^[a-z0-9.-]+(:\d+)?$", re.IGNORECASE)
file_server = ServeDocsMixin()
security_headers = SecurityMiddleware(lambda request: None)


class Fallback(Exception):
    """Django has to answer this request."""

    def __init__(self, reason, missing_record=None):
        super().__init__(reason)
        self.missing_record = missing_record


class Records:
    """Serving records read from the database, without the ORM."""

    BY_SLUG = """
        SELECT record.data
        FROM projects_servingrecord record
        JOIN projects_project project ON project.id = record.project_id
        WHERE project.slug = %s AND record.modified > %s
    """
    BY_DOMAIN = """
        SELECT record.data
        FROM projects_servingrecord record
        JOIN projects_domain domain ON domain.project_id = record.project_id
        WHERE domain.domain = %s AND record.modified > %s
    """

    def _get(self, query, key):
        oldest = timezone.now() - timedelta(seconds=settings.RTD_PROXITO_FAST_PATH_MAX_AGE)
        with connection.cursor() as cursor:
            cursor.execute(query, [key, oldest])
            row = cursor.fetchone()
        return json.loads(row[0]) if row else None

    def by_slug(self, slug):
        return self._get(self.BY_SLUG, slug)

    def by_domain(self, domain):
        return self._get(self.BY_DOMAIN, domain)


def normalize_filename(filename):
    if not filename:
        return "/"
    return filename if filename.startswith("/") else "/" + filename


def get_record(records, slug):
    record = records.by_slug(slug)
    if record is None:
        raise Fallback("no record", missing_record=slug)
    if record["fallback"]:
        raise Fallback(record["fallback"])
    return record


def strip_custom_prefix(project, path):
    prefix = project["custom_prefix"]
    if not prefix:
        return path
    if not path.startswith(prefix):
        return None
    return path[len(prefix) :]


def match_with_translations(records, parent, path):
    path = strip_custom_prefix(parent, path)
    match = path is not None and WITH_TRANSLATIONS.match(normalize_filename(path))
    if not match:
        return None
    language = match["language"].lower().replace("_", "-")
    project = parent
    if parent["language"] != language:
        slug = parent["translations"].get(language)
        if not slug:
            raise Fallback("translation not found")
        project = get_record(records, slug)
    return project, match["version"], normalize_filename(match["filename"])


def match_without_translations(parent, path):
    path = strip_custom_prefix(parent, path)
    match = path is not None and WITHOUT_TRANSLATIONS.match(normalize_filename(path))
    if not match:
        return None
    return parent, match["version"], normalize_filename(match["filename"])


def match_subproject(records, parent, path):
    prefix = parent["custom_subproject_prefix"] or "/projects/"
    if not path.startswith(prefix):
        return None
    path = normalize_filename(path[len(prefix) :])
    alias = path.strip("/")
    # Aliases can hold slashes, so try the longest candidate first.
    while alias and alias not in parent["subprojects"]:
        alias = alias.rpartition("/")[0]
    if not alias:
        return None
    child = get_record(records, parent["subprojects"][alias])
    filename = normalize_filename(path.removeprefix(normalize_filename(alias)))
    return match_path(records, child, filename, check_subprojects=False)


def match_single_version(parent, path):
    path = strip_custom_prefix(parent, path)
    if path is None:
        return None
    return parent, parent["default_version"], normalize_filename(path)


def match_path(records, parent, path, check_subprojects=True):
    """
    Find the project, version and file a path points to.

    Follows the order of ``Unresolver._unresolve_path_with_parent_project``.
    """
    versioning = parent["versioning_scheme"]
    matched = None
    if versioning == MULTIPLE_VERSIONS_WITH_TRANSLATIONS:
        matched = match_with_translations(records, parent, path)
    if not matched and check_subprojects:
        matched = match_subproject(records, parent, path)
    if not matched and versioning == MULTIPLE_VERSIONS_WITHOUT_TRANSLATIONS:
        matched = match_without_translations(parent, path)
    if not matched and versioning == SINGLE_VERSION_WITHOUT_TRANSLATIONS:
        matched = match_single_version(parent, path)
    if not matched:
        raise Fallback("path matches no version")
    return matched


def get_domain_project(records, host):
    """The record of the project that owns the host, and whether the host is a custom domain."""
    public_domain = settings.PUBLIC_DOMAIN.lower().partition(":")[0]
    external_domain = settings.RTD_EXTERNAL_VERSION_DOMAIN.lower().partition(":")[0]
    subdomain, _, root_domain = host.partition(".")
    if root_domain == public_domain:
        return get_record(records, subdomain), False
    if public_domain in host or external_domain in host:
        raise Fallback("not a documentation domain")
    record = records.by_domain(host)
    if record is None:
        raise Fallback("no record", missing_record=True)
    if record["fallback"]:
        raise Fallback(record["fallback"])
    return record, True


def serve(records, method, host, path, secure):
    """
    Return the response to a page request.

    Follows ``ProxitoMiddleware`` and ``ServeDocs``,
    and raises ``Fallback`` wherever they would do anything
    other than serve a file of a public version.
    """
    if OTHER_VIEWS.match(path) or "//" in path:
        raise Fallback("not a page")

    hostname = host.lower().partition(":")[0]
    domain_project, is_custom_domain = get_domain_project(records, hostname)
    domain = domain_project["domains"][hostname] if is_custom_domain else None
    https = domain["https"] if domain else settings.PUBLIC_DOMAIN_USES_HTTPS
    if https and not secure:
        raise Fallback("redirect to HTTPS")
    if domain_project["is_subproject"]:
        raise Fallback("redirect to the main project")
    if not is_custom_domain and domain_project["canonical_domain_uses_https"]:
        raise Fallback("redirect to the canonical domain")

    project, version, filename = match_path(records, domain_project, normalize_filename(path))
    if version not in project["versions"]:
        raise Fallback("no public active version")
    if filename == "/" and not path.endswith("/"):
        raise Fallback("redirect to add a slash")
    try:
        storage_path = build_media_storage.join(
            f"html/{project['slug']}/{version}",
            (filename + "index.html" if filename.endswith("/") else filename).lstrip("/"),
        )
        storage_url = file_server._get_storage_url(
            request=SimpleNamespace(method=method),
            storage_path=storage_path,
            storage_backend=build_media_storage,
        )
    except (ValueError, InvalidPathError):
        raise Fallback("invalid path")
    response = file_server._serve_file_from_nginx(
        storage_url, root_path=build_media_storage.internal_redirect_root_path
    )

    slug = project["slug"]
    headers = {
        "Content-Length": len(response.content),
        "CDN-Cache-Control": "public",
        "Cache-Tag": f"{slug},{slug}:{version}",
        "X-RTD-Domain": host,
        "X-RTD-Project": slug,
        "X-RTD-Version": version,
        "X-RTD-Path": response.proxito_path,
        "X-RTD-Project-Method": "custom_domain" if is_custom_domain else "public_domain",
        "X-RTD-Version-Method": "path",
        "X-RTD-Resolver-Filename": escape(iri_to_uri(filename)),
        "Access-Control-Allow-Origin": "*",
        "Access-Control-Allow-Methods": "HEAD, OPTIONS, GET",
    }
    if domain_project["noindex"]:
        headers["X-Robots-Tag"] = "noindex"
    if project["addons"]:
        headers["X-RTD-Force-Addons"] = "true"
    if secure:
        if domain and domain["hsts"]:
            headers["Strict-Transport-Security"] = domain["hsts"]
        elif not domain and settings.PUBLIC_DOMAIN_USES_HTTPS:
            headers["Strict-Transport-Security"] = "max-age=31536000; includeSubDomains; preload"
    if domain:
        for name, value, only_if_secure_request in domain["headers"]:
            if secure or not only_if_secure_request:
                headers[name] = value
    for name, value in headers.items():
        response[name] = value
    security_headers.process_response(SimpleNamespace(is_secure=lambda: secure), response)
    return response


class FastPath:
    """WSGI middleware that answers page requests and passes the rest to Django."""

    def __init__(self, application, records=None):
        self.application = application
        self.records = records or Records()

    def __call__(self, environ, start_response):
        try:
            response = self.get_response(environ)
        except Fallback as fallback:
            if fallback.missing_record:
                environ[MISSING_RECORD] = fallback.missing_record
            return self.application(environ, start_response)
        except Exception:
            log.exception("Fast path failed, falling back to Django.")
            return self.application(environ, start_response)
        start_response(f"{response.status_code} {response.reason_phrase}", list(response.items()))
        return [response.content]

    def get_response(self, environ):
        method = environ["REQUEST_METHOD"]
        if method not in ("GET", "HEAD") or environ.get("HTTP_X_RTD_SLUG"):
            raise Fallback("not a plain page request")
        # Same host, path and scheme as Django's ``HttpRequest`` gives the views.
        host = environ.get("HTTP_HOST", "")
        if settings.USE_X_FORWARDED_HOST and "HTTP_X_FORWARDED_HOST" in environ:
            host = environ["HTTP_X_FORWARDED_HOST"]
        if not HOST.match(host):
            raise Fallback("host")
        try:
            path = environ.get("PATH_INFO", "/").encode("iso-8859-1").decode()
        except UnicodeDecodeError:
            raise Fallback("path encoding")
        secure = environ["wsgi.url_scheme"] == "https"
        if settings.SECURE_PROXY_SSL_HEADER:
            header, secure_value = settings.SECURE_PROXY_SSL_HEADER
            if header in environ:
                secure = environ[header].split(",")[0].strip() == secure_value
        close_old_connections()
        return serve(self.records, method, host, path, secure)
