.. _configuration:

Configuration
=============

Datasette offers several ways to configure your Datasette instances: server settings, plugin configuration, authentication, and more.

Most configuration can be handled using a ``datasette.yaml`` configuration file, passed to datasette using the ``-c/--config`` flag:

.. code-block:: bash

    datasette mydatabase.db --config datasette.yaml

This file can also use JSON, as ``datasette.json``. YAML is recommended over JSON due to its support for comments and multi-line strings.

.. _configuration_cli:

Configuration via the command-line
----------------------------------

The recommended way to configure Datasette is using a ``datasette.yaml`` file passed to ``-c/--config``. You can also pass individual settings to Datasette using the ``-s/--setting`` option, which can be used multiple times:

.. code-block:: bash

    datasette mydatabase.db \
      --setting settings.default_page_size 50 \
      --setting settings.sql_time_limit_ms 3500

This option takes dotted-notation for the first argument and a value for the second argument. This means you can use it to set any configuration value that would be valid in a ``datasette.yaml`` file.

It also works for plugin configuration, for example for `datasette-cluster-map <https://datasette.io/plugins/datasette-cluster-map>`_:

.. code-block:: bash

    datasette mydatabase.db \
      --setting plugins.datasette-cluster-map.latitude_column xlat \
      --setting plugins.datasette-cluster-map.longitude_column xlon

If the value you provide is a valid JSON object or list it will be treated as nested data, allowing you to configure plugins that accept lists such as `datasette-proxy-url <https://datasette.io/plugins/datasette-proxy-url>`_:

.. code-block:: bash

    datasette mydatabase.db \
      -s plugins.datasette-proxy-url.paths '[{"path": "/proxy", "backend": "http://example.com/"}]'

This is equivalent to a ``datasette.yaml`` file containing the following:

.. [[[cog
    from metadata_doc import config_example
    import textwrap
    config_example(cog, textwrap.dedent(
      """
      plugins:
        datasette-proxy-url:
          paths:
          - path: /proxy
            backend: http://example.com/
      """).strip()
      )
.. ]]]

.. tab:: datasette.yaml

    .. code-block:: yaml

        plugins:
          datasette-proxy-url:
            paths:
            - path: /proxy
              backend: http://example.com/

.. tab:: datasette.json

    .. code-block:: json

        {
          "plugins": {
            "datasette-proxy-url": {
              "paths": [
                {
                  "path": "/proxy",
                  "backend": "http://example.com/"
                }
              ]
            }
          }
        }
.. [[[end]]]


.. _configuration_reference:

``datasette.yaml`` reference
----------------------------

The following example shows some of the valid configuration options that can exist inside ``datasette.yaml``.

.. [[[cog
    from metadata_doc import config_example
    import textwrap
    config_example(cog, textwrap.dedent(
      """
        # Datasette settings block
        settings:
          default_page_size: 50
          sql_time_limit_ms: 3500
          max_returned_rows: 2000

        # top-level plugin configuration
        plugins:
          datasette-my-plugin:
            key: valueA

        # Database and table-level configuration
        databases:
          your_db_name:
            # plugin configuration for the your_db_name database
            plugins:
              datasette-my-plugin:
                key: valueA
            tables:
              your_table_name:
                allow:
                  # Only the root user can access this table
                  id: root
                # plugin configuration for the your_table_name table
                # inside your_db_name database
                plugins:
                  datasette-my-plugin:
                    key: valueB
        """)
      )
.. ]]]

.. tab:: datasette.yaml

    .. code-block:: yaml


        # Datasette settings block
        settings:
          default_page_size: 50
          sql_time_limit_ms: 3500
          max_returned_rows: 2000

        # top-level plugin configuration
        plugins:
          datasette-my-plugin:
            key: valueA

        # Database and table-level configuration
        databases:
          your_db_name:
            # plugin configuration for the your_db_name database
            plugins:
              datasette-my-plugin:
                key: valueA
            tables:
              your_table_name:
                allow:
                  # Only the root user can access this table
                  id: root
                # plugin configuration for the your_table_name table
                # inside your_db_name database
                plugins:
                  datasette-my-plugin:
                    key: valueB


.. tab:: datasette.json

    .. code-block:: json

        {
          "settings": {
            "default_page_size": 50,
            "sql_time_limit_ms": 3500,
            "max_returned_rows": 2000
          },
          "plugins": {
            "datasette-my-plugin": {
              "key": "valueA"
            }
          },
          "databases": {
            "your_db_name": {
              "plugins": {
                "datasette-my-plugin": {
                  "key": "valueA"
                }
              },
              "tables": {
                "your_table_name": {
                  "allow": {
                    "id": "root"
                  },
                  "plugins": {
                    "datasette-my-plugin": {
                      "key": "valueB"
                    }
                  }
                }
              }
            }
          }
        }
