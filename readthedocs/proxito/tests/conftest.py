"""
Check the fast path against Django on every request the proxito tests make.

Each request made with the test client is also given to the fast path,
with the record Django would cache for its domain at that moment.
When the fast path answers instead of falling back,
its response must be the one Django gave.
"""

import pprint
from unittest import mock

import pytest
from django.conf import settings
from django.db import connection
from django.test.client import Client

from readthedocs.proxito import fastpath
from readthedocs.proxito.middleware import ProxitoMiddleware


def fast_path_response(environ, unresolved_domain):
    """The fast path's answer, without its queries showing up in ``assertNumQueries``."""
    logged = len(connection.queries_log)
    try:
        noindex = ProxitoMiddleware(lambda request: None)._is_search_engine_denied(
            unresolved_domain.project
        )
        record = fastpath.build_record(unresolved_domain, noindex=noindex)
        with mock.patch.object(fastpath.cache, "get", return_value=record):
            return fastpath.FastPath(application=None).get_response(environ)
    except fastpath.Fallback:
        return None
    finally:
        while len(connection.queries_log) > logged:
            connection.queries_log.pop()


@pytest.fixture(autouse=True)
def check_fast_path(monkeypatch):
    django_request = Client.request

    def request(self, **request):
        environ = self._base_environ(**request)
        response = django_request(self, **request)
        unresolved_domain = getattr(response.wsgi_request, "unresolved_domain", None)
        if settings.PYTHON_MEDIA or not unresolved_domain:
            return response
        fast = fast_path_response(environ, unresolved_domain)
        if fast is not None:
            assert fast.status_code == response.status_code
            assert fast.content == response.content
            # nginx doesn't pass these on from a response with ``X-Accel-Redirect``.
            ignored = {"Vary", "Content-Language"}
            differences = {
                name: (fast.get(name), response.get(name))
                for name in {*fast.headers, *response.headers} - ignored
                if fast.get(name) != response.get(name)
            }
            assert not differences, pprint.pformat(differences)
        return response

    monkeypatch.setattr(Client, "request", request)
