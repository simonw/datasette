"""
Many-to-many relationships between tables, used by the ``?_m2m.`` filters
and the ``?_facet_m2m=`` facet.

A table T has a many-to-many relationship with another table O through a
junction table J when J has a foreign key to T and a foreign key to O. The
relationship is named after the junction table, because two different
junction tables can connect the same pair of tables (for example
``movie_actors`` and ``movie_directors``).

The foreign key in J that points at O is the "far" column. It can be left out
when J has exactly one foreign key that does not point at T. When it is
given, the "near" column is the one remaining foreign key in J that points
at T, which also covers junction tables that connect a table to itself.
"""

import re
from dataclasses import dataclass

from datasette.resources import TableResource
from datasette.utils import escape_sqlite, tilde_decode, tilde_encode
from datasette.utils.asgi import BadRequest

M2M_PREFIX = "_m2m."
M2M_LOOKUPS = ("exact", "not", "in", "notin")

# A strict test for values that SQLite would compare as numbers, used for
# junction columns declared without a type, which have no affinity
_NUMERIC_RE = re.compile(r"^[+-]?(\d+(\.\d*)?|\.\d+)([eE][+-]?\d+)?$")


@dataclass
class M2MRelation:
    # The table being filtered or faceted
    table: str
    # Column in ``table`` referenced by the junction table
    table_column: str
    junction: str
    # Column in the junction table that references ``table``
    near_column: str
    # Column in the junction table that references ``other_table``
    far_column: str
    other_table: str
    other_column: str
    # True if far_column was declared without a type (no affinity)
    far_column_untyped: bool
    # True if far_column was needed to identify the relationship
    far_column_explicit: bool

    @property
    def name(self):
        "The relationship's name, as used in query string keys"
        name = tilde_encode(self.junction)
        if self.far_column_explicit:
            name += "." + tilde_encode(self.far_column)
        return name

    def subquery(self, far_sql):
        """
        SQL for the values of ``table_column`` whose rows are related to
        values of ``far_column`` that match ``far_sql``, for example
        ``= :m2m_0``. Nulls are excluded so ``not in`` stays correct.
        """
        return (
            "select {near} from {junction} where {near} is not null and {far} {far_sql}"
        ).format(
            near=escape_sqlite(self.near_column),
            junction=escape_sqlite(self.junction),
            far=escape_sqlite(self.far_column),
            far_sql=far_sql,
        )

    def value_placeholders(self, param, value):
        """
        Placeholders for comparing ``far_column`` to one string value from the
        query string. Typed columns convert the string themselves; for an
        untyped column a numeric-looking value is also compared as a number.
        """
        if self.far_column_untyped and _NUMERIC_RE.match(value.strip()):
            return [f":{param}", f"cast(:{param} as numeric)"]
        return [f":{param}"]


def parse_m2m_key(key):
    """
    Parse a query string key such as ``_m2m.junction``,
    ``_m2m.junction.column`` or ``_m2m.junction__not`` into
    ``(junction, far_column_or_None, lookup)``. Returns None if the key is
    not an ``_m2m.`` key.
    """
    if not key.startswith(M2M_PREFIX):
        return None
    rest = key[len(M2M_PREFIX) :]
    lookup = "exact"
    if "__" in rest:
        name, possible_lookup = rest.rsplit("__", 1)
        if possible_lookup in M2M_LOOKUPS:
            rest, lookup = name, possible_lookup
    junction, far_column = parse_m2m_name(rest)
    return junction, far_column, lookup


def parse_m2m_name(name):
    """
    Parse a relationship name, ``junction`` or ``junction.column``, with each
    part tilde-encoded, into ``(junction, far_column_or_None)``.
    """
    bits = name.split(".")
    if len(bits) > 2 or not all(bits):
        raise BadRequest(
            f"Invalid _m2m relationship {name!r}: use <table> or <table>.<column>, "
            "with any full stops in names tilde-encoded as ~2E"
        )
    junction = tilde_decode(bits[0])
    far_column = tilde_decode(bits[1]) if len(bits) == 2 else None
    return junction, far_column


def _same_table(a, b):
    # SQLite table names are case-insensitive, and foreign key declarations
    # can spell the target with different casing
    return a is not None and b is not None and a.lower() == b.lower()


