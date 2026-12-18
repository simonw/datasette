.. _json_api:

JSON API
========

Datasette provides a JSON API for your SQLite databases. Anything you can do
through the Datasette user interface can also be accessed as JSON via the API.

To access the API for a page, either click on the ``.json`` link on that page or
edit the URL and add a ``.json`` extension to it.

.. _json_api_stability:

API stability
-------------

Datasette 1.0 makes a stability promise for its JSON API: the endpoints,
parameters and response keys documented here and on the pages this
documentation links to will not change in backwards-incompatible ways for
the duration of the 1.x release series.

Stability means:

- Documented endpoints will keep their URLs, methods, parameters and
  permission requirements.
- Documented response keys will keep their names and types. New keys may be
  **added** in any release - clients should ignore keys they do not
  recognize.
- The documented ``?_extra=`` names, ``?_shape=`` values and
  :ref:`column filter operators <table_arguments>` are stable.
- Pagination tokens - the ``"next"`` key and ``?_next=`` parameter - are
  **opaque strings**. Pass them back exactly as you received them; their
  internal structure is not part of the API and can change at any time.
- The :ref:`standard error format <json_api_errors>` and the
  :ref:`API token format and restriction semantics <CreateTokenView>` are
  stable, including the action abbreviations stored inside signed tokens.

Some JSON endpoints are **exempt** from this promise:

- Endpoints that are not documented include this marker key in their
  responses and can change at any time::

      "unstable": "This API is not part of Datasette's stable interface and may change at any time"

  This currently covers the instance homepage (``/.json``), the stored
  query ``analyze``/``store``/``definition`` endpoints, ``/-/query/parameters``,
  ``/-/execute-write/analyze`` and the JSON returned by the ``/-/permissions``
  debug playground.
- Debug and support endpoints are documented so you can use them, but their
  JSON shapes are not frozen: :ref:`/-/threads <JsonDataView_threads>`,
  :ref:`/-/tasks <JsonDataView_tasks>`,
  :ref:`/-/actions <JsonDataView_actions>`,
  the :ref:`permission debug endpoints <PermissionsDebugView>`
  (``/-/allowed``, ``/-/rules``, ``/-/check``), the
  :ref:`table autocomplete endpoint <TableAutocompleteView>` and the
  :ref:`column values endpoint <TableColumnValuesView>`.
- Response keys explicitly labeled as unstable in this documentation, such
  as the ``"analysis"`` block returned by :ref:`execute-write <ExecuteWriteView>`
  and the ``debug`` and ``request`` extras.

.. _json_api_default:

Default representation
----------------------

The default JSON representation of data from a SQLite table or custom query
looks like this:

.. code-block:: json

    {
      "ok": true,
      "rows": [
        {
          "id": 3,
          "name": "Detroit"
        },
        {
          "id": 2,
          "name": "Los Angeles"
        },
        {
          "id": 4,
          "name": "Memnonia"
        },
        {
          "id": 1,
          "name": "San Francisco"
        }
      ],
      "truncated": false
    }

``"ok"`` is always ``true`` if an error did not occur. Every Datasette JSON endpoint that returns an object includes this key on success.

The ``"rows"`` key is a list of objects, each one representing a row.

The ``"truncated"`` key lets you know if the query was truncated. This can happen if a SQL query returns more than 1,000 results (or the :ref:`setting_max_returned_rows` setting). Query responses also return this as a ``Datasette-Truncated: true`` or ``Datasette-Truncated: false`` HTTP header, in JSON and in every other format - see :ref:`csv_export_truncated`.

For table pages, two additional keys are present: ``"next"``, an opaque token that can be used to retrieve the next page using ``?_next=TOKEN``, and ``"next_url"``, the full URL of that next page. Both are ``null`` on the final page. See :ref:`json_api_pagination`.

.. _json_api_errors:

Error responses
---------------

Every JSON error response from Datasette uses the same format:

.. code-block:: json

    {
        "ok": false,
        "error": "Table not found",
        "errors": [
            "Table not found"
        ],
        "status": 404
    }

- ``"ok"`` is always ``false`` for an error.
- ``"errors"`` is a list of one or more error message strings. Endpoints that
  validate multiple things at once - such as the :ref:`insert API <TableInsertView>` -
  may return several messages here.
- ``"error"`` is all of those messages joined with ``"; "``, for
  convenience when displaying a single string.
- ``"status"`` matches the HTTP status code of the response.

Some endpoints add extra context keys. For example, a SQL error from a
:ref:`custom query <json_api_custom_sql>` also includes the empty
``"rows"`` and ``"truncated"`` keys of the response it was unable to
produce.

Errors handled by Datasette's exception and permission handlers use this
format when the URL ends in ``.json`` or the request sends an
``Accept: application/json`` or ``Content-Type: application/json`` header.
Without one of these signals, an error on an HTML page is rendered as HTML.
Errors on explicit ``.csv`` URLs remain plain text, regardless of headers.

.. _json_api_custom_sql:

Executing custom SQL
--------------------

Actors with the :ref:`actions_execute_sql` permission can execute read-only SQL against a database using ``/-/query.json``:

::

    GET /<database>/-/query.json?sql=select+*+from+dogs

Values for named SQL parameters can be provided as additional query string parameters:

::

    GET /<database>/-/query.json?sql=select+*+from+dogs+where+name=:name&name=Cleo

The response uses the same default representation described above.

.. _json_api_row:

Rows
----

Every row in a table has its own JSON URL, see :ref:`RowView`. The row is returned as an object in the ``"row"`` key:

::

    GET /fixtures/simple_primary_key/1.json

.. code-block:: json

    {
      "ok": true,
      "database": "fixtures",
      "table": "simple_primary_key",
      "primary_keys": ["id"],
      "primary_key_values": ["1"],
      "query_ms": 1.2,
      "row": {
        "id": 1,
        "content": "hello"
      }
    }

Pass any :ref:`?_shape= option <json_api_shapes>` to return the row using the same shapes as table JSON instead. ``?_shape=objects`` returns the table default representation, with the row as the only item in the ``"rows"`` list.

.. _json_api_shapes:

Different shapes
----------------

The ``_shape`` parameter can be used to access alternative formats for the
``rows`` key which may be more convenient for your application. There are three
options:

* ``?_shape=objects`` - ``"rows"`` is a list of JSON key/value objects - the default for tables and queries
* ``?_shape=arrays`` - ``"rows"`` is a list of lists, where the order of values in each list matches the order of the columns
* ``?_shape=array`` - a JSON array of objects - effectively just the ``"rows"`` key from the default representation
* ``?_shape=array&_nl=on`` - a newline-separated list of JSON objects
* ``?_shape=arrayfirst`` - a flat JSON array containing just the first value from each row
* ``?_shape=object`` - a JSON object keyed using the primary keys of the rows

``_shape=arrays`` looks like this:

.. code-block:: json

    {
      "ok": true,
      "next": null,
      "next_url": null,
      "rows": [
        [3, "Detroit"],
        [2, "Los Angeles"],
        [4, "Memnonia"],
        [1, "San Francisco"]
      ]
    }

``_shape=array`` looks like this:

.. code-block:: json

    [
      {
        "id": 3,
        "name": "Detroit"
      },
      {
        "id": 2,
        "name": "Los Angeles"
      },
      {
        "id": 4,
        "name": "Memnonia"
      },
      {
        "id": 1,
        "name": "San Francisco"
      }
    ]

``_shape=array&_nl=on`` looks like this::

    {"id": 1, "value": "Myoporum laetum :: Myoporum"}
    {"id": 2, "value": "Metrosideros excelsa :: New Zealand Xmas Tree"}
    {"id": 3, "value": "Pinus radiata :: Monterey Pine"}

``_shape=arrayfirst`` looks like this:

.. code-block:: json

    [1, 2, 3]

``_shape=object`` looks like this:

.. code-block:: json

    {
      "1": {
        "id": 1,
        "value": "Myoporum laetum :: Myoporum"
      },
      "2": {
        "id": 2,
        "value": "Metrosideros excelsa :: New Zealand Xmas Tree"
      },
      "3": {
        "id": 3,
        "value": "Pinus radiata :: Monterey Pine"
      }
    ]

The ``object`` shape is only available for queries against tables - custom SQL
queries and views do not have an obvious primary key so cannot be returned using
this format.

The ``object`` keys are always strings. If your table has a compound primary
key, the ``object`` keys will be a comma-separated string.

.. _json_api_pagination:

Pagination
----------

The default JSON representation includes a ``"next_url"`` key which can be used to access the next page of results. If that key is null or missing then it means you have reached the final page of results.

Other representations include pagination information in the ``link`` HTTP header. That header will look something like this::

    link: <https://latest.datasette.io/fixtures/sortable.json?_next=d%2Cv>; rel="next"

Here is an example Python function built using `requests <https://requests.readthedocs.io/>`__ that returns a list of all of the paginated items from one of these API endpoints:

.. code-block:: python

    def paginate(url):
        items = []
        while url:
            response = requests.get(url)
            try:
                url = response.links.get("next").get("url")
            except AttributeError:
                url = None
            items.extend(response.json())
        return items

.. _json_api_special:

Special JSON arguments
----------------------

Boolean query string arguments - such as ``?_labels=`` and
``?_json_infinity=`` - accept ``on``, ``true`` or ``1`` for true and
``off``, ``false`` or ``0`` for false.

Every Datasette endpoint that can return JSON also accepts the following
query string arguments:

``?_shape=SHAPE``
    The shape of the JSON to return, documented above.

``?_nl=on``
    With ``?_shape=array``, set ``_nl`` to ``on``, ``true`` or ``1`` to return one JSON
    object per line. Set it to ``off``, ``false`` or ``0`` to return a single JSON array.

``?_pretty=1``
    Indents the JSON with two spaces so it is easier to read. This applies to
    the JSON for tables, rows and SQL queries. It has no effect when combined
    with ``?_shape=array&_nl=on``.

``?_json=COLUMN1&_json=COLUMN2``
    If any of your SQLite columns contain JSON values, you can use one or more
    ``_json=`` parameters to request that those columns be returned as regular
    JSON. Without this argument those columns will be returned as JSON objects
    that have been double-encoded into a JSON string value.

    With ``_shape=object``, the object keys still use the original database
    primary-key values, even when a primary-key column is decoded using ``_json``.

    Compare `this query without the argument <https://latest.datasette.io/fixtures/-/query.json?sql=select+%27%7B%22this+is%22%3A+%22a+json+object%22%7D%27+as+d&_shape=array>`_ to `this query using the argument <https://latest.datasette.io/fixtures/-/query.json?sql=select+%27%7B%22this+is%22%3A+%22a+json+object%22%7D%27+as+d&_shape=array&_json=d>`_

``?_json_infinity=on``
    If your data contains infinity or -infinity values, Datasette will replace
    them with None when returning them as JSON. If you pass ``_json_infinity=1``
    Datasette will instead return them as ``Infinity`` or ``-Infinity`` which is
    invalid JSON but can be processed by some custom JSON parsers.

``?_timelimit=MS``
    Sets a custom time limit for the query in ms. You can use this for optimistic
    queries where you would like Datasette to give up if the query takes too
    long, for example if you want to implement autocomplete search but only if
    it can be executed in less than 10ms. This can only shorten the time limit:
    a value higher than the :ref:`setting_sql_time_limit_ms` setting is
    reduced to that setting.

``?_ttl=SECONDS``
    For how many seconds should this response be cached by HTTP proxies? Use
    ``?_ttl=0`` to disable HTTP caching entirely for this request.

``?_trace=1``
    Turns on tracing for this page: SQL queries executed during the request will
    be gathered and included in the response, either in a new ``"_traces"`` key
    for JSON responses or at the bottom of the page if the response is in HTML.

    The structure of the data returned here should be considered highly unstable
    and very likely to change.

    Only available if the :ref:`setting_trace_debug` setting is enabled.

.. _json_api_extra:

Expanding JSON responses
------------------------

Table, row and query JSON responses can be expanded with one or more ``?_extra=`` parameters.
These can be repeated or comma-separated:

::

    ?_extra=columns&_extra=count,count_sql

Requesting an ``_extra`` name that does not exist returns a ``400`` error in the :ref:`standard error format <json_api_errors>`, for example ``{"ok": false, "error": "Unknown _extra: nope", ...}``.

.. [[[cog
    from json_api_doc import table_extras
    table_extras(cog)
.. ]]]

.. _json_api_extras_table:

Table JSON responses
~~~~~~~~~~~~~~~~~~~~

The available table extras are listed below.

.. json-extra:: table.count

    Total count of rows matching these filters (May execute additional queries.)

    ``GET /fixtures/facetable.json?_extra=count``

    .. code-block:: json

        15

.. json-extra:: table.count_truncated

    True if the count hit Datasette's counting limit, meaning the real number of matching rows is at least the reported count. (May execute additional queries.)

    ``GET /fixtures/facetable.json?_extra=count,count_truncated``

    .. code-block:: json

        false

.. json-extra:: table.count_sql

    SQL query string used to calculate the total count for the current table view, including active filters.

    ``GET /fixtures/facetable.json?_size=0&_extra=count_sql``

    .. code-block:: json

        "select count(*) from facetable "

.. json-extra:: table.facet_results

    Results of facets calculated against this data. A dictionary with ``results`` and ``timed_out`` keys: ``results`` maps facet names to facet dictionaries with ``name``, ``type``, ``results`` and URL keys, and each facet result item includes ``value``, ``label``, ``count`` and ``toggle_url``. (May execute additional queries. See :ref:`facets` for details of how facets work.)

    Shape abbreviated from /fixtures/facetable.json?_facet=state&_extra=facet_results.

    .. code-block:: json

        {
          "results": {
            "state": {
              "name": "state",
              "type": "column",
              "results": [
                {
                  "value": "CA",
                  "label": "CA",
                  "count": 10
                },
                {
                  "value": "MI",
                  "label": "MI",
                  "count": 4
                }
              ]
            }
          },
          "timed_out": []
        }

.. json-extra:: table.facets_timed_out

    List of names of facet calculations that exceeded the facet time limit.

    ``GET /fixtures/facetable.json?_facet=state&_extra=facets_timed_out``

    A list of the names of any facets that exceeded the :ref:`setting_facet_time_limit_ms` time limit - an empty list if every facet calculation completed.

    .. code-block:: json

        []

.. json-extra:: table.suggested_facets

    Suggestions for facets that might return interesting results. Each item is a dictionary with ``name`` and ``toggle_url`` keys, and may include extra keys such as ``type`` or ``label`` depending on the facet class. (May execute additional queries. Suggestions are controlled by the :ref:`setting_suggest_facets` setting.)

    Shape abbreviated from /fixtures/facetable.json?_extra=suggested_facets.

    .. code-block:: json

        [
          {
            "name": "state",
            "toggle_url": "http://localhost/fixtures/facetable.json?_extra=suggested_facets&_facet=state"
          }
        ]

.. json-extra:: table.human_description_en

    Human-readable description of the filters

    ``GET /fixtures/facetable.json?state=CA&_sort=pk&_extra=human_description_en``

    .. code-block:: json

        "where state = \"CA\" sorted by pk"

.. json-extra:: table.columns

    List of column names returned by this table, row or query.

    ``GET /fixtures/facetable.json?_extra=columns``

    .. code-block:: json

        [
          "pk",
          "created",
          "planet_int",
          "on_earth",
          "state",
          "_city_id",
          "_neighborhood",
          "tags",
          "complex_array",
          "distinct_some_null",
          "n"
        ]

.. json-extra:: table.all_columns

    List of all column names in the table, regardless of ``_col=`` or ``_nocol=`` filtering.

    ``GET /fixtures/facetable.json?_col=pk&_extra=all_columns``

    .. code-block:: json

        [
          "pk",
          "created",
          "planet_int",
          "on_earth",
          "state",
          "_city_id",
          "_neighborhood",
          "tags",
          "complex_array",
          "distinct_some_null",
          "n"
        ]

.. json-extra:: table.primary_keys

    List of primary key column names for this table, or an empty list if the table has no explicit primary key.

    ``GET /fixtures/facetable.json?_extra=primary_keys``

    .. code-block:: json

        [
          "pk"
        ]

.. json-extra:: table.row_paths

    The path of each row in ``rows``, in the same order: the part of its row page URL after the table, such as ``3`` for ``/fixtures/facetable/3``. A path is the row's primary key values, tilde-encoded and joined with commas, or its ``rowid`` for a table with no primary key, and ``null`` for a row with a ``null`` primary key, which has no row page. The whole extra is ``null`` for views.

    ``GET /fixtures/compound_primary_key.json?_extra=row_paths``

    .. code-block:: json

        [
          "a,b",
          "a~2Fb,~2Ec-d",
          "d,e"
        ]

