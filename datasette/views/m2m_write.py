"""
POST /<database>/<table>/<row-pks>/-/m2m/<relationship> - add and remove
links between a row and rows of another table, by inserting and deleting
rows in the junction table.

The checks and the write are also used by the ``m2m`` key of the row update
and row insert APIs, which change a row and its links in one transaction:
``find_editable_relation()``, ``M2MWritePlan.prepare()``, then
``M2MWritePlan.write()`` inside the write and ``events()`` and
``response()`` after it.
"""

import json
from dataclasses import dataclass, field
from typing import Any, NamedTuple

from datasette.events import DeleteRowEvent, InsertRowsEvent, UpdateRowEvent
from datasette.m2m import (
    _NUMERIC_RE,
    JUNCTION_REPEATABLE_DESCRIPTION,
    M2M_MAX_SIZE,
    M2M_ROW_DEFAULT_SIZE,
    DisplayedM2M,
    M2MRelation,
    _displayed_from_relation,
    column_is_unique,
    delete_rows_returning_pks,
    displayed_m2m_relations_for_table,
    extra_column_required,
    m2m_data_for_rows,
    m2m_size_from_request,
    parse_m2m_name,
    resolve_m2m_relation,
)
from datasette.resources import TableResource
from datasette.utils import (
    WriteJsonValueError,
    decode_write_json_row,
    escape_sqlite,
    path_from_row_pks,
    untyped_columns,
)
from datasette.utils.asgi import BadRequest, PayloadTooLarge, Response
from datasette.utils.sqlite import check_structured_write_table

from .base import BaseView
from .row import _resolve_row_and_check_permission
from .table import _validate_column_types

# Most add, update and remove items in all in one request: across the three
# lists of a link API request, or across every relationship and list in the
# m2m key of a row update or row insert request. The link editor has its own
# copy, M2M_MAX_REQUEST_ITEMS in edit-tools-links.js
M2M_MAX_WRITE_ITEMS = 1000
# Values to add checked per query: one bound parameter each, below the 999
# that SQLite before 3.32 allows
_ADD_CHECK_CHUNK = 500


class M2MWriteError(Exception):
    """
    A request to change links that cannot be carried out. Raised before
    anything is written, or inside the write, which rolls it back.
    """

    def __init__(self, errors, status=400):
        if isinstance(errors, str):
            errors = [errors]
        super().__init__(" ".join(errors))
        self.errors = errors
        self.status = status


def _valid_value(value):
    return isinstance(value, (int, float, str)) and not isinstance(value, bool)


class _ItemError(ValueError):
    pass


def _valid_extra_value(value):
    return value is None or isinstance(value, (int, float, str, bytes))


class _LinkItem(NamedTuple):
    "One item of ``add`` or ``update`` in a request, see ``_parse_item()``"

    # The key of the row of the other table, or None with ``create``
    value: object
    # Values for the junction table's extra columns, by column name
    through: dict
    # ``{label_column: "label"}`` for a new row of the other table, or None
    create: object


class _LinkToAdd(NamedTuple):
    "A link the write will insert"

    # The key of the row of the other table, or None with ``create_label``
    value: object
    through: dict
    # The label of a row of the other table to create or find, or None
    create_label: object


