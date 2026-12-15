from unittest import mock

import pytest
from django.contrib.auth.models import User
from django.template.loader import render_to_string
from django_dynamic_fixture import get

from readthedocs.notifications.email import NOTIFICATION_EMAIL_TEMPLATE
from readthedocs.notifications.email import _html_to_text
from readthedocs.notifications.email import get_notification_email_context
from readthedocs.notifications.models import Notification
from readthedocs.projects.models import Project
from readthedocs.projects.notifications import (
    MESSAGE_PROJECT_BUILDS_DISABLED_DUE_TO_CONSECUTIVE_FAILURES,
)
from readthedocs.projects.notifications import MESSAGE_PROJECT_DEPRECATED_WEBHOOK


@pytest.mark.parametrize(
    "html,text",
    [
        (
            'Check <a href="https://example.com/?foo=bar&copy=true&section=1">the page</a>.',
            "Check the page (https://example.com/?foo=bar&copy=true&section=1).",
        ),
        (
            '<a href="https://example.com/?a=1&amp;b=2">link</a>',
            "link (https://example.com/?a=1&b=2)",
        ),
        (
            "Project &quot;docs&quot; &amp; friends &lt;3",
            'Project "docs" & friends <3',
        ),
        (
            "Copy broken\n    across lines,\n    <a href='/x/'>like\n    poetry</a>.",
            "Copy broken across lines, like poetry (/x/).",
        ),
        (
            'Read <a href="/docs/"><strong>the docs</strong></a>',
            "Read the docs (/docs/)",
        ),
    ],
)
def test_html_to_text(html, text):
    assert _html_to_text(html) == text


@pytest.mark.django_db
class TestNotificationEmail:
    @pytest.fixture(autouse=True)
    def setup(self, settings):
        settings.PRODUCTION_DOMAIN = "readthedocs.org"
        self.user = get(User, email="user@example.com")
        self.project = get(Project, slug="project", name="Project", users=[self.user])

    def _add(self, **kwargs):
        return Notification.objects.add(
            message_id=MESSAGE_PROJECT_BUILDS_DISABLED_DUE_TO_CONSECUTIVE_FAILURES,
            attached_to=self.project,
            format_values={"consecutive_failed_builds": 25},
            **kwargs,
        )

    @mock.patch("readthedocs.notifications.email.send_email")
    def test_email_not_sent_by_default(self, send_email):
        self._add()
        send_email.assert_not_called()

    @mock.patch("readthedocs.notifications.email.send_email")
    def test_email_sent_to_project_admins(self, send_email):
        other_user = get(User, email="other@example.com")
        self.project.users.add(other_user)

        self._add(send_email=True)

        recipients = {call.kwargs["recipient"] for call in send_email.call_args_list}
        assert recipients == {"user@example.com", "other@example.com"}

    @mock.patch("readthedocs.notifications.email.send_email")
    def test_email_sent_to_user(self, send_email):
        Notification.objects.add(
            message_id=MESSAGE_PROJECT_DEPRECATED_WEBHOOK,
            attached_to=self.user,
            send_email=True,
        )
        send_email.assert_called_once()
        assert send_email.call_args.kwargs["recipient"] == "user@example.com"

    @mock.patch("readthedocs.notifications.email.send_email")
    def test_email_sent_only_when_notification_is_created(self, send_email):
        self._add(send_email=True)
        self._add(send_email=True)
        send_email.assert_called_once()

    @mock.patch("readthedocs.notifications.email.send_email", side_effect=Exception)
    def test_email_failure_does_not_break_notification(self, send_email):
        notification = self._add(send_email=True)
        assert notification.pk

    def test_email_reuses_message_copy(self):
        notification = self._add()
        message = notification.get_message()

        context = get_notification_email_context(notification)

        assert context["subject"] == "Project: Builds disabled due to consecutive failures"
        assert context["header"] == message.get_rendered_header()
        assert "failed to build 25 times in a row" in context["body"]

    def test_email_links_are_absolute(self):
        context = get_notification_email_context(self._add())
        assert 'href="https://readthedocs.org/dashboard/project/edit/"' in context["body"]
        assert context["action_url"] == "https://readthedocs.org/dashboard/project/edit/"

    def test_email_action_from_message(self):
        context = get_notification_email_context(self._add())
        assert context["action_label"] == "Go to project settings"

    def test_email_action_fallback(self):
        notification = Notification.objects.add(
            message_id=MESSAGE_PROJECT_DEPRECATED_WEBHOOK,
            attached_to=self.project,
        )
        context = get_notification_email_context(notification)
        assert context["action_label"] == "View project"
        assert context["action_url"] == "https://readthedocs.org/projects/project/"

    def test_email_text_keeps_link_urls(self):
        context = get_notification_email_context(self._add())
        content = render_to_string(
            NOTIFICATION_EMAIL_TEMPLATE.format(source_format="txt"),
            context,
        )
        assert "the project settings (https://readthedocs.org/dashboard/project/edit/)" in content
        assert "<a" not in content
