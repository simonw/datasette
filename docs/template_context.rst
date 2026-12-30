.. _template_context:

Template context
================

This page documents the variables that are available to custom templates
for each of Datasette's pages. See :ref:`customization_custom_templates`
for how to provide your own templates.

The variables documented here are a stable contract: custom templates that
use them will continue to work across Datasette releases, up until the next
major version (Datasette 2.0). Anything present in the template context but
not documented on this page is not part of that contract and may change or
be removed in any release.

The pages listed under :ref:`template_context_debugging_tools` at the end are
the exception. They are documented for reference, but are not covered by that
contract.

You can inspect the full context for any page by starting Datasette with
``--setting template_debug 1`` and adding ``?_context=1`` to the page URL.
This shows each variable with its documentation and current value - see
:ref:`setting_template_debug`.

.. [[[cog
    from template_context_doc import template_context
    template_context(cog)
.. ]]]

Base context
------------

These variables are available on every page rendered by Datasette, including pages rendered by plugins that use :ref:`datasette.render_template() <datasette_render_template>`. Plugins can add additional variables using the :ref:`plugin_hook_extra_template_vars` hook.

.. template-var:: base.request

    The current :ref:`Request object <internals_request>`, or None. Common properties include ``request.path``, ``request.args``, ``request.actor``, ``request.url_vars`` and ``request.host``.

.. template-var:: base.crumb_items

    Async function returning breadcrumb navigation items for the current page. Call it with ``request=request`` plus optional ``database=`` and ``table=`` arguments; it returns a list of ``{"href": url, "label": label}`` dictionaries.

.. template-var:: base.urls

    Object with methods for constructing URLs within Datasette. Common methods include ``urls.instance()``, ``urls.database(database)``, ``urls.table(database, table)``, ``urls.query(database, query)``, ``urls.row(database, table, row_path)``, ``urls.static(path)`` and ``urls.modify(request, ...)`` for links that change the current query string - see :ref:`internals_datasette_urls`.

.. template-var:: base.actor

    The currently authenticated actor dictionary, or None. Actors usually include an ``id`` key and may include any other keys supplied by authentication plugins.

.. template-var:: base.menu_links

    Async function returning links for the Datasette application menu, including links added by plugins. Each item is a link dictionary with ``href`` and ``label`` keys. See :ref:`plugin_hook_menu_links`; for page action menus that can also include JavaScript-backed buttons, see :ref:`plugin_actions`.

.. template-var:: base.display_actor

    Function that accepts an actor dictionary and returns the display string used in the navigation menu.

.. template-var:: base.show_logout

    True if the logout link should be shown in the navigation menu

.. template-var:: base.zip

    Python's ``zip()`` builtin, made available to template logic

.. template-var:: base.body_scripts

    List of JavaScript snippets contributed by plugins using :ref:`plugin_hook_extra_body_script`. Each item is a dictionary with ``script`` containing JavaScript source and ``module`` indicating whether Datasette will wrap it in ``<script type="module">``; otherwise Datasette wraps it in a regular ``<script>`` block.

.. template-var:: base.show_messages

    Function returning any messages set for the current user, clearing them in the process. Returns a list of ``(message, type)`` pairs, where ``type`` is one of Datasette's ``INFO``, ``WARNING`` or ``ERROR`` constants.

.. template-var:: base.extra_css_urls

    List of extra CSS stylesheets to include on the page. Each item is a dictionary with ``url`` and optional ``sri`` keys, from plugins and configuration.

.. template-var:: base.extra_js_urls

    List of extra JavaScript URLs to include on the page. Each item is a dictionary with ``url`` plus optional ``sri`` and ``module`` keys, from plugins and configuration.

.. template-var:: base.base_url

    The configured :ref:`setting_base_url` setting

.. template-var:: base.datasette_version

    The version of Datasette that is running

Index page
----------

The homepage, listing the tables, views and queries across every database. Rendered using the ``index.html`` template.

.. template-var:: index.alternate_url_json str

    URL of the JSON version of this page: ``/.json`` followed by the current query string

.. template-var:: index.catalog Catalog

    The full catalog object: ``items`` and ``queries`` (see below), ``total`` (tables and views matching the search and database filter, across all pages), ``queries_total``, ``databases`` and ``totals`` (a dictionary of ``databases``, ``tables`` and ``views`` counts)

.. template-var:: index.database_filter str | None

    Name of the database the list is filtered to with ``?database=``, or None

.. template-var:: index.database_url Callable

    Function that takes a database name, or None for all databases, and returns the homepage URL filtered to that database, keeping the current search

.. template-var:: index.databases list[dict]

    One dictionary per database the actor can see, in the order they were attached, with keys ``name``, ``color``, ``private``, ``tables`` and ``views`` (counts matching the current search), ``url``, ``size`` (bytes, or None for in-memory databases), ``title`` and ``description`` (from the database's metadata, or None) and ``metadata`` (a dictionary of all of that database's metadata, such as ``source`` and ``license_url``)

.. template-var:: index.homepage_actions list[dict]

    Links for the homepage actions menu, from plugins implementing :ref:`plugin_hook_homepage_actions`

.. template-var:: index.items list[dict]

    The tables and views on this page. Each is a dictionary with ``database``, ``name``, ``type`` (``table`` or ``view``), ``private``, ``title``, ``description``, ``columns`` (up to eight column names), ``more_columns`` (the rest of the column names), ``matched_columns`` (those matching the search), ``column_count``, ``linked_tables`` (other tables linked to or from by a foreign key), ``has_fts``, ``count``, ``count_truncated``, ``url`` and ``color``. ``count`` is None if counting took too long

.. template-var:: index.metadata dict

    Instance metadata, such as ``title``, ``description`` and ``license``

.. template-var:: index.next_url str | None

    URL of the next page, or None on the last page

.. template-var:: index.noindex bool

    True for the ``/-/`` alternative homepage, which should not be indexed by search engines

.. template-var:: index.other_results list[dict]

    While searching, items added to the Jump to menu by plugins using :ref:`plugin_hook_jump_items_sql` that match the search, excluding databases, tables, views and queries. Each has ``name``, ``url``, ``type`` and ``description`` keys

.. template-var:: index.page int

    The current page of tables and views, from ``?page=``

.. template-var:: index.page_count int

    The total number of pages

.. template-var:: index.previous_url str | None

    URL of the previous page, or None on the first page

.. template-var:: index.private bool

    True if anonymous users cannot view this instance

.. template-var:: index.q str

    The current search, from ``?q=``

.. template-var:: index.queries list[dict]

    Up to five stored queries. Without a search these are queries from configuration or plugins, then the actor's own saved queries; with a search, any matching query the actor can see. Each is a dictionary with ``database``, ``name``, ``title``, ``description``, ``sql``, ``is_write``, ``private``, ``parameters``, ``url``, ``color`` and ``mine``

.. template-var:: index.select_templates list[str]

    The template names Datasette considered, with an asterisk next to the one that was used

