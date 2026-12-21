"""
Check the fast path against Django on every request the proxito tests make.

Each request made with the test client is also given to the fast path,
with records built from the database as it is at that moment.
When the fast path answers instead of falling back,
its response must be the one Django gave.
"""

import json
import pprint
from collections import Counter

import pytest
from django.conf import settings
from django.db import connection
from django.test.client import Client

from readthedocs.projects.models import Domain
from readthedocs.projects.models import Project
from readthedocs.proxito.fastpath import Fallback
from readthedocs.proxito.fastpath import FastPath
from readthedocs.proxito.records import build_record


outcomes = Counter()


class FreshRecords:
    def by_slug(self, slug):
        project = Project.objects.filter(slug=slug).first()
        return json.loads(json.dumps(build_record(project))) if project else None

    def by_domain(self, domain):
        domain = Domain.objects.filter(domain=domain).first()
        return self.by_slug(domain.project.slug) if domain else None


def fast_path_response(environ):
    """The fast path's answer, without its queries showing up in ``assertNumQueries``."""
    logged = len(connection.queries_log)
    try:
        return FastPath(application=None, records=FreshRecords()).get_response(environ)
    except Fallback as fallback:
        outcomes[str(fallback)] += 1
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
        if settings.PYTHON_MEDIA or not settings.ROOT_URLCONF.startswith("readthedocs.proxito"):
            return response
        fast = fast_path_response(environ)
        if fast is not None:
            outcomes["answered"] += 1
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


def pytest_terminal_summary(terminalreporter):
    if outcomes:
        terminalreporter.write_line(f"Fast path: {dict(outcomes.most_common())}")
