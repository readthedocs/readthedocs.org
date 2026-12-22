# Build failure details

Pull requests: readthedocs.org#13636

## What it is

When a build command fails, builders only report `build:user:generic`, which used to render as "Unknown problem".
The API now fills that notification with the failed command, its exit code and the line of its output that most likely explains the failure.
The dashboard notification names the command and links to that line in the build log; the email also shows the line.

## Decisions

### Eric

- The failure shown in emails and dashboard notifications should more than likely be the real one, found by parsing output and exit codes (2026-12-22).
- His request is the lead summary of the pull request (2026-12-22).
- Don't copy command output into the dashboard notification; he didn't like that UI (2026-12-22). He accepted linking to the line in the build log instead.
- Keep the code simple, as a starting point: one error line, two patterns. He accepted matching fewer failures (193 of 227 in the sample, against 207 with the longer picker) for it (2026-12-22).
- Never replace `striptags` with `safe` in templates (2026-12-22).

## Implementer's calls

- The details are computed once, in `NotificationSerializer.create` (API v2), and stored in `Notification.format_values`.
  Nothing is read from the build's commands at render time.
- One change in readthedocs.org covers both builders. readthedocs-builder and ext-theme are untouched.
- The link reuses the build page's line anchors, `#<command id>--<line number>`, which scroll to and highlight the line.
- Warning lines count only when the output says warnings are fatal (Sphinx `-W`, MkDocs `--strict`); then the first one is picked.
- When nothing looks like an error, the last line of the output is picked.
- Only `build:user:generic` is enriched. Notifications that already name the cause are unchanged.
- The HTML email appends the line to the message; the text email only has the sentence, since `striptags` would leave HTML entities in it.

## Superseded

- A block of up to 10 output lines inside the notification, with exit code explanations, de-duplication and colour-code stripping. Eric asked for a better dashboard UI and simpler code.

## Known gaps

- Builds that failed before this change keep "Unknown problem".
- The picked line can be a heading like `Extension error:` with the detail on the next line.

## Map of the code

- `readthedocs/builds/failure.py`: `get_command_failure(build)` and `find_error_line(output)`.
- `readthedocs/api/v2/serializers.py`: `NotificationSerializer.create` calls it for `build:user:generic` on builds.
- `readthedocs/notifications/messages.py`: the `BuildUserError.GENERIC` message renders the sentence and the link, or the old text without details.
- `readthedocs/builds/tasks.py`: `BuildNotificationSender._get_error` adds the line for the HTML email.

## Traps

- Matching `Exception` or `WARNING` anywhere in a line picks up noise ("Exception occurred:", "[IPKernelApp] WARNING |"). Keep the patterns anchored.
- The builder saves the failed command before it posts the notification; the picker depends on that order.
- `Notification.get_message` adds `instance` to the `format_values` dict it is given.
- `<pre>` doesn't wrap and breaks the email layout.

## How to check

- `tox -e py314 -- -k "failure or notification" --reuse-db --nomigrations`
- The patterns were tuned on the failed command output of 227 public .org builds (2026-12-20/21), fetched from `/api/v2/build/<id>/`.