.. template-var:: index.top_homepage Callable

    Function returning HTML from plugins that implement :ref:`plugin_hook_top_homepage`

Database page
-------------

The page listing the tables, views and queries in a database, e.g. /fixtures. Rendered using the ``database.html`` template.

.. template-var:: database.allow_download bool

    Boolean indicating if database download is allowed

.. template-var:: database.allow_execute_sql bool

    Boolean indicating if custom SQL can be executed

.. template-var:: database.alternate_url_json str

    URL for the alternate JSON version of this page

.. template-var:: database.attached_databases list

    List of names of databases attached to this SQLite connection. This is only populated for the special ``/_memory`` database when Datasette is started with ``--crossdb`` for :ref:`cross_database_queries`.

.. template-var:: database.database str

    The name of the database

.. template-var:: database.database_actions callable

    Async callable returning action items for the database menu. Each item is either a link with ``href``, ``label`` and optional ``description`` keys, or a button with ``type: "button"``, ``label``, optional ``description`` and optional ``attrs``. See :ref:`plugin_actions` and :ref:`plugin_hook_database_actions`.

.. template-var:: database.database_color str

    The color assigned to the database

.. template-var:: database.database_page_data dict

    JSON data used by JavaScript on the database page. Currently ``{}`` or ``{"createTable": {...}}`` where ``createTable`` includes ``path``, ``foreignKeyTargetsPath``, ``m2mTableSearchPath``, ``databaseName``, ``columnTypes``, ``defaultExpressions``, ``canInsertRows``, ``canDropTable``, ``maxPostBodyBytes`` and optional ``customColumnTypes``.

.. template-var:: database.hidden_count int

    Count of hidden tables

.. template-var:: database.metadata dict

    Metadata dictionary for the database, such as ``title``, ``description``, ``license`` and ``source`` values from Datasette metadata.

.. template-var:: database.private bool

    Boolean indicating if this is a private database

.. template-var:: database.queries list[StoredQuery]

    List of ``StoredQuery`` objects. Each has attributes including ``name``, ``sql``, ``title``, ``description``, ``description_html``, ``hide_sql``, ``fragment``, ``parameters``, ``is_write`` and ``private``.

.. template-var:: database.queries_count int

    Count of visible stored queries

.. template-var:: database.select_templates list

    List of template names that were considered for this page, with the selected template prefixed by ``*``.

.. template-var:: database.show_hidden str

    Value of _show_hidden query parameter

.. template-var:: database.size int

    The size of the database in bytes

.. template-var:: database.table_columns dict

    Dictionary mapping table names to lists of column names, used to power SQL autocomplete.

.. template-var:: database.tables list[DatabaseTable]

    List of ``DatabaseTable`` objects describing tables in the database. Each item has ``name``, ``columns``, ``primary_keys``, ``count``, ``count_truncated``, ``hidden``, ``fts_table``, ``foreign_keys`` and ``private`` attributes. ``count_truncated`` is true if ``count`` is a capped lower bound rather than an exact total.

.. template-var:: database.top_database callable

    Async callable that renders the ``top_database`` plugin slot for this database and returns HTML.

.. template-var:: database.views list[DatabaseViewInfo]

    List of ``DatabaseViewInfo`` objects describing SQLite views in the database. Each item has ``name`` and ``private`` attributes.

Query page
----------

The page for arbitrary SQL queries (/database/-/query?sql=...) and stored queries (/database/query-name). Rendered using the ``query.html`` template.

.. template-var:: query.allow_execute_sql bool

    Boolean indicating if custom SQL can be executed

.. template-var:: query.alternate_url_json str

    URL for alternate JSON version of this page

.. template-var:: query.columns list

    List of result column names in the order they appear in ``display_rows`` and ``rows``.

.. template-var:: query.database str

    The name of the database being queried

.. template-var:: query.database_color str

    The color of the database

.. template-var:: query.db_is_immutable bool

    Boolean indicating if this database is immutable

.. template-var:: query.display_rows list

    List of result rows formatted for HTML display. Each row is a list of rendered cell values in the same order as ``columns``.

.. template-var:: query.edit_sql_url str

    URL to edit the SQL for a stored query

.. template-var:: query.editable bool

    Boolean indicating if the SQL can be edited

.. template-var:: query.error str

    Any query error message

.. template-var:: query.hide_sql bool

    Boolean indicating if the SQL should be hidden

.. template-var:: query.metadata dict

    Metadata dictionary for the database or stored query. Stored query metadata may include options such as ``hide_sql``, ``on_success_message`` and ``on_error_redirect``.

.. template-var:: query.named_parameter_values dict

    Dictionary of named SQL parameter values, keyed by parameter name without the leading ``:``.

.. template-var:: query.private bool

    Boolean indicating if this is a private database

.. template-var:: query.query dict

    Dictionary describing the SQL query being executed, with ``sql`` and ``params`` keys.

.. template-var:: query.query_actions callable

    Async callable returning action items for the query menu. Each item is either a link with ``href``, ``label`` and optional ``description`` keys, or a button with ``type: "button"``, ``label``, optional ``description`` and optional ``attrs``. See :ref:`plugin_actions` and :ref:`plugin_hook_query_actions`.

.. template-var:: query.query_page_data dict

    JSON data used by the column statistics dialog on the query page, or ``None`` if it is not available. It is only provided for read-only queries that returned rows, use no magic parameters and are run by an actor who can execute custom SQL. Has ``database`` and ``executeSql`` keys. ``executeSql`` has ``queryUrl`` and ``editorUrl``, a ``query`` with the ``sql``, its ``params`` and ``shownRows``, the number of rows shown on the page, and ``columns``: the result columns with unique ``name`` values and the SQLite storage ``type`` seen in the returned rows (``mixed`` if more than one).

.. template-var:: query.renderer_options dict

    Dictionary mapping output format names to the ``label``, ``description``, ``is_binary`` and ``is_webpage`` options their :ref:`plugin_register_output_renderer` plugin hook set, used by the export dialog.

.. template-var:: query.renderers dict

    Dictionary mapping output format names such as ``json`` to URLs for this query in that format.

.. template-var:: query.save_query_url str

    URL to save the current arbitrary SQL as a query

.. template-var:: query.select_templates list

    List of template names that were considered for this page, with the selected template prefixed by ``*``.

.. template-var:: query.show_hide_hidden str

    Rendered hidden ``<input>`` HTML preserving the current ``_hide_sql`` or ``_show_sql`` state.

.. template-var:: query.show_hide_link str

    The URL to toggle showing/hiding the SQL

.. template-var:: query.show_hide_text str

    The text for the show/hide SQL link

.. template-var:: query.stored_query str

    The name of the stored query if this is a stored query

.. template-var:: query.stored_query_write bool

    Boolean indicating if this is a stored query that allows writes

.. template-var:: query.table_columns dict

    Dictionary mapping table names to lists of column names, used to power SQL autocomplete.

