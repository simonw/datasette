from datasette import hookimpl
from datasette.resources import DatabaseResource, QueryResource


@hookimpl
def query_actions(datasette, actor, database, query_name, request):
    # Only stored queries (with a name) can be edited or deleted
    if not query_name:
        return None

    async def inner():
        query = await datasette.get_query(database, query_name)
        if query is None:
            return []
        # Config-defined queries are managed outside the UI, as are trusted
        # queries that were not created by a user
        if query.source == "config" or (query.is_trusted and query.source != "user"):
            return []

        # Editing a trusted query also needs trust-query
        can_edit = not query.is_trusted or await datasette.allowed_check(
            action="trust-query",
            resource=DatabaseResource(database),
            actor=actor,
        )

        links = []
        if can_edit and await datasette.allowed_check(
            action="update-query",
            resource=QueryResource(database, query_name),
            actor=actor,
        ):
            links.append(
                {
                    "href": datasette.urls.table(database, query_name) + "/-/edit",
                    "label": "Edit this query",
                    "description": (
                        "Change the title, description, SQL or visibility."
                    ),
                }
            )
        if await datasette.allowed_check(
            action="delete-query",
            resource=QueryResource(database, query_name),
            actor=actor,
        ):
            links.append(
                {
                    "href": datasette.urls.table(database, query_name) + "/-/delete",
                    "label": "Delete this query",
                    "description": "Permanently remove this saved query.",
                }
            )
        return links

    return inner
