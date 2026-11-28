# Many-to-many display prototype: notes

Branch `m2m-prototype`. This builds on the existing `?_m2m.JUNCTION=value` filters and the `?_facet_m2m=` facet. It adds automatic display of many-to-many relationships on table and row pages, JSON extras, and a write API for the editing UI.

Code:

- `datasette/m2m.py`: detection (`displayed_m2m_relations_for_table`, `DisplayedM2M`), prefetch (`fetch_m2m_items`, `m2m_data_for_rows`), and inline rows (`inline_m2m_rows`, `inline_m2m_through`)
- `datasette/m2m_html.py`: HTML cells and the row page sections
- `datasette/views/table_extras.py`: the `m2m`, `m2m_rows`, `m2m_through` extras (public) and `m2m_columns` (internal, HTML only)
- `datasette/views/m2m_write.py`: `M2MWriteView`
- `datasette/renderer.py`: `INLINE_ROW_EXTRAS` merges `m2m_rows` and `m2m_through` into the rows
- Templates: `_table.html`, `table.html` (mobile card labels), `row.html`. CSS is at the end of `app.css`.
- Tests: `tests/test_m2m.py`. Demo database: `demos/m2m/build_demo.py`

## Detection

A table J is auto-detected as a junction for table T when all of these are true:

- J has exactly two foreign key constraints, each on a single column, and at least one points at T
- Either J's primary key is exactly those two columns, which allows payload columns such as `role`, or J has no other (non-hidden) columns apart from an optional single-column `INTEGER` primary key

`reviews(id, movie_id, user_id, stars, body)` is rejected. So is any table with three foreign keys.

A self-referential junction (both foreign keys point at T) produces two relationships, one in each direction: `related_movies.related_id` (near = `movie_id`) and `related_movies.movie_id` (near = `related_id`). Their labels are `movies (related_id)` and `movies (movie_id)`.

Relationship names are `M2MRelation.name`: `junction`, or `junction.far_column` when the far column is needed to identify the relationship. These are the same names the `?_m2m.NAME=` filters use.

T must have a single-column primary key. Rowid tables and compound primary keys are skipped, and so are views.

The actor needs `view-table` on the junction table (through `resolve_m2m_relation`) and on the other table.

Table configuration can override this with the `m2m` key:

```yaml
tables:
  movies:
    m2m:                       # exactly these, in this order, including
      - movie_actors           # ones the heuristic rejects
      - name: reviews.user_id
        label: Reviewers
  people:
    m2m: false                 # none
```

Names that do not resolve are skipped silently.

The foreign key scan runs one `sqlite_master` + `pragma_foreign_key_list` query and is cached with `db._cached_schema_lookup(("m2m_foreign_keys",))`. The existing `m2m_relations_for_table` (used to suggest facets) now uses the same cache.

## Prefetch

The main table SQL is not changed. Each displayed relationship runs one extra query, keyed on the `table_column` values of the rows on the page (normally the primary key), passed in as JSON:

```sql
with page(id) as (select value from json_each(:m2m_ids))
select page.id,
  (select count(*) from (select distinct J.far from J
     where J.near = page.id and J.far is not null limit :cap+1)) as total,
  (select json_group_array(json_array(far, label)) from (
     select distinct J.far as far, O.label as label
     from J left join O on O.other_col = J.far
     where J.near = page.id and J.far is not null
     order by J.far desc limit :size)) as items
from page
```

- Size: 5 per cell on table pages and 20 on row pages. `?_m2m_size=N` sets it, up to 100 (`M2M_MAX_SIZE`).
- The count is capped at 10,000 (`M2M_COUNT_CAP`). More than that is reported as `total: 10000, total_capped: true` and shown as "10,000+ total".
- Items are ordered by the far key, descending. The label comes from `db.label_column_for_table(other)`, falling back to `str(value)`.
- The query runs with `facet_time_limit_ms`. A `QueryInterrupted` sets `timed_out: true` and a `sqlite3.Error` sets `error`. Either way the page still renders, with the cell showing "timed out".
- Integer and text keys go through JSON with their own types, and SQLite affinity handles the comparisons. A text primary key `'1'` works (tested). Blob keys are skipped.
- `?_nom2m=1` turns all of this off, for both HTML and the extras.
- Performance depends on an index on the junction's near column. A compound primary key `(a, b)` covers `a`. In the demo, movie 41 has 10,000 actors and the row page renders in a few ms.

## JSON

### `?_extra=m2m` (table and row JSON): a separate block

