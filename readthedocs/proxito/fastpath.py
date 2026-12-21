"""
Answer page requests before they reach Django.

Most requests to El Proxito are for a page of a public version,
and the answer is an ``X-Accel-Redirect`` to its path in storage plus a few headers.
``FastPath`` wraps the WSGI application and gives that answer from a cached record
of what the domain serves, without the middleware, the URL resolver or the ORM.

It answers only when it is sure of the response.
Redirects, 404s, translations, subprojects, private versions and anything unusual
fall back to Django, which answers the request as it always has
and caches the record for the next ones (``ProxitoMiddleware.cache_fast_path_record``).
"""

import re
from html import escape
from types import SimpleNamespace

import structlog
from django.conf import settings
from django.core.cache import cache
from django.middleware.security import SecurityMiddleware
from django.utils.encoding import iri_to_uri

from readthedocs.builds.constants import INTERNAL
from readthedocs.projects.constants import MULTIPLE_VERSIONS_WITH_TRANSLATIONS
from readthedocs.projects.constants import OLD_LANGUAGES_CODE_MAPPING
from readthedocs.projects.constants import PUBLIC
from readthedocs.projects.constants import SINGLE_VERSION_WITHOUT_TRANSLATIONS
from readthedocs.projects.models import AddonsConfig
from readthedocs.proxito.views.mixins import InvalidPathError
from readthedocs.proxito.views.mixins import ServeDocsMixin
from readthedocs.storage import build_media_storage


log = structlog.get_logger(__name__)

# The WSGI environ key that asks Django to cache the record of the request's domain.
CACHE_KEY = "proxito.fast_path.cache_key"
HOST = re.compile(r"^[a-z0-9.-]+(:\d+)?$", re.IGNORECASE)
VERSION_AND_FILE = re.compile(r"^/(?P<version>[a-z0-9A-Z][-._a-z0-9A-Z]*?)/(?P<filename>.*)\Z")
# Paths with a view of their own in ``readthedocs.proxito.urls``, and subprojects.
NOT_A_PAGE = re.compile(
    r"^/(_/|_proxito_404_|robots\.txt$|sitemap\.xml$|llms\.txt$|llms-full\.txt$|page/|projects/)"
)

file_server = ServeDocsMixin()
security_headers = SecurityMiddleware(lambda request: None)


class Fallback(Exception):
    """Django has to answer this request."""


def build_record(unresolved_domain, noindex):
    """
    What the fast path needs to serve the pages of a domain.

    ``None`` when Django has to answer every request to it.
    """
    project = unresolved_domain.project
    domain = unresolved_domain.domain
    canonical_domain = project.canonical_custom_domain
    if (
        settings.RTD_ALLOW_ORGANIZATIONS
        or settings.ALLOW_PRIVATE_REPOS
        or unresolved_domain.is_from_external_domain
        or project.is_subproject
        or project.custom_prefix
        or project.custom_subproject_prefix
        or project.language in OLD_LANGUAGES_CODE_MAPPING
        or project.redirects.filter(force=True, enabled=True).exists()
        or (not domain and canonical_domain and canonical_domain.https)
        or file_server._spam_response(request=None, project=project)
    ):
        return None

    hsts = "max-age=31536000; includeSubDomains; preload"
    if domain:
        hsts = f"max-age={domain.hsts_max_age}" if domain.hsts_max_age else ""
        if hsts and domain.hsts_include_subdomains:
            hsts += "; includeSubDomains"
        if hsts and domain.hsts_preload:
            hsts += "; preload"
    addons = AddonsConfig.objects.filter(project=project).first()
    versions = project.versions(manager=INTERNAL).filter(active=True, privacy_level=PUBLIC)
    return {
        "slug": project.slug,
        "language": project.language,
        "versioning_scheme": project.versioning_scheme,
        "default_version": project.get_default_version(),
        "versions": list(versions.values_list("slug", flat=True)),
        "https": domain.https if domain else settings.PUBLIC_DOMAIN_USES_HTTPS,
        "hsts": hsts if domain or settings.PUBLIC_DOMAIN_USES_HTTPS else "",
        "headers": [
            (header.name, header.value, header.only_if_secure_request)
            for header in (domain.http_headers.all() if domain else [])
        ],
        "source": unresolved_domain.source.name,
        "noindex": noindex,
        "addons": bool(addons and addons.enabled),
    }


