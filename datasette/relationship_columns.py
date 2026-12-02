"""
Choosing the relationship columns of the table page: the many-to-many
columns and the columns for tables with a foreign key that points at the
table, with ``?_col=`` and ``?_nocol=``, like the table's own columns.

A relationship column is ``m2m:NAME`` for a many-to-many relationship, such
as ``m2m:movie_actors``, or ``ref:TABLE.COLUMN`` for a table that points
here, such as ``ref:reviews.movie_id``. ``?_col=`` is the complete list of
columns to show, in order: with it, only the relationship columns it lists
are shown, in place among the table's own columns. Without it the default
ones follow the table's own columns. ``?_nocol=`` hides relationship
columns too. A column of the table whose
name looks like a relationship column is a column of the table.
"""

import asyncio
from dataclasses import dataclass, field

from datasette.m2m import (
    _candidate_relationships,
    _column_is_indexed,
    _memoized,
    boolean_arg,
    detected_m2m_relations_for_table,
    displayed_m2m_relations_for_table,
    incoming_foreign_keys_for_table,
    m2m_detected_count,
    m2m_display_available,
    parse_m2m_name,
)
from datasette.resources import TableResource
from datasette.utils.asgi import BadRequest

M2M = "m2m"
REF = "ref"
KINDS = (M2M, REF)


@dataclass
class RelSelection:
    # [(kind, name)] listed in ?_col=, in order, or None without ?_col=
    explicit: list | None = None
    # {(kind, name)} from ?_nocol=
    hidden: set = field(default_factory=set)

    @property
    def active(self):
        return self.explicit is not None or bool(self.hidden)


def is_relationship_value(value):
    "True for a ``?_col=`` or ``?_nocol=`` value that names a relationship column"
    kind, sep, name = value.partition(":")
    return bool(sep) and kind in KINDS and bool(name)


def _relationship_values(request, arg, table_columns):
    return [
        tuple(value.split(":", 1))
        for value in request.args.getlist(arg)
        if is_relationship_value(value) and value not in table_columns
    ]


def rel_selection(request, table_columns=()):
    """
    The relationship columns that ``?_col=`` and ``?_nocol=`` choose. Values
    in ``table_columns`` are columns of the table, not relationships.
    """
    explicit = None
    if "_col" in request.args:
        explicit = _relationship_values(request, "_col", table_columns)
    hidden = set(_relationship_values(request, "_nocol", table_columns))
    return RelSelection(explicit, hidden)


def choose(kind, available, default, selection):
    """
    The names of the ``kind`` columns to show, in order, from ``available``
    (every name that can be shown) and ``default`` (those shown without
    ``?_col=``). Raises ``BadRequest`` for a name that is not
    available.
    """
    if selection.explicit is not None:
        names = [name for k, name in selection.explicit if k == kind]
    else:
        names = list(default)
    hidden = {name for k, name in selection.hidden if k == kind}
    bad = [
        name
        for name in (names if selection.explicit is not None else []) + sorted(hidden)
        if name not in available
    ]
    if bad:
        raise BadRequest(
            "_col={} - invalid relationships".format(
                ", ".join(f"{kind}:{name}" for name in bad)
            )
        )
    return [name for name in dict.fromkeys(names) if name not in hidden]


def m2m_disabled(request):
    "True if ?_nom2m=1 asks for no many-to-many relationships"
    return boolean_arg(request, "_nom2m")


def incoming_name(fk):
    "The name of an incoming foreign key's column, such as books.author_id"
    return "{}.{}".format(fk["other_table"], fk["other_column"])


# Columns for tables that point here shown by default, the first in table
# name order
INCOMING_COLUMNS_LIMIT = 10


