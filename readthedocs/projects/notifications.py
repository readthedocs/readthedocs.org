"""Notifications related to projects."""

import textwrap

from django.utils.translation import gettext_noop as _

from readthedocs.notifications.constants import ERROR
from readthedocs.notifications.constants import INFO
from readthedocs.notifications.constants import WARNING
from readthedocs.notifications.messages import Message
from readthedocs.notifications.messages import registry
from readthedocs.projects.exceptions import ProjectConfigurationError
from readthedocs.projects.exceptions import RepositoryError
from readthedocs.projects.exceptions import SyncRepositoryLocked
from readthedocs.projects.exceptions import UserFileNotFound


MESSAGE_PROJECT_SKIP_BUILDS = "project:invalid:skip-builds"
MESSAGE_PROJECT_ADDONS_BY_DEFAULT = "project:addons:by-default"
MESSAGE_PROJECT_SSH_KEY_WITH_WRITE_ACCESS = "project:ssh-key-with-write-access"
MESSAGE_PROJECT_DEPRECATED_WEBHOOK = "project:webhooks:deprecated"
MESSAGE_PROJECT_SEARCH_INDEXING_DISABLED = "project:search:indexing-disabled"
MESSAGE_PROJECT_DEFAULT_VERSION_FROM_UPLOAD = "project:direct-upload:default-version"
MESSAGE_PROJECT_BUILDS_DISABLED_DUE_TO_CONSECUTIVE_FAILURES = (
    "project:builds:disabled-due-to-consecutive-failures"
)
MESSAGE_PROJECT_VERSION_SLUG_CHANGED = "project:versions:slug-changed"

