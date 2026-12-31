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

## Implementer's calls

- Scope is project settings only. Left out on purpose because API tokens have full access and never expire:
  project maintainers and invitations, project API tokens, organization owners, teams and members,
  and account settings. Also left out: search and traffic analytics reports, removing the HTML of an
  inactive version, changing a subproject alias, the advertising opt-out, and the integration and
  webhook exchange logs.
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
- Environment variables can be updated with PATCH, which the dashboard can't do.
  A client that deletes and creates again loses the variable when the create fails, and the value can't be read back.
- `git_checkout_command` is refused on direct upload projects, as the dashboard form drops it.
  The other build settings the form drops are still accepted there, as on main.

## Known gaps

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
