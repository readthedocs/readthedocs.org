import pytest
from django.core.exceptions import ValidationError

from readthedocs.projects import validators


def test_repository_path_validator():
    # Invalid stuff
    with pytest.raises(ValidationError):
        validators.validate_build_config_file("/absolute_path")

    with pytest.raises(ValidationError):
        validators.validate_build_config_file("directory/")

    with pytest.raises(ValidationError):
        validators.validate_build_config_file("../not_that")

    with pytest.raises(ValidationError):
        validators.validate_build_config_file("../../../and_not_that/../")

    with pytest.raises(ValidationError):
        validators.validate_build_config_file("'none_of_this'")

    with pytest.raises(ValidationError):
        validators.validate_build_config_file('"and_none_of_this"')

    with pytest.raises(ValidationError):
        validators.validate_build_config_file("nor_this.")

    with pytest.raises(ValidationError):
        validators.validate_build_config_file(",you_probably_meant_to_use_a_dot")

    with pytest.raises(ValidationError):
        validators.validate_build_config_file(".readthedocs.uml")

    # Valid stuff
    validators.validate_build_config_file("this/is/okay/.readthedocs.yaml")
    validators.validate_build_config_file("thiS/Is/oKay/.readthedocs.yaml")
    validators.validate_build_config_file("this is okay/.readthedocs.yaml")
    validators.validate_build_config_file("this_is_okay/.readthedocs.yaml")
    validators.validate_build_config_file("this-is-okay/.readthedocs.yaml")
    validators.validate_build_config_file(".readthedocs.yaml")


@pytest.mark.parametrize(
    "value",
    [
        "https://example.com/custom.js",
        "http://example.com/static/custom.js?v=1",
        "/_static/custom.js",
        "_static/custom.js",
        "../custom.js",
    ],
)
def test_customscript_src_validator_valid(value):
    validators.validate_customscript_src(value)


@pytest.mark.parametrize(
    "value",
    [
        "javascript:alert(1)",
        "JavaScript:alert(1)",
        "java\tscript:alert(1)",
        " javascript:alert(1)",
        "data:text/javascript,alert(1)",
        "ftp://example.com/custom.js",
        "file:///etc/passwd",
        "//example.com/custom.js",
        "/\\example.com/custom.js",
        "https://",
    ],
)
def test_customscript_src_validator_invalid(value):
    with pytest.raises(ValidationError):
        validators.validate_customscript_src(value)