.. template-var:: query.tables list[DatabaseTable]

    List of ``DatabaseTable`` objects describing tables in the database. Each item has ``name``, ``columns``, ``primary_keys``, ``count``, ``count_truncated``, ``hidden``, ``fts_table``, ``foreign_keys`` and ``private`` attributes. ``count_truncated`` is true if ``count`` is a capped lower bound rather than an exact total.

.. template-var:: query.top_query callable

    Async callable that renders the ``top_query`` plugin slot for this query and returns HTML.

.. template-var:: query.top_stored_query callable

    Async callable that renders the ``top_stored_query`` plugin slot for stored queries and returns HTML.

.. template-var:: query.truncated bool

    Boolean indicating if the results were truncated at the ``max_returned_rows`` limit

.. template-var:: query.url_csv str

    URL for CSV export

.. template-var:: query.url_csv_hidden_args list

    List of ``(name, value)`` pairs for hidden form fields used by the CSV export form, preserving the SQL and parameters while forcing ``_size=max``.

.. template-var:: query.url_csv_path str

    Path portion of the CSV export URL

.. template-var:: query.url_tsv_path str

    Path portion of the TSV export URL, which takes the same arguments as CSV, or None if a plugin provides the ``tsv`` format

Table page
----------

The page showing the rows in a table or SQL view, e.g. /fixtures/facetable. Rendered using the ``table.html`` template.

Many of these keys are shared with the :ref:`JSON API <json_api>` for this page.

.. template-var:: table.actions callable

    Async callable returning table or view actions made available by core and plugin hooks. Each item is either a link with ``href``, ``label`` and optional ``description`` keys, or a button with ``type: "button"``, ``label``, optional ``description`` and optional ``attrs``. See :ref:`plugin_actions`, :ref:`plugin_hook_table_actions` and :ref:`plugin_hook_view_actions`.

.. template-var:: table.all_columns list

    List of all column names in the table, regardless of ``_col=`` or ``_nocol=`` filtering.

.. template-var:: table.allow_execute_sql bool

    True if the current actor can execute custom SQL against this database

.. template-var:: table.alternate_url_json str

    URL for the JSON version of this page

.. template-var:: table.clear_filters_url str

    URL for this page with all column filters removed, or None if no column filters are applied. Other arguments such as ``?_search=``, ``?_where=`` and ``?_facet=`` are preserved.

.. template-var:: table.columns list

    List of column names returned by this table, row or query.

.. template-var:: table.count int

    Total count of rows matching these filters

.. template-var:: table.count_sql str

    SQL query string used to calculate the total count for the current table view, including active filters.

.. template-var:: table.count_truncated bool

    True if ``count`` is a capped lower bound rather than an exact total, because Datasette stopped counting after its configured row-count limit.

.. template-var:: table.custom_table_templates list

    List of custom template names considered for rendering table rows, in lookup order.

.. template-var:: table.database str

    Database name

.. template-var:: table.database_color str

    Color assigned to the database

.. template-var:: table.display_columns list

    Column metadata used by the HTML table display. Each item includes ``name``, ``sortable``, ``is_pk``, ``type``, ``notnull``, ``description``, ``column_type``, ``column_type_config`` and ``has_fks`` keys. ``has_fks`` is true when at least one cell in the column is displayed as a link to a foreign key row.

.. template-var:: table.display_rows list

    Rows formatted for the HTML table display. Each row is iterable and contains cell dictionaries with ``column``, ``value``, ``raw`` and ``value_type`` keys; table pages may also provide ``pk_path``, ``row_path`` and ``row_label`` attributes on each row object.

.. template-var:: table.expandable_columns list

    List of foreign key columns that can be expanded with labels. Each item is a ``(foreign_key, label_column)`` pair where ``foreign_key`` is the SQLite foreign key dictionary and ``label_column`` is the label column in the referenced table, its label template if the label combines several columns, or ``None``.

.. template-var:: table.extra_wheres_for_ui list

    Extra where clauses from ``?_where=`` for display in the UI. Each item has ``text`` for the SQL fragment and ``remove_url`` for a URL that removes that fragment.

.. template-var:: table.facet_results dict

    Results of facets calculated against this data. A dictionary with ``results`` and ``timed_out`` keys: ``results`` maps facet names to facet dictionaries with ``name``, ``type``, ``results`` and URL keys, and each facet result item includes ``value``, ``label``, ``count`` and ``toggle_url``.

.. template-var:: table.facets_timed_out list

    List of names of facet calculations that exceeded the facet time limit.

.. template-var:: table.filter_columns list

    List of column names offered by the filter interface, including currently displayed columns and any hidden columns that can still be filtered.

.. template-var:: table.filter_description_en str

    Human readable description of the filters, search and ``?_where=`` clauses applied to the table, for example ``where state = "CA"``, or an empty string if there are none.

.. template-var:: table.filters Filters

    ``Filters`` object used by the HTML table interface. Useful methods include ``filters.human_description_en()``; this is not JSON serializable.

.. template-var:: table.form_hidden_args list

    List of ``(name, value)`` pairs for hidden form fields used by the HTML table interface to preserve current query string options.

.. template-var:: table.human_description_en str

    Human-readable description of the filters

.. template-var:: table.human_description_html str

    ``human_description_en`` as HTML for the table page. Filter values that are keys of rows in other tables are shown as their labels, in ``<span class="filter-pill">`` elements. Resolving this also sets ``filters.value_labels``, the labels for the keys in filters on foreign key columns, which the filter form shows.

.. template-var:: table.is_sortable bool

    True if any of the displayed columns can be used to sort

.. template-var:: table.is_view bool

    Whether this resource is a view instead of a table

.. template-var:: table.m2m_filters dict

    Many-to-many relationships for the HTML filter form: ``relations`` lists the relationships that can be chosen in its column select, each with ``name``, ``value`` (``_m2m.NAME``), ``label``, ``junction``, ``table`` and ``autocomplete_url`` keys, ``rows`` has one ``relation``, ``lookup``, ``value`` and ``label`` for each ``?_m2m.`` filter in the URL, and ``lookups`` lists the ``(lookup, display)`` operators. ``incoming`` lists the tables with a foreign key to this one that can be chosen too, each with ``value`` (``_ref.TABLE.COLUMN``), ``label``, ``table`` and ``column``, ``incoming_rows`` has one ``relation`` and ``value`` for each ``?_ref.`` filter in the URL and ``incoming_lookups`` lists their operators.

.. template-var:: table.metadata dict

    Metadata dictionary for the table, database or stored query. Table and row metadata include a ``columns`` dictionary mapping column names to descriptions; stored query metadata returns the stored query configuration.

.. template-var:: table.next str

    Pagination token for the next page, or None

.. template-var:: table.next_url str

    Full URL for the next page of results, or None if there are no more pages. See :ref:`json_api_pagination`.