```json
"m2m": {
  "movie_actors": {
    "name": "movie_actors", "label": "people",
    "junction": "movie_actors", "table": "people",
    "column": "person_id",          // far column, in the junction
    "near_column": "movie_id",      // in the junction, points at this table
    "other_column": "id",           // in the other table
    "label_column": "name",
    "can_add": true, "can_remove": true,
    "timed_out": false, "error": null,
    "rows": {
      "<row path>": {               // same key as ?_shape=object / data-row
        "total": 315, "total_capped": false, "truncated": true,
        "items": [{"value": 7, "label": "Ada", "url": "/m2m/people/7"}],
        "url": "/m2m/people?_m2m.movie_actors=17"
      }
    }
  }
}
```

`rows` includes rows with nothing related (`total: 0, items: []`). When the query timed out, `rows` is `{}`. Each item's `url` is the other row's page, or `/db/other?col=value` if the far foreign key does not reference the other table's primary key.

The "see all" `url` is `/db/OTHER?_m2m.<reverse_name>=<key>`. `reverse_name` is `junction`, or `junction.near_column` for self-referential junctions or when the plain junction name would be ambiguous from the other table's side.

### `?_extra=m2m_rows` (table and row JSON): the same data inline in each row

Each auto-displayed relationship becomes a virtual column at the end of every row:

```json
{"id": 1, "title": "...", "movie_actors": {"total": 3, "truncated": true,
  "items": [{"value": 181, "label": "Ada Perlman 181"}]}}
```

- The value is always this object, never a bare list. `total_capped: true` is only included when the count was capped. Items have no `url`.
- A row with nothing related gets `{"total": 0, "truncated": false, "items": []}`. A relationship that timed out gets `null`.
- If the relationship name is also a real column of the table, the key is `_m2m.NAME`.
- This works with `_shape=objects`, `array`, `arrays`, `object` and `_nl=on`. `arrays` appends the values to each row, and `?_extra=columns` lists the virtual columns too. On a row page they appear in `"row"`.
- It can be combined with `?_extra=m2m`. `?_m2m_size=` applies to both.
- How it works: the extra resolves to `{"columns": [...], "rows": [{...} per row]}`, and `json_renderer` pops it out of the page and merges it into the rows (`INLINE_ROW_EXTRAS`), so the key never shows up at the top level.

### `?_extra=m2m_through` (table JSON): junction payload

When the request has exactly one `?_m2m.J=value` exact filter and J has payload columns (anything apart from the two foreign keys and an integer primary key), each row gets:

```json
"_m2m.movie_actors.through": {"role": "Cameo"}
```

This is prefetched with one query keyed on the page's keys. If there is more than one matching junction row, the first one wins. With no such filter, or no payload columns, it has no effect.

## HTML hooks

Table page (`_table.html`). The extra columns come after the real columns:

```html
<th class="col-m2m col-m2m-movie_actors" scope="col" data-m2m="movie_actors"
    data-m2m-table="people" data-m2m-junction="movie_actors"
    data-m2m-can-add="1" data-m2m-can-remove="1" title="Related people rows, ...">
  <span class="m2m-header-label">people</span> <span class="m2m-via">via movie_actors</span></th>
...
<td class="col-m2m col-m2m-movie_actors" data-m2m="movie_actors" data-row-path="17"
    data-m2m-total="315" [data-m2m-total-capped="1"]>
  <span class="m2m-items"><a class="m2m-item" href="/m2m/people/7" data-value="7">Ada</a>...</span>
  <a class="m2m-total" href="/m2m/people?_m2m.movie_actors=17">315 total</a>  <!-- only if truncated -->
</td>
<script type="application/json" class="datasette-m2m-columns">[{name, label, junction, table,
  column, near_column, other_column, label_column, can_add, can_remove, timed_out, css_class,
  title, write_path_template: "/m2m/movies/{row_path}/-/m2m/movie_actors"}]</script>
```

- `data-value` is JSON-encoded, so it is `7` or `"drama"`. Parse it with `JSON.parse`.
- The `th` deliberately has no `data-column` and no `<a>`, so `table.js` adds no column cog and mobile column actions skip it.
- `data-row-path` matches the `<tr data-row>` and the keys of `m2m.rows`.
- Timed out cells contain `<span class="m2m-timed-out">timed out</span>`.
- The narrow (card) layout gets a per-relationship `td.col-m2m-NAME:before` label in `table.html`.
- The `/-/fragment` view renders `_table.html` with the same data, so re-rendering a row after an edit keeps its m2m cells.

