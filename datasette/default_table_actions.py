from datasette import hookimpl
from datasette.resources import TableResource
from datasette.views.table_extract import can_create_extracted_table


@hookimpl
def table_actions(datasette, actor, database, table, request):
    async def inner():
        from datasette.views.bulk_update import is_internal_bulk_update_table

        db = datasette.get_database(database)
        resource = TableResource(database=database, table=table)
        actions = []
        if (
            db.is_mutable
            and not is_internal_bulk_update_table(table)
            and await datasette.allowed_check(
                action="alter-table", resource=resource, actor=actor
            )
        ):
            actions.append(
                {
                    "type": "button",
                    "label": "Alter table",
                    "description": "Change columns and primary key for this table.",
                    "attrs": {
                        "aria-label": f"Alter table {table}",
                        "data-table-action": "alter-table",
                    },
                }
            )
            if await can_create_extracted_table(datasette, actor, database):
                actions.append(
                    {
                        "type": "button",
                        "label": "Extract columns",
                        "description": "Move columns into another table, linked by a foreign key.",
                        "attrs": {
                            "aria-label": f"Extract columns from {table}",
                            "data-table-action": "extract-columns",
                        },
                    }
                )
        # The label is saved in the internal database, so it can be set for
        # an immutable database too
        if await datasette.allowed_check(
            action="set-label-column", resource=resource, actor=actor
        ) and not await db.view_exists(table):
            actions.append(
                {
                    "type": "button",
                    "label": "Set label column",
                    "description": "Choose the text that names each row.",
                    "attrs": {
                        "aria-label": f"Set label column for {table}",
                        "data-table-action": "set-label-column",
                    },
                }
            )
        return actions

    return inner