.. template-var:: table.page_position dict

    On pages after the first (``?_next=`` is set) a dictionary with ``first_url`` (this page without ``?_next=``), ``count_before_url`` (POST to count the rows before this page), ``after_column`` and ``after_value`` (a description of the pagination cursor). ``None`` on the first page.

.. template-var:: table.primary_keys list

    List of primary key column names for this table, or an empty list if the table has no explicit primary key.

.. template-var:: table.private bool

    Whether this resource is private to the current actor

.. template-var:: table.query dict

    Details of the underlying SQL query as a dictionary with ``sql`` and ``params`` keys.

.. template-var:: table.query_ms float

    Time taken by the SQL queries for this page, in milliseconds

.. template-var:: table.relationship_column_choices dict | None

    For the "Choose columns" dialog: ``choices``, every relationship column that can be shown with ``?_col=``, the shown ones first, each with its ``value``, ``label``, ``via`` and whether it is ``checked``, and ``default``, the values of the columns shown without ``?_col=``.

.. template-var:: table.renderer_options dict

    Dictionary mapping output format names to the ``label``, ``description``, ``is_binary`` and ``is_webpage`` options their :ref:`plugin_register_output_renderer` plugin hook set, used by the export dialog.

.. template-var:: table.renderers dict

    Dictionary mapping output format names such as ``json`` or plugin-provided renderer names to URLs for this data in that format.

.. template-var:: table.row_mutation_ui bool

    True if the current actor can edit or delete rows in this table, which enables the row edit/delete JavaScript UI

.. template-var:: table.rows list

    The rows for this page, as a list of dictionaries mapping column name to raw value.

.. template-var:: table.search str

    The current full-text search from ``?_search=``, or an empty string

.. template-var:: table.select_templates list

    List of template names that were considered for this page, with the selected template prefixed by ``*``.

.. template-var:: table.set_column_type_ui dict

    Information needed to build an interface for assigning column types, or ``None`` if unavailable. When present it has ``path`` and ``columns`` keys; ``columns`` maps column names to ``current`` and ``options`` values.

.. template-var:: table.set_label_column_ui dict

    Information needed to build an interface for setting the table's :ref:`label column <table_configuration_label_column>`, or ``None`` if unavailable.

.. template-var:: table.settings dict

    Dictionary of Datasette's current settings, keyed by setting name.

.. template-var:: table.sort str

    Column the page is sorted by, or None

.. template-var:: table.sort_desc str

    Column the page is sorted by in descending order, or None

.. template-var:: table.sort_description_en str

    Human readable description of the sort order, for example ``sorted by name descending``, or an empty string if no sort order was specified.

.. template-var:: table.sortable_columns list

    Names of columns that can be used to sort this table, including hidden columns.

.. template-var:: table.sorted_facet_results list

    Facet result dictionaries sorted for display. Each item has the same shape as an entry from ``facet_results['results']``.

.. template-var:: table.suggested_facets list

    Suggestions for facets that might return interesting results. Each item is a dictionary with ``name`` and ``toggle_url`` keys, and may include extra keys such as ``type`` or ``label`` depending on the facet class.

.. template-var:: table.supports_search bool

    True if this table has full-text search configured

.. template-var:: table.table str

    Table name

.. template-var:: table.table_alter_ui dict

    Information needed to enable the alter table UI, or ``None`` if altering this table is not available to the current actor. When present it has ``path``, ``tableName``, ``columns``, ``primaryKeys``, ``columnTypes``, ``defaultExpressions`` and ``foreignKeyTargetsPath`` keys, plus ``m2mPath``, the :ref:`many-to-many relationships API <M2MRelationshipsView>` for the table, ``m2mTableSearchPath``, the :ref:`jump API <JumpView>` URL that the Relationships section searches the database's tables with, and optional ``customColumnTypes`` and ``dropPath`` keys.

.. template-var:: table.table_bulk_delete_ui dict

    Information needed to enable the bulk delete UI, or ``None`` if bulk deleting from this table is not available to the current actor.

.. template-var:: table.table_bulk_undo_ui dict

    Top-of-stack active undoable bulk operation for this table, or ``None`` if none is currently available.

.. template-var:: table.table_bulk_update_ui dict

    Information needed to enable the bulk update UI, or ``None`` if bulk updating this table is not available to the current actor.

.. template-var:: table.table_columns list

    Every column of the HTML table, in order: the table's own columns, its many-to-many relationships and the tables with an indexed foreign key that points at it, mixed in the order ``?_col=`` gives. Each column has a ``kind`` - ``col``, ``m2m`` or ``ref`` - its ``?_col=`` ``value``, a ``label`` and ``via``, such as ``people`` and ``via movie_actors``, and its ``header``: the display column, or the relationship. Each display row gets a matching ``table_cells`` list of ``kind`` and ``cell``.

.. template-var:: table.table_definition str

    SQL definition for this table

.. template-var:: table.table_insert_ui dict

    Information needed to enable the row insertion UI, or ``None`` if row insertion is not available to the current actor. When present it has ``path``, ``tableName``, ``columns``, ``bulkColumns``, ``primaryKeys``, ``maxInsertRows`` and ``maxPostBodyBytes`` keys, plus optional ``upsertPath`` if the current actor has permission to update rows. ``columns`` lists columns for the single-row insert form, while ``bulkColumns`` lists columns for the bulk insert form. Each column includes ``name``, ``sqlite_type``, ``notnull``, ``default``, ``has_default``, ``is_pk``, ``is_auto_pk``, ``value_kind`` and ``column_type`` keys.

.. template-var:: table.table_page_data dict

    JSON data used by JavaScript on the table page. Includes ``database``, ``table`` and ``tableUrl``, plus optional ``foreignKeys`` mapping column names to autocomplete URLs, optional ``insertRow`` data, optional ``alterTable`` data, optional ``extractColumns`` data and optional ``executeSql`` data with ``queryUrl`` and ``editorUrl`` keys, present if the current actor can execute custom SQL against this database. ``executeSql`` also has a ``columns`` list of every column in the table with its ``name`` and declared ``type``, and an optional ``filter`` key with the ``where`` clause, ``params`` and human readable ``description`` of the filters currently applied to the table.

.. template-var:: table.table_undo_backup_info dict

    Expiry details when viewing an active ``__undo_*`` backup table, or ``None`` for ordinary tables.

.. template-var:: table.top_table callable

    Async callable that renders the ``top_table`` plugin slot for this table or view and returns HTML.

.. template-var:: table.url_csv str

    URL for the CSV export of this page

.. template-var:: table.url_csv_hidden_args list

    List of ``(name, value)`` pairs for hidden form fields used by the CSV export form, preserving current filters and any ``?_next=`` pagination cursor while forcing ``_size=max``.

.. template-var:: table.url_csv_path str

    Path portion of the CSV export URL

.. template-var:: table.url_tsv_path str

    Path portion of the TSV export URL, which takes the same arguments as CSV, or None if a plugin provides the ``tsv`` format

.. template-var:: table.view_definition str

    SQL definition for this view

Row page
--------

