from unittest import mock

from django.test import TestCase
from django_dynamic_fixture import get

from readthedocs.builds.models import Build
from readthedocs.projects.models import Project
from readthedocs.projects.templatetags.projects_tags import capped_build_count


@mock.patch("readthedocs.projects.templatetags.projects_tags.MAX_BUILDS_ANONYMOUS", 2)
class CappedBuildCountTest(TestCase):
    def setUp(self):
        self.project = get(Project)

    def test_count_up_to_the_limit(self):
        get(Build, project=self.project)
        get(Build, project=self.project)
        assert capped_build_count(self.project) == 2

    def test_count_past_the_limit(self):
        for _ in range(3):
            get(Build, project=self.project)
        assert capped_build_count(self.project) == "2+"
