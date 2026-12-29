# Project chooser

Pull requests: readthedocs.org (this one), ext-theme (template `projects/project_choose.html`).

## What it is

`/dashboard/choose/<url_name>/` sends a logged in user to a page of one of their projects,
so docs and support replies can link to a project page without knowing the project.
It is the project version of the organization chooser at `/organizations/choose/<url_name>/`.
With one project the user is redirected, otherwise they pick from a list.

## Decisions

### Eric

- Build a project chooser like the organization chooser (2026-12-29).
  Support templates must work without editing, and project pages had no generic link.

## Implementer's calls

- Lists every project the user belongs to (`Project.objects.for_user`), ordered by name, with no filter or pagination.
- A URL name that doesn't exist, or doesn't take only `project_slug`, returns 404.
- `next_querystring` is passed along, as in the organization chooser.

## Known gaps

- No search for users with many projects.
- Nothing links to it yet: docs and support templates can start using it once it is deployed.

## Map of the code

- `readthedocs/projects/views/private.py`: `ChooseProject`.
- `readthedocs/projects/urls/private.py`: `projects_choose`, added last.
- `readthedocs/projects/tests/test_views.py`: `TestChooseProject`.

## Traps

- A project with the slug `choose` exists on Community.
  The URL pattern is last in the file so that project's own pages (`/dashboard/choose/edit/`) still resolve.

## How to check

- `tox -e py314 -- -k TestChooseProject --reuse-db --nomigrations`
- Log in and open `/dashboard/choose/projects_edit/` with one project and with several.