.. [[[end]]]

.. _configuration_reference_settings:

Settings
~~~~~~~~

:ref:`settings` can be configured in ``datasette.yaml`` with the ``settings`` key:

.. [[[cog
    from metadata_doc import config_example
    import textwrap
    config_example(cog, textwrap.dedent(
      """
        # inside datasette.yaml
        settings:
          default_allow_sql: off
          default_page_size: 50
        """).strip()
      )
.. ]]]

.. tab:: datasette.yaml

    .. code-block:: yaml

        # inside datasette.yaml
        settings:
          default_allow_sql: off
          default_page_size: 50

.. tab:: datasette.json

    .. code-block:: json

        {
          "settings": {
            "default_allow_sql": "off",
            "default_page_size": 50
          }
        }
.. [[[end]]]

The full list of settings is available in the :ref:`settings documentation <settings>`. Settings can also be passed to Datasette using one or more ``--setting name value`` command line options.`

.. _configuration_reference_cors:

CORS
~~~~

The ``--cors`` option lets JavaScript on any website read Datasette's JSON API, as described in :ref:`json_api_cors`. To allow only specific websites, list their origins with the ``cors`` key:

.. [[[cog
    from metadata_doc import config_example
    import textwrap
    config_example(cog, textwrap.dedent(
      """
        # inside datasette.yaml
        cors:
          origins:
          - https://simonwillison.net
          - https://*.simonwillison.net
          - http://localhost:*
        """).strip()
      )
.. ]]]

.. tab:: datasette.yaml

    .. code-block:: yaml

        # inside datasette.yaml
        cors:
          origins:
          - https://simonwillison.net
          - https://*.simonwillison.net
          - http://localhost:*

.. tab:: datasette.json

    .. code-block:: json

        {
          "cors": {
            "origins": [
              "https://simonwillison.net",
              "https://*.simonwillison.net",
              "http://localhost:*"
            ]
          }
        }
.. [[[end]]]

Datasette compares the ``Origin`` header of each request with this list. If it matches, the response gets the :ref:`CORS headers <json_api_cors>` with ``Access-Control-Allow-Origin`` set to that origin, such as ``Access-Control-Allow-Origin: https://simonwillison.net``. Requests from other origins get no CORS headers, so browsers will not let JavaScript on those sites read the response. Responses also get a ``Vary: Origin`` header, so that caches do not serve a response meant for one origin to another.

An origin is a scheme, a host and an optional port, with no path. Browsers send them exactly, so ``https://simonwillison.net`` does not allow ``http://simonwillison.net``, ``https://www.simonwillison.net`` or ``https://simonwillison.net:8443``. Each item in the list can be:

- An origin, such as ``https://simonwillison.net`` or ``http://localhost:8001``.
- A host with no scheme, such as ``simonwillison.net``, which means ``https://simonwillison.net``.
- An origin starting ``*.``, such as ``https://*.simonwillison.net``, which allows every subdomain at any depth: ``https://www.simonwillison.net`` and ``https://a.b.simonwillison.net``, but not ``https://simonwillison.net`` itself.
- An origin with ``*`` as its port, such as ``http://localhost:*``, which allows any port, including none.
- ``*``, which allows every origin, like ``--cors``.

``null`` cannot be listed. Browsers send ``Origin: null`` from sandboxed iframes and local files, which any website can create.

If the list contains any origins it takes precedence over ``--cors``, so a configuration file that limits CORS to some origins is not undone by a deployment script that passes ``--cors``.

CORS responses do not include ``Access-Control-Allow-Credentials: true``. Browsers will not let JavaScript read the response to a cross-origin request made with the visitor's cookies, so JavaScript on the listed sites can only read what a signed-out visitor could see, unless it sends an :ref:`API token <CreateTokenView>` in an ``Authorization: Bearer`` header.

.. _configuration_reference_plugins:

Plugin configuration
~~~~~~~~~~~~~~~~~~~~

:ref:`Datasette plugins <plugins>` often require configuration. This plugin configuration should be placed in ``plugins`` keys inside ``datasette.yaml``.

Most plugins are configured at the top-level of the file, using the ``plugins`` key:

.. [[[cog
    from metadata_doc import config_example
    import textwrap
    config_example(cog, textwrap.dedent(
      """
        # inside datasette.yaml
        plugins:
          datasette-my-plugin:
            key: my_value
        """).strip()
      )
.. ]]]

.. tab:: datasette.yaml

    .. code-block:: yaml

        # inside datasette.yaml
        plugins:
          datasette-my-plugin:
            key: my_value

.. tab:: datasette.json

    .. code-block:: json

        {
          "plugins": {
            "datasette-my-plugin": {
              "key": "my_value"
            }
          }
        }
.. [[[end]]]

Some plugins can be configured at the database or table level. These should use a ``plugins`` key nested under the appropriate place within the ``databases`` object:

.. [[[cog
    from metadata_doc import config_example
    import textwrap
    config_example(cog, textwrap.dedent(
      """
        # inside datasette.yaml
        databases:
          my_database:
            # plugin configuration for the my_database database
            plugins:
              datasette-my-plugin:
                key: my_value
          my_other_database:
            tables:
              my_table:
                # plugin configuration for the my_table table inside the my_other_database database
                plugins:
                  datasette-my-plugin:
                    key: my_value
      """).strip()
      )
.. ]]]

.. tab:: datasette.yaml

    .. code-block:: yaml

        # inside datasette.yaml
        databases:
          my_database:
            # plugin configuration for the my_database database
            plugins:
              datasette-my-plugin:
                key: my_value
          my_other_database:
            tables:
              my_table:
                # plugin configuration for the my_table table inside the my_other_database database
                plugins:
                  datasette-my-plugin:
                    key: my_value

.. tab:: datasette.json

    .. code-block:: json

        {
          "databases": {
            "my_database": {
              "plugins": {
                "datasette-my-plugin": {
                  "key": "my_value"
                }
              }
            },
            "my_other_database": {
              "tables": {
                "my_table": {
                  "plugins": {
                    "datasette-my-plugin": {
                      "key": "my_value"
                    }
                  }
                }
              }
            }
          }
        }
.. [[[end]]]


.. _configuration_reference_permissions:

Permissions configuration
~~~~~~~~~~~~~~~~~~~~~~~~~

Datasette's :ref:`authentication and permissions <authentication>` system can also be configured using ``datasette.yaml``.

Here is a simple example:

.. [[[cog
    from metadata_doc import config_example
    import textwrap
    config_example(cog, textwrap.dedent(
      """
        # Instance is only available to users 'sharon' and 'percy':
        allow:
          id:
          - sharon
          - percy

        # Only 'percy' is allowed access to the accounting database:
        databases:
          accounting:
            allow:
              id: percy
      """).strip()
      )
.. ]]]

.. tab:: datasette.yaml

    .. code-block:: yaml

        # Instance is only available to users 'sharon' and 'percy':
        allow:
          id:
          - sharon
          - percy

        # Only 'percy' is allowed access to the accounting database:
        databases:
          accounting:
            allow:
              id: percy

.. tab:: datasette.json

    .. code-block:: json

        {
          "allow": {
            "id": [
              "sharon",
              "percy"
            ]
          },
          "databases": {
            "accounting": {
              "allow": {
                "id": "percy"
              }
            }
          }
        }
.. [[[end]]]

:ref:`authentication_permissions_config` has the full details.

.. _configuration_reference_queries:

Queries configuration
~~~~~~~~~~~~~~~~~~~~~

:ref:`Queries <queries>` are named SQL queries that appear in the Datasette interface. They can be configured in ``datasette.yaml`` using the ``queries`` key at the database level:

.. [[[cog
    from metadata_doc import config_example, config_example
    config_example(cog, {
        "databases": {
           "sf-trees": {
               "queries": {
                   "just_species": {
                       "sql": "select qSpecies from Street_Tree_List"
                   }
               }
           }
        }
    })
.. ]]]

.. tab:: datasette.yaml

    .. code-block:: yaml

        databases:
          sf-trees:
            queries:
              just_species:
                sql: select qSpecies from Street_Tree_List


.. tab:: datasette.json

    .. code-block:: json

        {
          "databases": {
            "sf-trees": {
              "queries": {
                "just_species": {
                  "sql": "select qSpecies from Street_Tree_List"
                }
              }
            }
          }
        }
.. [[[end]]]

See the :ref:`queries documentation <queries>` for more, including how to configure :ref:`writable queries <queries_writable>`.

.. _configuration_reference_css_js:

Custom CSS and JavaScript
~~~~~~~~~~~~~~~~~~~~~~~~~

Datasette can load additional CSS and JavaScript files, configured in ``datasette.yaml`` like this:

.. [[[cog
    from metadata_doc import config_example
    config_example(cog, """
        extra_css_urls:
        - https://simonwillison.net/static/css/all.bf8cd891642c.css
        extra_js_urls:
        - https://code.jquery.com/jquery-3.2.1.slim.min.js
    """)
.. ]]]

.. tab:: datasette.yaml

    .. code-block:: yaml


            extra_css_urls:
            - https://simonwillison.net/static/css/all.bf8cd891642c.css
            extra_js_urls:
            - https://code.jquery.com/jquery-3.2.1.slim.min.js


.. tab:: datasette.json

    .. code-block:: json

        {
          "extra_css_urls": [
            "https://simonwillison.net/static/css/all.bf8cd891642c.css"
          ],
          "extra_js_urls": [
            "https://code.jquery.com/jquery-3.2.1.slim.min.js"
          ]
        }
.. [[[end]]]

The extra CSS and JavaScript files will be linked in the ``<head>`` of every page:

.. code-block:: html

    <link rel="stylesheet" href="https://simonwillison.net/static/css/all.bf8cd891642c.css">
    <script src="https://code.jquery.com/jquery-3.2.1.slim.min.js"></script>

You can also specify a SRI (subresource integrity hash) for these assets:

.. [[[cog
    config_example(cog, """
        extra_css_urls:
        - url: https://simonwillison.net/static/css/all.bf8cd891642c.css
          sri: sha384-9qIZekWUyjCyDIf2YK1FRoKiPJq4PHt6tp/ulnuuyRBvazd0hG7pWbE99zvwSznI
        extra_js_urls:
        - url: https://code.jquery.com/jquery-3.2.1.slim.min.js
          sri: sha256-k2WSCIexGzOj3Euiig+TlR8gA0EmPjuc79OEeY5L45g=
    """)
.. ]]]

.. tab:: datasette.yaml

    .. code-block:: yaml


            extra_css_urls:
            - url: https://simonwillison.net/static/css/all.bf8cd891642c.css
              sri: sha384-9qIZekWUyjCyDIf2YK1FRoKiPJq4PHt6tp/ulnuuyRBvazd0hG7pWbE99zvwSznI
            extra_js_urls:
            - url: https://code.jquery.com/jquery-3.2.1.slim.min.js
              sri: sha256-k2WSCIexGzOj3Euiig+TlR8gA0EmPjuc79OEeY5L45g=


.. tab:: datasette.json

    .. code-block:: json

        {
          "extra_css_urls": [
            {
              "url": "https://simonwillison.net/static/css/all.bf8cd891642c.css",
              "sri": "sha384-9qIZekWUyjCyDIf2YK1FRoKiPJq4PHt6tp/ulnuuyRBvazd0hG7pWbE99zvwSznI"
            }
          ],
          "extra_js_urls": [
            {
              "url": "https://code.jquery.com/jquery-3.2.1.slim.min.js",
              "sri": "sha256-k2WSCIexGzOj3Euiig+TlR8gA0EmPjuc79OEeY5L45g="
            }
          ]
        }
.. [[[end]]]

This will produce:

.. code-block:: html

    <link rel="stylesheet" href="https://simonwillison.net/static/css/all.bf8cd891642c.css"
        integrity="sha384-9qIZekWUyjCyDIf2YK1FRoKiPJq4PHt6tp/ulnuuyRBvazd0hG7pWbE99zvwSznI"
        crossorigin="anonymous">
    <script src="https://code.jquery.com/jquery-3.2.1.slim.min.js"
        integrity="sha256-k2WSCIexGzOj3Euiig+TlR8gA0EmPjuc79OEeY5L45g="
        crossorigin="anonymous"></script>

Modern browsers will only execute the stylesheet or JavaScript if the SRI hash
matches the content served. You can generate hashes using `www.srihash.org <https://www.srihash.org/>`_

