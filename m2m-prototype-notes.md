# Many-to-many display prototype: notes

Branch `m2m-prototype`. This builds on the existing `?_m2m.JUNCTION=value` filters and the `?_facet_m2m=` facet. It adds automatic display of many-to-many relationships on table and row pages, JSON extras, and a write API for the editing UI.

Code:

- `datasette/m2m.py`: detection (`displayed_m2m_relations_for_table`, `DisplayedM2M`), prefetch (`fetch_m2m_items`, `m2m_data_for_rows`), and the `m2m_through` data (`m2m_through_for_rows`)
- `datasette/m2m_html.py`: HTML cells and the row page sections
- `datasette/views/table_extras.py`: the `m2m` and `m2m_through` extras (public) and `m2m_columns` (internal, HTML only)
- `datasette/views/m2m_write.py`: `M2MWriteView`
- Templates: `_table.html`, `table.html` (mobile card labels), `row.html`. CSS is at the end of `app.css`.
- Tests: `tests/test_m2m.py`. Demo database: `demos/m2m/build_demo.py`

## Detection

A table J is auto-detected as a junction for table T when J has exactly two foreign key constraints, each on a single (different) column, and at least one points at T.

Junction kinds (`junction_kind()` / `_junction_kind_for_shape()` in `m2m.py`, constants `JUNCTION_PLAIN = "plain"`, `JUNCTION_EXTRA_COLUMNS = "extra_columns"`, `JUNCTION_REPEATABLE = "repeatable"`; JSON key `junction_kind`; pair uniqueness from `_pair_is_unique()`, the same function behind `unique_pair`):

- plain junction table: no other columns (hidden and generated columns are not counted) apart from an optional single-column `INTEGER` primary key (`movie_genres`, `movie_tags`; also a pk of the two FKs, or of one of them, with nothing else).
- junction table with extra columns: other columns, and each pair appears once: the primary key, or a non-partial unique index, is exactly the two FK columns, in either order (`movie_actors` with `role`, `movie_crew`, and `memberships(id, user_id, team_id, role, unique(user_id, team_id))`, whose links are found by the pair and addressed by `id`).
- repeatable junction table: other columns, and the same pair can appear more than once (`reviews(id, movie_id, user_id, stars, body)`); any configured relationship through a table without exactly two single-column FKs also counts as repeatable. User-facing text uses `JUNCTION_REPEATABLE_DESCRIPTION` in `m2m.py` and `m2mLinksEditableByDefault()` in `edit-tools.js`.
- `links_editable_by_default(kind)`: plain and extra_columns. Edge-case table in `docs/many_to_many.rst` "Kinds of junction table", parametrised test `test_junction_kind` in `tests/test_m2m.py`.

