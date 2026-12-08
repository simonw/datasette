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
    detected_m2m_relations_for_table,
    displayed_m2m_relations_for_table,
    incoming_foreign_keys_for_table,
    m2m_display_available,
    m2m_relation_name,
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

    def listed(self):
        "Every ``(kind, name)`` that ``?_col=`` or ``?_nocol=`` names"
        return list(self.explicit or []) + sorted(self.hidden)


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
    for arg, listed in (
        ("_col", names if selection.explicit is not None else []),
        ("_nocol", sorted(hidden)),
    ):
        bad = [name for name in listed if name not in available]
        if bad:
            raise BadRequest(
                "{}={} - invalid relationships".format(
                    arg, ", ".join(f"{kind}:{name}" for name in bad)
                )
            )
    return [name for name in dict.fromkeys(names) if name not in hidden]


# ?_ref.TABLE.COLUMN=1 keeps the rows that TABLE has rows pointing at through
# its foreign key COLUMN, =0 the rows it has none for. TABLE and COLUMN are
# tilde-encoded, as in ?_m2m. filters.
REF_FILTER_PREFIX = "_ref."
REF_FILTER_LOOKUPS = (("exact__1", "has any"), ("exact__0", "has none"))


def ref_filter_key(fk):
    return REF_FILTER_PREFIX + m2m_relation_name(fk["other_table"], fk["other_column"])


def parse_ref_filter_key(key):
    "``(table, column)`` for a ``?_ref.TABLE.COLUMN`` key, or None"
    if not key.startswith(REF_FILTER_PREFIX):
        return None
    name = key[len(REF_FILTER_PREFIX) :].removesuffix("__exact")
    table, column = parse_m2m_name(name)
    if column is None:
        raise BadRequest(f"Invalid {key}: it needs a table and a column")
    return table, column


async def ref_filter_ui(datasette, request, db, table):
    """
    Data for the filter form: ``incoming`` lists the tables that point here
    that can be chosen in its column select, ``incoming_rows`` has one entry
    for each ``?_ref.`` filter in the URL.
    """
    relationships = await table_relationships(datasette, request, db, table)
    by_value = {}
    for fk in await relationships.available_incoming():
        by_value[ref_filter_key(fk)] = {
            "value": ref_filter_key(fk),
            "label": "{} (where {} = this)".format(
                fk["other_table"], fk["other_column"]
            ),
            "table": fk["other_table"],
            "column": fk["other_column"],
        }
    rows = []
    for key in request.args:
        parsed = parse_ref_filter_key(key)
        if parsed is None:
            continue
        entry = by_value.get(REF_FILTER_PREFIX + m2m_relation_name(*parsed))
        if entry is None:
            continue
        for value in request.args.getlist(key):
            rows.append({"relation": entry, "value": value})
    return {
        "incoming": list(by_value.values()),
        "incoming_rows": rows,
        "incoming_lookups": list(REF_FILTER_LOOKUPS),
    }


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
        "False without SQLite's JSON functions"
        return m2m_display_available()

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

    async def named_m2m(self, names):
        """
        ``{name: relationship}`` for those of ``names`` that can be shown:
        the default ones, and without an ``m2m`` configuration list any
        other detected relationship, including those beyond the first
        ``M2M_DETECTED_DISPLAY_LIMIT``. Only the relationships named are
        resolved, so a ``?_col=`` URL costs no more than the default page
        however many junction tables there are.
        """
        by_name = {displayed.name: displayed for displayed in await self.default_m2m()}
        m2m_config = await self._m2m_config() if self.m2m_on else False
        if m2m_config is False or isinstance(m2m_config, list):
            return by_name
        for name in dict.fromkeys(names):
            if name not in by_name:
                for displayed in await detected_m2m_relations_for_table(
                    self.datasette, self.request, self.db.name, self.table, name
                ):
                    by_name[displayed.name] = displayed
        return by_name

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
        by_name = await self.named_m2m(
            [name for kind, name in selection.listed() if kind == M2M]
        )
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