Items in ``"extra_js_urls"`` can specify ``"module": true`` if they reference JavaScript that uses `JavaScript modules <https://developer.mozilla.org/en-US/docs/Web/JavaScript/Guide/Modules>`__. This configuration:

.. [[[cog
    config_example(cog, """
        extra_js_urls:
        - url: https://example.datasette.io/module.js
          module: true
    """)
.. ]]]

.. tab:: datasette.yaml

    .. code-block:: yaml


            extra_js_urls:
            - url: https://example.datasette.io/module.js
              module: true


.. tab:: datasette.json

    .. code-block:: json

        {
          "extra_js_urls": [
            {
              "url": "https://example.datasette.io/module.js",
              "module": true
            }
          ]
        }
.. [[[end]]]

Will produce this HTML:

.. code-block:: html

    <script type="module" src="https://example.datasette.io/module.js"></script>

.. _configuration_reference_table:

Table configuration
~~~~~~~~~~~~~~~~~~~

Datasette supports a number of table-level configuration options inside ``datasette.yaml``. These are placed under ``databases.database_name.tables.table_name``.

.. _table_configuration_sort:

``sort`` / ``sort_desc``
^^^^^^^^^^^^^^^^^^^^^^^^

By default Datasette tables are sorted by primary key. You can set a default sort order for a specific table using the ``sort`` or ``sort_desc`` properties:

.. [[[cog
    from metadata_doc import config_example
    import textwrap
    config_example(cog, textwrap.dedent(
      """
        databases:
          mydatabase:
            tables:
              example_table:
                sort: created
      """).strip()
    )
.. ]]]

.. tab:: datasette.yaml

    .. code-block:: yaml

        databases:
          mydatabase:
            tables:
              example_table:
                sort: created

.. tab:: datasette.json

    .. code-block:: json

        {
          "databases": {
            "mydatabase": {
              "tables": {
                "example_table": {
                  "sort": "created"
                }
              }
            }
          }
        }
.. [[[end]]]

Or use ``sort_desc`` to sort in descending order:

.. [[[cog
    config_example(cog, textwrap.dedent(
      """
        databases:
          mydatabase:
            tables:
              example_table:
                sort_desc: created
      """).strip()
    )
.. ]]]

.. tab:: datasette.yaml

    .. code-block:: yaml

        databases:
          mydatabase:
            tables:
              example_table:
                sort_desc: created

.. tab:: datasette.json

    .. code-block:: json

        {
          "databases": {
            "mydatabase": {
              "tables": {
                "example_table": {
                  "sort_desc": "created"
                }
              }
            }
          }
        }
.. [[[end]]]

.. _table_configuration_size:

``size``
^^^^^^^^

