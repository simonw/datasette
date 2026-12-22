import json
import math
import re
from typing import ClassVar

from markupsafe import Markup, escape

from datasette import hookimpl
from datasette.m2m import m2m_value_labels, parse_m2m_key, resolve_m2m_relation
from datasette.resources import DatabaseResource, TableResource
from datasette.utils.asgi import BadRequest
from datasette.views.base import DatasetteError

from .utils import (
    decode_key_value,
    detect_json1,
    escape_sqlite,
    key_value_display,
)


@hookimpl(specname="filters_from_request")
def where_filters(request, database, datasette):
    # This one deals with ?_where=
    async def inner():
        where_clauses = []
        extra_wheres_for_ui = []
        if "_where" in request.args:
            if not await datasette.allowed(
                action="execute-sql",
                resource=DatabaseResource(database=database),
                actor=request.actor,
            ):
                raise DatasetteError("_where= is not allowed", status=403)
            else:
                where_clauses.extend(request.args.getlist("_where"))
                extra_wheres_for_ui = [
                    {
                        "text": text,
                        "remove_url": datasette.urls.modify(
                            request, remove={"_where": text}
                        ),
                    }
                    for text in request.args.getlist("_where")
                ]

        return FilterArguments(
            where_clauses,
            extra_context={
                "extra_wheres_for_ui": extra_wheres_for_ui,
            },
        )

    return inner


@hookimpl(specname="filters_from_request")
def search_filters(request, database, table, datasette):
    # ?_search= and _search_colname=
    async def inner():
        where_clauses = []
        params = {}
        human_descriptions = []
        extra_context = {}

        # Figure out which trusted fts_table to use. Query string parameters can
        # repeat this mapping (for backwards compatibility), but must not select
        # a different table or primary key.
        table_metadata = await datasette.table_config(database, table)
        db = datasette.get_database(database)
        fts_table = table_metadata.get("fts_table")
        fts_table = fts_table or await db.fts_table(table)
        fts_pk = table_metadata.get("fts_pk", "rowid")
        requested_fts_table = request.args.get("_fts_table")
        requested_fts_pk = request.args.get("_fts_pk")
        if (requested_fts_table and requested_fts_table != fts_table) or (
            requested_fts_pk and requested_fts_pk != fts_pk
        ):
            raise BadRequest("Invalid _fts_table or _fts_pk")
        search_args = {
            key: request.args[key]
            for key in request.args
            if key.startswith("_search") and key != "_searchmode"
        }
        search = ""
        search_mode_raw = table_metadata.get("searchmode") == "raw"
        # Or set search mode from the querystring
        qs_searchmode = request.args.get("_searchmode")
        if qs_searchmode == "escaped":
            search_mode_raw = False
        if qs_searchmode == "raw":
            search_mode_raw = True

        extra_context["supports_search"] = bool(fts_table)

        if fts_table and search_args:
            await datasette.ensure_permission(
                action="view-table",
                resource=TableResource(database=database, table=fts_table),
                actor=request.actor,
            )
            if "_search" in search_args:
                # Simple ?_search=xxx
                search = search_args["_search"]
                where_clauses.append(
                    "{fts_pk} in (select rowid from {fts_table} where {fts_table} match {match_clause})".format(
                        fts_table=escape_sqlite(fts_table),
                        fts_pk=escape_sqlite(fts_pk),
                        match_clause=(
                            ":search" if search_mode_raw else "escape_fts(:search)"
                        ),
                    )
                )
                human_descriptions.append(f'search matches "{search}"')
                params["search"] = search
                extra_context["search"] = search
            else:
                # More complex: search against specific columns
                for i, (key, search_text) in enumerate(search_args.items()):
                    search_col = key.split("_search_", 1)[1]
                    if search_col not in await db.table_columns(fts_table):
                        raise BadRequest("Cannot search by that column")

                    where_clauses.append(
                        "rowid in (select rowid from {fts_table} where {search_col} match {match_clause})".format(
                            fts_table=escape_sqlite(fts_table),
                            search_col=escape_sqlite(search_col),
                            match_clause=(
                                f":search_{i}"
                                if search_mode_raw
                                else f"escape_fts(:search_{i})"
                            ),
                        )
                    )
                    human_descriptions.append(
                        f'search column "{search_col}" matches "{search_text}"'
                    )
                    params[f"search_{i}"] = search_text
                    extra_context["search"] = search_text

        return FilterArguments(where_clauses, params, human_descriptions, extra_context)

    return inner