def _parse_item(item, key, relation, extra_columns):
    """
    A ``_LinkItem`` for one item of ``add`` or ``update``: a bare value, or
    ``{"value": v, "through": {column: value}}``. ``through`` may only name
    the junction table's extra columns. An ``add`` item can be
    ``{"create": {label_column: "label"}}`` instead of a value, to create a
    new row of the other table: then ``value`` is None and ``create`` is that
    object, checked by ``_parse_create()``.
    """
    if not isinstance(item, dict):
        if key == "update":
            raise _ItemError(
                'update items must be objects like {"value": 1, "through": '
                '{"column": "value"}}'
            )
        if not _valid_value(item):
            raise _ItemError(f"{key} must be a list of strings or numbers")
        return _LinkItem(item, {}, None)
    allowed = {"value", "through"} | ({"create"} if key == "add" else set())
    invalid = set(item) - allowed
    if invalid:
        raise _ItemError(
            "Invalid keys in {} item: {}".format(key, ", ".join(sorted(invalid)))
        )
    create = item.get("create")
    if "create" in item:
        if "value" in item:
            raise _ItemError(
                "An add item can have a value or create, not both: "
                + json.dumps(item, default=repr)
            )
        if not isinstance(create, dict):
            raise _ItemError(
                'create must be an object like {"create": {"name": "New tag"}}'
            )
        value = None
    else:
        value = item.get("value")
        if not _valid_value(value):
            raise _ItemError(
                f"Each {key} item needs a value that is a string or number"
            )
    described = json.dumps(value) if create is None else json.dumps(create)
    through = item.get("through")
    if through is None:
        through = {}
    if not isinstance(through, dict):
        raise _ItemError(f"through must be an object, in {key} item {described}")
    if key == "update" and not through:
        raise _ItemError(
            f"update item {described} needs a through object with at least "
            "one column"
        )
    unknown = [c for c in through if c not in extra_columns]
    if unknown:
        if extra_columns:
            raise _ItemError(
                "Unknown column{} for {}: {}. Its extra columns are: {}".format(
                    "s" if len(unknown) > 1 else "",
                    relation.junction,
                    ", ".join(unknown),
                    ", ".join(extra_columns),
                )
            )
        raise _ItemError(f"{relation.junction} has no extra columns to set")
    try:
        through = decode_write_json_row(through)
    except WriteJsonValueError as e:
        raise _ItemError(str(e))
    for column, column_value in through.items():
        if isinstance(column_value, bool):
            through[column] = int(column_value)
        elif not _valid_extra_value(column_value):
            raise _ItemError(
                f"Invalid value for {column}: must be a string, number or null"
            )
    return _LinkItem(value, through, create)


def _parse_create(create, displayed):
    """
    The label from a ``{"create": {label_column: "label"}}`` add item. Only
    the label column can be given: this creates a row from its label, it is
    not a general insert.
    """
    relation = displayed.relation
    label_column = displayed.create_label_column
    if set(create) != {label_column}:
        raise _ItemError(
            "create can only set {}, the label column of {}: got {}".format(
                label_column,
                relation.other_table,
                ", ".join(sorted(create)) or "nothing",
            )
        )
    label = create[label_column]
    if not isinstance(label, str) or not label.strip():
        raise _ItemError(f"create {label_column} must be a string that is not blank")
    return label


def _not_editable_message(displayed, table):
    junction = displayed.relation.junction
    return (
        f"Cannot edit links through {junction}: it is "
        f"{JUNCTION_REPEATABLE_DESCRIPTION}. Edit its rows on the {junction} "
        f"table, or list {displayed.name} in the m2m configuration for {table}"
    )


async def _find_relation(datasette, request, db, table, name):
    # Only the relationships with this name are resolved, not every one that
    # the table page shows, each with its own permission checks
    for displayed in await displayed_m2m_relations_for_table(
        datasette, request, db.name, table, only_name=name
    ):
        if displayed.name == name:
            return displayed
    # Relationships that are not displayed automatically can still be edited
    junction, far_column = parse_m2m_name(name)
    relation = await resolve_m2m_relation(
        datasette, request, db.name, table, junction, far_column
    )
    displayed = await _displayed_from_relation(datasette, request, db, relation)
    if displayed is None:
        raise BadRequest(f"Invalid m2m relationship: {name}")
    return displayed


async def find_editable_relation(datasette, request, db, table, name):
    """
    The ``DisplayedM2M`` for relationship ``name`` of ``table``, raising
    ``M2MWriteError`` (404) if there is no such relationship, or (400) if
    links cannot be edited through it.
    """
    try:
        displayed = await _find_relation(datasette, request, db, table, name)
    except BadRequest as e:
        raise M2MWriteError(str(e), 404)
    if not displayed.editable:
        raise M2MWriteError(_not_editable_message(displayed, table), 400)
    return displayed