Datasette defaults to displaying 100 rows per page, for both tables and views. You can change this on a per-table or per-view basis using the ``size`` key:

.. [[[cog
    config_example(cog, textwrap.dedent(
      """
        databases:
          mydatabase:
            tables:
              example_table:
                size: 10
      """).strip()
    )
.. ]]]

.. tab:: datasette.yaml

    .. code-block:: yaml

        databases:
          mydatabase:
            tables:
              example_table:
                size: 10

.. tab:: datasette.json

    .. code-block:: json

        {
          "databases": {
            "mydatabase": {
              "tables": {
                "example_table": {
                  "size": 10
                }
              }
            }
          }
        }
.. [[[end]]]

This size can still be over-ridden by passing e.g. ``?_size=50`` in the query string.

.. _table_configuration_sortable_columns:

``sortable_columns``
^^^^^^^^^^^^^^^^^^^^

Datasette allows any column to be used for sorting by default. If you need to control which columns are available for sorting you can do so using ``sortable_columns``:

.. [[[cog
    config_example(cog, textwrap.dedent(
      """
        databases:
          mydatabase:
            tables:
              example_table:
                sortable_columns:
                - height
                - weight
      """).strip()
    )
.. ]]]

.. tab:: datasette.yaml

    .. code-block:: yaml

        databases:
          mydatabase:
            tables:
              example_table:
                sortable_columns:
                - height
                - weight

.. tab:: datasette.json

    .. code-block:: json

        {
          "databases": {
            "mydatabase": {
              "tables": {
                "example_table": {
                  "sortable_columns": [
                    "height",
                    "weight"
                  ]
                }
              }
            }
          }
        }
.. [[[end]]]

This will restrict sorting of ``example_table`` to just the ``height`` and ``weight`` columns.

You can also disable sorting entirely by setting ``"sortable_columns": []``

You can use ``sortable_columns`` to enable specific sort orders for a view called ``name_of_view`` in the database ``my_database`` like so:

.. [[[cog
    config_example(cog, textwrap.dedent(
      """
        databases:
          my_database:
            tables:
              name_of_view:
                sortable_columns:
                - clicks
                - impressions
      """).strip()
    )
.. ]]]

.. tab:: datasette.yaml

    .. code-block:: yaml

        databases:
          my_database:
            tables:
              name_of_view:
                sortable_columns:
                - clicks
                - impressions