def serve(record, method, host, path, secure):
    """
    Return the response to a page request.

    Follows ``ProxitoMiddleware`` and ``ServeDocs``,
    and raises ``Fallback`` wherever they would do anything
    other than serve a file of the domain's own project.
    """
    if record["https"] and not secure:
        raise Fallback
    version, filename = record["default_version"], path
    if record["versioning_scheme"] == MULTIPLE_VERSIONS_WITH_TRANSLATIONS:
        language, _, path = path[1:].partition("/")
        if language != record["language"]:
            raise Fallback
        path = "/" + path
    if record["versioning_scheme"] != SINGLE_VERSION_WITHOUT_TRANSLATIONS:
        match = VERSION_AND_FILE.match(path)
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
            request=SimpleNamespace(method=method),
            storage_path=storage_path,
            storage_backend=build_media_storage,
        )
    except ValueError, InvalidPathError:
        raise Fallback
    response = file_server._serve_file_from_nginx(
        storage_url, root_path=build_media_storage.internal_redirect_root_path
    )
    headers = {
        "Content-Length": len(response.content),
        "CDN-Cache-Control": "public",
        "Cache-Tag": f"{slug},{slug}:{version}",
        "X-RTD-Domain": host,
        "X-RTD-Project": slug,
        "X-RTD-Version": version,
        "X-RTD-Path": response.proxito_path,
        "X-RTD-Project-Method": record["source"],
        "X-RTD-Version-Method": "path",
        "X-RTD-Resolver-Filename": escape(iri_to_uri(filename)),
        "Access-Control-Allow-Origin": "*",
        "Access-Control-Allow-Methods": "HEAD, OPTIONS, GET",
    }
    if record["noindex"]:
        headers["X-Robots-Tag"] = "noindex"
    if record["addons"]:
        headers["X-RTD-Force-Addons"] = "true"
    if secure and record["hsts"]:
        headers["Strict-Transport-Security"] = record["hsts"]
    for name, value, only_if_secure_request in record["headers"]:
        if secure or not only_if_secure_request:
            headers[name] = value
    for name, value in headers.items():
        response[name] = value
    security_headers.process_response(SimpleNamespace(is_secure=lambda: secure), response)
    return response


class FastPath:
    """WSGI middleware that answers page requests and passes the rest to Django."""

    def __init__(self, application):
        self.application = application

    def __call__(self, environ, start_response):
        try:
            response = self.get_response(environ)
        except Fallback:
            return self.application(environ, start_response)
        except Exception:
            log.exception("Fast path failed, falling back to Django.")
            return self.application(environ, start_response)
        start_response(f"{response.status_code} {response.reason_phrase}", list(response.items()))
        return [response.content]

    def get_response(self, environ):
        # Same host, path and scheme as Django's ``HttpRequest`` gives the views.
        method = environ["REQUEST_METHOD"]
        host = environ.get("HTTP_HOST", "")
        if settings.USE_X_FORWARDED_HOST and "HTTP_X_FORWARDED_HOST" in environ:
            host = environ["HTTP_X_FORWARDED_HOST"]
        if method not in ("GET", "HEAD") or "HTTP_X_RTD_SLUG" in environ or not HOST.match(host):
            raise Fallback
        try:
            path = environ.get("PATH_INFO", "/").encode("iso-8859-1").decode()
        except UnicodeDecodeError:
            raise Fallback
        if NOT_A_PAGE.match(path) or "//" in path:
            raise Fallback
        secure = environ["wsgi.url_scheme"] == "https"
        if settings.SECURE_PROXY_SSL_HEADER:
            header, secure_value = settings.SECURE_PROXY_SSL_HEADER
            if header in environ:
                secure = environ[header].split(",")[0].strip() == secure_value

        cache_key = f"proxito:fast-path:{host.lower()}"
        record = cache.get(cache_key, False)
        if record is False:
            environ[CACHE_KEY] = cache_key
        if not record:
            raise Fallback
        return serve(record, method, host, path, secure)
