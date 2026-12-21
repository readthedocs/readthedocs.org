"""
Shared Sphinx configuration using sphinx-multiproject.

To build each project, the ``PROJECT`` environment variable is used.

.. code:: console

   $ make html  # build default project
   $ PROJECT=dev make html  # build the dev project

for more information read https://sphinx-multiproject.readthedocs.io/.
"""

import os
import sys

from multiproject.utils import get_project

sys.path.append(os.path.abspath("_ext"))

extensions = [
    "multiproject",
    "myst_parser",
    # For testing, conditionally disable the custom 404 pages on dev docs
    # "notfound.extension",
    "sphinx_copybutton",
    "sphinx_design",
    "sphinx_tabs.tabs",
    "sphinx_prompt",
    "sphinx.ext.autodoc",
    "sphinx.ext.autosectionlabel",
    "sphinx.ext.extlinks",
    "sphinx.ext.intersphinx",
    "sphinxcontrib.httpdomain",
    "sphinxemoji.sphinxemoji",
    "sphinxext.opengraph",
]

# Use absolute paths, since ``sphinx_llm.txt`` runs a second build from the project's directory.
multiproject_projects = {
    "user": {
        "path": os.path.abspath("user"),
        "use_config_file": False,
        "config": {
            "project": "Read the Docs user documentation",
            "html_title": "Read the Docs user documentation",
        },
    },
    "dev": {
        "path": os.path.abspath("dev"),
        "use_config_file": False,
        "config": {
            "project": "Read the Docs developer documentation",
            "html_title": "Read the Docs developer documentation",
        },
    },
}

docset = get_project(multiproject_projects)

# Disable custom 404 on dev docs
if docset == "user":
    extensions.append("notfound.extension")

# Publish an ``llms.txt`` file and a Markdown version of each page with every version of the user docs.
if docset == "user":
    extensions.append("sphinx_llm.txt")
    # The content of ``llms.txt`` is written by hand in ``user/llms.rst``.
    llms_txt_override_source = "llms"
    llms_txt_nested_enabled = False
    llms_txt_suffix_mode = "replace"
    llms_txt_suppress_unknown_node_warnings = True

ogp_site_name = "Read the Docs Documentation"
ogp_use_first_image = True  # https://github.com/readthedocs/blog/pull/118
ogp_image = "https://docs.readthedocs.com/platform/stable/_static/img/logo-opengraph.png"
# Inspired by https://github.com/executablebooks/MyST-Parser/pull/404/
ogp_custom_meta_tags = (
    '<meta name="twitter:card" content="summary_large_image" />',
)
ogp_enable_meta_description = True
ogp_description_length = 300

templates_path = [os.path.join(os.path.dirname(__file__), "_templates")]

# This may be elevated as a general issue for documentation and behavioral
# change to the Sphinx build:
# This will ensure that we use the correctly set environment for canonical URLs
# Old Read the Docs injections makes it point only to the default version,
# for instance /en/stable/
html_baseurl = os.environ.get("READTHEDOCS_CANONICAL_URL", "/")

# Sitemap for search engines, served next to the docs at <version>/sitemap.xml.
# Only on Read the Docs builds. The docs-upload workflow mirrors this build to
# another domain with canonicals pointing here, and must not ship a sitemap.
if os.environ.get("READTHEDOCS") == "True":
    extensions.append("sphinx_sitemap")
    # ``html_baseurl`` already includes the language and version,
    # so only append the page link.
    sitemap_url_scheme = "{link}"
    # Primary language only, no alternate ``hreflang`` entries.
    sitemap_locales = [None]
    sitemap_excludes = [
        "404.html",
        "genindex.html",
        "search.html",
        "http-routingtable.html",
        "llms.html",
    ]

master_doc = "index"
copyright = "Read the Docs, Inc & contributors"
version = "2026.12.15"
release = version
exclude_patterns = ["_build", "shared", "_includes"]
# Exclude design docs from dev documentation
if docset == "dev":
    exclude_patterns.append("design")
default_role = "obj"
intersphinx_cache_limit = 14  # cache for 2 weeks
intersphinx_timeout = 3  # 3 seconds timeout
intersphinx_mapping = {
    "python": ("https://docs.python.org/3.10/", None),
    "django": (
        "https://docs.djangoproject.com/en/stable/",
        "https://docs.djangoproject.com/en/stable/_objects/",
    ),
    "sphinx": ("https://www.sphinx-doc.org/en/master/", None),
    "pip": ("https://pip.pypa.io/en/stable/", None),
    "nbsphinx": ("https://nbsphinx.readthedocs.io/en/latest/", None),
    "myst-nb": ("https://myst-nb.readthedocs.io/en/stable/", None),
    "ipywidgets": ("https://ipywidgets.readthedocs.io/en/stable/", None),
    "ipyleaflet": ("https://ipyleaflet.readthedocs.io/en/latest/", None),
    "poliastro": ("https://docs.poliastro.space/en/stable/", None),
    "myst-parser": ("https://myst-parser.readthedocs.io/en/stable/", None),
    "writethedocs": ("https://www.writethedocs.org/", None),
    "jupyterbook": ("https://jupyterbook.org/en/stable/", None),
    "executablebook": ("https://executablebooks.org/en/latest/", None),
    "rst-to-myst": ("https://rst-to-myst.readthedocs.io/en/stable/", None),
    "rtd-blog": ("https://blog.readthedocs.com/", None),
    "jupyter": ("https://docs.jupyter.org/en/latest/", None),
}

