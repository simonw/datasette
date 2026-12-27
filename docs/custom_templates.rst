.. _customization:

Custom pages and templates
==========================

Datasette provides a number of ways of customizing the way data is displayed.

CSS classes on the <body>
~~~~~~~~~~~~~~~~~~~~~~~~~

Every default template includes CSS classes in the body designed to support
custom styling.

The index template (the top level page at ``/``) gets this:

.. code-block:: html

    <body class="index">

The database template (``/dbname``) gets this:

.. code-block:: html

    <body class="db db-dbname">

The custom SQL template (``/dbname?sql=...``) gets this:

.. code-block:: html

    <body class="query db-dbname">

A stored query template (``/dbname/queryname``) gets this:

.. code-block:: html

    <body class="query db-dbname query-queryname">

The table template (``/dbname/tablename``) gets:

.. code-block:: html

    <body class="table db-dbname table-tablename">

The row template (``/dbname/tablename/rowid``) gets:

.. code-block:: html

    <body class="row db-dbname table-tablename">

The ``db-x`` and ``table-x`` classes use the database or table names themselves if
they are valid CSS identifiers. If they aren't, we strip any invalid
characters out and append a 6 character md5 digest of the original name, in
order to ensure that multiple tables which resolve to the same stripped
character version still have different CSS classes.

Some examples::

    "simple" => "simple"
    "MixedCase" => "MixedCase"
    "-no-leading-hyphens" => "no-leading-hyphens-65bea6"
    "_no-leading-underscores" => "no-leading-underscores-b921bc"
    "no spaces" => "no-spaces-7088d7"
    "-" => "336d5e"
    "no $ characters" => "no--characters-59e024"

``<td>`` and ``<th>`` elements also get custom CSS classes reflecting the
database column they are representing, for example:

.. code-block:: html

    <table>
        <thead>
            <tr>
                <th class="col-id" scope="col">id</th>
                <th class="col-name" scope="col">name</th>
            </tr>
        </thead>
        <tbody>
            <tr>
                <td class="col-id"><a href="...">1</a></td>
                <td class="col-name">SMITH</td>
            </tr>
        </tbody>
    </table>

.. _customization_css:

Writing custom CSS
~~~~~~~~~~~~~~~~~~

Custom templates need to take Datasette's default CSS into account. The pattern portfolio at ``/-/patterns`` (`example here <https://latest.datasette.io/-/patterns>`__) is a useful reference for understanding the available CSS classes.

The ``core`` class is particularly useful - you can apply this directly to a ``<input>`` or ``<button>`` element to get Datasette's default form styles, or you can apply it to a containing element (such as ``<form>``) to apply those styles to all of the form elements within it.

.. _customization_static_files:

Linking to static assets
~~~~~~~~~~~~~~~~~~~~~~~~

Use the ``static()`` template function to create cache-busting URLs to static
assets from your custom templates. It returns a URL with a ``?_hash=`` parameter
based on the file contents and takes the ``base_url`` setting into account.

When the hash in the URL matches the current file contents, Datasette will serve
the static asset with a far-future immutable ``Cache-Control`` header.

Datasette caches the hash of each file and calculates it again when the file's
modification time, size or inode changes, so edits to static files update their
URLs without restarting Datasette.

For Datasette's bundled static assets, pass the path to the asset:

.. code-block:: html+jinja

    <link rel="stylesheet" href="{{ static('app.css') }}">

For plugin static assets, pass the plugin name using ``plugin=`` and a path
relative to the plugin's ``static/`` directory:

.. code-block:: html+jinja

    <script src="{{ static('plugin.js', plugin='datasette_plugin_name') }}" defer></script>

For files served from a directory mounted using ``--static assets:static-files/``,
pass the mount point name using ``mount=`` and a path relative to that mounted
directory:

.. code-block:: html+jinja

    <link rel="stylesheet" href="{{ static('styles.css', mount='assets') }}">
    <script src="{{ static('app.js', mount='assets') }}" defer></script>

You can also use ``urls.path()`` if you want to link to a mounted file without
adding a content hash:

.. code-block:: html+jinja

    <link rel="stylesheet" href="{{ urls.path('/assets/styles.css') }}">

Serving files from a directory
~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~

Datasette can serve static files from a directory for you, using the ``--static``
option. Consider the following directory structure::

    metadata.json
    static-files/styles.css
    static-files/app.js

You can start Datasette using ``--static assets:static-files/`` to serve those
files from the ``/assets/`` mount point::

    datasette --config datasette.yaml --static assets:static-files/ --memory

The following URLs will now serve the content from those CSS and JS files::

    http://localhost:8001/assets/styles.css
    http://localhost:8001/assets/app.js