.. tab:: datasette.json

    .. code-block:: json

        {
          "databases": {
            "my_database": {
              "tables": {
                "name_of_view": {
                  "sortable_columns": [
                    "clicks",
                    "impressions"
                  ]
                }
              }
            }
          }
        }
.. [[[end]]]

.. _table_configuration_label_column:

``label_column``
^^^^^^^^^^^^^^^^

A table's label column holds the text that names each of its rows. Datasette uses it to show the rows of that table wherever they appear:

- Foreign keys that point at the table are shown as links labelled with the other row's label, on table and row pages, in :ref:`?_labels=on <expand_foreign_keys>` JSON and CSV, and in facets.
- Rows are named by their label in row action buttons, on the row page and in messages such as "Updated row 1 (Ada)".
- :ref:`Autocomplete <TableAutocompleteView>` searches the label column as well as the primary key, and returns each row's label.
- Pills for :ref:`related rows <many_to_many_row_page>` and :ref:`many-to-many relationships <many_to_many>` show the label, and a new related row can be created from just a label.

By default, Datasette detects a label column using the following rules, in order:

1. If there is a column called ``name`` or ``title`` (case-insensitive), use that.
2. If there is exactly one unique text column, other than the primary key, use that.
3. If the table has only two columns - a primary key and one other - use the non-primary-key column. For a table without a primary key, a column called ``id`` or ``pk`` counts as one.
4. If the table has a single column text primary key, use that.

If none of these apply, the table has no label column and its rows are shown using their primary key.

You can override this automatic detection by specifying which column should be used as the label with the ``label_column`` property. A ``label_column`` that does not name a column of the table is ignored, with a warning in the server log, and the label column is detected instead:

.. [[[cog
    config_example(cog, textwrap.dedent(
      """
        databases:
          mydatabase:
            tables:
              example_table:
                label_column: title
      """).strip()
    )
.. ]]]

.. tab:: datasette.yaml

    .. code-block:: yaml

        databases:
          mydatabase:
            tables:
              example_table:
                label_column: title

.. tab:: datasette.json

    .. code-block:: json

        {
          "databases": {
            "mydatabase": {
              "tables": {
                "example_table": {
                  "label_column": "title"
                }
              }
            }
          }
        }
.. [[[end]]]

.. _table_configuration_label_template:

Label templates
"""""""""""""""

A label can combine several columns. Set ``label_column`` to a template, where ``{column}`` is replaced by the value of that column. For a Django ``django_content_type`` table, with ``app_label`` and ``model`` columns:

.. [[[cog
    config_example(cog, textwrap.dedent(
      """
        databases:
          mydatabase:
            tables:
              django_content_type:
                label_column: "{app_label}: {model}"
      """).strip()
    )
.. ]]]

.. tab:: datasette.yaml

    .. code-block:: yaml

        databases:
          mydatabase:
            tables:
              django_content_type:
                label_column: "{app_label}: {model}"

.. tab:: datasette.json

    .. code-block:: json

        {
          "databases": {
            "mydatabase": {
              "tables": {
                "django_content_type": {
                  "label_column": "{app_label}: {model}"
                }
              }
            }
          }
        }
.. [[[end]]]

A row with ``auth`` and ``user`` in those columns is then labelled ``auth: user``. Replacing columns is all a template can do. Use ``{{`` and ``}}`` for a literal ``{`` or ``}``. A ``null`` value is replaced by an empty string, and a row whose columns in the template are all ``null`` or empty has no label, so its primary key is shown instead.

A label template cannot be used to create a new related row from just a label in the :ref:`many-to-many <many_to_many>` editor, since that needs a single column for the label. The editor's filter for linked rows searches their primary key instead of their label.

.. _table_configuration_label_column_saved:

Setting the label column in Datasette
"""""""""""""""""""""""""""""""""""""

An actor with the :ref:`actions_set_label_column` permission can set a table's label column, or a label template, using the "Set label column" item in the table actions menu. The same can be done with the :ref:`set label column API <TableSetLabelColumnView>`.

A label set this way takes priority over the ``label_column`` configuration. It is stored in Datasette's internal database, so it lasts across restarts only if Datasette is started with ``--internal`` pointing at a file, see :ref:`internals_internal`. Choosing "Default" in the dialog removes it, and the table uses its configured or detected label column again.

.. _table_configuration_hidden:

``hidden``
^^^^^^^^^^

You can hide tables from the database listing view (in the same way that FTS and SpatiaLite tables are automatically hidden) using ``"hidden": true``:

.. [[[cog
    config_example(cog, textwrap.dedent(
      """
        databases:
          mydatabase:
            tables:
              example_table:
                hidden: true
      """).strip()
    )
.. ]]]

.. tab:: datasette.yaml

    .. code-block:: yaml

        databases:
          mydatabase:
            tables:
              example_table:
                hidden: true

.. tab:: datasette.json

    .. code-block:: json

        {
          "databases": {
            "mydatabase": {
              "tables": {
                "example_table": {
                  "hidden": true
                }
              }
            }
          }
        }
.. [[[end]]]

.. _table_configuration_facets:

``facets`` / ``facet_size``
^^^^^^^^^^^^^^^^^^^^^^^^^^^

You can turn on facets by default for specific tables. ``facet_size`` controls how many unique values are shown for each facet on that table (the default is controlled by the :ref:`setting_default_facet_size` setting). See :ref:`facets_metadata` for full details.

.. [[[cog
    config_example(cog, textwrap.dedent(
      """
        databases:
          sf-trees:
            tables:
              Street_Tree_List:
                facets:
                - qLegalStatus
                facet_size: 10
      """).strip()
    )
.. ]]]

.. tab:: datasette.yaml

    .. code-block:: yaml

        databases:
          sf-trees:
            tables:
              Street_Tree_List:
                facets:
                - qLegalStatus
                facet_size: 10

.. tab:: datasette.json

    .. code-block:: json

        {
          "databases": {
            "sf-trees": {
              "tables": {
                "Street_Tree_List": {
                  "facets": [
                    "qLegalStatus"
                  ],
                  "facet_size": 10
                }
              }
            }
          }
        }
.. [[[end]]]

You can also specify :ref:`array <facet_by_json_array>`, :ref:`date <facet_by_date>` or :ref:`many-to-many <facet_by_m2m>` facets using JSON objects with a single key of ``array``, ``date`` or ``m2m``:

.. code-block:: yaml

    facets:
    - array: tags
    - date: created
    - m2m: movie_tags

.. _table_configuration_m2m:

``m2m``
^^^^^^^

Datasette automatically shows :ref:`many-to-many relationships <many_to_many>` on the table and row pages for any junction tables it detects, as described in :ref:`many_to_many_detection`, up to 10 of them for each table: see :ref:`at most 10 relationships for each table <many_to_many_detection_limit>`. The ``m2m`` key controls which relationships are shown for a table.

Set it to ``false`` to show no relationships for that table:

.. [[[cog
    config_example(cog, textwrap.dedent(
      """
        databases:
          mydatabase:
            tables:
              people:
                m2m: false
      """).strip()
    )
.. ]]]

.. tab:: datasette.yaml

    .. code-block:: yaml

        databases:
          mydatabase:
            tables:
              people:
                m2m: false

.. tab:: datasette.json

    .. code-block:: json

        {
          "databases": {
            "mydatabase": {
              "tables": {
                "people": {
                  "m2m": false
                }
              }
            }
          }
        }
.. [[[end]]]

Or set it to a list to show exactly those relationships, in that order, however many there are: this is the way to show more than 10, or to choose which ones a table with more than 10 shows. Each item is either a :ref:`relationship name <many_to_many_names>` or an object with a ``name`` key and an optional ``label`` key. The label is shown in place of the name of the related table, in the column heading on the table page and the section heading on the row page:

.. [[[cog
    config_example(cog, textwrap.dedent(
      """
        databases:
          mydatabase:
            tables:
              movies:
                m2m:
                - movie_actors
                - name: reviews.user_id
                  label: Reviewers
      """).strip()
    )
.. ]]]

.. tab:: datasette.yaml

    .. code-block:: yaml

        databases:
          mydatabase:
            tables:
              movies:
                m2m:
                - movie_actors
                - name: reviews.user_id
                  label: Reviewers

.. tab:: datasette.json

    .. code-block:: json

        {
          "databases": {
            "mydatabase": {
              "tables": {
                "movies": {
                  "m2m": [
                    "movie_actors",
                    {
                      "name": "reviews.user_id",
                      "label": "Reviewers"
                    }
                  ]
                }
              }
            }
          }
        }
.. [[[end]]]

A list can include relationships through tables that are not detected as junction tables, such as a table with three foreign keys: use ``junction.column`` to name the foreign key column that points at the related table.

Mistakes in this configuration are logged as warnings, once for each mistake, and are otherwise ignored: an ``m2m`` value that is neither ``false`` nor a list (relationships are then detected as if there were no ``m2m`` key), a list item that is not a name or an object with a ``name``, and a name whose junction table does not exist or that is not a relationship of the table. The same goes for a configured ``m2m`` :ref:`facet <facet_by_m2m>` that names no relationship of the table. A relationship whose junction table the actor cannot view is left out for that actor, without a warning.

Listing a relationship through a :ref:`repeatable junction table <many_to_many_repeatable>`, such as ``reviews``, also lets its links be added and removed from the rows they link, and shows it whether or not its foreign key is indexed.

An object item can also have a ``pill_columns`` key: a list of up to three of the junction table's :ref:`extra columns <many_to_many_extra_columns>` to show in each related row's pill, or ``false`` to show none. See :ref:`many_to_many_pill_columns` for an example.

.. _table_configuration_fts:

``fts_table`` / ``fts_pk`` / ``searchmode``
^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^

These configure :ref:`full-text search <full_text_search>` for a table or view. See :ref:`full_text_search_table_or_view` for full details.

``fts_table`` specifies which FTS table to use for search. ``fts_pk`` sets the primary key column if it is something other than ``rowid``. ``searchmode`` can be set to ``"raw"`` to enable `SQLite advanced search operators <https://www.sqlite.org/fts5.html#full_text_query_syntax>`__.

.. [[[cog
    config_example(cog, textwrap.dedent(
      """
        databases:
          russian-ads:
            tables:
              display_ads:
                fts_table: ads_fts
                fts_pk: id
                searchmode: raw
      """).strip()
    )
.. ]]]

.. tab:: datasette.yaml

    .. code-block:: yaml

        databases:
          russian-ads:
            tables:
              display_ads:
                fts_table: ads_fts
                fts_pk: id
                searchmode: raw

.. tab:: datasette.json

    .. code-block:: json

        {
          "databases": {
            "russian-ads": {
              "tables": {
                "display_ads": {
                  "fts_table": "ads_fts",
                  "fts_pk": "id",
                  "searchmode": "raw"
                }
              }
            }
          }
        }
.. [[[end]]]

.. _table_configuration_column_types:

``column_types``
^^^^^^^^^^^^^^^^

You can assign semantic column types to columns, which affect how values are rendered, validated, transformed, and edited. Built-in column types include ``url``, ``email``, ``json``, and ``textarea``. Plugins can register additional column types using the :ref:`register_column_types <plugin_register_column_types>` plugin hook.

Column types can optionally declare which SQLite column types they apply to using ``sqlite_types``. Datasette will reject incompatible assignments. The built-in ``url``, ``email``, ``json``, and ``textarea`` column types are all restricted to ``TEXT`` columns.

The simplest form maps column names to type name strings:

.. [[[cog
    config_example(cog, textwrap.dedent(
      """
        databases:
          mydatabase:
            tables:
              example_table:
                column_types:
                  website: url
                  contact: email
                  extra_data: json
                  notes: textarea
      """).strip()
    )
.. ]]]

.. tab:: datasette.yaml

    .. code-block:: yaml

        databases:
          mydatabase:
            tables:
              example_table:
                column_types:
                  website: url
                  contact: email
                  extra_data: json
                  notes: textarea

.. tab:: datasette.json

    .. code-block:: json

        {
          "databases": {
            "mydatabase": {
              "tables": {
                "example_table": {
                  "column_types": {
                    "website": "url",
                    "contact": "email",
                    "extra_data": "json",
                    "notes": "textarea"
                  }
                }
              }
            }
          }
        }
.. [[[end]]]

For column types that accept additional configuration, use an object with ``type`` and ``config`` keys:

.. [[[cog
    config_example(cog, textwrap.dedent(
      """
        databases:
          mydatabase:
            tables:
              example_table:
                column_types:
                  website:
                    type: url
                    config:
                      prefix: "https://"
      """).strip()
    )
.. ]]]

.. tab:: datasette.yaml

    .. code-block:: yaml

        databases:
          mydatabase:
            tables:
              example_table:
                column_types:
                  website:
                    type: url
                    config:
                      prefix: "https://"

.. tab:: datasette.json

    .. code-block:: json

        {
          "databases": {
            "mydatabase": {
              "tables": {
                "example_table": {
                  "column_types": {
                    "website": {
                      "type": "url",
                      "config": {
                        "prefix": "https://"
                      }
                    }
                  }
                }
              }
            }
          }
        }
.. [[[end]]]
