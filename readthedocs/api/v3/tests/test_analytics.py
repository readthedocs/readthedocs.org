import django_dynamic_fixture as fixture
from django.test import override_settings
from django.urls import reverse
from django.utils import timezone

from readthedocs.analytics.models import PageView
from readthedocs.search.models import SearchQuery
from readthedocs.subscriptions.constants import TYPE_PAGEVIEW_ANALYTICS
from readthedocs.subscriptions.constants import TYPE_SEARCH_ANALYTICS
from readthedocs.subscriptions.products import RTDProductFeature

from .mixins import APIEndpointMixin


@override_settings(
    RTD_DEFAULT_FEATURES=dict(
        [
            RTDProductFeature(TYPE_SEARCH_ANALYTICS, value=90).to_item(),
            RTDProductFeature(TYPE_PAGEVIEW_ANALYTICS, value=90).to_item(),
        ]
    ),
)
class AnalyticsEndpointTests(APIEndpointMixin):
    def setUp(self):
        super().setUp()
        self.today = timezone.now().date()
        self.search_url = self._url("search")
        self.traffic_url = self._url("traffic")
        self.client.credentials(HTTP_AUTHORIZATION=f"Token {self.token.key}")

    def _url(self, report):
        return reverse(
            f"projects-analytics-{report}",
            kwargs={"parent_lookup_project__slug": self.project.slug},
        )

    def test_only_project_admins_have_access(self):
        for url in [self.search_url, self.traffic_url]:
            self.client.logout()
            assert self.client.get(url).status_code == 401
            self.client.credentials(HTTP_AUTHORIZATION=f"Token {self.others_token.key}")
            assert self.client.get(url).status_code == 403

    @override_settings(RTD_DEFAULT_FEATURES={})
    def test_not_available_in_the_plan(self):
        for url in [self.search_url, self.traffic_url]:
            response = self.client.get(url)
            assert response.status_code == 403
            assert "plan" in response.json()["detail"]

    def test_search(self):
        for query, total_results in [("install", 3), ("install", 3), ("webhooks", 0)]:
            fixture.get(
                SearchQuery,
                project=self.project,
                version=self.version,
                query=query,
                total_results=total_results,
            )
        fixture.get(SearchQuery, project=self.others_project, query="theirs")

        response = self.client.get(self.search_url)
        assert response.status_code == 200
        assert response.json() == {
            "queries": [
                {"query": "install", "count": 2, "total_results": 3},
                {"query": "webhooks", "count": 1, "total_results": 0},
            ],
            "daily": [{"date": str(self.today), "count": 3}],
        }

        response = self.client.get(self.search_url, {"results": "zero"})
        assert response.json()["queries"] == [
            {"query": "webhooks", "count": 1, "total_results": 0},
        ]

        assert self.client.get(self.search_url, {"results": "nope"}).status_code == 400

    def test_traffic(self):
        for path, status, view_count in [
            ("/index.html", 200, 5),
            ("/install.html", 200, 2),
            ("/missing.html", 404, 4),
        ]:
            fixture.get(
                PageView,
                project=self.project,
                version=self.version,
                path=path,
                full_path=f"/en/{self.version.slug}{path}",
                status=status,
                view_count=view_count,
                date=self.today,
            )
        fixture.get(PageView, project=self.others_project, path="/theirs.html", date=self.today)

        response = self.client.get(self.traffic_url)
        assert response.status_code == 200
        data = response.json()
        assert [(page["path"], page["count"]) for page in data["top_pages"]] == [
            ("/index.html", 5),
            ("/install.html", 2),
        ]
        assert data["top_pages"][0]["url"].endswith("/index.html")
        assert [(page["path"], page["count"]) for page in data["not_found_pages"]] == [
            (f"/en/{self.version.slug}/missing.html", 4),
        ]
        assert data["daily"] == [{"date": str(self.today), "count": 7}]

        response = self.client.get(self.traffic_url, {"url": "/install.html"})
        data = response.json()
        assert [page["path"] for page in data["top_pages"]] == ["/install.html"]
        assert data["daily"] == [{"date": str(self.today), "count": 2}]