You can reference those files from ``datasette.yaml`` like this, see :ref:`custom CSS and JavaScript <configuration_reference_css_js>` for more details:

.. [[[cog
    from metadata_doc import config_example
    config_example(cog, """
        extra_css_urls:
        - /assets/styles.css
        extra_js_urls:
        - /assets/app.js
    """)
.. ]]]

.. tab:: datasette.yaml

    .. code-block:: yaml


            extra_css_urls:
            - /assets/styles.css
            extra_js_urls:
            - /assets/app.js


.. tab:: datasette.json

    .. code-block:: json

        {
          "extra_css_urls": [
            "/assets/styles.css"
          ],
          "extra_js_urls": [
            "/assets/app.js"
          ]
        }
.. [[[end]]]

Publishing static assets
~~~~~~~~~~~~~~~~~~~~~~~~

The :ref:`cli_publish` command can be used to publish your static assets,
using the same syntax as above::

    datasette publish cloudrun mydb.db --static assets:static-files/

This will upload the contents of the ``static-files/`` directory as part of the
deployment, and configure Datasette to correctly serve the assets from ``/assets/``.

.. _customization_custom_templates:

Custom templates
----------------

By default, Datasette uses default templates that ship with the package.

You can over-ride these templates by specifying a custom ``--template-dir`` like
this::

    datasette mydb.db --template-dir=mytemplates/

Datasette will now first look for templates in that directory, and fall back on
the defaults if no matches are found.

The variables made available to each template are documented on the
:ref:`template_context` page. Variables documented there are a stable API:
custom templates that use them will keep working in future Datasette
releases, up until the next major version.

It is also possible to over-ride templates on a per-database, per-row or per-
table basis.

The lookup rules Datasette uses are as follows::

    Index page (/):
        index.html

    Summary line and search results on the index page, also returned by
    /?_fragment=results:
        _homepage_summary.html
        _homepage_results.html

    Database page (/mydatabase):
        database-mydatabase.html
        database.html

    Custom query page (/mydatabase?sql=...):
        query-mydatabase.html
        query.html

    Stored query page (/mydatabase/query-name):
        query-mydatabase-query-name.html
        query-mydatabase.html
        query.html

    Table page (/mydatabase/mytable):
        table-mydatabase-mytable.html
        table.html

    Row page (/mydatabase/mytable/id):
        row-mydatabase-mytable.html
        row.html

    Table of rows and columns include on table page:
        _table-table-mydatabase-mytable.html
        _table-mydatabase-mytable.html
        _table.html

    List of fields include on row page:
        _table-row-mydatabase-mytable.html
        _table-mydatabase-mytable.html
        _row_fields.html

If a table name has spaces or other unexpected characters in it, the template
filename will follow the same rules as our custom ``<body>`` CSS classes - for
example, a table called "Food Trucks" will attempt to load the following
templates::

    table-mydatabase-Food-Trucks-399138.html
    table.html

You can find out which templates were considered for a specific page by viewing
source on that page and looking for an HTML comment at the bottom. The comment
will look something like this::

    <!-- Templates considered: *query-mydb-tz.html, query-mydb.html, query.html -->

This example is from the stored query page for a query called "tz" in the
database called "mydb". The asterisk shows which template was selected - so in
this case, Datasette found a template file called ``query-mydb-tz.html`` and
used that - but if that template had not been found, it would have tried for
``query-mydb.html`` or the default ``query.html``.

It is possible to extend the default templates using Jinja template
inheritance. If you want to customize EVERY row template with some additional
content you can do so by creating a ``row.html`` template like this:

.. code-block:: jinja

    {% extends "default:row.html" %}

    {% block content %}
    <h1>EXTRA HTML AT THE TOP OF THE CONTENT BLOCK</h1>
    <p>This line renders the original block:</p>
    {{ super() }}
    {% endblock %}

Note the ``default:row.html`` template name, which ensures Jinja will inherit
from the default template.

The default ``base.html`` template provides a ``crumbs`` block inside its navigation block. Override ``crumbs`` to customize the breadcrumbs without replacing the rest of the navigation. The imported ``crumbs.nav()`` macro renders Datasette's permission-aware breadcrumbs:

.. code-block:: jinja

    {% block crumbs %}
    {{ crumbs.nav(request=request, database=database, table=table) }}
    {% endblock %}

The ``_table.html`` template is included by the table page, and is passed a
list of rows. The default ``_table.html`` template renders them as an
HTML table and `can be seen here <https://github.com/simonw/datasette/blob/main/datasette/templates/_table.html>`_.

The row page instead includes ``_row_fields.html``, which renders the single
row as a list with one field per line, each with a button to copy its value.
A ``_table-mydatabase-mytable.html`` template still applies to both pages, so
it overrides the row page's field list as well as the table page's table.

