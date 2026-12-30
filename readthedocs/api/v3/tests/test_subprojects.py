from django.test import override_settings
from django.urls import reverse

from readthedocs.projects.constants import PRIVATE
from readthedocs.projects.models import Feature, Project
from django_dynamic_fixture import get

from .mixins import APIEndpointMixin


@override_settings(
    RTD_ALLOW_ORGANIZATIONS=False,
    ALLOW_PRIVATE_REPOS=False,
)
class SubprojectsEndpointTests(APIEndpointMixin):
    def setUp(self):
        super().setUp()
        self._create_subproject()

    def test_projects_subprojects_list_anonymous_user(self):
        url = reverse(
            "projects-subprojects-list",
            kwargs={
                "parent_lookup_parent__slug": self.project.slug,
            },
        )
        expected_response = self._get_response_dict("projects-subprojects-list")
        empty_response = self._get_response_dict("projects-list-empty")

        # Subproject is public
        response = self.client.get(url)
        self.assertEqual(response.status_code, 200)
        self.assertDictEqual(response.json(), expected_response)

        # Subproject is private
        Project.objects.filter(slug=self.subproject.slug).update(privacy_level=PRIVATE)
        response = self.client.get(url)
        self.assertEqual(response.status_code, 200)
        self.assertDictEqual(response.json(), empty_response)

    def test_projects_subprojects_list(self):
        url = reverse(
            "projects-subprojects-list",
            kwargs={
                "parent_lookup_parent__slug": self.project.slug,
            },
        )
        expected_response = self._get_response_dict("projects-subprojects-list")

        self.client.logout()
        self.client.credentials(HTTP_AUTHORIZATION=f"Token {self.token.key}")

        # Subproject is public
        response = self.client.get(url)
        self.assertEqual(response.status_code, 200)
        self.assertDictEqual(response.json(), expected_response)

        # Subproject is private
        Project.objects.filter(slug=self.subproject.slug).update(privacy_level=PRIVATE)
        expected_response["results"][0]["child"]["privacy_level"] = PRIVATE
        response = self.client.get(url)
        self.assertEqual(response.status_code, 200)
        self.assertDictEqual(response.json(), expected_response)

    def test_projects_subprojects_list_other_user(self):
        url = reverse(
            "projects-subprojects-list",
            kwargs={
                "parent_lookup_parent__slug": self.project.slug,
            },
        )
        expected_response = self._get_response_dict("projects-subprojects-list")
        empty_response = self._get_response_dict("projects-list-empty")

        self.client.logout()
        self.client.credentials(HTTP_AUTHORIZATION=f"Token {self.others_token.key}")

        # Subproject is public
        response = self.client.get(url)
        self.assertEqual(response.status_code, 200)
        self.assertDictEqual(response.json(), expected_response)

        # Subproject is private
        Project.objects.filter(slug=self.subproject.slug).update(privacy_level=PRIVATE)
        response = self.client.get(url)
        self.assertEqual(response.status_code, 200)
        self.assertDictEqual(response.json(), empty_response)

    def test_projects_subprojects_detail_anonymous_user(self):
        url = reverse(
            "projects-subprojects-detail",
            kwargs={
                "parent_lookup_parent__slug": self.project.slug,
                "alias_slug": self.project_relationship.alias,
            },
        )
        expected_response = self._get_response_dict("projects-subprojects-detail")

        # Subproject is public
        response = self.client.get(url)
        self.assertEqual(response.status_code, 200)
        self.assertDictEqual(response.json(), expected_response)

        # Subproject is private
        Project.objects.filter(slug=self.subproject.slug).update(privacy_level=PRIVATE)
        response = self.client.get(url)
        self.assertEqual(response.status_code, 404)

    def test_projects_subprojects_detail(self):
        url = reverse(
            "projects-subprojects-detail",
            kwargs={
                "parent_lookup_parent__slug": self.project.slug,
                "alias_slug": self.project_relationship.alias,
            },
        )
        expected_response = self._get_response_dict("projects-subprojects-detail")

        self.client.logout()
        self.client.credentials(HTTP_AUTHORIZATION=f"Token {self.token.key}")

        # Subproject is public
        response = self.client.get(url)
        self.assertEqual(response.status_code, 200)
        self.assertDictEqual(response.json(), expected_response)

        # Subproject is private
        Project.objects.filter(slug=self.subproject.slug).update(privacy_level=PRIVATE)
        expected_response["child"]["privacy_level"] = PRIVATE
        response = self.client.get(url)
        self.assertEqual(response.status_code, 200)
        self.assertDictEqual(response.json(), expected_response)

    def test_projects_subprojects_detail_other_user(self):
        url = reverse(
            "projects-subprojects-detail",
            kwargs={
                "parent_lookup_parent__slug": self.project.slug,
                "alias_slug": self.project_relationship.alias,
            },
        )
        expected_response = self._get_response_dict("projects-subprojects-detail")

        self.client.logout()
        self.client.credentials(HTTP_AUTHORIZATION=f"Token {self.others_token.key}")

        # Subproject is public
        response = self.client.get(url)
        self.assertEqual(response.status_code, 200)
        self.assertDictEqual(response.json(), expected_response)

        # Subproject is private
        Project.objects.filter(slug=self.subproject.slug).update(privacy_level=PRIVATE)
        response = self.client.get(url)
        self.assertEqual(response.status_code, 404)

    def test_projects_subprojects_list_post(self):
        newproject = self._create_new_project()

        self.assertEqual(self.project.subprojects.count(), 1)
        url = reverse(
            "projects-subprojects-list",
            kwargs={
                "parent_lookup_parent__slug": self.project.slug,
            },
        )
        data = {
            "child": newproject.slug,
            "alias": "subproject-alias",
        }

        self.client.logout()
        response = self.client.post(url, data)
        self.assertEqual(response.status_code, 401)

        self.client.credentials(HTTP_AUTHORIZATION=f"Token {self.others_token.key}")
        response = self.client.post(url, data)
        self.assertEqual(response.status_code, 403)

        self.client.credentials(HTTP_AUTHORIZATION=f"Token {self.token.key}")
        response = self.client.post(url, data)

        self.assertEqual(response.status_code, 201)
        self.assertEqual(self.project.subprojects.count(), 2)

        self.assertDictEqual(
            response.json(),
            self._get_response_dict("projects-subprojects-list_POST"),
        )

    def test_projects_subprojects_list_post_without_alias(self):
        newproject = self._create_new_project()

        assert self.project.subprojects.count() == 1
        url = reverse(
            "projects-subprojects-list",
            kwargs={
                "parent_lookup_parent__slug": self.project.slug,
            },
        )
        data = {
            "child": newproject.slug,
        }

        self.client.credentials(HTTP_AUTHORIZATION=f"Token {self.token.key}")
        response = self.client.post(url, data)

        assert response.status_code == 201
        assert self.project.subprojects.count() == 2
        # The alias defaults to the child's slug when not given.
        assert response.json()["alias"] == newproject.slug

    def test_projects_subprojects_list_post_with_null_alias(self):
        newproject = self._create_new_project()

        assert self.project.subprojects.count() == 1
        url = reverse(
            "projects-subprojects-list",
            kwargs={
                "parent_lookup_parent__slug": self.project.slug,
            },
        )
        data = {
            "child": newproject.slug,
            "alias": None,
        }

        self.client.credentials(HTTP_AUTHORIZATION=f"Token {self.token.key}")
        response = self.client.post(url, data, format="json")

        assert response.status_code == 201
        assert self.project.subprojects.count() == 2
        # The alias defaults to the child's slug when explicitly set to null.
        assert response.json()["alias"] == newproject.slug

    def test_projects_subprojects_list_post_with_invalid_alias(self):
        newproject = self._create_new_project()

        assert self.project.subprojects.count() == 1
        url = reverse(
            "projects-subprojects-list",
            kwargs={
                "parent_lookup_parent__slug": self.project.slug,
            },
        )
        data = {
            "child": newproject.slug,
            "alias": "subproject/alias",
        }
        invalid_alias = [
            "alias with spaces",
            "alias!with@special-char$",
            "alias.with.periods",
            "alias:with;some.punctuation",
        ]
        self.client.credentials(HTTP_AUTHORIZATION=f"Token {self.token.key}")
        for alias in invalid_alias:
            data["alias"] = alias
            response = self.client.post(url, data)
            assert response.status_code == 400, f"Alias '{alias}' should be invalid"
            assert self.project.subprojects.count() == 1

    def test_projects_subprojects_list_post_with_slash_in_alias(self):
        newproject = self._create_new_project()

        assert self.project.subprojects.count() == 1
        url = reverse(
            "projects-subprojects-list",
            kwargs={
                "parent_lookup_parent__slug": self.project.slug,
            },
        )
        data = {
            "child": newproject.slug,
            "alias": "subproject/alias",
        }
        self.client.credentials(HTTP_AUTHORIZATION=f"Token {self.token.key}")
        response = self.client.post(url, data)

        assert response.status_code == 400
        assert self.project.subprojects.count() == 1

        get(
            Feature,
            feature_id=Feature.ALLOW_SLASHES_IN_SUBPROJECT_ALIAS,
            projects=[self.project],
        )

        response = self.client.post(url, data)
        assert response.status_code == 201
        assert self.project.subprojects.count() == 2
        assert response.json()["alias"] == "subproject/alias"

    def test_projects_subprojects_list_post_with_others_as_child(self):
        self.assertEqual(self.project.subprojects.count(), 1)
        self.client.credentials(HTTP_AUTHORIZATION=f"Token {self.token.key}")
        data = {
            "child": self.others_project.slug,
            "alias": "subproject-alias",
        }
        response = self.client.post(
            reverse(
                "projects-subprojects-list",
                kwargs={
                    "parent_lookup_parent__slug": self.project.slug,
                },
            ),
            data,
        )
        self.assertEqual(response.status_code, 400)
        self.assertEqual(self.project.subprojects.count(), 1)

    def test_projects_subprojects_list_post_with_subproject_of_itself(self):
        newproject = self._create_new_project()
        self.assertEqual(newproject.subprojects.count(), 0)
        self.client.credentials(HTTP_AUTHORIZATION=f"Token {self.token.key}")
        data = {
            "child": newproject.slug,
            "alias": "subproject-alias",
        }
        response = self.client.post(
            reverse(
                "projects-subprojects-list",
                kwargs={
                    "parent_lookup_parent__slug": newproject.slug,
                },
            ),
            data,
        )
        self.assertEqual(response.status_code, 400)
        self.assertIn(
            "Project with slug=new-project is not valid as subproject",
            response.json()["child"][0],
        )
        self.assertEqual(newproject.subprojects.count(), 0)

    def test_projects_subprojects_list_post_with_child_already_superproject(self):
        newproject = self._create_new_project()
        self.assertEqual(newproject.subprojects.count(), 0)
        self.assertTrue(self.project.subprojects.exists())
        self.client.credentials(HTTP_AUTHORIZATION=f"Token {self.token.key}")
        data = {
            "child": self.project.slug,
            "alias": "subproject-alias",
        }
        response = self.client.post(
            reverse(
                "projects-subprojects-list",
                kwargs={
                    "parent_lookup_parent__slug": newproject.slug,
                },
            ),
            data,
        )
        self.assertEqual(response.status_code, 400)
        self.assertIn(
            "Project with slug=project is not valid as subproject",
            response.json()["child"][0],
        )
        self.assertEqual(newproject.subprojects.count(), 0)

    def test_projects_subprojects_list_post_with_child_already_subproject(self):
        newproject = self._create_new_project()
        self.assertEqual(newproject.subprojects.count(), 0)
        self.assertTrue(self.subproject.superprojects.exists())
        self.client.credentials(HTTP_AUTHORIZATION=f"Token {self.token.key}")
        data = {
            "child": self.subproject.slug,
            "alias": "subproject-alias",
        }
        response = self.client.post(
            reverse(
                "projects-subprojects-list",
                kwargs={
                    "parent_lookup_parent__slug": newproject.slug,
                },
            ),
            data,
        )
        self.assertEqual(response.status_code, 400)
        self.assertIn(
            "Project with slug=subproject is not valid as subproject",
            response.json()["child"][0],
        )
        self.assertEqual(newproject.subprojects.count(), 0)

    def test_projects_subprojects_list_post_nested_subproject(self):
        newproject = self._create_new_project()
        self.assertEqual(self.project.subprojects.count(), 1)
        self.client.credentials(HTTP_AUTHORIZATION=f"Token {self.token.key}")
        data = {
            "child": newproject.slug,
            "alias": "subproject-alias",
        }
        response = self.client.post(
            reverse(
                "projects-subprojects-list",
                kwargs={
                    "parent_lookup_parent__slug": self.subproject.slug,
                },
            ),
            data,
        )
        self.assertEqual(response.status_code, 400)
        self.assertIn(
            "Subproject nesting is not supported",
            response.json()["non_field_errors"],
        )
        self.assertEqual(self.project.subprojects.count(), 1)

    def test_projects_subprojects_list_post_unique_alias(self):
        newproject = self._create_new_project()
        self.assertEqual(self.project.subprojects.count(), 1)
        self.client.credentials(HTTP_AUTHORIZATION=f"Token {self.token.key}")
        data = {
            "child": newproject.slug,
            "alias": "subproject",  # this alias is already set for another subproject
        }
        response = self.client.post(
            reverse(
                "projects-subprojects-list",
                kwargs={
                    "parent_lookup_parent__slug": self.project.slug,
                },
            ),
            data,
        )
        self.assertEqual(response.status_code, 400)
        self.assertIn(
            "A subproject with this alias already exists",
            response.json()["alias"],
        )
        self.assertEqual(self.project.subprojects.count(), 1)

    def test_projects_subprojects_list_post_with_others_as_parent(self):
        self.assertEqual(self.others_project.subprojects.count(), 0)
        self.client.credentials(HTTP_AUTHORIZATION=f"Token {self.token.key}")
        data = {
            "child": self.project.slug,
            "alias": "subproject-alias",
        }
        response = self.client.post(
            reverse(
                "projects-subprojects-list",
                kwargs={
                    "parent_lookup_parent__slug": self.others_project.slug,
                },
            ),
            data,
        )
        self.assertEqual(response.status_code, 403)
        self.assertEqual(self.others_project.subprojects.count(), 0)

    def test_projects_subprojects_detail_delete(self):
        url = reverse(
            "projects-subprojects-detail",
            kwargs={
                "parent_lookup_parent__slug": self.project.slug,
                "alias_slug": self.project_relationship.alias,
            },
        )
        self.client.logout()
        response = self.client.delete(url)
        self.assertEqual(response.status_code, 401)

        self.assertEqual(self.project.subprojects.count(), 1)
        self.client.credentials(HTTP_AUTHORIZATION=f"Token {self.token.key}")
        response = self.client.delete(url)
        self.assertEqual(response.status_code, 204)
        self.assertEqual(self.project.subprojects.count(), 0)

    def test_projects_subprojects_detail_delete_others_project(self):
        newproject = self._create_new_project()
        project_relationship = self.others_project.add_subproject(newproject)
        self.assertEqual(self.others_project.subprojects.count(), 1)
        self.client.credentials(HTTP_AUTHORIZATION=f"Token {self.token.key}")
        response = self.client.delete(
            reverse(
                "projects-subprojects-detail",
                kwargs={
                    "parent_lookup_parent__slug": self.others_project.slug,
                    "alias_slug": project_relationship.alias,
                },
            ),
        )
        self.assertEqual(response.status_code, 403)
        self.assertEqual(self.project.subprojects.count(), 1)

    def test_projects_subprojects_detail_with_slash_alias(self):
        """Aliases containing slashes resolve through the detail endpoint."""
        self.project_relationship.alias = "api/python"
        self.project_relationship.save()
        url = reverse(
            "projects-subprojects-detail",
            kwargs={
                "parent_lookup_parent__slug": self.project.slug,
                "alias_slug": "api/python",
            },
        )
        response = self.client.get(url)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["alias"], "api/python")

    def test_projects_subprojects_detail_delete_with_slash_alias(self):
        self.project_relationship.alias = "api/python"
        self.project_relationship.save()
        url = reverse(
            "projects-subprojects-detail",
            kwargs={
                "parent_lookup_parent__slug": self.project.slug,
                "alias_slug": "api/python",
            },
        )
        self.client.credentials(HTTP_AUTHORIZATION=f"Token {self.token.key}")
        response = self.client.delete(url)
        self.assertEqual(response.status_code, 204)
        self.assertEqual(self.project.subprojects.count(), 0)

    def _get_subproject_detail_url(self, alias):
        return reverse(
            "projects-subprojects-detail",
            kwargs={
                "parent_lookup_parent__slug": self.project.slug,
                "alias_slug": alias,
            },
        )

    def test_projects_subprojects_detail_patch(self):
        url = self._get_subproject_detail_url(self.project_relationship.alias)
        data = {"alias": "new-alias"}

        self.client.logout()
        response = self.client.patch(url, data)
        assert response.status_code == 401

        self.client.credentials(HTTP_AUTHORIZATION=f"Token {self.others_token.key}")
        response = self.client.patch(url, data)
        assert response.status_code == 403

        self.client.credentials(HTTP_AUTHORIZATION=f"Token {self.token.key}")
        response = self.client.patch(url, data)
        assert response.status_code == 200

        self.project_relationship.refresh_from_db()
        assert self.project_relationship.alias == "new-alias"
        assert self.project_relationship.child == self.subproject

        expected_response = self._get_response_dict("projects-subprojects-detail")
        expected_response["alias"] = "new-alias"
        expected_response["_links"]["_self"] = (
            "https://readthedocs.org/api/v3/projects/project/subprojects/new-alias/"
        )
        expected_response["child"]["urls"]["documentation"] = (
            "http://project.readthedocs.io/projects/new-alias/en/latest/"
        )
        assert response.json() == expected_response

    def test_projects_subprojects_detail_put(self):
        url = self._get_subproject_detail_url(self.project_relationship.alias)
        self.client.credentials(HTTP_AUTHORIZATION=f"Token {self.token.key}")
        response = self.client.put(url, {"alias": "new-alias"})
        assert response.status_code == 200
        self.project_relationship.refresh_from_db()
        assert self.project_relationship.alias == "new-alias"

    def test_projects_subprojects_detail_put_without_alias(self):
        self.project_relationship.alias = "custom-alias"
        self.project_relationship.save()
        url = self._get_subproject_detail_url("custom-alias")
        self.client.credentials(HTTP_AUTHORIZATION=f"Token {self.token.key}")

        # A full update without an alias keeps the current one too.
        response = self.client.put(url, {}, format="json")
        assert response.status_code == 200
        self.project_relationship.refresh_from_db()
        assert self.project_relationship.alias == "custom-alias"

    def test_projects_subprojects_detail_patch_without_alias(self):
        self.project_relationship.alias = "custom-alias"
        self.project_relationship.save()
        url = self._get_subproject_detail_url("custom-alias")
        self.client.credentials(HTTP_AUTHORIZATION=f"Token {self.token.key}")

        # A partial update without an alias keeps the current one.
        response = self.client.patch(url, {}, format="json")
        assert response.status_code == 200
        self.project_relationship.refresh_from_db()
        assert self.project_relationship.alias == "custom-alias"

        # An empty alias resets it to the child's slug, like on creation.
        response = self.client.patch(url, {"alias": None}, format="json")
        assert response.status_code == 200
        self.project_relationship.refresh_from_db()
        assert self.project_relationship.alias == self.subproject.slug

    def test_projects_subprojects_detail_patch_child_is_not_editable(self):
        newproject = self._create_new_project()
        url = self._get_subproject_detail_url(self.project_relationship.alias)
        self.client.credentials(HTTP_AUTHORIZATION=f"Token {self.token.key}")
        response = self.client.patch(url, {"child": newproject.slug, "alias": "new-alias"})
        assert response.status_code == 200
        self.project_relationship.refresh_from_db()
        assert self.project_relationship.child == self.subproject
        assert self.project_relationship.alias == "new-alias"

    def test_projects_subprojects_detail_patch_same_alias(self):
        url = self._get_subproject_detail_url(self.project_relationship.alias)
        self.client.credentials(HTTP_AUTHORIZATION=f"Token {self.token.key}")
        response = self.client.patch(url, {"alias": self.project_relationship.alias})
        assert response.status_code == 200

    def test_projects_subprojects_detail_patch_unique_alias(self):
        newproject = self._create_new_project()
        self.project.add_subproject(newproject, alias="taken")
        url = self._get_subproject_detail_url(self.project_relationship.alias)
        self.client.credentials(HTTP_AUTHORIZATION=f"Token {self.token.key}")
        response = self.client.patch(url, {"alias": "taken"})
        assert response.status_code == 400
        assert "A subproject with this alias already exists" in response.json()["alias"]
        self.project_relationship.refresh_from_db()
        assert self.project_relationship.alias == "subproject"

    def test_projects_subprojects_detail_patch_invalid_alias(self):
        url = self._get_subproject_detail_url(self.project_relationship.alias)
        self.client.credentials(HTTP_AUTHORIZATION=f"Token {self.token.key}")
        for alias in ["alias with spaces", "alias.with.periods", "alias!special$"]:
            response = self.client.patch(url, {"alias": alias})
            assert response.status_code == 400, f"Alias '{alias}' should be invalid"
        self.project_relationship.refresh_from_db()
        assert self.project_relationship.alias == "subproject"

    def test_projects_subprojects_detail_patch_slash_in_alias(self):
        url = self._get_subproject_detail_url(self.project_relationship.alias)
        self.client.credentials(HTTP_AUTHORIZATION=f"Token {self.token.key}")
        response = self.client.patch(url, {"alias": "api/python"})
        assert response.status_code == 400

        get(
            Feature,
            feature_id=Feature.ALLOW_SLASHES_IN_SUBPROJECT_ALIAS,
            projects=[self.project],
        )
        response = self.client.patch(url, {"alias": "api/python"})
        assert response.status_code == 200
        assert response.json()["alias"] == "api/python"

    def test_projects_subprojects_detail_patch_others_project(self):
        newproject = self._create_new_project()
        project_relationship = self.others_project.add_subproject(newproject)
        self.client.credentials(HTTP_AUTHORIZATION=f"Token {self.token.key}")
        response = self.client.patch(
            reverse(
                "projects-subprojects-detail",
                kwargs={
                    "parent_lookup_parent__slug": self.others_project.slug,
                    "alias_slug": project_relationship.alias,
                },
            ),
            {"alias": "new-alias"},
        )
        assert response.status_code == 403
        project_relationship.refresh_from_db()
        assert project_relationship.alias == newproject.slug
