import collections
import hashlib
import itertools
import json
import string
import time
import urllib

from datasette import hookimpl
from datasette.database import QueryInterrupted
from datasette.m2m import (
    m2m_display_available,
    m2m_failed,
    m2m_filter_key,
    m2m_relations_for_table,
    parse_m2m_key,
    parse_m2m_name,
    resolve_m2m_relation,
    warn_m2m_config_once,
    warn_unresolved_m2m_name,
)
from datasette.utils import (
    detect_json1,
    escape_sqlite,
    modify_query_string,
    sqlite3,
    tilde_encode,
)
from datasette.utils.asgi import BadRequest, Request

# Suggesting facets for a page can take at most this many multiples of
# the facet_suggest_time_limit_ms setting in total, see #862
SUGGEST_TOTAL_TIME_LIMIT_MULTIPLE = 10

# The table page caches its facet suggestions in memory, so they can be a few
# minutes out of date. They are not cached if there are few rows, where one new
# row can change them, unless they were slow to calculate - which a complex
# filter or view can be however few rows it returns
SUGGEST_CACHE_MAX_ENTRIES = 1000
SUGGEST_CACHE_TTL_SECONDS = 5 * 60
SUGGEST_CACHE_MIN_ROWS = 100
SUGGEST_CACHE_SLOW_MS = 50
# Arguments that change how the page is displayed but not which facets are
# suggested. Any others, including those used by plugins, are part of the key
SUGGEST_CACHE_IGNORE_ARGS = {
    "_col",
    "_label",
    "_labels",
    "_nocol",
    "_nocount",
    "_size",
    "_sort",
    "_sort_desc",
    "_ttl",
}


def start_suggest_deadline(ds, facet_instances):
    """
    Start the clock on the total time allowed for suggesting facets for a
    page, sharing a single deadline across all of the facet instances.
    """
    time_limit_ms = ds.setting("facet_suggest_time_limit_ms")
    if not time_limit_ms:
        # 0 means no per-query suggestion limit, so no total limit either
        return
    deadline = (
        time.monotonic() + SUGGEST_TOTAL_TIME_LIMIT_MULTIPLE * time_limit_ms / 1000
    )
    for facet in facet_instances:
        facet.suggest_deadline = deadline


def registered_facet_classes():
    # Loading plugins registers this module, so it must be fully imported first
    from datasette.plugins import pm

    return list(itertools.chain.from_iterable(pm.hook.register_facet_classes()))


def create_facet_instances(ds, request, database, **kwargs):
    """
    An instance of every registered facet class, for one table or view.
    """
    return [
        facet_class(ds, request, database, **kwargs)
        for facet_class in registered_facet_classes()
    ]


def only_built_in_facets():
    return set(registered_facet_classes()) <= {
        ColumnFacet,
        DateFacet,
        ArrayFacet,
        M2MFacet,
    }


def request_for_suggestions(request):
    """
    The request to calculate and cache suggestions for: this one without the
    facets it has selected, so that selecting a facet can use suggestions that
    are already cached. Those facets are left out when the cache is read.

    Facets from plugins may suggest something different depending on the facets
    that are selected, so if there are any the request is returned unchanged.
    """
    facet_args = {"_facet", "_facet_date", "_facet_array", "_facet_m2m"}
    if not facet_args.intersection(request.args) or not only_built_in_facets():
        return request
    query_string = modify_query_string(request.query_string, remove=facet_args)
    scope = dict(request.scope, query_string=query_string.encode("latin-1"))
    return Request(scope, request.receive)


def is_facet_selected(suggestion, facet_configs):
    """
    Is this suggestion, from a built-in facet class, one of the facets in the
    configuration returned by load_facet_configs()?
    """
    type = suggestion.get("type") or "column"
    configs = [item["config"] for item in facet_configs.get(type, ())]
    if type != "m2m":
        return suggestion["name"] in [_facet_column(config) for config in configs]
    junction, far_column = parse_m2m_name(suggestion["name"])
    for config in configs:
        try:
            selected = parse_m2m_name(M2MFacet._config_name(config))
        except BadRequest:
            continue
        # The column can be left out if there is only one it could be
        if selected[0] == junction and (
            None in (selected[1], far_column) or selected[1] == far_column
        ):
            return True
    return False


