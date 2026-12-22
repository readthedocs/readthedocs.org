# Build failure details

Pull requests: readthedocs.org#13636

## What it is

When a build command fails, builders only report `build:user:generic`, which used to render as "Unknown problem".
The API now fills that notification with the failed command, its exit code and the lines of its output that most likely explain the failure.
The dashboard, the API and the build failure email all render the notification, so they all show it.

## Decisions

### Eric

- The failure shown in emails and dashboard notifications should more than likely be the real one, found by parsing output and exit codes (2026-12-22).
- His request is the lead summary of the pull request (2026-12-22).

## Implementer's calls

- The details are computed once, in `NotificationSerializer.create` (API v2), and stored in `Notification.format_values`.
  Nothing is read from the build's commands at render time, and it keeps working after commands move to cold storage.
- One change in readthedocs.org covers both builders. readthedocs-builder is untouched.
- The picker is tool-agnostic: the last 6 lines that look like errors, plus up to 4 lines after the last one. No per-tool advice.
- Warning lines count only when the output says warnings are fatal (Sphinx `-W`, MkDocs `--strict`).
- When nothing looks like an error, the last 10 lines of output are shown.
- Only `build:user:generic` is enriched. Notifications that already name the cause (clone errors, config errors, timeouts) are unchanged.
- The output is a `<code>` block with `<br>`, not `<pre>`: `<pre>` doesn't wrap and broke the email layout and the dashboard message.

## Known gaps

- Builds that failed before this change keep "Unknown problem".
- A custom script that fails without printing an error only gets its last 10 lines.

## Map of the code

- `readthedocs/builds/failure.py`: `get_command_failure(build)` and the line picker `get_error_lines(output)`.
- `readthedocs/api/v2/serializers.py`: `NotificationSerializer.create` calls it for `build:user:generic` on builds.
- `readthedocs/notifications/messages.py`: the `BuildUserError.GENERIC` message renders the details, or the old text without them.
- `readthedocs/builds/tasks.py`: `BuildNotificationSender._get_error` also gives the plain-text email unescaped text.

## Traps

- Matching `Exception` or `WARNING` anywhere in a line picks up noise ("Exception occurred:", "[IPKernelApp] WARNING |"). Keep the patterns anchored.
- The builder saves the failed command before it posts the notification; the picker depends on that order.

## How to check

- `tox -e py314 -- -k "failure or notification" --reuse-db --nomigrations`
- The patterns were tuned on the failed command output of 227 public .org builds (2026-12-20/21), fetched from `/api/v2/build/<id>/`.
