Markdown for AI agents
======================

Read the Docs serves a Markdown version of documentation pages to clients that request it,
using HTTP content negotiation.
Markdown is smaller and easier to parse than rendered HTML,
which makes it a better format for AI agents and language models to consume.

This feature is **enabled automatically** on all documentation domains hosted on Read the Docs,
with no configuration required.
Browsers continue to receive the regular HTML version of your documentation.

A request with ``Accept: text/markdown`` returns a Markdown response:

.. code-block:: bash

   $ curl -i https://docs.readthedocs.com/platform/stable/ -H "Accept: text/markdown"
   HTTP/2 200
   content-type: text/markdown; charset=utf-8
   vary: accept
   x-markdown-tokens: 1496
   content-signal: ai-train=yes, search=yes, ai-input=yes

   ---
   description: Automate building, versioning, and hosting of your technical documentation continuously on Read the Docs.
   title: Welcome to Read the Docs
   ---

   ...

This feature is powered by `Cloudflare`_.
See the `Cloudflare blog post on Markdown for agents`_ for more details about how the conversion works.

Writing your own Markdown
-------------------------

The automatic conversion works from your HTML pages,
so it can't know what matters to an AI agent and what is only there for people.
To control what AI agents read, include Markdown files in your build next to your HTML pages.
Read the Docs serves them at their own URLs, like any other file from your build:

.. code-block:: bash

   $ curl -i https://your-project.readthedocs.io/en/latest/install.md
   HTTP/2 200
   content-type: text/markdown; charset=utf-8

Link to these files from your :doc:`llms.txt </reference/llms-txt>` file, so AI agents can find them.

.. note::

   A request with ``Accept: text/markdown`` for an HTML page returns the automatic conversion,
   not your Markdown file.

Most documentation tools can generate these files during the build:

.. tabs::

   .. tab:: Sphinx

      The `sphinx-llm`_ extension writes a Markdown file for each page during the HTML build,
      together with an ``llms.txt`` file that links to them.
      It runs inside your normal build, so you don't need to change your ``.readthedocs.yaml`` file:

      .. code-block:: python
         :caption: docs/conf.py

         extensions = [
             "sphinx_llm.txt",
         ]

      Add ``sphinx-llm`` to the requirements of your documentation.

      To write content for one audience only, use the ``only`` directive:

      .. code-block:: rst

         .. only:: markdown

            This paragraph is only in the Markdown version.

         .. only:: html

            This paragraph is only in the HTML version.

      .. note::

         Directives from some extensions don't have a Markdown version, and log a warning.
         If your project uses :ref:`config-file/v2:sphinx.fail_on_warning`,
         set ``llms_txt_suppress_unknown_node_warnings = True`` in your ``conf.py`` file.

   .. tab:: MkDocs

      The `mkdocs-llmstxt`_ plugin writes a Markdown file for each page it lists,
      together with an ``llms.txt`` file that links to them:

      .. code-block:: yaml
         :caption: mkdocs.yml

         site_url: https://your-project.readthedocs.io/en/latest/

         plugins:
           - search
           - llmstxt:
               sections:
                 Documentation:
                   - "*.md"
                   - "guides/*.md"

      Add ``mkdocs-llmstxt`` to the requirements of your documentation.

      Your source files are Markdown already,
      so you can also copy them as they are after the build:

      .. code-block:: yaml
         :caption: .readthedocs.yaml

         build:
           jobs:
             post_build:
               - cd docs/ && find . -name "*.md" -exec cp --parents {} $READTHEDOCS_OUTPUT/html/ \;

   .. tab:: Docusaurus

      The `docusaurus-plugin-llms`_ plugin writes a Markdown file for each page,
      together with ``llms.txt`` and ``llms-full.txt`` files:

      .. code-block:: js
         :caption: docusaurus.config.js

         export default {
           plugins: [
             ["docusaurus-plugin-llms", { generateMarkdownFiles: true }],
           ],
         };

      Add ``docusaurus-plugin-llms`` to the dependencies of your documentation.

.. seealso::

   :doc:`/reference/llms-txt`
     Serve a custom ``llms.txt`` file to guide AI agents to the most relevant pages of your documentation.

   :doc:`/reference/agent-skills`
     Use Read the Docs Agent Skills to help AI agents work with Read the Docs APIs and configuration.

.. _sphinx-llm: https://pypi.org/project/sphinx-llm/
.. _mkdocs-llmstxt: https://github.com/pawamoy/mkdocs-llmstxt
.. _docusaurus-plugin-llms: https://github.com/rachfop/docusaurus-plugin-llms
.. _Cloudflare: https://www.cloudflare.com/
.. _Cloudflare blog post on Markdown for agents: https://blog.cloudflare.com/markdown-for-agents/