messages = [
    Message(
        id=MESSAGE_PROJECT_SKIP_BUILDS,
        header=_("Builds skipped for this project"),
        body=_(
            textwrap.dedent(
                """
            Your project is currently disabled for abuse of the system.
            Please make sure it isn't using unreasonable amounts of resources or triggering lots of builds in a short amount of time.
            Please <a href="mailto:{{SUPPORT_EMAIL}}">contact support</a> to get your project re-enabled.
            """
            ).strip(),
        ),
        type=INFO,
        email_action_label=_("Contact support"),
        email_action_url="mailto:{{SUPPORT_EMAIL}}",
    ),
    Message(
        id=RepositoryError.GENERIC,
        header=_("Error while cloning the repository"),
        body=_(
            textwrap.dedent(
                """
            There was a problem cloning your repository.
            Please check the command output for more information.
            """
            ).strip(),
        ),
        type=ERROR,
    ),
    Message(
        id=RepositoryError.DUPLICATED_RESERVED_VERSIONS,
        header=_("Duplicated reserved versions"),
        body=_(
            textwrap.dedent(
                """
            You can not have two versions with the name latest or stable.
            Ensure you don't have both a branch and a tag with this name.
            """
            ).strip(),
        ),
        type=ERROR,
    ),
    Message(
        id=RepositoryError.FAILED_TO_CHECKOUT,
        header=_("Error while checking out the repository"),
        body=_(
            textwrap.dedent(
                """
            Failed to checkout revision: <code>{{revision}}</code>
            """
            ).strip(),
        ),
        type=ERROR,
    ),
    Message(
        id=RepositoryError.CLONE_ERROR_WITH_PRIVATE_REPO_ALLOWED,
        header=_("Error while cloning the repository"),
        body=_(
            textwrap.dedent(
                """
            There was a problem connecting to your repository,
            ensure that your repository URL is correct.
            """
            ).strip(),
        ),
        type=ERROR,
    ),
    Message(
        id=RepositoryError.CLONE_ERROR_WITH_PRIVATE_REPO_NOT_ALLOWED,
        header=_("Error while cloning the repository"),
        body=_(
            textwrap.dedent(
                """
            There was a problem connecting to your repository,
            ensure that your repository URL is correct and your repository is public.
            Private repositories are not supported.
            """
            ).strip(),
        ),
        type=ERROR,
    ),
    Message(
        id=RepositoryError.UNSUPPORTED_VCS,
        header=_("Repository type not supported"),
        body=_(
            textwrap.dedent(
                """
                Subversion, Mercurial, and Bazaar are not supported anymore.
                Read more about this deprecation in <a href="https://about.readthedocs.com/blog/2024/02/drop-support-for-subversion-mercurial-bazaar/">our blog</a>.
            """
            ).strip(),
        ),
        type=ERROR,
    ),
    Message(
        id=ProjectConfigurationError.NOT_FOUND,
        header=_("Sphinx configuration file is missing"),
        body=_(
            textwrap.dedent(
                """
            A configuration file was not found.
            Make sure you have a <code>conf.py</code> file in your repository.
            """
            ).strip(),
        ),
        type=ERROR,
    ),
    Message(
        id=ProjectConfigurationError.MULTIPLE_CONF_FILES,
        header=_("Multiple Sphinx configuration files found"),
        body=_(
            textwrap.dedent(
                """
            We found more than one <code>conf.py</code> and are not sure which one to use.
            Please, specify the correct file under the Advanced settings tab
            in the project's Admin.
            """
            ).strip(),
        ),
        type=ERROR,
    ),
    Message(
        id=UserFileNotFound.FILE_NOT_FOUND,
        header=_("Expected file not found"),
        body=_(
            textwrap.dedent(
                """
            The file <code>{{filename}}</code> doesn't exist. Make sure it's a valid file path.
            """
            ).strip(),
        ),
        type=ERROR,
    ),
    Message(
        id=SyncRepositoryLocked.REPOSITORY_LOCKED,
        header=_("Repository locked"),
        body=_(
            textwrap.dedent(
                """
                We can't perform the versions/branches synchronize at the moment.
                There is another sync already running.
                """
            ).strip(),
        ),
        type=WARNING,
    ),
    # Temporary notification until October 7th.
    Message(
        id=MESSAGE_PROJECT_ADDONS_BY_DEFAULT,
        header=_("""Read the Docs Addons were enabled by default on October 7th, 2024"""),
        body=_(
            textwrap.dedent(
                """
                Read the <a href="https://about.readthedocs.com/blog/2024/07/addons-by-default/" target="_blank">full announcement in our blog</a>
                to know if your project is affected and how to update.
                """
            ).strip(),
        ),
        type=INFO,
    ),
    Message(
        id=MESSAGE_PROJECT_SSH_KEY_WITH_WRITE_ACCESS,
        header=_("SSH key with read-only access is required"),
        body=_(
            textwrap.dedent(
                """
                This project has a deploy key with write access to the repository.
                For protection against abuse we've restricted use of these deploy keys.
                A read-only deploy key will need to be set up <b>before December 1st, 2025</b> to continue building this project.
                Read more about this in our <a href="https://about.readthedocs.com/blog/2025/07/ssh-keys-with-write-access/">blog post</a>.
                """
            ).strip(),
        ),
        type=WARNING,
    ),
    Message(
        id=MESSAGE_PROJECT_DEPRECATED_WEBHOOK,
        header=_("Remove deprecated webhook"),
        body=_(
            textwrap.dedent(
                """
                This project is connected to our GitHub App and doesn't require a separate webhook.
                <a href="https://docs.readthedocs.com/platform/stable/reference/git-integration.html#manually-migrating-a-project">Remove the deprecated webhook from your repository</a>
                to avoid duplicate events.
                """
            ).strip(),
        ),
        type=INFO,
    ),
    # NOTE: Disabling search for projects and notifying users is done manually for now.
    Message(
        id=MESSAGE_PROJECT_SEARCH_INDEXING_DISABLED,
        header=_("Search indexing has been disabled for this project"),
        body=_(
            textwrap.dedent(
                """
                Your project hasn't received any searches recently, to optimize resources, we've disabled search indexing for this project.
                If you want to re-enable search indexing, check the "Enable search indexing" option from <a href="{% url 'projects_edit' instance.slug %}">the project settings</a>.
                """
            ).strip(),
        ),
        type=INFO,
        email_action_label=_("Go to project settings"),
        email_action_url="{% url 'projects_edit' instance.slug %}",
    ),
    Message(
        id=MESSAGE_PROJECT_BUILDS_DISABLED_DUE_TO_CONSECUTIVE_FAILURES,
        header=_("Builds disabled due to consecutive failures"),
        body=_(
            textwrap.dedent(
                """
                Your project has been automatically disabled because the default version has failed to build {{consecutive_failed_builds}} times in a row.
                Please fix the build issues and re-enable builds by unchecking "Disable builds for this project" option from <a href="{% url 'projects_edit' instance.slug %}">the project settings</a>.
                """
            ).strip(),
        ),
        type=WARNING,
        email_action_label=_("Go to project settings"),
        email_action_url="{% url 'projects_edit' instance.slug %}",
    ),
    Message(
        id=MESSAGE_PROJECT_DEFAULT_VERSION_FROM_UPLOAD,
        header=_("Default version set"),
        body=_(
            textwrap.dedent(
                """
                <code>{{version}}</code> is now the default version of this project, since it was the first one you uploaded.
                The root of your documentation redirects to it.
                If that is not what you want, change the default version from <a href="{% url 'projects_edit' instance.slug %}">the project settings</a>.
                """
            ).strip(),
        ),
        type=INFO,
    ),
    Message(
        id=MESSAGE_PROJECT_VERSION_SLUG_CHANGED,
        header=_("Version slug changed"),
        body=_(
            textwrap.dedent(
                """
                The slug of version <code>{{from_slug}}</code> is now <code>{{to_slug}}</code>.
                <a href="{{redirect_url}}">Create a redirect</a> to keep your old URLs working.
                """
            ).strip(),
        ),
        type=WARNING,
        email_action_label=_("Create a redirect"),
        email_action_url="{{redirect_url}}",
    ),
]
registry.add(messages)