@hookimpl(specname="filters_from_request")
def m2m_filters(request, database, table, datasette):
    # ?_m2m.junction_table=value and ?_m2m.junction_table.column=value
    async def inner():
        where_clauses = []
        params = {}
        human_descriptions = []

        if "_through" in request.args:
            # Removed in 1.0. The table page redirects it to ?_m2m. before
            # filters run, but other views that use these filters, such as
            # /-/count and /-/fragment, get here: without this it would be
            # silently ignored and every row counted or returned
            raise BadRequest(
                "?_through= has been replaced by ?_m2m.<table>.<column>=<value>"
            )

        for key in request.args:
            parsed = parse_m2m_key(key)
            if parsed is None:
                continue
            junction, far_column, lookup = parsed
            relation = await resolve_m2m_relation(
                datasette, request, database, table, junction, far_column
            )
            for value in request.args.getlist(key):
                if lookup in ("in", "notin"):
                    values = _split_m2m_values(value)
                else:
                    values = [value]
                placeholders = []
                for individual_value in values:
                    param = f"m2m_{len(params)}"
                    params[param] = individual_value
                    placeholders.extend(
                        relation.value_placeholders(param, individual_value)
                    )
                negate = lookup in ("not", "notin")
                table_column = escape_sqlite(relation.table_column)
                clause = "{table_column} {op} ({subquery})".format(
                    table_column=table_column,
                    op="not in" if negate else "in",
                    subquery=relation.subquery(
                        "in ({})".format(", ".join(placeholders))
                    ),
                )
                if negate:
                    # NULL NOT IN (non-empty list) is unknown, so those rows
                    # would be dropped. They have no link to the value either.
                    clause = f"({clause} or {table_column} is null)"
                where_clauses.append(clause)
                labels = await m2m_value_labels(
                    datasette, request, database, relation, values
                )
                described = ", ".join(f'"{labels.get(v, v)}"' for v in values)
                # The same words as the filter form: "subjects has "Dams""
                verb = {
                    "exact": "has",
                    "not": "does not have",
                    "in": "has any of",
                    "notin": "has none of",
                }[lookup]
                if lookup in ("in", "notin"):
                    described = f"[{described}]"
                human_descriptions.append(
                    HumanDescription(
                        f"{relation.other_table} {verb} {described}",
                        Markup("{} {} {}").format(
                            relation.other_table, verb, filter_pills(values, labels)
                        ),
                    )
                )

        return FilterArguments(where_clauses, params, human_descriptions)

    return inner


@hookimpl(specname="filters_from_request")
def ref_filters(request, database, table, datasette):
    # ?_ref.other_table.column=1 for rows that other_table points at, =0
    # for rows it does not
    async def inner():
        from datasette.relationship_columns import (
            parse_ref_filter_key,
            table_relationships,
        )

        where_clauses = []
        human_descriptions = []
        for key in request.args:
            parsed = parse_ref_filter_key(key)
            if parsed is None:
                continue
            other_table, other_column = parsed
            db = datasette.get_database(database)
            relationships = await table_relationships(datasette, request, db, table)
            fk = next(
                (
                    fk
                    for fk in await relationships.available_incoming()
                    if fk["other_table"] == other_table
                    and fk["other_column"] == other_column
                ),
                None,
            )
            if fk is None:
                raise BadRequest(
                    f"Invalid {key}: {other_table}.{other_column} is not an "
                    f"indexed foreign key to {table} that you can view"
                )
            pk = escape_sqlite(fk["column"] or (await db.primary_keys(table))[0])
            # Not correlated, so it reads the same wherever the clause is
            # used, and a table that points at itself is not ambiguous
            subquery = "select {column} from {other} where {column} is not null".format(
                column=escape_sqlite(other_column), other=escape_sqlite(other_table)
            )
            for value in request.args.getlist(key):
                if value == "1":
                    where_clauses.append(f"{pk} in ({subquery})")
                    human_descriptions.append(f"{other_table} exist")
                elif value == "0":
                    where_clauses.append(f"{pk} not in ({subquery})")
                    human_descriptions.append(f"no {other_table} exist")
                else:
                    raise BadRequest(
                        f"Invalid {key}: use 1 for rows that have "
                        f"{other_table}, 0 for rows that have none"
                    )
        return FilterArguments(where_clauses, {}, human_descriptions)

    return inner


