import random
import time

from django.core.management import call_command
from elasticsearch import ApiError
from elasticsearch import TransportError
from elasticsearch.dsl import connections

from readthedocs.projects.models import HTMLFile
from readthedocs.search.documents import PageDocument
from readthedocs.search.documents import ProjectDocument


SECTION_FIELDS = ["section.title", "section.content"]
DATA_TYPES_VALUES = ["title"] + SECTION_FIELDS


def get_search_query_from_project_file(
    project_slug, page_num=0, field="title", type=None
):
    """
    Return search query from the project's page file.

    Query is generated from the value of `data_type`
    """

    html_file = HTMLFile.objects.filter(project__slug=project_slug).order_by("id")[
        page_num
    ]

    file_data = html_file.processed_json
    internal_type = {
        "section": "sections",
        "title": "title",
    }
    query_data = file_data[internal_type[type or field]]

    if not type and field == "title":
        # uses first word of page title as query
        query = query_data.split()[0]

    elif type == "section" and field == "title":
        # generates query from section title
        query_data = query_data[0]["title"].split()
        start = 0
        end = random.randint(1, len(query_data))
        query = query_data[start:end]
        query = " ".join(query)

    elif type == "section" and field == "content":
        # generates query from section content
        query_data = query_data[0]["content"].split()
        start = random.randint(0, 6)

        # 5 words to generate query to make sure that
        # query does not only contains 'is', 'and', 'the'
        # and other stop words
        end = start + 5

        query = query_data[start:end]
        query = " ".join(query)

    return query


_search_indexes_created = False


def wait_for_elasticsearch(timeout=120):
    """
    Wait until Elasticsearch accepts authenticated requests.

    A node that just started refuses connections first,
    then returns 401 until its security index is loaded.
    """
    es = connections.get_connection()
    deadline = time.monotonic() + timeout
    while True:
        try:
            es.cluster.health(wait_for_status="yellow", timeout="30s")
            return
        except (ApiError, TransportError):
            if time.monotonic() > deadline:
                raise
            time.sleep(1)


def reset_search_indexes():
    """
    Leave the search indexes empty for the next test.

    The indexes are created once per test run and only their documents are deleted after that.
    Creating and deleting indexes are cluster state changes,
    doing them around every test is slow and can stall ES for longer than the client's timeout on CI.
    """
    global _search_indexes_created
    if not _search_indexes_created:
        wait_for_elasticsearch()
        call_command("search_index", "--delete", "-f")
        call_command("search_index", "--create")
        _search_indexes_created = True
        return

    connections.get_connection().delete_by_query(
        index=[PageDocument._index._name, ProjectDocument._index._name],
        query={"match_all": {}},
        refresh=True,
        conflicts="proceed",
    )


class SearchIndexTestMixin:
    """Start each test with empty search indexes."""

    def setUp(self):
        reset_search_indexes()
        super().setUp()