def should_suggest_facets(ds, request):
    """
    True if the settings and this request's arguments allow facet suggestions.
    """
    return bool(
        ds.setting("suggest_facets")
        and ds.setting("default_allow_facet")
        and not any(
            request.args.get(arg) for arg in ("_next", "_nofacet", "_nosuggest")
        )
    )


async def suggest_facets(ds, facet_instances):
    """
    Suggestions from each of the facet instances, within a shared deadline.
    """
    suggested_facets = []
    start_suggest_deadline(ds, facet_instances)
    for facet in facet_instances:
        if facet.suggest_time_exceeded():
            break
        suggested_facets.extend(await facet.suggest())
    return suggested_facets


class FacetSuggestionCache:
    """
    Least recently used cache of facet suggestions, held in memory.

    ``toggle_url`` links include the whole query string of the page, so each
    suggestion is stored with the arguments its link adds. The link is then
    built again for the page that is asking.

    Entries are for request_for_suggestions(request), so they include facets
    that are already selected. links() leaves those out.
    """

    def __init__(self):
        # {key: (expires, [(suggestion, added query string pairs), ...])}
        self._entries = collections.OrderedDict()

    def __len__(self):
        return len(self._entries)

    @staticmethod
    def key(request, database, sql, params):
        request = request_for_suggestions(request)
        args = sorted(
            (key, value)
            for key, value in urllib.parse.parse_qsl(
                request.query_string, keep_blank_values=True
            )
            if key not in SUGGEST_CACHE_IGNORE_ARGS
        )
        # Suggestions can depend on what the actor is allowed to see
        parts = [database, sql, params, args, request.actor]
        # Hashed because the SQL can be long
        return hashlib.sha256(
            json.dumps(parts, sort_keys=True, default=repr).encode("utf-8")
        ).hexdigest()

    @staticmethod
    def should_cache(row_count, duration_ms):
        return (
            row_count >= SUGGEST_CACHE_MIN_ROWS or duration_ms >= SUGGEST_CACHE_SLOW_MS
        )

    def get(self, key, ds, request):
        "Suggestions with links for this request, or None if they are not cached"
        entry = self._entries.get(key)
        if entry is None:
            return None
        expires, items = entry
        if time.monotonic() >= expires:
            del self._entries[key]
            return None
        self._entries.move_to_end(key)
        return self.links(items, ds, request)

    def set(self, key, items):
        if any(added is None for _, added in items):
            # The right link for another page is not known
            return
        self._entries[key] = (time.monotonic() + SUGGEST_CACHE_TTL_SECONDS, items)
        self._entries.move_to_end(key)
        while len(self._entries) > SUGGEST_CACHE_MAX_ENTRIES:
            self._entries.popitem(last=False)

    def items(self, suggested_facets, ds, request):
        """
        ``(suggestion, added)`` pairs for suggestions calculated for request,
        where ``added`` is the query string pairs that its link adds, or None if
        a plugin built the link some other way.
        """
        prefix = urllib.parse.parse_qsl(request.query_string, keep_blank_values=True)
        items = []
        for suggestion in suggested_facets:
            toggle_url = suggestion["toggle_url"]
            added = urllib.parse.parse_qsl(
                urllib.parse.urlsplit(toggle_url).query, keep_blank_values=True
            )[len(prefix) :]
            if self._toggle_url(ds, request, added) != toggle_url:
                added = None
            items.append((dict(suggestion), added))
        return items

    def links(self, items, ds, request):
        "Suggestions to show for request, without any it has already selected"
        if request_for_suggestions(request) is not request:
            facet_configs = load_facet_configs(request, None)
            items = [
                item for item in items if not is_facet_selected(item[0], facet_configs)
            ]
        return [
            (
                dict(suggestion)
                if added is None
                else dict(suggestion, toggle_url=self._toggle_url(ds, request, added))
            )
            for suggestion, added in items
        ]

    @staticmethod
    def _toggle_url(ds, request, added):
        return ds.absolute_url(request, ds.urls.modify(request, add=added))


