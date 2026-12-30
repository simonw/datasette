import re
from abc import ABC, abstractproperty
from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime

from datasette.hookspecs import hookimpl


@dataclass
class Event(ABC):
    @abstractproperty
    def name(self):
        pass

    created: datetime = field(init=False, default_factory=lambda: datetime.now(UTC))
    actor: dict | None

    def properties(self):
        properties = asdict(self)
        properties.pop("actor", None)
        properties.pop("created", None)
        return properties


@dataclass
class LoginEvent(Event):
    """
    Event name: ``login``

    A user (represented by ``event.actor``) has logged in.
    """

    name = "login"


@dataclass
class LogoutEvent(Event):
    """
    Event name: ``logout``

    A user (represented by ``event.actor``) has logged out.
    """

    name = "logout"


@dataclass
class CreateTokenEvent(Event):
    """
    Event name: ``create-token``

    A user created an API token.

    :ivar expires_after: Number of seconds after which this token will expire.
    :type expires_after: int or None
    :ivar restrict_all: Restricted permissions for this token.
    :type restrict_all: list
    :ivar restrict_database: Restricted database permissions for this token.
    :type restrict_database: dict
    :ivar restrict_resource: Restricted resource permissions for this token.
    :type restrict_resource: dict
    """

    name = "create-token"
    expires_after: int | None
    restrict_all: list
    restrict_database: dict
    restrict_resource: dict


@dataclass
class CreateTableEvent(Event):
    """
    Event name: ``create-table``

    A new table has been created in the database.

    :ivar database: The name of the database where the table was created.
    :type database: str
    :ivar table: The name of the table that was created
    :type table: str
    :ivar schema: The SQL schema definition for the new table.
    :type schema: str
    """

    name = "create-table"
    database: str
    table: str
    schema: str


@dataclass
class DropTableEvent(Event):
    """
    Event name: ``drop-table``

    A table has been dropped from the database.

    :ivar database: The name of the database where the table was dropped.
    :type database: str
    :ivar table: The name of the table that was dropped
    :type table: str
    """

    name = "drop-table"
    database: str
    table: str


@dataclass
class AlterTableEvent(Event):
    """
    Event name: ``alter-table``

    A table has been altered.

    :ivar database: The name of the database where the table was altered
    :type database: str
    :ivar table: The name of the table that was altered
    :type table: str
    :ivar before_schema: The table's SQL schema before the alteration
    :type before_schema: str
    :ivar after_schema: The table's SQL schema after the alteration
    :type after_schema: str
    """

    name = "alter-table"
    database: str
    table: str
    before_schema: str
    after_schema: str


@dataclass
class InsertRowsEvent(Event):
    """
    Event name: ``insert-rows``

    Rows were inserted into a table.

    :ivar database: The name of the database where the rows were inserted.
    :type database: str
    :ivar table: The name of the table where the rows were inserted.
    :type table: str
    :ivar num_rows: The number of rows that were requested to be inserted.
    :type num_rows: int
    :ivar ignore: Was ignore set?
    :type ignore: bool
    :ivar replace: Was replace set?
    :type replace: bool
    """

    name = "insert-rows"
    database: str
    table: str
    num_rows: int
    ignore: bool
    replace: bool


@dataclass
class UpsertRowsEvent(Event):
    """
    Event name: ``upsert-rows``

    Rows were upserted into a table.

    :ivar database: The name of the database where the rows were inserted.
    :type database: str
    :ivar table: The name of the table where the rows were inserted.
    :type table: str
    :ivar num_rows: The number of rows that were requested to be inserted.
    :type num_rows: int
    """

    name = "upsert-rows"
    database: str
    table: str
    num_rows: int


@dataclass
class UpdateRowEvent(Event):
    """
    Event name: ``update-row``

    A row was updated in a table.

    :ivar database: The name of the database where the row was updated.
    :type database: str
    :ivar table: The name of the table where the row was updated.
    :type table: str
    :ivar pks: The primary key values of the updated row in their native SQLite types (e.g. ``int``, ``float``, ``str``, or ``bytes``, or ``[rowid]`` for a table without an explicit primary key).
    """

    name = "update-row"
    database: str
    table: str
    pks: list


@dataclass
class UpdateRowsEvent(Event):
    """
    Event name: ``update-rows``

    Multiple rows were updated in a table via bulk update.

    :ivar database: The name of the database where the rows were updated.
    :type database: str
    :ivar table: The name of the table where the rows were updated.
    :type table: str
    :ivar num_rows: The number of rows that were updated.
    :type num_rows: int
    """

    name = "update-rows"
    database: str
    table: str
    num_rows: int