async def resolve_m2m_relation(
    datasette, request, database, table, junction, far_column
):
    """
    Return the ``M2MRelation`` for ``table`` through ``junction``, or raise
    ``BadRequest`` explaining why there is no such relationship.

    The actor must be able to view the junction table. A table that does not
    exist and a table the actor cannot view give the same error, so this
    cannot be used to find out which tables exist.
    """
    db = datasette.get_database(database)
    not_found = BadRequest(
        f"Invalid _m2m: {junction} is not a many-to-many table for {table}"
    )
    if not await db.table_exists(junction):
        raise not_found
    if not await datasette.allowed(
        action="view-table",
        resource=TableResource(database=database, table=junction),
        actor=request.actor,
    ):
        raise not_found

    foreign_keys = await db.foreign_keys_for_table(junction)
    if far_column is not None:
        far = [fk for fk in foreign_keys if fk["column"] == far_column]
        if not far:
            raise BadRequest(
                f"Invalid _m2m: {junction}.{far_column} is not a foreign key"
            )
        far_fk = far[0]
        near = [
            fk
            for fk in foreign_keys
            if fk["column"] != far_column and _same_table(fk["other_table"], table)
        ]
    else:
        near = [fk for fk in foreign_keys if _same_table(fk["other_table"], table)]
        far = [fk for fk in foreign_keys if not _same_table(fk["other_table"], table)]
        if len(far) != 1:
            if not near:
                raise not_found
            options = ", ".join(
                f"_m2m.{tilde_encode(junction)}.{tilde_encode(fk['column'])}"
                for fk in far
            )
            raise BadRequest(
                f"Invalid _m2m: {junction} has {len(far)} foreign keys to other "
                f"tables, specify which one to use: {options}"
            )
        far_fk = far[0]
    if len(near) != 1:
        if not near:
            raise not_found
        raise BadRequest(
            f"Invalid _m2m: {junction} has {len(near)} foreign keys to {table}"
        )
    near_fk = near[0]

    table_column = near_fk["other_column"]
    if table_column is None:
        pks = await db.primary_keys(table)
        if len(pks) != 1:
            raise not_found
        table_column = pks[0]

    other_table = far_fk["other_table"]
    other_column = far_fk["other_column"]
    if other_column is None:
        other_pks = (
            await db.primary_keys(other_table)
            if await db.table_exists(other_table)
            else []
        )
        other_column = other_pks[0] if len(other_pks) == 1 else None

    far_column_type = next(
        (
            column.type
            for column in await db.table_column_details(junction)
            if column.name == far_fk["column"]
        ),
        "",
    )
    return M2MRelation(
        table=table,
        table_column=table_column,
        junction=junction,
        near_column=near_fk["column"],
        far_column=far_fk["column"],
        other_table=other_table,
        other_column=other_column,
        far_column_untyped=(far_column_type or "").strip().upper() in ("", "BLOB"),
        far_column_explicit=far_column is not None,
    )


async def m2m_relations_for_table(datasette, request, database, table):
    """
    All the many-to-many relationships for ``table`` that the actor can see,
    used for suggesting facets. Junction tables that need a far column to be
    specified are listed once for each foreign key to another table.
    """
    db = datasette.get_database(database)
    if not await db.table_exists(table):
        return []
    # One query for every single-column foreign key in the database, rather
    # than a PRAGMA per table. Compound foreign keys share an id and are
    # skipped, as they are by get_outbound_foreign_keys()
    results = await db.execute("""
        select m.name as junction, f."from" as column, f."table" as other_table
        from sqlite_master m, pragma_foreign_key_list(m.name) f
        where m.type = 'table'
        and (
            select count(*) from pragma_foreign_key_list(m.name) f2
            where f2.id = f.id
        ) = 1
        order by m.name, f.id
    """)
    foreign_keys_by_junction = {}
    for row in results.rows:
        foreign_keys_by_junction.setdefault(row["junction"], []).append(
            (row["column"], row["other_table"])
        )
    relations = []
    for junction, foreign_keys in foreign_keys_by_junction.items():
        if not any(_same_table(other, table) for _, other in foreign_keys):
            continue
        far = [
            column for column, other in foreign_keys if not _same_table(other, table)
        ]
        if not far:
            continue
        far_columns = [None] if len(far) == 1 else far
        for far_column in far_columns:
            try:
                relations.append(
                    await resolve_m2m_relation(
                        datasette, request, database, table, junction, far_column
                    )
                )
            except BadRequest:
                continue
    return relations