def load_facet_configs(request, table_config):
    # Given a request and the configuration for a table, return
    # a dictionary of selected facets, their lists of configs and for each
    # config whether it came from the request or the metadata.
    #
    #   return {type: [
    #       {"source": "metadata", "config": config1},
    #       {"source": "request", "config": config2}]}
    facet_configs = {}
    table_config = table_config or {}
    table_facet_configs = table_config.get("facets", [])
    for facet_config in table_facet_configs:
        if isinstance(facet_config, str):
            type = "column"
            facet_config = {"simple": facet_config}
        else:
            assert (
                len(facet_config.values()) == 1
            ), "Metadata config dicts should be {type: config}"
            type, facet_config = next(iter(facet_config.items()))
            if isinstance(facet_config, str):
                facet_config = {"simple": facet_config}
        facet_configs.setdefault(type, []).append(
            {"source": "metadata", "config": facet_config}
        )
    qs_pairs = urllib.parse.parse_qs(request.query_string, keep_blank_values=True)
    for key, values in qs_pairs.items():
        if key == "_facet" or key.startswith("_facet_"):
            # Figure out the facet type
            if key == "_facet":
                type = "column"
            elif key.startswith("_facet_"):
                type = key[len("_facet_") :]
            for value in values:
                # The value is the facet_config - either JSON or not
                try:
                    facet_config = (
                        json.loads(value)
                        if value.startswith("{")
                        else {"simple": value}
                    )
                except json.JSONDecodeError:
                    raise BadRequest("Invalid _facet configuration") from None
                facet_configs.setdefault(type, []).append(
                    {"source": "request", "config": facet_config}
                )
    return facet_configs


def _facet_column(config):
    # Both ?_facet=state and ?_facet={"column":"state"} select the same column.
    column = config.get("column") or config.get("simple")
    if not isinstance(column, str):
        raise BadRequest("Missing facet column")
    return column


def validate_facet_columns(request, table_columns, use_rowid):
    # Facets use the full query, including columns hidden by _col and _nocol.
    # SQLite matches identifiers case-insensitively for ASCII letters only.
    lower = str.maketrans(string.ascii_uppercase, string.ascii_lowercase)
    columns = {name.translate(lower) for name in table_columns}
    if use_rowid:
        columns.add("rowid")
    configs = load_facet_configs(request, None)
    # Other facets, such as _facet_m2m, need not refer to a column.
    for kind in ("column", "date", "array"):
        for item in configs.get(kind, ()):
            column = _facet_column(item["config"])
            if column.translate(lower) not in columns:
                raise BadRequest(f"Invalid facet column: {column}")


@hookimpl
def register_facet_classes():
    classes = [ColumnFacet, DateFacet]
    if detect_json1():
        classes.append(ArrayFacet)
    # Last, so its suggestions cannot use up the time budget of the others
    classes.append(M2MFacet)
    return classes