def _check_lists(data):
    "``(add, remove, update)`` from a request body, checking its shape"
    if not isinstance(data, dict):
        raise M2MWriteError("JSON must be a dictionary")
    invalid_keys = set(data.keys()) - {"add", "remove", "update"}
    if invalid_keys:
        raise M2MWriteError("Invalid keys: {}".format(", ".join(sorted(invalid_keys))))
    add = data.get("add") or []
    remove = data.get("remove") or []
    update = data.get("update") or []
    for key, values in (("add", add), ("remove", remove), ("update", update)):
        if not isinstance(values, list):
            raise M2MWriteError(f"{key} must be a list")
    check_m2m_item_count(len(add) + len(remove) + len(update))
    if not all(_valid_value(v) for v in remove):
        raise M2MWriteError("remove must be a list of strings or numbers")
    return add, remove, update


def check_m2m_item_count(total):
    "Raise ``M2MWriteError`` if a request has too many items in all"
    if total > M2M_MAX_WRITE_ITEMS:
        raise M2MWriteError(
            f"A request can have at most {M2M_MAX_WRITE_ITEMS} add, update and "
            f"remove items in all, got {total}"
        )


def count_m2m_items(data):
    """
    The number of add, update and remove items in a request body, or 0 if
    it is not the right shape (which ``M2MWritePlan.prepare()`` reports)
    """
    if not isinstance(data, dict):
        return 0
    return sum(
        len(data[key])
        for key in ("add", "remove", "update")
        if isinstance(data.get(key), list)
    )


class M2MWriteResult:
    def __init__(self, added=0, updated_pks=None, created=None):
        self.added = added
        # The primary key values of each junction row that was deleted
        self.removed_pks = []
        self.updated_pks = updated_pks or []
        self.created = created or []

    @property
    def removed(self):
        return len(self.removed_pks)