async def table_relationships(datasette, request, db, table):
    "The ``TableRelationships`` for ``table``, one for each request"

    async def make():
        return TableRelationships(datasette, request, db, table)

    return await _memoized(datasette, request, db.name, ("relationships", table), make)


def table_columns(
    request,
    display_columns,
    display_rows,
    m2m_headers,
    m2m_cells,
    incoming_headers,
    incoming_cells,
):
    """
    Every column of the table page, in order, as one list,
    and a matching ``table_cells`` list for each of ``display_rows``.

    Each column is ``{"kind", "value", "label", "via", "header"}``: ``kind``
    is ``"col"`` for the table's own columns, ``"m2m"`` for a many-to-many
    relationship or ``"ref"`` for a table that points here; ``value`` is its
    ``?_col=`` value; ``label`` and ``via``, such as ``"people"`` and
    ``"via movie_actors"``, describe it; ``header`` is the display column, or
    the relationship's header. Each cell is ``{"kind", "cell"}``.

    Relationship columns listed in ``?_col=`` go after the column listed
    before them there, or before the first listed column. Without ``?_col=``
    they follow the table's own columns, many-to-many relationships first.
    ``m2m_cells`` and ``incoming_cells`` have a list of cells for each row.
    """
    relationships = [
        {
            "kind": M2M,
            "value": f"{M2M}:{header['name']}",
            "label": header["label"],
            "via": f"via {header['junction']}",
            "header": header,
            "index": i,
        }
        for i, header in enumerate(m2m_headers)
    ] + [
        {
            "kind": REF,
            "value": f"{REF}:{header['name']}",
            "label": header["table"],
            "via": f"where {header['column']} = this",
            "header": header,
            "index": i,
        }
        for i, header in enumerate(incoming_headers)
    ]
    col_values = request.args.getlist("_col")
    names = [column["name"] for column in display_columns]
    position = {value: i for i, value in enumerate(col_values)}
    relationships.sort(key=lambda column: position.get(column["value"], len(position)))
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
    for column in relationships:
        if column["value"] in after:
            placed.setdefault(after[column["value"]], []).append(column)
        else:
            at_end.append(column)
    columns = []
    for column in display_columns:
        if column["name"] == first_listed:
            columns.extend(placed.pop(None, []))
        columns.append(
            {
                "kind": "col",
                "value": (
                    None if column.get("is_special_link_column") else column["name"]
                ),
                "label": column["name"],
                "via": None,
                "header": column,
            }
        )
        columns.extend(placed.pop(column["name"], []))
    for left in placed.values():
        columns.extend(left)
    columns.extend(at_end)
    for i, row in enumerate(display_rows):
        own = {cell["column"]: cell for cell in row.cells}
        row.table_cells = [
            {
                "kind": column["kind"],
                "cell": (
                    own[column["header"]["name"]]
                    if column["kind"] == "col"
                    else (m2m_cells if column["kind"] == M2M else incoming_cells)[i][
                        column["index"]
                    ]
                ),
            }
            for column in columns
        ]
    for column in columns:
        column.pop("index", None)
    return columns


async def relationship_column_choices(datasette, request, db, table, columns):
    """
    For the "Choose columns" dialog: ``{"choices": [...], "default": [...]}``.
    ``choices`` has every relationship column that can be shown, the shown
    ones (from ``columns``, the ``table_columns``) first in their order, each
    as ``{"value", "label", "via", "checked"}``, where ``value`` is its
    ``?_col=`` value. ``default`` lists the values of the columns shown
    without ``?_col=``, in order.
    """
    relationships = await table_relationships(datasette, request, db, table)
    choices = [
        {
            "value": column["value"],
            "label": column["label"],
            "via": column["via"],
            "checked": True,
        }
        for column in columns or []
        if column["kind"] != "col"
    ]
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