class Facet:
    type = None
    # How many rows to consider when suggesting facets:
    suggest_consider = 1000
    # time.monotonic() value after which suggest() should stop considering
    # further columns, or None for no deadline. Shared by every facet
    # instance on a page, see start_suggest_deadline()
    suggest_deadline = None

    def __init__(
        self,
        ds,
        request,
        database,
        sql=None,
        table=None,
        params=None,
        table_config=None,
        row_count=None,
    ):
        assert table or sql, "Must provide either table= or sql="
        self.ds = ds
        self.request = request
        self.database = database
        # For foreign key expansion. Can be None for e.g. stored SQL queries:
        self.table = table
        self.sql = sql or f"select * from {escape_sqlite(table)}"
        self.params = params or []
        self.table_config = table_config
        # row_count can be None, in which case we calculate it ourselves:
        self.row_count = row_count

    # The facet time limit settings can shorten sql_time_limit_ms, but a
    # facet query never runs for longer than a regular query

    @property
    def time_limit_ms(self):
        return self.ds.capped_time_limit_ms(self.ds.setting("facet_time_limit_ms"))

    @property
    def suggest_time_limit_ms(self):
        return self.ds.capped_time_limit_ms(
            self.ds.setting("facet_suggest_time_limit_ms")
        )

    def get_configs(self):
        configs = load_facet_configs(self.request, self.table_config)
        return configs.get(self.type) or []

    def get_querystring_pairs(self):
        # ?_foo=bar&_foo=2&empty= becomes:
        # [('_foo', 'bar'), ('_foo', '2'), ('empty', '')]
        return urllib.parse.parse_qsl(self.request.query_string, keep_blank_values=True)

    def get_facet_size(self):
        facet_size = self.ds.setting("default_facet_size")
        max_returned_rows = self.ds.setting("max_returned_rows")
        table_facet_size = None
        if self.table:
            config_facet_size = (
                self.ds.config.get("databases", {})
                .get(self.database, {})
                .get("tables", {})
                .get(self.table, {})
                .get("facet_size")
            )
            if config_facet_size:
                table_facet_size = config_facet_size
        custom_facet_size = self.request.args.get("_facet_size")
        if custom_facet_size:
            if custom_facet_size == "max":
                facet_size = max_returned_rows
            elif custom_facet_size.isdigit():
                facet_size = int(custom_facet_size)
            else:
                # Invalid value, ignore it
                custom_facet_size = None
        if table_facet_size and not custom_facet_size:
            if table_facet_size == "max":
                facet_size = max_returned_rows
            else:
                facet_size = table_facet_size
        return min(facet_size, max_returned_rows)

    async def suggest(self):
        return []

    def suggest_time_exceeded(self):
        """
        True if the page has used up its total time budget for suggesting
        facets. suggest() implementations should check this before running
        the query for each column and stop if it returns True.
        """
        return (
            self.suggest_deadline is not None
            and time.monotonic() >= self.suggest_deadline
        )

    async def facet_results(self):
        # returns ([results], [timed_out])
        # TODO: Include "hideable" with each one somehow, which indicates if it was
        # defined in metadata (in which case you cannot turn it off)
        raise NotImplementedError

    async def get_row_count(self):
        if self.row_count is None:
            self.row_count = (
                await self.ds.execute(
                    self.database,
                    f"select count(*) from (select * from ({self.sql}) limit {self.suggest_consider})",
                    self.params,
                )
            ).rows[0][0]
        return self.row_count

    async def get_columns(self, sql, params=None):
        # Detect column names using the "limit 0" trick
        results = await self.ds.execute(
            self.database, f"select * from ({sql}) limit 0", params or []
        )
        return list(results.columns.names)


class ColumnFacet(Facet):
    type = "column"

    async def suggest(self):
        row_count = await self.get_row_count()
        columns = await self.get_columns(self.sql, self.params)
        facet_size = self.get_facet_size()
        suggested_facets = []
        already_enabled = [_facet_column(c["config"]) for c in self.get_configs()]
        for column in columns:
            if self.suggest_time_exceeded():
                break
            if column in already_enabled:
                continue
            suggested_facet_sql = f"""
                with limited as (select * from ({self.sql}) limit {self.suggest_consider})
                select {escape_sqlite(column)} as value, count(*) as n from limited
                where value is not null
                group by value
                limit {facet_size + 1}
            """
            distinct_values = None
            try:
                distinct_values = await self.ds.execute(
                    self.database,
                    suggested_facet_sql,
                    self.params,
                    truncate=False,
                    custom_time_limit=self.suggest_time_limit_ms,
                )
                num_distinct_values = len(distinct_values)
                if (
                    1 < num_distinct_values < row_count
                    and num_distinct_values <= facet_size
                    # And at least one has n > 1
                    and any(r["n"] > 1 for r in distinct_values)
                ):
                    suggested_facets.append(
                        {
                            "name": column,
                            "toggle_url": self.ds.absolute_url(
                                self.request,
                                self.ds.urls.modify(
                                    self.request, add={"_facet": column}
                                ),
                            ),
                        }
                    )
            except QueryInterrupted:
                continue
        return suggested_facets

    async def facet_results(self):
        facet_results = []
        facets_timed_out = []

        qs_pairs = self.get_querystring_pairs()

        facet_size = self.get_facet_size()
        for source_and_config in self.get_configs():
            source = source_and_config["source"]
            column = _facet_column(source_and_config["config"])
            facet_sql = """
                select {col} as value, count(*) as count from (
                    {sql}
                )
                where {col} is not null
                group by {col} order by count desc, value limit {limit}
            """.format(col=escape_sqlite(column), sql=self.sql, limit=facet_size + 1)
            try:
                facet_rows_results = await self.ds.execute(
                    self.database,
                    facet_sql,
                    self.params,
                    truncate=False,
                    custom_time_limit=self.time_limit_ms,
                )
                facet_results_values = []
                facet_results.append(
                    {
                        "name": column,
                        "type": self.type,
                        "hideable": source != "metadata",
                        "toggle_url": self.ds.urls.modify(
                            self.request, remove={"_facet": column}
                        ),
                        "results": facet_results_values,
                        "truncated": len(facet_rows_results) > facet_size,
                    }
                )
                facet_rows = facet_rows_results.rows[:facet_size]
                if self.table:
                    # Attempt to expand foreign keys into labels
                    values = [row["value"] for row in facet_rows]
                    expanded = await self.ds.expand_foreign_keys(
                        self.request.actor, self.database, self.table, column, values
                    )
                else:
                    expanded = {}
                for row in facet_rows:
                    column_qs = column
                    if column.startswith("_"):
                        column_qs = f"{column}__exact"
                    selected_args = {
                        key: str(row["value"])
                        for key in (column_qs, f"{column}__exact")
                        if (key, str(row["value"])) in qs_pairs
                    }
                    selected = bool(selected_args)
                    if selected:
                        toggle_path = self.ds.urls.modify(
                            self.request, remove=[*selected_args.items(), "_next"]
                        )
                    else:
                        toggle_path = self.ds.urls.modify(
                            self.request, add={column_qs: row["value"]}, remove="_next"
                        )
                    facet_results_values.append(
                        {
                            "value": row["value"],
                            "label": expanded.get((column, row["value"]), row["value"]),
                            "count": row["count"],
                            "toggle_url": self.ds.absolute_url(
                                self.request, toggle_path
                            ),
                            "selected": selected,
                        }
                    )
            except QueryInterrupted:
                facets_timed_out.append(column)

        return facet_results, facets_timed_out