@dataclass
class M2MWritePlan:
    """
    A checked request to change the links of one row through one
    relationship. ``prepare()`` does every check that can be made before
    writing, ``write()`` makes the changes using a connection that is already
    in a transaction, and ``events()`` and ``response()`` describe them.
    """

    datasette: Any
    db: Any
    # The table whose row is being linked
    table: str
    # The relationship, as the table's pages show it
    displayed: DisplayedM2M
    relation: M2MRelation
    # Values of the other table's key to unlink
    remove: list = field(default_factory=list)
    # _LinkItem for each link whose extra columns change
    update_items: list = field(default_factory=list)
    # _LinkToAdd for each link to insert
    to_add: list = field(default_factory=list)
    # The junction table's primary key columns, or ["rowid"]
    junction_pks: list = field(default_factory=list)
    # True if a row with a label that exists is linked rather than created
    label_unique: bool = False
    # The relationship's name in the m2m key of a row insert or update
    name: str | None = None
    # Set by resolve_add_values(), which only needs to run once
    add_values_resolved: bool = False

    @classmethod
    async def prepare(cls, datasette, request, db, table, displayed, data):
        """
        Check the body ``data`` of a request to change links through the
        relationship ``displayed`` of ``table``. Raises ``M2MWriteError``.
        Does not need the row: the row insert API prepares the links before
        the row exists.
        """
        relation = displayed.relation
        plan = cls(
            datasette=datasette,
            db=db,
            table=table,
            displayed=displayed,
            relation=relation,
        )
        # What the actor may not do is said before what is wrong with the
        # body: only its shape is checked first, to see what it asks for
        if not db.is_mutable:
            raise M2MWriteError("Database is immutable", 403)
        add, remove, update = _check_lists(data)
        plan.remove = remove
        # The relationship UI has already warmed the permission cache. Count
        # only the permissions for the changes requested by this write.
        for changes, action, editable in (
            (add, "insert-row", displayed.can_add),
            (remove, "delete-row", displayed.can_remove),
            (update, "update-row", displayed.can_update),
        ):
            if changes and (
                not editable
                or not await datasette.allowed(
                    action=action,
                    resource=TableResource(database=db.name, table=relation.junction),
                    actor=request.actor,
                )
            ):
                raise M2MWriteError(
                    f"Permission denied: need {action} on {relation.junction}", 403
                )
        wants_create = any(
            isinstance(item, dict) and item.get("create") is not None for item in add
        )
        if (
            wants_create
            and displayed.create_label_column
            and (
                not displayed.can_create
                or not await datasette.allowed(
                    action="insert-row",
                    resource=TableResource(
                        database=db.name, table=relation.other_table
                    ),
                    actor=request.actor,
                )
            )
        ):
            raise M2MWriteError(
                f"Permission denied: need insert-row on {relation.other_table}",
                403,
            )

        extra_columns = {c.name: c for c in displayed.extra_columns}

        # add items are a value, or {"value": v, "through": {column: value}}
        # with values for the junction table's extra columns. update items
        # always have both.
        try:
            add_items = [
                _parse_item(item, "add", relation, extra_columns) for item in add
            ]
            plan.update_items = [
                _parse_item(item, "update", relation, extra_columns) for item in update
            ]
        except _ItemError as e:
            raise M2MWriteError(str(e))
        ct_errors = await _validate_column_types(
            datasette,
            db.name,
            relation.junction,
            [item.through for item in add_items + plan.update_items if item.through],
        )
        if ct_errors:
            raise M2MWriteError(ct_errors)

        creates = [item.create for item in add_items if item.create is not None]
        if creates:
            if not displayed.create_label_column:
                raise M2MWriteError(
                    f"Cannot create {relation.other_table} rows through {relation.junction}: {displayed.create_reason}"
                )
            if not displayed.can_create:
                raise M2MWriteError(
                    f"Permission denied: need insert-row on {relation.other_table}",
                    403,
                )
            try:
                labels = [_parse_create(create, displayed) for create in creates]
            except _ItemError as e:
                raise M2MWriteError(str(e))
            ct_errors = await _validate_column_types(
                datasette,
                db.name,
                relation.other_table,
                [{displayed.create_label_column: label} for label in labels],
            )
            if ct_errors:
                raise M2MWriteError(ct_errors)
        if update and not displayed.unique_pair:
            raise M2MWriteError(
                f"Cannot update links through {relation.junction}: it can "
                "link the same pair of rows more than once, so a value "
                "does not identify one row. Update rows in the "
                f"{relation.junction} table directly"
            )

        # Values to add must exist in the other table. The value stored in the
        # junction table is the other table's own value, so "3" sent for an
        # integer key is stored as 3.
        plan.to_add = []
        if add_items:
            # Extra NOT NULL columns without defaults must be given a value
            required = [
                column.name
                for column in displayed.extra_columns
                if extra_column_required(column)
            ]
            for value, through, create in add_items:
                unset = [c for c in required if through.get(c) is None]
                if unset:
                    if create is None:
                        described = json.dumps(value)
                        example = '"value": ' + json.dumps(value)
                    else:
                        described = json.dumps(create)
                        example = '"create": ' + json.dumps(create)
                    raise M2MWriteError(
                        "Cannot add {} through {}: column{} {} must be set, "
                        "for example {{{}, {}}}".format(
                            described,
                            relation.junction,
                            "s" if len(unset) > 1 else "",
                            ", ".join(unset),
                            example,
                            '"through": {{{}}}'.format(
                                ", ".join(f'"{c}": ...' for c in unset)
                            ),
                        )
                    )
            seen = set()
            for value, through, create in add_items:
                if create is not None:
                    # Created, or found by its label, inside the write
                    plan.to_add.append(
                        _LinkToAdd(None, through, create[displayed.create_label_column])
                    )
                    continue
                # The same link given twice is added once. If a pair of rows
                # can be linked more than once, a link is the pair and its
                # values, so two links to one row can be added together
                same = json.dumps(
                    value if displayed.unique_pair else [value, through],
                    sort_keys=True,
                    default=repr,
                )
                if same in seen:
                    continue
                seen.add(same)
                # Checked against the other table inside the write, see
                # resolve_add_values()
                plan.to_add.append(_LinkToAdd(value, through, None))

        plan.junction_pks = await db.primary_keys(relation.junction) or ["rowid"]
        # A new row is only created if no row has that label already, when
        # labels are unique: otherwise that row is linked instead
        plan.label_unique = bool(creates) and await column_is_unique(
            db, relation.other_table, displayed.create_label_column
        )
        return plan

    def resolve_add_values(self, conn):
        """
        Inside the write transaction: check that the values to add exist in
        the other table, a chunk of values per query, and swap each one for
        the other table's own value, so "3" sent for an integer key is
        stored as 3. Raises ``M2MWriteError`` naming every missing value.
        """
        if self.add_values_resolved:
            return
        relation = self.relation
        pending = [
            (i, link.value)
            for i, link in enumerate(self.to_add)
            if link.create_label is None
        ]
        found = {}
        for start in range(0, len(pending), _ADD_CHECK_CHUNK):
            chunk = pending[start : start + _ADD_CHECK_CHUNK]
            # An = comparison applies the column's affinity, as a single
            # "where col = :value" would
            sql = (
                "with v(i, value) as (values {}) select v.i, (select {col} "
                "from {other} where {col} = v.value limit 1) from v"
            ).format(
                ", ".join(f"({i}, ?)" for i, _ in chunk),
                col=escape_sqlite(relation.other_column),
                other=escape_sqlite(relation.other_table),
            )
            for i, stored in conn.execute(sql, [value for _, value in chunk]):
                found[i] = stored
        missing = [value for i, value in pending if found.get(i) is None]
        if missing:
            raise M2MWriteError(
                "Values not found in {}.{}: {}".format(
                    relation.other_table,
                    relation.other_column,
                    ", ".join(json.dumps(v) for v in missing),
                )
            )
        self.to_add = [
            link._replace(value=found[i]) if link.create_label is None else link
            for i, link in enumerate(self.to_add)
        ]
        self.add_values_resolved = True

    def write(self, conn, near_value):
        """
        Make the changes for the row whose linking column holds
        ``near_value``, using ``conn``, which must already be in a
        transaction: an error leaves it to the caller to roll back. Removes,
        then updates, then adds. Returns ``M2MWriteResult``.
        """
        relation = self.relation
        displayed = self.displayed
        if near_value is None and (self.to_add or self.remove or self.update_items):
            # "near = NULL" matches nothing: every add would insert another
            # junction row that belongs to no row
            raise M2MWriteError(
                f"Row has no value in {relation.table_column} to link from"
            )
        self.resolve_add_values(conn)
        junction_sql = escape_sqlite(relation.junction)
        near_sql = escape_sqlite(relation.near_column)
        far_sql = escape_sqlite(relation.far_column)
        junction_pks = self.junction_pks
        label_unique = self.label_unique

        def far_matches(value, param):
            if (
                relation.far_column_untyped
                and isinstance(value, str)
                and _NUMERIC_RE.match(value.strip())
            ):
                return (
                    f"({far_sql} = :{param} or {far_sql} = cast(:{param} as numeric))"
                )
            return f"{far_sql} = :{param}"

        other_sql = escape_sqlite(relation.other_table)
        label_sql = (
            escape_sqlite(displayed.create_label_column)
            if displayed.create_label_column
            else None
        )
        other_pk_sql = escape_sqlite(relation.other_column)
        label_is_pk = displayed.create_label_column == relation.other_column

        check_structured_write_table(conn, relation.junction)
        result = M2MWriteResult()
        created = result.created
        # Rows created by this request, by label, so that the same label
        # twice creates one row
        created_by_label = {}

        def value_for_label(label):
            if label in created_by_label:
                return created_by_label[label]
            if label_unique:
                row = conn.execute(
                    f"select {other_pk_sql} from {other_sql} "
                    f"where {label_sql} = :label limit 1",
                    {"label": label},
                ).fetchone()
                if row is not None:
                    created_by_label[label] = row[0]
                    return row[0]
            if not created:
                check_structured_write_table(conn, relation.other_table)
            cursor = conn.execute(
                f"insert into {other_sql} ({label_sql}) values (:label)",
                {"label": label},
            )
            value = label if label_is_pk else cursor.lastrowid
            created.append({"value": value, "label": label})
            created_by_label[label] = value
            return value

        for value in self.remove:
            result.removed_pks.extend(
                delete_rows_returning_pks(
                    conn,
                    relation.junction,
                    f"{near_sql} = :near and " + far_matches(value, "far"),
                    {"near": near_value, "far": value},
                )
            )
        for item in self.update_items:
            value, through = item.value, item.through
            where = f"{near_sql} = :near and " + far_matches(value, "far")
            params = {"near": near_value, "far": value}
            columns = list(through)
            for i, column in enumerate(columns):
                params[f"u{i}"] = through[column]
            cursor = conn.execute(
                "update {} set {} where {}".format(
                    junction_sql,
                    ", ".join(
                        f"{escape_sqlite(column)} = :u{i}"
                        for i, column in enumerate(columns)
                    ),
                    where,
                ),
                params,
            )
            if not cursor.rowcount:
                # The caller rolls back whatever was written before this
                raise M2MWriteError(
                    f"Cannot update {json.dumps(value)}: it is not linked to this row"
                )
            # Read after the update: an extra column can be part of the
            # junction table's primary key, and the pair is unchanged
            pks = conn.execute(
                "select {} from {} where {}".format(
                    ", ".join(escape_sqlite(pk) for pk in junction_pks),
                    junction_sql,
                    where,
                ),
                params,
            ).fetchall()
            result.updated_pks.extend(list(row) for row in pks)
        for value, through, create_label in self.to_add:
            if create_label is not None:
                value = value_for_label(create_label)
            # Extra columns that are not given keep their defaults
            columns = list(through)
            params = {"near": near_value, "far": value}
            for i, column in enumerate(columns):
                params[f"a{i}"] = through[column]
            # A link that exists already is not added again. Where a pair of
            # rows can be linked more than once, that is a link with the
            # same values for the extra columns that were given: adding a
            # second role for an actor inserts a row, adding the same role
            # twice does not
            same_link = ""
            if not self.displayed.unique_pair:
                same_link = "".join(
                    f" and {escape_sqlite(column)} is :a{i}"
                    for i, column in enumerate(columns)
                )
            cursor = conn.execute(
                "insert into {j} ({cols}) select {values} where not exists ("
                "select 1 from {j} where {near} = :near and {far} = :far{same})".format(
                    same=same_link,
                    j=junction_sql,
                    cols=", ".join(
                        [near_sql, far_sql] + [escape_sqlite(c) for c in columns]
                    ),
                    values=", ".join(
                        [":near", ":far"] + [f":a{i}" for i in range(len(columns))]
                    ),
                    near=near_sql,
                    far=far_sql,
                ),
                params,
            )
            result.added += cursor.rowcount
        return result

    def events(self, actor, near_value, result):
        """
        The events for a write that has been committed: an update event for
        each changed link, then the rows created in the other table, then
        the links added and removed
        """
        relation = self.relation
        database = self.db.name
        events = [
            UpdateRowEvent(
                actor=actor,
                database=database,
                table=relation.junction,
                pks=pks,
            )
            for pks in result.updated_pks
        ]
        if result.created:
            # As for rows inserted with the insert API
            events.append(
                InsertRowsEvent(
                    actor=actor,
                    database=database,
                    table=relation.other_table,
                    num_rows=len(result.created),
                    ignore=False,
                    replace=False,
                )
            )
        if result.added:
            events.append(
                InsertRowsEvent(
                    actor=actor,
                    database=database,
                    table=relation.junction,
                    num_rows=result.added,
                    ignore=True,
                    replace=False,
                )
            )
        # One event for each junction row deleted, with its own primary key.
        # A row with thousands of links removed fires thousands of events:
        # https://github.com/simonw/datasette/issues/3141
        events.extend(
            DeleteRowEvent(
                actor=actor,
                database=database,
                table=relation.junction,
                pks=pks,
            )
            for pks in result.removed_pks
        )
        return events

    async def response(self, request, row, pks, result):
        """
        The JSON response for the change to the links of ``row``: the status
        keys and the row's entry in the ``m2m`` extra for this relationship
        """
        datasette = self.datasette
        db = self.db
        displayed = self.displayed
        try:
            size = m2m_size_from_request(request, M2M_ROW_DEFAULT_SIZE)
        except BadRequest:
            size = M2M_ROW_DEFAULT_SIZE
        size = min(size, M2M_MAX_SIZE)
        row_path = path_from_row_pks(
            row,
            pks,
            not pks,
            typed_columns=untyped_columns(await db.table_column_details(self.table)),
        )
        m2m = await m2m_data_for_rows(
            datasette,
            request,
            db,
            self.table,
            [row],
            pks,
            size,
            row_paths=[row_path],
            displayed_relations=[displayed],
            # The edit dialog keeps these, so they must not be cut short
            full=True,
        )
        info = m2m.get(displayed.name) or {}
        data = {
            "ok": True,
            "added": result.added,
            "removed": result.removed,
            "updated": len(result.updated_pks),
            "created": result.created,
            "name": displayed.name,
            "row_path": row_path,
            "can_add": displayed.can_add,
            "can_remove": displayed.can_remove,
            "can_update": displayed.can_update,
            "can_create": displayed.can_create,
            "timed_out": info.get("timed_out", False),
        }
        data.update(info.get("rows", {}).get(row_path) or {})
        if getattr(m2m, "error", None):
            # The links were changed, but the related rows cannot be read
            # back: see m2m_display_available()
            data["m2m_error"] = m2m.error
        return data


