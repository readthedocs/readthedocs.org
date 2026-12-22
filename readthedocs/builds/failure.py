"""Find what made a build fail from the output of its failed command."""

import re
import signal


MAX_ERROR_LINES = 6
MAX_FOLLOWING_LINES = 4
MAX_FALLBACK_LINES = 10
MAX_LINE_LENGTH = 300
MAX_COMMAND_LENGTH = 200

EXIT_CODE_MEANINGS = {
    126: "the command can't be executed",
    127: "the command wasn't found",
    137: "the command was killed, usually because it used too much memory",
}

ANSI_ESCAPE = re.compile(r"\x1b\[[0-9;?]*[A-Za-z]")

# Lines that report an error.
# Tools decorate them (``| ``, ``× ``, ``! ``), so anything that isn't a word can come first.
ERROR_LINE = re.compile(
    r"""
    ^[^\w/]*
    (
        # Python exceptions: ``ModuleNotFoundError: No module named 'six'``.
        [\w.]*(Error|Exception)(:|$)
        # pip, uv, git, pixi, cargo: ``ERROR: No matching distribution``, ``fatal: ...``.
        | (?i:error|fatal|critical|failed|failure)\b
        # Sphinx and LaTeX: ``Extension error:``, ``LaTeX Error:``.
        | [\w ]+\ (?i:error):
        # Compilers and Doxygen: ``usbd.h:87: error: unable to resolve reference``.
        | .*:\d+:\ (fatal\ )?error\b
        | (?i:could\ not|cannot|can't|unable\ to)\b
        # Shells: ``/bin/sh: 1: poetry: not found``.
        | .*:\ (command\ )?not\ found$
        | .*No\ such\ file\ or\ directory
        | make(\[\d+\])?:\ \*\*\*
        | npm\ (ERR!|error)
        | (Killed|Segmentation\ fault)\b
        # Sphinx with ``-W``, with and without ``--keep-going``.
        | build\ finished\ with\ problems
        | Warning,\ treated\ as\ error
        # MkDocs with ``--strict``.
        | Aborted\ with\ \d+\ warnings?
    )
    """,
    re.VERBOSE,
)

# Warnings fail the build only when the tool is told to be strict.
STRICT_WARNINGS = re.compile(r"treated as errors?|strict mode|--strict")
# Sphinx writes ``WARNING: ``, MkDocs ``WARNING - ``.
WARNING_LINE = re.compile(r"\bWARNING(:| -)")

# What Sphinx prints after every crash.
BOILERPLATE_LINE = re.compile(
    r"The full traceback has been saved"
    r"|^/tmp/sphinx-err-"
    r"|To report this error to the developers"
    r"|Please also report this if it was a user error"
    r"|A bug report can be filed in the tracker"
)


def get_command_failure(build):
    """
    Return the command that failed the build and the lines of its output that say why.

    The result is stored as the ``format_values`` of the build's notification.
    It's empty when no command of the build failed.
    """
    command = build.commands.exclude(exit_code=0).exclude(exit_code=None).last()
    if not command:
        return {}

    return {
        "command": _truncate(command.command, MAX_COMMAND_LENGTH),
        "exit_code": command.exit_code,
        "exit_code_meaning": get_exit_code_meaning(command.exit_code),
        "output": "\n".join(get_error_lines(command.output)),
    }


def get_exit_code_meaning(exit_code):
    if exit_code in EXIT_CODE_MEANINGS:
        return EXIT_CODE_MEANINGS[exit_code]

    # Shells report a command killed by a signal as 128 plus the signal number.
    try:
        signal_name = signal.Signals(exit_code - 128).name
    except ValueError:
        return ""
    return f"the command was stopped by {signal_name}"


def get_error_lines(output):
    """
    Return the lines of a command's output that most likely explain its failure.

    These are the last lines that report an error, together with the lines that follow the last one,
    since tools often give the details there.
    When no line looks like an error, the end of the output is returned.
    """
    lines = [
        line.rstrip()
        for line in ANSI_ESCAPE.sub("", output).splitlines()
        if not BOILERPLATE_LINE.search(line)
    ]
    warnings_are_errors = bool(STRICT_WARNINGS.search(output))

    error_indexes = [
        index
        for index, line in enumerate(lines)
        if ERROR_LINE.search(line) or (warnings_are_errors and WARNING_LINE.search(line))
    ]

    if not error_indexes:
        fallback = [line for line in lines if line.strip()][-MAX_FALLBACK_LINES:]
        return [_truncate(line, MAX_LINE_LENGTH) for line in fallback]

    # Keep the first occurrence of each line, chained exceptions repeat them.
    error_lines = list(dict.fromkeys(lines[index].strip() for index in error_indexes))
    error_lines = error_lines[-MAX_ERROR_LINES:]

    for line in lines[error_indexes[-1] + 1 :][:MAX_FOLLOWING_LINES]:
        if not line.strip():
            break
        error_lines.append(line.strip())

    return [_truncate(line, MAX_LINE_LENGTH) for line in error_lines]


def _truncate(text, length):
    if len(text) <= length:
        return text
    return text[: length - 1] + "…"
