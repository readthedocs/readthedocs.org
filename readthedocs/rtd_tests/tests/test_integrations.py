import base64
import io

import django_dynamic_fixture as fixture
from django.contrib.auth.models import User
from django.test import TestCase
from rest_framework.test import APIClient

from readthedocs.api.v2.views.integrations import GITHUB_SIGNATURE_HEADER
from readthedocs.integrations.admin import pretty_json_field
from readthedocs.integrations.models import GitHubWebhook, HttpExchange, Integration
from readthedocs.projects.models import Project
from readthedocs.rtd_tests.tests.test_api import get_signature


class HttpExchangeTests(TestCase):

    """
    Test HttpExchange model by using existing views.

    This doesn't mock out a req/resp cycle, as manually creating these outside
    views misses a number of attributes on the request object.
    """

    def test_exchange_json_request_body(self):
        client = APIClient()
        client.login(username="super", password="test")
        project = fixture.get(Project, main_language_project=None)
        integration = fixture.get(
            Integration,
            project=project,
            integration_type=Integration.GITHUB_WEBHOOK,
            provider_data="",
        )
        payload = {"ref": "refs/heads/exchange_json"}
        signature = get_signature(integration, payload)
        resp = client.post(
            "/api/v2/webhook/github/{}/".format(project.slug),
            payload,
            format="json",
            headers={
                GITHUB_SIGNATURE_HEADER: signature,
            },
        )
        exchange = HttpExchange.objects.get(integrations=integration)
        self.assertEqual(
            exchange.request_body,
            '{"ref": "refs/heads/exchange_json"}',
        )
        self.assertEqual(
            exchange.request_headers,
            {
                "Content-Type": "application/json",
                "X-Hub-Signature-256": signature,
            },
        )
        self.assertEqual(
            exchange.response_body,
            (
                '{{"build_triggered": false, "project": "{0}", "versions": []}}'.format(
                    project.slug
                )
            ),
        )
        self.assertEqual(
            exchange.response_headers,
            {
                "Allow": "POST, OPTIONS",
                "Content-Type": "text/html; charset=utf-8",
            },
        )

    def test_exchange_form_request_body(self):
        client = APIClient()
        client.login(username="super", password="test")
        project = fixture.get(Project, main_language_project=None)
        integration = fixture.get(
            Integration,
            project=project,
            integration_type=Integration.GITHUB_WEBHOOK,
            provider_data="",
            secret=None,
        )
        payload = "payload=%7B%22ref%22:%20%22refs/heads/exchange_form%22%7D"
        signature = get_signature(integration, payload)
        resp = client.post(
            "/api/v2/webhook/github/{}/".format(project.slug),
            payload,
            content_type="application/x-www-form-urlencoded",
            headers={
                GITHUB_SIGNATURE_HEADER: signature,
            },
        )
        exchange = HttpExchange.objects.get(integrations=integration)
        self.assertEqual(
            exchange.request_body,
            '{"ref": "refs/heads/exchange_form"}',
        )
        self.assertEqual(
            exchange.request_headers,
            {
                "Content-Type": "application/x-www-form-urlencoded",
                "X-Hub-Signature-256": signature,
            },
        )
        self.assertEqual(
            exchange.response_body,
            (
                '{{"build_triggered": false, "project": "{0}", "versions": []}}'.format(
                    project.slug
                )
            ),
        )
        self.assertEqual(
            exchange.response_headers,
            {
                "Allow": "POST, OPTIONS",
                "Content-Type": "text/html; charset=utf-8",
            },
        )

    def test_multipart_request_rejected_without_storing_exchange(self):
        # A multipart body (with a file part) is the shape that used to be stored
        # as ``str(QueryDict)`` and rendered unescaped. The webhook views only
        # accept JSON/form, so it's now refused with 415 before a project is
        # resolved, and no exchange is recorded, on every provider endpoint.
        providers = [
            ("github", Integration.GITHUB_WEBHOOK),
            ("gitlab", Integration.GITLAB_WEBHOOK),
            ("bitbucket", Integration.BITBUCKET_WEBHOOK),
        ]
        for url_name, integration_type in providers:
            project = fixture.get(Project, main_language_project=None)
            integration = fixture.get(
                Integration,
                project=project,
                integration_type=integration_type,
                provider_data="",
            )
            resp = APIClient().post(
                "/api/v2/webhook/{}/{}/".format(url_name, project.slug),
                {"payload": "{}", "f": io.BytesIO(b"-")},
                format="multipart",
            )
            assert resp.status_code == 415, (url_name, resp.status_code)
            assert HttpExchange.objects.filter(integrations=integration).count() == 0

    def test_extraneous_exchanges_deleted_in_correct_order(self):
        client = APIClient()
        client.login(username="super", password="test")
        project = fixture.get(Project, main_language_project=None)
        integration = fixture.get(
            Integration,
            project=project,
            integration_type=Integration.GITHUB_WEBHOOK,
            provider_data="",
        )

        self.assertEqual(
            HttpExchange.objects.filter(integrations=integration).count(),
            0,
        )

        for _ in range(10):
            resp = client.post(
                "/api/v2/webhook/github/{}/".format(project.slug),
                {"ref": "deleted"},
                format="json",
            )
        for _ in range(10):
            resp = client.post(
                "/api/v2/webhook/github/{}/".format(project.slug),
                {"ref": "preserved"},
                format="json",
            )

        self.assertEqual(
            HttpExchange.objects.filter(integrations=integration).count(),
            10,
        )
        self.assertEqual(
            HttpExchange.objects.filter(
                integrations=integration,
                request_body='{"ref": "preserved"}',
            ).count(),
            10,
        )

    def test_request_headers_are_removed(self):
        client = APIClient()
        client.login(username="super", password="test")
        project = fixture.get(Project, main_language_project=None)
        integration = fixture.get(
            Integration,
            project=project,
            integration_type=Integration.GITHUB_WEBHOOK,
            provider_data="",
        )
        resp = client.post(
            "/api/v2/webhook/github/{}/".format(project.slug),
            {"ref": "exchange_json"},
            format="json",
            HTTP_X_FORWARDED_FOR="1.2.3.4",
            HTTP_X_REAL_IP="5.6.7.8",
            HTTP_X_FOO="bar",
            HTTP_PROXY_AUTHORIZATION="Basic c3VwZXI6dGVzdA==",
            HTTP_COOKIE="sessionid=secret",
        )
        exchange = HttpExchange.objects.get(integrations=integration)
        self.assertEqual(
            exchange.request_headers,
            {
                "Content-Type": "application/json",
                "X-Foo": "bar",
            },
        )

    def test_credentials_are_removed_from_request_headers(self):
        """The caller's basic auth credentials are not stored with the exchange."""
        user = fixture.get(User, username="maintainer")
        user.set_password("password")
        user.save()
        project = fixture.get(Project, main_language_project=None, users=[user])
        integration = Integration.objects.create(
            project=project,
            integration_type=Integration.API_WEBHOOK,
        )
        client = APIClient()
        credentials = base64.b64encode(b"maintainer:password").decode()
        resp = client.post(
            "/api/v2/webhook/{}/{}/".format(project.slug, integration.pk),
            {"branches": "nonexistent"},
            HTTP_AUTHORIZATION="Basic {}".format(credentials),
        )
        assert resp.status_code == 200
        exchange = HttpExchange.objects.get(integrations=integration)
        assert "Authorization" not in exchange.request_headers
        assert "Cookie" not in exchange.request_headers


