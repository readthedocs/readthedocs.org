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
  - While it runs on the same web instances, this is process isolation, not host isolation: it still shares CPU and memory.
- **Async, with newer Python tools.**
  - FastMCP runs on asyncio, so waiting on API v3 is cheap.
  - Composite tools can make several API calls, and `wait_for_build` can wait for minutes, without blocking a worker.
  - The service isn't tied to the Python version or dependencies of the Django app.
    - This holds only if it has its own repository and image. See [Open questions](#open-questions).
- **Easy to iterate.**
  - It's a small codebase with no Django and no database, so changes and tests are quick.
  - It runs locally against any API v3 instance.
- **Dogfooding.** We use API v3 the same way our users do, so its rough edges become visible to us.
- **The costs.**
  - A new process to deploy and monitor.
  - An extra network hop per API call.
  - Every API v3 call from the service comes from our IP addresses, so IP-based limits count all MCP users together. API v3 must always see the user's token, and throttle by token.
  - With OAuth, the authorization server (Django) and the MCP server live on different hosts. This is supported by the MCP spec. See the token audience note in [OAuth, for chat clients](#oauth-for-chat-clients).

### Alternatives considered

- **Inside Django, reusing API v3 serializers and querysets.** Rejected: the tools would reimplement view logic, and that drifts over time.
- **Inside Django, dispatching requests to API v3 viewsets.** Keeps the same code path but skips HTTP-level middleware and limits. It's also easy to bypass with a quick ORM shortcut.
  - An import-linter rule could ban ORM imports in the MCP module, but that is a convention, not a boundary.
- **Inside Django, calling its own API over HTTP.** Rejected: every tool call would hold two web workers.
- **django-mcpz instead of FastMCP.** It's a good fit for tools that run inside Django, as in the internal AI support specs. Once the tools call API v3, it brings the problems above: it's synchronous, it shares web workers, and the ORM is one import away.

## API v3 parity work

- Dashboard settings versus API v3 today. Rows marked with † are not settings. Proposal: they don't become an area of `configure_project`.

  | Dashboard area | API v3 today |
  | --- | --- |
  | General and advanced settings | Yes, `PATCH` on the project |
  | Pull request builds | Partly: `external_builds_enabled`, plus `external_builds_privacy_level` on Business. No build overview comment or pull request notification settings |
  | Versions | List and edit. No create, and no delete of the HTML |
  | Redirects | Yes |
  | Environment variables | List, create and delete. No edit |
  | Subprojects | List, create and delete. No edit |
  | Translations | List only |
  | Automation rules | No |
  | Domains | No |
  | Integrations (incoming webhooks) | No |
  | Outgoing webhooks | No |
  | Email notifications | No. The existing notifications endpoints are for in-app notifications, not email recipients |
  | Maintainers † | No |
  | Addons | No |
  | Search settings | No |
  | Advertising | No |
  | API tokens † | No |
  | Traffic and search analytics † | No |
  | Project deletion † | No |
- Organizations and teams: on Community, `/organizations/` is only a parent for nested notifications and teams, and teams are list only. Business overrides the organization endpoints. On Business, temporary access and SSH keys are dashboard-only too.
- Onboarding needs first:
  - Syncing remote repositories with a new API v3 endpoint. API v3 can list them, but only API v2 can sync them (`/api/v2/jobs/sync-remote-repositories/`).
  - Creating a direct upload project, since project creation requires a repository and doesn't accept `is_direct_upload`. The setup the dashboard import does for these projects has to move out of the view so the API can reuse it.
  - Creating a project token (today only the dashboard and the admin create them).
  - A way to create a project without triggering a build. Today creation triggers the first build, which fails if the config file isn't committed yet.
- Build triage needs:
  - build commands and their output, read from cold storage for old builds;
  - a filter on builds by pull request number;
  - a filter on projects by repository URL.
- Build endpoints, including triggering a build, use the polling throttle: 120 per minute per user, 30 per minute anonymous. A token request counts as anonymous today.
- The existing build notifications already carry the error messages.
- An OpenAPI schema. It's useful for the MCP tool descriptions, generated clients, and the docs.
  - Nothing generates a schema today. drf-spectacular is the usual choice; the flex-fields and settings override serializers will need annotations.
- Pagination:
  - Every list endpoint is already paginated, with no upper limit: `?limit=100000` works today.
  - Add `max_limit`.
  - Stop mutating the shared `LimitOffsetPagination.default_limit` in `readthedocs/api/v3/views.py`. It's harmless today because it equals `PAGE_SIZE`, but it changes DRF's class for every view.
- Compact responses for agents. API v3 already uses drf-flex-fields, so `expand` exists and `fields`/`omit` work where the serializer supports them. Open: see [Open questions](#open-questions).
- Accept `Authorization: Bearer` next to `Token`, for OAuth access tokens.

## Authentication and permissions

### Token model

- Today, `RTDToken` supports only project-scoped tokens with the `project:upload` permission, and only the upload endpoint accepts them.
  - The upload endpoints also accept the user's full-access token.
  - `RTDTokenAuthentication` authenticates as an anonymous user. Every API v3 view checks `request.user`, so accepting the token isn't enough: each view has to say which token permission it needs, per method.
  - It writes `last_used_at` on every request. That's fine for uploads, but not for MCP traffic. Update it only when it's older than a few minutes.
- Expand it to support:
  - user-scoped tokens;
  - more permissions, such as `projects:create` and `project:write`;
  - all API v3 endpoints.
- Throttling: a token request is anonymous to DRF, so it falls under the anonymous limit of 5 per minute, per IP. API v3 needs the per-token throttle the upload endpoints already use.
- Naming: the existing permission is singular (`project:upload`) and the new user permissions are plural (`projects:create`). Pick one convention.

### User-scoped token

- Permissions for onboarding: `projects:create` and `remote_repositories:read`. Open: see [Open questions](#open-questions).
- Caveats:
  - Reading remote repositories reveals the names of the user's private repositories.
  - Project creation needs a rate limit or cap.
  - Needs a migration: today the model stores only project tokens.
  - Proposal: it authenticates as the user, and a default-deny check limits it to its permissions. Without that check it would be a full-access token.
  - Onboarding also needs to read and trigger builds on the new project. Open: see [Open questions](#open-questions).

### Project token permissions

- New permissions: `project:read` and `project:write`. These follow the naming of the existing `project:upload`.
- `project:write` covers every setting of the project, so the docs say so.
  - It excludes maintainers, tokens, and deleting or transferring the project. Otherwise a token could grant itself more access or outlive its revocation.
- Later: finer permissions per area, such as `redirects:write` or `env:write`.

### From a user token to a project token

- After `onboard_project` creates a project, the agent continues with a token scoped to that project.
- A token can only create tokens with a subset of its own permissions, for projects it can manage.
  - Proposal, if tools return tokens: they expire by default and record the token that created them, so revoking it revokes them. This needs a new field.
- Open: see [Open questions](#open-questions).

### OAuth, for chat clients

```{note}
Some parts of OAuth are not fully clear to me yet:

- how Django creates and authenticates the token;
- how the token is passed from the Django app to the FastMCP process.

We'll clarify these with a spike before committing to this section.
```

- django-oauth-toolkit is the likely base. It isn't a dependency today. Its docs describe audience binding (RFC 8707), server metadata, Dynamic Client Registration and Client ID Metadata Documents, but some of these may be only in unreleased versions. The spike confirms what a released version covers.
- The proof of concept may start with an API token sent as a header, which already works in coding agents. Chat clients come with OAuth.
- OAuth scopes map onto the same `RTDToken` permissions.
  - `RTDToken` and the toolkit's access token are different models, so both need one `has_permission` interface.
- OAuth grants belong to a user. Open: see [Open questions](#open-questions).
- The authorization server runs in Django, on the dashboard domain. The MCP server serves the protected resource metadata (RFC 9728), not Django. It points to the authorization server.
- Token audience:
  - The MCP spec requires the MCP server to accept only tokens issued for itself, and forbids passing tokens through to another API.
  - Proposal: tokens issued for the MCP resource also carry the API v3 audience. We own both, and they share one authorization server. API v3 checks that its audience is present.
  - Forwarding the token is still passthrough in the sense of the spec. The alternative is token exchange (RFC 8693): the MCP server swaps the token for a short-lived API v3 token. It's custom work in django-oauth-toolkit.
  - The MCP server has no database, so it checks the audience with JWT access tokens or by introspection against Django.
  - This needs the security review.
- Work needed:
  - a consent screen, with a warning for unverified clients;
  - a "Connected apps" page to review and revoke access;
  - Proposal: client registration with Client ID Metadata Documents first, which the spec recommends. Dynamic Client Registration only if a client we target needs it, which the spec keeps only for backwards compatibility. Fetching client metadata URLs needs SSRF protection;
  - exact `redirect_uri` matching and PKCE.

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
  - No token, or an invalid one, gets a 401 with `WWW-Authenticate: Bearer resource_metadata="<url>"`. A token without the permission gets a 403 with `insufficient_scope`.
- Task-shaped tools:
  - `onboard_project` handles both kinds of project:
    - Built on Read the Docs: finds the repository, creates the project, returns a suggested `.readthedocs.yaml` for the agent to commit, triggers the first build and reports the result. Creation must skip the automatic first build, which would run before the config file is committed.
    - Direct upload: creates the project without a repository, creates a project token with `project:upload`, and returns the GitHub Action snippet and the CLI command. It depends on the open question on tokens returned by tools. See [Open questions](#open-questions).
  - `get_project_settings` returns every setting the dashboard shows, grouped by area, in one call.
  - `configure_project` changes, adds or removes any of those settings:
    - It takes the desired state for one or more areas. For example, "add a domain and an automation rule that activates new tags".
    - It reads the current state, applies only the difference through API v3, and returns what changed.
    - With `dry_run`, it returns the planned changes without applying them, so the agent can confirm them with the user first.
    - It covers every row without † in the table under [API v3 parity work](#api-v3-parity-work), and grows as API v3 does.
    - Leaving an item out of the desired state doesn't delete it. Removals are explicit.
    - Environment variable values can't be read back, so given values are always written. This needs an edit endpoint first, since delete then create can lose the value.
    - On partial failure, it reports what it applied, what failed and what it skipped.
    - API v3 has no `If-Match`, so a change in the dashboard between `dry_run` and applying isn't detected.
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
- Tool annotations: `readOnlyHint` and `destructiveHint`. The spec defaults `destructiveHint` to true, so read tools set `readOnlyHint` explicitly. Hints are advisory: the client may skip the prompt, so token scopes and `dry_run` are the real controls.
- Versioning: tool names and input schemas only grow. Removals are deprecated first. The server declares `listChanged` in its tools capability and sends `notifications/tools/list_changed` when tools change.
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
  - Other tool results can carry attacker text too, such as pull request titles or version names. All tool results are wrapped as data.
- Destructive actions: tools carry `destructiveHint`, so the client asks before running them. Hints are advisory, so the token scope is the boundary.
- Secrets: environment variable values are never returned.
- Throttling:
  - API v3 throttles apply to every call, per user or token. This matters because hosted clients share IP addresses.
  - Composite tools make several API calls each, so they can hit the 60/min limit. Open: see [Open questions](#open-questions).
  - Expensive tools, such as `trigger_build` and `onboard_project`, get their own limits, and `wait_for_build` gets a concurrency limit per user.
  - Triggering a build needs its own throttle class.
- Cloudflare:
  - Agent traffic (JSON POSTs with a token, from datacenter IPs) may trip our bot rules. Confirm the rules with ops, add an exception for the MCP host, and test from real clients.
  - Calls from the MCP server to API v3 come from our own IP addresses. Open: see [Open questions](#open-questions).
- Auditing: log each tool call with the token ID (never the token), the user, the project, and the client name from the User-Agent header. Redact `Authorization` headers in access logs and error reports. Forward a request ID to API v3 so one tool call can be traced in both logs.
- Tokens in the conversation: a token a tool returns is stored in the chat and possibly the provider's logs. Proposal: it has the narrowest scope, a short expiry, and a link to revoke it. See [Open questions](#open-questions).
- Private repository names: `remote_repositories:read` is never a default scope, and the consent screen names it.
- Revocation: revoked tokens stop working right away. The MCP server doesn't cache a token's validity for more than a few seconds.

## Uploads and the CLI

- A remote MCP server can't read local files, so uploads stay in the CLI.
- The MCP server sets up the project, and the CLI moves the files. Coding agents, like Claude in VS Code, have a shell and can run the CLI themselves.
- Uploading from a local build, without CI:
  1. The agent calls `onboard_project` for a direct upload project, and gets a project token with `project:upload`.
  2. The agent builds the docs locally, or uses the build that's already there.
  3. The agent runs the upload client with the token, as described in [Upload client](upload-client.rst): `RTD_TOKEN=<token> uvx readthedocs-cli upload --project-slug <slug> --html-dir _build/html`.
  4. Later, the user moves to the GitHub Action with the same token, stored as a repository secret.
- Chat clients:
  - Some have a sandbox that runs commands, such as claude.ai with code execution. There, the agent could clone the repository, build the docs and upload them with the CLI.
  - This depends on the sandbox's network settings, which often block our API and upload URLs by default. Private repositories also need credentials.
- Open: see [Open questions](#open-questions).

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
  - The MCP server docs page replaces the agent skills page. Open: see [Open questions](#open-questions).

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
   - A default-deny check for tokens: each API v3 view says which token permission it needs per method. A test fails when a view doesn't.
   - API v3 accepts `RTDToken`, throttled per token.
   - `last_used_at` is written at most every few minutes.
2. **User-scoped token.**
   - The `projects:create` and `remote_repositories:read` permissions.
   - A dashboard UI to create these tokens.
   - A migration for user-scoped tokens.
   - The templates live in ext-theme and ship first.
   - The `tokens:create` permission, or creator scope (see [Open questions](#open-questions)).
   - Result: onboarding works from the API alone, with a restricted token.
3. **API v3 onboarding gaps.**
   - Remote repository sync.
   - Creating direct upload projects.
   - Creating a project token from a user token.
   - Filtering projects by repository URL.
   - Creating a project without the first build.
4. **MCP service, unannounced.**
   - Deployed as a new process on the web instances, with routing, DNS, a health check and error reporting.
   - Uses the API token sent as a header.
   - Ships `onboard_project`, `get_project_settings`, `configure_project` and the basic tools.
   - `configure_project` starts with the areas API v3 already covers: general settings, versions, redirects, environment variables and subprojects.
   - An OpenAPI schema for API v3, used for the tool descriptions.
   - We use it on our own projects first.
5. **Public beta for coding agents.**
   - Needs step 6 first, or a full-access token. Open: see [Open questions](#open-questions).
   - The user docs page and the add-by-URL snippets.
   - The skills are deprecated. Timing: see [Open questions](#open-questions).
   - Throttle tuning, the Cloudflare exception, and audit logging.
6. **Project token permissions.**
   - The `project:read` and `project:write` permissions.
   - Project tokens with `project:write` can use `configure_project`.
7. **Build fix loop.**
   - API v3: build commands and output ([#12794](https://github.com/readthedocs/readthedocs.org/issues/12794)), and a filter by pull request number.
   - Old build output comes from cold storage, which has a cost.
   - MCP: `diagnose_failed_build` and `wait_for_build`.
8. **OAuth with django-oauth-toolkit.**
   - API v3 accepts OAuth access tokens with `Authorization: Bearer`.
   - The consent screen and the "Connected apps" page.
   - Result: claude.ai and ChatGPT work as custom connectors.
9. **Read the Docs for Business.** Checked in every step, not only here:
   - Verify organization and team permissions.
   - Project endpoints and serializers have Business overrides, so API changes need a matching change there.
   - A project token is anonymous, so querysets must be token-aware to show private projects.
   - Project creation needs an organization.
10. **Ongoing parity.**
    - A test maps every dashboard view to an API v3 endpoint or an exemption, and fails on a new view without one.
    - Add the missing API v3 endpoints one area at a time: automation rules, domains, webhooks, and so on.
    - Each one ships as a new area of `configure_project`.
    - Stable error codes in API v3.
    - This step is done when every row says "Yes", or the rows marked † are left out (see [Open questions](#open-questions)).

### Proof of concept scope

- Steps 2 to 4 on Read the Docs Community, in the dev environment.
  - It needs the token parts of step 1 first.
- The goal: onboard a project from Claude Code or VS Code using only a restricted token.

## Observability

- Per-tool metrics: calls, latency, errors, and API calls per tool.
- Error reporting for the service.
- Log keys follow the existing names: `project_slug`, `user_username`, `token_id`.
- Errors: API v3 needs stable error codes, so agents act on codes, not on translated messages. The MCP server doesn't forward `Accept-Language`.

## Open questions

- Hostname: `mcp.readthedocs.org`, or a path on the dashboard domain routed to the service?
- Does the MCP service live in its own repository?
- Token audience: a second audience accepted by API v3, or token exchange (RFC 8693)? Either needs the security review.
- Is `configure_project` one tool for every area, or one tool per area?
  - One tool keeps the tool list short, but its input schema grows large, and it always carries `destructiveHint`.
  - One tool per area lets read-only and additive changes skip the confirmation prompt.
  - A third option: one tool that takes explicit operations (add, update, remove) per area, with `dry_run`. Removals stay explicit and additive changes skip the prompt.
- Does project creation return a project token, or does a separate endpoint create one? Does that need `tokens:create`, or is creator scope enough?
- Do maintainers, tokens, analytics and deletion count for parity, or only settings?
- Is `remote_repositories:sync` a separate permission?
- Composite tools can hit the API v3 limit of 60 calls per minute: a higher limit for MCP traffic, or fewer calls per tool?
- Do calls from the MCP server to API v3 go through the public URL or an internal one?
- Compact responses: extend flex-fields to every API v3 serializer, or trim in the MCP layer?
- Is the client registration proposal acceptable? What does the consent screen say about unverified clients?
- Do OAuth grants pick projects on the consent screen, or cover every project the user manages?
- Should tokens returned by a tool expire soon by default, or should the user create the token in the dashboard and export it?
- Does the public beta wait for `project:write` (step 6), so agents never need a full-access token?
- When are the skills deprecated: with the beta, or after OAuth, since skills also work without network access?