@dataclass
class RenameTableEvent(Event):
    """
    Event name: ``rename-table``

    A table has been renamed.

    :ivar database: The name of the database containing the renamed table.
    :type database: str
    :ivar old_table: The previous name of the table.
    :type old_table: str
    :ivar new_table: The new name of the table.
    :type new_table: str
    """

    name = "rename-table"
    database: str
    old_table: str
    new_table: str


@dataclass
class DeleteRowEvent(Event):
    """
    Event name: ``delete-row``

    A row was deleted from a table.

    :ivar database: The name of the database where the row was deleted.
    :type database: str
    :ivar table: The name of the table where the row was deleted.
    :type table: str
    :ivar pks: The primary key values of the deleted row in their native SQLite types (e.g. ``int``, ``float``, ``str``, or ``bytes``, or ``[rowid]`` for a table without an explicit primary key).
    """

    name = "delete-row"
    database: str
    table: str
    pks: list


@dataclass
class DeleteRowsEvent(Event):
    """
    Event name: ``delete-rows``

    Multiple rows were deleted from a table via bulk delete.

    :ivar database: The name of the database where the rows were deleted.
    :type database: str
    :ivar table: The name of the table where the rows were deleted.
    :type table: str
    :ivar num_rows: The number of rows that were deleted.
    :type num_rows: int
    """

    name = "delete-rows"
    database: str
    table: str
    num_rows: int


def _table_definition(sql, names):
    """
    The part of a ``CREATE TABLE`` statement that an ``ALTER TABLE ... RENAME
    TO`` leaves alone: everything from the first bracket, with the table's
    old and new names taken out, since SQLite rewrites a table's references
    to itself when it is renamed.
    """
    if not sql or "(" not in sql:
        return None
    body = sql[sql.index("(") :]
    for name in names:
        body = re.sub(
            rf"""(?<![\w"'`\[])["'`\[]?{re.escape(name)}["'`\]]?(?![\w"'`\]])""",
            "\0",
            body,
            flags=re.IGNORECASE,
        )
    return body


def _is_rename(old_name, old_sql, new_name, new_sql):
    """
    True if the table that had ``old_sql`` could have been renamed to the one
    that has ``new_sql``: the two have the same definition. A table that was
    dropped and a different one created on its page do not.
    """
    names = (old_name, new_name)
    old_definition = _table_definition(old_sql, names)
    new_definition = _table_definition(new_sql, names)
    if old_definition is None or new_definition is None:
        # Nothing to compare, such as a table with no SQL of its own
        return True
    return old_definition == new_definition


@hookimpl
def write_wrapper(datasette, database, request, transaction):
    def snapshot(conn):
        "{rootpage: (name, sql)} for every table"
        return {
            row[1]: (row[0], row[2])
            for row in conn.execute(
                "select name, rootpage, sql from sqlite_master"
                " where type='table' and rootpage != 0"
            ).fetchall()
        }

    def wrapper(conn, track_event):
        before = snapshot(conn)
        yield
        after = snapshot(conn)
        # Detect renames: the same rootpage has a different name. A table
        # dropped in the same write frees a page that another table can then
        # use, so the old name must be gone, the new name must be new, and
        # the table must have the same definition as before
        before_names = {name for name, _ in before.values()}
        after_names = {name for name, _ in after.values()}
        for rootpage, (old_name, old_sql) in before.items():
            new_name, new_sql = after.get(rootpage, (None, None))
            if (
                new_name
                and new_name != old_name
                and old_name not in after_names
                and new_name not in before_names
                and _is_rename(old_name, old_sql, new_name, new_sql)
            ):
                track_event(
                    RenameTableEvent(
                        actor=request.actor if request else None,
                        database=database,
                        old_table=old_name,
                        new_table=new_name,
                    )
                )

    return wrapper


@hookimpl
def register_events():
    return [
        LoginEvent,
        LogoutEvent,
        CreateTableEvent,
        CreateTokenEvent,
        AlterTableEvent,
        RenameTableEvent,
        DropTableEvent,
        InsertRowsEvent,
        UpsertRowsEvent,
        UpdateRowEvent,
        UpdateRowsEvent,
        DeleteRowEvent,
        DeleteRowsEvent,
    ]