class ArrayFacet(Facet):
    type = "array"

    def _is_json_array_of_strings(self, json_string):
        try:
            array = json.loads(json_string)
        except ValueError:
            return False
        for item in array:
            if not isinstance(item, str):
                return False
        return True

    async def suggest(self):
        columns = await self.get_columns(self.sql, self.params)
        suggested_facets = []
        already_enabled = [_facet_column(c["config"]) for c in self.get_configs()]
        for column in columns:
            if self.suggest_time_exceeded():
                break
            if column in already_enabled:
                continue
            # Is every value in this column either null or a JSON array?
            suggested_facet_sql = """
                with limited as (select * from ({sql}) limit {suggest_consider})
                select distinct json_type({column})
                from limited
                where {column} is not null and {column} != ''
            """.format(
                column=escape_sqlite(column),
                sql=self.sql,
                suggest_consider=self.suggest_consider,
            )
            try:
                results = await self.ds.execute(
                    self.database,
                    suggested_facet_sql,
                    self.params,
                    truncate=False,
                    custom_time_limit=self.suggest_time_limit_ms,
                    log_sql_errors=False,
                )
                types = tuple(r[0] for r in results.rows)
                if types in (("array",), ("array", None)):
                    # Now check that first 100 arrays contain only strings
                    first_100 = [
                        v[0]
                        for v in await self.ds.execute(
                            self.database,
                            (
                                f"select {escape_sqlite(column)} from ({self.sql}) "
                                f"where {escape_sqlite(column)} is not null "
                                f"and {escape_sqlite(column)} != '' "
                                f"and json_array_length({escape_sqlite(column)}) > 0 "
                                "limit 100"
                            ),
                            self.params,
                            truncate=False,
                            custom_time_limit=self.suggest_time_limit_ms,
                            log_sql_errors=False,
                        )
                    ]
                    if first_100 and all(
                        self._is_json_array_of_strings(r) for r in first_100
                    ):
                        suggested_facets.append(
                            {
                                "name": column,
                                "type": "array",
                                "toggle_url": self.ds.absolute_url(
                                    self.request,
                                    self.ds.urls.modify(
                                        self.request, add={"_facet_array": column}
                                    ),
                                ),
                            }
                        )
            except (QueryInterrupted, sqlite3.OperationalError):
                continue
        return suggested_facets

    async def facet_results(self):
        # self.configs should be a plain list of columns
        facet_results = []
        facets_timed_out = []

        facet_size = self.get_facet_size()
        for source_and_config in self.get_configs():
            source = source_and_config["source"]
            column = _facet_column(source_and_config["config"])
            # https://github.com/simonw/datasette/issues/448
            facet_sql = f"""
                with inner as ({self.sql}),
                deduped_array_items as (
                    select
                        distinct j.value,
                        inner.*
                    from
                        json_each([inner].{escape_sqlite(column)}) j
                        join inner
                )
                select
                    value as value,
                    count(*) as count
                from
                    deduped_array_items
                group by
                    value
                order by
                    count(*) desc, value limit {facet_size + 1}
            """
            try:
                facet_rows_results = await self.ds.execute(
                    self.database,
                    facet_sql,
                    self.params,
                    truncate=False,
                    custom_time_limit=self.time_limit_ms,
                )
                facet_results_values = []
                facet_results.append(
                    {
                        "name": column,
                        "type": self.type,
                        "results": facet_results_values,
                        "hideable": source != "metadata",
                        "toggle_url": self.ds.urls.modify(
                            self.request, remove={"_facet_array": column}
                        ),
                        "truncated": len(facet_rows_results) > facet_size,
                    }
                )
                facet_rows = facet_rows_results.rows[:facet_size]
                pairs = self.get_querystring_pairs()
                for row in facet_rows:
                    value = str(row["value"])
                    selected = (f"{column}__arraycontains", value) in pairs
                    if selected:
                        toggle_path = self.ds.urls.modify(
                            self.request,
                            remove=[(f"{column}__arraycontains", value), "_next"],
                        )
                    else:
                        toggle_path = self.ds.urls.modify(
                            self.request,
                            add={f"{column}__arraycontains": value},
                            remove="_next",
                        )
                    facet_results_values.append(
                        {
                            "value": value,
                            "label": value,
                            "count": row["count"],
                            "toggle_url": self.ds.absolute_url(
                                self.request, toggle_path
                            ),
                            "selected": selected,
                        }
                    )
            except QueryInterrupted:
                facets_timed_out.append(column)

        return facet_results, facets_timed_out


