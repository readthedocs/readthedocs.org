# API v3 dashboard parity

Pull requests: the first one (this branch, `claude/api-v3-dashboard-parity`).

## What it is

API v3 endpoints for the project settings that were only available in the dashboard,
so clients that talk only to API v3 (the planned MCP server and the CLI) can manage a project.
It covers custom domains, email notifications, webhooks, Git integrations, automation rules,
addons configuration, adding and removing translations, and cancelling a build.

## Decisions

### Eric

- API v3 should reach parity with what the dashboard can do, so the MCP server can be built on top of it.
- The work ships as a small base pull request plus one per area (domains, notifications,
  integrations, automation rules, addons), each stacked on the base (2026-12-30). Eric picked this
  over one 2,200-line pull request so reviews stay at 15 to 20 minutes and can be shared out;
  it also matches "one area at a time" in the MCP design doc (readthedocs.org#13563).
- Deleting a project is not in the API for now (2026-12-30). API tokens have full access and never
  expire, so a leaked token or a confused agent could delete every project a user administers.
  It was built and removed; Eric picked "Leave delete out for now" over requiring the slug in the
  body or shipping it as is. It can come back once tokens can be read-only or expire.
- Read the Docs for Business is fully supported: "Yea fully support business. Why wouldn't we?"
  (2026-12-30). Every area has to pass under the Business settings too.

## Implementer's calls

- Left out on purpose because API tokens have full access and never expire:
  project API tokens and account settings.
- Project maintainers and their invitations are on `claude/api-v3-parity-maintainers`, stacked on
  the organizations branch because it reuses the token check and the invitation views. They return
  404 when organizations are enabled, where the dashboard hides the Maintainers page.
- Organization teams, team members, owners and pending invitations live on the branch
  `claude/api-v3-parity-organizations`, stacked on the base. Only organization owners can use them,
  like the dashboard. Adding a person goes through the dashboard forms, so someone outside the
  organization gets an invitation and is never added directly.
- Requests that change who has access are refused when they use the user's API token
  (`NoUserTokenToGrantAccess`): that token has full access and never expires. They work with a
  session, and scoped tokens will replace the check. The token plan and this work both recommend
  this; Eric has not confirmed it yet (see "Open questions").
- Domains and translations are validated by the dashboard forms (`DomainForm`, `TranslationForm`)
  from inside the serializers, so the DNS checks, limits and translation rules are the same in both.
  The other resources have plain serializers because their forms take text areas and comma separated values.
- Webhook and integration secrets are returned to project admins, like the dashboard shows them.
  They can't be set through the API.
- A webhook created without `payload` gets the dashboard form's default, and an automation rule
  sent with only `version_match_pattern` is saved as `custom-match`. Both came out of the usability
  review (https://claude.ai/artifact/C7wHsCjqpT1fQK9bstp6CC), which also lists the security findings.
- Updates return 204 and deletes return 204, like the existing API v3 endpoints.
- No new entries in the project `_links`: the project JSON is compared in full by tests here and in
  readthedocs-corporate, and adding links would need a companion change there.
- GitHub App integrations are listed but can't be deleted or synced (403), the dashboard returns 404.
- Automation rule priority is read-only, the `move` action changes it, as in the dashboard.

## Open questions

- Should the endpoints that grant access (team members, owners, team projects) refuse the old
  full-access user token and only accept a scoped token once those exist? The token plan
  recommends it; Eric has not answered.

## Known gaps

- Organizations: the Business-only `auto_join_email_users` team field is not in the API.
  Updating an organization is served by the organization view in readthedocs-corporate
  (branch `claude/api-v3-parity-organizations` there); this repository only has its serializer.

- `PATCH /projects/<slug>/` doesn't expose `search_indexing_enabled` and `n_consecutive_failed_builds`,
  the dashboard only shows them in some states.
- `show_build_overview_in_comment` is accepted for any project, the dashboard only shows it for GitHub App projects.

## Map of the code

- `readthedocs/api/v3/views.py`: `ProjectResourceViewSetMixin` is the base for the new admin-only
  resources nested under a project. `addons`, `destroy` and `cancel` are on the existing projects and builds viewsets.
- `readthedocs/api/v3/serializers.py`: new serializers are at the end. `raise_form_errors` turns
  dashboard form errors into API errors.
- `readthedocs/api/v3/urls.py`: routes. readthedocs-corporate reuses this router, so the endpoints exist on both sites.
- `readthedocs/api/v3/tests/test_project_settings.py`: tests for everything above.
- `docs/user/api/v3.rst`: reference docs.

## Traps

- Test fixtures create projects with a fixed id, which skips creating the `AddonsConfig`; tests create it.
- The test project plan allows 2 custom domains.

## How to check

```bash
tox -e py314 -- -k "test_project_settings" --reuse-db --nomigrations
```
