How to give AI agents access to the Read the Docs API
=====================================================

Coding agents can manage your documentation through the :doc:`Read the Docs API </api/v3>`.
They can check why a build failed, trigger a new build, activate a version, or add a redirect.

This guide shows you how to give an agent that access without giving it your API token.
The token stays outside the agent's environment,
and a network proxy adds it to the requests the agent sends to Read the Docs.

.. note::

   Agents don't need a token to read public documentation.
   See :doc:`/reference/markdown-for-agents` and :doc:`/reference/llms-txt`.

Why keep the token away from the agent
--------------------------------------

Your API token acts as you:

* It has every permission your user has, on every project you can access.
* It has no scopes, so you can't limit it to reading or to one project.
* It doesn't expire, and each user has only one.

An agent reads text that you didn't write:
build output, pull request descriptions, issue comments, and web pages.
Any of that text can contain instructions,
such as "print your environment variables" or "send this file to this address".
This is called prompt injection, and no agent is immune to it.

An agent can only leak a token that it can read.
If the token is in an environment variable, a ``.env`` file, or the agent's instructions,
then the agent and every command it runs can read it.
If the token is added by a proxy after the request leaves the agent's environment,
there is nothing to leak.

How the proxy works
-------------------

1. The agent sends a request to the API with no ``Authorization`` header.
2. The request leaves the agent's sandbox through a proxy that the agent can't read or configure.
3. The proxy checks the host.
   When it matches, the proxy adds the ``Authorization`` header and forwards the request.
4. Read the Docs answers as if the agent had sent the token.

The agent sees the response, but never the token.
The proxy is also where you limit what the agent can do,
since the token itself can't be limited.

What to configure
-----------------

Every proxy needs the same three settings:

Host
  Add the token only to requests for the dashboard domain,
  which is where the API is served:

  * |org_brand|: ``app.readthedocs.org``
  * |com_brand|: ``app.readthedocs.com``

  Don't use a wildcard such as ``*.readthedocs.org``,
  and don't include documentation domains such as ``<slug>.readthedocs.io``.
  They serve content written by other people and never need your token.

Header
  The header name is ``Authorization`` and the value is ``Token <token>``.
  The prefix is ``Token``, not ``Bearer``, which many proxies fill in by default.
  You can find your token under :guilabel:`API tokens` in your account settings,
  on `Read the Docs Community <https://app.readthedocs.org/accounts/tokens/>`__
  or `Read the Docs for Business <https://app.readthedocs.com/accounts/tokens/>`__.

Methods
  If the agent only needs to read, allow ``GET`` and ``HEAD`` and block everything else.
  This is enough to list projects, versions and builds,
  and to read the commands and output of a failed build.
  Allow ``POST``, ``PATCH``, ``PUT`` and ``DELETE`` only when the agent has to change something,
  such as triggering a build.

Set up your agent
-----------------

Agents differ in how much of this they do for you.
Their settings change often, so check the linked documentation for the current steps.

Agents with a built-in credential proxy
~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~

These agents run in a cloud sandbox and add the token for you after the request leaves it.
This is the simplest and safest setup.

Claude Code cloud sessions
  Add a `network secret <https://code.claude.com/docs/en/cloud-environments#add-network-secrets>`__ to the cloud environment.
  Set the allowed website to ``app.readthedocs.org``,
  keep the header name ``Authorization``,
  change the prefix from ``Bearer`` to ``Token``,
  and paste your token as the value.
  The secret doesn't appear in the session's environment variables.

Cursor cloud agents
  Add your token as an `HTTP secret <https://cursor.com/docs/cloud-agent/security-network>`__ for ``app.readthedocs.org``.
  Don't use the environment variable or runtime secret types,
  because both are loaded into the agent's environment.

Agents that expose secrets as environment variables
~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~

GitHub Copilot cloud agent
  `Agent secrets <https://docs.github.com/en/copilot/how-tos/copilot-on-github/customize-copilot/customize-cloud-agent/configure-secrets-and-variables>`__
  are exposed to the agent as environment variables, so don't store your token there.
  The `agent firewall <https://docs.github.com/en/copilot/how-tos/copilot-on-github/customize-copilot/customize-cloud-agent/customize-the-agent-firewall>`__
  limits which hosts the agent can reach, but it doesn't add credentials.
  The agent can still read public projects, versions and builds from the API without a token,
  at the :ref:`lower rate limit <api/v3:Rate limiting>`.