The page showing an individual row, e.g. /fixtures/facetable/1. Rendered using the ``row.html`` template.

Many of these keys are shared with the :ref:`JSON API <json_api>` for this page.

.. template-var:: row.alternate_url_json str

    URL for the JSON version of this page

.. template-var:: row.columns list

    List of column names returned by this table, row or query.

.. template-var:: row.custom_table_templates list

    Custom template names that were considered for displaying this row's table, in lookup order.

.. template-var:: row.database str

    Database name

.. template-var:: row.database_color str

    Color assigned to the database

.. template-var:: row.display_columns list

    Column metadata used by the HTML table display. Each item includes ``name``, ``sortable``, ``is_pk``, ``type``, ``notnull``, ``description``, ``column_type``, ``column_type_config`` and ``has_fks`` keys. ``has_fks`` is true when at least one cell in the column is displayed as a link to a foreign key row.

.. template-var:: row.display_rows list

    Rows formatted for the HTML table display. Each row is iterable and contains cell dictionaries with ``column``, ``value``, ``raw`` and ``value_type`` keys.

.. template-var:: row.foreign_key_tables list

    List of tables that link to this row using foreign keys. Each item includes the foreign key fields plus ``count`` for matching rows, ``count_capped`` and ``link`` for the filtered table URL. Each ``count`` stops at 10,000, with ``count_capped`` set to ``true`` if there are more. The counts are subject to the :ref:`setting_facet_time_limit_ms` time limit: if that is exceeded every ``count`` is ``null``.

.. template-var:: row.metadata dict

    Metadata dictionary for the table, database or stored query. Table and row metadata include a ``columns`` dictionary mapping column names to descriptions; stored query metadata returns the stored query configuration.

.. template-var:: row.primary_key_values list

    Values of the primary keys for this row, decoded from the URL. Most are strings. A binary value is ``bytes``, and a number in a primary key column with no declared type is an ``int`` or ``float``. Use the ``key_value_display`` filter to show one.

.. template-var:: row.primary_keys list

    List of primary key column names for this table, or an empty list if the table has no explicit primary key.

.. template-var:: row.private bool

    Whether this resource is private to the current actor

.. template-var:: row.query_ms float

    Time taken by the SQL queries for this page, in milliseconds