def reread_row(conn, resolved):
    """
    The row that ``resolved`` was read as, read again by its primary key
    inside the write transaction that ``conn`` is in, as a dictionary.
    Raises a 404 ``M2MWriteError`` if it has been deleted since.
    """
    cursor = conn.execute(resolved.sql, resolved.params)
    row = cursor.fetchone()
    if row is None:
        raise M2MWriteError(
            "Row not found: it was deleted before the links were written", 404
        )
    return dict(zip([d[0] for d in cursor.description], tuple(row)))


def _near_value(row, relation):
    try:
        return row[relation.table_column]
    except (KeyError, IndexError):
        raise M2MWriteError(f"Row has no {relation.table_column} column to link with")


class M2MWriteView(BaseView):
    name = "row-m2m"

    def __init__(self, datasette):
        self.ds = datasette

    async def post(self, request):
        ok, resolved = await _resolve_row_and_check_permission(
            self.ds, request, "view-table"
        )
        if not ok:
            return resolved
        db = resolved.db
        table = resolved.table
        try:
            displayed = await find_editable_relation(
                self.ds, request, db, table, request.url_vars["m2m"]
            )
        except M2MWriteError as e:
            return Response.error(e.errors, e.status)
        relation = displayed.relation

        try:
            data = await request.json()
        except json.JSONDecodeError as e:
            return Response.error([f"Invalid JSON: {e}"])
        except PayloadTooLarge as e:
            return Response.error([str(e)], 413)
        try:
            plan = await M2MWritePlan.prepare(
                self.ds, request, db, table, displayed, data
            )
        except M2MWriteError as e:
            return Response.error(e.errors, e.status)

        def write(conn):
            # The row as it is now, inside the transaction: it may have been
            # deleted, or its linking column changed, since it was read
            near_value = _near_value(reread_row(conn, resolved), relation)
            return near_value, plan.write(conn, near_value)

        try:
            near_value, result = await db.execute_write_fn(write, request=request)
        except M2MWriteError as e:
            # Nothing was written: the whole request is one transaction
            return Response.error(e.errors, e.status)
        except Exception as e:  # noqa: BLE001
            # Mirrors the other write endpoints
            return Response.error([str(e)], 400)

        for event in plan.events(request.actor, near_value, result):
            await self.ds.track_event(event)
        return Response.json(
            await plan.response(request, resolved.row, resolved.pks, result)
        )