@hookimpl(specname="filters_from_request")
def foreign_key_filters(request, database, table, datasette):
    # Links from a row's incoming references. The table, columns and key
    # identify that exact relationship and row, and never supply SQL.
    if "_fk" not in request.args:
        return None

    async def inner():
        from datasette.m2m import incoming_foreign_keys_for_table
        from datasette.referenced_by import row_reference_filter

        where_clauses = []
        params = {}
        descriptions = []
        for value in request.args.getlist("_fk"):
            try:
                reference = json.loads(value)
                if not isinstance(reference, list) or len(reference) != 4:
                    raise ValueError
                parent, referenced_column, column, key = reference
                if not all(isinstance(part, str) for part in (parent, column, key)):
                    raise ValueError
                if referenced_column is not None and not isinstance(
                    referenced_column, str
                ):
                    raise ValueError
                parent_id = decode_key_value(key)
            except (ValueError, RecursionError) as ex:
                raise BadRequest("Invalid foreign key filter") from ex

            db = datasette.get_database(database)
            fk = {
                "other_table": table,
                "column": referenced_column,
                "other_column": column,
            }
            if fk not in await incoming_foreign_keys_for_table(db, parent):
                raise BadRequest("Invalid foreign key filter")
            visible, private = await datasette.check_visibility(
                request.actor,
                action="view-table",
                resource=TableResource(database=database, table=parent),
            )
            if not visible:
                raise BadRequest("Invalid foreign key filter")
            if private:
                request._datasette_private_response = True

            parent_pks = await db.primary_keys(parent) or ["rowid"]
            if len(parent_pks) != 1 or not await db.table_exists(parent):
                raise BadRequest("Invalid foreign key filter")
            parent_pk = parent_pks[0]
            param = f"fk_parent_{len(params)}"
            params[param] = parent_id
            where_clauses.append(
                await row_reference_filter(db, parent, fk, parent_pk, parent_id, param)
            )
            descriptions.append(
                f"{column} references {parent} row {key_value_display(parent_id)}"
            )
        return FilterArguments(where_clauses, params, descriptions)

    return inner


def _split_m2m_values(value):
    if value.startswith("["):
        try:
            values = json.loads(value)
        except ValueError:
            raise BadRequest("Invalid _m2m: value is not a valid JSON list")
        if not isinstance(values, list) or not values:
            raise BadRequest("Invalid _m2m: value must be a non-empty JSON list")
        return [str(v) for v in values]
    return [v.strip() for v in value.split(",")]


class HumanDescription(str):
    """
    A description of a filter that also has an HTML version, ``.html``, in
    which values that stand for rows of another table are pills.
    """

    def __new__(cls, text, html):
        description = super().__new__(cls, text)
        description.html = Markup(html)
        return description


def filter_pill(key, label=None):
    """
    A related row in a description of the filters, as a pill split into
    its key and its label, or its key alone if it has no label
    """
    if label in (None, "") or str(label) == str(key):
        return Markup('<span class="filter-pill">{}</span>').format(key)
    return Markup(
        '<span class="filter-pill filter-pill-split">'
        '<span class="filter-pill-key">{} </span>'
        '<span class="filter-pill-label">{}</span></span>'
    ).format(key, label)


def filter_pills(keys, labels):
    return Markup(" ").join(filter_pill(key, labels.get(str(key))) for key in keys)


class FilterArguments:
    def __init__(
        self, where_clauses, params=None, human_descriptions=None, extra_context=None
    ):
        self.where_clauses = where_clauses
        self.params = params or {}
        self.human_descriptions = human_descriptions or []
        self.extra_context = extra_context or {}


class Filter:
    key = None
    display = None
    no_argument = False

    def where_clause(self, table, column, value, param_counter):
        raise NotImplementedError

    def human_clause(self, column, value):
        raise NotImplementedError


def _coerce_numeric_filter_value(value):
    try:
        integer = int(value)
        # SQLite binds integers as signed 64-bit values.
        if -(2**63) <= integer < 2**63:
            return integer
    except ValueError:
        pass
    try:
        converted = float(value)
    except ValueError:
        return value
    return converted if math.isfinite(converted) else value