class HttpExchangeFormattingTests(TestCase):

    """Stored exchange bodies must be escaped when rendered (CWE-79)."""

    def test_formatted_json_escapes_non_json_body(self):
        # A body that isn't JSON must come back HTML-escaped, not raw.
        exchange = HttpExchange(request_body="<script>alert(1)</script>")
        result = exchange.formatted_json("request_body")
        assert "<script>" not in result
        assert "&lt;script&gt;alert(1)&lt;/script&gt;" in result

    def test_formatted_json_highlights_json_body(self):
        # Valid JSON is still pretty-printed and Pygments-highlighted.
        exchange = HttpExchange(request_body='{"ref": "main"}')
        result = exchange.formatted_json("request_body")
        assert 'class="highlight"' in result
        assert "<script>" not in result

    def test_admin_field_escapes_non_json_body(self):
        # Mirrors the ``str(QueryDict)`` an unsigned multipart webhook stores: it
        # must reach the admin page as text, not as live <script>/data-bind markup.
        body = (
            "<QueryDict: {'x': ['>"
            '<script src="/static/evil.js"></script>'
            '<i data-bind="text: alert(document.domain)"></i>'
            "']}>"
        )
        exchange = HttpExchange(request_body=body)
        render = pretty_json_field("request_body", "Request body")
        html = render(None, exchange)
        assert "<script" not in html
        assert "<i data-bind" not in html
        assert "&lt;script" in html


class IntegrationModelTests(TestCase):
    def test_subclass_is_replaced_on_get(self):
        project = fixture.get(Project, main_language_project=None)
        integration = Integration.objects.create(
            project=project,
            integration_type=Integration.GITHUB_WEBHOOK,
        )
        integration = Integration.objects.get(pk=integration.pk)
        self.assertIsInstance(integration, GitHubWebhook)

    def test_subclass_is_replaced_on_subclass(self):
        project = fixture.get(Project, main_language_project=None)
        integration = Integration.objects.create(
            project=project,
            integration_type=Integration.GITHUB_WEBHOOK,
        )
        integration = Integration.objects.subclass(integration)
        self.assertIsInstance(integration, GitHubWebhook)

    def test_subclass_is_replaced_on_create(self):
        project = fixture.get(Project, main_language_project=None)
        integration = Integration.objects.create(
            integration_type=Integration.GITHUB_WEBHOOK,
            project=project,
        )
        self.assertIsInstance(integration, GitHubWebhook)

    def test_generic_token(self):
        project = fixture.get(Project, main_language_project=None)
        integration = Integration.objects.create(
            integration_type=Integration.API_WEBHOOK,
            project=project,
        )
        self.assertIsNotNone(integration.token)
