import pytest
from django_dynamic_fixture import get

from readthedocs.builds.failure import find_error_line
from readthedocs.builds.failure import get_command_failure
from readthedocs.builds.models import Build
from readthedocs.builds.models import BuildCommandResult


PIP = """Collecting furo==2022.6.21 (from -r docs/requirements.txt (line 1))
ERROR: Could not find a version that satisfies the requirement myst_parser==5.2.1 (from versions: 0.9.0)
ERROR: No matching distribution found for myst_parser==5.2.1
"""

SPHINX_CRASH = """Running Sphinx v8.2.3
Traceback (most recent call last):
  File "/home/docs/checkouts/project/checkouts/latest/docs/conf.py", line 3, in <module>
    import six
ModuleNotFoundError: No module named 'six'

The full traceback has been saved in:
/tmp/sphinx-err-aoubvld1.log
"""

SPHINX_WARNINGS = """reading sources... [100%] index
/docs/index.rst:13: WARNING: toctree contains reference to nonexisting document 'api'
/docs/index.rst:20: WARNING: Title underline too short.
build finished with problems, 2 warnings (with warnings treated as errors).
"""

# Warnings are only the cause when the tool is strict about them.
SPHINX_WARNINGS_NOT_FATAL = """/docs/index.rst:13: WARNING: Title underline too short.
Extension error:
Could not import extension sphinx_copybutton (exception: No module named 'sphinx_copybutton')
"""

MKDOCS_STRICT = """INFO    -  Building documentation...
WARNING -  Doc file 'index.md' contains a link 'missing.md', but the target is not found.

Aborted with 1 warnings in strict mode!
"""


@pytest.mark.parametrize(
    "output, expected",
    [
        (PIP, (3, "ERROR: No matching distribution found for myst_parser==5.2.1")),
        (SPHINX_CRASH, (5, "ModuleNotFoundError: No module named 'six'")),
        (
            SPHINX_WARNINGS,
            (
                2,
                "/docs/index.rst:13: WARNING: toctree contains reference to nonexisting document 'api'",
            ),
        ),
        (SPHINX_WARNINGS_NOT_FATAL, (2, "Extension error:")),
        (
            MKDOCS_STRICT,
            (
                2,
                "WARNING -  Doc file 'index.md' contains a link 'missing.md', but the target is not found.",
            ),
        ),
        ("/bin/sh: 1: poetry: not found\n", (1, "/bin/sh: 1: poetry: not found")),
        ("step 1\nstep 2\n", (2, "step 2")),
        ("", (1, "")),
    ],
)
def test_find_error_line(output, expected):
    assert find_error_line(output) == expected


@pytest.mark.django_db
def test_get_command_failure():
    build = get(Build)
    get(BuildCommandResult, build=build, command="git clone", exit_code=0)
    command = get(
        BuildCommandResult,
        build=build,
        command="python -m pip install -r docs/requirements.txt",
        exit_code=1,
        output=PIP,
    )

    assert get_command_failure(build) == {
        "command": "python -m pip install -r docs/requirements.txt",
        "command_id": command.id,
        "exit_code": 1,
        "line_number": 3,
        "line": "ERROR: No matching distribution found for myst_parser==5.2.1",
    }


@pytest.mark.django_db
def test_get_command_failure_without_failed_command():
    build = get(Build)
    get(BuildCommandResult, build=build, command="git clone", exit_code=0)
    assert get_command_failure(build) == {}
