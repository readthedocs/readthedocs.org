"""
The shape of documentation URLs, one per versioning scheme.

This is the only place where the layout is defined:
the resolver uses ``build`` to make a path, the unresolver uses ``parse`` to read one.
"""

import re
from typing import NamedTuple

from readthedocs.constants import pattern_opts
from readthedocs.projects.constants import MULTIPLE_VERSIONS_WITH_TRANSLATIONS
from readthedocs.projects.constants import MULTIPLE_VERSIONS_WITHOUT_TRANSLATIONS
from readthedocs.projects.constants import SINGLE_VERSION_WITHOUT_TRANSLATIONS


class Shape(NamedTuple):
    # Format string to build a path.
    build: str
    # Regex to parse a path, ``None`` if any path is valid.
    parse: re.Pattern | None


def _expand_regex(pattern):
    """Expand the language, version and filename in a pattern into named groups."""
    return re.compile(
        pattern.format(
            language=f"(?P<language>{pattern_opts['lang_slug']})",
            version=f"(?P<version>{pattern_opts['version_slug']})",
            filename=f"(?P<filename>{pattern_opts['filename_slug']})",
        )
    )


URL_SHAPES = {
    MULTIPLE_VERSIONS_WITH_TRANSLATIONS: Shape(
        build="{language}/{version}/{filename}",
        # /en, /en/, /en/latest, /en/latest/, /en/latest/file/name/
        parse=_expand_regex("^/{language}(/({version}(/{filename})?)?)?$"),
    ),
    MULTIPLE_VERSIONS_WITHOUT_TRANSLATIONS: Shape(
        build="{version}/{filename}",
        # /latest, /latest/, /latest/file/name/
        parse=_expand_regex("^/{version}(/{filename})?$"),
    ),
    SINGLE_VERSION_WITHOUT_TRANSLATIONS: Shape(
        build="{filename}",
        # Any path is a file.
        parse=None,
    ),
}
