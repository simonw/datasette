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
- `?_stream=1` and the m2m extras: the JSON renderer does not stream, so `?_stream=1` is ignored for `.json` and every row of the page has its m2m data. CSV and TSV do stream but leave the m2m extras out. The gap only affects a plugin output format that streams and reads the extras: pages after the first are fetched without extras, so it would get m2m data for the first page only.
- Display only works when T has a single-column primary key (and the near foreign key references a column present in the row).
- A junction without an index on the near column scans the junction once per row on the page. The time limit protects the page, but large junctions without indexes will show "timed out".
- The delete event is approximate: junction rows often have no single pk, so the event carries the near value.
- For untyped (no affinity) far columns, the duplicate check on add compares the canonical value, so an existing `'2'` text value would not stop `2` being inserted.
- The `m2m_through` extra only exists at table scope. Row pages have no `_m2m.` filter.
- No rst docs beyond the auto-generated extra descriptions and a short `M2MWriteView` section in `json_api.rst`, which the docs tests require.

## Editing UI

Links are edited in the row edit dialog and the insert dialog, as one extra field per relationship under a "Related rows" heading, after the ordinary columns. There is no separate quick-edit button on cells or row page sections (one was built and then dropped at the maintainer's request). On the row page, "Row actions → Edit row" opens the same dialog, and the page reloads after saving, so the "Related rows" section is refreshed.

Code: the "Many-to-many link editor" section near the end of `datasette/static/edit-tools.js` (`createM2MLinkEditor`, `renderRowEditM2MFields`, `renderRowInsertM2MFields`, `saveRowEditM2MChanges`), CSS at the end of `app.css`, a small hook added to `autocomplete.js`. Edit tools stay lazy-loaded: nothing new loads for read-only visitors.

### The field

- An "Add TABLE..." autocomplete input on top, searching the other table's `/-/autocomplete` endpoint. Below it a summary line ("10,000 linked · showing 20 · 1 to add, 1 to remove") and, for more than 10 links, a "Filter linked" box. Then the links as chips, each with × to remove, then "Show 50 more" when there are more.
- Changes are staged. An added link becomes a white dashed chip with a filled NEW badge and × ("Don't add"). A removed link stays in place, struck through, with a REMOVED badge and ↺ to undo. Focus stays on the same chip's button after remove/undo.
- Save sends the normal row update (if any column changed), then one `POST .../-/m2m/NAME` with `{"add", "remove"}` per changed relationship. Untouched relationships send nothing. More than 1,000 values in a list are split into several requests.
- Never loads the whole list. The dialog asks for the row JSON with `?_extra=columns,column_types,column_details,m2m&_m2m_size=20`, so it gets the first 20 links of each relationship and the total. "Show 50 more" pages through `/db/OTHER.json?_m2m.REVERSE=KEY&_sort_desc=OTHER_COL&_col=LABEL&_shape=objects&_size=50&_nom2m=1&_nocount=1...`, starting with `OTHER_COL__lt=<last shown>` (the server-rendered first page is ordered by the far key descending) and then following `next`. "Filter linked" uses the same URL with `LABEL__contains=` (or the key column if there is no label column), and filters in the browser instead once everything has been loaded.
- Duplicates: autocomplete suggestions that are already linked or already staged are marked "linked"/"added" and greyed out; choosing one says "X is already linked." and flashes the chip if it is shown. For links that have not been loaded yet, the editor checks the suggestions with one `OTHER_COL__in=[...]` query against the linked rows. Anything that slips through is harmless: the write API ignores existing links, and the status message says "(N already linked)".
- Keys are kept as typed JSON values throughout (from the m2m extra, the autocomplete `pks` and the table JSON), so text keys (`genres.slug`) and integer keys both work. Labels fall back to the key when the other table has no label column. Long labels are truncated per chip with a `title`.
- `can_add` false hides the input; `can_remove` false hides the × buttons; a relationship with neither is not shown. Adding needs the far key to reference the other table's single primary key (that is what autocomplete returns); otherwise the field says so and only removal works.
- Self-referential relationships (`related_movies.related_id` and `related_movies.movie_id`) each get their own field.
- Errors from the write API are shown in the dialog's error box ("Could not save tags via movie_tags: ...") and under that relationship. Anything already saved (the row update, earlier relationships) is marked clean and the row behind the dialog is refreshed, so pressing Save again only sends what is left.
- After saving on the table page the row is re-rendered from `/-/fragment?_row=`, m2m cells included, and the status line reads e.g. "Updated row 2. tags: added 1, removed 1."
- Insert dialog: a field per relationship with `can_add` (from the `datasette-m2m-columns` JSON on the table page). The links are added once the insert returns the new row's primary key, before the new row is fetched for the page. If that fails the row still exists, the dialog closes and the status line shows the error.
- Keyboard and screen readers: each field is a `role="group"` labelled by its name; the inputs and the chip list have labels ("Search people to link via movie_actors", "Linked people via movie_actors"); each chip button has an aria-label ("Remove Ada", "Undo removing Ada", "Don't add Ada"); a polite live region announces each staged change. Enter in the add or filter box never submits the form. Escape closes the suggestion list first, clears a filter second, and only then closes the dialog (with the usual "Discard unsaved changes?" confirmation, which now also counts staged link changes).

### Backend additions

- The `m2m` extra and the `datasette-m2m-columns` JSON have two new keys per relationship: `other_column_is_pk` and `autocomplete_url` (`/db/OTHER/-/autocomplete`, or `null` when the far key is not the other table's primary key).
- `table.html` loads `autocomplete.js` when the insert or row edit dialog can add links; `row.html` likewise.

### autocomplete.js changes (shared with foreign key fields)

- Optional `element.prepareResults = async (rows) => rows` hook; rows can be marked `_disabled` and given a `_note`, shown greyed out with the note. Choosing a disabled row fires `datasette-autocomplete-unavailable` instead of selecting it.
- Mobile Safari fix: the suggestion list used to be `position: fixed` at coordinates from `getBoundingClientRect()`. With the iOS on-screen keyboard open (visual viewport shorter than and offset from the layout viewport) that put the list away from the input, above the "Related rows" heading, and its height came from `window.innerHeight` so it was cut to ~3 rows. The list is now `position: absolute` inside the `<datasette-autocomplete>` element, so it always moves with the input. `positionListbox()` only chooses below or above (bottom edge touching the input) and a max height, from the room inside the visual viewport and every scrolling/clipping ancestor (the dialog body), and scrolls a partly hidden input into view first. It re-runs on window and `visualViewport` resize. Trade-off: the list no longer overflows outside the dialog onto the backdrop; it stays inside the dialog body and scrolls.

### Tests

- `tests/test_m2m.py`: `test_m2m_editing_scripts_only_for_editors`, plus the new keys in `test_m2m_extra_table_json`.
- `tests/test_playwright.py` (`just playwright -k m2m`, passes in chromium and webkit): `test_m2m_row_page_edit_dialog_stages_and_saves` (row page edit, add via autocomplete, duplicate no-op, remove/undo focus, save, Related rows refreshed) and `test_m2m_row_edit_dialog_saves_row_and_links` (300 links paged 20 → 70, column + link change saved together, only the changed relationship POSTed, table row re-rendered).
- Screenshots: `demos/m2m/screenshots/`.

### Known gaps and questions

- Editing links needs `update-row` on the table (to open the row edit dialog) or `insert-row` (insert dialog), as well as `insert-row`/`delete-row` on the junction. An actor who can only write the junction table has no UI for it now that the quick-edit button is gone.
- Saves are not atomic across the row update and each relationship: they are separate requests. A failure part way leaves the earlier parts saved (and says so).
- Junction payload columns (`movie_actors.role`) cannot be set from the editor, and junctions with required payload columns can only show the write API's error when adding.
- "Filter linked" with a server query matches `LABEL__contains`, which is case-insensitive only for ASCII (SQLite `like`). Far key columns whose names start with `_` would need `__exact`-style escaping in the paging URLs; not handled.
- Item links in chips use `encode_key_value`-style paths without type prefixes for loaded pages, so a far key in an untyped (no declared type) column may link to the wrong row page. The first page from the server has correct URLs.
- Staged changes are kept only while the dialog is open.
- The iOS keyboard fix was checked in WebKit with the iPhone 13 profile by shrinking the viewport, which does not reproduce the keyboard's visual viewport offset exactly; it needs a check on a real phone.
