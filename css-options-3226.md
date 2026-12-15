# Loading less CSS in Datasette

[Issue #3226](https://github.com/simonw/datasette/issues/3226) · [Extract columns PR #3225](https://github.com/simonw/datasette/pull/3225) · 14 December 2026

**The [prototype on this branch](https://github.com/simonw/datasette/commit/47e98fd99470c2db38b0939b0fb4d26c8e86f795) loads editor CSS when a dialog is requested.** A table loads 112,198 bytes of readable CSS. In a separate build experiment, minification with external CSS source maps brought that to **74,007 bytes** across four files, or an estimated 17,129 bytes with gzip. No maps downloaded during normal use. The branch serves the readable version and has no new build dependency.

The browser tests linked below are included on this branch. Paths under `ignored/3226/` refer to scripts, logs and alternative patches kept in the original local worktree.

## CSS source maps

[Chrome DevTools links applied CSS rules back to the original file and line](https://developer.chrome.com/docs/devtools/settings/preferences#sources). I tested [esbuild’s linked source maps](https://esbuild.github.io/api/#sourcemap) with whitespace minification. A separate JSON file for each stylesheet holds the source text and line mappings. Only the short reference at the end of the CSS goes to every visitor. This also works for stylesheets added later.

| Table stylesheet | Readable bytes | Minified bytes including map link |
| --- | ---: | ---: |
| Shared shell, menus, forms, modal framework and Jump | 38,296 | 27,544 |
| Table filters, facets, controls and headings | 34,259 | 23,716 |
| Results grid, long values and frozen columns | 22,057 | 12,173 |
| Relationships, plugin panels and Export | 17,586 | 10,574 |
| **Total before opening an editor** | **112,198** | **74,007** |

The four map links cost 247 bytes in total. The maps themselves total 176,015 bytes for this page. Chromium, Firefox and WebKit requested zero maps while loading the table, hovering and focusing Edit, and opening the row editor with Enter. I then requested the maps explicitly and decoded Chromium’s matched rule positions. The minified `.filters` rule at line 1, column 2305 mapped to [table.css line 155](datasette/static/table.css#L155). The editor’s `.row-edit-dialog .modal-title` at line 1, column 101 mapped to [edit-tools-rows.css line 6](datasette/static/edit-tools-rows.css#L6).

I ran `uv run --group playwright --with playwright==1.65.2 python ignored/3226/check-maps.py` locally with Node, npm and the Playwright browsers installed. The experiment uses esbuild 0.28.2 in a temporary package copy, serves the result with Datasette and checks the network requests and line mappings. It uses relative `sourceMappingURL` links with Datasette’s 12-character SHA-256 query parameter, so editing a comment that moves lines changes the map URL too. The maps include the original text without absolute local paths. The full set of maps adds 367,864 bytes before packaging compression.

If shipping minified assets, I’d keep the readable sources, generate the CSS and linked maps together, and check for stale generated files in CI. Including the output with the package would let Python and Docker users run Datasette without Node. Inline maps would send the entire source and mapping data on every cold load.

## When editor CSS loads

The previous 114,931-byte table already avoided dedicated editor sheets on initial load. It did fetch those sheets alongside JavaScript on hover, focus and drag entry. It also grouped Set type and Set label with Columns. This branch separates those styles, moves shared drag handles out of the base and leaves the JavaScript prefetch in place. I tested the same behavior for Extract columns separately on #3225 at `ce060236` using `ignored/3226/on-open-extract.patch`.

The [table template](datasette/templates/table.html) holds hashed links in inert templates ahead of plugin CSS. [DatasetteModal.loadStyles](datasette/static/modal.js#L72) activates only the links needed by the requested dialog. First use waits for the styles to arrive before displaying the dialog. If the JavaScript was not prefetched, that can cost an extra round trip. Multiple opens share the requests and a failed download can be retried. Opening Columns alone fetches no Set type or Set label rules. Export stays available without JavaScript, which accounts for 7,068 bytes on the table.

| First action from a cold page | Additional readable CSS bytes |
| --- | ---: |
| Hover, focus or canceled file drag | 0 |
| Open Edit row | 20,138 |
| Open Insert row | 22,543 |
| Open Delete row | 7,641 |
| Open Create table | 30,728 |
| Open Alter table | 23,003 |
| Open Columns | 9,294 |
| Open Set type | 1,606 |
| Open Set label | 3,188 |
| Open Extract columns in #3225 | 16,206 |

The minified row editor fetched 15,201 bytes on first open. Reopening uses the loaded styles. The [page checks](tests/browser/test_page_css.py) and [editor checks](tests/browser/test_edit_tools_css.py) passed in Chromium, Firefox and WebKit (57 cases). The existing Chromium suite with static CSS checks passed 346 tests. The HTML and static CSS run had 396 passes and one unexpected pass. A separate run on #3225 passed 43 checks including both ways to open Extract. These runs used readable CSS. The source map experiment above exercised the minified table and row editor separately.

Copied base templates need the new `page_css` block. Plugin pages using the results grid need to include `results.css`. I used `uv run ignored/3226/measure-open.py` locally to calculate the readable sizes and compression estimates. That script also provides an independent rcssmin comparison without maps. The older experiments below are retained for comparison.

## Earlier experiment — splitting by page

These are all the external CSS response bodies for each cold page, in bytes. Inline styles and non-CSS resources are excluded. The first experiment needed 164,920 bytes on every page. The second serves the original readable CSS files without a build step. I also served a separate copy minified with `rcssmin` 1.3.0. The gzip columns are estimates at level 9, compressed separately per file.

| Page | CSS requests | Page split | Gzip | Minified | Minified + gzip |
| --- | ---: | ---: | ---: | ---: | ---: |
| Homepage, database or query list | 2 | 58,298 | 13,686 | 42,142 | 10,159 |
| Table | 4 | 114,931 | 27,712 | 75,670 | 17,313 |
| Row | 3 | 66,307 | 16,990 | 44,800 | 11,182 |
| SQL results | 3 | 80,672 | 20,261 | 52,027 | 12,325 |
| **Entire visit through all these pages** | **6 unique** | **139,892** | **33,703** | **93,355** | **21,667** |

Chromium fetched 58,298 bytes on the homepage, zero additional CSS bytes on the database page, 73,902 on the table, and 7,692 on the row. The subsequent SQL results and query list used the cache. For that whole visit the gzip difference from the first split is just 314 bytes. The strongest case for splitting is the first view, especially for people who only visit one page. Minification makes a bigger difference over the full visit. These numbers measure bytes. A cold table now needs four parallel requests, so latency and the server's compression settings matter.

### Could native imports help?

[CSS `@import`](https://developer.mozilla.org/en-US/docs/Web/CSS/Reference/At-rules/@import) can organize files, apply a cascade layer or check browser features and media. It cannot wait for a dialog to open. For example, `@import "extract.css" supports(selector(dialog[open]));` tests whether the browser understands the selector. In a local browser experiment Chromium, Firefox and WebKit all fetched the file with the dialog closed. They even fetched an import for a narrow screen while the viewport was wide. Nesting an import inside a selector was ignored.

An import in external CSS also [makes the browser discover the child sheet later](https://web.dev/learn/performance/optimize-resource-loading#avoid_css_import_declarations). A relative import inside `app.css?_hash=…` would miss Datasette's per-file hash. The page template already knows what is needed, so it can emit the hashed links together before plugin CSS.

[JavaScript can import CSS modules](https://developer.mozilla.org/en-US/docs/Web/JavaScript/Reference/Statements/import/with) with `await import(url, { with: { type: "css" } })`. Adopting the result worked in Chromium 159 and Firefox 159. WebKit 27.2 rejected the CSS import type. In the first two engines the adopted sheet also beat a normal plugin-style rule of equal specificity. I’d keep using regular links, held in a `<template>` until needed for column dialogs. That gives them a predictable position before plugins.

### Checks on the earlier page split

The new `page_css` block in the base template serves the catalog, results grid, table tools, row layout and shared data styles where needed. The Columns, Set label and Set type dialogs share one deferred file. Statistics loads its own stylesheet alongside its script. Export stays usable without JavaScript. A copied base template needs the new block, and plugin pages that reuse the results grid need to opt in to `results.css`. The prototype also makes opening the column chooser asynchronous. Those compatibility costs favor landing the editor change first, then the page split separately.

The unminified prototype passed the existing Chromium browser suite and CSS checks (343 tests), 45 targeted checks across Chromium, Firefox and WebKit, and 390 HTML and CSS tests. One timing test marked as flaky also passed. I compared ten pages at desktop and mobile widths after normalizing the elapsed time in the footer. Each variant matched 19 of 20 screenshots exactly. The remaining difference was at most two color levels out of 255 on a small mobile edge. Visible elements on the original and split table, row and SQL pages had matching computed styles in the comparison.

I ran `uv run ignored/3226/measure.py` locally for the size comparison in a temporary directory and `uv run --no-project --with playwright==1.65.2 python ignored/3226/imports.py` for the import experiment. The optional minification step is outside the patch.

## First experiment — splitting editor styles alone

**Give each editing script an optional companion stylesheet.** Start with `edit-tools-extract.css` for #3225. That dialog has its own script, its 775 added lines are contiguous, and both menu paths already go through the same loader. Then move the existing row, delete and table dialog styles in a separate change. Adding another dialog would no longer invalidate the shared stylesheet for everyone.

### What would a browser fetch?

I tried the split on [main at 421d60ec](https://github.com/simonw/datasette/commit/421d60ec14be8e06d03d996a5fbe3621733552eb) and [#3225 at ce060236](https://github.com/simonw/datasette/commit/ce060236c8be9eeed769c7333787be043f580537). Both ended up with byte-identical `app.css` files.

| Initial stylesheet | Bytes | Gzip bytes |
| --- | ---: | ---: |
| Main | 230,157 | 42,245 |
| With #3225 | 246,364 | 44,296 |
| After splitting the editors, with or without #3225 | 164,920 | 34,017 |

That saves **28% on main** or **33% with #3225** on a cold load. With gzip the savings are 19% and 23%. Local Datasette served uncompressed CSS. I calculated gzip level 9 separately for each file. The hashed URLs have a one-year immutable cache lifetime. Chromium transferred zero bytes for the same stylesheet on a subsequent page. I measured stylesheet bytes only. The effect on page speed depends on the connection and the cache.

| Strategy on main | Reader, initial CSS | Editor, initial CSS | Extra CSS to edit one row | Trade-off |
| --- | ---: | ---: | ---: | --- |
| Keep one file | 230,157 | 230,157 | 0 | One cache entry, invalidated by every change |
| Link one editor file when the page includes the editor loader | 164,920 | 230,371 | 0 | Simple Jinja, no wait on click, editors pay just to browse |
| Fetch one editor file on first interaction | 164,920 | 164,920 | 65,451 | One extra request for the whole editing session |
| **Fetch by editing script** | **164,920** | **164,920** | **19,461** | One extra request per distinct editor family used |

The middle two rows model the same extracted rules concatenated into one file. The final row is the tested prototype. If someone uses every editor on main, the separate files total 44,689 gzip bytes including the base, 2,444 more than the original. The loader grows by 747 uncompressed bytes, and the markup on an editable page by 253 bytes at the default URL prefix. The existing permission checks keep the loader off pages without editing actions.

| Action | Companion file | Bytes | Gzip bytes |
| --- | --- | ---: | ---: |
| Delete row | `edit-tools-delete.css` | 6,964 | 2,039 |
| Insert or edit rows, including relationships | `edit-tools-rows.css` | 19,461 | 3,822 |
| Create or alter a table | `edit-tools-table.css` | 39,024 | 4,811 |
| Extract columns in #3225 | `edit-tools-extract.css` | 16,206 | 2,828 |

### How the prototype works

- [The loader template](datasette/templates/_edit_tools_loader.html) supplies `data-edit-tools-rows-css="{{ static('edit-tools-rows.css') }}"` beside the script URL. This keeps the configured base URL and each file's own hash. No build step or second list of actions is needed.
- [The existing loader](datasette/static/edit-tools-loader.js) starts both requests together on hover, focus, click or file drag. Preloading can fetch CSS for a dialog the user never opens. A click or paste waits for both resources before opening. Concurrent triggers share a promise. Failures remove the failed element, show the existing in-page error on open and allow retry.
- Insert styles immediately after the marked `app.css` link in [base.html](datasette/templates/base.html), before `extra_css_urls`. Appending at the end could override equal-specificity plugin rules. A custom base without the marker falls back to appending, so check copied base templates before shipping. Keep shared rules in the base so the order in which dialogs open does not matter.
- Leave the documented modal classes, buttons, autocomplete, shared drag handles, common import controls and the page drop overlay available immediately. The overlay appears before the fetch completes. Move the touch-specific 16px input rules with their controls so the later stylesheet cannot undo them.

**An alternative for the loader** is to predeclare disabled stylesheet links before plugin CSS and enable them on demand. In a small HTML test, Chromium, Firefox and WebKit all postponed the request for a disabled link. All three fetched a link with `media="not all"` immediately. Disabled links preserve a fixed cascade order, but would require another template insertion point and handling failed loads. Using script attributes keeps the hashed URLs and their loading logic together.

### Candidates for the page experiment

- **Column statistics** has 10,815 bytes and an [on-demand loader](datasette/templates/_column_stats_loader.html) on table and query pages. Keep its wrapper in control until both assets load. The module currently replaces `open()` when the script runs, which could let another click bypass slow or failed CSS.
- **Page styles** can use a Jinja block immediately before `extra_css_urls`. The catalog section (16,964 bytes) belongs on the homepage, database and query-list pages. The row layout (7,693 bytes) is another candidate. A separate stylesheet adds a render-blocking request on the pages that use it. Keep shared table, query and relationship rules together until measured.
- **Export** has 7,068 bytes but works without JavaScript through `commandfor`. Keep it eager on table, row, query and [patterns](datasette/templates/patterns.html) pages. Set label and Set column type also have their own permission checks independent of the editor loader.

### Verification

The first prototype on main passed 27 browser checks across Chromium, Firefox and WebKit, including a held CSS response, retry after failure, a same-specificity override, mobile controls and file drop. The #3225 prototype passed 164 relevant Chromium tests. Network traces confirmed that opening Extract from the table menu or a column fetched only its own editing stylesheet. Both patches include the new browser checks and extend the CSS balance test to every top-level stylesheet. They are local alternatives for the two revisions above. Neither is applied to the worktree.
