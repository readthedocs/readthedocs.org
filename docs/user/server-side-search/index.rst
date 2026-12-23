Server side search
==================

Read the Docs provides full-text search across all of the pages of all projects,
this is powered by Elasticsearch_.

.. seealso::

   :doc:`/server-side-search/syntax`
     Syntax options for searching Read the Docs projects
   :doc:`/server-side-search/api`
     Reference to the Server Side Search API

Search features
---------------

Read the Docs has the following search features:

Search across :doc:`subprojects </subprojects>`
   Subprojects allow you to host multiple discrete projects on a single domain.
   Every subproject hosted on that same domain is included in the search results of the main project.

Search results land on the exact content you were looking for
   We index every heading in the document,
   allowing you to get search results exactly to the content that you are searching for.
   Try this out by searching for `"full-text search"`_.

Full control over which results should be listed first
   Set a custom rank per page,
   allowing you to deprecate content, and always show relevant content to your users first.
   See :ref:`config-file/v2:search.ranking`.

Search across projects you have access to
   Search across all the projects you have access to in your Dashboard.
   **Don't remember where you found that document the other day?
   No problem, you can search across them all.**

   You can also specify what projects you want to search
   using the ``project:{name}`` syntax, for example:
   `"project:docs project:dev search"`_.
   See :doc:`/server-side-search/syntax`.

Special query syntax for more specific results
   We support a full range of search queries.
   You can see some examples at :ref:`server-side-search/syntax:special queries`.

Configurable
   Tweak search results according to your needs using a
   :ref:`configuration file <config-file/v2:search>`.
   You can also enable or disable the search modal,
   and toggle the subprojects filter shown inside it,
   from your project's :menuselection:`Settings --> Search`.

Ready to use
   We override the default search engine of your Sphinx project with ours
   to provide you with all these benefits within your project.
   We fallback to the built-in search engine from your project if ours doesn't return any results,
   just in case we missed something |:smile:|.

API
   Integrate our search as you like.
   See :doc:`/server-side-search/api`.

Analytics
   Know what your users are searching for.
   See :doc:`/search-analytics`

.. _"full-text search": https://docs.readthedocs.com/platform/stable/search.html?q=%22full-text+search%22
.. _"project:docs project:dev search": https://docs.readthedocs.com/platform/stable/search.html?q=project:docs+project:dev+search

.. figure:: /_static/images/search-analytics-demo.png
   :width: 50%
   :align: center
   :alt: Search analytics demo

   Search analytics demo. Read more in :doc:`/search-analytics`.

.. _Elasticsearch: https://www.elastic.co/products/elasticsearch

Search as you type
------------------

Search as-you-type allows users to quickly find exactly what they are looking for while typing.
It also saves recent searches, for future reference.

Try it by pressing :guilabel:`/` (forward slash) and typing.

Configuring search
------------------

You can configure search options for your project from the :term:`dashboard`:

Go to your project's :menuselection:`Settings --> Search`.
From there you can toggle :guilabel:`Enable search modal`,
which controls whether the Read the Docs search modal is shown in your documentation,
and :guilabel:`Show subprojects filter in search modal`,
which controls whether readers can filter search results by :doc:`subproject </subprojects>`.

Search indexing for inactive projects
-------------------------------------

To save resources, we turn off search indexing for projects that aren't active.
A project is inactive when, for the past 90 days, it hasn't received any searches,
hasn't been built, and its settings haven't changed.

When this happens, your project's existing search index is removed,
and you see a notification on your project's dashboard.
Your documentation stays online, but server side search won't return results for it.

To turn search indexing back on:

#. Go to your project's :menuselection:`Settings`.
#. Check :guilabel:`Enable search indexing`.
#. Click :guilabel:`Save`.

Your project is re-indexed automatically after you save.

How main content is detected
----------------------------

Server Side Search indexes the "main content" of HTML pages,
ignoring headers, footers, navigation, and other page elements that aren't part of the documentation content itself.
This keeps results focused and avoids repeated elements like nav menus from polluting relevance.

For details on how the main content area is detected,
see :ref:`reference/main-content-detection:detection logic`.