Row page (`row.html`): a "Related rows" section, placed before "Referenced by", which is kept.

```html
<section class="row-m2m"><h2>Related rows</h2>
  <div class="row-m2m-relationship col-m2m-movie_actors" data-m2m="movie_actors" data-row-path="1"
       data-m2m-table="people" data-m2m-junction="movie_actors" data-m2m-can-add="1"
       data-m2m-can-remove="1" data-m2m-write-path="/m2m/movies/1/-/m2m/movie_actors" data-m2m-total="3">
    <h3>people <span class="row-m2m-via">via movie_actors</span> <a class="row-m2m-total" href="...">3 total</a></h3>
    <div class="row-m2m-items col-m2m" data-m2m="movie_actors" data-row-path="1">
      <span class="m2m-items"><a class="m2m-item" ...>...</a></span></div>
  </div>
</section>
```

The row page shows up to 20 items. Its template context has `m2m_sections`.

## Write API

`POST /<db>/<table>/<row-pks>/-/m2m/<relationship>` with the JSON body `{"add": [values], "remove": [values]}`. Both keys are optional, and any other key gives a 400.

- Auth works like the other write APIs, with an actor cookie (plus CSRF for forms) or a `Bearer` token. The actor needs `view-table` on the table (otherwise 403), `insert-row` on the junction to add and `delete-row` on it to remove (403 `Permission denied: need insert-row on movie_actors`). An immutable database gives 403.
- The relationship can be any displayed one, or any name that `resolve_m2m_relation` accepts. Unknown names give a 404 with the `Invalid _m2m: ...` message. A missing row gives 404 `Record not found: [...]`.
- Removes run first, then adds, in one `execute_write_fn`.
- Each added value is looked up in the other table, and the stored value is the other table's own value, so `"2"` sent for an integer key is stored as `2`. Missing values give 400 `Values not found in genres.id: 99`. Nothing is written in that case.
- Adding a value that is already linked does nothing (`insert ... where not exists`).
- If the junction has other NOT NULL columns without defaults, adding gives 400 `Cannot add links through movie_awards: column year must be set, so insert rows into the movie_awards table directly`.
- Each list can have at most 1,000 values. Values must be strings or numbers.
- Events: `InsertRowsEvent(table=junction, num_rows=added)`, and one `DeleteRowEvent(table=junction, pks=[near value])` if anything was removed. The second is approximate, see the gaps below.
- Response:

```json
{"ok": true, "added": 2, "removed": 0, "name": "movie_genres", "row_path": "3",
 "can_add": true, "can_remove": true, "timed_out": false,
 "total": 2, "total_capped": false, "truncated": false,
 "items": [{"value": 2, "label": "Comedy", "url": "/data/genres/2"}, ...],
 "url": "/data/genres?_m2m.movie_genres=3"}
```

This is one `rows` entry from the `m2m` extra plus the status keys. It returns up to 20 items, or `?_m2m_size=`.

Permission flags: `can_add` and `can_remove` appear in the `m2m` extra, in the `datasette-m2m-columns` JSON, and in `data-m2m-can-add` and `data-m2m-can-remove` on the `th` and the row page section.

## Decisions taken where the brief left latitude

- Relationships are named exactly as the filters name them. Self-referential junctions get both directions.
- The header label is the other table's name, or `table (far_column)` for self-referential junctions. A config `label` overrides it.
- Items are shown as pills (`a.m2m-item`), not as comma-separated links.
- The "N total" link appears only when the list is truncated. On the row page it always shows in the heading.
- Counts use `distinct` far values, so duplicate junction rows are counted once.
- The m2m extras are flagged `expensive`.
- Inline values are `null` for a relationship that timed out, not a fake zero.

## Known gaps

- CSV/TSV ignore `m2m_rows` and `m2m_through`, so exports are unchanged.
- With `?_stream=1` JSON, only the first page has inline m2m data. Later streamed pages skip extras.
- Display only works when T has a single-column primary key (and the near foreign key references a column present in the row).
- A junction without an index on the near column scans the junction once per row on the page. The time limit protects the page, but large junctions without indexes will show "timed out".
- The delete event is approximate: junction rows often have no single pk, so the event carries the near value.
- For untyped (no affinity) far columns, the duplicate check on add compares the canonical value, so an existing `'2'` text value would not stop `2` being inserted.
- The `m2m_through` extra only exists at table scope. Row pages have no `_m2m.` filter.
- No rst docs beyond the auto-generated extra descriptions and a short `M2MWriteView` section in `json_api.rst`, which the docs tests require.