# The m2m key of the row update and row insert APIs, which change a row and
# its links in one transaction


def _prefixed(name, error):
    "``error`` with its errors prefixed by ``m2m.<name>: ``"
    return M2MWriteError(
        [f"m2m.{name}: {message}" for message in error.errors],
        # A relationship that does not exist is a bad request body here,
        # not a URL that was not found
        400 if error.status == 404 else error.status,
    )


async def prepare_row_m2m(datasette, request, db, table, m2m):
    """
    Check the ``m2m`` key of a row update or row insert request, an object
    mapping relationship names to the body that the link API takes for that
    relationship. Returns a list of ``M2MWritePlan``, in the order they were
    given. Raises ``M2MWriteError`` with every error that was found, each
    prefixed with ``m2m.<name>: `` if it is about one relationship.
    """
    if not isinstance(m2m, dict):
        raise M2MWriteError(
            "m2m must be an object mapping relationship names to objects "
            'with "add", "update" and "remove" lists'
        )
    check_m2m_item_count(sum(count_m2m_items(body) for body in m2m.values()))
    # As for the link API, which needs view-table on the table
    if m2m and not await datasette.allowed(
        action="view-table",
        resource=TableResource(database=db.name, table=table),
        actor=request.actor,
    ):
        raise M2MWriteError(f"Permission denied: need view-table on {table}", 403)
    plans = []
    errors = []
    for name, body in m2m.items():
        try:
            displayed = await find_editable_relation(
                datasette, request, db, table, name
            )
            plan = await M2MWritePlan.prepare(
                datasette, request, db, table, displayed, body
            )
        except M2MWriteError as e:
            errors.append(_prefixed(name, e))
            continue
        plan.name = name
        plans.append(plan)
    if errors:
        raise M2MWriteError(
            [message for error in errors for message in error.errors],
            403 if any(error.status == 403 for error in errors) else 400,
        )
    return plans


