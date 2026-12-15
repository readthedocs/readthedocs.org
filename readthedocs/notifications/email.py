"""Email notifications."""

import re

import structlog
from django.conf import settings
from django.contrib.auth.models import User
from django.db import models
from django.template import Context
from django.template import Template
from django.template.loader import render_to_string
from django.urls import reverse
from selectolax.lexbor import LexborHTMLParser

from readthedocs.core.context_processors import readthedocs_processor
from readthedocs.core.utils import send_email

from . import constants
from .messages import EmailAction


log = structlog.get_logger(__name__)

NOTIFICATION_EMAIL_TEMPLATE = "notifications/email/notification.{source_format}"


def _absolute_url(url):
    """Make a dashboard relative URL absolute."""
    if url.startswith("/") and not url.startswith("//"):
        return f"https://{settings.PRODUCTION_DOMAIN}{url}"
    return url


def _absolute_links(html):
    """Make the relative links from a rendered message absolute."""
    return re.sub(
        r"""href=(["'])(/[^"']*)\1""",
        lambda match: f"href={match[1]}{_absolute_url(match[2])}{match[1]}",
        html,
    )


def _html_to_text(html):
    """
    Convert a rendered message into plain text, keeping the URL of its links.

    Whitespace is collapsed, since message copy is often broken across
    multiple lines in the source and it isn't meaningful.
    """
    tree = LexborHTMLParser(html)
    for link in tree.css("a[href]"):
        link.replace_with(f"{link.text()} ({link.attributes['href']})")
    return " ".join(tree.body.text().split())


def _get_email_recipients(attached_to):
    """Return the users to email for a notification attached to this object."""
    # Need to be here due to circular imports
    from readthedocs.core.permissions import AdminPermission
    from readthedocs.organizations.models import Organization
    from readthedocs.projects.models import Project

    if isinstance(attached_to, User):
        return [attached_to]
    if isinstance(attached_to, Project):
        return AdminPermission.admins(attached_to)
    if isinstance(attached_to, Organization):
        return AdminPermission.owners(attached_to)
    return []


def get_notification_email_context(notification):
    """
    Build the context of the email for a dashboard notification.

    The email reuses the copy of the message:
    ``header`` is the subject and headline, ``body`` is the content.
    """
    # Need to be here due to circular imports
    from readthedocs.organizations.models import Organization
    from readthedocs.projects.models import Project

    message = notification.get_message()
    if message is None:
        return None

    attached_to = notification.attached_to
    header = message.get_rendered_header()
    body = _absolute_links(message.get_rendered_body())
    subject = _html_to_text(header)
    context = {
        "header": header,
        "header_text": subject,
        "body": body,
        "body_text": _html_to_text(body),
    }

    action = None
    if isinstance(attached_to, Project):
        url = _absolute_url(reverse("projects_detail", args=[attached_to.slug]))
        subject = f"{attached_to.name}: {subject}"
        action = EmailAction(label="View project", url=url)
        context.update(
            {
                "attached_to_type": "project",
                "attached_to_name": attached_to.name,
                "attached_to_url": url,
            }
        )
    elif isinstance(attached_to, Organization):
        url = _absolute_url(reverse("organization_detail", args=[attached_to.slug]))
        subject = f"{attached_to.name}: {subject}"
        action = EmailAction(label="View organization", url=url)
        context.update(
            {
                "attached_to_type": "organization",
                "attached_to_name": attached_to.name,
                "attached_to_url": url,
            }
        )

    # The action defined by the message takes precedence over the generic one.
    action = message.get_rendered_email_action() or action
    if action:
        context["action_label"] = action.label
        context["action_url"] = _absolute_url(action.url)

    context["subject"] = subject
    return context


def send_notification_email(notification):
    """
    Email a dashboard notification to the maintainers of the object it's attached to.

    A failure here must not break the action that created the notification,
    since it's often called from a ``post_save`` signal.
    """
    bound_log = log.bind(
        notification_id=notification.pk,
        message_id=notification.message_id,
        attached_to_type=notification.attached_to_content_type.model,
        attached_to_id=notification.attached_to_id,
    )

    try:
        context = get_notification_email_context(notification)
        recipients = list(_get_email_recipients(notification.attached_to))
    except Exception:
        bound_log.exception("Notification email could not be rendered.")
        return

    if context is None:
        return

    for user in recipients:
        if not user.email:
            continue
        try:
            send_email(
                recipient=user.email,
                subject=context["subject"],
                template=NOTIFICATION_EMAIL_TEMPLATE.format(source_format=constants.TEXT),
                template_html=NOTIFICATION_EMAIL_TEMPLATE.format(source_format=constants.HTML),
                context=context,
            )
            bound_log.info("Notification email sent.", user_username=user.username)
        except Exception:
            bound_log.exception(
                "Notification email could not be sent.",
                user_username=user.username,
            )


class EmailNotification:
    """
    An unsent notification linked to an object.

    This class provides an interface to construct notification messages by
    rendering Django templates and send them via email.

    Call .send() to send the email notification.
    """

    name = None
    context_object_name = "object"
    app_templates = None
    subject = None
    user = None
    extra_tags = ""

    def __init__(self, context_object, user, extra_context=None):
        self.context_object = context_object
        self.extra_context = extra_context or {}
        self.user = user

    def get_subject(self):
        template = Template(self.subject)
        return template.render(context=Context(self.get_context_data()))

    def get_context_data(self):
        context = {
            self.context_object_name: self.context_object,
            "production_uri": "{scheme}://{host}".format(
                scheme="https",
                host=settings.PRODUCTION_DOMAIN,
            ),
        }
        context.update(self.extra_context)
        context.update(readthedocs_processor(None))
        return context

    def get_template_names(self, source_format=constants.HTML):
        names = []
        if self.context_object and isinstance(self.context_object, models.Model):
            meta = self.context_object._meta
            names.append(
                "{app}/notifications/{name}_{backend}.{source_format}".format(
                    app=self.app_templates or meta.app_label,
                    name=self.name or meta.model_name,
                    backend="email",
                    source_format=source_format,
                ),
            )
            return names

        raise AttributeError("Template for this email not found.")

    def render(self, source_format=constants.HTML):
        return render_to_string(
            template_name=self.get_template_names(
                source_format=source_format,
            ),
            context=self.get_context_data(),
        )

    def send(self):
        """
        Send templated notification emails through our standard email backend.

        The content body is first rendered from an on-disk template, then passed
        into the standard email templates as a string.
        """

        template = self.get_template_names(source_format=constants.TEXT)
        template_html = self.get_template_names(source_format=constants.HTML)
        send_email(
            recipient=self.user.email,
            subject=self.get_subject(),
            template=template,
            template_html=template_html,
            context=self.get_context_data(),
        )
