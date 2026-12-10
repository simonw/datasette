from datasette import hookimpl
from datasette.resources import TableResource


@hookimpl
def table_actions(datasette, actor, database, table, request):
    async def inner():
        db = datasette.get_database(database)
        resource = TableResource(database=database, table=table)
        actions = []
        if (
            db.is_mutable
            and table != "_bulk_update_log"
            and not table.startswith("__undo_")
            and not await db.view_exists(table)
            and await datasette.allowed(
                action="update-row", resource=resource, actor=actor
            )
        ):
            actions.append(
                {
                    "type": "button",
                    "label": "Bulk update rows",
                    "description": "Preview and update values across multiple rows at once.",
                    "attrs": {
                        "aria-label": f"Bulk update rows in {table}",
                        "data-table-action": "bulk-update",
                    },
                }
            )
        if (
            db.is_mutable
            and table != "_bulk_update_log"
            and not table.startswith("__undo_")
            and not await db.view_exists(table)
            and await datasette.allowed(
                action="delete-row", resource=resource, actor=actor
            )
        ):
            actions.append(
                {
                    "type": "button",
                    "label": "Bulk delete rows",
                    "description": "Preview and delete multiple rows with undo support.",
                    "attrs": {
                        "aria-label": f"Bulk delete rows from {table}",
                        "data-table-action": "bulk-delete",
                    },
                }
            )
        if db.is_mutable and await datasette.allowed(
            action="alter-table", resource=resource, actor=actor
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
        # The label is saved in the internal database, so it can be set for
        # an immutable database too
        if await datasette.allowed(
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
