"""
Check the fast path against Django on every request the proxito tests make.

Each request made with the test client is also given to the fast path,
with the record Django would cache for its domain at that moment.
When the fast path answers instead of falling back,
its headers must be the ones Django sent.
"""

import pprint
from unittest import mock

import pytest
from django.conf import settings
from django.db import connection
from django.test.client import Client

from readthedocs.proxito import fastpath


def fast_path_headers(environ, response):
    """The fast path's answer, without its queries showing up in ``assertNumQueries``."""
    request = response.wsgi_request
    if not getattr(request, "unresolved_url", None):
        return None
    logged = len(connection.queries_log)
    try:
        prefix, record = fastpath.build_record(request) or ("", None)
        records = {prefix: fastpath.with_headers(record, response.items())}
        with mock.patch.object(fastpath.cache, "get", return_value=(None, records)):
            return fastpath.FastPath(application=None).get_headers(environ)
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
        fast = None if settings.PYTHON_MEDIA else fast_path_headers(environ, response)
        if fast is not None:
            assert response.status_code == 200
            fast = {name.lower(): value for name, value in fast}
            django = {name.lower(): value for name, value in response.items()}
            # nginx doesn't use the length of a response with ``X-Accel-Redirect``.
            django.pop("content-length", None)
            differences = {
                name: (fast.get(name), django.get(name))
                for name in {*fast, *django}
                if fast.get(name) != django.get(name)
            }
            assert not differences, pprint.pformat(differences)
        return response

    monkeypatch.setattr(Client, "request", request)