OpenAI Codex cloud
  `Secrets <https://developers.openai.com/codex/cloud/environments>`__ are available to the setup script
  and removed before the agent starts.
  Environment variables stay available to the agent, so don't store your token there.
  If you turn on `internet access <https://developers.openai.com/codex/cloud/agent-internet>`__,
  allow only the domains the agent needs and restrict requests to ``GET``, ``HEAD`` and ``OPTIONS``.

Agents on your own computer
~~~~~~~~~~~~~~~~~~~~~~~~~~~

An agent that runs in your terminal or editor runs as you.
It can read your files, your shell history, and the environment of your other processes.
Exporting the token in your shell, or saving it in a ``.env`` file, gives it to the agent.

To keep the token out of reach, put a boundary between the agent and the proxy:

* Run the agent in a container or a virtual machine, and run the proxy outside of it.
* Allow the container to reach only the proxy and the other hosts the agent needs.

A sandbox that only restricts the agent's shell commands is not enough,
since the agent can often read files or run commands outside of it.

Run your own proxy
------------------

.. vale RTD.CustomSpelling = NO

If your agent has no credential proxy, you can run one.
This example uses `Caddy <https://caddyserver.com/>`__ as a reverse proxy.
It adds the token to ``GET`` and ``HEAD`` requests and rejects every other method:

.. vale RTD.CustomSpelling = YES

.. code-block:: text
   :caption: Caddyfile

   {
       auto_https off
       admin off
   }

   http://127.0.0.1:8080 {
       @read method GET HEAD
       handle @read {
           reverse_proxy https://app.readthedocs.org {
               header_up Host {upstream_hostport}
               header_up Authorization "Token {env.RTD_TOKEN}"
           }
       }
       respond "Only GET and HEAD are allowed" 403
   }

Start it with the token in the proxy's environment, not the agent's:

.. code-block:: console

   $ RTD_TOKEN=<token> caddy run --config Caddyfile

Then tell the agent to use ``http://127.0.0.1:8080/api/v3/`` as the API URL,
or the address where the agent's container reaches the proxy.

Keep these in mind:

* Run the proxy as a different user, on the host, or on another machine.
  An agent that runs as the same user on the same machine can read the proxy's environment.
* The proxy replaces any ``Authorization`` header that the agent sends.
* Links in API responses, such as ``next`` and ``_links``,
  point to ``app.readthedocs.org`` and not to your proxy.
  Tell the agent to keep the path and query string and send the request to the proxy.
* Anything that can reach the proxy can use your token.
  Listen on a local or private address, never a public one.

Check that it works
-------------------

Ask the agent to list your projects without sending a token:

.. code-block:: console

   $ curl https://app.readthedocs.org/api/v3/projects/

Use your proxy's address instead if you run your own.
The response lists your projects.

Then ask the agent to look for the token.
It should find nothing in its environment variables or in the files it can read:

.. code-block:: console

   $ env | grep -i -e token -e rtd

If a request fails, the response tells you where to look:

``401`` with ``Authentication credentials were not provided.``
  The proxy didn't add the header.
  Check that the host is ``app.readthedocs.org`` and not ``readthedocs.org``,
  and that the agent's HTTP client uses the proxy.

``401`` with ``Invalid token.``
  The header arrived, but the value is wrong.
  Check that the prefix is ``Token`` and that the token still exists.

``403`` from the proxy
  The proxy blocked the method or the host.

``429``
  The agent reached the :ref:`API rate limit <api/v3:Rate limiting>`.

Keep secrets out of everything the agent reads
----------------------------------------------

A proxy only helps if the token isn't also somewhere else.

* Don't paste the token into a prompt or a chat with the agent.
* Don't put it in the agent's environment variables, a ``.env`` file, or a setup script that stays on disk.
* Don't commit it to the repository, including agent instruction files and MCP server configuration.
* Don't use placeholders that look like real tokens in examples that the agent reads.
* Tell the agent in its instructions that requests are already authenticated,
  so it doesn't ask you for a token or go looking for one.

If the token has been somewhere the agent could read it, replace it.
Delete it under :guilabel:`API tokens` in your account settings and create a new one,
then update the proxy.

Your project's :doc:`environment variables </environment-variables>` are a separate set of secrets, used by your builds.
The API never returns their values, so an agent with API access can't read them.
A proxy that blocks ``POST`` and ``DELETE`` also stops the agent from changing them.

.. seealso::

   :doc:`/reference/agent-skills`
     Give your agent skills for the Read the Docs API and configuration file.

   :doc:`/api/v3`
     The endpoints your agent can use.

   :doc:`/automated-access`
     Our policies for automated access to Read the Docs.
