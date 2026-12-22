"""Find the line of a failed command's output that says what went wrong."""

import re


# ``ModuleNotFoundError: No module named 'six'``, ``ERROR: No matching distribution``,
# ``fatal: repository not found``, ``Extension error:``, ``/bin/sh: 1: poetry: not found``.
# Tools decorate these lines (``| ``, ``× ``), so anything that isn't a word can come first.
ERROR_LINE = re.compile(
    r"^\W*([\w.]*(Error|Exception)(:|$)|(?i:error|fatal)\b|[\w ]+ (?i:error):|.*: not found$)"
)

# Sphinx with ``-W`` and MkDocs with ``--strict`` fail the build because of warnings.
WARNINGS_ARE_ERRORS = re.compile(r"treated as errors?|strict mode")
WARNING_LINE = re.compile(r"\bWARNING(:| -)")


def get_command_failure(build):
    """
    Return the command that failed the build and the line of its output that most likely says why.

    The result is stored as the ``format_values`` of the build's notification.
    It's empty when no command of the build failed.
    """
    command = build.commands.exclude(exit_code=0).exclude(exit_code=None).last()
    if not command:
        return {}

    line_number, line = find_error_line(command.output)
    return {
        "command": command.command,
        "command_id": command.id,
        "exit_code": command.exit_code,
        "line_number": line_number,
        "line": line[:300],
    }


def find_error_line(output):
    """
    Return the number and the text of the line that most likely explains a failure.

    It's the last line that reports an error, or the first warning when warnings are errors.
    When no line matches, it's the last line of the output.
    """
    lines = output.splitlines() or [""]
    if WARNINGS_ARE_ERRORS.search(output):
        matches = [number for number, line in enumerate(lines) if WARNING_LINE.search(line)][:1]
    else:
        matches = [number for number, line in enumerate(lines) if ERROR_LINE.search(line)][-1:]

    number = matches[0] if matches else len(lines) - 1
    # Lines are numbered from 1 in the build log.
    return number + 1, lines[number].strip()