class DateFacet(Facet):
    type = "date"

    async def suggest(self):
        columns = await self.get_columns(self.sql, self.params)
        already_enabled = [_facet_column(c["config"]) for c in self.get_configs()]
        suggested_facets = []
        for column in columns:
            if self.suggest_time_exceeded():
                break
            if column in already_enabled:
                continue
            # Does this column contain any dates in the first 100 rows?
            suggested_facet_sql = """
                select date({column}) from (
                    select * from ({sql}) limit 100
                ) where {column} glob "????-??-*"
            """.format(column=escape_sqlite(column), sql=self.sql)
            try:
                results = await self.ds.execute(
                    self.database,
                    suggested_facet_sql,
                    self.params,
                    truncate=False,
                    custom_time_limit=self.suggest_time_limit_ms,
                    log_sql_errors=False,
                )
                values = tuple(r[0] for r in results.rows)
                if any(values):
                    suggested_facets.append(
                        {
                            "name": column,
                            "type": "date",
                            "toggle_url": self.ds.absolute_url(
                                self.request,
                                self.ds.urls.modify(
                                    self.request, add={"_facet_date": column}
                                ),
                            ),
                        }
                    )
            except (QueryInterrupted, sqlite3.OperationalError):
                continue
        return suggested_facets

    async def facet_results(self):
        facet_results = []
        facets_timed_out = []
        args = dict(self.get_querystring_pairs())
        facet_size = self.get_facet_size()
        for source_and_config in self.get_configs():
            source = source_and_config["source"]
            column = _facet_column(source_and_config["config"])
            # TODO: does this query break if inner sql produces value or count columns?
            facet_sql = """
                select date({col}) as value, count(*) as count from (
                    {sql}
                )
                where date({col}) is not null
                group by date({col}) order by count desc, value limit {limit}
            """.format(col=escape_sqlite(column), sql=self.sql, limit=facet_size + 1)
            try:
                facet_rows_results = await self.ds.execute(
                    self.database,
                    facet_sql,
                    self.params,
                    truncate=False,
                    custom_time_limit=self.time_limit_ms,
                )
                facet_results_values = []
                facet_results.append(
                    {
                        "name": column,
                        "type": self.type,
                        "results": facet_results_values,
                        "hideable": source != "metadata",
                        "toggle_url": self.ds.urls.modify(
                            self.request, remove={"_facet_date": column}
                        ),
                        "truncated": len(facet_rows_results) > facet_size,
                    }
                )
                facet_rows = facet_rows_results.rows[:facet_size]
                for row in facet_rows:
                    selected = str(args.get(f"{column}__date")) == str(row["value"])
                    if selected:
                        toggle_path = self.ds.urls.modify(
                            self.request,
                            remove=[(f"{column}__date", row["value"]), "_next"],
                        )
                    else:
                        toggle_path = self.ds.urls.modify(
                            self.request,
                            add={f"{column}__date": row["value"]},
                            remove="_next",
                        )
                    facet_results_values.append(
                        {
                            "value": row["value"],
                            "label": row["value"],
                            "count": row["count"],
                            "toggle_url": self.ds.absolute_url(
                                self.request, toggle_path
                            ),
                            "selected": selected,
                        }
                    )
            except QueryInterrupted:
                facets_timed_out.append(column)

        return facet_results, facets_timed_out


