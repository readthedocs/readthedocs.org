# llms.txt for our own docs

Pull requests: #13631

## What it is

Every version of the user docs publishes `llms.txt` and a Markdown version of each page, built by the `sphinx-llm` extension.

## Decisions

### Eric

- The user docs page about the platform feature (`docs/user/reference/llms-txt.rst`) changes in its own pull request.
- Our docs get their own `llms.txt` for each version (accepted Claude's proposal).
  This replaced a redirect to the root `llms.txt`, which would send every version to the same file.
- `llms.txt` is generated from all pages, and the change stays minimal (accepted Claude's proposal).
  A hand-written list has to be maintained and goes stale without a warning.

## Implementer's calls

- One root file only (`llms_txt_nested_enabled = False`), so every page points to the same index.
- Links are relative. `https://docs.readthedocs.com/llms.txt` comes from the landing project, so this file is never served from the root of the domain. Projects that serve it from both places need full URLs.
- Only for the user docs, not the developer docs.
- Unknown node warnings are off, because our build fails on warnings.

## Superseded

- A hand-written `docs/user/llms.rst`, chosen by Claude for its grouping and descriptions. Eric replaced it with the generated list.

## Known gaps

- Some descriptions in `llms.txt` are cut off or unhelpful. A page's meta description is used when it has one.
- Figure and code captions show up as small `rst` code blocks in the Markdown pages.
- The landing project's `llms.txt` is separate and doesn't link to this one.

## Traps

- `sphinx-llm` runs a second Sphinx build from the source directory that `sphinx-multiproject` already changed.
  With relative project paths it looks for `docs/user/user`, and publishes no Markdown, with only a warning.

## How to check

- `cd docs && PROJECT=user make html`, then read `llms.txt` in the output.
