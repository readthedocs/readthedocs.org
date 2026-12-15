from readthedocs.core.views import ErrorView
from readthedocs.proxito.views.utils import ProxitoErrorView


def get_template_names(view_class, **kwargs):
    view = view_class(**kwargs)
    view.kwargs = {}
    return view.get_template_names()


def test_error_view_falls_back_to_generic_4xx_template():
    assert get_template_names(ErrorView, status_code=400) == [
        "errors/dashboard/400.html",
        "errors/dashboard/4xx.html",
    ]


def test_error_view_falls_back_to_generic_5xx_template():
    assert get_template_names(ErrorView, status_code=502) == [
        "errors/dashboard/502.html",
        "errors/dashboard/5xx.html",
    ]


def test_error_view_without_status_code_has_no_fallback():
    assert get_template_names(ErrorView, template_name="spam") == [
        "errors/dashboard/spam.html",
    ]


def test_proxito_error_view_falls_back_to_generic_template():
    assert get_template_names(ProxitoErrorView, status_code=418) == [
        "errors/proxito/418.html",
        "errors/proxito/4xx.html",
    ]