class M2MFacet(Facet):
    """
    Facet by a many-to-many relationship through a junction table, see
    datasette/m2m.py. Configured as ``?_facet_m2m=junction`` or
    ``?_facet_m2m=junction.column``, and each value toggles the matching
    ``?_m2m.`` filter.
    """

    type = "m2m"

    @staticmethod
    def _config_name(config):
        """
        The relationship name, ``junction`` or ``junction.column`` with each
        part tilde-encoded, for a facet config in either form: the string
        form, ``{"simple": name}``, or ``{"table": ..., "column": ...}``.
        """
        table = config.get("table")
        column = config.get("column")
        if isinstance(table, str) and table and isinstance(column, (str, type(None))):
            name = tilde_encode(table)
            if column:
                name += "." + tilde_encode(column)
            return name
        if isinstance(config.get("simple"), str):
            return config["simple"]
        raise BadRequest(
            'Invalid m2m facet: use "junction", "junction.column" or '
            '{"table": "junction", "column": "column"}'
        )

    def _enabled(self):
        "``(junction, far_column_or_None)`` for each facet already shown"
        enabled = []
        for source_and_config in self.get_configs():
            try:
                enabled.append(
                    parse_m2m_name(self._config_name(source_and_config["config"]))
                )
            except BadRequest:
                continue
        return enabled

    async def _warn_unresolved(self, config):
        "Log a warning for a configured facet that does not resolve"
        try:
            name = self._config_name(config)
        except BadRequest:
            warn_m2m_config_once(
                self.database,
                self.table,
                ("facets", "item", repr(config)),
                f"Ignoring m2m facet {config!r} in the facets configuration "
                f"of table {self.table} in database {self.database}: expected "
                'a relationship name or {"table": "junction", "column": '
                '"column"}',
            )
            return
        await warn_unresolved_m2m_name(
            self.ds, self.request, self.database, self.table, name, "facets"
        )

    async def _relation(self, name):
        junction, far_column = parse_m2m_name(name)
        return await resolve_m2m_relation(
            self.ds, self.request, self.database, self.table, junction, far_column
        )

    def _facet_sql(self, relation, limit, sql=None):
        return """
            select j.{far} as value, count(distinct j.{near}) as count
            from {junction} j
            where j.{near} in (select {table_column} from ({sql}))
            and j.{far} is not null
            group by j.{far}
            order by count desc, value
            limit {limit}
        """.format(
            far=escape_sqlite(relation.far_column),
            near=escape_sqlite(relation.near_column),
            junction=escape_sqlite(relation.junction),
            table_column=escape_sqlite(relation.table_column),
            sql=sql or self.sql,
            limit=limit,
        )

    async def suggest(self):
        # Without SQLite's JSON functions relationships are not shown, so
        # they are not suggested either. ?_facet_m2m= itself still works
        if not self.table or not m2m_display_available():
            return []
        enabled = self._enabled()
        suggested_facets = []
        try:
            relations = await m2m_relations_for_table(
                self.ds, self.request, self.database, self.table
            )
        except Exception as e:  # noqa: BLE001
            m2m_failed(e)
            return []
        for relation in relations:
            if self.suggest_time_exceeded():
                break
            if any(
                junction == relation.junction
                and far_column in (None, relation.far_column)
                for junction, far_column in enabled
            ):
                continue
            limited_sql = f"select * from ({self.sql}) limit {self.suggest_consider}"
            try:
                results = await self.ds.execute(
                    self.database,
                    self._facet_sql(relation, 2, sql=limited_sql),
                    self.params,
                    truncate=False,
                    custom_time_limit=self.ds.setting("facet_suggest_time_limit_ms"),
                    log_sql_errors=False,
                )
            except (QueryInterrupted, sqlite3.OperationalError):
                continue
            # At least one related value shared by more than one row
            if results.rows and results.rows[0]["count"] > 1:
                suggested_facets.append(
                    {
                        "name": relation.name,
                        "type": self.type,
                        "toggle_url": self.ds.absolute_url(
                            self.request,
                            self.ds.urls.modify(
                                self.request, add={"_facet_m2m": relation.name}
                            ),
                        ),
                    }
                )
        return suggested_facets

    async def facet_results(self):
        facet_results = []
        facets_timed_out = []
        if not self.table:
            return facet_results, facets_timed_out
        pairs = self.get_querystring_pairs()
        facet_size = self.get_facet_size()
        for source_and_config in self.get_configs():
            config = source_and_config["config"]
            source = source_and_config["source"]
            try:
                config_name = self._config_name(config)
                relation = await self._relation(config_name)
            except BadRequest:
                if source == "metadata":
                    # A facet from the configuration that this actor cannot
                    # use, most often because they cannot view its junction
                    # table, is left out rather than failing the page. It
                    # must not reveal whether the table exists. Any other
                    # reason is a mistake in the configuration, logged once
                    await self._warn_unresolved(config)
                    continue
                # One asked for in the query string gives the same error as
                # a ?_m2m. filter, the same for a missing table and one the
                # actor cannot view
                raise
            name = relation.name
            filter_key = m2m_filter_key(name)
            # The keys in this request that are this relationship's "has"
            # filter: _m2m.NAME or _m2m.NAME__exact
            parsed_name = (
                relation.junction,
                relation.far_column if relation.far_column_explicit else None,
                "exact",
            )
            exact_keys = {key for key, _ in pairs if parse_m2m_key(key) == parsed_name}
            try:
                facet_rows_results = await self.ds.execute(
                    self.database,
                    self._facet_sql(relation, facet_size + 1),
                    self.params,
                    truncate=False,
                    custom_time_limit=self.ds.setting("facet_time_limit_ms"),
                )
            except QueryInterrupted:
                facets_timed_out.append(name)
                continue
            facet_results_values = []
            facet_results.append(
                {
                    "name": name,
                    "type": self.type,
                    "results": facet_results_values,
                    "hideable": source != "metadata",
                    "toggle_url": self.ds.urls.modify(
                        self.request, remove={"_facet_m2m": config_name}
                    ),
                    "truncated": len(facet_rows_results) > facet_size,
                }
            )
            facet_rows = facet_rows_results.rows[:facet_size]
            expanded = await self.ds.expand_foreign_keys(
                self.request.actor,
                self.database,
                relation.junction,
                relation.far_column,
                [row["value"] for row in facet_rows],
            )
            for row in facet_rows:
                value = str(row["value"])
                selected_keys = [key for key in exact_keys if (key, value) in pairs]
                selected = bool(selected_keys)
                if selected:
                    toggle_path = self.ds.urls.modify(
                        self.request,
                        remove=[(key, value) for key in selected_keys] + ["_next"],
                    )
                else:
                    toggle_path = self.ds.urls.modify(
                        self.request, add={filter_key: value}, remove="_next"
                    )
                facet_results_values.append(
                    {
                        "value": row["value"],
                        "label": expanded.get(
                            (relation.far_column, row["value"]), row["value"]
                        ),
                        "count": row["count"],
                        "toggle_url": self.ds.absolute_url(self.request, toggle_path),
                        "selected": selected,
                    }
                )
        return facet_results, facets_timed_out
