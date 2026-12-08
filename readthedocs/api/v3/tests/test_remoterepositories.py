import django_dynamic_fixture as fixture
from allauth.socialaccount.models import SocialAccount
from django.urls import reverse

from readthedocs.oauth.constants import GITHUB
from readthedocs.oauth.constants import GITHUB_APP
from readthedocs.oauth.models import (
    RemoteOrganization,
    RemoteOrganizationRelation,
    RemoteRepository,
    RemoteRepositoryRelation,
)
from readthedocs.projects.constants import REPO_TYPE_GIT

from .mixins import APIEndpointMixin


class RemoteRepositoryEndpointTests(APIEndpointMixin):
    def setUp(self):
        super().setUp()

        self.remote_organization = fixture.get(
            RemoteOrganization,
            created=self.created,
            modified=self.modified,
            avatar_url="https://avatars.githubusercontent.com/u/366329?v=4",
            name="Read the Docs",
            slug="readthedocs",
            url="https://github.com/readthedocs",
            vcs_provider=GITHUB,
        )

        self.remote_repository = fixture.get(
            RemoteRepository,
            organization=self.remote_organization,
            created=self.created,
            modified=self.modified,
            avatar_url="https://avatars3.githubusercontent.com/u/test-rtd?v=4",
            clone_url="https://github.com/rtd/project.git",
            description="This is a test project.",
            full_name="rtd/project",
            html_url="https://github.com/rtd/project",
            name="project",
            ssh_url="git@github.com:rtd/project.git",
            vcs=REPO_TYPE_GIT,
            vcs_provider=GITHUB,
            default_branch="master",
            private=False,
        )
        self.remote_repository.projects.add(self.project)

        social_account = fixture.get(SocialAccount, user=self.me, provider=GITHUB)
        fixture.get(
            RemoteRepositoryRelation,
            remote_repository=self.remote_repository,
            user=self.me,
            account=social_account,
            admin=True,
        )
        fixture.get(
            RemoteOrganizationRelation,
            remote_organization=self.remote_organization,
            user=self.me,
            account=social_account,
        )

    def test_remote_repository_list(self):
        url = reverse("remoterepositories-list")
        data = {"expand": ["remote_organization"]}

        self.client.logout()
        response = self.client.get(url, data)
        self.assertEqual(response.status_code, 401)

        self.client.credentials(HTTP_AUTHORIZATION=f"Token {self.token.key}")
        response = self.client.get(url, data)
        self.assertEqual(response.status_code, 200)

        self.assertDictEqual(
            response.json(),
            self._get_response_dict("remoterepositories-list"),
        )

    def test_remote_repository_list_name_filter(self):
        self.client.credentials(HTTP_AUTHORIZATION=f"Token {self.token.key}")
        response = self.client.get(
            reverse("remoterepositories-list"),
            {"expand": ["remote_organization"], "name": "proj"},
        )
        self.assertEqual(response.status_code, 200)

        response_data = response.json()
        self.assertEqual(len(response_data["results"]), 1)

        self.assertDictEqual(
            response_data,
            self._get_response_dict("remoterepositories-list"),
        )

    def test_remote_repository_list_full_name_filter(self):
        self.client.credentials(HTTP_AUTHORIZATION=f"Token {self.token.key}")
        response = self.client.get(
            reverse("remoterepositories-list"),
            {"expand": ["remote_organization"], "full_name": "proj"},
        )
        self.assertEqual(response.status_code, 200)

        response_data = response.json()
        self.assertEqual(len(response_data["results"]), 1)

        self.assertDictEqual(
            response_data,
            self._get_response_dict("remoterepositories-list"),
        )

    def _make_remote_repository(self, full_name, admin, organization=...):
        if organization is ...:
            organization = self.remote_organization
        remote_repository = fixture.get(
            RemoteRepository,
            organization=organization,
            full_name=full_name,
            name=full_name.split("/")[-1],
            vcs=REPO_TYPE_GIT,
            vcs_provider=GITHUB,
            private=False,
        )
        fixture.get(
            RemoteRepositoryRelation,
            remote_repository=remote_repository,
            user=self.me,
            account=SocialAccount.objects.get(user=self.me, provider=GITHUB),
            admin=admin,
        )
        return remote_repository

    def test_remote_repository_list_smart_ordering(self):
        # Alphabetically first, but the user has no admin access.
        self._make_remote_repository("aaa/locked", admin=False)
        # Alphabetically last, but importable and documentation-looking.
        self._make_remote_repository("zzz/team-docs", admin=True)
        # Importable, without a documentation-looking name.
        self._make_remote_repository("rtd/other", admin=True)
        # setUp's "rtd/project" is importable but already has a project
        # attached, so it sinks within the importable group.

        self.client.credentials(HTTP_AUTHORIZATION=f"Token {self.token.key}")

        # The default ordering stays alphabetical.
        response = self.client.get(reverse("remoterepositories-list"))
        assert response.status_code == 200
        assert [repo["full_name"] for repo in response.json()["results"]] == [
            "aaa/locked",
            "rtd/other",
            "rtd/project",
            "zzz/team-docs",
        ]

        response = self.client.get(
            reverse("remoterepositories-list"),
            {"ordering": "import"},
        )
        assert response.status_code == 200
        assert [repo["full_name"] for repo in response.json()["results"]] == [
            "zzz/team-docs",
            "rtd/other",
            "rtd/project",
            "aaa/locked",
        ]

    def test_remote_repository_list_import_ordering_ignores_doc_in_owner_name(self):
        self._make_remote_repository("aaa/tool", admin=True)
        self._make_remote_repository("readthedocs/tool", admin=True)

        self.client.credentials(HTTP_AUTHORIZATION=f"Token {self.token.key}")
        response = self.client.get(
            reverse("remoterepositories-list"),
            {"ordering": "import"},
        )
        assert response.status_code == 200
        assert [repo["full_name"] for repo in response.json()["results"]] == [
            "aaa/tool",
            "readthedocs/tool",
            "rtd/project",
        ]

    def test_remote_repository_list_import_ordering_ranks_name_matches_first(self):
        # Owner matches the query. Without an organization (user repository),
        # the owner is only known through ``full_name``.
        self._make_remote_repository("mydocs/project", admin=True, organization=None)
        # Repository name contains the query.
        self._make_remote_repository("readthedocs/sphinx-docs", admin=True)
        # Repository name starts with the query.
        self._make_remote_repository("readthedocs/docs", admin=True)
        # Repository name starts with the query, but the user can't import it.
        self._make_remote_repository("readthedocs/docs-locked", admin=False)

        self.client.credentials(HTTP_AUTHORIZATION=f"Token {self.token.key}")
        response = self.client.get(
            reverse("remoterepositories-list"),
            {"full_name": "docs", "ordering": "import"},
        )
        assert response.status_code == 200
        assert [repo["full_name"] for repo in response.json()["results"]] == [
            "readthedocs/docs",
            "readthedocs/sphinx-docs",
            "mydocs/project",
            "readthedocs/docs-locked",
        ]

    def test_remote_repository_list_import_ordering_hides_old_github_copy(self):
        # Set the IDs, so the test doesn't depend on the generated ones.
        self.remote_repository.remote_id = "1111"
        self.remote_repository.save()
        github_app_copy = fixture.get(
            RemoteRepository,
            full_name="rtd/project",
            name="project",
            remote_id="1111",
            vcs=REPO_TYPE_GIT,
            vcs_provider=GITHUB_APP,
            private=False,
        )
        fixture.get(
            RemoteRepositoryRelation,
            remote_repository=github_app_copy,
            user=self.me,
            account=fixture.get(SocialAccount, user=self.me, provider=GITHUB_APP),
            admin=True,
        )
        old_only = self._make_remote_repository("rtd/old-only", admin=True)
        old_only.remote_id = "2222"
        old_only.save()

        self.client.credentials(HTTP_AUTHORIZATION=f"Token {self.token.key}")
        response = self.client.get(
            reverse("remoterepositories-list"),
            {"ordering": "import"},
        )
        assert response.status_code == 200
        assert {repo["pk"] for repo in response.json()["results"]} == {
            github_app_copy.pk,
            old_only.pk,
        }

        # Other orderings keep listing both copies.
        response = self.client.get(reverse("remoterepositories-list"))
        assert len(response.json()["results"]) == 3