# Values that SQLite would convert to a number when comparing them to a
# column with INTEGER, REAL or NUMERIC affinity
_numeric_literal_re = re.compile(r"[-+]?(\d+(\.\d*)?|\.\d+)([eE][-+]?\d+)?")


def looks_numeric(value):
    # fullmatch(), because "$" would also match before a trailing newline
    return isinstance(value, str) and bool(_numeric_literal_re.fullmatch(value))


def column_type_has_no_affinity(column_type):
    """
    True if a column with this declared type has no type affinity (which
    SQLite calls BLOB affinity), following the rules in
    https://www.sqlite.org/datatype3.html#determination_of_column_affinity

    This is the case for expression columns in views, such as
    ``count(*) as n``, and for table columns declared without a type.
    """
    column_type = (column_type or "").upper()
    if "INT" in column_type:
        return False
    if any(text in column_type for text in ("CHAR", "CLOB", "TEXT")):
        return False
    return not column_type or "BLOB" in column_type


class TemplatedFilter(Filter):
    def __init__(
        self,
        key,
        display,
        sql_template,
        human_template,
        format="{}",
        numeric=False,
        no_argument=False,
        no_affinity_sql_template=None,
    ):
        self.key = key
        self.display = display
        self.sql_template = sql_template
        # Alternative SQL for comparing a numeric-looking value against a
        # column that has no type affinity, see #1671. This should use
        # "in (:p, cast(:p as numeric))" rather than "= cast(:p as numeric)":
        # the "=" form applies numeric affinity to the column as well, so
        # ?col=1 would also match the text values '1.0' and '01', and it
        # stops SQLite from using an index on the column
        self.no_affinity_sql_template = no_affinity_sql_template
        self.human_template = human_template
        self.format = format
        self.numeric = numeric
        self.no_argument = no_argument

    def where_clause(self, table, column, value, param_counter):
        converted = self.format.format(value)
        if self.numeric:
            converted = _coerce_numeric_filter_value(converted)
        if self.no_argument:
            kwargs = {"c": _quote_sqlite_identifier(column)}
            converted = None
        else:
            kwargs = {
                "c": _quote_sqlite_identifier(column),
                "p": f"p{param_counter}",
                "t": _quote_sqlite_identifier(table),
            }
        return self.sql_template.format(**kwargs), converted

    def where_clause_no_affinity(self, table, column, value, param_counter):
        if not self.no_affinity_sql_template or not looks_numeric(value):
            return self.where_clause(table, column, value, param_counter)
        return (
            self.no_affinity_sql_template.format(
                c=_quote_sqlite_identifier(column), p=f"p{param_counter}"
            ),
            value,
        )

    def human_clause(self, column, value):
        if callable(self.human_template):
            template = self.human_template(column, value)
        else:
            template = self.human_template
        if self.no_argument:
            return template.format(c=column)
        else:
            return template.format(c=column, v=value)


def _quote_sqlite_identifier(identifier):
    # Preserve the historic always-quoted SQL generated by TemplatedFilter.
    escaped = escape_sqlite(identifier)
    if escaped == identifier:
        return f'"{identifier}"'
    return escaped


class InFilter(Filter):
    key = "in"
    display = "in"

    def split_value(self, value):
        if value.startswith("["):
            try:
                values = json.loads(value)
                for item in values:
                    if isinstance(item, str):
                        # Lone surrogates such as "\ud800" cannot be bound
                        item.encode("utf-8")
                    elif isinstance(item, (list, dict)) or (
                        isinstance(item, int) and not -(2**63) <= item < 2**63
                    ):
                        raise ValueError(item)
            except ValueError:
                raise BadRequest(
                    "Invalid JSON array for __in or __notin: values must be "
                    "strings, numbers, booleans or null, and integers must "
                    "fit in 64 bits"
                )
            return values
        else:
            return [v.strip() for v in value.split(",")]

    operator = "in"

    def where_clause(self, table, column, value, param_counter):
        values = self.split_value(value)
        params = [f":p{param_counter + i}" for i in range(len(values))]
        sql = f"{escape_sqlite(column)} {self.operator} ({', '.join(params)})"
        return sql, values

    def where_clause_no_affinity(self, table, column, value, param_counter):
        # Numeric-looking values are compared as both text and numbers
        values = self.split_value(value)
        params = []
        for i, individual_value in enumerate(values):
            param = f":p{param_counter + i}"
            params.append(param)
            is_json_number = isinstance(
                individual_value, (int, float)
            ) and not isinstance(individual_value, bool)
            if is_json_number or looks_numeric(individual_value):
                params.append(f"cast({param} as numeric)")
            if is_json_number:
                # Numbers from a JSON array bind as numbers, so they also need
                # a text alternative to match no-affinity columns storing text
                params.append(f"cast({param} as text)")
        sql = f"{escape_sqlite(column)} {self.operator} ({', '.join(params)})"
        return sql, values

    def human_clause(self, column, value):
        return f"{column} in {json.dumps(self.split_value(value))}"


