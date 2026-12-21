:orphan:
:nosearch:

Read the Docs user documentation
================================

   Read the Docs builds, versions, and hosts documentation from a Git repository, for any tool that outputs HTML.

This file covers one version of the documentation, and its links stay in that version.
Each link is the Markdown version of a page.
Replace ``.md`` with ``.html`` in the URL to get the page for people.

There are two platforms, with the same features and API unless a page says otherwise:

* Read the Docs Community, for public open source projects: https://app.readthedocs.org
* Read the Docs Business, for private and commercial projects: https://app.readthedocs.com

Get a project online
--------------------

* :doc:`/intro/add-project`: Connect a Git repository and get the first build.
* :doc:`/config-file/index`: Where ``.readthedocs.yaml`` goes and how to start one.
* :doc:`/config-file/v2`: Every option in ``.readthedocs.yaml``, with examples.
* :doc:`/intro/doctools`: Working configuration for Sphinx, MkDocs, Docusaurus, and other tools.
* :doc:`/examples`: Complete projects to copy from.
* :doc:`/tutorial/index`: Build and host a Sphinx project step by step.

Build documentation
-------------------

* :doc:`/builds`: What happens in a build, in order, and its limits.
* :doc:`/build-customization`: Run your own commands during a build, or replace the build completely.
* :doc:`/guides/reproducible-builds`: Pin dependencies so builds keep working.
* :doc:`/reference/environment-variables`: Variables available in every build.
* :doc:`/guides/environment-variables`: Add your own variables and secrets.
* :doc:`/pull-requests`: Preview documentation on every pull request.
* :doc:`/guides/build/direct-upload`: Build in your own CI and upload the result.
* :doc:`/guides/build/skip-or-cancel-builds`: Avoid builds that aren't needed.
* :doc:`/guides/setup/monorepo`: Use a configuration file in a subdirectory.

Fix a build
-----------

* :doc:`/guides/build-troubleshooting`: Common build errors and how to fix them.
* :doc:`/guides/build-using-too-many-resources`: Fix builds that are slow, time out, or run out of memory.
* :doc:`/faq`: Short answers to common questions about builds, projects, and hosting.
* :doc:`/support`: How to contact support.

Publish and manage versions
---------------------------

* :doc:`/versions`: How branches and tags become versions, and how to activate, hide, and set the default one.
* :doc:`/automation-rules`: Activate versions automatically when a branch or tag is created.
* :doc:`/versioning-schemes`: Choose whether URLs include the version and language.
* :doc:`/custom-domains`: Serve documentation from your own domain.
* :doc:`/user-defined-redirects`: Redirect old URLs to new ones.
* :doc:`/subprojects`: Host several projects under one domain.
* :doc:`/localization`: Publish documentation in several languages.

Use the API
-----------

* :doc:`/api/v3`: Import projects, manage versions, and trigger and follow builds.
* :doc:`/server-side-search/api`: Search documentation.
* :doc:`/reference/git-integration`: What the connection to GitHub, GitLab, and Bitbucket does.
* :doc:`/guides/build/webhooks`: Notify other services when a build finishes.

Support AI agents
-----------------

* :doc:`/reference/agent-skills`: Skills for the Read the Docs API and configuration file.
* :doc:`/reference/llms-txt`: Serve an ``llms.txt`` file for each version.
* :doc:`/reference/markdown-for-agents`: Serve pages as Markdown.
* :doc:`/automated-access`: Rules for bots and other automated access.

Read the Docs Business
----------------------

* :doc:`/commercial/index`: What Business hosting adds.
* :doc:`/commercial/organizations`: Manage access with organizations and teams.
* :doc:`/commercial/single-sign-on`: Sign in with your Git provider, Google, or SAML.
* :doc:`/commercial/sharing`: Share private documentation.
* :doc:`/commercial/privacy-level`: Make projects and versions private.

Everything else
---------------

* :doc:`/reference/features`: All features.
* :doc:`/guides/index`: All how-to guides.
* :doc:`/addons`: Search, flyout menu, visual diff, and other features added to your pages.
* :doc:`/glossary`: Terms used in this documentation.
