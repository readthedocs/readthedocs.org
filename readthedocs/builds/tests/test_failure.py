import textwrap

import pytest
from django.utils import timezone
from django_dynamic_fixture import get

from readthedocs.builds.failure import get_command_failure
from readthedocs.builds.failure import get_error_lines
from readthedocs.builds.failure import get_exit_code_meaning
from readthedocs.builds.models import Build
from readthedocs.builds.models import BuildCommandResult


PIP = """
Collecting furo==2022.6.21 (from -r docs/requirements.txt (line 1))
  Downloading furo-2022.6.21-py3-none-any.whl.metadata (4.7 kB)
ERROR: Could not find a version that satisfies the requirement myst_parser==5.2.1 (from versions: 0.9.0)
ERROR: No matching distribution found for myst_parser==5.2.1
"""

SPHINX_CRASH = """
Running Sphinx v8.2.3
Traceback (most recent call last):
  File "/home/docs/checkouts/project/checkouts/latest/docs/conf.py", line 3, in <module>
    import six
ModuleNotFoundError: No module named 'six'


The full traceback has been saved in:
/tmp/sphinx-err-aoubvld1.log

To report this error to the developers, please open an issue at <https://github.com/sphinx-doc/sphinx/issues/>. Thanks!
Please also report this if it was a user error, so that a better error message can be provided next time.
"""

SPHINX_WARNINGS = """
reading sources... [100%] index
/docs/index.rst:13: WARNING: toctree contains reference to nonexisting document 'api' [toc.not_readable]
writing output... [100%] index
dumping object inventory... done
build finished with problems, 1 warning (with warnings treated as errors).
"""

# Warnings are only the cause when the tool is strict about them.
SPHINX_WARNINGS_NOT_FATAL = """
/docs/index.rst:13: WARNING: toctree contains reference to nonexisting document 'api' [toc.not_readable]
Extension error:
Could not import extension sphinx_copybutton (exception: No module named 'sphinx_copybutton')
"""

MKDOCS_STRICT = """
INFO    -  Building documentation...
WARNING -  Doc file 'index.md' contains a link 'missing.md', but the target is not found among documentation files.

Aborted with 1 warnings in strict mode!
"""

NOT_FOUND = "/bin/sh: 1: poetry: not found\n"

UV = """
Using CPython 3.10.20
error: No solution found when resolving dependencies:
  cause: Because tox>=4.69.0 depends on Python>=3.11, we can conclude that tox>=4.69.0 cannot be used.

hint: Consider limiting your project's supported Python versions.
"""

COLORED = "\x1b[31mERROR: Package 'pkg' requires a different Python: 3.11.15 not in '>=3.12'\x1b[0m\n"

NO_ERROR_LINES = "\n".join(f"step {number}" for number in range(20))


@pytest.mark.parametrize(
    "output, expected",
    [
        (
            PIP,
            [
                "ERROR: Could not find a version that satisfies the requirement myst_parser==5.2.1 (from versions: 0.9.0)",
                "ERROR: No matching distribution found for myst_parser==5.2.1",
            ],
        ),
        (SPHINX_CRASH, ["ModuleNotFoundError: No module named 'six'"]),
        (
            SPHINX_WARNINGS,
            [
                "/docs/index.rst:13: WARNING: toctree contains reference to nonexisting document 'api' [toc.not_readable]",
                "build finished with problems, 1 warning (with warnings treated as errors).",
            ],
        ),
        (
            SPHINX_WARNINGS_NOT_FATAL,
            [
                "Extension error:",
                "Could not import extension sphinx_copybutton (exception: No module named 'sphinx_copybutton')",
            ],
        ),
        (
            MKDOCS_STRICT,
            [
                "WARNING -  Doc file 'index.md' contains a link 'missing.md', but the target is not found among documentation files.",
                "Aborted with 1 warnings in strict mode!",
            ],
        ),
        (NOT_FOUND, ["/bin/sh: 1: poetry: not found"]),
        (
            UV,
            [
                "error: No solution found when resolving dependencies:",
                "cause: Because tox>=4.69.0 depends on Python>=3.11, we can conclude that tox>=4.69.0 cannot be used.",
            ],
        ),
        (COLORED, ["ERROR: Package 'pkg' requires a different Python: 3.11.15 not in '>=3.12'"]),
        (NO_ERROR_LINES, [f"step {number}" for number in range(10, 20)]),
        ("", []),
    ],
)
def test_get_error_lines(output, expected):
    assert get_error_lines(output) == expected


def test_get_error_lines_are_limited():
    output = "\n".join(f"ERROR: problem {number} " + "x" * 500 for number in range(50))
    lines = get_error_lines(output)
    assert len(lines) == 6
    assert lines[-1].startswith("ERROR: problem 49 ")
    assert all(len(line) == 300 for line in lines)


@pytest.mark.parametrize(
    "exit_code, expected",
    [
        (1, ""),
        (127, "the command wasn't found"),
        (137, "the command was killed, usually because it used too much memory"),
        (139, "the command was stopped by SIGSEGV"),
    ],
)
def test_get_exit_code_meaning(exit_code, expected):
    assert get_exit_code_meaning(exit_code) == expected


@pytest.mark.django_db
def test_get_command_failure():
    build = get(Build)
    now = timezone.now()
    get(BuildCommandResult, build=build, command="git clone", exit_code=0, start_time=now)
    get(
        BuildCommandResult,
        build=build,
        command="python -m pip install -r docs/requirements.txt",
        exit_code=1,
        output=textwrap.dedent(PIP),
        start_time=now + timezone.timedelta(seconds=1),
    )

    assert get_command_failure(build) == {
        "command": "python -m pip install -r docs/requirements.txt",
        "exit_code": 1,
        "exit_code_meaning": "",
        "output": (
            "ERROR: Could not find a version that satisfies the requirement myst_parser==5.2.1 (from versions: 0.9.0)\n"
            "ERROR: No matching distribution found for myst_parser==5.2.1"
        ),
    }


@pytest.mark.django_db
def test_get_command_failure_without_failed_command():
    build = get(Build)
    get(BuildCommandResult, build=build, command="git clone", exit_code=0)
    assert get_command_failure(build) == {}