.. json-extra:: table.column_details

    SQLite schema details for columns in this table. The dictionary maps column names to objects describing the schema for each column. (Each object has ``type`` as the declared type string returned by SQLite, or ``""`` if no type was declared; ``sqlite_type`` as the normalized SQLite affinity, one of ``TEXT``, ``INTEGER``, ``REAL``, ``BLOB`` or ``NUMERIC``; ``notnull`` as a boolean; ``default`` as the raw SQL default expression string, such as ``"42"``, ``"'hello'"`` or ``"datetime('now')"``, or ``null`` if there is no default; ``is_pk`` as a boolean; ``pk_position`` as the integer primary key position reported by SQLite, or ``0`` for columns that are not part of the primary key; and ``hidden`` as the integer value reported by SQLite's ``PRAGMA table_xinfo``. ``hidden`` is ``0`` for normal columns, ``1`` for hidden virtual table columns, ``2`` for virtual generated columns and ``3`` for stored generated columns.)

    ``GET /fixtures/binary_data.json?_size=0&_extra=column_details``

    .. code-block:: json

        {
          "data": {
            "type": "BLOB",
            "sqlite_type": "BLOB",
            "notnull": false,
            "default": null,
            "is_pk": false,
            "pk_position": 0,
            "hidden": 0
          }
        }

.. json-extra:: table.display_columns

    Column metadata used by the HTML table display. Each item includes ``name``, ``sortable``, ``is_pk``, ``type``, ``notnull``, ``description``, ``column_type``, ``column_type_config`` and ``has_fks`` keys. ``has_fks`` is true when at least one cell in the column is displayed as a link to a foreign key row.

    Shape abbreviated from /fixtures/facetable.json?_size=1&_extra=display_columns.

    .. code-block:: json

        [
          {
            "name": "pk",
            "sortable": true,
            "is_pk": true,
            "type": "INTEGER",
            "notnull": 0
          },
          {
            "name": "created",
            "sortable": true,
            "is_pk": false,
            "type": "TEXT",
            "notnull": 0,
            "description": null,
            "column_type": null,
            "column_type_config": null
          }
        ]

.. json-extra:: table.render_cell

    Rendered HTML for each cell using the render_cell plugin hook (See the :ref:`render_cell() plugin hook <plugin_hook_render_cell>` documentation.)

    The ``render_cell`` array has one item per row, in the same order as the ``rows`` array. Each object is keyed by column name. Only columns whose rendered value differs from the default are included.

    .. code-block:: json

        {
          "rows": [
            {
              "id": 1,
              "content": "hello"
            },
            {
              "id": 4,
              "content": "RENDER_CELL_DEMO"
            }
          ],
          "render_cell": [
            {},
            {
              "content": "<strong>Custom rendered HTML</strong>"
            }
          ]
        }

.. json-extra:: table.debug

    Extra debug information dictionary. This is intended for development only and its shape is not part of the stable template contract. (The contents of this block are not a stable part of the Datasette API and may change without warning.)

    ``GET /fixtures/facetable.json?_extra=debug``

    .. code-block:: json

        {
          "url_vars": {
            "database": "fixtures",
            "table": "facetable",
            "format": "json"
          },
          "resolved": "ResolvedTable(db=<Database: fixtures (mutable, size=274432)>, table='facetable', is_view=False)",
          "nofacet": null,
          "nosuggest": null
        }

.. json-extra:: table.request

    Dictionary with request details: ``url``, ``path``, ``full_path``, ``host`` and ``args`` where ``args`` maps query string parameter names to their values.

    ``GET /fixtures/facetable.json?_extra=request``

    .. code-block:: json

        {
          "url": "http://localhost/fixtures/facetable.json?_extra=request",
          "path": "/fixtures/facetable.json",
          "full_path": "/fixtures/facetable.json?_extra=request",
          "host": "localhost",
          "args": {
            "_extra": [
              "request"
            ]
          }
        }

.. json-extra:: table.query

    Details of the underlying SQL query as a dictionary with ``sql`` and ``params`` keys.

    ``GET /fixtures/facetable.json?_size=1&_extra=query``

    .. code-block:: json

        {
          "sql": "select pk, created, planet_int, on_earth, state, _city_id, _neighborhood, tags, complex_array, distinct_some_null, n from facetable order by pk limit 2",
          "params": {}
        }

.. json-extra:: table.column_types

    Column type assignments for this table. A dictionary mapping column names to ``{"type": type_name, "config": config}`` dictionaries. (An empty object if no column types have been assigned. Column types can be assigned in :ref:`configuration <table_configuration_column_types>` or using the :ref:`set column type API <TableSetColumnTypeView>`.)

    ``GET /fixtures/facetable.json?_size=0&_extra=column_types``

    This example is from an instance where the ``tags`` column has been assigned the ``json`` column type.

    .. code-block:: json

        {
          "tags": {
            "type": "json",
            "config": null
          }
        }

.. json-extra:: table.set_column_type_ui

    Information needed to build an interface for assigning column types, or ``None`` if unavailable. When present it has ``path`` and ``columns`` keys; ``columns`` maps column names to ``current`` and ``options`` values. (``null`` unless the current actor is allowed to use the :ref:`set column type API <TableSetColumnTypeView>` for this table.)

    Shape abbreviated to two columns, as seen by an actor with ``set-column-type`` permission. ``current`` is the column type currently assigned to each column and ``options`` lists the types that could be assigned to it.

    .. code-block:: json

        {
          "path": "/fixtures/facetable/-/set-column-type",
          "columns": {
            "created": {
              "current": null,
              "options": [
                {
                  "name": "email",
                  "description": "Email address"
                },
                {
                  "name": "json",
                  "description": "JSON data"
                },
                {
                  "name": "url",
                  "description": "URL"
                }
              ]
            },
            "tags": {
              "current": {
                "type": "json",
                "config": null
              },
              "options": [
                {
                  "name": "email",
                  "description": "Email address"
                },
                {
                  "name": "json",
                  "description": "JSON data"
                },
                {
                  "name": "url",
                  "description": "URL"
                }
              ]
            }
          }
        }

.. json-extra:: table.set_label_column_ui

    Information needed to build an interface for setting the table's :ref:`label column <table_configuration_label_column>`, or ``None`` if unavailable. (``null`` unless the current actor is allowed to use the :ref:`set label column API <TableSetLabelColumnView>` for this table.)

    Shape abbreviated to five columns, as seen by an actor with ``set-label-column`` permission. ``saved`` is the label column or template saved with the API, ``configured`` is the ``label_column`` table configuration, ``detected`` is the label column Datasette detects. ``default`` is the label the table uses without a saved one, from its configuration if that can be used, otherwise the detected label column. ``current`` is the label in use.

    .. code-block:: json

        {
          "path": "/fixtures/facetable/-/set-label-column",
          "saved": null,
          "configured": null,
          "detected": "state",
          "default": {
            "label_column": "state",
            "label_template": null,
            "source": "detected"
          },
          "current": {
            "label_column": "state",
            "label_template": null,
            "source": "detected"
          },
          "columns": [
            "pk",
            "created",
            "planet_int",
            "on_earth",
            "state"
          ]
        }

.. json-extra:: table.metadata

    Metadata dictionary for the table, database or stored query. Table and row metadata include a ``columns`` dictionary mapping column names to descriptions; stored query metadata returns the stored query configuration. (See :ref:`metadata` for how to attach metadata to tables.)

    ``GET /fixtures/facetable.json?_extra=metadata``

    This example is from an instance where the ``facetable`` table has a metadata ``description`` and a :ref:`column description <metadata_column_descriptions>` for its ``state`` column. The ``columns`` object is empty for tables with no column descriptions.

    .. code-block:: json

        {
          "description": "A demo table of places, used to demonstrate facets",
          "columns": {
            "state": "Two letter US state code"
          }
        }

.. json-extra:: table.extras

    List of ``?_extra=`` blocks that can be used on this page. Each item has ``name``, ``description``, ``toggle_url`` and ``selected`` keys.

    Shape abbreviated from /fixtures/facetable.json?_extra=extras - the full response lists every extra described on this page. ``toggle_url`` is the current URL with that extra added or removed, and ``selected`` is ``true`` for extras included in the current request.

    .. code-block:: json

        [
          {
            "name": "count",
            "description": "Total count of rows matching these filters",
            "toggle_url": "http://localhost/fixtures/facetable.json?_extra=extras&_extra=count",
            "selected": false
          },
          {
            "name": "extras",
            "description": "List of ?_extra= blocks that can be used on this page",
            "toggle_url": "http://localhost/fixtures/facetable.json",
            "selected": true
          }
        ]

.. json-extra:: table.database

    Database name

    ``GET /fixtures/facetable.json?_extra=database``

    .. code-block:: json

        "fixtures"

.. json-extra:: table.table

    Table name

    ``GET /fixtures/facetable.json?_extra=table``

    .. code-block:: json

        "facetable"

.. json-extra:: table.database_color

    Color assigned to the database (A six character hex color, without the leading ``#``, derived from a hash of the database name and used in the Datasette interface.)

    ``GET /fixtures/facetable.json?_extra=database_color``

    .. code-block:: json

        "9403e5"

.. json-extra:: table.renderers

    Dictionary mapping output format names such as ``json`` or plugin-provided renderer names to URLs for this data in that format.

    ``GET /fixtures/facetable.json?_extra=renderers``

    Each key is the name of an output format, each value the URL for this data in that format. Plugins can add additional formats using the :ref:`register_output_renderer() plugin hook <plugin_register_output_renderer>`.

    .. code-block:: json

        {
          "json": "/fixtures/facetable.json?_extra=renderers&_labels=on",
          "tsv": "/fixtures/facetable.tsv?_extra=renderers&_labels=on",
          "csv": "/fixtures/facetable.csv?_extra=renderers&_labels=on"
        }

.. json-extra:: table.custom_table_templates

    List of custom template names considered for rendering table rows, in lookup order. (The first template in this list that exists will be used to render the table on the HTML version of this page. See :ref:`customization_custom_templates`.)

    ``GET /fixtures/facetable.json?_extra=custom_table_templates``

    .. code-block:: json

        [
          "_table-fixtures-facetable.html",
          "_table-table-fixtures-facetable.html",
          "_table.html"
        ]

.. json-extra:: table.sorted_facet_results

    Facet result dictionaries sorted for display. Each item has the same shape as an entry from ``facet_results['results']``. (The same data as ``facet_results``, as a list in the order used by the HTML interface: facets from :ref:`facet configuration <facets_metadata>` first, then other facets ordered by their number of results.)

    ``GET /fixtures/facetable.json?_facet=state&_extra=sorted_facet_results``

    .. code-block:: json

        [
          {
            "name": "state",
            "type": "column",
            "hideable": true,
            "toggle_url": "/fixtures/facetable.json?_extra=sorted_facet_results",
            "results": [
              {
                "value": "CA",
                "label": "CA",
                "count": 10,
                "toggle_url": "http://localhost/fixtures/facetable.json?_facet=state&_extra=sorted_facet_results&state=CA",
                "selected": false
              },
              {
                "value": "MI",
                "label": "MI",
                "count": 4,
                "toggle_url": "http://localhost/fixtures/facetable.json?_facet=state&_extra=sorted_facet_results&state=MI",
                "selected": false
              },
              {
                "value": "MC",
                "label": "MC",
                "count": 1,
                "toggle_url": "http://localhost/fixtures/facetable.json?_facet=state&_extra=sorted_facet_results&state=MC",
                "selected": false
              }
            ],
            "truncated": false
          }
        ]

.. json-extra:: table.table_definition

    SQL definition for this table

    ``GET /fixtures/facetable.json?_extra=table_definition``

    .. code-block:: json

        "CREATE TABLE facetable (\n    pk integer primary key,\n    created text,\n    planet_int integer,\n    on_earth integer,\n    state text,\n    _city_id integer,\n    _neighborhood text,\n    tags text,\n    complex_array text,\n    distinct_some_null,\n    n text,\n    FOREIGN KEY (\"_city_id\") REFERENCES [facet_cities](id)\n);"

.. json-extra:: table.view_definition

    SQL definition for this view

    ``GET /fixtures/simple_view.json?_extra=view_definition``

    .. code-block:: json

        "CREATE VIEW simple_view AS\n    SELECT content, upper(content) AS upper_content FROM simple_primary_key;"

.. json-extra:: table.is_view

    Whether this resource is a view instead of a table

    ``GET /fixtures/simple_view.json?_extra=is_view``

    .. code-block:: json

        true

.. json-extra:: table.private

    Whether this resource is private to the current actor (``true`` if the current actor can see this resource but an anonymous user could not. See :ref:`authentication_permissions`.)

    ``GET /fixtures/facetable.json?_extra=private``

    .. code-block:: json

        false

.. json-extra:: table.expandable_columns

    List of foreign key columns that can be expanded with labels. Each item is a ``(foreign_key, label_column)`` pair where ``foreign_key`` is the SQLite foreign key dictionary and ``label_column`` is the label column in the referenced table, its label template if the label combines several columns, or ``None``. (See :ref:`expand_foreign_keys` for how to expand these labels.)

    ``GET /fixtures/facetable.json?_extra=expandable_columns``

    Each item is a ``[foreign_key, label_column]`` pair: the foreign key relationship, then the column in the other table that would be used as the label for each expanded value.

    .. code-block:: json

        [
          [
            {
              "column": "_city_id",
              "other_table": "facet_cities",
              "other_column": "id"
            },
            "name"
          ]
        ]

.. json-extra:: table.expanded_columns

    List of foreign key columns that have been expanded with labels on this page, using ``?_labels=on`` or ``?_label=column``. Values in those columns are returned as ``{"value": ..., "label": ...}`` objects. (See :ref:`expand_foreign_keys` for how to expand these labels.)

    ``GET /fixtures/facetable.json?_labels=on&_extra=expanded_columns``

    .. code-block:: json

        [
          "_city_id"
        ]

.. json-extra:: table.form_hidden_args

    List of ``(name, value)`` pairs for hidden form fields used by the HTML table interface to preserve current query string options.

    ``GET /fixtures/facetable.json?_facet=state&_size=1&_extra=form_hidden_args``

    .. code-block:: json

        [
          [
            "_facet",
            "state"
          ],
          [
            "_size",
            "1"
          ],
          [
            "_extra",
            "form_hidden_args"
          ]
        ]

.. json-extra:: table.m2m

    Many-to-many relationships for the rows on this page, through junction tables. Maps each relationship name to a description of it, such as its ``junction`` table, related ``table``, ``extra_columns`` and the actor's ``can_add`` and ``can_remove`` permissions, plus ``rows`` mapping each row path to its ``total`` and up to ``?_m2m_size=`` related ``items``. Each item has ``links``, one for each junction table row, with its ``path``, ``url`` and the values of its extra columns as ``through``, text cut to 100 characters unless ``?_m2m_truncate=0``. See the many-to-many relationships section below. (May execute additional queries.)

    ``GET /fixtures/roadside_attractions.json?_extra=m2m&_size=1``

    .. code-block:: json

        {
          "roadside_attraction_characteristics": {
            "name": "roadside_attraction_characteristics",
            "label": "attraction_characteristic",
            "junction": "roadside_attraction_characteristics",
            "junction_url": "/fixtures/roadside_attraction_characteristics",
            "table": "attraction_characteristic",
            "column": "characteristic_id",
            "other_column": "pk",
            "near_column": "attraction_id",
            "label_column": "name",
            "label_template": null,
            "can_add": false,
            "can_remove": false,
            "can_update": false,
            "can_create": false,
            "create_label_column": null,
            "extra_columns": [],
            "unique_pair": false,
            "junction_kind": "plain",
            "pill_columns": [],
            "pill_columns_more": 0,
            "pill_columns_error": null,
            "other_column_is_pk": true,
            "autocomplete_url": "/fixtures/attraction_characteristic/-/autocomplete",
            "timed_out": false,
            "error": null,
            "rows": {
              "1": {
                "total": 1,
                "total_capped": false,
                "truncated": false,
                "items": [
                  {
                    "value": 2,
                    "label": "Paranormal",
                    "url": "/fixtures/attraction_characteristic/2",
                    "links": [
                      {
                        "path": "1",
                        "url": "/fixtures/roadside_attraction_characteristics/1"
                      }
                    ]
                  }
                ],
                "url": "/fixtures/attraction_characteristic?_m2m.roadside_attraction_characteristics=1",
                "junction_rows_url": "/fixtures/roadside_attraction_characteristics?attraction_id=1"
              }
            }
          }
        }

.. json-extra:: table.m2m_through

    When the table is filtered by exactly one ``?_m2m.J=value`` filter, the junction table rows that link each row to that value, with the values of the junction table's extra columns, such as a ``role``. ``relationship`` is the name of the relationship, ``J``, and ``rows`` maps the path of each row on the page to its ``links``, using the same row paths as the ``m2m`` extra. ``links`` is a list with one entry for each junction table row, with its ``path``, ``url`` and extra column values as ``through``. A junction table that can link the same pair of rows more than once lists up to 10 of them, with ``links_truncated`` set to ``true`` if there are more. This extra is ``null`` without exactly one ``?_m2m.J=value`` filter, or if the junction table has no extra columns. If reading the links runs out of the ``relationship_time_limit_ms`` that the request's relationships share, or fails, or SQLite lacks its JSON functions, it is ``{}`` and the response has an ``m2m_through_error`` message. (May execute additional queries.)

    Shape abbreviated from /m2m/people.json?_m2m.movie_actors=1&_extra=m2m_through.

    .. code-block:: json

        {
          "relationship": "movie_actors",
          "rows": {
            "177": {
              "links": [
                {
                  "path": "1,177",
                  "url": "/m2m/movie_actors/1,177",
                  "through": {
                    "role": "Narrator"
                  }
                }
              ],
              "links_truncated": false
            }
          }
        }

.. _json_api_extras_row:

Row JSON responses
~~~~~~~~~~~~~~~~~~

The following extras are available for row JSON responses.

.. json-extra:: row.columns

    List of column names returned by this table, row or query.

    ``GET /fixtures/simple_primary_key/1.json?_extra=columns``

    .. code-block:: json

        [
          "id",
          "content"
        ]

.. json-extra:: row.primary_keys

    List of primary key column names for this table, or an empty list if the table has no explicit primary key.

    ``GET /fixtures/simple_primary_key/1.json?_extra=primary_keys``

    .. code-block:: json

        [
          "id"
        ]

.. json-extra:: row.column_details

    SQLite schema details for columns in this table. The dictionary maps column names to objects describing the schema for each column. (Each object has ``type`` as the declared type string returned by SQLite, or ``""`` if no type was declared; ``sqlite_type`` as the normalized SQLite affinity, one of ``TEXT``, ``INTEGER``, ``REAL``, ``BLOB`` or ``NUMERIC``; ``notnull`` as a boolean; ``default`` as the raw SQL default expression string, such as ``"42"``, ``"'hello'"`` or ``"datetime('now')"``, or ``null`` if there is no default; ``is_pk`` as a boolean; ``pk_position`` as the integer primary key position reported by SQLite, or ``0`` for columns that are not part of the primary key; and ``hidden`` as the integer value reported by SQLite's ``PRAGMA table_xinfo``. ``hidden`` is ``0`` for normal columns, ``1`` for hidden virtual table columns, ``2`` for virtual generated columns and ``3`` for stored generated columns.)

    ``GET /fixtures/binary_data/1.json?_extra=column_details``

    .. code-block:: json

        {
          "data": {
            "type": "BLOB",
            "sqlite_type": "BLOB",
            "notnull": false,
            "default": null,
            "is_pk": false,
            "pk_position": 0,
            "hidden": 0
          }
        }

.. json-extra:: row.render_cell

    Rendered HTML for each cell using the render_cell plugin hook (See the :ref:`render_cell() plugin hook <plugin_hook_render_cell>` documentation.)

    The ``render_cell`` object is keyed by column name. Only columns whose rendered value differs from the default are included. If a ``?_shape=`` is specified ``render_cell`` is instead a list with one item, matching the ``rows`` list.

    .. code-block:: json

        {
          "row": {
            "id": 4,
            "content": "RENDER_CELL_DEMO"
          },
          "render_cell": {
            "content": "<strong>Custom rendered HTML</strong>"
          }
        }

.. json-extra:: row.debug

    Extra debug information dictionary. This is intended for development only and its shape is not part of the stable template contract. (The contents of this block are not a stable part of the Datasette API and may change without warning.)

    ``GET /fixtures/simple_primary_key/1.json?_extra=debug``

    .. code-block:: json

        {
          "url_vars": {
            "database": "fixtures",
            "table": "simple_primary_key",
            "pks": "1",
            "format": "json"
          },
          "resolved": {
            "table": "simple_primary_key",
            "sql": "select * from simple_primary_key where \"id\"=:p0",
            "params": {
              "p0": "1"
            },
            "pks": [
              "id"
            ],
            "pk_values": [
              "1"
            ]
          }
        }

.. json-extra:: row.request

    Dictionary with request details: ``url``, ``path``, ``full_path``, ``host`` and ``args`` where ``args`` maps query string parameter names to their values.

    ``GET /fixtures/simple_primary_key/1.json?_extra=request``

    .. code-block:: json

        {
          "url": "http://localhost/fixtures/simple_primary_key/1.json?_extra=request",
          "path": "/fixtures/simple_primary_key/1.json",
          "full_path": "/fixtures/simple_primary_key/1.json?_extra=request",
          "host": "localhost",
          "args": {
            "_extra": [
              "request"
            ]
          }
        }

.. json-extra:: row.query

    Details of the underlying SQL query as a dictionary with ``sql`` and ``params`` keys.

    ``GET /fixtures/simple_primary_key/1.json?_extra=query``

    .. code-block:: json

        {
          "sql": "select * from simple_primary_key where \"id\"=:p0",
          "params": {
            "p0": "1"
          }
        }

.. json-extra:: row.column_types

    Column type assignments for this table. A dictionary mapping column names to ``{"type": type_name, "config": config}`` dictionaries. (An empty object if no column types have been assigned. Column types can be assigned in :ref:`configuration <table_configuration_column_types>` or using the :ref:`set column type API <TableSetColumnTypeView>`.)

    ``GET /fixtures/facetable/1.json?_extra=column_types``

    This example is from an instance where the ``tags`` column has been assigned the ``json`` column type.

    .. code-block:: json

        {
          "tags": {
            "type": "json",
            "config": null
          }
        }

.. json-extra:: row.metadata

    Metadata dictionary for the table, database or stored query. Table and row metadata include a ``columns`` dictionary mapping column names to descriptions; stored query metadata returns the stored query configuration. (See :ref:`metadata` for how to attach metadata to tables.)

    ``GET /fixtures/simple_primary_key/1.json?_extra=metadata``

    This table has no metadata, so only an empty ``columns`` object is returned.

    .. code-block:: json

        {
          "columns": {}
        }

.. json-extra:: row.extras

    List of ``?_extra=`` blocks that can be used on this page. Each item has ``name``, ``description``, ``toggle_url`` and ``selected`` keys.

    Shape abbreviated from /fixtures/facetable.json?_extra=extras - the full response lists every extra described on this page. ``toggle_url`` is the current URL with that extra added or removed, and ``selected`` is ``true`` for extras included in the current request.

    .. code-block:: json

        [
          {
            "name": "count",
            "description": "Total count of rows matching these filters",
            "toggle_url": "http://localhost/fixtures/facetable.json?_extra=extras&_extra=count",
            "selected": false
          },
          {
            "name": "extras",
            "description": "List of ?_extra= blocks that can be used on this page",
            "toggle_url": "http://localhost/fixtures/facetable.json",
            "selected": true
          }
        ]

.. json-extra:: row.database

    Database name

    ``GET /fixtures/simple_primary_key/1.json?_extra=database``

    .. code-block:: json

        "fixtures"

.. json-extra:: row.table

    Table name

    ``GET /fixtures/simple_primary_key/1.json?_extra=table``

    .. code-block:: json

        "simple_primary_key"

.. json-extra:: row.database_color

    Color assigned to the database (A six character hex color, without the leading ``#``, derived from a hash of the database name and used in the Datasette interface.)

    ``GET /fixtures/simple_primary_key/1.json?_extra=database_color``

    .. code-block:: json

        "9403e5"

.. json-extra:: row.private

    Whether this resource is private to the current actor (``true`` if the current actor can see this resource but an anonymous user could not. See :ref:`authentication_permissions`.)

    ``GET /fixtures/simple_primary_key/1.json?_extra=private``

    .. code-block:: json

        false

.. json-extra:: row.foreign_key_tables

    List of tables that link to this row using foreign keys. Each item includes the foreign key fields plus ``count`` for matching rows, ``count_capped`` and ``link`` for the filtered table URL. Each ``count`` stops at 10,000, with ``count_capped`` set to ``true`` if there are more. The counts are subject to the :ref:`setting_facet_time_limit_ms` time limit: if that is exceeded every ``count`` is ``null``. (May execute additional queries.)

    ``GET /fixtures/simple_primary_key/1.json?_extra=foreign_key_tables``

    ``count`` is the number of rows in the other table that reference this row, and ``link`` is a URL to browse those rows.

    .. code-block:: json

        [
          {
            "other_table": "complex_foreign_keys",
            "column": "id",
            "other_column": "f1",
            "count": 1,
            "count_capped": false,
            "link": "/fixtures/complex_foreign_keys?f1=1"
          },
          {
            "other_table": "complex_foreign_keys",
            "column": "id",
            "other_column": "f2",
            "count": 0,
            "count_capped": false,
            "link": "/fixtures/complex_foreign_keys?f2=1"
          },
          {
            "other_table": "complex_foreign_keys",
            "column": "id",
            "other_column": "f3",
            "count": 1,
            "count_capped": false,
            "link": "/fixtures/complex_foreign_keys?f3=1"
          },
          {
            "other_table": "foreign_key_references",
            "column": "id",
            "other_column": "foreign_key_with_blank_label",
            "count": 0,
            "count_capped": false,
            "link": "/fixtures/foreign_key_references?foreign_key_with_blank_label=1"
          },
          {
            "other_table": "foreign_key_references",
            "column": "id",
            "other_column": "foreign_key_with_label",
            "count": 1,
            "count_capped": false,
            "link": "/fixtures/foreign_key_references?foreign_key_with_label=1"
          }
        ]

.. json-extra:: row.foreign_key_details

    Details of each foreign key that references this row, one item for each item in ``foreign_key_tables`` and in the same order, without the counts. Each item has the foreign key fields, the ``reference`` name to pass to the row delete API's ``clear_references``, such as ``reviews.user_id``, which is not tilde-encoded and is matched as a whole string, so pass it back exactly as given, the foreign key's ``on_delete`` action from the schema (``NO ACTION`` unless one is declared), ``can_clear`` and ``cannot_clear_reason``: ``not nullable``, ``part of primary key``, ``permission`` (no ``update-row`` on that table) or ``immutable``, or ``null`` if it can be cleared. ``junction`` is ``true`` if the other table is the junction table of a many-to-many relationship of this table, through that foreign key, whose links the row delete API's ``delete_m2m`` can delete: a junction table whose links can be edited, or a relationship listed in the ``m2m`` configuration. This does not depend on whether the ``m2m`` configuration shows the relationship, or on SQLite's JSON functions. Those items also have the relationship name for ``delete_m2m`` as ``m2m``, the related table as ``m2m_table``, the junction table's foreign key to it as ``m2m_column``, ``junction_kind`` and ``can_remove``, whether the actor can delete the junction table's rows. For other items ``junction`` is ``false`` and those keys are ``null``. ``junction_unknown`` is ``true`` for every item if working out which tables are junction tables failed, in which case the error is logged and every ``junction`` is ``false``, even for a junction table, and ``false`` otherwise. Used by the row delete dialog, with ``foreign_key_tables``, to say what refers to the row.

    ``GET /fixtures/simple_primary_key/1.json?_extra=foreign_key_details``

    .. code-block:: json

        [
          {
            "other_table": "complex_foreign_keys",
            "column": "id",
            "other_column": "f1",
            "reference": "complex_foreign_keys.f1",
            "on_delete": "NO ACTION",
            "can_clear": false,
            "cannot_clear_reason": "permission",
            "junction": false,
            "m2m": null,
            "m2m_table": null,
            "m2m_column": null,
            "junction_kind": null,
            "can_remove": null,
            "junction_unknown": false
          },
          {
            "other_table": "complex_foreign_keys",
            "column": "id",
            "other_column": "f2",
            "reference": "complex_foreign_keys.f2",
            "on_delete": "NO ACTION",
            "can_clear": false,
            "cannot_clear_reason": "permission",
            "junction": false,
            "m2m": null,
            "m2m_table": null,
            "m2m_column": null,
            "junction_kind": null,
            "can_remove": null,
            "junction_unknown": false
          },
          {
            "other_table": "complex_foreign_keys",
            "column": "id",
            "other_column": "f3",
            "reference": "complex_foreign_keys.f3",
            "on_delete": "NO ACTION",
            "can_clear": false,
            "cannot_clear_reason": "permission",
            "junction": false,
            "m2m": null,
            "m2m_table": null,
            "m2m_column": null,
            "junction_kind": null,
            "can_remove": null,
            "junction_unknown": false
          },
          {
            "other_table": "foreign_key_references",
            "column": "id",
            "other_column": "foreign_key_with_blank_label",
            "reference": "foreign_key_references.foreign_key_with_blank_label",
            "on_delete": "NO ACTION",
            "can_clear": false,
            "cannot_clear_reason": "permission",
            "junction": false,
            "m2m": null,
            "m2m_table": null,
            "m2m_column": null,
            "junction_kind": null,
            "can_remove": null,
            "junction_unknown": false
          },
          {
            "other_table": "foreign_key_references",
            "column": "id",
            "other_column": "foreign_key_with_label",
            "reference": "foreign_key_references.foreign_key_with_label",
            "on_delete": "NO ACTION",
            "can_clear": false,
            "cannot_clear_reason": "permission",
            "junction": false,
            "m2m": null,
            "m2m_table": null,
            "m2m_column": null,
            "junction_kind": null,
            "can_remove": null,
            "junction_unknown": false
          }
        ]

.. json-extra:: row.m2m

    Many-to-many relationships for the rows on this page, through junction tables. Maps each relationship name to a description of it, such as its ``junction`` table, related ``table``, ``extra_columns`` and the actor's ``can_add`` and ``can_remove`` permissions, plus ``rows`` mapping each row path to its ``total`` and up to ``?_m2m_size=`` related ``items``. Each item has ``links``, one for each junction table row, with its ``path``, ``url`` and the values of its extra columns as ``through``, text cut to 100 characters unless ``?_m2m_truncate=0``. See the many-to-many relationships section below. (May execute additional queries.)

    ``GET /fixtures/roadside_attractions/4.json?_extra=m2m``

    .. code-block:: json

        {
          "roadside_attraction_characteristics": {
            "name": "roadside_attraction_characteristics",
            "label": "attraction_characteristic",
            "junction": "roadside_attraction_characteristics",
            "junction_url": "/fixtures/roadside_attraction_characteristics",
            "table": "attraction_characteristic",
            "column": "characteristic_id",
            "other_column": "pk",
            "near_column": "attraction_id",
            "label_column": "name",
            "label_template": null,
            "can_add": false,
            "can_remove": false,
            "can_update": false,
            "can_create": false,
            "create_label_column": null,
            "extra_columns": [],
            "unique_pair": false,
            "junction_kind": "plain",
            "pill_columns": [],
            "pill_columns_more": 0,
            "pill_columns_error": null,
            "other_column_is_pk": true,
            "autocomplete_url": "/fixtures/attraction_characteristic/-/autocomplete",
            "timed_out": false,
            "error": null,
            "rows": {
              "4": {
                "total": 2,
                "total_capped": false,
                "truncated": false,
                "items": [
                  {
                    "value": 2,
                    "label": "Paranormal",
                    "url": "/fixtures/attraction_characteristic/2",
                    "links": [
                      {
                        "path": "3",
                        "url": "/fixtures/roadside_attraction_characteristics/3"
                      }
                    ]
                  },
                  {
                    "value": 1,
                    "label": "Museum",
                    "url": "/fixtures/attraction_characteristic/1",
                    "links": [
                      {
                        "path": "5",
                        "url": "/fixtures/roadside_attraction_characteristics/5"
                      }
                    ]
                  }
                ],
                "url": "/fixtures/attraction_characteristic?_m2m.roadside_attraction_characteristics=4",
                "junction_rows_url": "/fixtures/roadside_attraction_characteristics?attraction_id=4"
              }
            }
          }
        }

.. _json_api_extras_query:

Query JSON responses
~~~~~~~~~~~~~~~~~~~~

The following extras are available for arbitrary SQL query responses and stored, named query responses.

.. json-extra:: query.columns

    List of column names returned by this table, row or query.

    ``GET /fixtures/-/query.json?sql=select+1+as+one&_extra=columns``

    .. code-block:: json

        [
          "one"
        ]

.. json-extra:: query.render_cell

    Rendered HTML for each cell using the render_cell plugin hook (See the :ref:`render_cell() plugin hook <plugin_hook_render_cell>` documentation.)

    The ``render_cell`` array has one item per query result row, in the same order as the ``rows`` array. Each object is keyed by column name. Only columns whose rendered value differs from the default are included.

    .. code-block:: json

        {
          "rows": [
            {
              "content": "RENDER_CELL_DEMO"
            }
          ],
          "render_cell": [
            {
              "content": "<strong>Custom rendered HTML</strong>"
            }
          ]
        }

.. json-extra:: query.debug

    Extra debug information dictionary. This is intended for development only and its shape is not part of the stable template contract. (The contents of this block are not a stable part of the Datasette API and may change without warning.)

    ``GET /fixtures/-/query.json?sql=select+1+as+one&_extra=debug``

    .. code-block:: json

        {
          "url_vars": {
            "database": "fixtures",
            "format": "json"
          }
        }

.. json-extra:: query.request

    Dictionary with request details: ``url``, ``path``, ``full_path``, ``host`` and ``args`` where ``args`` maps query string parameter names to their values.

    ``GET /fixtures/-/query.json?sql=select+1+as+one&_extra=request``

    .. code-block:: json

        {
          "url": "http://localhost/fixtures/-/query.json?sql=select+1+as+one&_extra=request",
          "path": "/fixtures/-/query.json",
          "full_path": "/fixtures/-/query.json?sql=select+1+as+one&_extra=request",
          "host": "localhost",
          "args": {
            "sql": [
              "select 1 as one"
            ],
            "_extra": [
              "request"
            ]
          }
        }

.. json-extra:: query.query

    Details of the underlying SQL query as a dictionary with ``sql`` and ``params`` keys.

    ``GET /fixtures/-/query.json?sql=select+1+as+one&_extra=query``

    .. code-block:: json

        {
          "sql": "select 1 as one",
          "params": {}
        }

    ``GET /fixtures/neighborhood_search.json?text=town&_extra=query``

    .. code-block:: json

        {
          "sql": "\nselect _neighborhood, facet_cities.name, state\nfrom facetable\n    join facet_cities\n        on facetable._city_id = facet_cities.id\nwhere _neighborhood like '%' || :text || '%'\norder by _neighborhood;\n",
          "params": {
            "text": "town"
          }
        }

.. json-extra:: query.metadata

    Metadata dictionary for the table, database or stored query. Table and row metadata include a ``columns`` dictionary mapping column names to descriptions; stored query metadata returns the stored query configuration. (See :ref:`metadata` for how to attach metadata to tables.)

    ``GET /fixtures/neighborhood_search.json?text=town&_extra=metadata``

    For stored queries this returns the full configuration of the query, including the :ref:`stored query options <queries_options>`. For ``?sql=`` queries it returns an empty object.

    .. code-block:: json

        {
          "database": "fixtures",
          "name": "neighborhood_search",
          "sql": "\nselect _neighborhood, facet_cities.name, state\nfrom facetable\n    join facet_cities\n        on facetable._city_id = facet_cities.id\nwhere _neighborhood like '%' || :text || '%'\norder by _neighborhood;\n",
          "title": "Search neighborhoods",
          "description": null,
          "description_html": null,
          "hide_sql": false,
          "fragment": null,
          "parameters": [],
          "is_write": false,
          "is_private": false,
          "is_trusted": true,
          "owner_id": null,
          "on_success_message": null,
          "on_success_message_sql": null,
          "on_success_redirect": null,
          "on_error_message": null,
          "on_error_redirect": null
        }

.. json-extra:: query.extras

    List of ``?_extra=`` blocks that can be used on this page. Each item has ``name``, ``description``, ``toggle_url`` and ``selected`` keys.

    Shape abbreviated from /fixtures/facetable.json?_extra=extras - the full response lists every extra described on this page. ``toggle_url`` is the current URL with that extra added or removed, and ``selected`` is ``true`` for extras included in the current request.

    .. code-block:: json

        [
          {
            "name": "count",
            "description": "Total count of rows matching these filters",
            "toggle_url": "http://localhost/fixtures/facetable.json?_extra=extras&_extra=count",
            "selected": false
          },
          {
            "name": "extras",
            "description": "List of ?_extra= blocks that can be used on this page",
            "toggle_url": "http://localhost/fixtures/facetable.json",
            "selected": true
          }
        ]

.. json-extra:: query.database

    Database name

    ``GET /fixtures/-/query.json?sql=select+1+as+one&_extra=database``

    .. code-block:: json

        "fixtures"

.. json-extra:: query.database_color

    Color assigned to the database (A six character hex color, without the leading ``#``, derived from a hash of the database name and used in the Datasette interface.)

    ``GET /fixtures/-/query.json?sql=select+1+as+one&_extra=database_color``

    .. code-block:: json

        "9403e5"

.. json-extra:: query.private

    Whether this resource is private to the current actor (``true`` if the current actor can see this resource but an anonymous user could not. See :ref:`authentication_permissions`.)

    ``GET /fixtures/-/query.json?sql=select+1+as+one&_extra=private``

    .. code-block:: json

        false

.. [[[end]]]

.. _json_api_m2m:

Many-to-many relationships
--------------------------

The :ref:`many-to-many relationships <many_to_many>` that Datasette shows on table and row pages are available in table and row JSON using two extras. Both run extra queries, so table and row JSON only include many-to-many data when one of them is requested. Neither changes the ``rows`` of the response.

- ``?_extra=m2m`` adds an ``"m2m"`` key describing each relationship, with the related rows of every row on the page. See :ref:`json_api_m2m_extra`.
- ``?_extra=m2m_through`` adds an ``"m2m_through"`` key with the :ref:`extra columns <many_to_many_extra_columns>` of the matching links of each row of a table filtered by a relationship. See :ref:`json_api_m2m_through`.

These :ref:`special table arguments <json_api_table_arguments>` change what the ``m2m`` extra returns:

- ``?_m2m_size=N`` sets how many related rows are returned for each row, up to 100. The default is 5 for table JSON and 20 for row JSON. It counts related rows, not the links between them.
- ``?_m2m_truncate=0`` returns the text values of extra columns in full, rather than cut to 100 characters, see :ref:`json_api_m2m_truncated`.
- ``?_col=`` and ``?_nocol=`` choose which relationships the ``m2m`` extra returns for table JSON, the same as the many-to-many columns of the table page: with any ``?_col=``, only those it lists, such as ``?_col=title&_col=m2m:movie_actors``, and never those in ``?_nocol=``. See :ref:`json_api_table_arguments`.

These extras are ignored by :ref:`CSV and TSV exports <csv_export>`, which only include the table's own columns.

.. _json_api_m2m_extra:

The m2m extra
~~~~~~~~~~~~~

``?_extra=m2m`` adds an ``"m2m"`` key describing each relationship, with the related rows for every row on the page. Here is a single relationship from ``/m2m/movies/2.json?_extra=m2m&_m2m_size=3``:

.. code-block:: json

    {
      "m2m": {
        "movie_tags": {
          "name": "movie_tags",
          "label": "tags",
          "junction": "movie_tags",
          "junction_url": "/m2m/movie_tags",
          "table": "tags",
          "column": "tag_id",
          "other_column": "id",
          "near_column": "movie_id",
          "label_column": "tag",
          "label_template": null,
          "can_add": true,
          "can_remove": true,
          "can_update": true,
          "can_create": true,
          "create_label_column": "tag",
          "extra_columns": [],
          "unique_pair": false,
          "junction_kind": "plain",
          "pill_columns": [],
          "pill_columns_more": 0,
          "pill_columns_error": null,
          "other_column_is_pk": true,
          "autocomplete_url": "/m2m/tags/-/autocomplete",
          "timed_out": false,
          "error": null,
          "rows": {
            "2": {
              "total": 7,
              "total_capped": false,
              "truncated": true,
              "items": [
                {
                  "value": 18,
                  "label": "dystopia",
                  "url": "/m2m/tags/18",
                  "links": [
                    {
                      "path": "21",
                      "url": "/m2m/movie_tags/21"
                    }
                  ]
                },
                {
                  "value": 17,
                  "label": "space",
                  "url": "/m2m/tags/17",
                  "links": [
                    {
                      "path": "20",
                      "url": "/m2m/movie_tags/20"
                    }
                  ]
                },
                {
                  "value": 12,
                  "label": "twist-ending",
                  "url": "/m2m/tags/12",
                  "links": [
                    {
                      "path": "19",
                      "url": "/m2m/movie_tags/19"
                    }
                  ]
                }
              ],
              "url": "/m2m/tags?_m2m.movie_tags=2",
              "junction_rows_url": "/m2m/movie_tags?movie_id=2"
            }
          }
        }
      }
    }

Each relationship is keyed by its :ref:`name <many_to_many_names>` and has the following keys:

``name``
    The relationship name, used by the ``?_m2m.NAME=`` filters and the write APIs.
``label``
    The text shown for this relationship in the HTML interface: the name of the related table, the :ref:`configured <table_configuration_m2m>` label, or for a :ref:`self-referential relationship <many_to_many_self_referential>` the table name followed by the column, such as ``movies (related_id)``.
``junction`` and ``junction_url``
    The junction table, and the path of its table page, such as ``/m2m/movie_tags``. The table page links to it from the "via movie_tags" part of the relationship's column heading. Relationships are only included for actors who can view the junction table, so they can always follow it.
``table``
    The related table.
``column``
    The column in the junction table that points at the related table.
``near_column``
    The column in the junction table that points at this table.
``other_column``
    The column in the related table that ``column`` refers to.
``other_column_is_pk``
    ``true`` if ``other_column`` is the primary key of the related table.
``label_column`` and ``label_template``
    The :ref:`label column <table_configuration_label_column>` of the related table, or ``null`` if it does not have one. If its label is a template that combines several columns, ``label_column`` is ``null`` and ``label_template`` is the template, such as ``"{app_label}: {model}"``, otherwise ``label_template`` is ``null``.
``autocomplete_url``
    The :ref:`autocomplete endpoint <TableAutocompleteView>` for searching the related table for rows to link, or ``null`` if ``other_column`` is not its primary key.
``can_add``, ``can_remove`` and ``can_update``
    Whether the current actor can add links, remove them, or change their extra columns, which requires the :ref:`actions_insert_row`, :ref:`actions_delete_row` or :ref:`actions_update_row` permission on the junction table. All three are ``false`` in an immutable database, and for a relationship through a :ref:`repeatable junction table <many_to_many_repeatable>` (``junction_kind`` is ``repeatable``) unless the relationship is listed in the :ref:`m2m table configuration <table_configuration_m2m>`.
``can_create`` and ``create_label_column``
    ``can_create`` is ``true`` if the current actor can create a new row of the related table from just a label, and link it, using a :ref:`create item <M2MWriteView_create>` in the link API. ``create_label_column`` is the column that the label is for, the related table's :ref:`label column <table_configuration_label_column>`, if rows can be created from a label, otherwise ``null``. Creating needs ``can_add``, the :ref:`actions_insert_row` permission on the related table, and a related table that a row can be made for from its label alone: it has a label column, not a label template, its primary key is the single column ``other_column``, which is either an ``INTEGER`` primary key that SQLite assigns or the label column itself (such as a ``slug text primary key``), and every other column can be null, has a default or is generated. :ref:`Extra columns <many_to_many_extra_columns>` of the junction table that are required do not stop it, since they are set for the new link.
``extra_columns``
    The junction table's :ref:`extra columns <many_to_many_extra_columns>`, such as a ``role``, or an empty list if it has none. Each one is an object with the column's ``name``, its declared ``type`` (an empty string if it has none), ``notnull`` (``true`` if the column is ``NOT NULL``), ``has_default`` (``true`` if it has a default value), ``default`` (the default as a SQL expression, or ``null``), ``sqlite_type`` (the type affinity, such as ``TEXT``), ``column_type`` (an assigned :ref:`column type <table_configuration_column_types>` as ``{"type", "config"}``, or ``null``) and ``autocomplete_url`` (an :ref:`autocomplete endpoint <TableAutocompleteView>` if the column is a foreign key to a table with a single-column primary key, otherwise ``null``). A column that is ``notnull`` without a default must be given a value when a link is added.
``junction_kind``
    The :ref:`kind of junction table <many_to_many_detection>`: ``plain`` for a plain junction table, ``extra_columns`` for a junction table with extra columns, or ``repeatable`` for a repeatable junction table. Unless they are configured, the links of relationships through :ref:`repeatable junction tables <many_to_many_repeatable>` cannot be added, removed or changed through the relationship, by the link write API or the ``m2m`` key of the row APIs; the junction table's rows can still be changed with the ordinary row APIs.
``unique_pair``
    ``true`` if the junction table can link a pair of rows only once: its primary key, or a unique index without a ``where`` clause, is exactly the two foreign key columns, in either order. If it is ``false`` the same pair can be linked more than once, and removing the related row with the link API removes every link between them.
``pill_columns``, ``pill_columns_more`` and ``pill_columns_error``
    ``pill_columns`` lists the extra columns whose values are shown in each related row's pill on the table and row pages, as described in :ref:`many_to_many_pill_columns`, or is an empty list if none are shown. ``pill_columns_more`` is the number of the junction table's other extra columns, which the pills show as "+N" after the values: ``2`` for ``movie_crew (movie_id, person_id, job, department, credited)`` configured to show just ``job``. It is ``0`` when ``pill_columns`` is configured as ``false`` or ``[]``, or could not be used. A link gets a right half in its pill if it has a non-empty value in one of the ``pill_columns``, or if ``pill_columns_more`` is not ``0``. The tooltip of that right half lists every value in the link's ``through``. ``pill_columns_error`` is a message saying why the ``pill_columns`` :ref:`configuration <table_configuration_m2m>` of the relationship could not be used, such as an unknown column name, in which case ``pill_columns`` is empty, otherwise ``null``.
``timed_out`` and ``error``
    ``timed_out`` is ``true`` if the query for this relationship ran out of the time left of :ref:`setting_relationship_time_limit_ms`, which the relationships of a request share, and ``error`` is an error message if the query failed. In both cases ``rows`` is an empty object.
``rows``
    The related rows for each row on the page, keyed by that row's path - the same key that is used for :ref:`?_shape=object <json_api_shapes>`. Add ``row_paths`` to ``?_extra=`` to get the path of each row in ``rows``, in order. Every row on the page is included, even if it has no related rows, apart from rows whose linking column (usually the primary key, possibly another unique column) is ``null``, which cannot have any. The linking column is read for every row even if it is left out of the page with ``?_col=`` or ``?_nocol=``.

Each value in ``rows`` has these keys:

``total``
    The number of related rows, counted up to 10,000.
``total_capped``
    ``true`` if there are more than 10,000 related rows, in which case ``total`` is ``10000``.
``truncated``
    ``true`` if ``items`` does not include every related row.
``items``
    Up to ``?_m2m_size=`` related rows, in descending order of ``value``. Each has the ``value`` stored in the junction table, a ``label``, the ``url`` of the related row and its ``links``, described below. If the related table has no label column the label is the value as a string.
``url``
    The URL of the related table filtered to just the rows related to this row, using a ``?_m2m.`` filter.
``junction_rows_url``
    The URL of the junction table filtered to the links of this row: the rows whose ``near_column`` holds this row's value, such as ``/m2m/movie_tags?movie_id=2``. The value is the one in this row's linking column, which is the primary key unless the junction table's foreign key points at another column. The "via movie_tags" part of the row page's heading for the relationship links to it.

If the relationships themselves cannot be worked out, for example because reading the database schema failed, the ``m2m`` extra is an empty object and the response has a top-level ``m2m_error`` key with the message, such as ``"Could not detect many-to-many relationships: ..."``. The error is logged, and the table and row pages are shown without relationship columns or "Related tables" filters. The write APIs fail with an error in this case. Responses without that problem have no ``m2m_error`` key.

The same happens, without logging anything, on a build of SQLite that does not have its :ref:`JSON functions <many_to_many_json>`: the ``m2m`` extra is ``{}`` and ``m2m_error`` is ``"Many-to-many relationships are not shown: displaying them needs SQLite's JSON functions, which this build of SQLite does not have"``. Unlike a failure to work out the relationships, the write APIs still work on such a build.

If the table has more than 10 relationships and no ``m2m`` configuration list, the ``m2m`` extra has at most the first 10 detected. See :ref:`at most 10 relationships for each table <many_to_many_detection_limit>`.

.. _json_api_m2m_links:

Links
^^^^^

Each item's ``links`` is a list with one object for each link - each junction table row - between the two rows, usually just one. Relationships are only shown to actors who can view the junction table, so ``path`` and ``url`` are always included. Each link has these keys:

``path``
    The junction table row's path, as used in its row page URL: its primary key values, tilde-encoded and joined with commas, or its ``rowid`` if the junction table has no primary key.
``url``
    The URL of the junction table row's row page.
``through``
    The values of the junction table's :ref:`extra columns <many_to_many_extra_columns>` for this link. Left out for a junction table with no extra columns.
``truncated_columns``
    The names of the columns in ``through`` whose values were cut short, see :ref:`json_api_m2m_truncated`. Left out if none were.

Here is an item for a relationship whose junction table has an extra ``role`` column, from ``/m2m/movies/40.json?_extra=m2m``:

.. code-block:: json

    {
      "value": 175,
      "label": "Guido Lee 175",
      "url": "/m2m/people/175",
      "links": [
        {
          "path": "40,175",
          "url": "/m2m/movie_actors/40,175",
          "through": {
            "role": "Lead"
          }
        }
      ]
    }

If ``unique_pair`` is ``false`` the related row can be linked more than once, and ``links`` has one object for each link, in primary key order. Here ``reviews`` is configured as a relationship, and user 1 reviewed this movie twice:

.. code-block:: json

    {
      "value": 1,
      "label": "user1",
      "url": "/m2m/users/1",
      "links": [
        {
          "path": "83",
          "url": "/m2m/reviews/83",
          "through": {
            "stars": 2,
            "body": "First impression: not for me."
          }
        },
        {
          "path": "84",
          "url": "/m2m/reviews/84",
          "through": {
            "stars": 5,
            "body": "Second viewing: I was wrong."
          }
        }
      ]
    }

Up to 10 links are returned for each related row. If there are more, the item also has ``"links_truncated": true`` and a ``links_url``, the junction table filtered to every link between that pair, such as ``/fixtures/movie_actors?movie_id__exact=1&person_id__exact=7``. The table and row pages show a "+ more" link to it after that row's pills. ``total``, ``truncated`` and ``?_m2m_size=`` count related rows, so user 1 above counts once.

.. _json_api_m2m_truncated:

Values that are cut short
^^^^^^^^^^^^^^^^^^^^^^^^^

Text values in ``through`` longer than 100 characters are cut to their first 100 characters, counted in characters rather than bytes, and the link lists the names of the columns that were cut as ``truncated_columns``. Binary values are shown as a ``<Binary: N bytes>`` string. Numbers and labels are never cut:

.. code-block:: json

    {
      "path": "85",
      "url": "/m2m/reviews/85",
      "through": {
        "stars": 4,
        "body": "A slow first hour, then the best heist sequence I have seen in years. The score alone is worth the"
      },
      "truncated_columns": [
        "body"
      ]
    }

Add ``?_m2m_truncate=0`` to get every value in full, with no ``truncated_columns`` keys, as the row edit dialog does. ``0`` is the only value it takes: anything else is a ``400`` error. This applies to the ``m2m`` extra, for tables and rows, and to the pills on the HTML table and row pages. The ``m2m_through`` extra, and the responses of the write APIs, always return values in full.

.. _json_api_m2m_through:

The m2m_through extra
~~~~~~~~~~~~~~~~~~~~~

When a table is filtered using exactly one :ref:`?_m2m.NAME=value <json_api_table_m2m>` filter, ``?_extra=m2m_through`` adds an ``"m2m_through"`` key with the :ref:`extra columns <many_to_many_extra_columns>` of the links between each row and that value. ``/m2m/people.json?_m2m.movie_actors=1&_extra=m2m_through&_size=2`` returns the first two actors in movie 1, with their roles in that movie (abbreviated):

.. code-block:: json

    {
      "m2m_through": {
        "relationship": "movie_actors",
        "rows": {
          "37": {
            "links": [
              {
                "path": "1,37",
                "url": "/m2m/movie_actors/1,37",
                "through": {
                  "role": null
                }
              }
            ],
            "links_truncated": false
          },
          "177": {
            "links": [
              {
                "path": "1,177",
                "url": "/m2m/movie_actors/1,177",
                "through": {
                  "role": "Narrator"
                }
              }
            ],
            "links_truncated": false
          }
        }
      },
      "rows": [
        {
          "id": 37,
          "name": "Barbara Clarke 37"
        },
        {
          "id": 177,
          "name": "Barbara Hamilton 177"
        }
      ]
    }

``relationship`` is the name of the relationship used by the filter. ``rows`` maps the path of each row on the page to its links, using the same row paths as the ``rows`` of the :ref:`m2m extra <json_api_m2m_extra>` and the ``row_paths`` extra. Rows whose linking column is ``null`` are left out.

``links`` is always a list, with one entry for each junction table row that links the row to the filter's value, in the format of the :ref:`links <json_api_m2m_links>` of the ``m2m`` extra. A junction table that can link the same pair of rows more than once gives up to 10 links, and ``links_truncated`` is ``true`` if there were more. ``/m2m/users.json?_m2m.reviews=40&_extra=m2m_through`` returns the users who reviewed movie 40, one of whom reviewed it twice (abbreviated):

.. code-block:: json

    {
      "m2m_through": {
        "relationship": "reviews",
        "rows": {
          "1": {
            "links": [
              {
                "path": "83",
                "url": "/m2m/reviews/83",
                "through": {
                  "stars": 2,
                  "body": "First impression: not for me."
                }
              },
              {
                "path": "84",
                "url": "/m2m/reviews/84",
                "through": {
                  "stars": 5,
                  "body": "Second viewing: I was wrong."
                }
              }
            ],
            "links_truncated": false
          }
        }
      }
    }

``m2m_through`` is ``null`` without exactly one ``?_m2m.NAME=value`` filter, or if the junction table has no extra columns. If reading the links takes too long or fails, it is ``{}`` and the response has an ``m2m_through_error`` message.

.. _TableCountView:

Counting all matching rows
--------------------------

``POST /<database>/<table>/-/count`` returns an exact count of the rows matching the table's query string filters::

    POST /fixtures/facetable/-/count?state=CA

    {"ok": true, "count": 10}

The endpoint supports the same column, search and plugin filters as the table page. Pagination and display options such as ``_next``, ``_size`` and ``_sort`` do not affect the count.

This requires ``view-table`` permission. ``execute-sql`` permission is only needed if using ``_where`` filters.

Unlike the ``count`` extra, this count is not capped by the row count limit. The usual SQL time limit still applies; a timed-out count returns a 400 JSON error.

.. _TableAutocompleteView:

Table autocomplete
------------------

The ``/<database>/<table>/-/autocomplete`` endpoint returns up to 10 primary key
matches for a table, intended for building autocomplete interfaces such as
foreign key pickers.

::

    GET /<database>/<table>/-/autocomplete?q=search

The ``q`` parameter is required. If it is omitted or blank, the endpoint returns
an empty ``"rows"`` list.

The response includes a ``"pks"`` object containing the primary key value or
values for each row, and a ``"path"`` which is the last part of the URL to that
row's page, ``/<database>/<table>/<path>``. ``"path"`` is ``null`` for a row
with a null primary key, which has no page. If Datasette can detect a label
column, or one has been configured using ``label_column``, each row will also
include ``"label"``. A binary value is returned as a
``{"$base64": true, "encoded": "..."}`` object, as it is in table JSON.

.. code-block:: json

    {
        "rows": [
            {
                "pks": {
                    "id": 1
                },
                "path": "1",
                "label": "Example row"
            }
        ]
    }

The endpoint searches the primary key column or columns and the label column
using escaped SQL ``LIKE`` queries. A single-column primary key exact match is
returned first. Other matches are ordered by the shortest matching label value
where a label column is available.

The initial search runs with a 500ms time limit. If that query times out,
Datasette falls back to a prefix match against the first primary key column so
SQLite can use the primary key index.

.. _TableColumnValuesView:

Column values
-------------

The ``/<database>/<table>/-/column-values`` endpoint returns the distinct values
of one column of a table or view, with the number of rows that have each value.
The filter form on the table page uses it to suggest values for a filter.

::

    GET /<database>/<table>/-/column-values?column=category
    GET /<database>/<table>/-/column-values?column=category&q=search

The ``column`` parameter is required and must be a column of the table,
otherwise the endpoint returns a ``400`` error. It needs the same
:ref:`actions_view_table` permission as the table itself.

Without ``q``, the endpoint returns every value of the column, most common
first, provided the column has no more than :ref:`setting_default_facet_size`
distinct values. A column with more values than that returns an empty
``"values"`` list and ``"truncated": true``.

.. code-block:: json

    {
        "ok": true,
        "column": "category",
        "values": [
            {
                "value": "Graffiti",
                "count": 16152
            },
            {
                "value": "Pothole",
                "count": 13227
            }
        ],
        "truncated": false,
        "timed_out": false
    }

With ``q``, the endpoint returns up to 10 values that contain that text,
whatever the number of distinct values in the column. Values that start with
the text come first, then the most common. ``"truncated"`` is ``true`` if more
than 10 values matched.

Null values, empty strings and binary values are never returned.

One or more ``value`` parameters ask for the number of rows that have each of
those values instead, up to 100 of them. They are returned in the order they
were asked for, with a ``"count"`` of ``0`` for a value that no row has. The
filter form uses this to show how many rows point at each row it suggests for a
foreign key column.

::

    GET /<database>/<table>/-/column-values?column=agency_id&value=1&value=2

If that takes longer than the time limit every ``"count"`` is ``null`` and
``"timed_out"`` is ``true``.

Any other query string arguments filter the rows that are counted and searched,
in the same way as they filter :ref:`the table <table_arguments>`:
``?column=category&agency_id=2`` returns the categories of the rows with that
``agency_id``. The filter form sends its other filters, so the counts beside
its suggestions are of the rows those filters leave. To filter by a column
that is itself called ``column``, ``q`` or ``value``, use the ``__exact`` form,
such as ``?column=category&value__exact=3``.

Each query runs with a 500ms time limit. If counting the rows for each value
takes longer than that the values are returned with a ``"count"`` of ``null``,
and a search then only returns values that start with ``q``. If that takes too
long as well, ``"values"`` is empty and ``"timed_out"`` is ``true``.

.. _table_arguments:

Table arguments
---------------

The Datasette table view takes a number of special query string arguments.

Column filter arguments
~~~~~~~~~~~~~~~~~~~~~~~

You can filter the data returned by the table based on column values using a query string argument.

``?column__exact=value`` or ``?_column=value``
    Returns rows where the specified column exactly matches the value.

    A value that looks like a number matches numbers as well as text if the column has no declared type, which is the case for a column in a view that is calculated by an expression such as ``count(*)`` or ``sum(amount)``. ``?total=5`` returns rows where ``total`` is the number ``5`` or the text ``"5"``. The same applies to ``__not``, ``__in`` and ``__notin``.

``?column__not=value``
    Returns rows where the column does not match the value.

``?column__contains=value``
    Rows where the string column contains the specified value (``column like "%value%"`` in SQL).

``?column__notcontains=value``
    Rows where the string column does not contain the specified value (``column not like "%value%"`` in SQL).

``?column__endswith=value``
    Rows where the string column ends with the specified value (``column like "%value"`` in SQL).

``?column__startswith=value``
    Rows where the string column starts with the specified value (``column like "value%"`` in SQL).

``?column__gt=value``
    Rows which are greater than the specified value.

``?column__gte=value``
    Rows which are greater than or equal to the specified value.

``?column__lt=value``
    Rows which are less than the specified value.

``?column__lte=value``
    Rows which are less than or equal to the specified value.

``?column__like=value``
    Match rows with a LIKE clause, case insensitive and with ``%`` as the wildcard character.

``?column__notlike=value``
    Match rows that do not match the provided LIKE clause.

``?column__glob=value``
    Similar to LIKE but uses Unix wildcard syntax and is case sensitive.

``?column__in=value1,value2,value3``
    Rows where column matches any of the provided values.

    You can use a comma separated string, or you can use a JSON array.

    The JSON array option is useful if one of your matching values itself contains a comma:

    ``?column__in=["value","value,with,commas"]``

``?column__notin=value1,value2,value3``
    Rows where column does not match any of the provided values. The inverse of ``__in=``. Also supports JSON arrays.

``?column__arraycontains=value``
    Works against columns that contain JSON arrays - matches if any of the values in that array match the provided value.

    This is only available if the ``json1`` SQLite extension is enabled.

``?column__arraynotcontains=value``
    Works against columns that contain JSON arrays - matches if none of the values in that array match the provided value.

    This is only available if the ``json1`` SQLite extension is enabled.

``?column__date=value``
    Column is a datestamp occurring on the specified YYYY-MM-DD date, e.g. ``2018-01-02``.

``?column__isnull=1``
    Matches rows where the column is null.

``?column__notnull=1``
    Matches rows where the column is not null.

``?column__isblank=1``
    Matches rows where the column is blank, meaning null or the empty string.

``?column__notblank=1``
    Matches rows where the column is not blank.

.. _json_api_table_arguments:

Special table arguments
~~~~~~~~~~~~~~~~~~~~~~~

``?_col=COLUMN1&_col=COLUMN2``
    List specific columns to display. These will be shown along with any primary keys. A single empty ``?_col=`` shows the primary keys alone.

    This is the complete list of columns for the table page, including its relationship columns, in the order to show them. A relationship column is ``m2m:`` and the name of a :ref:`many-to-many relationship <many_to_many>`, such as ``m2m:movie_actors``, or ``ref:`` and a table and column with a foreign key that points at this table, such as ``ref:reviews.movie_id``. For example ``?_col=title&_col=m2m:movie_actors&_col=year``. With ``?_col=``, relationship columns it does not list are not shown. Without it, the default relationship columns follow the table's own columns. Any relationship that can be shown can be listed, including many-to-many relationships beyond the first ten, and an unknown one is a ``400`` error. A column of the table whose name looks like a relationship column, such as ``m2m:x``, is still a column of the table.

    The "Choose columns" dialog, opened by the Columns button above the table, sets this, as does dragging a heading to move or hide its column. Each heading of the HTML table has its value as a ``data-col-value`` attribute.

    Relationship columns only affect the HTML table and the ``m2m`` extra: they do not change the columns returned for each row.

``?_nocol=COLUMN1&_nocol=COLUMN2``
    List specific columns to hide - any column not listed will be displayed. Primary keys cannot be hidden. This hides relationship columns too, such as ``?_nocol=m2m:movie_actors``.

``?_labels=on/off``
    Expand foreign key references for every possible column. See below.

``?_label=COLUMN1&_label=COLUMN2``
    Expand foreign key references for one or more specified columns.

``?_size=1000`` or ``?_size=max``
    Sets a custom page size. This cannot exceed the ``max_returned_rows`` limit
    passed to ``datasette serve``. Use ``max`` to get ``max_returned_rows``.

``?_sort=COLUMN``
    Sorts the results by the specified column.

``?_sort_desc=COLUMN``
    Sorts the results by the specified column in descending order.

``?_search=keywords``
    For SQLite tables that have been configured for
    `full-text search <https://www.sqlite.org/fts3.html>`_ executes a search
    with the provided keywords.

``?_search_COLUMN=keywords``
    Like ``_search=`` but allows you to specify the column to be searched, as
    opposed to searching all columns that have been indexed by FTS.

``?_searchmode=raw``
    With this option, queries passed to ``?_search=`` or ``?_search_COLUMN=`` will
    not have special characters escaped. This means you can make use of the full
    set of `advanced SQLite FTS syntax <https://www.sqlite.org/fts5.html#full_text_query_syntax>`__,
    though this could potentially result in errors if the wrong syntax is used.

``?_where=SQL-fragment``
    If the :ref:`actions_execute_sql` permission is enabled, this parameter
    can be used to pass one or more additional SQL fragments to be used in the
    `WHERE` clause of the SQL used to query the table.

    This is particularly useful if you are building a JavaScript application
    that needs to do something creative but still wants the other conveniences
    provided by the table view (such as faceting) and hence would like not to
    have to construct a completely custom SQL query.

    Some examples:

    * `facetable?_where=_neighborhood like "%c%"&_where=_city_id=3 <https://latest.datasette.io/fixtures/facetable?_where=_neighborhood%20like%20%22%c%%22&_where=_city_id=3>`__
    * `facetable?_where=_city_id in (select id from facet_cities where name != "Detroit") <https://latest.datasette.io/fixtures/facetable?_where=_city_id%20in%20(select%20id%20from%20facet_cities%20where%20name%20!=%20%22Detroit%22)>`__

.. _json_api_table_m2m:

``?_m2m.TABLE=value``
    Filter rows by a many-to-many relationship through another table, known as a junction table. ``TABLE`` must have a foreign key to the current table and a foreign key to a third table, and ``value`` is a value of that second foreign key, usually the primary key of a row in the third table.

    For example, ``roadside_attraction_characteristics`` has an ``attraction_id`` foreign key to ``roadside_attractions`` and a ``characteristic_id`` foreign key to ``attraction_characteristic``. To show just the attractions that have the characteristic with ID 1 ("Museum"):

    ``?_m2m.roadside_attraction_characteristics=1``

    Here's `an example <https://latest.datasette.io/fixtures/roadside_attractions?_m2m.roadside_attraction_characteristics=1>`__.

    Add a lookup to the key to change how the value is matched:

    * ``?_m2m.TABLE=value`` or ``?_m2m.TABLE__exact=value``: rows related to ``value``.
    * ``?_m2m.TABLE__not=value``: rows not related to ``value``, including rows with no related rows at all.
    * ``?_m2m.TABLE__in=value1,value2``: rows related to any of the values. A JSON list such as ``["value1","value2"]`` can be used for values that contain commas.
    * ``?_m2m.TABLE__notin=value1,value2``: rows related to none of the values.

    Repeating a key requires all of the values: ``?_m2m.TABLE=1&_m2m.TABLE=2`` returns rows that are related to both 1 and 2.

    If the junction table has more than one foreign key to other tables, or both of its foreign keys point at the current table (for example a ``follows`` table with ``follower_id`` and ``followed_id`` columns), name the foreign key column to match against: ``?_m2m.TABLE.COLUMN=value``. The other foreign key to the current table is then used to find the matching rows.

    Table and column names that contain a full stop must be :ref:`tilde encoded <internals_tilde_encoding>`, so ``.`` is written as ``~2E``.

    A table or column name that itself ends in ``__not``, ``__in``, ``__notin`` or ``__exact``, such as a junction table called ``tags__in``, would be read as that lookup, so add ``__exact`` to filter by it: ``?_m2m.tags__in__exact=1``, or ``?_m2m.tags__in__not=1`` for the other lookups. The URLs that Datasette builds for these filters, such as the "N total" links, facet links and the filter form, do this for you.

    The actor must have permission to view the junction table. A junction table the actor cannot view returns the same ``400`` error as one that does not exist.

    Use :ref:`facet_by_m2m` to show counts for each related value, with links that apply these filters. The filter form on the HTML table page shows these filters as rows alongside the column filters, and can add them, see :ref:`many_to_many_filter_form`.

    The names used by these filters are the same :ref:`relationship names <many_to_many_names>` that Datasette uses when it shows :ref:`many-to-many relationships <many_to_many>` on table and row pages, and the "N total" links on those pages use these filters.

    This replaces the ``?_through={json}`` parameter from earlier releases. For now a table URL with ``?_through={"table": "TABLE", "column": "COLUMN", "value": "value"}`` redirects to the same URL with ``?_m2m.TABLE.COLUMN=value`` in its place, see the :ref:`upgrade guide <upgrade_guide_v1_through>`. This redirect will be removed in a later release.

.. _json_api_table_ref:

``?_ref.TABLE.COLUMN=1``
    Filter rows by whether another table has rows that point at them. ``TABLE`` is a table with a foreign key column ``COLUMN`` that references the primary key of the current table.

    * ``?_ref.TABLE.COLUMN=1``: rows that at least one row of ``TABLE`` points at.
    * ``?_ref.TABLE.COLUMN=0``: rows that no row of ``TABLE`` points at.

    For example, if ``requests`` has an ``agency_id`` foreign key to ``agencies``, ``/city/agencies?_ref.requests.agency_id=0`` shows the agencies that have no requests.

    Any other value is a ``400`` error. ``?_ref.TABLE.COLUMN__exact=1`` means the same as ``?_ref.TABLE.COLUMN=1``.

    The filter form on the HTML table page lists these foreign keys in its column menu as "Tables that link here", with the operators "has any" and "has none".

    These are the same foreign keys that the table page can show as a column listing the rows that point at each row. The current table must have a single-column primary key, the foreign key must be a single column that references it, that column must have an index and the actor must have permission to view ``TABLE``. Anything else is a ``400`` error, including a table the actor cannot view. Like those columns, these filters need SQLite's :ref:`JSON functions <many_to_many_json>`.

    Table and column names that contain a full stop must be :ref:`tilde encoded <internals_tilde_encoding>`, so ``.`` is written as ``~2E``.

``?_next=TOKEN``
    Pagination by continuation token - pass the token that was returned in the
    ``"next"`` property by the previous page.

``?_facet=column``
    Facet by column. Can be applied multiple times, see :ref:`facets`. Only works on the default JSON output, not on any of the custom shapes.

``?_facet_size=100``
    Increase the number of facet results returned for each facet. Use ``?_facet_size=max`` for the maximum available size, determined by :ref:`setting_max_returned_rows`.

``?_nofacet=1``
    Disable all facets and facet suggestions for this page, including any defined by :ref:`facets_metadata`.

``?_nosuggest=1``
    Disable facet suggestions for this page.

``?_nocount=1``
    Disable the ``select count(*)`` query used on this page - a count of ``None`` will be returned instead.

``?_m2m_size=N``
    The number of related rows to show for each :ref:`many-to-many relationship <many_to_many>`, up to 100. Defaults to 5 on the table page and 20 on the row page. Also applies to the :ref:`m2m extra <json_api_m2m>` and the responses of the :ref:`link API <M2MWriteView>`. A larger value is treated as 100, and a value that is not an integer, or is negative, returns a ``400`` error. ``?_m2m_size=0`` returns just the counts.

``?_m2m_truncate=0``
    Return the text values of the extra columns of :ref:`many-to-many <many_to_many>` links in full, rather than cut to 100 characters, in the pills on the HTML table and row pages and in the ``m2m`` extra. See :ref:`json_api_m2m_truncated`.

.. _expand_foreign_keys:

Expanding foreign key references
--------------------------------

Datasette can detect foreign key relationships and resolve those references into
labels. The HTML interface does this by default for every detected foreign key
column - you can turn that off using ``?_labels=off``.

You can request foreign keys be expanded in JSON using the ``_labels=on`` or
``_label=COLUMN`` special query string parameters. Here's what an expanded row
looks like:

.. code-block:: json

    [
        {
            "rowid": 1,
            "TreeID": 141565,
            "qLegalStatus": {
                "value": 1,
                "label": "Permitted Site"
            },
            "qSpecies": {
                "value": 1,
                "label": "Myoporum laetum :: Myoporum"
            },
            "qAddress": "501X Baker St",
            "SiteOrder": 1
        }
    ]

The column in the foreign key table that is used for the label can be specified
in ``datasette.yaml`` - see :ref:`table_configuration_label_column`.

A value is only expanded if a label was found for it. A foreign key that refers
to a table with no label column is returned as the plain value, as is a value
that does not match a row in the other table.

.. _json_api_discover_alternate:

Discovering the JSON for a page
-------------------------------

Most of the HTML pages served by Datasette provide a mechanism for discovering their JSON equivalents using the HTML ``link`` mechanism.

You can find this near the top of the source code of those pages, looking like this:

.. code-block:: html

    <link rel="alternate"
      type="application/json+datasette"
      href="https://latest.datasette.io/fixtures/sortable.json">

The JSON URL is also made available in a ``Link`` HTTP header for the page::

    Link: <https://latest.datasette.io/fixtures/sortable.json>; rel="alternate"; type="application/json+datasette"

.. _json_api_cors:

Enabling CORS
-------------

If you start Datasette with the ``--cors`` option, each JSON endpoint will be
served with the following additional HTTP headers:

.. [[[cog
    from datasette.utils import add_cors_headers
    import textwrap
    headers = {}
    add_cors_headers(headers)
    output = "\n".join("{}: {}".format(k, v) for k, v in headers.items())
    cog.out("\n::\n\n")
    cog.out(textwrap.indent(output, '    '))
    cog.out("\n\n")
.. ]]]

::

    Access-Control-Allow-Origin: *
    Access-Control-Allow-Headers: Authorization, Content-Type
    Access-Control-Expose-Headers: Link, Datasette-Truncated, Datasette-Max-Returned-Rows
    Access-Control-Allow-Methods: GET, POST, HEAD, OPTIONS
    Access-Control-Max-Age: 3600

.. [[[end]]]

This allows JavaScript running on any domain to make cross-origin
requests to interact with the Datasette API.

If you start Datasette without the ``--cors`` option only JavaScript running on
the same domain as Datasette will be able to access the API.

Here's how to serve ``data.db`` with CORS enabled::

    datasette data.db --cors

To allow only specific sites, list their origins in the ``cors`` block of
``datasette.yaml`` instead. Datasette then sends these headers only to requests
from those origins, with ``Access-Control-Allow-Origin`` set to the origin of
the request. See :ref:`configuration_reference_cors`.

.. _json_api_write:

The JSON write API
------------------

Datasette provides a write API for JSON data. This is a POST-only API that requires an authenticated API token, see :ref:`CreateTokenView`. The token will need to have the specified :ref:`authentication_permissions`.

The request body is always parsed as JSON, regardless of the request's ``Content-Type`` header - a body that is not valid JSON returns a ``400`` error. Cross-site request forgery is prevented by Datasette's ``Origin`` and ``Sec-Fetch-Site`` header checks rather than by content type requirements.

The row-based write APIs can write :ref:`binary values in JSON <binary_json_format>` using Datasette's Base64 representation for BLOB data.

Structured inserts, upserts, updates and deletes only support ordinary SQLite tables. Virtual tables and their internal shadow tables are rejected, including when adding rows to an existing table through the create-table API. Writes to ordinary content tables can still update full-text search indexes through configured triggers.

.. _ExecuteWriteView:

Executing write SQL
~~~~~~~~~~~~~~~~~~~

Actors with the :ref:`actions_execute_write_sql` permission can execute arbitrary writable SQL against a mutable database using ``/-/execute-write``.

::

    POST /<database>/-/execute-write
    Content-Type: application/json
    Authorization: Bearer dstok_<rest-of-token>

The request body must include a ``"sql"`` string. Named SQL parameters can be provided using the optional ``"params"`` object:

.. code-block:: json

    {
        "sql": "insert into dogs (name) values (:name)",
        "params": {
            "name": "Cleo"
        }
    }

The SQL must be writable. Read-only ``select`` queries should use the regular :ref:`custom SQL query JSON API <json_api_custom_sql>` instead.

Datasette analyzes the SQL before executing it. The actor must have ``execute-write-sql`` permission for the database, and must also have any permissions required by the operations in the SQL. For example, inserts and updates against a table require ``insert-row``, ``update-row`` and ``delete-row`` permissions for that table. Reads performed as part of the write, such as ``insert into dogs select ... from other_table``, require ``view-table`` permission on the source table. Schema changes require ``create-table``, ``alter-table`` or ``drop-table`` permissions as appropriate.

Unsupported SQL operations are rejected by default. ``VACUUM`` is not allowed in arbitrary write SQL, and writes to SQLite virtual tables or shadow tables are rejected. SQL functions are allowed and are not separately restricted by Datasette permissions.

A successful response includes a message, the SQLite ``rowcount``, a ``"rows"``
list, a ``"truncated"`` flag and a summary of the operations that were executed:

The shape of the ``"analysis"`` block is not part of the :ref:`stable API <json_api_stability>` and may change in future Datasette releases.

.. code-block:: json

    {
        "ok": true,
        "message": "Query executed, 1 row affected",
        "rowcount": 1,
        "rows": [],
        "truncated": false,
        "analysis": [
            {
                "operation": "insert",
                "database": "data",
                "table": "dogs",
                "required_permission": "insert-row, update-row, delete-row",
                "source": null
            }
        ]
    }

If SQLite reports ``-1`` for the row count, the message will be ``"Query executed"``.

For most write statements ``"rows"`` will be an empty list and ``"truncated"``
will be ``false``. If the SQL uses SQLite's ``RETURNING`` clause, ``"rows"``
will contain returned rows using the same default representation as table and
query JSON responses. ``"truncated"`` indicates if more rows were returned than
the execute-write returning row limit, which defaults to 10:

.. code-block:: json

    {
        "ok": true,
        "message": "Query executed, 1 row affected",
        "rowcount": 1,
        "rows": [
            {
                "id": 1,
                "name": "Cleo"
            }
        ],
        "truncated": false,
        "analysis": [
            {
                "operation": "insert",
                "database": "data",
                "table": "dogs",
                "required_permission": "insert-row, update-row, delete-row",
                "source": null
            },
            {
                "operation": "read",
                "database": "data",
                "table": "dogs",
                "required_permission": "view-table",
                "source": null
            }
        ]
    }

Errors use the :ref:`standard Datasette error format <json_api_errors>`:

.. code-block:: json

    {
        "ok": false,
        "error": "Permission denied: need execute-write-sql",
        "errors": [
            "Permission denied: need execute-write-sql"
        ],
        "status": 403
    }

.. _TableInsertView:

Inserting rows
~~~~~~~~~~~~~~

This requires the :ref:`actions_insert_row` permission.

A single row can be inserted using the ``"row"`` key:

::

    POST /<database>/<table>/-/insert
    Content-Type: application/json
    Authorization: Bearer dstok_<rest-of-token>

.. code-block:: json

    {
        "row": {
            "column1": "value1",
            "column2": "value2"
        }
    }

Column values can use the :ref:`binary value JSON format <binary_json_format>` to write BLOB data.

If successful, this will return a ``201`` status code and the newly inserted row, for example:

.. code-block:: json

    {
        "rows": [
            {
                "id": 1,
                "column1": "value1",
                "column2": "value2"
            }
        ],
        "row_paths": ["1"]
    }

``row_paths`` has the path of each returned row, in the same order, as used in its row page URL and by the :ref:`row_paths table extra <json_api_extras_table>`: ``/<database>/<table>/1`` here. A row with a ``null`` primary key has no row page, so its path is ``null``.

To insert multiple rows at a time, use the same API method but send a list of dictionaries as the ``"rows"`` key:

::

    POST /<database>/<table>/-/insert
    Content-Type: application/json
    Authorization: Bearer dstok_<rest-of-token>

.. code-block:: json

    {
        "rows": [
            {
                "column1": "value1",
                "column2": "value2"
            },
            {
                "column1": "value3",
                "column2": "value4"
            }
        ]
    }

If successful, this will return a ``201`` status code and a ``{"ok": true}`` response body.

The maximum number rows that can be submitted at once defaults to 100, but this can be changed using the :ref:`setting_max_insert_rows` setting.

To return the newly inserted rows, add the ``"return": true`` key to the request body:

.. code-block:: json

    {
        "rows": [
            {
                "column1": "value1",
                "column2": "value2"
            },
            {
                "column1": "value3",
                "column2": "value4"
            }
        ],
        "return": true
    }

This will return the same ``"rows"`` and ``"row_paths"`` keys as the single row example above. There is a small performance penalty for using this option.

If the table does not have an explicit primary key, each returned row will include the ``rowid`` that SQLite assigned to it. You can also set the ``rowid`` yourself by including it as a key in the row.

If any of your rows have a primary key that is already in use, you will get an error and none of the rows will be inserted:

.. code-block:: json

    {
        "ok": false,
        "error": "UNIQUE constraint failed: new_table.id",
        "errors": [
            "UNIQUE constraint failed: new_table.id"
        ],
        "status": 400
    }

Pass ``"ignore": true`` to ignore these errors and insert the other rows:

.. code-block:: json

    {
        "rows": [
            {
                "id": 1,
                "column1": "value1",
                "column2": "value2"
            },
            {
                "id": 2,
                "column1": "value3",
                "column2": "value4"
            }
        ],
        "ignore": true
    }

The response then says how many of the rows were inserted and how many were ignored:

.. code-block:: json

    {
        "ok": true,
        "inserted": 1,
        "ignored": 1
    }

Or you can pass ``"replace": true`` to replace any rows with conflicting primary keys with the new values. This requires the :ref:`actions_update_row` permission.

Pass ``"alter: true`` to automatically add any missing columns to the table. This requires the :ref:`actions_alter_table` permission.

.. _TableInsertView_compact:

Inserting many rows in a compact form
^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^

Larger batches of rows can name their columns once, in a ``columns`` list, with each of the ``rows`` as a list of values in the same order:

.. code-block:: json

    {
        "columns": ["id", "column1", "column2"],
        "rows": [
            [1, "value1", "value2"],
            [2, "value3", "value4"]
        ]
    }

- The :ref:`setting_max_insert_rows` limit does not apply to this form. The number of rows is limited by the size of the request body, 10MB unless the :ref:`setting_max_post_body_bytes` setting has changed it.
- All of the rows in a request are inserted in one transaction: if any of them fails, none are inserted.
- Every row must have exactly one value for each of the ``columns``. Use ``null`` for a missing value.
- ``"ignore"``, ``"replace"``, ``"alter"`` and ``"return"`` work as they do for a list of objects. ``"row"`` cannot be used with ``"columns"``.
- Values can use the :ref:`binary value JSON format <binary_json_format>`.

The :ref:`upsert API <TableUpsertView>` accepts the same form. The ``columns`` must include the table's primary key columns.

Datasette's own dialogs for importing CSV and TSV files use this form.

.. _TableInsertView_m2m:

Linking a new row to other rows
^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^

The ``m2m`` key inserts a row along with its :ref:`many-to-many links <many_to_many>`, in one transaction. It maps :ref:`relationship names <many_to_many_names>` to the body that the :ref:`link API <M2MWriteView>` takes for that relationship, usually an ``add`` list:

.. code-block:: json

    {
        "row": {"title": "Alien"},
        "m2m": {
            "movie_tags": {"add": [5, {"create": {"tag": "noir"}}]},
            "movie_actors": {"add": [{"value": 3, "through": {"role": "Lead"}}]}
        }
    }

- The row is inserted, then each relationship's links are written, in the order given. If anything fails, nothing is inserted.
- ``m2m`` can only be used when inserting exactly one row, and not with ``"ignore": true``, ``"replace": true`` or the :ref:`upsert API <TableUpsertView>`.
- All of the relationships together can have at most 1,000 ``add``, ``update`` and ``remove`` items, the same limit as the link API. A request with more is a ``400`` error, such as ``A request can have at most 1000 add, update and remove items in all, got 1001``.
- Everything else is as described for the link API: the values to link must exist, required extra columns must be given values, and so on.

The response gains an ``m2m`` object with, for each relationship, what the link API returns for it.

Everything that can be checked is checked before anything is written, and every error found is returned. Errors about a relationship start with ``m2m.<name>:``:

.. code-block:: json

    {
        "ok": false,
        "error": "m2m.movie_actors: Unknown column for movie_actors: rol. Its extra columns are: role; m2m.nope: Invalid _m2m: nope is not a many-to-many table for movies",
        "errors": [
            "m2m.movie_actors: Unknown column for movie_actors: rol. Its extra columns are: role",
            "m2m.nope: Invalid _m2m: nope is not a many-to-many table for movies"
        ],
        "status": 400
    }

The status is ``403`` if any of them is a permission error, otherwise ``400``. Errors found while writing roll back the whole request and are reported in the same way.

This needs :ref:`actions_insert_row` and :ref:`actions_view_table` on the table, plus the permissions the link API needs for each relationship. The row's ``insert-rows`` :ref:`event <events>` is recorded first, then the link API's events for each relationship.

.. _TableUpsertView:

Upserting rows
~~~~~~~~~~~~~~

An upsert is an insert or update operation. If a row with a matching primary key already exists it will be updated - otherwise a new row will be inserted.

The upsert API is mostly the same shape as the :ref:`insert API <TableInsertView>`. It requires both the :ref:`actions_insert_row` and :ref:`actions_update_row` permissions.

It also accepts the same :ref:`binary value JSON format <binary_json_format>`.

::

    POST /<database>/<table>/-/upsert
    Content-Type: application/json
    Authorization: Bearer dstok_<rest-of-token>

.. code-block:: json

    {
        "rows": [
            {
                "id": 1,
                "title": "Updated title for 1",
                "description": "Updated description for 1"
            },
            {
                "id": 2,
                "description": "Updated description for 2",
            },
            {
                "id": 3,
                "title": "Item 3",
                "description": "Description for 3"
            }
        ]
    }

Imagine a table with a primary key of ``id`` and which already has rows with ``id`` values of ``1`` and ``2``.

The above example will:

- Update the row with ``id`` of ``1`` to set both ``title`` and ``description`` to the new values
- Update the row with ``id`` of ``2`` to set ``title`` to the new value - ``description`` will be left unchanged
- Insert a new row with ``id`` of ``3`` and both ``title`` and ``description`` set to the new values

Similar to ``/-/insert``, a ``row`` key with an object can be used instead of a ``rows`` array to upsert a single row.

The :ref:`compact form <TableInsertView_compact>`, a ``columns`` list with each of the ``rows`` as a list of values, can be used here too.

If successful, this will return a ``200`` status code and a ``{"ok": true}`` response body. This is deliberately different from the ``201`` returned by :ref:`insert <TableInsertView>`: an upsert may update existing rows without creating anything, so it does not claim resource creation.

Add ``"return": true`` to the request body to return full copies of the affected rows after they have been inserted or updated:

.. code-block:: json

    {
        "rows": [
            {
                "id": 1,
                "title": "Updated title for 1",
                "description": "Updated description for 1"
            },
            {
                "id": 2,
                "description": "Updated description for 2",
            },
            {
                "id": 3,
                "title": "Item 3",
                "description": "Description for 3"
            }
        ],
        "return": true
    }

This will return the following:

.. code-block:: json

    {
        "ok": true,
        "rows": [
            {
                "id": 1,
                "title": "Updated title for 1",
                "description": "Updated description for 1"
            },
            {
                "id": 2,
                "title": "Item 2",
                "description": "Updated description for 2"
            },
            {
                "id": 3,
                "title": "Item 3",
                "description": "Description for 3"
            }
        ],
        "row_paths": ["1", "2", "3"]
    }

When using upsert you must provide the primary key column (or columns if the table has a compound primary key) for every row, or you will get a ``400`` error:

.. code-block:: json

    {
        "ok": false,
        "error": "Row 0 is missing primary key column(s): \"id\"",
        "errors": [
            "Row 0 is missing primary key column(s): \"id\""
        ],
        "status": 400
    }

If your table does not have an explicit primary key you should pass the SQLite ``rowid`` key instead.

Pass ``"alter: true`` to automatically add any missing columns to the table. This requires the :ref:`actions_alter_table` permission.

.. _RowUpdateView:

Updating a row
~~~~~~~~~~~~~~

To update a row, make a ``POST`` to ``/<database>/<table>/<row-pks>/-/update``. This requires the :ref:`actions_update_row` permission.

::

    POST /<database>/<table>/<row-pks>/-/update
    Content-Type: application/json
    Authorization: Bearer dstok_<rest-of-token>

.. code-block:: json

    {
        "update": {
            "text_column": "New text string",
            "integer_column": 3,
            "float_column": 3.14
        }
    }

``<row-pks>`` here is the :ref:`tilde-encoded <internals_tilde_encoding>` primary key value of the row to update - or a comma-separated list of primary key values if the table has a composite primary key.

You only need to pass the columns you want to update. Any other columns will be left unchanged.

Updated values can use the :ref:`binary value JSON format <binary_json_format>`.

If successful, this will return a ``200`` status code and a ``{"ok": true}`` response body.

Add ``"return": true`` to the request body to return the updated row:

.. code-block:: json

    {
        "update": {
            "title": "New title"
        },
        "return": true
    }

The returned JSON will look like this:

.. code-block:: json

    {
        "ok": true,
        "rows": [
            {
                "id": 1,
                "title": "New title",
                "other_column": "Will be present here too"
            }
        ]
    }

Any errors will use the :ref:`standard error format <json_api_errors>`, with a ``400`` status code for a bad input or a ``403`` status code for an authentication or permission error.

Pass ``"alter: true`` to automatically add any missing columns to the table. This requires the :ref:`actions_alter_table` permission.

.. _RowUpdateView_m2m:

Changing a row and its links together
^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^

The ``m2m`` key changes the row's :ref:`many-to-many links <many_to_many>` along with its columns, in one transaction. It works like the ``m2m`` key of the :ref:`insert API <TableInsertView_m2m>`, with ``add``, ``update`` and ``remove`` lists for each relationship. The row edit dialog saves a row and its links with a single request like this:

.. code-block:: json

    {
        "update": {"title": "New title"},
        "m2m": {
            "movie_tags": {"add": [5, {"create": {"tag": "noir"}}], "remove": [9]},
            "movie_actors": {"update": [{"value": 3, "through": {"role": "Lead"}}]}
        }
    }

- The columns are updated first, then each relationship's links are changed, in the order given. If anything fails, nothing is changed.
- ``update`` can be left out, or be ``{}``, to change only links.
- A request cannot change both the column that a relationship links with, usually the primary key, and that relationship's links.
- All of the relationships together can have at most 1,000 ``add``, ``update`` and ``remove`` items, the same limit as the link API. A request with more is a ``400`` error, such as ``A request can have at most 1000 add, update and remove items in all, got 1001``.

The response has an ``m2m`` object with, for each relationship, what the :ref:`link API <M2MWriteView>` returns for it.

Errors are reported as they are for the insert API: all of them together, those about a relationship starting with ``m2m.<name>:``, such as ``m2m.movie_tags: Permission denied: need delete-row on movie_tags``, with a ``403`` status if any is a permission error and ``400`` otherwise. A row that was deleted while the request was handled is a ``404``.

A request that changes columns needs :ref:`actions_update_row` on the table. A request that only changes links does not: like the link API, it needs :ref:`actions_view_table` on the table. Each relationship needs the same permissions as it does for the link API.

The row's ``update-row`` :ref:`event <events>` is recorded if any columns changed, then the link API's events for each relationship.

.. _RowDeleteView:

Deleting a row
~~~~~~~~~~~~~~

To delete a row, make a ``POST`` to ``/<database>/<table>/<row-pks>/-/delete``. This requires the :ref:`actions_delete_row` permission.

::

    POST /<database>/<table>/<row-pks>/-/delete
    Content-Type: application/json
    Authorization: Bearer dstok_<rest-of-token>

``<row-pks>`` here is the :ref:`tilde-encoded <internals_tilde_encoding>` primary key value of the row to delete - or a comma-separated list of primary key values if the table has a composite primary key.

If successful, this will return a ``200`` status code and a ``{"ok": true}`` response body.

Any errors will use the :ref:`standard error format <json_api_errors>`, with a ``400`` status code for a bad input or a ``403`` status code for an authentication or permission error.

Datasette does not turn on SQLite's foreign key enforcement, so deleting a row does not delete rows in other tables that reference it, even if their foreign keys use ``ON DELETE CASCADE``. Those rows are left pointing at the deleted row's old ID, which SQLite can give to a row inserted later. The optional request body described below can also delete the row's :ref:`many-to-many links <RowDeleteView_delete_m2m>` and :ref:`clear the foreign keys <RowDeleteView_clear_references>` of other rows that reference it, in the same transaction as the row.

The body is optional. To delete links or clear references along with the row, send a JSON object with ``delete_m2m``, ``clear_references`` or both; any other key is a ``400`` error. Send it as ``application/json``: a body with that content type must be valid JSON. A request with no body, or a form body, deletes just the row.

Here is a request that deletes a movie, its links to people through ``movie_actors`` and ``movie_crew``, and keeps its reviews and trailers, clearing their ``movie_id``:

::

    POST /m2m/movies/41/-/delete
    Content-Type: application/json
    Authorization: Bearer dstok_<rest-of-token>

.. code-block:: json

    {
        "delete_m2m": ["movie_actors", "movie_crew"],
        "clear_references": ["reviews.movie_id", "trailers.movie_id"]
    }

The response says how many junction table rows were deleted for each relationship, and how many rows were changed for each reference:

.. code-block:: json

    {
        "ok": true,
        "m2m_deleted": {
            "movie_actors": 9,
            "movie_crew": 4
        },
        "references_cleared": {
            "reviews.movie_id": 3,
            "trailers.movie_id": 1
        }
    }

``m2m_deleted`` is only included if the request has ``delete_m2m``, and ``references_cleared`` only if it has ``clear_references``. Without either key the response is ``{"ok": true}``.

Everything happens in one transaction: the links are deleted and the references cleared, then the row is deleted. Every check is made before anything is written, and if any part fails nothing is changed.

To see what points at a row before deleting it, request the row JSON with ``?_extra=m2m,foreign_key_tables,foreign_key_details&_m2m_size=0``, as the row delete dialog does. ``m2m`` lists the row's relationships and their counts, ``foreign_key_tables`` counts the rows in each table that reference it, and ``foreign_key_details`` says, for each of those foreign keys, whether it can be cleared and the ``reference`` name to pass to ``clear_references``. Match the items of the last two on ``other_table`` and ``other_column``. Each extra is described in full under :ref:`json_api_extras_row`.

.. _RowDeleteView_delete_m2m:

Deleting many-to-many links along with a row
^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^

``delete_m2m`` is a list of :ref:`relationship names <many_to_many_names>`. Every junction table row of those relationships that points at the row is deleted, along with the values of its :ref:`extra columns <many_to_many_extra_columns>`. The relationships of a table are listed by the :ref:`m2m extra <json_api_m2m_extra>` and by :ref:`the relationships API <M2MRelationshipsView>`.

- A relationship can be named if its links can be removed with the :ref:`link API <M2MWriteView>`: its junction table is a plain junction table or a junction table with extra columns (:ref:`many_to_many_detection`), or the relationship is listed in the :ref:`m2m table configuration <table_configuration_m2m>`.
- For a :ref:`self-referential junction table <many_to_many_self_referential>`, name both relationships, such as ``related_movies.related_id`` and ``related_movies.movie_id``, to delete the junction rows that point at the row from either column.
- Each relationship needs the :ref:`actions_delete_row` permission on its junction table.
- The counts in ``m2m_deleted`` are junction table rows.

Errors are ``400`` for a value that is not a list of names, an unknown name (``Not a many-to-many relationship of movies: nope. Use one of: movie_actors, ...``) or a :ref:`repeatable junction table <many_to_many_repeatable>` that is not configured, and ``403`` without the permission or for an immutable database.

Each junction table row that is deleted records a ``delete-row`` :ref:`event <plugin_event_tracking>` for its junction table, so a row with thousands of links records thousands of events. This may change, see `issue 3141 <https://github.com/simonw/datasette/issues/3141>`__.

.. _RowDeleteView_clear_references:

Clearing references to a row along with it
^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^

``clear_references`` keeps the rows in other tables that reference the row, and sets their foreign key to ``null``. It is a list of ``table.column`` names, such as ``reviews.user_id``: the ``reference`` names given by the ``foreign_key_details`` :ref:`row extra <json_api_extras_row>`.

Pass each ``reference`` back exactly as the extra gives it. These names are not tilde-encoded, and each one is matched as a whole string rather than split at its dot, so a table or column whose name contains a dot works: a ``by.user`` column of an ``old.logs`` table is ``old.logs.by.user``. The names in ``delete_m2m`` are different: they are :ref:`relationship names <many_to_many_names>`, in which a full stop in a table or column name is tilde-encoded.

A column can only be cleared if it can be ``null`` and is not the junction table column of a relationship that ``delete_m2m`` deletes. Its table needs the :ref:`actions_update_row` permission.

Errors are ``400`` for a value that is not a list of names, a name that is not a foreign key referencing the table, or a column that cannot be cleared (``Cannot clear badges.user_id: it is NOT NULL``), and ``403`` without the permission or for an immutable database.

Each changed row records an ``update-row`` :ref:`event <plugin_event_tracking>`.

.. _TableBulkUpdateView:

Updating multiple rows
~~~~~~~~~~~~~~~~~~~~~~

Use ``POST /<database>/<table>/-/bulk-update`` to change one or more columns of the rows that match a filter, a selection of rows, or the entire table. You need :ref:`actions_view_table` and :ref:`actions_update_row` on the table.

This request previews a 10% price increase for products in the kitchen category, rounding prices to two decimal places and trimming spaces from product names.

::

    POST /shop/products/-/bulk-update
    Content-Type: application/json
    Authorization: Bearer dstok_<rest-of-token>

.. code-block:: json

    {
        "dry_run": true,
        "scope": {"mode": "filter", "query_string": "category=kitchen"},
        "operations": [
            {"column": "price", "op": "math", "operator": "percent", "value": 10, "round": 2},
            {"column": "name", "op": "convert", "converter": "trim"}
        ]
    }

``scope`` selects the rows to update or :ref:`delete <TableBulkDeleteView>`.

- ``{"mode": "filter", "query_string": "category=kitchen"}`` uses the :ref:`table filters <table_arguments>` from a table URL. Pagination, sorting and column selection are ignored. The operation applies to matching rows across all pages.
- ``{"mode": "pks", "pks": ["1", "3"]}`` selects rows by their :ref:`row URL identifiers <RowUpdateView>`, passed as strings. For a compound primary key, use one string per row, such as ``"en,123"``. The selection can include up to 450 primary key values in total, so a two-column key allows up to 225 rows.
- ``{"mode": "all"}`` selects every row. An omitted ``scope`` or an empty filter also selects every row. To apply an unfiltered update or delete, include ``"confirm_all_rows": true`` in the request body.

Datasette needs a unique identifier for each row so it can undo changes. Bulk writes fail if the selection includes a null primary key or if a table has no primary key and a column named ``rowid`` hides SQLite's row identifier.

**Preview first.** With ``"dry_run": true``, Datasette returns ``scope_count``, the number of matching rows, and ``changed_count``, the number that would change. Check ``warnings``, ``null_violations``, ``column_type_errors`` and ``conversion_errors``. Each row in ``preview_rows`` has a ``pk_path`` and a ``cells`` object with the old and new values for each column. The preview shows up to 25 changed rows by default. Use ``preview_limit`` to change the sample size, up to 100. Set ``changed_only`` to ``false`` to include unchanged rows. Column type validation during the preview covers only the sample. Datasette validates all changed rows when applying the update.

To apply the update, send the request again with ``"dry_run": false``. This is the default. Datasette evaluates the selection again, so changes to the table after the preview can affect the result. The response includes ``updated``, the number of rows updated, and a ``log_id`` for :ref:`undo <TableBulkUpdateUndoView>` if any rows changed. A successful change records an ``update-rows`` :ref:`event <events>`.

Operations
^^^^^^^^^^

Each item in ``operations`` names a ``column`` and an ``op``. You can change up to 50 columns in one request. Each column can appear only once. Primary keys, hidden columns and generated columns cannot be updated.

- ``set`` sets the column to ``value``. ``fill_empty`` sets it only where the current value is ``null`` or an empty string. Both support the :ref:`binary value JSON format <binary_json_format>`. ``set_null`` sets the column to ``null``.
- ``find_replace`` replaces occurrences of ``find`` with ``replace``. ``prefix`` and ``suffix`` add ``value`` to the beginning or end of the text. Pass ``"apply_to_null": true`` to treat nulls as empty strings when adding a prefix or suffix.
- ``convert`` runs a named ``converter``, such as ``trim`` or ``parse_number``, with optional ``options``. Plugins can :ref:`register converters <plugin_hook_register_value_converters>`. For Python converters, ``on_error`` can be ``"keep"`` to leave an unconvertible value alone (the default), ``"null"`` to replace it with a null, or ``"fail"`` to reject the entire update.
- ``math`` takes an ``operator`` of ``add``, ``subtract``, ``multiply``, ``divide`` or ``percent`` and a numeric ``value``. Set ``round`` to the number of decimal places to keep, from 0 to 10. Use ``"operator": "round"`` to round without any other calculation.
- ``copy_column`` copies the value from ``source_column``. ``template`` builds text using other columns, for example ``"template": "{first_name} {last_name}"``. Write ``{{`` and ``}}`` for literal braces.
- ``map_values`` takes an ``entries`` list, for example ``[{"from": "CA", "to": "California"}]``. Use ``null`` for a null value. Unmatched values are kept by default. Set ``else_mode`` to ``"null"`` to clear them or ``"value"`` to replace them with ``else_value``.
- ``sql`` takes an SQL ``expression``, such as ``"round(price * 1.1, 2)"``. This requires :ref:`actions_execute_write_sql` on the database.

.. _TableBulkUpdateDistinctView:

Counting values before an update
^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^

Send ``POST /<database>/<table>/-/bulk-update/distinct`` with a ``column`` and optional ``scope`` to get the most frequent values for use with ``map_values``.

.. code-block:: json

    {
        "column": "state",
        "scope": {"mode": "filter", "query_string": "country=US"},
        "limit": 10
    }

The ``values`` list contains objects such as ``{"value": "CA", "is_null": false, "count": 81}``. Nulls and empty strings are counted separately. The default ``limit`` is 50 and the maximum is 200. ``truncated`` is true if more values are available.

.. _TableBulkDeleteView:

Deleting multiple rows
~~~~~~~~~~~~~~~~~~~~~~

Use ``POST /<database>/<table>/-/bulk-delete`` with the same ``scope``, ``dry_run`` and ``confirm_all_rows`` options as :ref:`bulk update <TableBulkUpdateView>`. You need :ref:`actions_view_table` and :ref:`actions_delete_row` on the table.

.. code-block:: json

    {
        "dry_run": true,
        "scope": {"mode": "pks", "pks": ["1", "3"]}
    }

The preview returns ``scope_count``, a sample of rows in ``preview_rows`` and any ``warnings``. Check for references from other tables before deleting rows. Related rows can be left pointing to missing records.

Send the request with ``"dry_run": false`` to delete the matching rows. The response includes ``deleted`` and, if any rows were deleted, a ``log_id`` for :ref:`undo <TableBulkUpdateUndoView>`. A successful deletion records a ``delete-rows`` :ref:`event <events>`.

.. _TableBulkUpdateHistoryView:

Bulk update and delete history
~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~

``GET /<database>/<table>/-/bulk-update/history`` lists updates, deletes and undo operations for the table, most recent first. You need :ref:`actions_view_table` and either :ref:`actions_update_row` or :ref:`actions_delete_row`. The ``entries`` list defaults to 25 items. Set ``?limit=100`` to request up to 100.

Each entry includes an ``id``, ``action``, ``created_at``, ``row_count`` and ``undo_available``. To undo an operation, use its ``id`` as the ``log_id``. Undo operations in reverse order, starting with the most recent bulk change to this table that still has a backup. An expired backup does not block an older backup that you kept for longer.

Datasette stores the history in ``_bulk_update_log`` in the same database. Each bulk change also creates a backup table with a name starting with ``__undo_``. Backups contain original values, including deleted rows, and expire after one hour by default. For updates, they also store the new values so Datasette can check for later edits. The history remains after backups expire.

You can inspect backups and history in Datasette. They are read-only in the editing interface and structured write APIs. Bulk edits leave the schema of the edited table alone and install no triggers or indexes.

.. _TableBulkUpdateUndoPreviewView:

Previewing an undo
^^^^^^^^^^^^^^^^^^

``GET /<database>/<table>/-/bulk-update/undo-preview`` returns the latest operation you can undo in ``entry`` and a sample of rows in ``preview_rows``. It returns a ``404`` if no backup is available. Add ``?log_id=42`` to preview a specific operation. If another operation must be undone first, the response has status ``409``.

.. _TableBulkUpdateUndoView:

Undoing an update or delete
^^^^^^^^^^^^^^^^^^^^^^^^^^^

Undo is intended for quickly reversing your own recent edits on a table that rarely changes. If anyone else may have edited the table, review the backup and the current data before undoing. The undo history is shared by everyone editing the table.

Send the ``log_id`` from an update or delete to ``POST /<database>/<table>/-/bulk-update/undo``. The same endpoint handles both operations. ``POST /<database>/<table>/-/bulk-delete/undo`` is an alias.

.. code-block:: json

    {"log_id": 42}

You need the corresponding ``update-row`` or ``delete-row`` permission. The response includes the number of rows ``restored`` and the next operation available to undo in ``next_undo``. A successful undo removes the backup and records the undo in the history.

Datasette checks the current rows against the backup when you preview or apply an undo. For an update, it checks the row keys and the values written to the edited columns. For a delete, it checks that the deleted keys are still available. If Datasette detects a conflict, it returns ``409`` and keeps the backup. If the backup has expired, it returns ``410``.

When the backup is still available and you can view the table, a conflict response can also include ``entry`` and ``conflict``. The ``conflict.message`` field explains what prevented the undo. If Datasette can identify a conflicting row, ``conflict.pk_display`` shows its key and ``conflict.row_url`` links to the row when it still exists. These fields can be ``null``.

In the undo dialog, **Check again** requests a fresh preview for the same operation. You can then review the changes before confirming the undo. If you have permission to view the backup, **View backup** opens the saved rows and **Extend backup** adds 24 hours to the expiry time.

These checks can miss changes. For example, if a different row now has the same key and the same values in the edited columns, undo may affect that row. Avoid using undo after replacing a table or reassigning row identifiers.

Datasette rolls back a bulk update, delete or undo if triggers or cascading foreign keys change additional rows outside the backup.

.. _TableUndoExpiryView:

Keeping a backup for longer
^^^^^^^^^^^^^^^^^^^^^^^^^^^

Send ``POST /<database>/<undo_table>/-/undo-expiry`` to the backup table named by the ``undo_table`` field in the update or delete response. You need permission to view the backup and to perform the original operation on the source table. If you have these permissions, the undo preview includes the URL in ``entry.expiry_path``.

.. code-block:: json

    {"action": "extend_24h"}

``extend_24h`` adds 24 hours to the expiry time. Use ``{"action": "never_expire"}`` to keep the backup until the operation is undone. The response includes the new ``expires_at`` time in UTC, or ``null`` for a backup with no expiry.

.. _M2MWriteView:

Adding and removing many-to-many links
~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~

To link a row to rows in another table through a :ref:`many-to-many relationship <many_to_many>`, to remove those links, or to change their :ref:`extra columns <many_to_many_extra_columns>`, make a ``POST`` to ``/<database>/<table>/<row-pks>/-/m2m/<relationship>``. This inserts, updates and deletes rows in the junction table.

::

    POST /<database>/<table>/<row-pks>/-/m2m/<relationship>
    Content-Type: application/json
    Authorization: Bearer dstok_<rest-of-token>

.. code-block:: json

    {
        "add": [5, {"value": 7, "through": {"role": "Lead"}}],
        "update": [{"value": 3, "through": {"role": "Narrator"}}],
        "remove": [9]
    }

``<row-pks>`` is the :ref:`tilde-encoded <internals_tilde_encoding>` primary key of the row, and ``<relationship>`` is a :ref:`relationship name <many_to_many_names>`, such as ``movie_tags``. The relationship does not have to be one that is shown on the table's pages, but its junction table must be a plain junction table or a junction table with extra columns (:ref:`many_to_many_detection`), or the relationship must be listed in the :ref:`m2m table configuration <table_configuration_m2m>`.

``add``, ``update`` and ``remove`` are all optional lists, with up to 1,000 items in all: a request with more is a ``400`` error, such as ``A request can have at most 1000 add, update and remove items in all, got 1001``. Their values are keys of rows in the related table, as strings or numbers.

- ``remove`` is a list of values.
- ``add`` is a list of values, or of objects with a ``value`` and a ``through`` object that sets the junction table's :ref:`extra columns <many_to_many_extra_columns>` for the new link. An item can also be ``{"create": {"<label column>": "<label>"}}`` to :ref:`create a row of the related table <M2MWriteView_create>` and link it.
- ``update`` is a list of objects with a ``value`` and a ``through`` object, which set extra columns of links that already exist.

``through`` can only name extra columns. Its values are strings, numbers or ``null``, or binary values as ``{"$base64": true, "encoded": "..."}``.

Removals are applied first, then updates, then additions, in a single write transaction: if any part fails, nothing is written.

- Removing a value deletes every link between the two rows. Removing a value that is not linked does nothing.
- Updating a value that is not linked is an error. ``update`` cannot be used if the junction table can link the same pair of rows more than once.
- Adding a value that is already linked does nothing: use ``update`` to change its extra columns. If the junction table can link the same pair of rows more than once, a link is only skipped if one exists with the same values for the extra columns given in ``through``: adding a second ``role`` for an actor adds a link, and adding the same ``role`` again does not. Each added value must exist in the related table. Extra columns left out of ``through`` get their default value, or ``null``, and a ``NOT NULL`` extra column with no default must be given a value.

If successful, this returns a ``200`` status code with the number of links ``added``, ``removed`` and ``updated``, the related rows that were ``created``, and the row's related rows after the change, in the same format as a value in the ``rows`` of the :ref:`m2m extra <json_api_m2m_extra>`. Up to 20 related rows are returned: add ``?_m2m_size=N`` to the URL for a different number, up to 100.

For example, adding tags 3 and 5 to a movie with no tags:

::

    POST /m2m/movies/1/-/m2m/movie_tags

.. code-block:: json

    {
        "add": [3, 5]
    }

Returns:

.. code-block:: json

    {
        "ok": true,
        "added": 2,
        "removed": 0,
        "updated": 0,
        "created": [],
        "name": "movie_tags",
        "row_path": "1",
        "can_add": true,
        "can_remove": true,
        "can_update": true,
        "can_create": true,
        "timed_out": false,
        "total": 2,
        "total_capped": false,
        "truncated": false,
        "items": [
            {
                "value": 5,
                "label": "time-travel",
                "url": "/m2m/tags/5",
                "links": [
                    {
                        "path": "1,5",
                        "url": "/m2m/movie_tags/1,5"
                    }
                ]
            },
            {
                "value": 3,
                "label": "heist",
                "url": "/m2m/tags/3",
                "links": [
                    {
                        "path": "1,3",
                        "url": "/m2m/movie_tags/1,3"
                    }
                ]
            }
        ],
        "url": "/m2m/tags?_m2m.movie_tags=1"
    }

Any errors will use the :ref:`standard error format <json_api_errors>`, and nothing is written:

- ``400`` for a body that is not in the format described above, a ``through`` column that is not an extra column, a value to add that is not in the related table (``Values not found in tags.id: 99``), a required extra column with no value, an update of a value that is not linked, or a change that SQLite rejects.
- ``400`` for a :ref:`repeatable junction table <many_to_many_repeatable>` whose relationship is not configured.
- ``403`` without the permission the change needs, such as ``Permission denied: need update-row on movie_tags``, or for an immutable database.
- ``404`` if the database, table, row or relationship does not exist, or the actor cannot see it.

Adding links requires the :ref:`actions_insert_row` permission on the junction table, removing them requires :ref:`actions_delete_row` on the junction table, and updating them requires :ref:`actions_update_row` on the junction table. The actor also needs :ref:`actions_view_table` on the table, the junction table and the related table.

Adding links records an ``insert-rows`` :ref:`event <events>` for the junction table, each updated link an ``update-row`` event, and each junction table row that is removed a ``delete-row`` event. Removing a large number of links records an event for each, which may change, see `issue 3141 <https://github.com/simonw/datasette/issues/3141>`__.

To change links along with a row's columns, or to insert a row with its links, in one transaction, use the ``m2m`` key of the :ref:`row update <RowUpdateView_m2m>` or :ref:`row insert <TableInsertView_m2m>` API instead.

.. _M2MWriteView_create:

Creating a related row and linking it
^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^

An ``add`` item can create a new row of the related table from a label, and link it, in the same request. This is how the row edit dialog's "+ Create tags row" suggestion is saved:

.. code-block:: json

    {
        "add": [
            {"create": {"tag": "No-match"}},
            {"create": {"name": "Ada"}, "through": {"role": "Lead"}}
        ]
    }

``create`` must name exactly one column, the ``create_label_column`` from the :ref:`m2m extra <json_api_m2m_extra>`, with a string that is not blank. Every other column of the new row is left to its default value or ``null``. It can only be used when ``can_create`` is ``true`` in that extra.

If the label column is unique and a row with exactly that label exists already, that row is linked and nothing is created. The response lists the rows that were created, with each new row's ``value`` (its primary key) and ``label``:

.. code-block:: json

    {
        "ok": true,
        "added": 1,
        "created": [{"value": 31, "label": "No-match"}]
    }

Rows are created and linked in the same transaction as the rest of the request. Errors are ``400`` if ``create`` names any other column, the label is blank, or rows of the related table cannot be created from a label, and ``403`` without permission to insert rows into the related table.

Creating rows needs the :ref:`actions_insert_row` permission on the related table as well as on the junction table, and records an ``insert-rows`` :ref:`event <events>` for the related table.

.. _M2MRelationshipsView:

Listing a table's many-to-many relationships
~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~

``GET /<database>/<table>/-/m2m`` lists the junction tables that give a table its :ref:`many-to-many relationships <many_to_many>`, with the number of links in each. This is what the :ref:`Relationships section <many_to_many_creating_ui>` of the alter table dialog shows. It includes the junction tables of relationships that the :ref:`m2m table configuration <table_configuration_m2m>` does not show.

::

    GET /m2m/movies/-/m2m

.. code-block:: json

    {
        "ok": true,
        "database": "m2m",
        "table": "movies",
        "primary_keys": ["id"],
        "m2m_config": null,
        "can_create": true,
        "junctions": [
            {
                "junction": "movie_tags",
                "junction_url": "/m2m/movie_tags",
                "other_table": "tags",
                "self_referential": false,
                "links": 93,
                "links_capped": false,
                "links_timed_out": false,
                "junction_kind": "plain",
                "extra_columns": [],
                "displayed": true,
                "can_remove": true,
                "relationships": [
                    {
                        "name": "movie_tags",
                        "label": "tags",
                        "junction": "movie_tags",
                        "junction_url": "/m2m/movie_tags",
                        "table": "tags",
                        "column": "tag_id",
                        "other_column": "id",
                        "near_column": "movie_id",
                        "label_column": "tag",
                        "label_template": null,
                        "can_add": true,
                        "can_remove": true,
                        "can_update": true,
                        "can_create": true,
                        "create_label_column": "tag",
                        "extra_columns": [],
                        "unique_pair": true,
                        "junction_kind": "plain",
                        "pill_columns": [],
                        "pill_columns_more": 0,
                        "pill_columns_error": null,
                        "other_column_is_pk": true,
                        "autocomplete_url": "/m2m/tags/-/autocomplete",
                        "displayed": true
                    }
                ]
            }
        ]
    }

Each junction table is listed once, with the relationships through it in ``relationships``, in the format of the :ref:`m2m extra <json_api_m2m_extra>` without its ``rows``, plus ``displayed``. A :ref:`self-referential <many_to_many_self_referential>` junction table has two relationships, one for each direction.

- ``links`` is the number of rows in the junction table, counted up to 10,000. ``links_capped`` is ``true`` if there are more than that. If counting takes longer than :ref:`setting_facet_time_limit_ms`, ``links`` is ``null`` and ``links_timed_out`` is ``true``.
- ``extra_columns`` lists the names of the junction table's :ref:`extra columns <many_to_many_extra_columns>`.
- ``displayed`` is ``false`` for relationships that the table's pages do not show, because the :ref:`m2m table configuration <table_configuration_m2m>` lists the table's relationships and does not include them. ``m2m_config`` is ``"list"`` for a table with a list like that, ``"off"`` for ``m2m: false`` and ``null`` otherwise.
- ``can_remove`` is ``true`` if the actor can remove the relationship with the ``drop_m2m`` operation of the :ref:`alter table API <TableAlterView_m2m>`: the junction table must be a plain junction table or a junction table with extra columns (:ref:`many_to_many_detection`), and the actor needs :ref:`actions_drop_table` on it. ``junction_kind`` is ``plain``, ``extra_columns`` or ``repeatable``; a :ref:`repeatable junction table <many_to_many_repeatable>` cannot be removed this way.
- ``can_create`` is ``true`` if the actor can create relationships with the ``add_m2m`` operation of the :ref:`alter table API <TableAlterView_m2m>`, which needs :ref:`actions_create_table`. To suggest a junction table name that is not taken, a client can look up candidate names one at a time with the :ref:`table schema <TableSchemaView>` JSON, ``/<database>/<name>/-/schema.json``: a ``404`` means there is no table or view with that name. A table the actor cannot view gives a ``403``, and indexes and triggers are not tables, so a client that leaves ``name`` out of the ``add_m2m`` operation lets the server choose a name that is free.

This requires the :ref:`actions_view_table` permission on the table, and only lists junction tables and related tables the actor can view.

.. _TableCreateView:

Creating a table
~~~~~~~~~~~~~~~~

To create a table, make a ``POST`` to ``/<database>/-/create``. This requires the :ref:`actions_create_table` permission.

::

    POST /<database>/-/create
    Content-Type: application/json
    Authorization: Bearer dstok_<rest-of-token>

.. code-block:: json

    {
        "table": "name_of_new_table",
        "columns": [
            {
                "name": "id",
                "type": "integer"
            },
            {
                "name": "title",
                "type": "text",
                "not_null": true,
                "default": "Untitled"
            },
            {
                "name": "created",
                "type": "text",
                "default_expr": "current_timestamp"
            }
        ],
        "pk": "id"
    }

The JSON here describes the table that will be created:

* ``table`` is the name of the table to create. This field is required.
* ``columns`` is a list of columns to create. Each column is a dictionary with ``name`` and ``type`` keys.

  - ``name`` is the name of the column. This is required.
  - ``type`` is the type of the column. This is optional - if not provided, ``text`` will be assumed. The valid types are ``text``, ``integer``, ``float`` and ``blob``.
  - ``not_null`` can be set to ``true`` to create this column with a ``NOT NULL`` constraint.
  - ``default`` can be used to set a literal default value for this column.
  - ``default_expr`` can be used instead of ``default`` to set a SQLite default expression. See :ref:`default_expr values <json_api_default_expr_values>`.
  - ``fk_table`` can be used to create a single-column foreign key constraint referencing another table. ``fk_column`` is optional and can be used to specify the referenced column - if omitted, Datasette will use the single primary key of ``fk_table``. Datasette creates an index on each foreign key column, named ``idx_<table>_<column>``, unless the column is the table's primary key or already starts an index.

* ``pk`` is the primary key for the table. This is optional - if not provided, Datasette will create a SQLite table with a hidden ``rowid`` column.

  If the primary key is an integer column, it will be configured to automatically increment for each new record.

  If you set this to ``id`` without including an ``id`` column in the list of ``columns``, Datasette will create an auto-incrementing integer ID column for you.

* ``pks`` can be used instead of ``pk`` to create a compound primary key. It should be a JSON list of column names to use in that primary key.

  Primary key columns are created as ``NOT NULL``, because SQLite would otherwise allow rows with a null primary key. The exception is a single integer primary key, which SQLite never allows to be null. This also applies to tables created from example ``rows``.

* ``ignore`` can be set to ``true`` to ignore existing rows by primary key if the table already exists.
* ``replace`` can be set to ``true`` to replace existing rows by primary key if the table already exists. This requires the :ref:`actions_update_row` permission.
* ``alter`` can be set to ``true`` if you want to automatically add any missing columns to the table. This requires the :ref:`actions_alter_table` permission.
* ``m2m`` can be a list of :ref:`many-to-many relationships <many_to_many>` to create along with the new table, up to 20 of them. Each item is an object in the format of the ``args`` of an ``add_m2m`` operation of the :ref:`alter table API <TableAlterView_m2m>`, such as ``{"other_table": "tags"}`` or ``{"new_table": {"table": "authors"}}``. An item can name the new table itself as its ``other_table``, to link it to itself. The new table must have a single-column primary key. Everything is created in the same transaction as the table, so if any relationship cannot be created nothing is created, and the error says which item failed, for example ``m2m.1: Table not found: nope``. The response then has ``created_tables`` and ``m2m`` keys, as described for the :ref:`alter table API <TableAlterView_m2m>`, with the new table first in ``created_tables``. Creating relationships needs the same permissions as there. ``m2m`` cannot be used if the table already exists.

.. _json_api_default_expr_values:

``default_expr`` accepts these values:

.. list-table::
   :header-rows: 1

   * - Value
     - Recommended column type
     - Example inserted value
   * - ``current_timestamp``
     - ``text``
     - ``2026-05-01 13:34:00``
   * - ``current_date``
     - ``text``
     - ``2026-05-01``
   * - ``current_time``
     - ``text``
     - ``13:34:00``
   * - ``current_unixtime``
     - ``integer``
     - ``1777642440``
   * - ``current_unixtime_ms``
     - ``integer``
     - ``1777642440000``

This example creates a foreign key from ``projects.owner_id`` to the single primary key of ``owners``:

.. code-block:: json

    {
        "table": "projects",
        "columns": [
            {
                "name": "id",
                "type": "integer"
            },
            {
                "name": "owner_id",
                "type": "integer",
                "fk_table": "owners"
            },
            {
                "name": "title",
                "type": "text"
            }
        ],
        "pk": "id"
    }

If the table is successfully created this will return a ``201`` status code and the following response:

.. code-block:: json

    {
        "ok": true,
        "database": "data",
        "table": "name_of_new_table",
        "table_url": "http://127.0.0.1:8001/data/name_of_new_table",
        "table_api_url": "http://127.0.0.1:8001/data/name_of_new_table.json",
        "schema": "CREATE TABLE [name_of_new_table] (\n   [id] INTEGER PRIMARY KEY,\n   [title] TEXT NOT NULL DEFAULT 'Untitled',\n   [created] TEXT DEFAULT CURRENT_TIMESTAMP\n)"
    }

.. _TableCreateView_example:

Creating a table from example data
~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~

Instead of specifying ``columns`` directly you can instead pass a single example ``row`` or a list of ``rows``.
Datasette will create a table with a schema that matches those rows and insert them for you:

::

    POST /<database>/-/create
    Content-Type: application/json
    Authorization: Bearer dstok_<rest-of-token>

.. code-block:: json

    {
        "table": "creatures",
        "rows": [
            {
                "id": 1,
                "name": "Tarantula"
            },
            {
                "id": 2,
                "name": "Kākāpō"
            }
        ],
        "pk": "id"
    }

Example rows can use the :ref:`binary value JSON format <binary_json_format>`, allowing Datasette to infer ``BLOB`` columns.

The maximum number of ``rows`` that can be submitted at once defaults to 100, the same limit as the :ref:`insert API <TableInsertView>`, and can be changed using the :ref:`setting_max_insert_rows` setting. A request with more rows than that is a ``400`` error, and no table is created. To create a table with more rows, create it and then add the remaining rows using the insert API.

Doing this requires both the :ref:`actions_create_table` and :ref:`actions_insert_row` permissions.

The ``201`` response here will be similar to the ``columns`` form, but will also include the number of rows that were inserted as ``row_count``:

.. code-block:: json

    {
        "ok": true,
        "database": "data",
        "table": "creatures",
        "table_url": "http://127.0.0.1:8001/data/creatures",
        "table_api_url": "http://127.0.0.1:8001/data/creatures.json",
        "schema": "CREATE TABLE [creatures] (\n   [id] INTEGER PRIMARY KEY,\n   [name] TEXT\n)",
        "row_count": 2
    }

You can call the create endpoint multiple times for the same table provided you are specifying the table using the ``rows`` or ``row`` option. New rows will be inserted into the table each time. This means you can use this API if you are unsure if the relevant table has been created yet.

If you pass a row to the create endpoint with a primary key that already exists you will get an error that looks like this:

.. code-block:: json

    {
        "ok": false,
        "error": "UNIQUE constraint failed: creatures.id",
        "errors": [
            "UNIQUE constraint failed: creatures.id"
        ],
        "status": 400
    }

You can avoid this error by passing the same ``"ignore": true`` or ``"replace": true`` options to the create endpoint as you can to the :ref:`insert endpoint <TableInsertView>`.

To use the ``"replace": true`` option you will also need the :ref:`actions_update_row` permission.

Pass ``"alter": true`` to automatically add any missing columns to the existing table that are present in the rows you are submitting. This requires the :ref:`actions_alter_table` permission.

.. _DatabaseForeignKeyTargetsView:

Database foreign key targets
~~~~~~~~~~~~~~~~~~~~~~~~~~~~

The ``/<database>/-/foreign-key-targets`` endpoint returns the list of tables in a database that can be referenced by a single-column foreign key. This requires the :ref:`actions_create_table` permission.

::

    GET /<database>/-/foreign-key-targets

The response includes only tables with exactly one primary key column. Hidden tables, tables with compound primary keys and tables with no explicit primary key are omitted.

Each target includes the normalized SQLite type affinity for the primary key column in ``type``. The type is calculated using SQLite's documented affinity rules: ``INT`` maps to ``integer``; ``CHAR``, ``CLOB`` or ``TEXT`` maps to ``text``; ``BLOB`` or no type maps to ``blob``; ``REAL`` and floating-point declared types map to ``real``; everything else maps to ``numeric``.

.. code-block:: json

    {
        "ok": true,
        "database": "data",
        "targets": [
            {
                "fk_table": "owners",
                "fk_column": "id",
                "type": "integer"
            },
            {
                "fk_table": "categories",
                "fk_column": "slug",
                "type": "text"
            }
        ]
    }

.. _TableForeignKeySuggestionsView:

Table foreign key suggestions
~~~~~~~~~~~~~~~~~~~~~~~~~~~~~

The ``/<database>/<table>/-/foreign-key-suggestions`` endpoint suggests possible single-column foreign key relationships for a table. This requires the :ref:`actions_alter_table` permission.

::

    GET /<database>/<table>/-/foreign-key-suggestions

The response includes every type-compatible single-column primary key target for each column in ``options``. Datasette also performs a bounded data check against up to 500 rows in the table: if the sampled non-null values for a column all exist in a target primary key, that target is included in ``suggestions``.

If the bounded check takes too long, the endpoint fails open. It still returns the type-compatible ``options`` for each column, but ``row_check.status`` will be ``"timed_out"`` and there may be no ``suggestions``.

.. code-block:: json

    {
        "ok": true,
        "database": "data",
        "table": "projects",
        "row_check": {
            "attempted": true,
            "status": "completed",
            "row_limit": 500,
            "sampled_rows": 3,
            "checked_options": 4
        },
        "columns": [
            {
                "column": "owner_id",
                "type": "INTEGER",
                "affinity": "integer",
                "current": null,
                "suggestions": [
                    {
                        "fk_table": "owners",
                        "fk_column": "id",
                        "confidence": "sampled",
                        "sampled_values": 3,
                        "reasons": [
                            "type_match",
                            "sample_values_exist",
                            "name_match"
                        ]
                    }
                ],
                "options": [
                    {
                        "fk_table": "owners",
                        "fk_column": "id",
                        "type": "INTEGER"
                    }
                ]
            }
        ]
    }

.. _TableAlterView:

Altering tables
~~~~~~~~~~~~~~~

To alter an existing table, make a ``POST`` to ``/<database>/<table>/-/alter``. This requires the :ref:`actions_alter_table` permission, except for requests that only :ref:`add or remove many-to-many relationships <TableAlterView_m2m>`.

::

    POST /<database>/<table>/-/alter
    Content-Type: application/json
    Authorization: Bearer dstok_<rest-of-token>

The request body should include an ``operations`` array. Each operation has the same top-level shape: an ``op`` string and an ``args`` object.

.. code-block:: json

    {
        "operations": [
            {
                "op": "add_column",
                "args": {
                    "name": "slug",
                    "type": "text",
                    "not_null": true,
                    "default": ""
                }
            },
            {
                "op": "add_column",
                "args": {
                    "name": "created",
                    "type": "text",
                    "default_expr": "current_timestamp"
                }
            },
            {
                "op": "rename_column",
                "args": {
                    "name": "title",
                    "to": "headline"
                }
            },
            {
                "op": "rename_table",
                "args": {
                    "to": "published_posts"
                }
            },
            {
                "op": "alter_column",
                "args": {
                    "name": "score",
                    "type": "float"
                }
            },
            {
                "op": "drop_column",
                "args": {
                    "name": "draft_notes"
                }
            },
            {
                "op": "set_primary_key",
                "args": {
                    "columns": ["id"]
                }
            },
            {
                "op": "add_foreign_key",
                "args": {
                    "column": "owner_id",
                    "fk_table": "owners"
                }
            },
            {
                "op": "drop_foreign_key",
                "args": {
                    "column": "old_owner_id"
                }
            },
            {
                "op": "set_foreign_keys",
                "args": {
                    "foreign_keys": [
                        {
                            "column": "owner_id",
                            "fk_table": "owners",
                            "fk_column": "id"
                        }
                    ]
                }
            },
            {
                "op": "reorder_columns",
                "args": {
                    "columns": ["id", "headline", "slug", "created", "score"]
                }
            }
        ]
    }

Supported operations:

* ``add_column`` adds a new column. ``args`` accepts ``name``, optional ``type`` of ``text``, ``integer``, ``float`` or ``blob``, optional ``not_null``, optional literal ``default`` and optional ``default_expr``. If ``not_null`` is ``true`` either a non-null ``default`` or ``default_expr`` is required.
* ``rename_column`` renames a column. ``args`` accepts ``name`` and ``to``.
* ``rename_table`` renames the table. ``args`` accepts ``to``, the new table name. If combined with other operations, Datasette applies the column, primary key, foreign key and column order changes before renaming the table.
* ``alter_column`` changes column properties. ``args`` accepts ``name`` and at least one of ``type``, ``not_null``, literal ``default`` or ``default_expr``. Passing ``"default": null`` removes an existing default.
* ``drop_column`` drops a column. ``args`` accepts ``name``.
* ``set_primary_key`` changes the table primary key. ``args`` accepts ``columns``, a list of one or more column names.
* ``add_foreign_key`` adds a single-column foreign key constraint. ``args`` accepts ``column``, ``fk_table`` and optional ``fk_column``. If ``fk_column`` is omitted, Datasette will use the single primary key of ``fk_table``.
* ``drop_foreign_key`` removes the foreign key constraint for a column. ``args`` accepts ``column``.
* ``set_foreign_keys`` replaces all foreign key constraints on the table. ``args`` accepts ``foreign_keys``, a list of objects that each have ``column``, ``fk_table`` and optional ``fk_column``. An empty list removes all foreign key constraints.

  Each new foreign key that ``add_foreign_key`` or ``set_foreign_keys`` adds gets an index on its column named ``idx_<table>_<column>``, unless the column is the table's primary key or already starts an index, as with the :ref:`create table API <TableCreateView>`. Foreign keys the table already had are left as they are, even if ``set_foreign_keys`` lists them again. Removing a foreign key constraint keeps the column, and any index on it.

* ``reorder_columns`` reorders columns. ``args`` accepts ``columns``, a list of one or more column names. Columns omitted from this list will appear afterwards in their existing order.
* ``add_m2m`` creates a :ref:`many-to-many relationship <many_to_many>` between this table and another table, by creating a junction table. ``args`` accepts ``other_table`` or ``new_table``, and an optional junction table ``name``. See :ref:`TableAlterView_m2m`.
* ``drop_m2m`` removes a many-to-many relationship by dropping its junction table. ``args`` accepts ``junction``, the name of a plain junction table or a junction table with extra columns (:ref:`many_to_many_detection`) of this table.

``default`` is always treated as a literal value. ``default_expr`` accepts the values shown in :ref:`default_expr values <json_api_default_expr_values>` and is rendered as the corresponding SQLite default expression.

For foreign key operations that omit ``fk_column``, the referenced ``fk_table`` must have a single-column primary key. Datasette will return an error if it cannot identify a single primary key column for that table.

``add_column``, ``rename_table`` and the many-to-many operations change the table in place, using ``ALTER TABLE``. Every other change rebuilds the table: a new table is created, the rows are copied into it, the old table is dropped and the new one is renamed. ``add_column`` also rebuilds the table if the column has a ``default`` or ``default_expr`` and is not ``not_null``: the column is added in place and the rebuild then sets its default. An ``add_column`` with ``not_null`` and a literal ``default`` is done in place. One with ``not_null`` and a ``default_expr`` cannot be done at all, because SQLite cannot add a column whose default is not a constant, such as ``CURRENT_TIMESTAMP``, to a table that has rows (or, in older versions of SQLite, to any table): the request fails with ``Cannot add a column with non-constant default``. A request that combines operations is rebuilt once if any of them needs it.

Two of these steps depend on the version of SQLite:

- Before SQLite 3.26.0 a table that a view refers to cannot be rebuilt. A request that needs a rebuild, including an ``add_column`` with a default as described above, fails with an error such as ``error in view movies_view: no such table: main.movies`` and nothing is changed. Changes made in place, such as an ``add_column`` without a default, still work.
- Before SQLite 3.26.0 ``rename_table`` only updates the foreign keys in other tables that reference the table if ``PRAGMA foreign_keys`` is on. Otherwise they are left pointing at the old name.

A successful response returns the new schema and the previous schema. If the request used ``rename_table``, ``table``, ``table_url`` and ``table_api_url`` will use the new table name. Renaming a table through this endpoint triggers the :class:`~datasette.events.RenameTableEvent` event.

.. code-block:: json

    {
        "ok": true,
        "database": "data",
        "table": "published_posts",
        "table_url": "http://127.0.0.1:8001/data/published_posts",
        "table_api_url": "http://127.0.0.1:8001/data/published_posts.json",
        "altered": true,
        "schema": "CREATE TABLE ...",
        "before_schema": "CREATE TABLE ...",
        "operations_applied": 11
    }

Any errors will use the :ref:`standard error format <json_api_errors>`, with a ``400`` status code for a bad input or a ``403`` status code for an authentication or permission error.

.. _TableAlterView_m2m:

Adding and removing relationships while altering a table
^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^

The ``add_m2m`` and ``drop_m2m`` operations change a table's :ref:`many-to-many relationships <many_to_many>` in the same request, and the same transaction, as its columns. If any part of the request fails, nothing is changed: no columns are altered and no tables are created or dropped. This is what the :ref:`alter table dialog <many_to_many_creating_ui>` sends.

.. code-block:: json

    {
        "operations": [
            {
                "op": "add_column",
                "args": {"name": "year", "type": "integer"}
            },
            {
                "op": "add_m2m",
                "args": {"other_table": "tags"}
            },
            {
                "op": "add_m2m",
                "args": {
                    "new_table": {
                        "table": "awards",
                        "label_column": "name"
                    },
                    "name": "movie_awards"
                }
            },
            {
                "op": "drop_m2m",
                "args": {"junction": "movie_actors"}
            }
        ]
    }

Whatever order they are listed in, the junction tables named by ``drop_m2m`` are dropped first, then the other operations are applied to the table, and then the ``add_m2m`` relationships are created, for the table under its new name if it is renamed. Each operation is checked before anything is written, and errors name the operation, for example ``operations.1: Table not found: tags``.

The ``args`` of an ``add_m2m`` operation describe one relationship, and must have exactly one of ``other_table`` and ``new_table``:

- ``other_table`` is an existing table to link to. It can be the table itself, for a :ref:`self-referential relationship <many_to_many_self_referential>`. Both tables must have a single-column primary key.
- ``new_table`` creates the other table at the same time, for example ``{"table": "awards", "label_column": "name"}``. The new table has an ``id`` integer primary key and a text column named ``label_column``, which defaults to ``name`` and is used as its :ref:`label column <many_to_many_labels>`.
- ``name``, the name of the junction table, is optional. It defaults to the names of the two tables joined by ``_`` in alphabetical order, such as ``movies_tags``, with ``_2``, ``_3`` and so on added if that name is taken by any table, view, index or trigger. A ``name`` that is given must not exist already: the error says what has that name.

For ``{"other_table": "tags"}`` on ``movies`` this creates a :ref:`plain junction table <many_to_many_detection>`, with an index for looking up links from the other side. :ref:`many_to_many_creating` describes how its name, columns and index are chosen.

.. code-block:: sql

    CREATE TABLE movies_tags (
       movies_id INTEGER NOT NULL REFERENCES movies(id),
       tags_id INTEGER NOT NULL REFERENCES tags(id),
       PRIMARY KEY (movies_id, tags_id)
    );
    CREATE INDEX idx_movies_tags_tags_id ON movies_tags (tags_id);

A request can have up to 20 ``add_m2m`` operations.

``drop_m2m`` drops the junction table, deleting all of its links along with the values of any :ref:`extra columns <many_to_many_extra_columns>`. Only plain junction tables and junction tables with extra columns (:ref:`many_to_many_detection`) of this table can be dropped this way, since the rows of :ref:`repeatable junction tables <many_to_many_repeatable>` hold data of their own. Use the :ref:`drop table API <TableDropView>` to drop one of those, or to find out how many rows a junction table has before dropping it.

A request with only ``add_m2m`` and ``drop_m2m`` operations does not need :ref:`actions_alter_table`, since it does not change the table itself. It needs :ref:`actions_view_table` on the table. Each ``add_m2m`` needs :ref:`actions_create_table` on the database and :ref:`actions_view_table` on the other table, and each ``drop_m2m`` needs :ref:`actions_drop_table` and :ref:`actions_view_table` on the junction table. An actor who can create tables does not need to be able to view the new junction table: the relationship is still created, but ``m2m`` in the response leaves out relationships the actor cannot view.

The response has these extra keys when the request has relationship operations:

- ``created_tables`` and ``dropped_tables`` list the tables that were created and dropped. A ``new_table`` is listed before its junction table.
- ``m2m`` describes the new relationships, keyed by relationship name, in the format of the ``relationships`` of the :ref:`relationships API <M2MRelationshipsView>`. A self-referential junction table has two relationships, one in each direction.
- ``m2m_config`` is ``"list"`` or ``"off"`` if the table's :ref:`m2m table configuration <table_configuration_m2m>` lists its relationships or turns them off, and ``null`` otherwise. New relationships are then not shown on the table's pages until they are added to that list, and their ``displayed`` is ``false``.
- ``m2m_dropped`` has the ``junction``, ``row_count`` (the number of rows deleted) and ``relationships`` (the names of the relationships removed, two for a self-referential junction table) of each junction table that was dropped.
- ``altered`` is ``false`` if the table's own schema did not change.

.. code-block:: json

    {
        "ok": true,
        "database": "m2m",
        "table": "movies",
        "altered": true,
        "created_tables": ["movies_tags", "awards", "movie_awards"],
        "dropped_tables": ["movie_actors"],
        "m2m_config": null,
        "m2m": {
            "movies_tags": {"name": "movies_tags", "displayed": true},
            "movie_awards": {"name": "movie_awards", "displayed": true}
        },
        "m2m_dropped": [
            {
                "junction": "movie_actors",
                "row_count": 2400,
                "relationships": ["movie_actors"]
            }
        ]
    }

The ``m2m`` entries are abbreviated here.

Errors for relationship operations use the :ref:`standard error format <json_api_errors>`, and nothing is changed:

- ``400`` for ``args`` that are not in the format described above, a table that is a view or does not have a single-column primary key, a junction ``name`` or ``new_table`` that exists already, a ``drop_m2m`` table that is not a junction table of this table or is a repeatable junction table, or more than 20 ``add_m2m`` operations. An error for a name that is taken says what has it, such as ``a table named movies_tags already exists``.
- ``403`` for a missing permission, or if the database is immutable.
- ``404`` if the table does not exist, or the other table does not exist or the actor cannot view it.

The request records a ``create-table`` :ref:`event <events>` for each table created and a ``drop-table`` event for each junction table dropped, as well as an ``alter-table`` event if the table's own schema changed.

.. _TableExtractView:

Extracting columns into another table
~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~

To move one or more columns of a table into another table, make a ``POST`` to ``/<database>/<table>/-/extract-columns``. You need :ref:`actions_view_table` and :ref:`actions_alter_table` on the source table and :ref:`actions_insert_row` on the destination. For a new destination you also need :ref:`actions_create_table` on the database. For an existing destination you need :ref:`actions_view_table` on that table.

The **Extract columns** menu appears on writable tables if you can view and alter the table and have both ``create-table`` and ``insert-row`` on the database. The API checks ``insert-row`` against the specific destination name for both preview and confirmation, so a grant for just that name works through the API.

Each distinct combination of values in those columns becomes one row of the other table. The columns are then removed from the original table and replaced by a single foreign key column which references the other table. Rows where every extracted column is ``null`` get a ``null`` foreign key.

::

    POST /<database>/<table>/-/extract-columns
    Content-Type: application/json
    Authorization: Bearer dstok_<rest-of-token>

.. code-block:: json

    {
        "columns": ["common_name", "latin_name"],
        "table": "species",
        "fk_column": "species_id",
        "rename": {
            "common_name": "name"
        },
        "label_column": "name",
        "confirm": true
    }

``columns`` is required. The other keys are optional:

- ``table`` is the name of the table to extract the columns into. It defaults to the names of the columns joined by underscores. The table is created if it does not exist.
- ``expected_table_exists`` can be set to the ``table_exists`` value from the preview. Set it to ``false`` to require a new table or ``true`` to require an existing table. If the destination no longer matches that choice, confirmation fails without changing either table.
- ``fk_column`` names the foreign key column on the original table. It defaults to the name of the other table followed by ``_id``, or the original name of the chosen primary key column if you specify ``pk``.
- ``pk`` picks one of the extracted columns as the primary key of a new table. Use its original name, before any renaming. Omit this option to generate an integer primary key called ``id``.
- ``rename`` maps the names of extracted columns to the names they should have in the other table.
- ``label_column`` chooses the :ref:`label column <table_configuration_label_column>` for the destination table. Use the column name after any renaming. In the example above, links from the original table display the value of ``name``. The actor needs :ref:`actions_set_label_column` on the destination, even when creating it. Omit this option or pass ``null`` to leave the label unchanged. The picker offers individual columns other than the primary key. To set a template, use the :ref:`label column API <TableSetLabelColumnView>` after extraction.

The original table's own primary key columns cannot be extracted. Extraction rebuilds the original table. If it has triggers or generated columns, the preview reports a problem and the operation is refused to avoid losing them.

On confirmation, Datasette refuses to remove columns referenced by a foreign key and rolls back the extraction if a previously working view would stop working.

If you extract into an existing table, its insert triggers run as usual. Any changes they make to the source rows happen before Datasette verifies the extraction.

Before replacing the source table, Datasette checks that joining the rebuilt table to the destination reconstructs every source row, including the SQLite storage type of each value. If a destination constraint prevents a match, two spellings collapse into one, or any other value changes during the rebuild, the request returns a ``400`` error and the entire extraction rolls back. This check requires an accessible SQLite rowid, so ``WITHOUT ROWID`` tables cannot be extracted from.

For example, this keeps the existing ``user_id`` values in the original table and turns them into foreign keys to ``users.user_id``. Links to users display their logins.

.. code-block:: json

    {
        "columns": ["user_id", "user_login", "user_name"],
        "table": "users",
        "pk": "user_id",
        "label_column": "user_login",
        "confirm": true
    }

Repeated identical combinations produce one user. If the same ``user_id`` has different logins or names, or a row has a login or name but a null ``user_id``, the confirmed extraction returns a ``400`` error and leaves both the data and schema unchanged. This check runs at confirmation even if the preview succeeded. Rows with all three values null keep a null foreign key. When you specify ``pk``, the preview and successful response include ``extracted_pk``, the name of the primary key in the new table after any renaming.

If ``table`` already exists the values are matched against its rows, and a row is added for each combination of values it does not have yet. That table must have a single primary key called ``id``, and columns with the same names and types as the extracted columns - use ``rename`` if they are called something different.

Those columns of the existing table must have a unique index or ``UNIQUE`` constraint covering exactly them, so that each value can only match one row. Extracting never adds an index to a table that exists already: a table without one is refused, with an error saying which columns need it. A table created by an earlier extract has that index.

Extracting several columns into the same table, one request at a time, turns each of them into a foreign key to one shared table. This extracts both ``caretaker`` and ``planted_by`` into a ``people`` table with a ``name`` column:

.. code-block:: json

    {
        "columns": ["caretaker"],
        "table": "people",
        "fk_column": "caretaker_id",
        "rename": {"caretaker": "name"},
        "confirm": true
    }

.. code-block:: json

    {
        "columns": ["planted_by"],
        "table": "people",
        "fk_column": "planted_by_id",
        "rename": {"planted_by": "name"},
        "confirm": true
    }

A confirmed request that succeeds returns this:

.. code-block:: json

    {
        "ok": true,
        "database": "data",
        "table": "trees",
        "table_url": "http://localhost/data/trees",
        "table_api_url": "http://localhost/data/trees.json",
        "schema": "CREATE TABLE ...",
        "before_schema": "CREATE TABLE ...",
        "fk_column": "species_id",
        "extracted_table": "species",
        "extracted_table_created": true,
        "label_column": "name",
        "extracted_table_url": "http://localhost/data/species",
        "extracted_table_api_url": "http://localhost/data/species.json",
        "extracted_schema": "CREATE TABLE ...",
        "extracted_rows": 12,
        "extracted_rows_added": 12
    }

``extracted_rows`` is the number of rows in the other table, and ``extracted_rows_added`` is how many of those this request added.

If you chose a label, ``label_column`` gives the saved column name. Datasette saves labels in its internal database after the extraction commits. If saving the label fails, the extraction still succeeds and the response includes ``label_column_warning``. You can then set the label on the destination table without repeating the extraction.

Nothing is changed unless the request includes ``"confirm": true``. Without it the response describes what the request would do, with a status of ``200``:

.. code-block:: json

    {
        "ok": true,
        "message": "Pass \"confirm\": true to confirm",
        "can_extract": true,
        "can_set_label_column": true,
        "problems": [],
        "table": "species",
        "table_exists": false,
        "fk_column": "species_id",
        "row_count": 1204,
        "distinct_count": 12,
        "new_row_count": 12,
        "null_row_count": 38
    }

That response includes the ``table`` and ``fk_column`` names that would be used, whether that table exists already as ``table_exists``, the ``columns`` being extracted, the ``target_columns`` of the other table and ``source_columns`` of the original table as they would end up, a ``row_count`` for the original table, the ``distinct_count`` of different values, the ``new_row_count`` of rows that would be added to the other table, the ``null_row_count`` of rows that would get a ``null`` foreign key and ``sample_rows`` showing the most common values and whether each one ``exists`` in the other table already. Any of those counts can be ``null`` if the table is too large to count quickly.

The preview includes ``can_set_label_column`` for the requested destination. It also has a ``can_extract`` boolean and a list of ``problems`` that would stop the extract from working, each with a ``field`` (``columns``, ``table``, ``pk``, ``fk_column``, ``label_column`` or ``rename``) and a ``message``. The same problems are returned as a ``400`` error if the request is confirmed.

``confirm`` must be the JSON boolean ``true``. ``"confirm": false`` is the same as leaving it out. Any other value, such as ``"true"`` or ``1``, is a ``400`` error, ``confirm must be true or false``, and nothing is changed.

A ``GET`` to the same URL lists the existing tables that the actor could extract columns into. Each has its ``columns`` and the ``unique_keys`` that values could be matched against, as lists of column names. ``column_kinds`` gives the kind of value each column of this table holds, for comparing with the ``kind`` of those columns, and ``can_create_table`` shows whether the actor has both ``create-table`` and ``insert-row`` on the database.

.. code-block:: json

    {
        "ok": true,
        "can_create_table": true,
        "column_kinds": {
            "id": "int",
            "address": "str",
            "caretaker": "str"
        },
        "tables": [
            {
                "name": "people",
                "columns": [
                    {"name": "name", "type": "TEXT", "kind": "str"}
                ],
                "unique_keys": [["name"]]
            }
        ]
    }

.. _TableSetColumnTypeView:

Setting a column type
~~~~~~~~~~~~~~~~~~~~~

To set a column type for a table column, make a ``POST`` to ``/<database>/<table>/-/set-column-type``. This requires the :ref:`actions_set_column_type` permission.

::

    POST /<database>/<table>/-/set-column-type
    Content-Type: application/json
    Authorization: Bearer dstok_<rest-of-token>

.. code-block:: json

    {
        "column": "title",
        "column_type": {
            "type": "email"
        }
    }

This will return a ``200`` response like this:

.. code-block:: json

    {
        "ok": true,
        "database": "data",
        "table": "posts",
        "column": "title",
        "column_type": {
            "type": "email",
            "config": null
        }
    }

To provide column type configuration, include a ``config`` object:

.. code-block:: json

    {
        "column": "title",
        "column_type": {
            "type": "url",
            "config": {
                "max_length": 200
            }
        }
    }

To clear an existing column type assignment, set ``column_type`` to ``null``:

.. code-block:: json

    {
        "column": "title",
        "column_type": null
    }

This API stores the assignment in Datasette's internal database, so it can be used with immutable databases as well as mutable ones.

Any errors will use the :ref:`standard error format <json_api_errors>`, with a ``400`` status code for a bad input or a ``403`` status code for an authentication or permission error.

.. _TableSetLabelColumnView:

Setting the label column
~~~~~~~~~~~~~~~~~~~~~~~~

To set the :ref:`label column <table_configuration_label_column>` of a table, make a ``POST`` to ``/<database>/<table>/-/set-label-column``. This requires the :ref:`actions_set_label_column` permission.

::

    POST /<database>/<table>/-/set-label-column
    Content-Type: application/json
    Authorization: Bearer dstok_<rest-of-token>

``label_column`` can be a column name or a :ref:`label template <table_configuration_label_template>`:

.. code-block:: json

    {
        "label_column": "{app_label}: {model}"
    }

This will return a ``200`` response like this:

.. code-block:: json

    {
        "ok": true,
        "database": "data",
        "table": "django_content_type",
        "label_column": "{app_label}: {model}",
        "label": {
            "label_column": null,
            "label_template": "{app_label}: {model}",
            "source": "saved"
        }
    }

``label_column`` is the label that was saved, with column names spelled as they are in the table. ``label`` is the label the table now uses: ``label_column`` for a single column or ``label_template`` for a template, and its ``source``, which is ``"saved"``, ``"configured"`` or ``"detected"``. ``label`` is ``null`` if the table has no label.

A saved label takes priority over the ``label_column`` table configuration. To remove it, so that the table uses its configured or detected label column again, set ``label_column`` to ``null``:

.. code-block:: json

    {
        "label_column": null
    }

This API stores the label in Datasette's internal database, so it can be used with immutable databases as well as mutable ones. It lasts across restarts only if the internal database is a file, see :ref:`internals_internal`. If a column the saved label uses is later removed from the table, the label is ignored.

Any errors will use the :ref:`standard error format <json_api_errors>`, with a ``400`` status code for a label column that is not a column of the table, a template that cannot be parsed or a view, a ``403`` status code for an authentication or permission error, or a ``404`` if the table does not exist.

.. _TableDropView:

Dropping tables
~~~~~~~~~~~~~~~

To drop a table, make a ``POST`` to ``/<database>/<table>/-/drop``. This requires the :ref:`actions_drop_table` permission.

::

    POST /<database>/<table>/-/drop
    Content-Type: application/json
    Authorization: Bearer dstok_<rest-of-token>

Without a POST body this will return a status ``200`` with a note about how many rows will be deleted:

.. code-block:: json

    {
        "ok": true,
        "database": "<database>",
        "table": "<table>",
        "row_count": 5,
        "message": "Pass \"confirm\": true to confirm"
    }

If you pass the following POST body:

.. code-block:: json

    {
        "confirm": true
    }

Then the table will be dropped and a status ``200`` response of ``{"ok": true}`` will be returned.

``confirm`` must be the JSON boolean ``true``. ``"confirm": false`` returns the same response as no body. Any other value, such as ``"true"``, ``"no"``, ``1`` or ``null``, is a ``400`` error, ``confirm must be true or false``, and the table is not dropped.

Any errors will use the :ref:`standard error format <json_api_errors>`, with a ``400`` status code for a bad input or a ``403`` status code for an authentication or permission error.
