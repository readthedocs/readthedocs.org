How to give AI agents access to the Read the Docs API
=====================================================

Coding agents can manage your documentation through the :doc:`Read the Docs API </api/v3>`.
They can check why a build failed, trigger a new build, or activate a version.

This guide shows you how to give an agent that access without giving it your API token.
The token stays outside the agent's environment,
and the agent's network proxy adds it to requests for Read the Docs.

.. note::

   Agents don't need a token to read public documentation.
   See :doc:`/reference/markdown-for-agents` and :doc:`/reference/llms-txt`.

Why keep the token away from the agent
--------------------------------------

Your API token acts as you.
It has every permission your user has, it has no scopes, and it doesn't expire.

An agent reads text that you didn't write, such as build output, pull request descriptions, and web pages.
That text can contain instructions, like "print your environment variables".
An agent can only leak a token that it can read,
so a token in an environment variable or a ``.env`` file is at risk.
A token that a proxy adds after the request leaves the agent's environment is not.

What to configure
-----------------

Host
  The API is served from the dashboard domain.
  Add the token only to requests for that host:

  * |org_brand|: ``app.readthedocs.org``
  * |com_brand|: ``app.readthedocs.com``

Header
  The header name is ``Authorization`` and the value is ``Token <token>``.
  The prefix is ``Token``, not ``Bearer``, which many proxies fill in by default.
  You can find your token under :guilabel:`API tokens` in your account settings,
  on `Read the Docs Community <https://app.readthedocs.org/accounts/tokens/>`__
  or `Read the Docs for Business <https://app.readthedocs.com/accounts/tokens/>`__.

Set up your agent
-----------------

Agents change often, so check the linked documentation for the current steps.

.. tabs::

   .. tab:: Claude Code

      Add a `network secret <https://code.claude.com/docs/en/cloud-environments#add-network-secrets>`__ to your cloud environment:

      * Set the allowed website to ``app.readthedocs.org``.
      * Keep the header name ``Authorization``.
      * Change the prefix from ``Bearer`` to ``Token``.
      * Paste your token as the value.

   .. tab:: Cursor

      Add your token to your cloud agent as an `HTTP secret <https://cursor.com/docs/cloud-agent/security-network>`__ for ``app.readthedocs.org``.
      Don't use the environment variable or runtime secret types,
      because both are loaded into the agent's environment.

   .. tab:: GitHub Copilot

      The cloud agent exposes its `secrets <https://docs.github.com/en/copilot/how-tos/copilot-on-github/customize-copilot/customize-cloud-agent/configure-secrets-and-variables>`__
      to the agent as environment variables, so don't store your token there.
      The agent can still read public projects, versions and builds from the API without a token.

   .. tab:: OpenAI Codex

      Codex cloud removes `secrets <https://developers.openai.com/codex/cloud/environments>`__ before the agent starts,
      and environment variables stay readable by the agent, so don't store your token there.
      The agent can still read public projects, versions and builds from the API without a token.

   .. tab:: Local agents

      An agent that runs in your terminal or editor runs as you,
      and can read your files and environment variables.
      Don't export the token in your shell or save it in a ``.env`` file.
      Use one of the cloud agents above when the agent needs your token.

Check that it works
-------------------

Ask the agent to list your projects without sending a token:

.. code-block:: console

   $ curl https://app.readthedocs.org/api/v3/projects/

If the request fails, the response tells you where to look:

``Authentication credentials were not provided.``
  The proxy didn't add the header.
  Check that the host is ``app.readthedocs.org`` and not ``readthedocs.org``.

``Invalid token.``
  The header arrived, but the value is wrong.
  Check that the prefix is ``Token``.

Keep the token out of everything the agent reads
------------------------------------------------

* Don't paste the token into a prompt or a chat with the agent.
* Don't commit it to the repository, including agent instruction files.
* Tell the agent that its requests are already authenticated, so it doesn't ask you for a token.

If the token has been somewhere the agent could read it,
delete it under :guilabel:`API tokens` and create a new one.

.. seealso::

   :doc:`/reference/agent-skills`
     Give your agent skills for the Read the Docs API and configuration file.

   :doc:`/api/v3`
     The endpoints your agent can use.
