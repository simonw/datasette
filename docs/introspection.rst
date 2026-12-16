.. _introspection:

Introspection
=============

Datasette includes some pages and JSON API endpoints for introspecting the current instance. These can be used to understand some of the internals of Datasette and to see how a particular instance has been configured.

Each of these pages can be viewed in your browser. Add ``.json`` to the URL to get back the contents as JSON.

JSON responses that return an object include an ``"ok": true`` key, consistent with the rest of the :ref:`JSON API <json_api>`.

The introspection endpoints documented on this page are covered by the :ref:`JSON API stability promise <json_api_stability>`, with the exception of the debug endpoints ``/-/threads``, ``/-/tasks`` and ``/-/actions``, whose shapes may change in future releases.

.. _JsonDataView_versions:

/-/versions
-----------

Shows the version of Datasette, Python and SQLite. `Versions example <https://latest.datasette.io/-/versions>`_:

.. code-block:: json

    {
        "ok": true,
        "datasette": {
            "version": "0.60"
        },
        "python": {
            "full": "3.8.12 (default, Dec 21 2021, 10:45:09) \n[GCC 10.2.1 20210110]",
            "version": "3.8.12"
        },
        "sqlite": {
            "extensions": {
                "json1": null
            },
            "fts_versions": [
                "FTS5",
                "FTS4",
                "FTS3"
            ],
            "compile_options": [
                "COMPILER=gcc-6.3.0 20170516",
                "ENABLE_FTS3",
                "ENABLE_FTS4",
                "ENABLE_FTS5",
                "ENABLE_JSON1",
                "ENABLE_RTREE",
                "THREADSAFE=1"
            ],
            "version": "3.37.0"
        }
    }

.. _JsonDataView_plugins:

/-/plugins
----------

Shows a list of currently installed plugins and their versions. `Plugins example <https://datasette.io/-/plugins>`_:

.. code-block:: json

    [
        {
            "name": "datasette_cluster_map",
            "static": true,
            "templates": false,
            "version": "0.10",
            "hooks": ["extra_css_urls", "extra_js_urls", "extra_body_script"]
        }
    ]

Add ``?all=1`` to include details of the default plugins baked into Datasette.

.. _JsonDataView_settings:

/-/settings
-----------

Shows the :ref:`settings` for this instance of Datasette. `Settings example <https://latest.datasette.io/-/settings>`_:

.. code-block:: json

    {
        "ok": true,
        "default_facet_size": 30,
        "default_page_size": 100,
        "facet_suggest_time_limit_ms": 50,
        "facet_time_limit_ms": 1000,
        "max_returned_rows": 1000,
        "sql_time_limit_ms": 1000
    }

.. _JsonDataView_config:

/-/config
---------

Shows the :ref:`configuration <configuration>` for this instance of Datasette. This is generally the contents of the :ref:`datasette.yaml or datasette.json <configuration_reference>` file, which can include plugin configuration as well.

This endpoint requires the ``permissions-debug`` permission, because configuration can include ``allow`` blocks, the names of private tables and the SQL of private stored queries. Example output:

.. code-block:: json

    {
        "ok": true,
        "settings": {
            "template_debug": true,
            "trace_debug": true,
            "force_https_urls": true
        }
    }

Any keys that include the one of the following substrings in their names will be returned as redacted ``***`` output, to help avoid accidentally leaking private configuration information: ``secret``, ``key``, ``password``, ``token``, ``hash``, ``dsn``.

.. _JsonDataView_databases:

/-/databases
------------

Shows currently attached databases that the current actor is allowed to view, based on the ``view-database`` permission. `Databases example <https://latest.datasette.io/-/databases>`_:

.. code-block:: json

    {
        "ok": true,
        "databases": [
            {
                "hash": null,
                "is_memory": false,
                "is_mutable": true,
                "name": "fixtures",
                "path": "fixtures.db",
                "size": 225280
            }
        ]
    }

.. _JsonDataView_actions:

/-/actions
----------

Shows all actions registered with the permission system, including those added by plugins. Requires the ``permissions-debug`` permission.

.. code-block:: json

    {
        "ok": true,
        "actions": [
            {
                "name": "view-instance",
                "abbr": "vi",
                "description": "View Datasette instance",
                "takes_parent": false,
                "takes_child": false,
                "resource_class": null,
                "also_requires": null
            }
        ]
    }