class NotInFilter(InFilter):
    key = "notin"
    display = "not in"
    operator = "not in"

    def human_clause(self, column, value):
        return f"{column} not in {json.dumps(self.split_value(value))}"


class Filters:
    _filters = (
        [
            # key, display, sql_template, human_template, format=, numeric=, no_argument=
            TemplatedFilter(
                "exact",
                "=",
                "{c} = :{p}",
                lambda c, v: "{c} = {v}" if v.isdigit() else '{c} = "{v}"',
                no_affinity_sql_template="{c} in (:{p}, cast(:{p} as numeric))",
            ),
            TemplatedFilter(
                "not",
                "!=",
                "{c} != :{p}",
                lambda c, v: "{c} != {v}" if v.isdigit() else '{c} != "{v}"',
                no_affinity_sql_template="{c} not in (:{p}, cast(:{p} as numeric))",
            ),
            TemplatedFilter(
                "contains",
                "contains",
                "{c} like :{p}",
                '{c} contains "{v}"',
                format="%{}%",
            ),
            TemplatedFilter(
                "notcontains",
                "does not contain",
                "{c} not like :{p}",
                '{c} does not contain "{v}"',
                format="%{}%",
            ),
            TemplatedFilter(
                "endswith",
                "ends with",
                "{c} like :{p}",
                '{c} ends with "{v}"',
                format="%{}",
            ),
            TemplatedFilter(
                "startswith",
                "starts with",
                "{c} like :{p}",
                '{c} starts with "{v}"',
                format="{}%",
            ),
            TemplatedFilter("gt", ">", "{c} > :{p}", "{c} > {v}", numeric=True),
            TemplatedFilter(
                "gte", "\u2265", "{c} >= :{p}", "{c} \u2265 {v}", numeric=True
            ),
            TemplatedFilter("lt", "<", "{c} < :{p}", "{c} < {v}", numeric=True),
            TemplatedFilter(
                "lte", "\u2264", "{c} <= :{p}", "{c} \u2264 {v}", numeric=True
            ),
            TemplatedFilter("like", "like", "{c} like :{p}", '{c} like "{v}"'),
            TemplatedFilter(
                "notlike", "not like", "{c} not like :{p}", '{c} not like "{v}"'
            ),
            TemplatedFilter("glob", "glob", "{c} glob :{p}", '{c} glob "{v}"'),
            InFilter(),
            NotInFilter(),
        ]
        + (
            [
                TemplatedFilter(
                    "arraycontains",
                    "array contains",
                    """:{p} in (select value from json_each({t}.{c}))""",
                    '{c} contains "{v}"',
                ),
                TemplatedFilter(
                    "arraynotcontains",
                    "array does not contain",
                    """:{p} not in (select value from json_each({t}.{c}))""",
                    '{c} does not contain "{v}"',
                ),
            ]
            if detect_json1()
            else []
        )
        + [
            TemplatedFilter("date", "date", "date({c}) = :{p}", '"{c}" is on date {v}'),
            TemplatedFilter(
                "isnull", "is null", "{c} is null", "{c} is null", no_argument=True
            ),
            TemplatedFilter(
                "notnull",
                "is not null",
                "{c} is not null",
                "{c} is not null",
                no_argument=True,
            ),
            TemplatedFilter(
                "isblank",
                "is blank",
                "({c} is null or {c} = '')",
                "{c} is blank",
                no_argument=True,
            ),
            TemplatedFilter(
                "notblank",
                "is not blank",
                "({c} is not null and {c} != '')",
                "{c} is not blank",
                no_argument=True,
            ),
        ]
    )
    _filters_by_key: ClassVar[dict[str, Filter]] = {f.key: f for f in _filters}

    # Lookups whose values are keys when the column is a foreign key
    label_lookups: ClassVar[dict[str, str]] = {
        "exact": "=",
        "not": "!=",
        "in": "in",
        "notin": "not in",
    }

    def __init__(self, pairs):
        self.pairs = pairs
        # {column: {str(value): label}} for foreign key columns, set by the
        # table page so that it can show labels for the keys in its filters
        self.value_labels = {}

    def label_values(self, lookup, value):
        "The keys in the value of a lookup that label_lookups lists"
        if lookup in ("in", "notin"):
            return [str(v) for v in self._filters_by_key[lookup].split_value(value)]
        return [value]

    def lookups(self):
        """Yields (lookup, display, no_argument) pairs"""
        for filter in self._filters:
            yield filter.key, filter.display, filter.no_argument

    def human_description_en(self, extra=None):
        bits = []
        if extra:
            bits.extend(extra)
        for column, lookup, value in self.selections():
            filter = self._filters_by_key.get(lookup, None)
            if filter:
                bits.append(filter.human_clause(column, value))
        return self._join_description(bits, ", ", " and ", "where {}")

    def human_description_html(self, extra=None):
        """
        human_description_en() as HTML, with a pill for each key of a
        foreign key column in value_labels and for each related row in a
        HumanDescription from a plugin. Those pills are split into a key
        and a label; each value of an in or not in list of another column
        is a plain pill.
        """
        bits = [getattr(bit, "html", None) or escape(bit) for bit in extra or []]
        for column, lookup, value in self.selections():
            filter = self._filters_by_key.get(lookup, None)
            if not filter:
                continue
            labels = self.value_labels.get(column)
            if labels is not None and lookup in self.label_lookups:
                bits.append(
                    Markup("{} {} {}").format(
                        column,
                        self.label_lookups[lookup],
                        filter_pills(self.label_values(lookup, value), labels),
                    )
                )
            elif lookup in ("in", "notin"):
                bits.append(
                    Markup("{} {} {}").format(
                        column,
                        self.label_lookups[lookup],
                        filter_pills(
                            [
                                "null" if v is None else v
                                for v in filter.split_value(value)
                            ],
                            {},
                        ),
                    )
                )
            else:
                bits.append(escape(filter.human_clause(column, value)))
        return self._join_description(
            bits, Markup(", "), Markup(" and "), Markup("where {}")
        )

    @staticmethod
    def _join_description(bits, comma, and_, where):
        # Comma separated, with an ' and ' at the end
        and_bits = []
        commas, tail = bits[:-1], bits[-1:]
        if commas:
            and_bits.append(comma.join(commas))
        if tail:
            and_bits.append(tail[0])
        s = and_.join(and_bits)
        if not s:
            return ""
        return where.format(s)

    def selections(self):
        """Yields (column, lookup, value) tuples"""
        for key, value in self.pairs:
            if "__" in key:
                column, lookup = key.rsplit("__", 1)
            else:
                column = key
                lookup = "exact"
            yield column, lookup, value

    def has_selections(self):
        return bool(self.pairs)

    def build_where_clauses(self, table, no_affinity_columns=None):
        # no_affinity_columns is the set of columns that have no type
        # affinity, such as expression columns in views. SQLite will not
        # convert the text values from the query string to numbers when
        # comparing against those, so we have to do that ourselves - see #1671
        no_affinity_columns = no_affinity_columns or ()
        sql_bits = []
        params = {}
        i = 0
        for column, lookup, value in self.selections():
            filter = self._filters_by_key.get(lookup, None)
            if filter:
                where_clause = filter.where_clause
                if column in no_affinity_columns:
                    where_clause = getattr(
                        filter, "where_clause_no_affinity", where_clause
                    )
                sql_bit, param = where_clause(table, column, value, i)
                sql_bits.append(sql_bit)
                if param is not None:
                    if not isinstance(param, list):
                        param = [param]
                    for individual_param in param:
                        param_id = f"p{i}"
                        params[param_id] = individual_param
                        i += 1
        return sql_bits, params