class TableRelationships:
    """
    The relationship columns a table can show, worked out once per request
    for every extra that needs them, see ``table_relationships()``. Each
    method works its answer out the first time it is called, so a page only
    pays for what it uses: every relationship beyond the default ones is
    only resolved when ``?_col=`` or ``?_nocol=`` lists relationships.
    """

    def __init__(self, datasette, request, db, table):
        self.datasette = datasette
        self.request = request
        self.db = db
        self.table = table
        self._results = {}

    async def _once(self, key, fn):
        # A task, so that extras running at the same time share one result
        if key not in self._results:
            self._results[key] = asyncio.ensure_future(fn())
        return await asyncio.shield(self._results[key])

    @property
    def m2m_on(self):
        "False for ?_nom2m=1, or without SQLite's JSON functions"
        return not m2m_disabled(self.request) and m2m_display_available()

    async def _m2m_config(self):
        config = (await self.datasette.table_config(self.db.name, self.table)) or {}
        return config.get("m2m")

    async def default_m2m(self):
        "The many-to-many relationships shown without ``?_col=``"

        async def fn():
            if not self.m2m_on:
                return []
            return await displayed_m2m_relations_for_table(
                self.datasette, self.request, self.db.name, self.table
            )

        return list(await self._once("default_m2m", fn))

    async def available_m2m(self):
        """
        Every many-to-many relationship that can be shown: those in the
        ``m2m`` configuration list if there is one, otherwise every one
        detected, including those beyond the first
        ``M2M_DETECTED_DISPLAY_LIMIT``.
        """

        async def fn():
            if not self.m2m_on:
                return []
            m2m_config = await self._m2m_config()
            if m2m_config is False:
                return []
            if isinstance(m2m_config, list):
                return await self.default_m2m()
            return await detected_m2m_relations_for_table(
                self.datasette, self.request, self.db.name, self.table
            )

        return list(await self._once("available_m2m", fn))

    async def junction_names(self):
        """
        The tables that could be junction tables of the many-to-many
        relationships, from the cached foreign key index and the
        configuration alone, without resolving them or checking
        permissions. Empty when many-to-many relationships are turned off.
        """

        async def fn():
            if not self.m2m_on:
                return set()
            m2m_config = await self._m2m_config()
            if m2m_config is False:
                return set()
            names = {
                junction
                for junction, _, _ in await _candidate_relationships(
                    self.db, self.table
                )
            }
            if isinstance(m2m_config, list):
                for entry in m2m_config:
                    name = entry.get("name") if isinstance(entry, dict) else entry
                    if isinstance(name, str) and name:
                        try:
                            names.add(parse_m2m_name(name)[0])
                        except BadRequest:
                            pass
            return names

        return await self._once("junction_names", fn)

    async def available_incoming(self):
        """
        Every foreign key from another table that can be shown as a column:
        on a single column that points at the table's single-column primary
        key, from a table the actor can view, with an index on the
        referencing column, so each page reads only the rows it shows. The
        junction tables of the many-to-many relationships are left out,
        whether or not they are shown, so that hiding one does not turn its
        junction table into a column of its own.
        """

        async def fn():
            pks = await self.db.primary_keys(self.table)
            if len(pks) != 1 or not m2m_display_available():
                return []
            junctions = await self.junction_names()
            relations = []
            allowed = {}
            for fk in await incoming_foreign_keys_for_table(self.db, self.table):
                other_table = fk["other_table"]
                if other_table in junctions:
                    continue
                if (fk["column"] or pks[0]) != pks[0]:
                    continue
                if not await _column_is_indexed(
                    self.db, other_table, fk["other_column"]
                ):
                    continue
                if other_table not in allowed:
                    allowed[other_table] = await self.datasette.allowed(
                        action="view-table",
                        resource=TableResource(
                            database=self.db.name, table=other_table
                        ),
                        actor=self.request.actor,
                    )
                if allowed[other_table]:
                    relations.append(fk)
            return relations

        return list(await self._once("available_incoming", fn))

    async def default_incoming(self):
        "The foreign keys shown as columns without ``?_col=``"
        return (await self.available_incoming())[:INCOMING_COLUMNS_LIMIT]

    async def selection(self):
        async def fn():
            return rel_selection(self.request, await self.db.table_columns(self.table))

        return await self._once("selection", fn)

    async def chosen_m2m(self):
        """
        The many-to-many relationships to show, in order, or None for the
        default ones when neither ``?_col=`` nor ``?_nocol=`` chooses any.
        """
        selection = await self.selection()
        if not selection.active:
            return None
        by_name = {
            displayed.name: displayed for displayed in await self.available_m2m()
        }
        default = [displayed.name for displayed in await self.default_m2m()]
        return [by_name[name] for name in choose(M2M, by_name, default, selection)]

    async def chosen_incoming(self):
        "The foreign keys to show as columns, in order"
        by_name = {incoming_name(fk): fk for fk in await self.available_incoming()}
        default = [incoming_name(fk) for fk in await self.default_incoming()]
        return [
            by_name[name]
            for name in choose(REF, by_name, default, await self.selection())
        ]

    async def capped(self):
        """
        The number of many-to-many relationships detected, if only the first
        ``M2M_DETECTED_DISPLAY_LIMIT`` are shown by default, otherwise None
        """

        async def fn():
            if not self.m2m_on or (await self.selection()).active:
                return None
            return await m2m_detected_count(self.datasette, self.db.name, self.table)

        return await self._once("capped", fn)


async def table_relationships(datasette, request, db, table):
    "The ``TableRelationships`` for ``table``, one for each request"

    async def make():
        return TableRelationships(datasette, request, db, table)

    return await _memoized(datasette, request, db.name, ("relationships", table), make)