- Plain junction tables and junction tables with extra columns: links editable from the related rows.
- Auto-detected relationships through repeatable junction tables are shown (cells, row page, extras, facets) and filter as normal, but their links can't be changed through the relationship: `can_add`/`can_remove`/`can_update` are false without checking permissions, so the edit and insert dialogs have no field for them; `POST .../-/m2m/NAME` gives 400 `Cannot edit links through reviews: it is a repeatable junction table, where the same rows can be linked more than once. Edit its rows on the reviews table, or list reviews in the m2m configuration for movies to edit links here`; `delete_m2m: ["reviews"]` gives 400 `Cannot delete links through reviews: it is a repeatable junction table, ...`. Their rows are edited on the junction table's own pages. The write API refuses these for names that are not displayed too.
- Relationships listed in the `m2m` config are editable whatever the kind (config is the opt-in), subject to permissions. `DisplayedM2M.configured`, `.junction_kind`, `.editable`.
- `junction_kind` is in the `m2m` extra, the `datasette-m2m-columns` JSON, `m2m_sections`, `GET /-/m2m` and `foreign_key_details`.
- Decision: a repeatable junction table is only auto-detected if the near column is indexed (first column of a non-partial index, or the table's single primary key: `_column_is_indexed()`, cached `PRAGMA index_list` / `PRAGMA index_info` statements per junction). Without it the blog demo's `blog_entry` page went from 40 ms to 230-300 ms and showed a "timed out" column, because `blog_entry_comprehend_entities` (67,086 rows, no indexes) was scanned for each row until `facet_time_limit_ms` stopped it. Configured relationships are shown regardless.
- Decision: a repeatable junction table with a foreign key to itself (`categories(id, parent_id -> categories, movie_id -> movies)`) is a tree, not a junction, and is skipped. Plain ones and ones with extra columns are detected.
- Three or more foreign keys: still not detected.

Newly detected in the demos: `m2m.db`: `reviews` on `users` (`movies via reviews`, no link field; `build_demo.py` now creates `reviews_movie` and `reviews_user` indexes, and they were added to the live demo database). On `movies`, `reviews` was already configured, so nothing changes there. `simonwillisonblog.db`: none, since `blog_entry_comprehend_entities` (`blog_entry` <-> `comprehend_entities`, with `score`, `begin_offset`, `end_offset`) has no index; with an index on `id` it would appear on `blog_entry`, and with one on `entity` on `comprehend_entities`.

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

Detection never uses the `pragma_foreign_key_list(...)`-style table-valued functions: those resolve like ordinary relation names, so a user table or view called `pragma_foreign_key_list` shadowed them (every table page in the database was a 500, and the fake rows could spoof relationships). The `PRAGMA` statement form cannot be shadowed. On a generated database with 2,000 tables (2,498 foreign key columns) the uncached scan went from 6.3 ms to 13.6 ms; it runs once per schema change. The foreign key scan lists the tables in `sqlite_master` and runs a `PRAGMA foreign_key_list("name")` statement for each, and is cached with `db._cached_schema_lookup(("m2m_foreign_keys",))`. The existing `m2m_relations_for_table` (used to suggest facets) now uses the same cache.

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
- `?_nom2m=1` turns this off: the HTML columns and row page section go, the `m2m` extra returns `{}`. Plain JSON never runs these queries anyway (only with `?_extra=m2m`). Documented behaviour: `?_nom2m=1` does not affect `?_extra=m2m_through` (only computed when requested, from the `?_m2m.` filter's junction rows; the link editor uses it together with `_nom2m=1`), `?_m2m.` filters or `?_facet_m2m=` (`m2m_disabled()` is only checked by the `m2m` extra and the row page). Pinned by `test_nom2m_scope`.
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

### `?_extra=m2m_through` (table JSON): junction payload

When the request has exactly one `?_m2m.J=value` exact filter and J has payload columns (anything apart from the two foreign keys and an integer primary key), the response gets a top-level `m2m_through` key, keyed by the same row paths as the `m2m` extra's `rows` (`row_paths_for_rows()`):

```json
"m2m_through": {
  "relationship": "movie_actors",
  "rows": {
    "177": {
      "links": [{"path": "1,177", "url": "/m2m/movie_actors/1,177", "through": {"role": "Narrator"}}],
      "links_truncated": false
    }
  }
}
```

`links` is always a list, one entry per junction row linking that row to the filter value, shaped like the links of the `m2m` extra (`path`, `url` and `through`, from the same query). This is prefetched with one query keyed on the page's keys, at most `M2M_LINKS_LIMIT` links per row. Every row with a non-null linking value is in `rows` (`links: []` if none matched). With no such filter, or no payload columns, the value is `null`. No extra changes `rows`: they always have the table's own columns only.

## HTML hooks

Table page (`_table.html`). The extra columns come after the real columns:

```html
<th class="m2m-col m2m-col-movie_actors" scope="col" data-m2m="movie_actors"
    data-m2m-table="people" data-m2m-junction="movie_actors"
    data-m2m-can-add="1" data-m2m-can-remove="1" title="Related people rows, ...">
  <span class="m2m-header-label">people</span> <a class="m2m-via" href="/m2m/movie_actors">via movie_actors</a></th>
...
<td class="m2m-col m2m-col-movie_actors" data-m2m="movie_actors" data-row-path="17"
    data-m2m-total="315" [data-m2m-total-capped="1"]>
  <span class="m2m-items"><a class="m2m-item" href="/m2m/people/7" data-value="7">Ada</a>...</span>
  <a class="m2m-total" href="/m2m/people?_m2m.movie_actors=17">315 total</a>  <!-- only if truncated -->
</td>
<script type="application/json" class="datasette-m2m-columns">[{name, label, junction, table,
  column, near_column, other_column, label_column, can_add, can_remove, timed_out, css_class,
  title, write_path_template: "/m2m/movies/{row_path}/-/m2m/movie_actors"}]</script>
```

- `data-value` is JSON-encoded, so it is `7` or `"drama"`. Parse it with `JSON.parse`.
- The `th` deliberately has no `data-column`, so mobile column actions skip it, and `table.js` adds no column cog to a `th[data-m2m]` (it otherwise adds one to every heading with a link). Its only link is "via movie_actors", to the whole junction table (`junction_url`). The card layout's label is generated CSS content (`td[data-m2m="NAME"]:before`), so it cannot be a link and stays plain text.
- `data-row-path` matches the `<tr data-row>` and the keys of `m2m.rows`.
- Timed out cells contain `<span class="m2m-timed-out">timed out</span>`.
- The narrow (card) layout gets a per-relationship `td[data-m2m="NAME"]:before` label in `table.html`.
- Decision (review R12): relationship cells and headers are `m2m-col m2m-col-NAME`, a prefix that cannot follow `col-`, since ordinary cells are `col-` + `to_css_class(column)` and real columns called `m2m` or `m2m-post_tags` got `col-m2m` / `col-m2m-post_tags`, picking up the relationship styling, skipping the clamp, and sharing the card label. CSS, `table-layout.js` and the card labels key off `[data-m2m]`. Old -> new: `col-m2m` -> `m2m-col`, `col-m2m-NAME` -> `m2m-col-NAME` (table cells, headers and the row page's `.row-m2m-items`). Tests: `tests/test_m2m_css_classes.py`, `test_m2m_classes_do_not_style_real_columns`.
- The `/-/fragment` view renders `_table.html` with the same data, so re-rendering a row after an edit keeps its m2m cells.

Row page (`row.html`): a "Related rows" section, placed before "Referenced by", which is kept.

```html
<section class="row-m2m"><h2>Related rows</h2>
  <div class="row-m2m-relationship m2m-col-movie_actors" data-m2m="movie_actors" data-row-path="1"
       data-m2m-table="people" data-m2m-junction="movie_actors" data-m2m-can-add="1"
       data-m2m-can-remove="1" data-m2m-write-path="/m2m/movies/1/-/m2m/movie_actors" data-m2m-total="3">
    <h3><span class="row-m2m-label">people</span> <a class="row-m2m-via" href="/m2m/movie_actors?movie_id=1">via movie_actors</a> <a class="row-m2m-total" href="...">3 total</a></h3>
    <div class="row-m2m-items m2m-col" data-m2m="movie_actors" data-row-path="1">
      <span class="m2m-items"><a class="m2m-item" ...>...</a></span></div>
  </div>
</section>
```

The row page shows up to 20 items. Its template context has `m2m_sections`.

## Write API

`POST /<db>/<table>/<row-pks>/-/m2m/<relationship>` with the JSON body `{"add": [values], "remove": [values]}`. Both keys are optional, and any other key gives a 400.

- Auth works like the other write APIs, with an actor cookie (plus CSRF for forms) or a `Bearer` token. The actor needs `view-table` on the table (otherwise 403), `insert-row` on the junction to add and `delete-row` on it to remove (403 `Permission denied: need insert-row on movie_actors`). An immutable database gives 403.
- The relationship can be any displayed one, or any name that `resolve_m2m_relation` accepts, but only if it is configured or meets the strict rule (see Detection; 400 otherwise). Unknown names give a 404 with the `Invalid _m2m: ...` message. A missing row gives 404 `Record not found: [...]`.
- Removes run first, then adds, in one `execute_write_fn`.
- Each added value is looked up in the other table, and the stored value is the other table's own value, so `"2"` sent for an integer key is stored as `2`. Missing values give 400 `Values not found in genres.id: 99`. Nothing is written in that case. The lookup runs inside the write transaction, one `with v(i, value) as (values ...)` query per 500 values (no JSON1 needed, under the 999-variable limit of old SQLite), so a value deleted from the other table meanwhile is not linked. The row itself is also read again by primary key inside the transaction (`reread_row()`), with its linking column taken from there; a row deleted meanwhile gives 404 `Row not found: it was deleted before the links were written`, for the link API and the `m2m` key of row update.
- Adding a value that is already linked does nothing (`insert ... where not exists`).
- If the junction has other NOT NULL columns without defaults, adding gives 400 `Cannot add links through movie_awards: column year must be set, so insert rows into the movie_awards table directly`.
- The three lists can have at most 1,000 items in all (`M2M_MAX_WRITE_ITEMS`). Values must be strings or numbers.
- Events: `InsertRowsEvent(table=junction, num_rows=added)`, and one `DeleteRowEvent(table=junction, pks=<that junction row's primary key>)` per junction row deleted (compound key in primary key order, `[id]`, or `[rowid]` for a keyless junction), keys read by a select inside the delete's transaction (`delete_rows_returning_pks()`, no `RETURNING` since that needs 3.35). Fired after commit, ordered by removal value then key. Interim: thousands of links means thousands of events, tracked in https://github.com/simonw/datasette/issues/3141.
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

## CSV and TSV

Decision: m2m data is never included in CSV or TSV export, streaming or not, whatever `?_extra=` says (`m2m` and `m2m_through` are ignored by those renderers). Documented in `docs/many_to_many.rst` ("CSV and TSV export") and `docs/csv_export.rst`. Tested by `test_m2m_never_in_csv_or_tsv`.

## Decisions taken where the brief left latitude

- Relationships are named exactly as the filters name them. Self-referential junctions get both directions.
- The header label is the other table's name, or `table (far_column)` for self-referential junctions. A config `label` overrides it.
- Items are shown as pills (`a.m2m-item`), not as comma-separated links.
- The "N total" link appears only when the list is truncated. On the row page it always shows in the heading.
- Counts use `distinct` far values, so duplicate junction rows are counted once.
- The m2m extras are flagged `expensive`.
- Inline values are `null` for a relationship that timed out, not a fake zero.
- Detection fails soft: any exception (not only a timeout) while finding the relationships or setting up the prefetch is logged (`datasette.m2m` logger), the table and row pages render with no relationship columns, the filter form leaves out "Related tables", facet suggestions leave out `m2m`, and the `m2m` extra is `{}` with a top-level `m2m_error` message (a new key, so existing consumers that iterate `m2m` are unaffected). `BadRequest` from a bad `?_m2m_size=` still propagates. Explicit `?_m2m.` filters and `?_facet_m2m=` and the write APIs still raise, as a 500 with the message.
- Without SQLite's JSON functions (`supports_json()` false, e.g. 3.25 built without `-DSQLITE_ENABLE_JSON1`): `m2m_data_for_rows()` returns `M2MUnavailable(M2M_NEEDS_JSON)` before any query, so pages/extras/dialogs show nothing and `m2m_error` explains; `m2m_through_for_rows()` returns its unavailable value; facet suggestions skip m2m; `m2m_filters` is empty and `form_hidden_args` keeps `?_m2m.` keys as hidden fields. Filters, `?_facet_m2m=`, write APIs (response gets `m2m_error` instead of items), delete, `/-/m2m`, create/drop do not use JSON functions. Create/alter only compute `visible_schema_names()` (bulk `allowed_resources`) when relationships are being created. Caveat: main's own permission SQL uses `json_each`/`json_group_array`, so on such a build Datasette itself 500s on table pages; ~1,560 of main's tests fail there.

## Known gaps

- Accepted (review R15): relationships staged in the create table dialog's manual mode are dropped without a word when the table is created from data.
- `?_stream=1` and the m2m extras: the JSON renderer does not stream, so `?_stream=1` is ignored for `.json` and every row of the page has its m2m data. The gap only affects a plugin output format that streams and reads the extras: pages after the first are fetched without extras, so it would get m2m data for the first page only.
- Display only works when T has a single-column primary key. A near foreign key that references a column hidden from the page (`?_nocol=slug`, `?_col=`) used to give every row `total: 0` and an empty cell; decision (review R9): `_linking_values_for_rows()` reads that column by primary key for the page's rows (one query), so the relationship still works. Test: `tests/test_m2m_hidden_linking_column.py`.
- A junction without an index on the near column scans the junction once per row on the page. The time limit protects the page, but large junctions without indexes will show "timed out".
- Removed links fire one delete event per junction row, with its real key: can be thousands of events, https://github.com/simonw/datasette/issues/3141.
- For untyped (no affinity) far columns, the duplicate check on add compares the canonical value, so an existing `'2'` text value would not stop `2` being inserted.
- The `m2m_through` extra only exists at table scope. Row pages have no `_m2m.` filter.
- No rst docs beyond the auto-generated extra descriptions and a short `M2MWriteView` section in `json_api.rst`, which the docs tests require.

## Editing UI

Links are edited in the row edit dialog and the insert dialog, as one extra field per relationship under a "Related rows" heading, after the ordinary columns. There is no separate quick-edit button on cells or row page sections (one was built and then dropped at the maintainer's request). On the row page, "Row actions → Edit row" opens the same dialog, and the page reloads after saving, so the "Related rows" section is refreshed.

Code: the "Many-to-many link editor" section near the end of `datasette/static/edit-tools.js` (`createM2MLinkEditor`, `renderRowEditM2MFields`, `renderRowInsertM2MFields`, `saveRowEditM2MChanges`), CSS at the end of `app.css`, a small hook added to `autocomplete.js`. Edit tools stay lazy-loaded: nothing new loads for read-only visitors.

### The field

- An "Add TABLE..." autocomplete input on top, searching the other table's `/-/autocomplete` endpoint. Below it a summary line ("10,000 linked · showing 20 · 1 to add, 1 to remove") and, for more than 10 links, a "Filter linked" box. Then the links as chips, each with × to remove, then "Show 50 more" when there are more.
- Changes are staged. An added link becomes a white dashed chip with a filled NEW badge and × ("Don't add"). A removed link stays in place, struck through, with a REMOVED badge and ↺ to undo. Focus stays on the same chip's button after remove/undo.
- Save sends one request: the row update (`update` only if a column changed) with an `m2m` key holding `{"add", "update", "remove"}` for each changed relationship (`rowEditM2MPayload()`). Untouched relationships send nothing. See "Atomic saves" below.
- Never loads the whole list. The dialog asks for the row JSON with `?_extra=columns,column_types,column_details,m2m&_m2m_size=20`, so it gets the first 20 links of each relationship and the total. "Show 50 more" pages through `/db/OTHER.json?_m2m.REVERSE=KEY&_sort_desc=OTHER_COL&_col=LABEL&_shape=objects&_size=50&_nom2m=1&_nocount=1...`, starting with `OTHER_COL__lt=<last shown>` (the server-rendered first page is ordered by the far key descending) and then following `next`. "Filter linked" uses the same URL with `LABEL__contains=` (or the key column if there is no label column), and filters in the browser instead once everything has been loaded.
- Duplicates: autocomplete suggestions that are already linked or already staged are marked "linked"/"added" and greyed out; choosing one says "X is already linked." and flashes the chip if it is shown. For links that have not been loaded yet, the editor checks the suggestions with one `OTHER_COL__in=[...]` query against the linked rows. Anything that slips through is harmless: the write API ignores existing links, and the status message says "(N already linked)".
- Keys are kept as typed JSON values throughout (from the m2m extra, the autocomplete `pks` and the table JSON), so text keys (`genres.slug`) and integer keys both work. Labels fall back to the key when the other table has no label column. Long labels are truncated per chip with a `title`.
- `can_add` false hides the input; `can_remove` false hides the × buttons; a relationship with neither is not shown. Adding needs the far key to reference the other table's single primary key (that is what autocomplete returns); otherwise the field says so and only removal works.
- Self-referential relationships (`related_movies.related_id` and `related_movies.movie_id`) each get their own field.
- Errors about a relationship are shown in the dialog's error box ("Could not save tags via movie_tags: ...") and under that relationship. Nothing is saved when anything fails, so the dialog keeps everything staged and Save sends it all again.
- After saving on the table page the row is re-rendered from `/-/fragment?_row=`, m2m cells included, and the status line reads e.g. "Updated row 2. tags: added 1, removed 1."
- Insert dialog: a field per relationship with `can_add` (from the `datasette-m2m-columns` JSON on the table page). The links go in the insert request's `m2m` key, so the row and its links are inserted together.
- Keyboard and screen readers: each field is a `role="group"` labelled by its name; the inputs and the chip list have labels ("Search people to link via movie_actors", "Linked people via movie_actors"); each chip button has an aria-label ("Remove Ada", "Undo removing Ada", "Don't add Ada"); a polite live region announces each staged change. Enter in the add or filter box never submits the form. Escape closes the suggestion list first, clears a filter second, and only then closes the dialog (with the usual "Discard unsaved changes?" confirmation, which now also counts staged link changes).

### Backend additions

- The `m2m` extra and the `datasette-m2m-columns` JSON have two new keys per relationship: `other_column_is_pk` and `autocomplete_url` (`/db/OTHER/-/autocomplete`, or `null` when the far key is not the other table's primary key).
- `table.html` loads `autocomplete.js` when the insert or row edit dialog can add links; `row.html` likewise.

### autocomplete.js changes (shared with foreign key fields)

- Optional `element.prepareResults = async (rows) => rows` hook; rows can be marked `_disabled` and given a `_note`, shown greyed out with the note. Choosing a disabled row fires `datasette-autocomplete-unavailable` instead of selecting it.
- Optional `empty-message` attribute and `_action` rows (`datasette-autocomplete-action` event), see "Text left in the search box" below.
- Mobile Safari fix: the suggestion list used to be `position: fixed` at coordinates from `getBoundingClientRect()`. With the iOS on-screen keyboard open (visual viewport shorter than and offset from the layout viewport) that put the list away from the input, above the "Related rows" heading, and its height came from `window.innerHeight` so it was cut to ~3 rows. The list is now `position: absolute` inside the `<datasette-autocomplete>` element, so it always moves with the input. `positionListbox()` only chooses below or above (bottom edge touching the input) and a max height, from the room inside the visual viewport and every scrolling/clipping ancestor (the dialog body), and scrolls a partly hidden input into view first. It re-runs on window and `visualViewport` resize. Trade-off: the list no longer overflows outside the dialog onto the backdrop; it stays inside the dialog body and scrolls.

### Tests

- `tests/test_m2m.py`: `test_m2m_editing_scripts_only_for_editors`, plus the new keys in `test_m2m_extra_table_json`.
- `tests/test_playwright.py` (`just playwright -k m2m`, passes in chromium and webkit): `test_m2m_row_page_edit_dialog_stages_and_saves` (row page edit, add via autocomplete, duplicate no-op, remove/undo focus, save, Related rows refreshed) and `test_m2m_row_edit_dialog_saves_row_and_links` (300 links paged 20 → 70, column + link change saved together, only the changed relationship POSTed, table row re-rendered).
- Screenshots: `demos/m2m/screenshots/`.

### Known gaps and questions

- Editing links needs `update-row` on the table (to open the row edit dialog) or `insert-row` (insert dialog), as well as `insert-row`/`delete-row` on the junction. An actor who can only write the junction table has no UI for it now that the quick-edit button is gone.
- Junction extra columns (`movie_actors.role`) are shown, set when adding and edited from the editor, except for junctions that can link a pair more than once. See "Extra columns" below.
- "Filter linked" with a server query matches `LABEL__contains`, which is case-insensitive only for ASCII (SQLite `like`). Far key columns whose names start with `_` would need `__exact`-style escaping in the paging URLs; not handled.
- Item links in chips use `encode_key_value`-style paths without type prefixes for loaded pages, so a far key in an untyped (no declared type) column may link to the wrong row page. The first page from the server has correct URLs.
- Staged changes are kept only while the dialog is open.
- The iOS keyboard fix was checked in WebKit with the iPhone 13 profile by shrinking the viewport, which does not reproduce the keyboard's visual viewport offset exactly; it needs a check on a real phone.

## Extra columns (step 1: visible, and removal says what it deletes)

"Extra columns" is the user-facing name (UI text and docs) for a junction table's columns other than its two foreign keys, an `INTEGER` primary key (rowid) and generated columns. Code that predates this keeps `through` (`m2m_through`, the `through` of links); internal helpers in `datasette/m2m.py`:

- `junction_extra_columns(db, relation)` returns the `Column` objects; shared by `_displayed_from_relation`, `m2m_through_for_rows` and the write view's "required column" check (`extra_column_required()`). Generated columns are now excluded from `m2m_through` too.
- `junction_pair_is_unique(db, relation)`: the junction's primary key is exactly the two foreign key columns, or a non-partial unique index is exactly those two, in either order. The index lookup runs the `PRAGMA index_list` / `PRAGMA index_info` statements, cached with `_cached_schema_lookup(("m2m_unique_indexes", junction))`.
- `DisplayedM2M` gained `extra_columns`, `unique_pair` and `junction_order` (the junction's pks, or `rowid`, used to order a non-unique pair's rows).

### JSON

Relationship metadata, in the `m2m` extra and the `datasette-m2m-columns` JSON (so the insert dialog has it too):

```json
"extra_columns": [{"name": "job", "type": "TEXT", "notnull": true, "has_default": false}, ...],
"unique_pair": true
```

Always present (`[]` for plain junctions). (Superseded by "Links, truncation and split pills" at the end: items now have `links`, not `through`/`junction_rows`.) Originally, per item, only when `extra_columns` is non-empty:

- unique pair: `"through": {"role": "Lead"}` (the object, values can be null)
- non-unique pair: `"through": [{...}, {...}]` (one object per junction row, primary key order, at most `M2M_THROUGH_ROWS_LIMIT` = 10) plus `"junction_rows": 2` (the uncapped count)

The shape is decided per relationship by `unique_pair`, so a client branches once. Plain junctions are unchanged. The values come from the same single prefetch query: the `items` subquery now selects the shown far keys first (`limit :m2m_size`), then for each one a correlated `json_group_array(json_object(...))` over the junction rows for (near, far), plus `count(*)` for non-unique pairs. That is one indexed lookup per shown item, no extra queries. Blob values become `'<Binary: N bytes>'` strings (JSON cannot hold blobs). (Since "Extra column values in pills" below, pills show the `pill_columns` subset.) The write API response includes it (it reuses `m2m_data_for_rows`).

`?_extra=m2m_through` gives every junction row of a pair, in primary key order, as its `links`. It is not affected by `?_nom2m=1` (documented), which the editor relies on.

### Editor

- "Show more" / "Filter linked" add `_extra=m2m_through`, `_extra=primary_keys` and `_extra=column_details` to the `/db/OTHER.json?_m2m.REVERSE=KEY` URL when the relationship has extra columns, work out each row's path with `rowPathFromRowData()` from `edit-tools-rows.js` and read `m2m_through.rows[path]` (`m2mFetchLinkedRows`, `m2mItemFromTableRow`). Items from either source are normalised to `{value, label, url, throughRows: [...], junctionRows}` (`m2mItemFromEntry`, `m2mNormalizeThrough`).
- Chips: `Ada Lovelace · Lead`, `Grace Hopper · Editor · Editorial · credited: 1` (numbers get their column name, `stars: 4`; text values alone), null/empty values skipped, each value truncated to 28 characters with `…`, and the whole label still ellipsised by CSS at phone width. `title` has the name and every `column: value` in full; a visually hidden span with the same text is the `aria-describedby` of the chip link and its button. All-null extras: just the name.
- Non-unique pairs (decision): one chip per related row, `user1 · 2 rows`, with every junction row listed in the title (`1. stars: 2, body: ...`). One chip because the write API's `remove` takes the far value and deletes every matching junction row, so separate chips could not be removed separately.
- Removal: `Ada Lovelace will be removed when you save, deleting role: Lead.`; for a non-unique pair `user1 will be removed when you save, deleting 2 rows from reviews: (1) stars: 2, body: ... (2) stars: 5, body: ...` (values up to 80 characters; `including` when more rows than were fetched). The message gets a muted red left border (`.m2m-editor-message-deletes`) when it describes deleted data. The struck-through chip keeps its extra values (struck) and its title adds the same sentence, so the information survives a later message. Undo unchanged.
- Adding: `.m2m-editor-new-links-note` under the chips while something is staged: `New links are saved with role empty.` / `... with stars and body empty.` / `... with department empty and credited set to its default.` The new chip's title says the same.
- Required extra column (notnull, no default; `movie_crew.job`): step 1 hid the add box behind `.m2m-editor-required-note`. Since step 2 that note only appears for non-unique junctions with a required column (which cannot get the form); unique ones get the add box and the form.
- Tests: `test_m2m_extra_columns_*` in `tests/test_m2m.py`; `test_m2m_edit_dialog_extra_columns` in `tests/test_playwright.py` (chromium and webkit; the `m2m_server` fixture gained `movie_actors.role`, `movie_crew`, `users` and `reviews`, configured with `m2m:`). Screenshots: `demos/m2m/screenshots/extra-step1-*.png`.
- Step 2 (below) made the values settable and editable.

## Extra columns (step 2: editing and adding)

### Write API

`POST .../-/m2m/NAME` takes `add`, `remove` and `update` (each optional, at most 1,000 items in all):

```json
{"add": [5, {"value": 7, "through": {"role": "Lead"}}],
 "update": [{"value": 3, "through": {"role": "Narrator"}}],
 "remove": [9]}
```

- Key name `through`, matching the read side (the links of `m2m` items and of `m2m_through`). Items have only `value` and `through` (400 `Invalid keys in add item: ...`). `through` may only name extra columns (400 `Unknown column for movie_actors: rol. Its extra columns are: role`, or `X has no extra columns to set`). Values: string, number, null, `{"$base64": true, "encoded": ...}` (via `decode_write_json_row`, as the insert/update APIs); booleans become 1/0; other types 400. Column types on the junction are checked with `_validate_column_types` (shared with the row update API). Parsing is `_parse_item()` in `m2m_write.py`.
- Add: a required extra column (notnull, no default) missing or null is 400 `Cannot add 7 through movie_crew: column job must be set, for example {"value": 7, "through": {"job": ...}}`. This replaced the step-1 blanket refusal. Columns left out of `through` are left out of the insert, so database defaults apply. Adding an already-linked value is still a no-op (decision: its `through` values are ignored and it is not counted in `added`; use `update`). For non-unique pairs the same rule holds, so no duplicates are created.
- Update: needs `update-row` on the junction (403 `Permission denied: need update-row on J`), `through` must be non-empty, refused for `unique_pair: false` (400 `Cannot update links through reviews: it can link the same pair of rows more than once, ...`), and a value that is not linked is 400 `Cannot update 3: it is not linked to this row`. SQLite errors (NOT NULL) are 400.
- Order remove → update → add in one `execute_write_fn` (transaction): any failure, including "not linked", rolls everything back. Tested by removing and updating the same value in one request.
- Events: one `UpdateRowEvent(table=junction, pks=<junction row pk values, or [rowid]>)` per updated link, read inside the write before the update.
- Response adds `updated` and `can_update`. `can_update` (update-row on the junction) is also in the `m2m` extra, the `datasette-m2m-columns` JSON, `data-m2m-can-update` on the table `th` and row page sections, and `m2m_sections`.
- `extra_columns` entries gained `default` (SQL expression), `sqlite_type`, `column_type` (`{"type", "config"}` or null, from `get_column_types` on the junction) and `autocomplete_url` (extra column that is a foreign key to a single-pk table the actor can view), so the editor can build the same fields as the row edit dialog (`_extra_column_infos()`).

### Editor

- A relationship is inline-editable (`m2mExtraEditable`) when it has extra columns and `unique_pair`. Linked chips get a ✎ button (`.m2m-chip-edit`, aria-label "Edit role for Ada Lovelace" / "Edit job, department and credited for X", `aria-expanded`) only with `can_update`; clicking the values after the name (`.m2m-chip-extra-editable`) does the same. The name is now `a.m2m-chip-name` inside `span.m2m-chip-label`, so it stays a link to the related row.
- The form (`li.m2m-chip-form`, `role=group` labelled by its heading) goes directly after the chip in the list, full width; the list's 15rem max-height is lifted while a form is open. Fields come from `createRowEditField()` (same controls, value kinds, null handling, column types/plugins via the dialog's manager, textarea for long values, "default 1 · Set value" blocks, foreign key autocomplete). `collectRowFormValues` and `markRowEditFieldsSaved` skip controls inside `.m2m-editor`. Enter (in an input) = Done, Escape = Cancel without closing the dialog. One form at a time; opening another applies the open one first.
- Done stages: for a linked chip only the columns that differ from the database go into `editor.edited` (key → `{column: value}`); no difference clears the edit. The chip shows the merged values, an EDITED badge, ✎, ↺ (undo changes) and ×. Summary: "9 linked · 1 to add, 1 to change". Save sends `update`.
- Removal wins over an edit (`update` excludes removed keys, the chip shows REMOVED); the removal message and title use the original database values (`item.throughRows`), not the staged ones; undoing the removal shows the edit again.
- Adding: choosing a suggestion adds the NEW chip and opens its form with focus in the first field. Fields start blank (no "Current value: NULL"); blank optional columns are left out (`omitIfBlank`), columns with a default start as "default X · Set value" and are left out unless set, so the database default applies. A required column left blank → "job is required" on the field (`setValidity`, same as other dialog validation) and in the field's message, the form stays open. Cancel on a never-confirmed new chip un-adds it; on a confirmed one it keeps the earlier values. Save first applies any open form (`applyRowEditM2MForms`); if one is invalid the save stops (native validation bubble on the field, or the dialog error box) and nothing is POSTed.
- Insert dialog: works the same (shared code), including required columns.
- Non-unique (reviews): unchanged from step 1 (visible, removable with the warning, add saves empty values) plus `.m2m-editor-pair-note`: "stars and body cannot be edited here, because reviews can link the same rows more than once. Edit them in the reviews table." with a link.
- No column-count cap: movie_crew's three fields fit at iPhone width (labels stack above inputs under 577px).
- Tests: `test_m2m_write_add_with_extra_columns`, `test_m2m_write_extra_column_errors`, `test_m2m_write_update`, `test_m2m_write_update_event`, `test_m2m_write_is_one_transaction`, `test_m2m_write_update_permission` (tests/test_m2m.py); `test_m2m_edit_dialog_sets_extra_columns`, `test_m2m_edit_dialog_edits_paged_in_link`, `test_m2m_insert_dialog_sets_extra_columns`, `test_m2m_edit_dialog_extra_columns_permissions` (tests/test_playwright.py, chromium + webkit). Screenshots `demos/m2m/screenshots/extra-step2-*.png`.
- Gaps: column-type plugins get `context.table` = the main table, not the junction. "Filter linked" matches labels only, not extra values.

## Text left in the search box, "No matching" and creating related rows

Bug: typing "No-match" into a link field's search box (nothing matches) and pressing "Insert row" saved the row and silently dropped the text. Three changes, chosen by the maintainer ("auto-pick an exact match on save" was rejected).

### 1. Leftover text blocks the save

- `blockRowEditM2MLeftoverText()` runs in `saveRowEditDialog()` after open extra-column forms are applied and before anything is sent, in both the edit and the insert dialog. For each field whose search box has non-whitespace text, `m2mEditorLeftoverError()` asks the autocomplete endpoint once for that text, then shows under the box (`p.row-edit-field-validation-error.m2m-editor-input-error`, `role="alert"`, in the input's `aria-describedby`, input `aria-invalid="true"`, red border):
  - no rows: `No tags row matches "No-match". Pick a suggestion, create it, or clear this box.` (`create it, ` only with `can_create`; without it `No topics row matches "zzz". Pick a suggestion or clear this box.`)
  - some rows: `Pick a suggestion or clear this box.` (also when the lookup fails, so it never claims nothing matches)
- The first such box is focused and scrolled into view; the search that focusing schedules is cancelled so the suggestion list does not cover the message. Nothing is POSTed. The error clears when the box is emptied, or a suggestion or the create item is chosen. `state.isSaving` is held during the lookup so a second click cannot start a save.
- Decision: in the edit dialog this also applies when nothing else changed (previously Save just closed the dialog, dropping the text).

### 2. "No matching tags rows"

- `<datasette-autocomplete>` gained an opt-in `empty-message` attribute: when a non-empty search returns no rows, the list opens with a non-choosable line (`.datasette-autocomplete-empty`, `role="presentation"`, italic, muted) instead of staying closed. The live status says the same. Without the attribute nothing changes (the filter form and foreign key fields do not set it). Documented in the comment at the top of `autocomplete.js` (there are no rst docs for the component).
- The link editor sets it to `No matching <table> rows` (table name never inflected).

### 3. Creating the missing row (Airtable style)

- `<datasette-autocomplete>` also gained action rows: rows returned by `prepareResults` with `_action` and `_actionLabel` are rendered after the rows as `.datasette-autocomplete-option.datasette-autocomplete-action` (blue text, a rule above), and choosing one (mouse, touch, or arrows + Enter) fires `datasette-autocomplete-action` without changing the input. Actions do not count as matches and are not highlighted when the list opens: decision, so Enter on "No-match" does nothing (and the save is then blocked) instead of staging a create the user may not have meant; ArrowDown reaches it. Enter on a list with matches still picks the first match, as before.
- The editor appends `+ Create tags row "No-match"` when `can_create` and no suggestion's label or key equals the trimmed text, ignoring case (`m2mEditorCreateAction()`). Choosing it (`m2mEditorAddCreate()`) stages an `added` item `{create: label, value: null}` keyed `{"create": label}` (`m2mItemKey()`), shown as the usual dashed NEW chip with × ("Don't create No-match") and a title line "A new tags row, created when you save." Message: `A new tags row "No-match" will be created and linked when you save.` (insert dialog: `...linked to the new row.`). The same text again flashes the chip: `No-match is already going to be created.` Required junction extra columns open the existing inline form first (heading `New people row Kazan`), as for existing rows.
- Save sends `{"create": {label_column: label}}` (plus `through`) in the same `add` list; the status line reads e.g. `tags: created 1, added 1`. Insert dialog: same path, in the insert request.
- Metadata: `can_create` and `create_label_column` in each relationship of the `m2m` extra, `datasette-m2m-columns` (insert dialog), the write API response and the `/-/m2m` relationships list. `create_label_column` is null unless `can_create`.
- Rule (`other_table_create_rule()` in `m2m.py`, plus permissions in `_displayed_from_relation()`): `can_create` = `can_add` (insert-row on the junction, mutable db, links editable by default or configured) AND insert-row on the other table AND the other table has a label column (`label_column_for_table()`, so `label_column` config counts) that is a real, non-generated column AND its primary key is exactly one column, the one the junction points at, which is either an `INTEGER` primary key of a rowid table (not `WITHOUT ROWID`, not `INT`) or the label column itself (text pk; an integer pk that is the label is refused) AND every other column is nullable, has a default or is generated. Required junction extra columns do not stop it.

### Write API

- `add` items may be `{"create": {"<label_column>": "No-match"}}`, optionally with `"through": {...}`. Only the label column (400 `create can only set name, the label column of tags: got id, name`), a non-blank string (400 `create name must be a string that is not blank`), not together with `value`, not in `update`. Relationship not creatable: 400 `Cannot create locked rows through post_locked: column weight is required` (reason from the rule). No insert-row on the other table: 403 `Permission denied: need insert-row on tags`; the junction check (`need insert-row on post_tags`) comes first. Required extra columns: 400 `Cannot add {"name": "Ed"} through post_roles: column job must be set, for example {"create": {"name": "Ed"}, "through": {"job": ...}}`.
- Inside the same `execute_write_fn` as remove/update/add: if the label column is unique (the pk, or a single-column non-partial unique index) and a row with exactly that label exists (SQL `=`, so case-sensitive unless the column has a collation), it is linked instead of created; otherwise a row is inserted with just the label (`lastrowid`, or the label for a text pk). The same label twice in one request is one row. Any failure rolls back everything, including created rows (tested with a CHECK constraint on the junction and with a missing value).
- Response: `"created": [{"value": 31, "label": "No-match"}]` (always present), `can_create`. Event: one `InsertRowsEvent(table=other, num_rows=len(created))`, before the junction's.
- Tests: `test_m2m_create_*` in `tests/test_m2m.py` (own `create_ds` fixture); `test_m2m_leftover_search_text_blocks_{edit,insert}_dialog_save`, `test_m2m_no_matching_rows_and_create_item`, `test_m2m_create_row_from_edit_dialog`, `test_m2m_create_row_from_insert_dialog_with_required_extra_column`, `test_m2m_create_item_at_phone_width` in `tests/test_playwright.py` (own `m2m_create_server` fixture).
- Screenshots: `demos/m2m/screenshots/link-nomatch-*.png` (demo movies/tags, nothing saved).

### Gaps

- The exact-match check that hides the create item only sees the 10 suggestions the autocomplete endpoint returns; an exact match ranked lower would still offer "Create". For a unique label column the API then links the existing row, so no duplicate.
- Creating a row whose label matches an existing row differing only in case is allowed by the API (unique check is SQL `=`); the editor does not offer it.
- Leftover text does not count as an unsaved change for the "Discard unsaved changes?" confirmation on close.

## Filters in the table page filter form

Each `?_m2m.NAME[__lookup]=value` pair in the URL is a row in the filter form (`table.html`), numbered after the column filter rows, instead of a hidden input. `form_hidden_args` no longer includes `_m2m.` keys (this also changes `?_extra=form_hidden_args` JSON), so a filter is never submitted twice.

Code: `m2m_filter_ui()` at the end of `datasette/m2m.py` (exposed to the template as the internal `m2m_filters` extra), `_filter_redirect_key()` in `datasette/utils/__init__.py`, the "Many-to-many filter rows" section of `datasette/static/table.js` (`initM2MFilterRows`), a few rules in `app.css` after `.filters input.filter-value:focus` and in the narrow-screen block. Tests: `test_m2m_filter_form_*` in `tests/test_m2m.py`, `test_m2m_filter_form_add_change_remove` in `tests/test_playwright.py`. Screenshots: `demos/m2m/screenshots/filter-*.png`.

- Column select: every row's select has the columns, then `<optgroup label="Related tables">` with one `<option value="_m2m.NAME" data-m2m-table="OTHER" data-m2m-autocomplete="/db/OTHER/-/autocomplete">` per relationship. The label is the display column label plus the junction: `blog_tag (via blog_blogmark_tags)`, `people (followed_id) (via follows)`, or a config `label`.
- Which relationships: the auto-displayed ones first (`displayed_m2m_relations_for_table`, so config order and labels apply), then the rest of `m2m_relations_for_table()` (for example `credits.role_id` for a three-foreign-key table), de-duplicated by (junction, near, far). A relationship in the URL that neither lists (a self-referential one hidden by `m2m: false`) is added so its row can show it. `?_m2m.junction.far=` for a relationship whose canonical name is `junction` is shown as that relationship and re-submitted under the canonical name. Junction tables the actor cannot view are never listed (the `_m2m.` filter rejects them anyway). If the junction is visible but the other table is not, the relationship is listed with no `data-m2m-autocomplete` and no label lookup, so the value is the key.
- In the demo this lists `blog_tag (via blog_blogmark_tags)` and also `blog_note (via blog_entry)` and `blog_series (via blog_entry)`: `blog_entry` has foreign keys to `blog_blogmark`, `blog_note` and `blog_series`, so `?_m2m.blog_entry.series_id=` is accepted, though it is not really a junction table. If that is noise, restricting the list to displayed relationships is a one-line change in `m2m_filter_ui()`.
- Operators: `has` (exact), `does not have` (not), `has any of` (in), `has none of` (notin), `M2M_FILTER_LOOKUPS`. The redirect maps `_filter_column=_m2m.NAME&_filter_op=exact` to `?_m2m.NAME=v` and the others to `__not`, `__in`, `__notin`; any other operator (only reachable without JavaScript, from the column operator list) gives a 400 saying which operators work. The column list's `=`, `!=`, `in` and `not in` use the same keys, so they work too.
- Values: server-side the row's `<input class="filter-value" name="_filter_value_N">` holds the key, with `data-m2m-label` and `title` set to the label for exact/not rows (looked up with `m2m_value_labels()`, shared with the summary line). This is the no-JavaScript fallback: the key is visible and editable.
- JavaScript: for exact/not rows with an autocomplete URL, the input is wrapped in `<datasette-autocomplete class="filter-value-autocomplete">`, loses its name and shows the label, and a hidden `input.filter-value-key` takes the name and the key. `filterValueInput(row)` is what the row numbering code renames. Choosing a suggestion sets both. `in`/`notin` rows and relationships without search stay a plain key input.
- Typed text that was not chosen from the suggestions: on submit, every row whose visible text differs from the text of its current key is looked up with one autocomplete request; an exact label match (case-insensitive) or key match is used, otherwise the row shows "No blog_tag matches “zzz”. Choose one of the suggestions." (`role="alert"`, `aria-invalid`), focus moves to it, and nothing is submitted. Chosen over "keep the previous key" (silently ignores what you typed) and "submit the text as the key" (silently filters on garbage, `?_m2m.x=coding-agents` just returns zero rows). An emptied box submits an empty key, like an empty column filter.
- Switching the column select between a column and a relationship swaps the operator options (from `<template class="filter-op-options" data-kind="column|m2m">` in the form), keeping =/has, !=/does not have, in/has any of, not in/has none of, and clears the value when moving to, from or between relationships. Focus stays on the select. Switching op between exact/not and in/notin keeps the key. The + button clones the last row and resets it to a column row first.
- Remove works as for column rows: the delete button (not shown on the first row, as for column filters) or "- remove filter -", then Apply.
- Every filter control now has an `aria-label` ("Filter column", "Filter operator", "Filter value", and "Filter value: search blog_tag" when upgraded), column rows included.
- `autocomplete.js` now loads on table pages that have a searchable relationship, for every visitor, not just editors.
- Narrow layout: the autocomplete wrapper takes the value input's grid slot (second line, beside the row buttons). Checked in WebKit with the iPhone 13 profile and a 390×420 viewport: the list opens above the input, inside the visible area.
- Known gaps: the select label is truncated in the narrow layout ("blog_tag (via blog"); the full text shows when it is opened. `in`/`notin` rows show keys, not labels. The `_sort` select is still submitted by the form, so applying filters adds `?_sort=id` as before.

## Deleting rows: the dialog warns, can delete the links, and can clear references

Datasette does not set `PRAGMA foreign_keys = ON` (unchanged, a separate decision), so deleting a row used to leave its junction rows behind, extra column values included, and a reused id inherited them. Movie 2 in the demo left 20.

### Lookup

The dialog fetches `GET /db/table/PK.json?_extra=m2m,foreign_key_tables,foreign_key_details&_m2m_size=0` when it opens.

- `m2m` with `_m2m_size=0`: each displayed relationship's `total` / `total_capped` (distinct related rows, capped at 10,000), `can_remove`, `extra_columns`, `junction`, `near_column`, `label`.
- `foreign_key_tables` (released row extra, `RowView.foreign_key_tables`, also behind the row page's "Referenced by" section): each count is `(select count(*) from (select 1 from T where col = :id limit 10001))`, so at most 10,001 rows are read per table, capped at `FOREIGN_KEY_TABLES_COUNT_CAP` (10,000, in `views/row.py`) with `count_capped`, under `facet_time_limit_ms` (capped at `sql_time_limit_ms`). A timeout gives every item `count: null`; the row page then lists the table as a link with no number. Only tables the actor can view are included (`RowView.incoming_foreign_keys`).
- `foreign_key_details` (new, public, row scope, not `expensive`: schema and permission checks only, no queries against the tables): one item per `RowView.incoming_foreign_keys` foreign key, the same list and order as `foreign_key_tables`, with the foreign key fields and no `count`/`count_capped`/`link`. Items carry `reference` (`"reviews.user_id"`, the `clear_references` name), `on_delete` (from `PRAGMA foreign_key_list`, `"NO ACTION"` when none is declared), `can_clear` and `cannot_clear_reason` (`"part of primary key"`, checked first, `"not nullable"`, `"immutable"`, `"permission"` = no `update-row` on the referencing table; null when clearable). `reference_clear_details()` in `views/table_extras.py`, using `get_incoming_foreign_key_details()` in `utils/__init__.py` (one `foreign_key_list` + `table_info` per referencing table), plus the junction keys from `reference_junction_details()`.
- In the browser, `rowDeleteForeignKeys()` joins each `foreign_key_details` item with the `foreign_key_tables` item for the same `(other_table, other_column)` (its `count`, `count_capped`, `link`; `count: null` if there is none or it was not counted). In `rowDeleteReferencesFromJson`, a joined item whose `(other_table, other_column)` is a displayed relationship's `(junction, near_column)` gives that relationship its junction row count (what deleting deletes), its `reference`/`can_clear`/`on_delete`, and is not listed again; the rest with a non-zero count are split into `clearable` (a checkbox each) and `warnings` (can't be cleared).

### Dialog

`ensureRowDeleteDialog` / `loadRowDeleteReferences` / `renderRowDeleteReferences` in `edit-tools.js`, CSS after `.row-delete-dialog .modal-btn-danger` in `app.css`.

- A collapsed native `<details class="row-delete-linked">` whose `<summary>` is one light blue line, "Linked to 19 rows via 6 tables" (`rowDeleteLinkedSummaryText()`: the sum of the related-row totals of the listed relationships, "10,000+ rows" if any total is capped, just "rows ... (some could not be counted)" if any was not counted; "tables" counts distinct junction tables; "1 row", "1 table"). Collapsed by default; opens to one light blue line per relationship with links: `9 people rows via movie_actors, including role`, `1 movies row via related_movies`, `10,000+ people rows via movie_actors`, `2 users rows via reviews (3 reviews rows), including stars and body` (the junction row count only when it differs from the related-row count), `people rows via movie_actors (could not be counted)` for a timed-out relationship. Wording rule everywhere in the dialog: `<count> <table> row` / `<count> <table> rows`, only row/rows pluralised, the table name never inflected (`rowDeleteRowsText()`). The table is the related table (`table` in the m2m extra), not the config label, so `reviewers` no longer appears. When both directions of a self-referential junction are listed the far column is added: `2 people rows via follows (followed_id)`. The editor's non-unique-pair tooltip and removal message follow the same rule (`2 reviews rows:`, `deleting 2 reviews rows: ...`).
- Wording rule for dangling references, everywhere in the dialog: "this deleted row's old ID" (`ROW_DELETE_OLD_ID`), replacing "a row that no longer exists", since the point is that the ID can be reused.
- Relationships without `can_remove`: a separate muted-red list "You cannot delete these links, so they will be left behind, pointing at this deleted row's old ID:" (or "These links will be left behind, pointing at this deleted row's old ID, because you cannot delete them:" when nothing else is removable). No clear option for these.
- Warnings (references that can't be cleared), muted red left border, column in `<code>`, always named: `<a href="/m2m/screenings?movie_id=40">4 screenings rows</a> reference this row through movie_id, which can't be blank, and will be left pointing at this deleted row's old ID.` Reasons: not nullable → "which can't be blank,"; part of primary key → "which is part of their primary key," ("its" for one row); permission → "which you don't have permission to change,"; immutable or unknown → no reason clause. One row: "1 screenings row references this row through ...". A null count: "screenings rows may reference this row through movie_id, which can't be blank, and would be left pointing at this deleted row's old ID. They could not be counted." (`rowDeleteWarningFragment()`).
- Options area, in order: (0) one muted sentence (`#row-delete-options-intro`, `rowDeleteOptionsIntroText()`) saying once what leaving a checkbox unticked does: "Anything left unticked stays behind, pointing at this deleted row's old ID." with two or more checkboxes; "If the box below is left unticked, those rows keep pointing at this deleted row's old ID." ("that row keeps" for one row) with exactly one checkbox; omitted when there are no checkboxes (radio groups only, since their last choice already says it, or no options). Every checkbox's `aria-describedby` is the intro plus its own note. (1) links checkbox for plain junctions and junctions with extra columns; (2) a radio group per removable relationship through a repeatable junction table (`reviews` on movies); (3) a clear checkbox per clearable ordinary reference. All in `.row-delete-options`.
- (1) Links checkbox (only when something removable through a plain junction or one with extra columns has links), checked by default: `Also delete 20 linked rows` / `1 linked row` / `all linked rows` (any capped or uncounted count). The sum uses the junction row counts from `foreign_key_tables`, falling back to the m2m totals. Note under it: "9 movie_actors rows, 4 movie_crew rows, 1 movie_directors row, 1 movie_genres row and 5 movie_tags rows." (per junction, `rowDeleteJunctionCounts()`; "All its X rows" for a count not known exactly). The "Left unticked, ..." sentence moved to the intro.
- (2) Radio group (`appendRowDeleteDataGroup()`, a `<fieldset>` whose `<legend>` names it, `.row-delete-data-option`), replacing the old unticked "Also delete 3 reviews rows" checkbox: legend "**3 reviews rows** (each has its own stars and body)" ("**1 reviews row** (it has its own ...)", "(each holds data of its own)" with no extra columns, "**All its reviews rows** (...)" for a capped/uncounted count); options "Keep them, and clear their `movie_id`" / "Delete them" / "Leave them pointing at this deleted row's old ID" ("it"/"its" for one row). The clear option only when the junction's near column `can_clear`. Default: `on_delete` CASCADE → Delete them; else clearable → Keep and clear; else Leave. No note (the legend is the static description).
- (3) Clear checkbox (`appendRowDeleteClearOption()`), ticked by default, one per (table, column): "Clear `user_id` in 4 reviews rows" / "in 1 reviews row" / "in all reviews rows that reference it" (capped or uncounted); note (`#row-delete-clear-note-N`) "The rows are kept, but will no longer say which users row they belonged to." (one row: "The row is kept, but will no longer say which users row it belonged to."). `users` is the row's own table (`table` in the row JSON). Unconfigured relationships through repeatable junction tables, such as reviews on users, fall in here: their `foreign_key_details` entry is an ordinary reference.
- Decision: clearable references are no longer listed in the body (only as the checkbox), so the link to those rows is gone for them; non-clearable warnings keep their link. If only clearable references exist, the references box is hidden.
- Decision: the notes are static (`rowDeleteLinksNoteText()`, the clear notes, the radio legend): their text never changes when a control is toggled, because a note that changed read as if it described what would happen if you ticked the box. The live outcome is on the Delete button instead (`updateRowDeleteConfirmLabel()`, `rowDeleteTickedCounts()`): "Delete row" + " and 17 linked rows" (links checkbox + radio "Delete them"; "1 linked row"; "all linked rows" when any ticked count is not known exactly) + ", clear 4 references" (clear checkboxes + radio "Keep and clear"; "1 reference"; "all references"). So "Delete row", "Delete row and 17 linked rows", "Delete row, clear 4 references", "Delete row and 17 linked rows, clear 4 references". A "reference" is one cleared column value, i.e. one row per column. While the lookup is loading or after it failed the button is plain "Delete". "Deleting..." while the request runs. The footer wraps, and under 640px both buttons grow, so the longest label ("Delete row and 17 linked rows, clear 6 references" on movie 40) wraps onto two lines inside the full-width button at 390px.
- Loading: "Checking what links to this row…" (muted). Failure (HTTP error, network error, or 15 s timeout via `AbortController`): "Links and references to this row could not be checked. Deleting it may leave rows in other tables pointing at this deleted row's old ID." Delete stays enabled throughout.
- Decision: pressing Delete before the lookup has finished (or after it failed) sends no body (neither `delete_m2m` nor `clear_references`), i.e. the previous behaviour, since the user has not seen what would go.
- Body sent: `{"delete_m2m": [...], "clear_references": [...]}`, each key only when non-empty, no body when both are empty (`rowDeleteBodyToSend()`).
- Layout: one scrolling region. `.row-delete-options` is inside `.row-delete-body`, which holds the label, the linked summary, the warnings, "This can't be undone." and all the options, and is the only element that scrolls (`flex: 1 1 auto`, min 5rem, `overscroll-behavior: contain`, CSS scroll shadows at an edge with more to scroll to; the white covers are opaque over the shadow so no line shows when there is nothing more). The header stays above it and the footer below it. Under 640px the dialog may be `calc(100dvh - 24px)` tall (was 85vh). Movie 40 on the live demo, list collapsed: fits a 390x844 phone with nothing below the fold (body 621px of content in 621px); fits 1280x900 desktop without scrolling. Expanded, the body scrolls and the reviews group and trailers checkbox are below the fold, reached by scrolling the one column. The error (`.row-delete-error`, at the end of the options) is scrolled into view when shown. Previously the list and the options scrolled separately (options capped at 45vh) and on a phone the default-ticked trailers checkbox was out of sight.
- Nothing pointing at the row: the references box is hidden, the dialog is as before.
- Accessibility: the references box is inside `#row-delete-message` (the dialog's `aria-describedby`) and is `aria-live="polite"`, so the result is announced after the dialog opens. Focus stays on Delete. Each checkbox has a label and `aria-describedby` on its note; each radio group is a fieldset named by its legend; the notes are not live regions. When any option changes the Delete button's label (one `change` listener on `.row-delete-options`), a visually hidden `aria-live="polite"` span in the footer (`.row-delete-outcome`) repeats it ("Delete row and 7 linked rows."). The linked list is a native `<details>`/`<summary>`, so it is a button with its expanded state for assistive technology and opens with Enter or Space. Warnings and the "You cannot delete these links" list are never collapsed.
- Stale lookups (dialog reopened for another row) are ignored by a counter.
- After deleting on the table page the status reads "Deleted row 2 and 20 links, cleared 1 reference."; the row page flash message reads "Deleted row 2 (The Velvet Garden) and 20 links, cleared 1 reference" (", cleared N references" only when something was cleared; "Deleted row 1 (user1), cleared 4 references" without links). Navigation unchanged.

### API

`POST /db/table/PK/-/delete` with an optional JSON body (`RowDeleteView`, `_optional_json_body`, `_m2m_to_delete` in `views/row.py`):

```json
{"delete_m2m": ["movie_actors", "movie_crew"]}
```

- No body, an empty body, a form body or `{}`: exactly the previous behaviour and `{"ok": true}` response. Any other key: 400 `Invalid keys: x`. Invalid JSON 400, non-object 400.
- `delete_m2m`: only a list of strings is accepted, else 400 `delete_m2m must be a list of relationship names` (booleans and null included); `[]` means nothing and still returns `m2m_deleted: {}`. Names are resolved with `find_editable_relation()`, as the link API does: displayed relationships first, then any name `?_m2m.` resolves, so a relationship hidden by `m2m` configuration (`false`, or a list leaving it out) can still be named when its links are editable by default and the actor has `delete-row` (decision: display config must not decide what can be cleaned up). Repeatable junction table, unconfigured (`reviews` in the loose schema): 400 `Cannot delete links through reviews...`. Unknown: 400 `Not a many-to-many relationship of movies: nope. Use one of: <editable detected + configured names>`. Without `can_remove`: 403 `Permission denied: need delete-row on movie_genres`, nothing deleted. Immutable: 403. There is no `true` form: every relationship to delete is named.
- A name whose relationship goes through an unconfigured repeatable junction table: 400 `Cannot delete links through reviews: it is a repeatable junction table, ...`.
- Self-referential: each direction is its own relationship; naming both deletes rows where either column is this row.
- One `select <junction pks> ... order by pks` then `delete from J where near = :near` per relationship (`delete_rows_returning_pks()`), no per-row loop, before the row delete, inside the same `execute_write_fn` (one transaction). A failing row delete (tested with a `raise(abort)` trigger) rolls the links back. Movie 44's 11,000 links: one statement.
- Response: `{"ok": true, "m2m_deleted": {"movie_actors": 9, ...}}`, plus `"redirect"` with `?_redirect_to_table=1`. Counts are junction rows (cursor rowcount), so a non-unique junction (reviews) counts reviews, not reviewers.
- Events: one `DeleteRowEvent(table=junction, pks=<junction row's own primary key>)` per junction row deleted, as the m2m write API does for removals, then the row's own `DeleteRowEvent` last (issue 3141 tracks the per-row volume).

`clear_references` (`_references_to_clear()`):

```json
{"clear_references": ["reviews.user_id", "trailers.movie_id"]}
```

- A list of `table.column` names (matched exactly against the `reference` names, so dots in table names are fine) (`[]` means nothing; booleans are 400, there is no `true` form). The candidates are the same as `foreign_key_details`'s: single-column foreign keys to this table, from tables the actor can view.
- Validation before anything is written, in order: not a list of strings → 400 `clear_references must be a list of table.column names`; immutable → 403 `Database is immutable`; unknown → 400 `Not a foreign key that references users: x.y. Use one of: ...`; also deleted by `delete_m2m` → 400 `Cannot both delete and clear reviews.film_id: delete_m2m deletes reviews`; NOT NULL → 400 `Cannot clear badges.user_id: it is NOT NULL`; pk → 400 `Cannot clear memberships.user_id: it is part of the primary key of memberships` (several joined with "; "); no `update-row` → 403 `Permission denied: need update-row on posts`. Nothing is changed or deleted in any of these.
- In the same `execute_write_fn` as the link deletes and the row delete, after the links: per reference, `select <pks> from T where col = :value` (for the events), then one `update T set col = null where col = :value`; count = rowcount. Not capped (the 10,000 cap is only on `foreign_key_tables` counts). The value is the row's value of the referenced column (`PRAGMA foreign_key_list`'s `to`, or the pk when the FK names no column), not blindly the pk.
- Response: `"references_cleared": {"reviews.user_id": 4}`. No key → response and behaviour unchanged.
- `ON DELETE` actions are reported (`on_delete` in `foreign_key_details`) and used by the dialog for the radio default, but never emulated by the API.
- Events: one `UpdateRowEvent(table=T, pks=[row pks])` per changed row, after the link `DeleteRowEvent`s and before the row's own `DeleteRowEvent`. Decision: per row, not capped, so clearing 11,000 references fires 11,000 events (and selects 11,000 pks first); there is no bulk update event. Flagged in gaps.

### Tests

- `tests/test_m2m.py`: `test_row_delete_*` (default unchanged, empty body, empty list, list, every relationship, hidden by configuration, one direction, permission denied, errors, invalid JSON, transaction, events + redirect + flash message, extra columns, non-unique configured relationship, 3,001 links, immutable) and `test_foreign_key_details_extra*` / `test_foreign_key_tables_*` (details, counts, cap, timeout). Clearing, on a `refs_ds` fixture (users referenced by `posts.author_id` + `posts.editor_id`, `badges` NOT NULL, `memberships` pk, `notes` ON DELETE SET NULL): `test_foreign_key_details_extra_says_what_can_be_cleared`, `..._permission_to_clear`, `test_row_delete_clear_references_*` (list incl. two columns of one table, every clearable, empty list + no key, errors incl. NOT NULL / pk / unknown / booleans with nothing deleted, permission 403, transaction rollback, past the count cap, events + flash, immutable), `test_row_delete_cannot_both_delete_and_clear`, `test_row_delete_clear_instead_of_delete` (extra_ds reviews).
- `tests/test_playwright.py` (chromium + webkit): `test_row_delete_dialog_lists_links_and_deletes_them` (links, both warning reasons, radio default, clear checkbox, request body, status), `test_row_delete_dialog_rows_with_their_own_data` (each radio outcome and the button label, static notes, delete them), `test_row_delete_dialog_unchecked_leaves_links`, `test_row_delete_dialog_row_page_deletes_links`, `test_row_delete_dialog_options_stay_in_view_on_a_phone`, `test_row_delete_dialog_counts_a_self_link_once`, `test_m2m_repeatable_junction_relationship_has_no_link_field` (users: clear checkbox), `test_row_delete_dialog_with_nothing_pointing_at_the_row`, `test_row_delete_dialog_lookup_failure_still_deletes`. The `m2m_server` fixture has `trailers` (nullable, clearable), `screenings` (NOT NULL) and `posters` (nullable, `update-row: false` in config).
- Demo: `trailers.movie_id` (nullable), `screenings.movie_id` (NOT NULL) and `audit_log.user_id` (nullable, `update-row: false` in datasette.yaml) in `build_demo.py`. Movie 40: links checkbox, reviews radio, trailers clear checkbox, screenings warning. Movie 2: links + 1 trailer. User 1: reviews clear checkbox + audit_log permission warning. Movie 12: trailers + screenings.
- Screenshots: `demos/m2m/screenshots/delete-*.png` (`delete-movies-2-*`, `delete-movies-40-*`, `delete-users-1-*` retaken for clearing; the others predate it and use the old wording).
- Screenshots retaken for the one-column layout (dialog opened only, `/-/delete` blocked): `delete-movies-40-desktop.png`, `-phone.png` (as opened), `-expanded-phone.png` (list open), `-scrolled-phone.png` (body scrolled to the end; identical to `-phone.png` since it fits), `delete-movies-2-*`, `delete-not-clearable-*` (movie 12), and `delete-users-2-*`, which replaces `delete-users-1-*`: user 1 has since been deleted from the live demo (its reviews have a null `user_id`), so user 2 (8 reviews, 1 audit_log row) shows the same case. `delete-movies-40-both-phone.png` (old two-area layout) removed.

### Gaps

- Counts in the lines are related rows; the checkbox count is junction rows. They differ only for junctions that link a pair more than once, where the line says "(3 rows)".
- Self-links: a junction row that links a row to itself (`follows (5, 5)`) is in `foreign_key_tables` and `foreign_key_details` for both directions. When a junction has links in two listed directions the dialog makes one more request, `/db/J.json?near_a=PK&near_b=PK&_size=0&_extra=count` (built from the two `foreign_key_tables` links, `rowDeleteSelfLinkCounts()`), and subtracts it, so the checkbox total and the per-junction note count it once. If that request fails the count is unknown ("Also delete all linked rows"). The per-relationship lines still count it in each direction, which is right for them.
- Tables the actor cannot view are not mentioned, so the warning list can be incomplete for a restricted actor.
- `foreign_key_tables` and `foreign_key_details` only work for single-column primary keys, and the counts compare the referencing column with the primary key value, even when the foreign key references another column.
- Deleting links does not refresh other rows on the table page whose m2m cells showed the deleted row (self-referential relationships).
- Clearing fires one `update-row` event per changed row, uncapped; a bulk event type would be better for large counts. Clearing does not refresh other rows on the table page that showed the cleared value (self-referencing tables).
- `foreign_key_tables` counts compare with the pk value, while clearing uses the referenced column's value, so for a foreign key to a non-pk column the dialog's count can differ from what is cleared.
- The dialog's counts are a snapshot: rows added between opening the dialog and pressing Delete are cleared too (the API clears whatever matches at delete time).

## Creating and removing relationships

Code: `datasette/m2m_schema.py` (body parsing, name suggestion, `create_m2m_in_conn()` which runs on the write connection and raises `M2MSchemaError` before writing anything), `datasette/views/m2m_schema.py` (`M2MRelationshipsView`, plus `relationship_metadata()`, `check_m2m_create_permissions()`, `check_m2m_drop()` and the event helpers shared with `TableCreateView` and `TableAlterView`), `detected_m2m_relations_for_table()` and `m2m_relation_metadata()` split out of `datasette/m2m.py`. JS: "Many-to-many relationships in the create table and alter table dialogs" in `edit-tools.js`; CSS `.m2m-schema-*` at the end of `app.css`. Tests: `tests/test_m2m_schema.py`, `test_m2m_alter_dialog_*` and `test_m2m_create_table_dialog_with_relationships` in `tests/test_playwright.py` (own `m2m_schema_server` fixture). Screenshots: `demos/m2m/screenshots/relationships-*.png`.

### API

- `GET /<db>/<table>/-/m2m`: needs `view-table`. `junctions` (one entry per junction table: `links` capped at 10,000 with `facet_time_limit_ms`, `junction_kind`, `extra_columns`, `displayed`, `can_remove`, and `relationships`, each in the `m2m` extra shape plus `displayed`), `m2m_config` (`"list"`, `"off"`, null) and `can_create`. Lists the heuristic's relationships (ignoring config) plus configured ones.
- `POST /<db>/<table>/-/alter` takes `{"op": "add_m2m", "args": {"other_table": "tags", "name": "movies_tags"}}` (or `{"new_table": {"table": "awards", "label_column": "name"}}`, `name` optional; the same shape as the create table API's `m2m` items) and `{"op": "drop_m2m", "args": {"junction": "movie_actors"}}` alongside column operations, all in one transaction. Order inside the write, whatever the list order: drops, then the column operations and `rename_table`, then adds against the final table name and primary key (the table itself can be `other_table` by old or new name). Everything is checked before the write (`_check_m2m_operations()`: `parse_m2m_create_body`, `check_m2m_create_permissions`, `check_m2m_drop`); errors are prefixed `operations.N:`; a failing add rolls back drops, column changes and created tables. Permissions decision: a request with only m2m operations does not need `alter-table` (`view-table` on the table, plus `create-table` / `view-table` on the other table for adds, an invisible other table being 404 `Table not found: tags`; `drop-table` on the junction for drops, which must be a plain junction table or a junction table with extra columns of this table); any other operation adds the `alter-table` requirement. Response adds `created_tables`, `dropped_tables`, `m2m`, `m2m_config`, `m2m_dropped`. Events: `drop-table`, `alter-table` (if the table's schema changed), `create-table` (a `new_table` before its junction); drops also flash "Removed the relationship through X: dropped the table and its N rows". Max 20 adds per request.
- Side fix: the `RenameTableEvent` write_wrapper matched tables by root page, so a write that dropped a junction and then rebuilt the table (transform) or created another table could report a rename. A rename now also needs the old name gone and the new name new.
- `POST /<db>/-/create` takes `m2m: [ {…same items…} ]` (max 20), created after the table in the same write; any failure rolls back the table too and is reported as `m2m.N: …`. Refused if the table already exists. An item can name the new table as `other_table`.
- Paths: the `/-/` after `m2m` keeps them apart from relationship names, and the row-level `/<db>/<table>/<pks>/-/m2m/<name>` route needs six segments, so it cannot match.

### Schema decisions

- Junction name: sorted table names joined by `_` (sqlite-utils `.m2m()`), `_2`, `_3`… until free against the names the actor can see (`visible_names`), case-insensitively; if that name is taken by something hidden, 400 `that name is not available`, see the R11 decision below. A given name that exists is 400 `Cannot create junction table X: a table named X already exists`.
- Columns `<table>_id`, declared type copied from the referenced primary key (text pks give `TEXT`), `NOT NULL`, compound primary key, plus `idx_<junction>_<far>` on the second column. Decision: `NOT NULL` added to the brief's SQL because SQLite allows nulls in a compound primary key (#2807), matching what the create table API does for compound pks and the demo's own junctions.
- Self-referential: `movies_movies (movies_id, related_movies_id)`.
- Compound or missing (rowid) primary key, views, virtual/shadow tables: refused with a message naming the problem.
- New other table: `CREATE TABLE t ([id] INTEGER PRIMARY KEY, label TEXT)`; label `id` refused. With two columns Datasette picks the label column automatically.
- Caching: everything goes through `_cached_schema_lookup`, keyed on `PRAGMA schema_version`, which is re-read after any write, so the new relationship shows on the next request (tested: `test_new_relationship_shows_up_immediately`, and the Playwright tests check the column after the reload).

### Explicit `m2m` config lists

Decision: Datasette does not edit configuration. A table whose config has an `m2m` list (or `m2m: false`) does not show a new relationship. The create response says `displayed: false` and `m2m_config: "list"`; the alter dialog's section has a note under the list ("The m2m configuration for movies lists the relationships its pages show, so … are not shown until they are added to it"), each such junction says "Not shown on this table's pages.", and a staged new relationship (and its line in the review step) says "Not shown on this table's pages, because its m2m configuration lists the relationships to show: add X to that list to show it." In the demo `movies` has a list; `people`, `awards` and `studios` do not, so people ↔ awards shows immediately.

### UI

- Alter dialog: section between the columns and "Rename table", loaded from `alterTable.m2mPath` when the dialog opens. Decision (changed): relationship changes are staged like column edits, not applied immediately. "Add relationship…" opens the same inline form as the create dialog (Cancel / "Add relationship", Enter adds, Escape closes the form); the entry is listed with a "New" badge and "Undo". "Remove" marks an entry "Will be removed" with "Undo". Both are part of the dialog signature, so they enable "Review changes" and count as unsaved changes. Staged junction names are re-planned against the current (possibly renamed) table name and avoid each other (`m2mSchemaPlan()`, shared with the create dialog). "Review changes" lists column changes then "Create table `awards` with columns id, award.", "Create junction table `awards_people` linking people to awards." (plus the not-shown note for config lists) and "Drop junction table `movie_actors`, deleting 21,466 rows and its role data." with an unticked "Confirm: delete movie_actors and its 21,466 rows" checkbox (variants: "deleting 1 row" / "deleting all its rows" when the count is unknown, with checkbox "Confirm: delete movie_actors and its 1 row" / "...and all its rows"; no rows: "Drop junction table `x`, which has no rows." with checkbox "Confirm: delete x"; "Could not count its rows: ..." on error; the loading text is "Counting the rows in x…"); the exact count comes from the drop table API without `confirm` (`<junction_url>/-/drop`, `junction_url` from the `/-/m2m` data, which also gives the extra column names), fetched when the review step opens; "Apply changes" is disabled until every such box is ticked. One `/-/alter` request applies everything, then the page reloads (as for column changes). Cancel discards everything. A relationship chosen in the open form but not added is added when "Review changes" is pressed (as in the create dialog).
- Shared JS: `createM2MSchemaForm`, `createM2MSchemaItem` (list entries), `ensureM2MSchemaInlineForm` / `show…` / `hide…` / `stageM2MSchemaInlineForm`, `m2mSchemaPlan`, `m2mSchemaTakenNames`, `m2mSchemaDuplicateNameError`, `m2mSchemaNotShownNote`. The create dialog keeps "Don't create" (no "New" badge: everything there is new).
- Create dialog: same section (manual mode only, hidden for "Create table from data"), with an inline form; staged relationships are listed with "Don't create", junction names follow the table name unless edited, and are sent as `m2m` in the create request. A chosen-but-not-added relationship is added when Create table is pressed. Requires exactly one primary key column.
- Checked at 1280×900 and 390×844 (chromium); nothing clipped, no horizontal scroll, Apply reachable. Long footers wrap button labels at phone width. Screenshots `relationships-{alter-section,new-table,add,remove,review}-{desktop,phone}.png` (taken on the demo without applying anything).

### Gaps

- Link counts are junction rows, capped at 10,000; the review step shows the exact count.
- Removed junction names stay "taken" for new relationships in the same dialog session, although the API drops first and would allow reuse.
- Column custom types (`/-/set-column-type`) are still separate requests after the alter request, as before.
- sqlite-utils `transform(not_null={"col": False})` on a nullable column makes it NOT NULL (seen while writing tests); not addressed here.
- The table picker lists only tables with a single-column primary key, so a compound-pk table is never offered (the hint says so); the API error covers direct calls.
- A relationship created for a table whose other side has an explicit `m2m` list is not shown there either; only this table's side is reported.
- No way to remove a repeatable junction table from this UI (by design: drop the table itself).

## Extra column values in pills

Pills on the table page (and mobile cards) and in the row page "Related rows" section show junction extra column values after the label: `The Electric Carnival · Editor`, `Title · Editor · Editing`, still one `a.m2m-item` link to the related row.

### Rule (`pill_columns_for()` in `m2m.py`)

- Default (no `pill_columns` key): see "Every junction with data gets a right half" below.
- Config: `{name: movie_crew, pill_columns: [job]}` in the table's `m2m` list. `false` or `[]` → none. Any extra columns with non-blob affinity, max 3 (`M2M_MAX_PILL_COLUMNS`), duplicates dropped. Plain string entries and auto-detected relationships use the default.
- Invalid config (not a list/false, more than 3, unknown column, blob column): decision, the page still renders, that relationship shows no values, and the message (`Unknown column in pill_columns for movie_crew on movies: jobb. Its extra columns are: job, department, credited`) is `pill_columns_error` in the metadata and is appended to the table page column header's `title`. Not a startup error because it depends on the schema, which the alter dialog can change at runtime, and raising would break every m2m page and the write APIs.

### Rendering (`m2m_html.py`)

`<a class="m2m-item m2m-item-has-extra" href data-value title="Ann · job: Editor, Producer · department: Editing"><span class="m2m-item-label">Ann</span><span class="m2m-item-extra"><span class="m2m-item-sep">·</span><span class="m2m-item-extra-value">Editor, Producer</span>...</span></a>`. Null, non-scalar or blank values are skipped with their separator; a column with no values is skipped; pills without values keep the old exact HTML (no title). Non-unique pairs: one pill, each column's distinct values joined with ", " (from the up to 10 junction rows the prefetch returns). Everything is escaped via `Markup.format`.

CSS (end of the m2m block in `app.css`): `inline-flex` pill up to `min(24rem, 100%)`, label max 16rem, extras `flex-shrink: 1000` (cut first, min 2.2em so "· …" stays), each value max 10rem with ellipsis. Extra colour `#526d8f` on `#eef5fd` = 4.85:1 (AA); set on the span, so visited pills are the same. `forced-colors` inherits.

### JSON

- `pill_columns` and `pill_columns_error` added to relationship metadata (`m2m` extra, `datasette-m2m-columns`, `/-/m2m`).
- The `m2m` extra is unchanged: it already returned `through` with every extra column on table and row pages (since "Extra columns step 1"), so it was not shrunk to pill columns.

### Cost

No query change: the values come from the `through` subquery that the prefetch already ran (one query per relationship per page). Timings in the report / commit.

### Gaps

- An untyped column holding a blob value shows `<Binary: N bytes>` (the prefetch's JSON placeholder).
- The editor's chip text formatting (`stars: 4` for numbers) differs from pills, which show bare values with column names only in the title.

## Atomic saves

The row edit and insert dialogs save the row and every relationship's changes with one request, in one transaction.

### API

- `POST /db/table/PKS/-/update` and `POST /db/table/-/insert` take `m2m: {name: {"add", "update", "remove"}}`, the body of the link API per relationship. Docs: `RowUpdateView_m2m` and `TableInsertView_m2m` in `json_api.rst`.
- Code: `datasette/views/m2m_write.py` was split into `find_editable_relation()`, `M2MWritePlan.prepare()` (every pre-write check, raising `M2MWriteError(errors, status)`), `M2MWritePlan.write(conn, near_value)` (inside a transaction the caller owns), `.events()` and `.response()`. `M2MWriteView` uses them unchanged in behaviour. The update and insert views use `prepare_row_m2m()` (all relationships, every error collected, prefixed `m2m.<name>: `, 403 if any is a permission error, a 404 for an unknown name becomes 400), `write_row_m2m()` inside their own write function after the row change, and `row_m2m_events_and_response()` after commit.
- Decision: update may be omitted (or `{}`) when `m2m` is given; without `m2m` it is still required. A links-only request needs `view-table` on the table plus the junction permissions, not `update-row` (same as the link API): `RowUpdateView` reads the body only after `update-row` is denied, and retries with `view-table` if it is links-only. A links-only request fires no `update-row` event for the table. `m2m` with column changes needs `update-row` and `view-table`.
- Decision: insert accepts `m2m` only for exactly one row (`row` or a one-item `rows`); several rows, `ignore`, `replace` and upsert are 400. `alter: true` is allowed with both (the added column is rolled back if a link fails). The inserted row is read back inside the write to get the linking value even without `return`.
- Refused: changing the column a relationship links with (normally the pk) in the same request as its links.
- Cap: at most 1,000 add/update/remove items in all across the `m2m` key (`M2M_MAX_WRITE_ITEMS`, the same limit as the link API's three lists together). The dialog refuses to send more, with an error in the dialog, rather than splitting (which would break atomicity).
- Events after commit: the row's event (if columns changed / inserted), then each relationship's events in body order, in the link API's order.
- Response: the usual response plus `m2m: {name: <link API response>}`.

### Dialogs

- `saveRowEditDialog()` builds one payload. On failure nothing is reset: field values, chips, extra column edits and staged creates stay, the dialog error says "Could not save genres via movie_genres: ..." for errors about a relationship, and the same message goes under that relationship's field (`rowEditM2MRequestError()`). On success the edit dialog's editors are reset from `data.m2m` and the status line is as before. A links-only save on the row page drops `_message`, so no "Updated row" flash, as before.
- Removed: `saveM2MEditorChanges`, `saveRowEditM2MChanges`, `refreshRowEditRowQuietly`, `m2mRowWriteUrl`, the chunking.
- Tests: `tests/test_m2m_row_write.py`; `test_m2m_row_edit_dialog_saves_row_and_links` (one POST, its body), `test_m2m_row_edit_dialog_failure_saves_nothing` (a request altered with `page.route` to include a missing value: nothing written, everything still staged, then saved), `test_m2m_insert_dialog_sets_extra_columns` (one POST).

## Schema names the actor cannot see

- Suggested junction table names: neither `GET /-/m2m` nor the database page sends a list of names, since a list of every visible name does not scale to databases with thousands of tables. The dialogs show `a_b` at once, then look it up with `GET /<db>/<name>/-/schema.json` (`TableSchemaView`, the documented table schema endpoint; `createM2MSchemaNameLookup()` in `edit-tools-table.js`): 200 means taken, so they try `a_b_2`, `a_b_3`, ... for up to 5 rounds of lookups (`M2M_SCHEMA_LOOKUP_ROUNDS`); 404 means free; anything else (403 for a hidden table, a failed request) means not known, and the name is left for the server to accept or refuse when the changes are applied. Results are remembered while the dialog is open (a new lookup each time it opens). Lookups fire when the other table is chosen, when a relationship is staged, and 300 ms after the last keystroke in the new related table's name or the dialog's table name (`M2M_SCHEMA_LOOKUP_DELAY_MS`); each one replaces any unfinished earlier one (`state.m2mNamesToken`), so a late response only records its result and never overwrites the latest choice; nothing is looked up while the dialog is saving; a name the user typed is never replaced (`form.nameEdited`). Names of relationships staged in the same dialog, and of new tables they create, are still avoided locally. Client-side checks (junction name or new related table already exists) only use names the dialog knows: staged ones, ones a lookup found, and for a new related table the listed foreign key targets; any other clash is the server's error. Limits: the lookup is case-sensitive (SQLite names are not), and indexes and triggers are not looked up; both are caught by the server. The server's message for an index says `an index named X already exists` (`test_m2m_dialog_index_name_clash_reported_by_server`). Playwright: `test_m2m_dialog_lookup_*` hold or stub the lookups with `page.route`. `TableSchemaView` tilde-decodes the table name (a separate fix to main's endpoint, in its own commit), so names with `.`, `/` or spaces can be looked up. `DatabaseSchemaView` and `TableSchemaView` still use the raw database segment, so in a database whose name is tilde-encoded in URLs (such as `a.b`) every lookup is a 404 and the server is left to refuse a taken name.
- Write time: `visible_schema_names()` (`views/m2m_schema.py`) is used only by the create table `m2m` and alter `add_m2m` paths (`visible_schema_name_set()`), when relationships are being created: tables and views with `view-table`, and indexes and triggers whose `tbl_name` the actor can view. The permissions come from one `datasette.allowed_resources("view-table", actor, parent=db, limit=1000)` query and `.all()`, which pages through the rest 1,000 at a time; tables missing from the internal catalog, which can lag the schema by up to a second, get their own check. Checked with 2,500 tables, two hidden by config: 2,498 names including tables past the first 1,000, both hidden ones left out, 24 ms. On a 2,000-table database (2,996 schema names, 100 tables hidden by config): 8.8 ms for an actor with config-level restrictions, 30 ms for a token restricted to 200 tables.
- Decision: a name taken by something the actor cannot see gives 400 `Cannot create junction table X: that name is not available` (`Cannot create table X: ...` for `new_table`), instead of `a table named X already exists`. The create table `m2m` and alter `add_m2m` paths pass a `visible_names` set into `create_m2m_in_conn()`; tables created by the same request (the new table, a `new_table`, earlier junctions, the renamed table) count as visible. Decision (review R11): omitting `name` picks a name against the visible names only, and a clash with a hidden name is the same `that name is not available` 400 as a given name, for both paths. Before, it picked `movies_tags_2`, which told the actor that `movies_tags` exists. The dialogs always send the prefilled name (suggested with lookups that cannot see hidden tables), so a hidden clash shows that error in the review step; Back returns to the form with the relationship still staged, and the user undoes it and adds it again with another name (`test_m2m_alter_dialog_name_not_available`). Residual: the index name `idx_<junction>_<far>` still skips every existing name, so a hidden index with exactly that name would show as `_2` in the schema.
- Checked, not leaking: `/-/foreign-key-targets` (used by the Relationships table picker and the foreign key pickers) filters by `view-table`. `GET /-/m2m` junctions come from relationships that already need `view-table` on the junction and other table.
- Not changed (also on main): the database page's SQL editor autocomplete (`table_columns`) lists every table for actors with `execute-sql`, who can read `sqlite_master` anyway. `POST /db/-/create` without `m2m` treats an existing table, hidden or not, as main does. With `m2m`, an existing table the actor cannot view is now `Cannot create table X: that name is not available` rather than `m2m can only be used when creating a new table`.
- Tests: `test_table_schema_json_for_name_lookups`, `test_add_m2m_with_hidden_name`, `test_create_table_and_alter_with_hidden_name` (`hidden_ds` fixture in `tests/test_m2m_schema.py`).

## Links, truncation and split pills

### `links` (replaces `through` and `junction_rows` on items)

- Every item of the `m2m` extra and the write API responses has `links`: always a list, one entry per junction row for that related row, `{"path", "url", "through"?, "truncated_columns"?}`. `path` is `path_from_row_pks()` over the junction's primary key (rowid when it has none; `untyped_columns()` give `i:` typed encoding), `url` is `datasette.urls.row()`. `through` is omitted for junctions with no extra columns.
- Same single prefetch query: per shown item a correlated `json_group_array` over the junction rows for (near, far) selecting `json_array(key_values, through_object, cut_flags)`. Key values travel as `typeof` + value pairs (blobs as hex, reals via `printf('%!.17g')`) so the path is exact. Limit `M2M_LINKS_LIMIT + 1` (10 + 1): the extra row sets `"links_truncated": true` with no count query, plus `links_url` (the junction table filtered with `NEAR__exact=..&FAR__exact=..`), which the table and row pages show as a muted "+ more" link (`a.m2m-total.m2m-links-more`) after that item's pills. Only relationships with pill columns show one pill per link, so only they show it. `junction_rows` (the uncapped count) is gone.
- `total`, `truncated`, `?_m2m_size=` and "N total" count related rows, not links.
- No view-table on the junction: `resolve_m2m_relation()` already hides the whole relationship, so `path`/`url` are always present. The HTML renderer still renders a right half without a URL as plain text (unit-tested), in case.

### Truncation

- `_extra_value_sql()` cuts text longer than `M2M_VALUE_DISPLAY_LENGTH` (100 characters, `substr`/`length` count characters) in SQL; `_value_cut_sql()` gives a flag per column in the same row, turned into `"truncated_columns": ["body"]` on the link. Numbers, blobs (`<Binary: N bytes>`) and labels are not cut.
- `?_m2m_truncate=0` (`m2m_full_from_request()`) turns it off for the `m2m` extra, table and row scope, and for the table and row HTML pages (the row page used to ignore it). `0`, `false`, `off`, `no` and an empty value mean not full (`?_m2m_full=0` used to mean full). The editor's `rowJsonUrl()` sets it. Write API responses (link API and the `m2m` key of row update/insert) always use `full=True`, since the dialog keeps them after saving. `m2m_through` never truncated (it selects raw columns).
- Tests: `tests/test_m2m_links.py`; Playwright `test_m2m_edit_dialog_keeps_long_values` (edit the job of a link whose department is >100 characters, save, department unchanged).

### Split pills (`m2m_html.py`, `app.css`)

- Relationships with `pill_columns`: one `span.m2m-item.m2m-item-split` per link with values: `a.m2m-item-label` (related row, #eef5fd / #1e4f8f) and `a.m2m-item-extra` (junction row, #f8fbff / #4a6585, 5.8:1, 4.9:1 on the #dbe9fb hover; 1px #c5d9f2 divider). Values joined with ` · `, cut ones end with `…`. Right half `title` and `aria-label`: `reviews row: stars: 4, body: …`. Links with no values get one plain `a.m2m-item` per item (decision: at most one, so two value-less junction rows do not show two identical pills). List class `m2m-items m2m-items-split`; at <=576px those pills get 0.4rem vertical padding (each half 32px tall). Relationships without pill columns are unchanged.
- Each half highlights on hover/focus, focus ring inside the half (`outline-offset: -2px`, the pill clips overflow).
- Editor: `m2mItemFromEntry()` reads `links[i].through`; `junctionRowsMore` from `links_truncated` shows "10+ rows". Non-unique pairs still one chip, update still refused.
- Demo: `build_demo.py` adds a >100 character review on movie 40 (the live `m2m.db` was not changed; screenshots `split-pill-*` were taken from a copy with that row added).


## Review fixes

Fixes for R1 to R6 of the independent code review, plus the `?_through=` redirect.

- R1: a facet from the table's configuration (`facets: [{"m2m": ...}]`) whose relationship cannot be resolved for the actor, most often because they cannot view the junction table, is skipped in `M2MFacet.facet_results()`; the page renders without it and the junction's name appears nowhere (facet results, suggested facets, errors). Decision: any `BadRequest` from a configured facet is skipped, including a misconfiguration that root would also hit, since the page should not fail for visitors who did not ask for the facet. `?_facet_m2m=` in the query string keeps the 400, identical for a missing and a denied table; `?_m2m.` filters unchanged. Test: `test_m2m_configured_facet_through_junction_actor_cannot_view`.
- R6: `M2MFacet._config_name()` turns any facet config into the relationship name: the string form (`{"simple": ...}`, from configuration or `?_facet_m2m=`) or the object form `{"table": ..., "column": ...}` (configuration, or JSON in `?_facet_m2m=`); anything else is a `BadRequest` (skipped for configuration, per R1). `suggest()` and `facet_results()` both use it, and `suggest()` now skips a relationship already shown by comparing `(junction, far_column)`, so `post_tags.tag_id` also hides the `post_tags` suggestion. `SortedFacetResultsExtra` (the HTML page's ordering, `views/table_extras.py`) used the config value as a dict key and crashed on the object form too; it now uses the same name. The object form is documented in `docs/facets.rst`. Audit of the other facet classes in `facets.py`: their `suggest()` also reads `config["simple"]`, but that is unchanged from main and not introduced by this branch, so left alone. Test: `test_m2m_facet_config_forms` (six forms, JSON and HTML).
- R2: decision: succeed and return what the actor can see, not check `view-table` before writing. The existing create table API lets an actor with `create-table` but no `view-table` on the new table create it and returns its name, URL and schema without checking, so the relationship APIs match it. `relationship_metadata()` (shared by the create table API's `m2m` key and alter's `add_m2m`) skips a relationship that `resolve_m2m_relation()` will not resolve for the actor, so the responses are their usual `201`/`200` with `ok`, `created_tables` and `m2m: {}` (or without the hidden ones). Previously they committed, fired the events and then returned 400 `Invalid _m2m: ...`. Documented in the alter table API's relationships section in `json_api.rst`. Test: `test_create_relationship_actor_cannot_view_new_junction`.
- R3: reproduced in Chromium with Playwright: holding the `?_extra=m2m,foreign_key_tables,foreign_key_details` lookup with `page.route` and pressing Enter as the dialog opened sent `POST /m2m/movies/1/-/delete` with no body; movie 1 was deleted and its 4 junction rows (and the references the dialog would have cleared) were left. Fix: while `state.references === null` the Delete button is `aria-disabled="true"` (`setRowDeleteConfirmWaiting()`), not `disabled`, so it keeps focus and screen readers say it is unavailable; the click handler and the Enter handler do nothing (`rowDeleteWaitingForReferences()`). It is re-enabled when the lookup finishes or fails (failure: still plain "Delete", no body, after the warning is shown), and the footer's live region announces the button's label ("Delete row and 4 linked rows, clear 5 references." / "Delete.") so a screen reader user on the button knows it is ready. Focus is not moved. Cancel and Escape work throughout. Styled like the disabled button with a `progress` cursor. Note for tests: Playwright's `click()` waits for an aria-disabled button, so it already waited; `press("Enter")` did not, and `test_delete_row_flow_removes_row` now waits for the lookup. Test: `test_row_delete_dialog_cannot_confirm_before_lookup[succeeds|fails]` (fails on the old code: no `aria-disabled` and the early Enter deletes).
- R4: reproduced in Chromium with Playwright on movie 1's `movie_crew` (required `job`): add Person 5 (form opens, job blank), pick Person 6: Person 6 was put in `editor.added` but not rendered, Person 5's form stayed open with "Person 5: job is required."; after filling Person 5's job and Done, Person 6 appeared as a bare chip, and Save POSTed `"add": [{"value": 5, "through": {"job": "Grip"}}, 6]`, failing with `Cannot add 6 through movie_crew: column job must be set...`. Decision: picking is blocked until the open form is applied or cancelled (rather than opening a second form; the editor keeps "one form at a time"). `m2mEditorFinishOpenForm()` applies the open form before anything is staged in `m2mEditorAddRow()` and `m2mEditorAddCreate()`; if it fails nothing is staged, the form keeps focus on the invalid field and the message adds "Finish or cancel Person 5 before adding Person 6.", and the search box gets back the text that was typed (`editor.typedText`, since the autocomplete component replaces it with the chosen key). Save also checks every staged new link, not just the open form: `m2mEditorIncompleteAdd()` finds one never confirmed in its form, or missing a value for a required column, opens its form and stops the save with the usual "Fill in the missing values for ..." error. Test: `test_m2m_edit_dialog_cannot_stage_a_hidden_link` (the save-time check is exercised by staging an unconfirmed link through `rowEditDialogState`, since the UI can no longer produce one).
- R5: reproduced in Chromium with Playwright: on `?_m2m.movie_actors=7` ("Person 7"), choosing "Person 12", switching to "has any of" (input showed `12`) and back to "has" showed "Person 7" with the hidden key `12`, and Apply submitted `_m2m.movie_actors=12`. Fix: the label is remembered for one key only. The template renders `data-m2m-label-for="<key>"` next to `data-m2m-label`; `m2mFilterLabel(input, key)` returns the label only when it was recorded for that key, and `setM2MFilterLabel()` records the new pair when a suggestion is chosen or typed text is matched on submit. A key typed while the row is a plain input ("has any of") has no known label, so switching back shows the key itself. Test: `test_m2m_filter_form_label_follows_key`; `test_m2m_filter_form_rows` checks the new attribute.
- `?_through=` redirect: at the top of `table_view_traced()` (GET/HEAD, before the table is resolved, so before filters and for every format), `through_redirect_query_string()` in `datasette/m2m.py` replaces each `_through` pair in place with `m2m_key_for_through()`'s pair and returns a 302 to `datasette.urls.path(request_route_path(request)) + "?" + query`. Mapping: `{"table": J, "column": C, "value": V}` -> `_m2m.<tilde_encode(J)>.<tilde_encode(C)>=<V>`, plus `__exact` when the key would otherwise parse as a lookup (a column ending `__not`/`__in`/`__notin`); the result is checked by parsing it back with `parse_m2m_key()`. So `post.tags` becomes `_m2m.post~2Etags.tag_id`, `post tags/%` with column `tag.id` becomes `_m2m.post+tags~2F~25.tag~2Eid`, and column `tag__in` becomes `_m2m.post_tags.tag__in__exact`: every name can be expressed. Values: strings as given; numbers as written (`1`, `2.5`, `1.0` -> `1`); decision: `null`, booleans, lists, objects and non-finite numbers are 400, since `?_through=` compared them as SQL values and `?_m2m.` has no way to say them. 400 messages: `Invalid ?_through=<raw>: <reason>. ?_through= has been replaced by ?_m2m.<table>.<column>=<value>` (reasons: not valid JSON / not a JSON object / needs table, column and value keys / table|column must be a string / value must be a string or a number). Purely syntactic: no schema or permission lookup, so a missing table, a denied junction and a missing junction all redirect, and the `?_m2m.` filter then gives its usual errors (denied looks like missing). The hook-level 400 in `filters.py` stays, with the new wording, because `/-/count` and `/-/fragment` run the same filters without the redirect and would otherwise ignore `?_through=`. Tests: `test_through_redirects_to_m2m` (HTML, `.json`, `.csv`), `test_through_redirect_values_and_repeats`, `test_through_redirect_errors`, `test_through_redirect_awkward_names`, `test_through_redirect_reveals_nothing`, `test_through_still_refused_where_it_is_not_redirected`, `test_through_redirect_base_url`.

## Names ending in a lookup suffix (review R10)

- Every `?_m2m.` key Datasette builds goes through `m2m_filter_key(name, lookup)` in `datasette/m2m.py`: the "N total" / see-all URLs (`m2m_see_all_url()`), the `?_facet_m2m=` toggle URLs, the filter form redirect (`_filter_redirect_key()`) and the `?_through=` redirect. For `exact` it appends `__exact` when the name would otherwise parse as a lookup (a junction such as `tags__in`, or a far column such as `tag__not`) or itself ends in `__exact`; `parse_m2m_key()` already accepted `__exact`. Facets treat `_m2m.NAME` and `_m2m.NAME__exact` as the same selected filter. Tests: `tests/test_m2m_lookup_suffix_names.py`.

## Staged changes stay visible (guide 7.2 item 1)

- A link removed or edited while "Filter linked" showed it (for example one only found by filtering, not in the loaded pages) used to vanish when the filter was cleared or changed, while the summary still said "1 to remove" and Save still sent it. `editor.stagedItems` (key -> item) now keeps every link with a staged removal or edit, and `m2mEditorRender()` shows those that the current list does not include (`m2mEditorStagedNotVisible()`) after the links to add, so they are visible whatever the filter or paging state. Links to add are no longer hidden by the filter either. Test: `test_m2m_editor_filter_keeps_staged_changes_visible`.

## m2m_through limits (guide 7.2 item 3)

- `m2m_through_for_rows()` runs with `custom_time_limit=facet_time_limit_ms`, like the prefetch. On `QueryInterrupted` or `sqlite3.Error` it returns `M2MThroughUnavailable` (an empty dict with `.error`, like `M2MUnavailable` for the `m2m` extra): `m2m_through` is `{}` and `_with_m2m_error()` adds a top-level `m2m_through_error`. Non-unique pairs read at most `M2M_LINKS_LIMIT + 1` junction rows per row (a `row_number() over (partition by near ...)` window, SQLite 3.25+), return 10 links and set `links_truncated`. The editor's paging and server filter (`m2mFetchLinkedRows()`) treat `m2m_through_error` as an error shown in the field, and `links_truncated` sets the chip's "10+ rows". Tests: `test_m2m_through_caps_junction_rows_per_row`, `test_m2m_through_timeout_or_error`, `test_m2m_editor_shows_m2m_through_error`.

## Declared types in junction DDL (review R8)

- `_column_sql()` only writes the referenced primary key's declared type (after `normalize_declared_type()`) into the junction `CREATE TABLE` if it matches `_SAFE_TYPE_RE`: letters, digits, underscores and spaces, starting with a letter, with an optional `(n)` or `(n, m)`. Anything else, such as a quoted type `"int, evil text"` that used to add a column and move the foreign key onto it, is left out, so the column has no type. Test: `test_junction_column_types_from_odd_declared_types`.

## Editor during a save (review R16)

- `setRowEditDialogSaving()` calls `m2mEditorSetBusy()` on every link editor: every button, input, select and textarea in it (chips' buttons, the search box, the filter, "Show 50 more", open extra-column forms) is disabled and marked `data-m2m-busy-disabled`, the editor gets `m2m-editor-busy` and `aria-busy`, and a render during the save (a late response) disables what it creates. Turning it off enables only what it disabled, then re-renders. The "N already linked" count uses the add count snapshotted when the payload was built (`item.sentAddCount`). Test: `test_m2m_editor_disabled_while_saving` (the response is held with `page.route`).

## Late autocomplete responses (review R17)

- `autocomplete.js` has `cancelPending()`: clears the debounce timer and advances `fetchId`, so a response still on its way is dropped. It is called when a row is chosen (`chooseIndex()`), on Escape, in the empty-query branch of `search()`, by the blur timer unless the box has been focused again, and in `disconnectedCallback()`. `positionListbox()` returns (and closes) on an element that is no longer connected, so a late render cannot add resize listeners to a removed element. Not in `close()` itself: the editor's blur-then-refocus sequences rely on a search started on refocus completing. The same structure is on main, so this applies there too. Tests: `test_autocomplete_late_response_does_not_reopen`, `test_autocomplete_late_response_after_clearing`.

## Relationships resolved once per request (review R18)

- `resolve_m2m_relation()`, `displayed_m2m_relations_for_table()` and `m2m_relations_for_table()` are memoized per request by `_memoized()`: a dict in `request.scope["datasette_m2m_memo"]`, keyed on the database, its schema version (so a request that changes the schema, such as creating a relationship, sees the new one) and the arguments. The value is a shared task, because the page's extras resolve concurrently and used to miss each other's results. Callers get a copy of a list. Every caller goes through these, so the `m2m` extra, `m2m_filter_ui()`, `M2MFacet.suggest()`/`facet_results()` and the `?_m2m.` filter share them. `datasette.allowed()` already had a per-request result cache, so this mostly saves the relationship work and repeated lookups. `/m2m/movies` on a copy of the demo: relationship resolutions 28 -> 8, relationship metadata builds 16 -> 8, `allowed()` calls 82 -> 46, permission SQL evaluations 47 -> 26, median page time about 47-75 ms -> 35 ms anonymous and 53-90 ms -> 41 ms as root (noisy). Test: `test_relationships_resolved_once_per_request`.

## "via <junction>" links

- Row page headings: "via movie_actors" is `a.row-m2m-via`, linking to the row entry's `junction_rows_url` in the `m2m` extra, built by `m2m_junction_rows_url()`: `datasette.urls.table(db, junction)` plus `urlencode({near_column: str(key)})`, where `key` is the row's value of the linking column (`relation.table_column`, the same value the prefetch uses), so a junction whose foreign key points at a `slug` filters by the slug and a self-referential relationship filters on its own near column (`related_movies.movie_id` → `?related_id=40`). `_exact_filter_key()` adds `__exact` when the column name starts with `_` or contains `__`, which the table filters would otherwise read as a special argument or a lookup. Rows whose key is null have no entry, so their heading keeps a plain `span.row-m2m-via`.
- Table page headings: "via movie_crew" is `a.m2m-via`, linking to `junction_url`, the whole junction table. The mobile card label stays plain text (generated content).
- Permission: relationships are only shown when the actor can view the junction table (`resolve_m2m_relation()`), so both links always go to a page the actor can see. Test: `test_hidden_junction_has_no_relationship_and_no_link`.
- Style: a quiet link. The same grey in every state, visited included, so the heading does not read as two links next to "N total" and never turns the green of visited links: `#6b6b6b` on the row page (5.3:1 on white), `#5c5c5c` in the table heading (5.1:1 on its `#d3e3f6` background, where `#6b6b6b` would be 4.1:1). Underlined on hover and keyboard focus only, with a 2px `#1e4f8f` focus ring (`Highlight` in forced colours).
- JSON: `junction_url` is in every relationship's metadata (`m2m` extra, `/-/m2m` relationships, the write API responses), right after `junction`, and each `rows` entry has `junction_rows_url`, the junction rows of that row, beside it; the item-level `links_url` (the junction rows of one pair) is only ever next to a `links` list. Both are paths, like every other URL in the `m2m` extra (`url`, `links[].url`, `autocomplete_url`) and like `junction_url` in the `/-/m2m` junction list. Tests: `tests/test_m2m_via_links.py`, `test_m2m_via_link_on_row_page`, `test_m2m_via_link_in_table_heading`.

## Every junction with data gets a right half

- Rule (`pill_columns_for()`, returns `(names, more, error)`): candidates are the junction's extra columns, in table order, including a primary key column that is not one of the two foreign keys (`role` in `primary key (movie_id, person_id, role)`). Default: the first `M2M_DEFAULT_PILL_COLUMNS` (2) candidates that `_can_show_in_pill()` (text/integer/real/numeric affinity or no declared type, never `BLOB`); `more` = candidates not shown, blobs included. A configured list shows exactly those columns (up to 3, validated as before) and `more` counts the other candidates. `false`, `[]` and any configuration error: `([], 0)`, so plain pills with no right half, the documented way to turn it off.
- Rendering (`m2m_html.py`): a link gets a split pill when it has a non-empty shown value or `more > 0`. The right half is `<a class="m2m-item-extra">` holding `span.m2m-item-values` (values joined with ` · `) and `span.m2m-item-more` (`+N`); with no values it is `a.m2m-item-extra.m2m-item-extra-more` holding just `+N`. Links with neither still share one plain pill. The list is `m2m-items-split` when `pill_columns` or `pill_columns_more`.
- Examples on the demo: `movie_actors` → `Guido Lee 175 | Lead` (`[role]`, 0); `movie_crew` on people (default) → `The Iron Orchard | Editor · Editorial · +1`; on movies (`pill_columns: [job]`) → `Edsger Hamilton 351 | Editor · +2`; `reviews` → `user1 | 2 · First impression: not for me.` (`[stars, body]`, 0); `movie_tags` (only an integer id besides the keys) → plain `space`; a `movie_actors` link with a null role → plain pill (nothing else to count); a `movie_crew` link with empty job and department → `The Velvet Garden | +1`; an all-blob junction → `| +2`.
- Title and accessible name of the right half (`pill_title()`): `JUNCTION row: col: value, ...` for every key of the link's `through`, which the `m2m` extra already fills with every extra column from the single prefetch query (with the 100-character cut, `truncated_columns`, and blobs as `<Binary: N bytes>`), so there is no extra query and no change to the JSON payload. `null` → `null`, blank → `(empty)`, cut values end with `…`.
- Page size, measured with the test client on a copy of the demo (`demos/m2m/m2m.db`, the demo config) before and after: `/m2m/movies` 323,373 → 344,471 bytes (+6.5%, the `+2` spans, the `movie_crew` split pills and their longer titles), `/m2m/movies/40` 25,508 → 26,162 (+2.6%), `/m2m/people` 303,867 → 309,841 (+2.0%), `/m2m/movies.json?_extra=m2m` 179,637 → 179,829 (the `pill_columns_more` keys). Small enough to list every value rather than only the hidden columns' names.
- JSON: `pill_columns_more` after `pill_columns` in every relationship's metadata (`m2m` extra, `/-/m2m`, write API responses, `datasette-m2m-columns`).
- CSS: the right half is a grid, `grid-template-columns: minmax(1.2em, max-content)` for the values then `max-content` columns, with `min-width: min-content`. Under a min-content constraint the values track stays at 1.2em while `+N` keeps its width, so the half's minimum is padding + 1.2em + `+N`: the values are cut to an ellipsis and `+N` is never clipped. `+N` is `font-weight: 300`; its separator is generated (`.m2m-item-values + .m2m-item-more::before`, "·"), so copying gives `Editor · Editing+1`. A `+N`-only half has `min-width: 2.75em`, centred. Phone padding (0.4rem) is unchanged, so halves stay 32px or more tall.
- Demo: `movie_crew` stays configured as `[job]` on movies (overridden case, `/m2m/movies`, `/m2m/movies/40`) and uses the default on people (3-column default case, `/m2m/people/351`, `/m2m/people?id__gte=333`). The live demo has no `+N`-only link (`movie_crew.job` is `NOT NULL` and always filled); `screenshots/pill-more-only-*` were taken from a copy with person 342's first credit given an empty job and a null department.
- Tests: `test_m2m_pill_columns_default_rule` (0, 1, 2, 3 and 5 extra columns, blob, all-blob, a primary key column that is an extra column), `test_primary_key_column_is_an_extra_column`, `test_primary_key_extra_column_writes`, `test_m2m_pill_html_table_page`, `test_m2m_pill_html_more_only`, `test_m2m_pill_columns_config` (list, `false`, `[]`, "+N" arithmetic, empty configured values), `test_m2m_pill_values_are_escaped` (title of a hidden column), `test_m2m_pill_more_for_a_three_column_junction`, `test_m2m_pill_more_on_the_row_page`.

