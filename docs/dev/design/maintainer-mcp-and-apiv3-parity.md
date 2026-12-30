# Maintainer MCP server and API v3 parity

Status: draft, outline only. Opened as a draft pull request to discuss the direction.

## Context

- Onboarding and project configuration through API v3 is hard today:
  - It needs a full-access user API token.
  - Several dashboard features have no API v3 endpoint. For example, automation rules can't be created.
- Some other platforms ship an MCP server that does more than their public API. A maintainer can describe a task in chat, and the agent completes it end to end.
- This document covers two pieces of work that depend on each other:
  - API v3 reaches dashboard parity.
  - An MCP server for maintainers is built on top of API v3.

## Goals

- Everything a maintainer can do in the dashboard can also be done with API v3.
- A maintainer can onboard a new project from an AI assistant without opening the dashboard. This is the main use case.
- A maintainer can fix a failing build from an AI assistant. This is the second use case.
- Coding agents are supported: Claude Code, Cursor, the VS Code extensions and Codex.
- Chat clients are supported too: claude.ai and ChatGPT. This requires OAuth.
- Tokens given to an agent can do only what the task needs.
- Each step ships on its own and is useful by itself. See [Implementation and rollout](#implementation-and-rollout).

## Non-goals

- **Reader MCP.** An MCP server for searching and reading the docs of a project is not covered here. It gets its own design document. See [Reader MCP](#reader-mcp).
- **API v2.** The API v2 is deprecated, so we don't add anything to it.
- **AI chat.** We don't host a chat widget or our own LLM. Once the MCP server exists, the user's own assistant is the chat.

## Prior art

- [Eric's FastMCP proof of concept](https://github.com/ericholscher/mcp)
- [Agent skills](https://github.com/readthedocs/skills) and the [blog post](https://about.readthedocs.com/blog/2026/02/readthedocs-skills-api-config/)
- [AI support build specs](https://claude.ai/artifact/519nZom9uQJcYaf7aREWwH#2a1fdae8-5c9d) (private)
- [AI support in Read the Docs](https://claude.ai/artifact/6f62MNkEBR3PVQn96HaX5h) (private)
- [Read the Docs MCP Server: Design Doc](https://claude.ai/artifact/TfWeeWbuksPbmvXc9hph2y#4e33b7eb-11e1) (private)
- MCP servers on other platforms: [Mintlify](https://www.mintlify.com/docs/ai/model-context-protocol), [GitBook](https://gitbook.com/docs/publishing-documentation/mcp-servers-for-published-docs), [Fern](https://buildwithfern.com/learn/docs/ai-features/mcp-server.md), [ReadMe](https://readme.com/blog/mcp-servers)
- [Scoped API keys](scoped-api-keys.rst), [Direct upload projects](direct-upload-projects.rst) and [Upload client](upload-client.rst)

## Proposal overview

- API v3 is the only contract. The MCP server adds no capability of its own.
- The MCP server is a small, separate service that calls API v3 over HTTP with the user's token.
  - It has no database access.
  - Proposed addresses: `mcp.readthedocs.org` and `mcp.readthedocs.com`.
- Tools are task-shaped: `onboard_project`, `configure_project` and `diagnose_failed_build`. A small set of basic tools sits next to them.
- Tokens:
  - Agents use scoped tokens. A user token can only create projects, and a project token manages only one project.
  - There is one permission vocabulary, with two ways to get a token:
    - Copy and paste from the dashboard, for CI, the CLI and coding agents.
    - OAuth, for chat clients.

### Parity rule

- The MCP server is an API v3 client like any other. If API v3 can't do something, the MCP server can't either.
- A tool that needs data API v3 doesn't expose waits for that data to land in API v3 first. For example, build command output ([#12794](https://github.com/readthedocs/readthedocs.org/issues/12794)).
- The MCP layer may combine several API calls into one tool, trim responses and format them for an agent. That is presentation, not capability.

### Why a separate FastMCP service calling API v3

- **No database access.**
  - The service has no database credentials, so it can only use API v3, and it can't drift from the API.
  - A gap in API v3 shows up as a missing tool, which pushes the fix into the API.
  - Auth, permissions, validation and throttling all come from API v3. Business organization and team permissions apply with no extra work.
- **It can't take down the main app.**
  - Agent traffic runs in its own process, so a burst of tool calls, or a bug in the MCP server, doesn't use up Django web workers.
  - It starts as another process on the existing web instances. If its load grows, we can move it to its own instances.
- **Async, with newer Python tools.**
  - FastMCP runs on asyncio, so waiting on API v3 is cheap.
  - Composite tools can make several API calls, and `wait_for_build` can wait for minutes, without blocking a worker.
  - The service isn't tied to the Python version or dependencies of the Django app.
- **Easy to iterate.**
  - It's a small codebase with no Django and no database, so changes and tests are quick.
  - It runs locally against any API v3 instance.
- **Dogfooding.** We use API v3 the same way our users do, so its rough edges become visible to us.
- **The costs.**
  - A new process to deploy and monitor.
  - An extra network hop per API call.
  - With OAuth, the authorization server (Django) and the MCP server live on different hosts. This is supported by the MCP spec. See the token audience note in [OAuth, for chat clients](#oauth-for-chat-clients).

### Alternatives considered

- **Inside Django, reusing API v3 serializers and querysets.** Rejected: the tools would reimplement view logic, and that drifts over time.
- **Inside Django, dispatching requests to API v3 viewsets.** Keeps the same code path but skips HTTP-level middleware and limits. It's also easy to bypass with a quick ORM shortcut.
- **Inside Django, calling its own API over HTTP.** Rejected: every tool call would hold two web workers.
- **django-mcpz instead of FastMCP.** It's a good fit for tools that run inside Django, as in the internal AI support specs. Once the tools call API v3, it brings the problems above: it's synchronous, it shares web workers, and the ORM is one import away.

## API v3 parity work

- Dashboard settings versus API v3 today. Each row becomes an area of `configure_project` once API v3 supports it.

  | Dashboard area | API v3 today |
  | --- | --- |
  | General and advanced settings | Yes, `PATCH` on the project |
  | Versions | Edit only, no create |
  | Redirects | Yes |
  | Environment variables | Create and delete, no edit |
  | Subprojects | Create and delete |
  | Translations | Read only |
  | Automation rules | No |
  | Domains | No |
  | Integrations (incoming webhooks) | No |
  | Outgoing webhooks | No |
  | Email notifications | No |
  | Maintainers | No |
  | Addons | No |
  | Search settings | No |
  | API tokens | No |
  | Traffic and search analytics | No |
- Onboarding needs first:
  - listing and syncing remote repositories;
  - creating a direct upload project, since project creation requires a repository and doesn't accept `is_direct_upload`;
  - creating a project token.
- Build triage needs:
  - build commands and their output, read from cold storage for old builds;
  - a filter on builds by pull request number;
  - a filter on projects by repository URL.
- An OpenAPI schema. It's useful for the MCP tool descriptions, generated clients, and the docs.
- Pagination:
  - Every list endpoint is paginated.
  - Add `max_limit`.
  - Stop mutating the shared `LimitOffsetPagination.default_limit` in `readthedocs/api/v3/views.py`.
- Compact responses for agents. Open: a `fields` or `expand` query parameter in API v3, or trimming in the MCP layer.
- Accept `Authorization: Bearer` next to `Token`, for OAuth access tokens.

## Authentication and permissions

### Token model

- Today, `RTDToken` supports only project-scoped tokens with the `project:upload` permission, and only the upload endpoint accepts them.
- Expand it to support:
  - user-scoped tokens;
  - more permissions, such as `projects:create` and `project:write`;
  - all API v3 endpoints.

### User-scoped token

- Permissions for onboarding: `projects:create` and `remote_repositories:read`. Open: whether `remote_repositories:sync` is a separate permission.
- Caveats:
  - Reading remote repositories reveals the names of the user's private repositories.
  - Project creation needs a rate limit or cap.

### Project token permissions

- New permissions: `project:read` and `project:write`. These follow the naming of the existing `project:upload`.
- `project:write` covers every setting of the project, so the docs say so.
- Later: finer permissions per area, such as `redirects:write` or `env:write`.

### From a user token to a project token

- After `onboard_project` creates a project, the agent continues with a token scoped to that project.
- Open: does project creation return a project token, or is there a separate endpoint to create one?

### OAuth, for chat clients

```{note}
Some parts of OAuth are not fully clear to me yet:

- how Django creates and authenticates the token;
- how the token is passed from the Django app to the FastMCP process.

We'll clarify these with a spike before committing to this section.
```

- django-oauth-toolkit is the end goal. The prototype shows it covers the MCP auth spec.
- The proof of concept may start with an API token sent as a header, which already works in coding agents. Chat clients come with OAuth.
- OAuth scopes map onto the same `RTDToken` permissions.
- The authorization server runs in Django, on the dashboard domain. The MCP server publishes protected resource metadata that points to it.
- Token audience:
  - The MCP spec forbids passing a token through to an upstream API when the token wasn't issued for that API.
  - Proposal: tokens issued for the MCP resource also carry the API v3 audience. We own both, and they share one authorization server.
  - The MCP server checks the audience before forwarding the token.
  - This needs the security review.
- Work needed:
  - a consent screen, with a warning for unverified clients;
  - a "Connected apps" page to review and revoke access;
  - a policy for client registration: Dynamic Client Registration or Client ID Metadata Documents.

### Read the Docs for Business

- Works through API v3, which already applies organization and team permissions.
- Later: a maximum token lifetime for organizations using SSO, and audit log entries for agent actions.

## MCP server design

- Stack:
  - Python with FastMCP, served by uvicorn. It starts from Eric's `rtd_mcp.py`.
  - Runs as another process on the existing web instances, next to Django. It can move to its own instances later.
- Transport: stateless Streamable HTTP, with no sticky sessions.
- Configuration: the API v3 base URL, which selects Community or Business.
- Auth:
  - The token from `Authorization: Token` or `Bearer` is forwarded to API v3.
  - No token means a 401, with a pointer to the protected resource metadata.
- Task-shaped tools:
  - `onboard_project` handles both kinds of project:
    - Built on Read the Docs: finds the repository, creates the project, returns a suggested `.readthedocs.yaml` for the agent to commit, triggers the first build and reports the result.
    - Direct upload: creates the project without a repository, creates a project token with `project:upload`, and returns the GitHub Action snippet and the CLI command.
  - `get_project_settings` returns every setting the dashboard shows, grouped by area, in one call.
  - `configure_project` changes, adds or removes any of those settings:
    - It takes the desired state for one or more areas. For example, "add a domain and an automation rule that activates new tags".
    - It reads the current state, applies only the difference through API v3, and returns what changed.
    - With `dry_run`, it returns the planned changes without applying them, so the agent can confirm them with the user first.
    - It covers every area in the table under [API v3 parity work](#api-v3-parity-work), and grows as API v3 does.
  - `diagnose_failed_build` returns the failing command, the tail of its output and the error notifications.
  - `wait_for_build`.
- Basic tools:
  - `list_projects`, with a filter by repository URL;
  - `list_versions`;
  - `list_builds`, `get_build` and `trigger_build`.
- Environment variable values are never returned, by any tool.
- Resources:
  - the config file schema;
  - guidance for writing a config file.
- Tool annotations: `readOnlyHint` and `destructiveHint`, which make the client ask before an action.
- Output caps: a maximum size per response with a clear "truncated" marker. Build output is cut to its tail.

## Security

```{note}
Security isn't my area of expertise. This section is a starting point and needs a more in-depth review.
```

- Prompt injection:
  - Build output comes from code the project's maintainers control. Its risk is the same as any file in their repository, so it doesn't block any feature, including the build fix loop.
  - It still isn't trusted:
    - Tool results mark build output as data, not instructions.
    - Scoped tokens limit what a misled agent can do.
    - The client still asks before destructive actions.
  - Builds of pull requests from forks run someone else's code, so their output is riskier. Tool results say which build a pull request from a fork produced.
- Destructive actions: tools carry `destructiveHint`, so the client asks before running them.
- Secrets: environment variable values are never returned.
- Throttling:
  - API v3 throttles apply to every call, per user or token. This matters because hosted clients share IP addresses.
  - Composite tools make several API calls each, so they can hit the 60/min limit. Open: a higher limit for MCP traffic, or fewer calls per tool.
- Cloudflare:
  - Agent traffic (JSON POSTs from datacenter IPs) looks like what our bot rules block. Add an exception for the MCP host and test from real clients.
  - Calls from the MCP server to API v3 come from our own IP addresses. Open: route them through the public URL or an internal one.
- Auditing: log each tool call with the token, the user, the project, and the client name taken from the User-Agent header.

## Uploads and the CLI

- A remote MCP server can't read local files, so uploads stay in the CLI.
- The MCP server sets up the project, and the CLI moves the files. Coding agents, like Claude in VS Code, have a shell and can run the CLI themselves.
- Uploading from a local build, without CI:
  1. The agent calls `onboard_project` for a direct upload project, and gets a project token with `project:upload`.
  2. The agent builds the docs locally, or uses the build that's already there.
  3. The agent runs the CLI with the token in `READTHEDOCS_TOKEN`: `uvx --from readthedocs-upload readthedocs upload --project-slug <slug> --html _build/html`.
  4. Later, the user moves to the GitHub Action with the same token, stored as a repository secret.
- Chat clients:
  - Some have a sandbox that runs commands, such as claude.ai with code execution. There, the agent could clone the repository, build the docs and upload them with the CLI.
  - This depends on the sandbox's network settings, which often block our API and upload URLs by default. Private repositories also need credentials.
- Open: a token returned by a tool ends up in the agent's conversation. Should these tokens expire soon by default, or should the user create the token in the dashboard and export it themselves?

## Reader MCP

```{note}
The reader MCP is covered in a separate design document.
```

- How it differs from the maintainer MCP:
  - It's anonymous.
  - It's served from docs domains.
  - It handles untrusted content.
- Code for throttling, logging and output caps is shared between the two servers.

## Distribution

- From the first public release, we publish snippets to add the server by URL: Claude Code, Cursor, VS Code, Codex, and claude.ai custom connectors (once OAuth is available).
- Docs:
  - A user docs page for the MCP server.
  - The MCP server docs page replaces the agent skills page.

```{note}
Future work, not planned for now: listing the server in the Claude Connectors Directory and the OpenAI Plugins Directory.

- Users would find Read the Docs in the app's catalog and connect with one click, without knowing the URL.
- We submit the server, and each company reviews it.
- They require a privacy policy that covers the endpoint, accurate tool annotations and a production HTTPS address.
- One-click connections can't take a pasted token, so this needs OAuth first.
```

## Local development and testing

- Run the MCP service locally against the dev instance's API v3 (`devthedocs.org`).
- Connect to it with:
  - the MCP Inspector;
  - Claude Code;
  - VS Code.
- claude.ai needs a public HTTPS tunnel, such as cloudflared or ngrok:
  - `cloudflared tunnel --url http://localhost:<port>` works without an account.
  - With OAuth, the Django app needs a tunnel too. claude.ai's servers fetch the OAuth metadata and exchange the token themselves.

## Implementation and rollout

Each step is a separate pull request, or a small set of them. Each one deploys on its own and leaves the product in a working state.

1. **API v3 groundwork.** No visible change for users.
   - Pagination: add `max_limit` and fix the global `default_limit`.
   - API v3 endpoints accept `RTDToken`.
2. **User-scoped token.**
   - The `projects:create` and `remote_repositories:read` permissions.
   - A dashboard UI to create these tokens.
   - Result: onboarding works from the API alone, with a restricted token.
3. **API v3 onboarding gaps.**
   - Remote repository sync.
   - Creating direct upload projects.
   - Creating a project token from a user token.
   - Filtering projects by repository URL.
4. **MCP service, unannounced.**
   - Deployed as a new process on the web instances, with routing, DNS, a health check and error reporting.
   - Uses the API token sent as a header.
   - Ships `onboard_project`, `get_project_settings`, `configure_project` and the basic tools.
   - `configure_project` starts with the areas API v3 already covers: general settings, versions, redirects, environment variables and subprojects.
   - We use it on our own projects first.
5. **Public beta for coding agents.**
   - The user docs page and the add-by-URL snippets.
   - The skills are deprecated.
   - Throttle tuning, the Cloudflare exception, and audit logging.
6. **Project token permissions.**
   - The `project:read` and `project:write` permissions.
   - Project tokens with `project:write` can use `configure_project`.
7. **Build fix loop.**
   - API v3: build commands and output ([#12794](https://github.com/readthedocs/readthedocs.org/issues/12794)), and a filter by pull request number.
   - MCP: `diagnose_failed_build` and `wait_for_build`.
8. **OAuth with django-oauth-toolkit.**
   - API v3 accepts OAuth access tokens.
   - The consent screen and the "Connected apps" page.
   - Result: claude.ai and ChatGPT work as custom connectors.
9. **Read the Docs for Business.**
   - Verify organization and team permissions.
10. **Ongoing parity.**
    - Add the missing API v3 endpoints one area at a time: automation rules, domains, webhooks, and so on.
    - Each one ships as a new area of `configure_project`.
    - This step is done when every row in the parity table says "Yes".

### Proof of concept scope

- Steps 2 to 4 on Read the Docs Community, in the dev environment.
- The goal: onboard a project from Claude Code or VS Code using only a restricted token.

## Open questions

- Hostname: `mcp.readthedocs.org`, or a path on the dashboard domain routed to the service?
- Does the MCP service live in its own repository?
- Is the token audience approach acceptable to the security review?
- Is `configure_project` one tool for every area, or one tool per area?
  - One tool keeps the tool list short, but its input schema grows large, and it always carries `destructiveHint`.
  - One tool per area lets read-only and additive changes skip the confirmation prompt.
- Should project creation return a project token, or should a separate endpoint create one?
- Is `remote_repositories:sync` a separate permission?
- How do we return compact responses for agents: query parameters in API v3, or trimming in the MCP layer?
- For OAuth: what is our client registration policy, and what does the consent screen say about unverified clients?
