How to give AI agents access to the Read the Docs API
=====================================================

This guide shows you how to let a coding agent use the :doc:`Read the Docs API </api/v3>` without giving it your API token.
With API access, your agent can check why a build failed, trigger a new build, or activate a version.

Your API token has every permission that your user has, and it doesn't expire.
An agent reads text that you didn't write, such as build output and pull request descriptions,
and that text can tell the agent to reveal any secret it can read.

.. seealso::

   :doc:`/reference/markdown-for-agents`
     Agents don't need a token to read public documentation.

   :doc:`/reference/agent-skills`
     Teach your agent how to use the Read the Docs API and configuration file.

How it works
------------

A cloud agent runs in a sandbox, and every request it sends to the internet goes through a proxy.
The proxy is run by your agent's provider, outside of the sandbox, so the agent can't read what is stored there.

You store your API token in the proxy instead of in the sandbox:

#. Your agent sends a request to the Read the Docs API without a token.
#. The proxy adds your token to the request and sends it to Read the Docs.
#. Read the Docs responds as if the agent had sent your token.

Your agent gets the response, and never sees the token.

Set up your agent
-----------------

Give your agent's proxy these two settings:

Domain
  The proxy adds your token only to requests for this domain.
  Use ``app.readthedocs.org`` on |org_brand|, and ``app.readthedocs.com`` on |com_brand|.

Header
  The proxy sends your token in the ``Authorization`` header, with the value ``Token <token>``.
  You can find your token in :menuselection:`<Username dropdown> --> Settings --> API tokens`.

Where you enter these settings depends on your agent:

.. tabs::

   .. tab:: Claude Code

      Add a `network secret <https://code.claude.com/docs/en/cloud-environments#add-network-secrets>`__ to your cloud environment:

      #. Set :guilabel:`Allowed websites` to ``app.readthedocs.org``.
      #. Keep ``Authorization`` as the :guilabel:`Header name`.
      #. Change the :guilabel:`Prefix` from ``Bearer`` to ``Token``.
      #. Paste your token as the :guilabel:`Value`.

   .. tab:: Cursor

      Add your token to your cloud agent as an `HTTP secret <https://cursor.com/docs/cloud-agent/security-network>`__ for ``app.readthedocs.org``.
      Other types of secrets are loaded into the agent's environment.

   .. tab:: GitHub Copilot

      Copilot gives its `secrets <https://docs.github.com/en/copilot/how-tos/copilot-on-github/customize-copilot/customize-cloud-agent/configure-secrets-and-variables>`__ to the agent as environment variables,
      so don't store your token there.
      Your agent can still read public projects, versions, and builds from the API without a token.

   .. tab:: OpenAI Codex

      Codex removes its `secrets <https://developers.openai.com/codex/cloud/environments>`__ before the agent starts,
      and the agent can read its environment variables,
      so don't store your token there.
      Your agent can still read public projects, versions, and builds from the API without a token.

   .. tab:: Local agents

      An agent that runs on your computer can read your files and environment variables.
      Don't export the token in your shell or save it in a ``.env`` file.
      Use a cloud agent when your agent needs your token.

Check that it works
-------------------

Ask your agent to list your projects without sending a token:

.. code-block:: console

   $ curl https://app.readthedocs.org/api/v3/projects/

If the request fails, the response tells you what to fix:

``Authentication credentials were not provided.``
  The proxy didn't add the header.
  Check that the domain is ``app.readthedocs.org`` and not ``readthedocs.org``.

``Invalid token.``
  The proxy added the header with the wrong value.
  Check that the value starts with ``Token`` and not ``Bearer``.

Keep the token away from your agent
-----------------------------------

* Don't paste the token into a prompt.
* Don't commit the token to your repository.
* Tell your agent that its requests are already authenticated, so it doesn't ask you for a token.

If your agent was able to read the token, delete the token and create a new one.