.. template-var:: row.related_rows dict

    The "Related rows" section: ``sections``, the many-to-many relationships and then the tables with rows that point at this one through a foreign key, leaving out the junction tables of those relationships, and ``empty_names``, the tables with no rows that point here, as names for a sentence, with ``(column)`` added for a table that points here through more than one column. Every section has ``kind`` (``m2m`` or ``ref``), ``label``, ``via``, ``via_url``, ``total_text``, ``total_url`` and the rendered pills as ``html``. A many-to-many section also has ``name``, ``junction``, ``table``, ``can_add``, ``can_remove``, ``can_update``, ``write_path_template``, ``row_path`` and ``entry`` (the row's entry from the ``m2m`` extra), and a table that points here has ``table`` and ``column``.

.. template-var:: row.renderer_options dict

    Dictionary mapping output format names to the ``label``, ``description``, ``is_binary`` and ``is_webpage`` options their :ref:`plugin_register_output_renderer` plugin hook set, used by the export dialog.

.. template-var:: row.renderers dict

    Dictionary mapping output format names such as ``json`` to URLs for this row in that format.

.. template-var:: row.row_actions list

    Row actions made available by core and plugin hooks. Each item is either a link with ``href``, ``label`` and optional ``description`` keys, or a button with ``type: "button"``, ``label``, optional ``description`` and optional ``attrs``. See :ref:`plugin_actions` and :ref:`plugin_hook_row_actions`.

.. template-var:: row.row_mutation_ui bool

    True if the row edit/delete JavaScript UI should be enabled

.. template-var:: row.rows list

    A single-item list containing this row as a dictionary mapping column name to raw value.

.. template-var:: row.select_templates list

    List of template names that were considered for this page, with the selected template prefixed by ``*``.

.. template-var:: row.settings dict

    Dictionary of Datasette's current settings, keyed by setting name.

.. template-var:: row.table str

    Table name

.. template-var:: row.table_page_data dict

    JSON data used by JavaScript on the row page. Includes ``database``, ``table`` and ``tableUrl``, plus optional ``foreignKeys`` mapping column names to autocomplete URLs.

.. template-var:: row.top_row callable

    Async callable that renders the ``top_row`` plugin slot for this row and returns HTML.

.. template-var:: row.url_csv str

    URL for the CSV export of this page

.. template-var:: row.url_csv_hidden_args list

    List of ``(name, value)`` pairs for hidden form fields used by the CSV export form, preserving current options.

.. template-var:: row.url_csv_path str

    Path portion of the CSV export URL

.. template-var:: row.url_tsv_path str

    Path portion of the TSV export URL, which takes the same arguments as CSV, or None if a plugin provides the ``tsv`` format

Query list page
---------------

The list of stored queries, at ``/-/queries`` for every database and ``/<database>/-/queries`` for one database. Rendered using the ``query_list.html`` template.

.. template-var:: query_list.actor_id str | None

    ID of the current actor, or None

.. template-var:: query_list.all_queries_href str | None

    URL of the list covering every database, keeping the current search and filters

.. template-var:: query_list.alternate_url_json str

    URL of the JSON version of this page

.. template-var:: query_list.database str | None

    Name of the database the list is for, or None for the list covering every database

.. template-var:: query_list.database_chips list[dict]

    Links for switching between databases, each with ``name``, ``count``, ``color``, ``selected`` and ``href`` keys. Empty if fewer than two databases have queries

.. template-var:: query_list.database_color str | None

    Color assigned to the database, or None

.. template-var:: query_list.facets list[dict]

    Filters shown next to the list. Each has a ``title`` and a list of ``items``, each with ``label``, ``count``, ``href`` (to toggle the filter, or None) and ``active`` keys

.. template-var:: query_list.filters dict

    The current values of the ``q``, ``is_write``, ``is_private``, ``source`` and ``owner_id`` query string arguments, as strings that are empty if not set

.. template-var:: query_list.next str | None

    Pagination token for the next page, or None

.. template-var:: query_list.next_url str | None

    URL of the next page of queries, or None

.. template-var:: query_list.queries list[StoredQuery]

    The stored queries on this page that the actor can see. Each has ``database``, ``name``, ``sql``, ``title``, ``description``, ``description_html``, ``parameters``, ``is_write``, ``is_private``, ``is_trusted``, ``source`` and ``owner_id`` attributes

.. template-var:: query_list.query_list_path str

    Path to this list without its query string, used as the action for the search form

.. template-var:: query_list.query_parameters dict

    Dictionary mapping ``(database, name)`` tuples to the list of named parameters for that query

.. template-var:: query_list.select_templates list[str]

    The template names Datasette considered, with an asterisk next to the one that was used

.. template-var:: query_list.start int

    Number of queries on earlier pages, used to display the position of this page

.. template-var:: query_list.total int

    Number of queries matching the current search and filters, across all pages

Query create page
-----------------

The form for saving a new stored query, at ``/<database>/-/queries/store``. Rendered using the ``query_create.html`` template.

.. template-var:: query_create.analysis_error str | None

    Error message if the SQL could not be analyzed, for example because it is not valid, otherwise None

.. template-var:: query_create.analysis_is_write bool

    True if the SQL writes to the database

.. template-var:: query_create.analysis_rows list[dict]

    The operations the SQL would perform, one per table it reads or writes. Each has ``operation``, ``database``, ``table``, ``required_permission``, ``message``, ``source`` and ``allowed`` keys. ``allowed`` is False if the actor may not perform that operation, and None for operations that need no permission check

.. template-var:: query_create.can_trust bool

    True if the actor has the ``trust-query`` permission, so the trusted checkbox should be shown

.. template-var:: query_create.database str

    Database name

.. template-var:: query_create.database_color str

    Color assigned to the database

.. template-var:: query_create.description str

    The description entered for the query

.. template-var:: query_create.has_sql bool

    True if any SQL has been entered

.. template-var:: query_create.is_private bool

    True if the private checkbox should be checked

.. template-var:: query_create.is_trusted bool

    True if the trusted checkbox should be checked

.. template-var:: query_create.name str

    The name entered for the query, used in its URL

.. template-var:: query_create.save_disabled bool

    True if the query cannot be saved, because there is no SQL, it could not be analyzed or the actor lacks a permission it needs

.. template-var:: query_create.select_templates list[str]

    The template names Datasette considered, with an asterisk next to the one that was used

.. template-var:: query_create.sql str

    The SQL for the query

.. template-var:: query_create.title str

    The title entered for the query

Query edit page
---------------

The form for editing a stored query, at ``/<database>/<query>/-/edit``. Rendered using the ``query_edit.html`` template.

.. template-var:: query_edit.analysis_error str | None

    Error message if the SQL could not be analyzed, for example because it is not valid, otherwise None

.. template-var:: query_edit.analysis_is_write bool

    True if the SQL writes to the database

.. template-var:: query_edit.analysis_rows list[dict]

    The operations the SQL would perform, one per table it reads or writes. Each has ``operation``, ``database``, ``table``, ``required_permission``, ``message``, ``source`` and ``allowed`` keys. ``allowed`` is False if the actor may not perform that operation, and None for operations that need no permission check

.. template-var:: query_edit.can_trust bool

    True if the actor has the ``trust-query`` permission, so the trusted checkbox should be shown

.. template-var:: query_edit.database str

    Database name

.. template-var:: query_edit.database_color str

    Color assigned to the database

.. template-var:: query_edit.description str

    The description of the query, or an empty string

.. template-var:: query_edit.has_sql bool

    True if any SQL has been entered

.. template-var:: query_edit.is_private bool

    True if the private checkbox should be checked

.. template-var:: query_edit.is_trusted bool

    True if the trusted checkbox should be checked

.. template-var:: query_edit.name str

    Name of the query being edited

.. template-var:: query_edit.query_url str

    URL of the page for the query

.. template-var:: query_edit.save_disabled bool

    True if the query cannot be saved, because there is no SQL, it could not be analyzed or the actor lacks a permission it needs

.. template-var:: query_edit.select_templates list[str]

    The template names Datasette considered, with an asterisk next to the one that was used

.. template-var:: query_edit.sql str

    The SQL for the query

.. template-var:: query_edit.title str

    The title of the query, or an empty string

Query delete page
-----------------

The page asking for confirmation before deleting a stored query, at ``/<database>/<query>/-/delete``. Rendered using the ``query_delete.html`` template.

.. template-var:: query_delete.database str

    Database name

.. template-var:: query_delete.database_color str

    Color assigned to the database

.. template-var:: query_delete.query dict

    The query to be deleted, a dictionary with keys including ``name``, ``sql``, ``title``, ``description``, ``is_write``, ``is_private`` and ``owner_id``

.. template-var:: query_delete.query_url str

    URL of the page for the query

.. template-var:: query_delete.select_templates list[str]

    The template names Datasette considered, with an asterisk next to the one that was used

Execute write page
------------------

The form for running SQL that writes to a database, at ``/<database>/-/execute-write``. Rendered using the ``execute_write.html`` template.

.. template-var:: execute_write.analysis_error str | None

    Error message if the SQL could not be analyzed or is not a write, otherwise None

.. template-var:: execute_write.analysis_rows list[dict]

    The operations the SQL would perform, one per table it reads or writes. Each has ``operation``, ``database``, ``table``, ``required_permission``, ``message``, ``source`` and ``allowed`` keys. ``allowed`` is False if the actor may not perform that operation

.. template-var:: execute_write.database str

    Database name

.. template-var:: execute_write.database_color str

    Color assigned to the database

.. template-var:: execute_write.execute_disabled bool

    True if the SQL cannot be executed as it stands

.. template-var:: execute_write.execute_disabled_reason str | None

    Why the SQL cannot be executed, or None if it can or if that reason is already displayed as the error for this request

.. template-var:: execute_write.execute_write_columns list[str]

    Names of the columns of the returned rows

.. template-var:: execute_write.execute_write_display_rows list

    The returned rows, formatted for display in the same way as ``display_rows`` on the query page

.. template-var:: execute_write.execute_write_returns_rows bool

    True if the executed SQL returned rows, for example by using ``RETURNING``

.. template-var:: execute_write.execute_write_truncated bool

    True if more rows were returned than are displayed

.. template-var:: execute_write.execution_links list[dict]

    Links to show after the SQL was executed, such as to a row that was inserted. Each has ``href`` and ``label`` keys

.. template-var:: execute_write.execution_message str | None

    Message describing the result of executing the SQL, or None if nothing has been executed

.. template-var:: execute_write.execution_ok bool | None

    True if the SQL was executed, False if it failed and None if nothing has been executed

.. template-var:: execute_write.parameter_names list[str]

    Names of the ``:named`` parameters found in the SQL

.. template-var:: execute_write.parameter_values dict

    Dictionary mapping parameter names to the values that were submitted for them

.. template-var:: execute_write.save_query_base_url str | None

    URL of the form for saving a stored query without any SQL filled in, or None if the actor cannot save queries

.. template-var:: execute_write.save_query_url str | None

    URL for saving this SQL as a stored query, or None if the actor cannot do that or the SQL cannot be executed

.. template-var:: execute_write.select_templates list[str]

    The template names Datasette considered, with an asterisk next to the one that was used

.. template-var:: execute_write.sql str

    The SQL in the editor

.. template-var:: execute_write.sql_parameter_name_prefix str

    Prefix added to the name of each parameter to make the name of its form field

.. template-var:: execute_write.table_columns dict

    Dictionary mapping the name of each table and view in the database to a list of its column names, used for autocomplete in the editor

.. template-var:: execute_write.write_create_table_template_sql str | None

    Example ``CREATE TABLE`` SQL, or None if the actor cannot create tables

.. template-var:: execute_write.write_template_operations list[dict]

    The operations that have example SQL for at least one table, each with ``name`` and ``label`` keys

.. template-var:: execute_write.write_template_tables dict

    Tables the actor can write to. Maps each table name to a dictionary with a ``templates`` key, itself a dictionary mapping an operation such as ``insert`` to example SQL for that operation

Schema page
-----------

The schema pages: ``/-/schema`` for every database, ``/<database>/-/schema`` for one database and ``/<database>/<table>/-/schema`` for one table. Rendered using the ``schema.html`` template.

.. template-var:: schema.is_instance bool

    True on the page showing the schema of every database

.. template-var:: schema.schemas list[dict]

    One dictionary per database, with ``database`` (its name) and ``schema`` (the SQL that creates the tables and views the actor can see). The table page has a single item holding the SQL for just that table

.. template-var:: schema.select_templates list[str]

    The template names Datasette considered, with an asterisk next to the one that was used

.. template-var:: schema.table_name str | None

    Name of the table on the page for a single table, or None

Create token page
-----------------

The form for creating an API token, at ``/-/create-token``. Rendered using the ``create_token.html`` template.

.. template-var:: create_token.actions list[dict]

    Every action, as dictionaries with ``name``, ``description``, ``scope`` (the most specific thing the action can be restricted to: ``instance``, ``database``, ``table``, ``query``, or ``child`` for some other kind of resource inside a database) and ``also_requires`` (the name of another action this one needs, or None) keys

.. template-var:: create_token.all_actions list[str]

    Names of every action, which the token can be restricted to across the whole instance

.. template-var:: create_token.child_actions list[str]

    Names of the actions that can be restricted to a specific table or other resource in a database

.. template-var:: create_token.database_actions list[str]

    Names of the actions that can be restricted to a specific database

.. template-var:: create_token.database_with_tables list[dict]

    The databases the actor can see. Each has ``name``, ``encoded`` (the name encoded for use in a form field), ``tables`` and ``queries``, lists of dictionaries with ``name`` and ``encoded`` keys for the tables and stored queries the actor can see

.. template-var:: create_token.errors list[str]

    Error messages from validating the submitted form

.. template-var:: create_token.example_url str | None

    Absolute URL of the ``/-/actor.json`` page, for an example of using the token

.. template-var:: create_token.form dict

    The submitted form values, used to fill the form in again after an error

.. template-var:: create_token.select_templates list[str]

    The template names Datasette considered, with an asterisk next to the one that was used

.. template-var:: create_token.token str | None

    The token that was created, or None if the form has not been successfully submitted

.. template-var:: create_token.token_access list[dict] | None

    What the token that was created is restricted to, or None if it has every permission of the actor that created it. Each item has ``actions``, a list of action descriptions, and a ``label`` naming the database or ``database / table`` they apply to, or None if they apply everywhere

.. template-var:: create_token.token_bits dict | None

    The decoded contents of the token that was created, or None

.. template-var:: create_token.token_expires str | None

    When the token that was created expires, as an ISO 8601 UTC timestamp, or None if it never expires

API explorer page
-----------------

The API explorer, a tool for trying out the JSON API, at ``/-/api``. Rendered using the ``api_explorer.html`` template.

.. template-var:: api_explorer.actions list[dict]

    Every registered action, each with ``name``, ``abbr`` and ``description`` keys. Used to describe the restrictions of an API token that is pasted into the page

.. template-var:: api_explorer.allow_signed_tokens bool

    Whether to offer the API token option under Send as

.. template-var:: api_explorer.api_path Callable

    Function that takes one of those endpoints and returns the URL of the API explorer with the form filled in for it

.. template-var:: api_explorer.databases list[str]

    Names of the databases the actor can see

.. template-var:: api_explorer.groups list[dict]

    The API endpoints for the target, as a list of groups with ``title`` and ``endpoints`` keys. Each endpoint has ``method``, ``path``, ``title``, ``description``, ``actions`` (the names of the actions it needs permission for), ``allowed`` (whether the actor has them), ``docs`` (a page and anchor in the Datasette documentation) and, for endpoints that take one, ``json`` holding an example request body. Every endpoint is included whether or not the actor is allowed to use it, apart from write APIs for immutable databases

.. template-var:: api_explorer.private bool

    True if anonymous users cannot view this instance

.. template-var:: api_explorer.select_templates list[str]

    The template names Datasette considered, with an asterisk next to the one that was used

.. template-var:: api_explorer.target dict

    What the page is showing the API endpoints of: the whole instance, or the database, table, view or stored query chosen with ``?database=``, ``?table=`` and ``?query=``. Has ``kind`` (``instance``, ``database``, ``table``, ``view`` or ``query``), ``database``, ``name``, ``label`` and ``url`` keys

.. template-var:: api_explorer.target_error str | None

    Why nothing is shown, such as ``Table not found``, if the database, table or query does not exist or the actor cannot see it. Otherwise None

Logout page
-----------

The page asking the actor to confirm that they want to log out, at ``/-/logout``. It has no variables of its own - the actor is the ``actor`` variable available on every page. Rendered using the ``logout.html`` template.

.. template-var:: logout.select_templates list[str]

    The template names Datasette considered, with an asterisk next to the one that was used

JSON data pages
---------------

The pages that display JSON describing the instance, such as ``/-/versions``, ``/-/plugins``, ``/-/settings``, ``/-/config``, ``/-/databases``, ``/-/threads`` and ``/-/actor``. ``/-/actions`` uses the same variables with the ``debug_actions.html`` template. Rendered using the ``show_json.html`` template.

.. template-var:: json_data.alternate_url_json str

    URL of the JSON version of this page

.. template-var:: json_data.data dict | list

    The data for this page, as returned by its JSON API

.. template-var:: json_data.data_json str

    That data as a string of indented JSON

.. template-var:: json_data.filename str

    Name of the JSON file for this page, such as ``versions.json``, used as the page title

.. template-var:: json_data.has_debug_permission bool

    True if this page requires the ``permissions-debug`` permission, in which case links to the other permission debugging tools are shown

.. template-var:: json_data.select_templates list[str]

    The template names Datasette considered, with an asterisk next to the one that was used

Error page
----------

The page shown for an error, such as a 404 or a 500. Datasette looks for a template named after the status code first, so ``404.html`` can be used to customize just that error. Rendered using the ``error.html`` template.

Error pages other than the 403 permission denied page are rendered without most of the variables that are available on every page - only ``urls`` and ``menu_links`` are provided. Errors raised by plugins can include additional variables of their own.

.. template-var:: error.error str

    The error message

.. template-var:: error.status int

    The HTTP status code, for example ``404``

.. template-var:: error.title str | None

    Title for the page, or None to use the default of ``Error`` followed by the status code

CSRF error page
---------------

The page shown when a form submission is rejected by Datasette's CSRF protection. Rendered using the ``csrf_error.html`` template.

.. template-var:: csrf_error.reason str

    Technical explanation of why the request was rejected, intended for developers

.. _template_context_debugging_tools:

Debugging tools
---------------

These pages are tools for debugging a Datasette instance. Their variables are documented here for reference but are **not** part of the stable contract described at the top of this page: they may change or be removed in any release.

Autocomplete debug page
~~~~~~~~~~~~~~~~~~~~~~~

A tool for trying out the autocomplete for the rows of a table, at ``/-/debug/autocomplete``. Rendered using the ``debug_autocomplete.html`` template.

.. template-var:: autocomplete_debug.autocomplete_url str | None

    URL of the autocomplete API for the table, or None if no table has been selected

.. template-var:: autocomplete_debug.database_name str | None

    Name of the database from ``?database=``, or None

.. template-var:: autocomplete_debug.error str | None

    Error message if the database or table could not be found, otherwise None

.. template-var:: autocomplete_debug.label_column str | None

    The label column for the table, which autocomplete searches against, or None

.. template-var:: autocomplete_debug.reached_scan_limit bool

    True if the search for suggestions stopped because it reached its limit of 100 tables

.. template-var:: autocomplete_debug.scanned int

    Number of tables examined while looking for suggestions

.. template-var:: autocomplete_debug.select_templates list[str]

    The template names Datasette considered, with an asterisk next to the one that was used

.. template-var:: autocomplete_debug.suggestions list[dict]

    Up to five tables with a label column to try, shown if no table has been selected. Each has ``database``, ``table``, ``label_column`` and ``url`` keys

.. template-var:: autocomplete_debug.table_name str | None

    Name of the table from ``?table=``, or None

Permissions debug page
~~~~~~~~~~~~~~~~~~~~~~

The permissions playground at ``/-/permissions``, which lists recent permission checks and has a form for testing a permission check against any actor. Rendered using the ``debug_permissions_playground.html`` template.

.. template-var:: permissions_debug.collapse_duplicates bool

    Whether identical checks within each request are shown once with a count

.. template-var:: permissions_debug.filter str

    Which checks are listed, from ``?filter=``: ``all``, ``exclude-yours`` or ``only-yours``

.. template-var:: permissions_debug.has_debug_permission bool

    True if the actor has the ``permissions-debug`` permission, in which case links to the other permission debugging tools are shown

.. template-var:: permissions_debug.permission_checks list

    Recent permission checks matching the filters, before collapsing duplicates. Each has ``when``, ``actor``, ``action``, ``parent``, ``child``, ``result`` and ``used`` attributes. ``result`` records whether the check passed and ``used`` records whether the caller used that permission

.. template-var:: permissions_debug.permissions list[dict]

    Every registered action, each with ``name``, ``abbr``, ``description``, ``takes_parent`` and ``takes_child`` keys

.. template-var:: permissions_debug.request_groups list[dict] | None

    Requests with matching checks, newest first, or ``None`` for the flat list. Each group has request metadata, including ``actor_id`` and the ``token_actor`` dictionary if a token was used, result counts and ``rows`` of (check, count) pairs. Checks outside requests have no request metadata.

.. template-var:: permissions_debug.result_counts dict[str, int]

    Number of checks in each result filter for the selected actors

.. template-var:: permissions_debug.result_filter str

    The selected ``?result=`` filter, one of ``all``, ``used``, ``checked`` or ``denied``

.. template-var:: permissions_debug.select_templates list[str]

    The template names Datasette considered, with an asterisk next to the one that was used

.. template-var:: permissions_debug.token_url Callable

    Call ``token_url(actor)`` with an actor dictionary to get the URL of a token the current viewer can inspect, or ``None`` if no link is available

Allowed resources page
~~~~~~~~~~~~~~~~~~~~~~

A tool for listing the resources the current actor can access for a given action, at ``/-/allowed``. Rendered using the ``debug_allowed.html`` template.

.. template-var:: allowed_resources.has_debug_permission bool

    True if the actor has the ``permissions-debug`` permission, in which case links to the other permission debugging tools are shown

.. template-var:: allowed_resources.select_templates list[str]

    The template names Datasette considered, with an asterisk next to the one that was used

.. template-var:: allowed_resources.supported_actions list[str]

    Names of every registered action, with the most commonly used ones first

Permission rules page
~~~~~~~~~~~~~~~~~~~~~

A tool for viewing the permission rules that apply to the current actor for a given action, at ``/-/rules``. Rendered using the ``debug_rules.html`` template.

.. template-var:: permission_rules.has_debug_permission bool

    True if the actor has the ``permissions-debug`` permission, in which case links to the other permission debugging tools are shown

.. template-var:: permission_rules.select_templates list[str]

    The template names Datasette considered, with an asterisk next to the one that was used

.. template-var:: permission_rules.sorted_actions list[str]

    Names of every registered action, in alphabetical order

Permission check page
~~~~~~~~~~~~~~~~~~~~~

A tool for testing whether an actor can perform an action against a resource, with an explanation of the result, at ``/-/check``. Rendered using the ``debug_check.html`` template.

.. template-var:: permission_check.actions list[dict]

    Every registered action in alphabetical order, each with ``name``, ``description``, ``takes_parent``, ``takes_child`` and ``also_requires`` keys

.. template-var:: permission_check.actor_json str

    JSON for the actor to test, from ``?actor=`` or otherwise the current actor

.. template-var:: permission_check.has_debug_permission bool

    True if the actor has the ``permissions-debug`` permission, in which case links to the other permission debugging tools are shown

.. template-var:: permission_check.select_templates list[str]

    The template names Datasette considered, with an asterisk next to the one that was used

Allow debug page
~~~~~~~~~~~~~~~~

A tool for testing an actor against an ``allow`` block, at ``/-/allow-debug``. Rendered using the ``allow_debug.html`` template.

.. template-var:: allow_debug.actor_input str

    JSON for the actor to test, from ``?actor=``

.. template-var:: allow_debug.allow_input str

    JSON for the allow block to test, from ``?allow=``

.. template-var:: allow_debug.error str

    Error messages for input that was not valid JSON, or an empty string

.. template-var:: allow_debug.has_debug_permission bool

    True if the actor has the ``permissions-debug`` permission, in which case links to the other permission debugging tools are shown

.. template-var:: allow_debug.result str | None

    ``"True"`` if the actor matches the allow block, ``"False"`` if it does not, or None if either input was not valid JSON

.. template-var:: allow_debug.select_templates list[str]

    The template names Datasette considered, with an asterisk next to the one that was used

Messages debug page
~~~~~~~~~~~~~~~~~~~

A tool for setting a message to be shown on the next page, at ``/-/messages``. It has no variables of its own. Rendered using the ``messages_debug.html`` template.

.. template-var:: messages_debug.select_templates list[str]

    The template names Datasette considered, with an asterisk next to the one that was used

.. [[[end]]]