.. _JumpView:

/-/jump
-------

Press ``/`` to open the "Jump to" menu. To go to the :ref:`homepage <IndexView>`, press ``/`` again and then Enter. You can also type ``home`` in the menu.

The ``/-/jump`` endpoint returns a JSON list of items that the current actor has permission to view. By default this includes the homepage, databases, tables, views and stored queries, and plugins can contribute additional items. :ref:`Hidden tables <DatabaseView_hidden>` are not included.

Each item includes a ``type`` string used as a category label in the menu. Items can also include an optional ``description`` with longer text describing that individual result, and an optional ``display_name`` with a human-readable label - for stored queries this is the query ``title``, if one has been set.

Items also include the arguments that were used to construct their URL using the :ref:`internals_datasette_urls` methods. Databases include a ``database`` key, tables and views include ``database`` and ``table`` keys and stored queries include ``database`` and ``query`` keys.

Use ``?q=`` to search by name. A single slash (``?q=/``) returns only the homepage. Other searches containing a slash also match paths. For example, ``?q=/fixtures/fa`` and ``?q=fixtures/fa`` both match ``/fixtures/facetable``. Exact paths come first, followed by paths that start with the search, then other paths containing it and finally items that match only by name.

Search for databases, tables, views and stored queries using their original names, without the :ref:`setting_base_url` prefix or URL encoding. For example, if a database called ``news`` has a table called ``recent stories``, type ``/news/recent stories`` in the menu. The resulting link uses the configured database route and URL encoding. :ref:`Plugins <plugin_hook_jump_items_sql>` can also supply searchable paths.

Use ``?type=`` to return only items of a specific type, for example ``?type=table``. This parameter can be repeated to include multiple types, for example ``?type=table&type=database``. The default item types are ``instance`` (the homepage), ``database``, ``table``, ``view`` and ``query`` - plugins may add their own.

Use ``?database=`` to return only items that belong to a database: the database itself and its tables, views and stored queries, for example ``?database=fixtures&type=table&q=facet`` to search the tables of the ``fixtures`` database. An item belongs to a database if it has a ``database`` key, so items that :ref:`plugins <plugin_hook_jump_items_sql>` add are included if their URL is built with a ``database`` argument, and left out if it is not. Items are then searched and ranked without the database name that their text and ``name`` start with, so ``?q=fix&database=fixtures&type=table`` only returns tables with ``fix`` in their name, and an exact match for a table name comes first, followed by names that start with ``?q=``. This parameter can be repeated to include the items of several databases. The filter is applied before results are limited, so a database's items are found however many items in other databases match ``?q=``. A database that does not exist, or that the actor cannot view, returns an empty ``matches`` list.

`Jump example <https://latest.datasette.io/-/jump>`_:

.. code-block:: json

    {
        "ok": true,
        "matches": [
            {
                "name": "fixtures",
                "url": "/fixtures",
                "type": "database",
                "description": null,
                "database": "fixtures"
            },
            {
                "name": "fixtures: facetable",
                "url": "/fixtures/facetable",
                "type": "table",
                "description": null,
                "database": "fixtures",
                "table": "facetable"
            },
            {
                "name": "fixtures: recent_releases",
                "url": "/fixtures/recent_releases",
                "type": "query",
                "description": null,
                "database": "fixtures",
                "query": "recent_releases"
            },
            {
                "name": "Homepage",
                "url": "/",
                "type": "instance",
                "description": null
            }
        ],
        "truncated": false
    }

Search example with ``?q=facet`` returns only items matching ``.*facet.*``:

.. code-block:: json

    {
        "ok": true,
        "matches": [
            {
                "name": "fixtures: facetable",
                "url": "/fixtures/facetable",
                "type": "table",
                "description": null,
                "database": "fixtures",
                "table": "facetable"
            }
        ],
        "truncated": false
    }

When multiple search terms are provided (e.g., ``?q=user+profile``), items must match the pattern ``.*user.*profile.*``. Results are ordered by relevance, then by item type and shortest display name.

Search example with ``?q=facet&type=table&database=fixtures`` returns only tables in the ``fixtures`` database:

.. code-block:: json

    {
        "ok": true,
        "matches": [
            {
                "name": "fixtures: facetable",
                "url": "/fixtures/facetable",
                "type": "table",
                "description": null,
                "database": "fixtures",
                "table": "facetable"
            }
        ],
        "truncated": false
    }

At most 100 items are returned. ``truncated`` is ``true`` if more items matched.

.. _AutocompleteDebugView:

/-/debug/autocomplete
---------------------

The debug tool at ``/-/debug/autocomplete`` can be used to try out the autocomplete component against a specific table. Pass ``?database=db&table=table`` to display an autocomplete field backed by that table's ``/-/autocomplete`` endpoint.

Without those query string arguments, the page lists up to five tables with detected label columns, scanning at most 100 tables.

.. _JsonDataView_threads:

/-/threads
----------

Shows details of threads and ``asyncio`` tasks. This endpoint requires the ``permissions-debug`` permission, since it exposes runtime internals. Example output:

.. code-block:: json

    {
        "ok": true,
        "num_threads": 2,
        "threads": [
            {
                "daemon": false,
                "ident": 4759197120,
                "name": "MainThread"
            },
            {
                "daemon": true,
                "ident": 123145319682048,
                "name": "Thread-1"
            },
        ],
        "num_tasks": 3,
        "tasks": [
            "<Task pending coro=<RequestResponseCycle.run_asgi() running at uvicorn/protocols/http/httptools_impl.py:385> cb=[set.discard()]>",
            "<Task pending coro=<Server.serve() running at uvicorn/main.py:361> wait_for=<Future pending cb=[<TaskWakeupMethWrapper object at 0x10365c3d0>()]> cb=[run_until_complete.<locals>.<lambda>()]>",
            "<Task pending coro=<LifespanOn.main() running at uvicorn/lifespan/on.py:48> wait_for=<Future pending cb=[<TaskWakeupMethWrapper object at 0x10364f050>()]>>"
        ]
    }

.. _JsonDataView_tasks:

/-/tasks
--------

Shows the state of every supervised background task registered with :ref:`datasette.add_background_task() <datasette_add_background_task>`; see also :ref:`BackgroundTask <BackgroundTask>` for what each field below means, and :ref:`datasette_lifecycle` for when tasks are launched. This endpoint requires the ``permissions-debug`` permission, since a crashed task's ``exception`` field can reveal internals such as file paths or query text:

.. code-block:: json

    {
        "ok": true,
        "tasks": [
            {
                "name": "my_plugin.poll_for_updates",
                "state": "running",
                "function": "my_plugin.poll_for_updates",
                "started_at": "2026-07-30T12:00:00+00:00",
                "exception": null
            },
            {
                "name": "my_plugin.broken_task",
                "state": "crashed",
                "function": "my_plugin.broken_task",
                "started_at": "2026-07-30T12:00:00+00:00",
                "exception": "ValueError('something went wrong')"
            }
        ],
        "launched": true
    }

Tasks that have not finished are listed in the order they were registered, after the 100 most recently finished tasks, oldest first. Finished tasks older than that are not listed.

Each entry's ``function`` identifies the callable by its dotted module and qualified name.

Each entry's ``state`` is one of ``registered`` (added but not yet launched), ``running``, ``completed``, ``crashed`` or ``cancelled``. ``exception`` is a one-line ``repr()`` of the exception for a ``crashed`` task, or ``null`` otherwise - the full traceback is written to the ``datasette.background_tasks`` logger instead, to keep this payload skimmable.

The top-level ``launched`` flag reports whether the instance has run its one-time background task launch (after ``startup`` hooks finish, or via lifespan/first-request/:ref:`start_background_tasks() <datasette_start_background_tasks>`). It distinguishes "no tasks have been registered" (``tasks`` is empty either way) from "tasks are registered but nothing has armed the launch yet" (``launched`` is ``false`` and every task's ``state`` is still ``registered``) - useful when debugging a host that never triggers Datasette's lifespan events.

.. _JsonDataView_actor:

/-/actor
--------

Shows the currently authenticated actor. Useful for debugging Datasette authentication plugins.

.. code-block:: json

    {
        "ok": true,
        "actor": {
            "id": 1,
            "username": "some-user"
        }
    }


.. _MessagesDebugView:

/-/messages
-----------

The debug tool at ``/-/messages`` can be used to set flash messages to try out that feature. See :ref:`datasette_add_message` for details of this feature.