# Cross-reference the required docset only
# to avoid Sphinx falling back to old references that won't exist after a PR is merged.
# The dev docs link to the user docs (rtd), and the user docs link to the dev docs (rtd-dev).
if docset == "dev":
    intersphinx_mapping["rtd"] = ("https://docs.readthedocs.com/platform/stable/", None)
else:
    intersphinx_mapping["rtd-dev"] = ("https://docs.readthedocs.com/dev/latest/", None)

# Intersphinx: Do not try to resolve unresolved labels that aren't explicitly prefixed.
# The default setting for intersphinx_disabled_reftypes can cause some pretty bad
# breakage because we have rtd and rtd-dev stable versions in our mappings.
# Hence, if we refactor labels, we won't see broken references, since the
# currently active stable mapping keeps resolving.
# Recommending doing this on all projects with Intersphinx.
# https://www.sphinx-doc.org/en/master/usage/extensions/intersphinx.html#confval-intersphinx_disabled_reftypes
intersphinx_disabled_reftypes = ["*"]

myst_enable_extensions = [
    "deflist",
]
htmlhelp_basename = "ReadTheDocsdoc"
latex_documents = [
    (
        "index",
        "ReadTheDocs.tex",
        "Read the Docs Documentation",
        "Eric Holscher, Charlie Leifer, Bobby Grace",
        "manual",
    ),
]
man_pages = [
    (
        "index",
        "read-the-docs",
        "Read the Docs Documentation",
        ["Eric Holscher, Charlie Leifer, Bobby Grace"],
        1,
    )
]

language = "en"

locale_dirs = [
    f"{docset}/locale/",
]
gettext_compact = False

html_theme = "sphinx_rtd_theme"
html_static_path = ["_static", f"{docset}/_static"]
html_css_files = ["css/custom.css", "css/sphinx_prompt_css.css"]
html_js_files = ["js/expand_tabs.js"]

html_logo = "img/logo.svg"
html_theme_options = {
    "logo_only": True,
}
html_context = {
    # Fix the "edit on" links.
    # TODO: remove once we support different rtd config
    # files per project.
    "conf_py_path": f"/docs/{docset}/",
    "display_github": True,
    "github_user": "readthedocs",
    "github_repo": "readthedocs.org",
    "github_version": "main",
    # Use to generate the Plausible "data-domain" attribute from the template
    "plausible_domain": f"{os.environ.get('READTHEDOCS_PROJECT')}.readthedocs.io",
}

# See dev/style_guide.rst for documentation
rst_epilog = """
.. |org_brand| replace:: Read the Docs Community
.. |com_brand| replace:: Read the Docs Business
.. |git_providers_and| replace:: GitHub, Bitbucket, and GitLab
.. |git_providers_or| replace:: GitHub, Bitbucket, or GitLab
"""

# Activate autosectionlabel plugin
autosectionlabel_prefix_document = True

# sphinx-notfound-page
# https://github.com/readthedocs/sphinx-notfound-page
notfound_context = {
    "title": "Page Not Found",
    "body": """
<h1>Page Not Found</h1>

<p>Sorry, we couldn't find that page.</p>

<p>Try using the search box or go to the homepage.</p>
""",
}
linkcheck_retries = 2
linkcheck_timeout = 1
linkcheck_workers = 10
linkcheck_ignore = [
    r"http://127\.0\.0\.1",
    r"http://localhost",
    r"http://community\.dev\.readthedocs\.io",
    r"https://yourproject\.readthedocs\.io",
    r"https?://docs\.example\.com",
    r"https://foo\.readthedocs\.io/projects",
    r"https://github\.com.+?#L\d+",
    r"https://github\.com/readthedocs/readthedocs\.org/issues",
    r"https://github\.com/readthedocs/readthedocs\.org/pull",
    r"https://docs\.readthedocs\.io/\?rtd_search",
    r"https://readthedocs\.org/search",
    # This page is under login
    r"https://readthedocs\.org/accounts/gold",
]

extlinks = {
    "rtd-issue": ("https://github.com/readthedocs/readthedocs.org/issues/%s", "#%s"),
}

# Disable epub mimetype warnings
suppress_warnings = ["epub.unknown_project_files"]