You can provide a custom template that applies to all of your databases and
tables, or you can provide custom templates for specific tables using the
template naming scheme described above.

If you want to present your data in a format other than an HTML table, you
can do so by looping through ``display_rows`` in your own ``_table.html``
template. You can use ``{{ row["column_name"] }}`` to output the raw value
of a specific column.

If you want to output the rendered HTML version of a column, including any
links to foreign keys, you can use ``{{ row.display("column_name") }}``.

Here is an example of a custom ``_table.html`` template:

.. code-block:: jinja

    {% for row in display_rows %}
        <div data-row="{{ row.row_path }}">
            <h2>{{ row["title"] }}</h2>
            <p>{{ row["description"] }}<lp>
            <p>Category: {{ row.display("category_id") }}</p>
        </div>
    {% endfor %}

Every column of the default table is in ``table_columns``, in the order it shows them: the table's own columns, its :ref:`many-to-many relationships <many_to_many>` and the tables with a foreign key that points at it, mixed in the order ``?_col=`` gives. Each has a ``kind`` - ``"col"``, ``"m2m"`` or ``"ref"`` - its ``?_col=`` ``value``, a ``label`` and ``via``, such as ``people`` and ``via movie_actors``, and its ``header``: the display column, or the relationship, with keys such as ``name``, ``junction``, ``junction_url`` (the junction table's page, which the default heading links to from "via junction") and ``table``. Each row in ``display_rows`` has a matching ``row.table_cells`` list, in the same order, of ``kind`` and ``cell``. A relationship's cell has the rendered pills for the related rows as ``value`` and the number of related rows as ``total``. The default template gives every relationship header and cell the class ``relationship-col``, many-to-many ones the classes ``m2m-col`` and ``m2m-col-NAME`` and a ``data-m2m="NAME"`` attribute, and those for tables that point here the class ``incoming-col`` and a ``data-incoming="TABLE.COLUMN"`` attribute. Ordinary columns use ``col-NAME``, so a real column called ``m2m`` is never mistaken for one:

.. code-block:: jinja

    {% for row in display_rows %}
        <div data-row="{{ row.row_path }}">
            <h2>{{ row["title"] }}</h2>
            {% for table_cell in row.table_cells %}
                {% if table_cell.kind != "col" %}
                    <p>{{ table_columns[loop.index0].label }}: {{ table_cell.cell.value }}</p>
                {% endif %}
            {% endfor %}
        </div>
    {% endfor %}

On the row page, the many-to-many relationships and the tables that point at the row are the ``sections`` of ``related_rows`` - see :ref:`template_context`.

The stable hooks for styling or scripting this markup are the ``relationship-col``, ``m2m-col`` and ``m2m-col-NAME`` classes, the ``data-m2m="NAME"`` attribute and the ``junction_url`` of each relationship. The rest of the markup and CSS for relationships is internal and may change in any release: the pill elements and their classes, the ``--m2m-*`` CSS custom properties, the functions on ``window.datasetteEditTools`` and the attributes and properties that relationship editing adds to ``<datasette-autocomplete>``.

If your custom table template should support Datasette's row editing UI, include
``data-row="{{ row.row_path }}"`` on the outer element that represents each row.
This does not need to be a ``<tr>``: it can be a ``<div>``, ``<li>`` or any other
element that wraps the HTML for that row. Datasette uses this attribute to find
the element to remove after a delete, or replace after an edit. Any edit or
delete controls should be rendered inside that same element.

The ``_action_menu.html`` template renders the action menus used by database,
table, query and row pages. Plugin-provided actions can be link dictionaries
with ``href`` and ``label`` keys, or button dictionaries using ``{"type":
"button", "label": "...", "attrs": {...}}`` for JavaScript-backed interactions.
Both shapes can include an optional ``description`` key. Custom
``_action_menu.html`` templates should preserve support for both link and button
action items.

.. _customization_json_template_functions:

JSON template functions
~~~~~~~~~~~~~~~~~~~~~~~

Templates have access to ``json_loads()`` and ``json_dumps()`` global functions,
which are aliases for Python's ``json.loads()`` and ``json.dumps()``.

Use ``json_loads()`` to parse JSON strings stored in database columns so you can
iterate over lists or access dictionary keys in a template (check that nullable
columns are not ``None`` first, since ``json.loads(None)`` raises ``TypeError``):

.. code-block:: jinja

    {% if row["tags"] %}
        {% for tag in json_loads(row["tags"]) %}
            <span class="tag">{{ tag }}</span>
        {% endfor %}
    {% endif %}

Use ``json_dumps()`` to serialize data structures to JSON strings, passing any
standard ``json.dumps()`` keyword arguments such as ``indent`` or ``sort_keys``:

.. code-block:: jinja

    <pre>{{ json_dumps(data, indent=2, sort_keys=True) }}</pre>

When embedding JSON inside a ``<script>`` tag, prefer Jinja2's built-in
``|tojson`` filter, which escapes HTML-sensitive characters such as ``<`` and
``>`` for safe inclusion in scripts.

.. _custom_pages:

Custom pages
------------

You can add templated pages to your Datasette instance by creating HTML files in a ``pages`` directory within your ``templates`` directory.

For example, to add a custom page that is served at ``http://localhost/about`` you would create a file in ``templates/pages/about.html``, then start Datasette like this::

    datasette mydb.db --template-dir=templates/

You can nest directories within pages to create a nested structure. To create a ``http://localhost:8001/about/map`` page you would create ``templates/pages/about/map.html``.

.. _custom_pages_parameters:

Path parameters for pages
~~~~~~~~~~~~~~~~~~~~~~~~~

You can define custom pages that match multiple paths by creating files with ``{variable}`` definitions in their filenames.

For example, to capture any request to a URL matching ``/about/*``, you would create a template in the following location::

    templates/pages/about/{slug}.html

A hit to ``/about/news`` would render that template and pass in a variable called ``slug`` with a value of ``"news"``.

If you use this mechanism don't forget to return a 404 if the referenced content could not be found. You can do this using ``{{ raise_404() }}`` described below.

Templates defined using custom page routes work particularly well with the ``sql()`` template function from `datasette-template-sql <https://github.com/simonw/datasette-template-sql>`__ or the ``graphql()`` template function from `datasette-graphql <https://github.com/simonw/datasette-graphql#the-graphql-template-function>`__.

.. _custom_pages_headers:

Custom headers and status codes
~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~

Custom pages default to being served with a content-type of ``text/html; charset=utf-8`` and a ``200`` status code. You can change these by calling a custom function from within your template.

For example, to serve a custom page with a ``418 I'm a teapot`` HTTP status code, create a file in ``pages/teapot.html`` containing the following:

.. code-block:: jinja

    {{ custom_status(418) }}
    <html>
    <head><title>Teapot</title></head>
    <body>
    I'm a teapot
    </body>
    </html>

To serve a custom HTTP header, add a ``custom_header(name, value)`` function call. For example:

.. code-block:: jinja

    {{ custom_status(418) }}
    {{ custom_header("x-teapot", "I am") }}
    <html>
    <head><title>Teapot</title></head>
    <body>
    I'm a teapot
    </body>
    </html>

You can verify this is working using ``curl`` like this::

    curl -I 'http://127.0.0.1:8001/teapot'
    HTTP/1.1 418
    date: Sun, 26 Apr 2020 18:38:30 GMT
    server: uvicorn
    x-teapot: I am
    content-type: text/html; charset=utf-8

.. _custom_pages_404:

Returning 404s
~~~~~~~~~~~~~~

To indicate that content could not be found and display the default 404 page you can use the ``raise_404(message)`` function:

.. code-block:: jinja

    {% if not rows %}
        {{ raise_404("Content not found") }}
    {% endif %}

If you call ``raise_404()`` the other content in your template will be ignored.

.. _custom_pages_redirects:

Custom redirects
~~~~~~~~~~~~~~~~

You can use the ``custom_redirect(location)`` function to redirect users to another page, for example in a file called ``pages/datasette.html``:

.. code-block:: jinja

    {{ custom_redirect("https://github.com/simonw/datasette") }}

Now requests to ``http://localhost:8001/datasette`` will result in a redirect.

These redirects are served with a ``302 Found`` status code by default. You can send a ``301 Moved Permanently`` code by passing ``301`` as the second argument to the function:

.. code-block:: jinja

    {{ custom_redirect("https://github.com/simonw/datasette", 301) }}

.. _custom_pages_errors:

Custom error pages
------------------

Datasette returns an error page if an unexpected error occurs, access is forbidden or content cannot be found.

You can customize the response returned for these errors by providing a custom error page template.

Content not found errors use a ``404.html`` template. Access denied errors use ``403.html``. Invalid input errors use ``400.html``. Unexpected errors of other kinds use ``500.html``.

If a template for the specific error code is not found a template called ``error.html`` will be used instead. If you do not provide that template Datasette's `default error.html template <https://github.com/simonw/datasette/blob/main/datasette/templates/error.html>`__ will be used.

The error template will be passed the following context:

``status`` - integer
    The integer HTTP status code, e.g. 404, 500, 403, 400.

``error`` - string
    Details of the specific error, usually a full sentence.

``title`` - string or None
    A title for the page representing the class of error. This is often ``None`` for errors that do not provide a title separate from their ``error`` message.
