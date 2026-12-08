from datasette import hookimpl
from datasette.tokens import create_token_forbidden_reason


@hookimpl
def menu_links(datasette, actor):
    if create_token_forbidden_reason(datasette, actor) is None:
        return [
            {
                "href": datasette.urls.path("/-/create-token"),
                "label": "Create API token",
            }
        ]
    return []