def order_relationship_columns(request, m2m_columns, incoming_columns, display_rows):
    """
    The many-to-many columns and the columns for tables that point here, as
    one list in the order ``?_col=`` gives, or many-to-many columns first
    without it: ``[{"kind", "value", "header"}]``, where ``header`` is the
    column's entry in ``m2m_columns`` or ``incoming_columns``. Each of
    ``display_rows`` gets a matching ``relationship_cells`` list of
    ``{"kind", "cell"}``.
    """
    columns = [
        {"kind": M2M, "value": f"{M2M}:{header['name']}", "header": header}
        for header in m2m_columns or []
    ] + [
        {"kind": REF, "value": f"{REF}:{header['name']}", "header": header}
        for header in incoming_columns or []
    ]
    selection = rel_selection(request)
    if selection.explicit is not None:
        position = {
            f"{kind}:{name}": i for i, (kind, name) in enumerate(selection.explicit)
        }
        columns.sort(key=lambda column: position.get(column["value"], len(position)))
    for row in display_rows:
        cells = {
            M2M: {cell["name"]: cell for cell in row.m2m_cells},
            REF: {cell["name"]: cell for cell in row.incoming_cells},
        }
        row.relationship_cells = [
            {
                "kind": column["kind"],
                "cell": cells[column["kind"]][column["header"]["name"]],
            }
            for column in columns
        ]
    return columns


async def relationship_column_choices(datasette, request, db, table, columns):
    """
    For the "Choose columns" dialog: ``{"choices": [...], "default": [...]}``.
    ``choices`` has every relationship column that can be shown, the shown
    ones (``columns``, from ``order_relationship_columns()``) first in their
    order, each as ``{"value", "label", "via", "checked"}``, where ``value``
    is its ``?_col=`` value. ``default`` lists the values of the columns
    shown without ``?_col=``, in order.
    """
    relationships = await table_relationships(datasette, request, db, table)
    choices = []
    for column in columns or []:
        header = column["header"]
        if column["kind"] == M2M:
            label, via = header["label"], f"via {header['junction']}"
        else:
            label, via = header["table"], f"where {header['column']} = this"
        choices.append(
            {"value": column["value"], "label": label, "via": via, "checked": True}
        )
    shown = {choice["value"] for choice in choices}
    # The default relationships that are hidden. Those beyond the first
    # M2M_DETECTED_DISPLAY_LIMIT can be listed in ?_col=, but working
    # them all out for every page would cost more for each junction table
    default_m2m = await relationships.default_m2m()
    for displayed in default_m2m:
        value = f"{M2M}:{displayed.name}"
        if value not in shown:
            choices.append(
                {
                    "value": value,
                    "label": displayed.label,
                    "via": f"via {displayed.relation.junction}",
                    "checked": False,
                }
            )
    for fk in await relationships.available_incoming():
        value = f"{REF}:{incoming_name(fk)}"
        if value not in shown:
            choices.append(
                {
                    "value": value,
                    "label": fk["other_table"],
                    "via": "where {} = this".format(fk["other_column"]),
                    "checked": False,
                }
            )
    default = [f"{M2M}:{displayed.name}" for displayed in default_m2m]
    default += [
        f"{REF}:{incoming_name(fk)}" for fk in await relationships.default_incoming()
    ]
    return {"choices": choices, "default": default}


def mixed_table_columns(request, display_columns, relationship_columns, display_rows):
    """
    Every column of the table page, in order: ``{"kind": "col", "column"}``
    for the table's own columns and ``{"kind", "value", "header"}`` from
    ``relationship_columns`` for the others. Relationship columns listed in
    ``?_col=`` go after the column listed before them there, or before the
    first listed column; the others go at the end. Each of
    ``display_rows`` gets a matching ``ordered_cells`` list.
    """
    col_values = request.args.getlist("_col")
    names = [column["name"] for column in display_columns]
    after = {}
    last = None
    for value in col_values:
        if value in names:
            last = value
        elif is_relationship_value(value):
            after.setdefault(value, last)
    first_listed = next((value for value in col_values if value in names), None)
    placed = {}
    at_end = []
    for column in relationship_columns:
        if column["value"] in after:
            placed.setdefault(after[column["value"]], []).append(column)
        else:
            at_end.append(column)
    ordered = []
    for column in display_columns:
        if column["name"] == first_listed:
            ordered.extend(placed.pop(None, []))
        ordered.append({"kind": "col", "column": column})
        ordered.extend(placed.pop(column["name"], []))
    for columns in placed.values():
        ordered.extend(columns)
    ordered.extend(at_end)
    for row in display_rows:
        cells = {cell["column"]: cell for cell in row.cells}
        relationship_cells = {
            column["value"]: cell
            for column, cell in zip(relationship_columns, row.relationship_cells)
        }
        row.ordered_cells = [
            (
                {"kind": "col", "cell": cells[item["column"]["name"]]}
                if item["kind"] == "col"
                else relationship_cells[item["value"]]
            )
            for item in ordered
        ]
    return ordered