def check_row_m2m_update(plans, update, row):
    """
    Refuse a row update that changes the column a relationship links with,
    as well as changing that relationship's links
    """
    for plan in plans:
        column = plan.relation.table_column
        if column in update and update[column] != row[column]:
            raise M2MWriteError(
                f"m2m.{plan.name}: Cannot change {column} and the links that "
                "use it in one request"
            )


def write_row_m2m(conn, plans, row):
    """
    Carry out ``plans`` for ``row``, inside the transaction that ``conn`` is
    in. ``row`` must have been read in that transaction, see
    ``reread_row()``. Returns ``[(plan, near_value, result)]``. Any error is raised as an
    ``M2MWriteError`` naming the relationship, for the caller to roll back.
    """
    errors = []
    for plan in plans:
        # Every missing value of every relationship, before writing any
        try:
            plan.resolve_add_values(conn)
        except M2MWriteError as e:
            errors.append(_prefixed(plan.name, e))
    if errors:
        raise M2MWriteError([m for error in errors for m in error.errors])
    done = []
    for plan in plans:
        try:
            near_value = _near_value(row, plan.relation)
        except M2MWriteError as e:
            raise _prefixed(plan.name, e)
        try:
            result = plan.write(conn, near_value)
        except M2MWriteError as e:
            raise _prefixed(plan.name, e)
        except Exception as e:  # noqa: BLE001
            # Mirrors the other write endpoints
            raise M2MWriteError(f"m2m.{plan.name}: {e}")
        done.append((plan, near_value, result))
    return done


async def row_m2m_events_and_response(datasette, request, done, row, pks):
    """
    After the write has been committed: track the events for each
    relationship, in order, and return the ``m2m`` key of the response
    """
    for plan, near_value, result in done:
        for event in plan.events(request.actor, near_value, result):
            await datasette.track_event(event)
    response = {}
    for plan, _, result in done:
        response[plan.name] = await plan.response(request, row, pks, result)
    return response
