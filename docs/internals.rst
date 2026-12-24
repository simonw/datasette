.. _internals:

=======================
 Internals for plugins
=======================

Many :ref:`plugin_hooks` are passed objects that provide access to internal Datasette functionality. The interface to these objects should not be considered stable with the exception of methods that are documented here.

.. _internals_request:

Request object
==============

The request object is passed to various plugin hooks. It represents an incoming HTTP request. It has the following properties:

``.scope`` - dictionary
    The ASGI scope that was used to construct this request, described in the `ASGI HTTP connection scope <https://asgi.readthedocs.io/en/latest/specs/www.html#connection-scope>`__ specification.

``.method`` - string
    The HTTP method for this request, usually ``GET`` or ``POST``.

``.url`` - string
    The full URL for this request, e.g. ``https://latest.datasette.io/fixtures``.

``.scheme`` - string
    The request scheme - usually ``https`` or ``http``.

``.headers`` - dictionary (str -> str)
    A dictionary of incoming HTTP request headers. Header lookups using ``request.headers["Content-Type"]``, ``request.headers.get("Content-Type")`` and ``"Content-Type" in request.headers`` are case-insensitive. Header names are lowercase when iterating over the dictionary.

``.cookies`` - dictionary (str -> str)
    A dictionary of incoming cookies

``.host`` - string
    The host header from the incoming request, e.g. ``latest.datasette.io`` or ``localhost``.

``.path`` - string
    The path of the request excluding the query string, e.g. ``/fixtures``.

``.full_path`` - string
    The path of the request including the query string if one is present, e.g. ``/fixtures?sql=select+sqlite_version()``.

``.query_string`` - string
    The query string component of the request, without the ``?`` - e.g. ``name__contains=sam&age__gt=10``.

``.args`` - MultiParams
    An object representing the parsed query string parameters, see below.

``.url_vars`` - dictionary (str -> str)
    Variables extracted from the URL path, if that path was defined using a regular expression. See :ref:`plugin_register_routes`.

``.actor`` - dictionary (str -> Any) or None
    The currently authenticated actor (see :ref:`actors <authentication_actor>`), or ``None`` if the request is unauthenticated.

``.max_post_body_bytes`` - integer
    The maximum number of bytes ``await request.post_body()`` will read into memory, or ``0`` for no limit. Set from the :ref:`setting_max_post_body_bytes` setting (default 10MB) for requests created by Datasette. Can be passed to the ``Request`` constructor as a keyword argument.

The object also has the following awaitable methods:

``await request.form(files=False, ...)`` - FormData
    Parses form data from the request body. Supports both ``application/x-www-form-urlencoded`` and ``multipart/form-data`` content types.

    Returns a :ref:`internals_formdata` object with dict-like access to form fields and uploaded files.

    Requirements and errors:

    - A ``Content-Type`` header is required. Missing or unsupported content types raise ``BadRequest``.
    - For ``multipart/form-data``, the ``boundary=...`` parameter is required.

    Parameters:

    - ``files`` (bool, default ``False``): If ``True``, uploaded files are stored and accessible. If ``False`` (default), file content is discarded but form fields are still available.
    - ``max_file_size`` (int, default 50MB): Maximum size per uploaded file in bytes.
    - ``max_request_size`` (int, default 100MB): Maximum total request body size in bytes.
    - ``max_fields`` (int, default 1000): Maximum number of form fields.
    - ``max_files`` (int, default 100): Maximum number of uploaded files.
    - ``max_parts`` (int, default ``max_fields + max_files``): Maximum number of multipart parts in total.
    - ``max_field_size`` (int, default 100KB): Maximum size of a text field value in bytes.
    - ``max_memory_file_size`` (int, default 1MB): File size threshold before uploads spill to disk.
    - ``max_part_header_bytes`` (int, default 16KB): Maximum total bytes allowed in part headers.
    - ``max_part_header_lines`` (int, default 100): Maximum header lines per part.
    - ``min_free_disk_bytes`` (int, default 50MB): Minimum free bytes required in the temp directory before accepting file uploads.

    Example usage:

    .. code-block:: python

        # Parse form fields only (files are discarded)
        form = await request.form()
        username = form["username"]
        tags = form.getlist("tags")  # For multiple values

        # Parse form fields AND files
        form = await request.form(files=True)
        uploaded = form["avatar"]
        content = await uploaded.read()
        print(
            uploaded.filename, uploaded.content_type, uploaded.size
        )

    Cleanup note:

    When using ``files=True``, call ``await form.aclose()`` once you are done with the uploads
    to ensure spooled temporary files are closed promptly. You can also use
    ``async with form: ...`` for automatic cleanup.

    Don't forget to read about :ref:`internals_csrf`!

``await request.post_vars()`` - dictionary
    Returns a dictionary of form variables that were submitted in the request body via ``POST`` using ``application/x-www-form-urlencoded`` encoding. For multipart forms or file uploads, use ``request.form()`` instead.

``await request.json()`` - Any
    Returns the parsed JSON body of a request submitted by ``POST``.

``await request.post_body(max_bytes=None)`` - bytes
    Returns the un-parsed body of a request submitted by ``POST`` - useful for things like incoming JSON data.

    The body is read fully into memory, capped at ``request.max_post_body_bytes`` - which Datasette sets from the :ref:`setting_max_post_body_bytes` setting (default 10MB). Bodies that exceed the limit raise a ``datasette.PayloadTooLarge`` exception, which Datasette turns into an HTTP 413 error response. Pass ``max_bytes=`` to override the limit for a specific call, or ``max_bytes=0`` to disable it. ``request.post_vars()`` and ``request.json()`` read the body through this method, so the same limit applies to them.

And a class method that can be used to create fake request objects for use in tests:

``fake(path_with_query_string, *, method="GET", scheme="http", url_vars=None)``
    Returns a ``Request`` instance for the specified path and method. For example:

    .. code-block:: python

        from datasette import Request
        from pprint import pprint

        request = Request.fake(
            "/fixtures/facetable/",
            url_vars={"database": "fixtures", "table": "facetable"},
        )
        pprint(request.scope)

    This outputs::

        {'http_version': '1.1',
         'method': 'GET',
         'path': '/fixtures/facetable/',
         'query_string': b'',
         'raw_path': b'/fixtures/facetable/',
         'scheme': 'http',
         'type': 'http',
         'url_route': {'kwargs': {'database': 'fixtures', 'table': 'facetable'}}}

.. _internals_multiparams:

The MultiParams class
---------------------

``request.args`` is a ``MultiParams`` object - a dictionary-like object which provides access to query string parameters that may have multiple values. The class can be imported using ``from datasette.utils import MultiParams``.

Consider the query string ``?foo=1&foo=2&bar=3`` - with two values for ``foo`` and one value for ``bar``.

``request.args[key]`` - string
    Returns the first value for that key, or raises a ``KeyError`` if the key is missing. For the above example ``request.args["foo"]`` would return ``"1"``.

``request.args.get(key)`` - string or None
    Returns the first value for that key, or ``None`` if the key is missing. Pass a second argument to specify a different default, e.g. ``q = request.args.get("q", "")``.

``request.args.getlist(key)`` - list of strings
    Returns the list of strings for that key. ``request.args.getlist("foo")`` would return ``["1", "2"]`` in the above example. ``request.args.getlist("bar")`` would return ``["3"]``. If the key is missing an empty list will be returned.

``request.args.keys()`` - list of strings
    Returns the list of available keys - for the example this would be ``["foo", "bar"]``.

``key in request.args`` - True or False
    You can use ``if key in request.args`` to check if a key is present.

``for key in request.args`` - iterator
    This lets you loop through every available key.

``len(request.args)`` - integer
    Returns the number of keys.

.. _internals_formdata:

The FormData class
------------------

``await request.form()`` returns a ``FormData`` object - a dictionary-like object which provides access to form fields and uploaded files. It has a similar interface to ``MultiParams``.

``form[key]`` - string or UploadedFile
    Returns the first value for that key, or raises a ``KeyError`` if the key is missing.

``form.get(key)`` - string, UploadedFile, or None
    Returns the first value for that key, or ``None`` if the key is missing. Pass a second argument to specify a different default.

``form.getlist(key)`` - list
    Returns the list of values for that key. If the key is missing an empty list will be returned.

``form.keys()`` - list of strings
    Returns the list of available keys.

``key in form`` - True or False
    You can use ``if key in form`` to check if a key is present.

``for key in form`` - iterator
    This lets you loop through every available key.

``len(form)`` - integer
    Returns the total number of submitted values.

.. _internals_uploadedfile:

The UploadedFile class
----------------------

When parsing multipart form data with ``files=True``, file uploads are returned as ``UploadedFile`` objects with the following properties and methods:

``uploaded_file.name`` - string
    The form field name.

``uploaded_file.filename`` - string
    The original filename provided by the client. Note: This is sanitized to remove path components for security.

``uploaded_file.content_type`` - string or None
    The MIME type of the uploaded file, if provided by the client.

``uploaded_file.size`` - integer
    The size of the uploaded file in bytes.

``await uploaded_file.read(size=-1)`` - bytes
    Read and return up to ``size`` bytes from the file. If ``size`` is -1 (default), read the entire file.

``await uploaded_file.seek(offset, whence=0)`` - integer
    Seek to the given position in the file. Returns the new position.

``await uploaded_file.close()``
    Close the underlying file. This is called automatically when the object is garbage collected.

Files smaller than 1MB are stored in memory. Larger files are automatically spilled to temporary files on disk and cleaned up when the request completes.

Example:

.. code-block:: python

    form = await request.form(files=True)
    uploaded = form["document"]

    # Check file metadata
    print(f"Filename: {uploaded.filename}")
    print(f"Content-Type: {uploaded.content_type}")
    print(f"Size: {uploaded.size} bytes")

    # Read file content
    content = await uploaded.read()

    # Or read in chunks
    await uploaded.seek(0)
    while chunk := await uploaded.read(8192):
        process_chunk(chunk)

.. _internals_response:

Response class
==============

The ``Response`` class can be returned from view functions that have been registered using the :ref:`plugin_register_routes` hook.

The ``Response()`` constructor takes the following arguments. ``body`` can be passed positionally; ``status``, ``headers`` and ``content_type`` are keyword-only:

``body`` - string
    The body of the response.

``status`` - integer (optional)
    The HTTP status - defaults to 200.

``headers`` - dictionary (optional)
    A dictionary of extra HTTP headers, e.g. ``{"x-hello": "world"}``.

``content_type`` - string (optional)
    The content-type for the response. Defaults to ``text/plain``.

For example:

.. code-block:: python

    from datasette.utils.asgi import Response

    response = Response(
        "<xml>This is XML</xml>",
        content_type="application/xml; charset=utf-8",
    )

The quickest way to create responses is using the ``Response.text(...)``, ``Response.html(...)``, ``Response.json(...)``, ``Response.error(...)`` or ``Response.redirect(...)`` helper methods:

.. code-block:: python

    from datasette.utils.asgi import Response

    html_response = Response.html("This is HTML")
    json_response = Response.json({"this_is": "json"})
    text_response = Response.text(
        "This will become utf-8 encoded text"
    )
    # A JSON error in Datasette's standard error format:
    error_response = Response.error("Cannot do that", 400)
    # Redirects are served as 302, unless you pass status=301:
    redirect_response = Response.redirect(
        "https://latest.datasette.io/"
    )

Each of these responses will use the correct corresponding content-type - ``text/html; charset=utf-8``, ``application/json; charset=utf-8`` or ``text/plain; charset=utf-8`` respectively.

Each of the helper methods take optional ``status=`` and ``headers=`` arguments, documented above.

``Response.error(messages, status=400)`` returns a JSON error in the :ref:`standard Datasette error format <json_api_errors>`. ``messages`` can be a single string or a list of strings. Use this for JSON-only endpoints; if your error should content-negotiate between JSON and HTML, raise ``Forbidden``, ``NotFound``, ``BadRequest`` or ``DatasetteError`` instead and Datasette's error handling will build the appropriate response.

.. _internals_response_stream:

Streaming responses with Response.stream()
------------------------------------------

Use ``Response.stream(body)`` to send a response a piece at a time, without first building all of it in memory. This is useful for large exports, and for responses that take a long time to generate.

``body`` is an async iterator - usually an async generator - that yields strings or bytes. Strings are encoded as UTF-8.

.. code-block:: python

    from datasette.utils.asgi import Response


    async def all_rows(datasette, request):
        db = datasette.get_database()

        async def body():
            last_id = 0
            while True:
                rows = (
                    await db.execute(
                        "select id, name from items where id > ? order by id limit 100",
                        [last_id],
                    )
                ).rows
                if not rows:
                    break
                for row in rows:
                    yield f"{row['id']}\t{row['name']}\n"
                last_id = rows[-1]["id"]

        return Response.stream(
            body(),
            content_type="text/tab-separated-values; charset=utf-8",
        )

``Response.stream()`` also accepts the optional ``status=`` and ``headers=`` arguments. ``content_type=`` defaults to ``text/plain; charset=utf-8``. ``response.set_cookie()`` works as it does for any other response.

Three things to keep in mind when streaming:

- The status and headers are sent before the first chunk, so they cannot depend on anything the iterator works out later. Code that might fail in a way the client should see as an error - checking permissions, validating arguments, running the first query - should run in the view function before it returns the response, where raising an exception still produces a regular error page.
- If the iterator raises an exception part way through, Datasette cannot send an error page because the response has already started. The exception is passed on to the server, which drops the connection without completing the response, so the client sees a failed request instead of a truncated response that looks complete.
- If the client disconnects, Datasette closes the iterator. For an async generator this runs any ``finally:`` blocks, which is the place to release resources.

.. _internals_response_asgi_send:

Returning a response with .asgi_send(send)
------------------------------------------

In most cases you will return ``Response`` objects from your own view functions. You can also use a ``Response`` instance to respond at a lower level via ASGI, for example if you are writing code that uses the :ref:`plugin_asgi_wrapper` hook.

Create a ``Response`` object and then use ``await response.asgi_send(send)``, passing the ASGI ``send`` function. For example:

.. code-block:: python

    async def require_authorization(scope, receive, send):
        response = Response.text(
            "401 Authorization Required",
            headers={
                "www-authenticate": 'Basic realm="Datasette", charset="UTF-8"'
            },
            status=401,
        )
        await response.asgi_send(send)

.. _internals_response_set_cookie:

Setting cookies with response.set_cookie()
------------------------------------------

To set cookies on the response, use the ``response.set_cookie(...)`` method. The method signature looks like this:

.. code-block:: python

    def set_cookie(
        self,
        key,
        value="",
        max_age=None,
        expires=None,
        path="/",
        domain=None,
        secure=False,
        httponly=False,
        samesite="lax",
    ): ...

You can use this with :ref:`datasette.sign() <datasette_sign>` to set signed cookies. Here's how you would set the :ref:`ds_actor cookie <authentication_ds_actor>` for use with Datasette :ref:`authentication <authentication>`:

.. code-block:: python

    response = Response.redirect("/")
    response.set_cookie(
        "ds_actor",
        datasette.sign({"a": {"id": "cleopaws"}}, "actor"),
    )
    return response

.. _internals_datasette:

Datasette class
===============

This object is an instance of the ``Datasette`` class, passed to many plugin hooks as an argument called ``datasette``.

You can create your own instance of this - for example to help write tests for a plugin - like so:

.. code-block:: python

    from datasette.app import Datasette

    # With no arguments a single in-memory database will be attached
    datasette = Datasette()

    # The files= argument can load files from disk
    datasette = Datasette(files=["/path/to/my-database.db"])

    # Pass metadata as a JSON dictionary like this
    datasette = Datasette(
        files=["/path/to/my-database.db"],
        metadata={
            "databases": {
                "my-database": {
                    "description": "This is my database"
                }
            }
        },
    )

Constructor parameters include:

- ``files=[...]`` - a list of database files to open
- ``immutables=[...]`` - a list of database files to open in immutable mode
- ``metadata={...}`` - a dictionary of :ref:`metadata`
- ``config_dir=...`` - the :ref:`configuration directory <config_dir>` to use, stored in ``datasette.config_dir``

.. _datasette_databases:

.databases
----------

Property exposing a ``collections.OrderedDict`` of databases currently connected to Datasette.

The dictionary keys are the name of the database that is used in the URL - e.g. ``/fixtures`` would have a key of ``"fixtures"``. The values are :ref:`internals_database` instances.

All databases are listed, irrespective of user permissions.

.. _datasette_actions:

.actions
--------

Property exposing a dictionary of actions that have been registered using the :ref:`plugin_register_actions` plugin hook.

The dictionary keys are the action names - e.g. ``view-instance`` - and the values are ``Action()`` objects describing the permission.

.. _datasette_plugin_config:

.plugin_config(plugin_name, \*, database=None, table=None)
----------------------------------------------------------

``plugin_name`` - string
    The name of the plugin to look up configuration for. Usually this is something similar to ``datasette-cluster-map``.

``database`` - None or string
    The database the user is interacting with.

``table`` - None or string
    The table the user is interacting with.

This method lets you read plugin configuration values that were set in  ``datasette.yaml``. See :ref:`writing_plugins_configuration` for full details of how this method should be used.

The return value will be the value from the configuration file - usually a dictionary.

If the plugin is not configured the return value will be ``None``.

.. _datasette_render_template:

await .render_template(template, context=None, \*, request=None)
----------------------------------------------------------------

``template`` - string, list of strings or jinja2.Template
    The template file to be rendered, e.g. ``my_plugin.html``. Datasette will search for this file first in the ``--template-dir=`` location, if it was specified - then in the plugin's bundled templates and finally in Datasette's set of default templates.

    If this is a list of template file names then the first one that exists will be loaded and rendered.

    If this is a Jinja `Template object <https://jinja.palletsprojects.com/en/2.11.x/api/#jinja2.Template>`__ it will be used directly.

``context`` - None or a Python dictionary
    The context variables to pass to the template.

``request`` - request object or None
    If you pass a Datasette request object here it will be made available to the template.

Renders a `Jinja template <https://jinja.palletsprojects.com/en/2.11.x/>`__ using Datasette's preconfigured instance of Jinja and returns the resulting string. The template will have access to Datasette's default template functions and any functions that have been made available by other plugins.

.. _datasette_static:

.static(path, plugin=None, mount=None)
--------------------------------------

``path`` - string
    The path to the static asset, relative to the selected static directory.

``plugin`` - string, optional
    The plugin name, for linking to an asset in that plugin's ``static/``
    directory.

``mount`` - string, optional
    The ``--static`` mount name, for linking to an asset in a directory mounted
    using ``datasette --static mount_name:directory``.

Returns a URL for a static asset with a ``?_hash=`` parameter based on the file
contents. That URL takes the ``base_url`` setting into account.

When the ``?_hash=`` parameter matches the current file contents, Datasette will
serve the asset with ``Cache-Control: max-age=31536000, immutable, public``.

Call this with just ``path`` for one of Datasette's bundled static assets:

.. code-block:: python

    datasette.static("app.css")

Use ``plugin=`` for plugin static assets:

.. code-block:: python

    datasette.static(
        "plugin.js", plugin="datasette_plugin_name"
    )

Use ``mount=`` for static directories mounted using the ``--static`` option:

.. code-block:: python

    datasette.static("styles.css", mount="assets")

``plugin`` and ``mount`` are mutually exclusive. The same feature is available
to Jinja templates as the ``static()`` template function, described in
:ref:`customization_static_files`.

.. _datasette_actors_from_ids:

await .actors_from_ids(actor_ids)
---------------------------------

``actor_ids`` - list of strings or integers
    A list of actor IDs to look up.

Returns a dictionary, where the keys are the IDs passed to it and the values are the corresponding actor dictionaries.

This method is mainly designed to be used with plugins. See the :ref:`plugin_hook_actors_from_ids` documentation for details.

If no plugins that implement that hook are installed, the default return value looks like this:

.. code-block:: json

    {
        "1": {"id": "1"},
        "2": {"id": "2"}
    }

.. _datasette_allowed:

await .allowed(\*, action, resource, actor=None)
------------------------------------------------

``action`` - string
    The name of the action that is being permission checked.

``resource`` - Resource object
    A Resource object representing the database, table, or other resource. Must be an instance of a Resource class such as ``TableResource``, ``DatabaseResource``, ``QueryResource``, or ``InstanceResource``.

``actor`` - dictionary, optional
    The authenticated actor. This is usually ``request.actor``. Defaults to ``None`` for unauthenticated requests.

This method checks if the given actor has permission to perform the given action on the given resource. All parameters must be passed as keyword arguments.

Example usage:

.. code-block:: python

    from datasette.resources import (
        TableResource,
        DatabaseResource,
    )

    # Check if actor can view a specific table
    can_view = await datasette.allowed(
        action="view-table",
        resource=TableResource(
            database="fixtures", table="facetable"
        ),
        actor=request.actor,
    )

    # Check if actor can execute SQL on a database
    can_execute = await datasette.allowed(
        action="execute-sql",
        resource=DatabaseResource(database="fixtures"),
        actor=request.actor,
    )

The method returns ``True`` if the permission is granted, ``False`` if denied.

Results are cached for the duration of the current request, so checking the same ``(actor, action, resource)`` combination twice within one request only does the underlying permission resolution work once.

.. _datasette_allowed_check:

await .allowed_check(\*, action, resource, actor=None)
------------------------------------------------------

Accepts the same arguments as :ref:`datasette_allowed` and returns a ``PermissionDecision`` from ``datasette.permissions``. Test it in an ``if`` statement or read its boolean ``.allowed`` attribute. If you exercise the permission, call ``.used()`` during the same request.

.. code-block:: python

    from datasette.resources import TableResource

    can_view = await datasette.allowed_check(
        action="view-table",
        resource=TableResource(
            database="fixtures", table="places"
        ),
        actor=request.actor,
    )
    if can_view and return_rows:
        result["rows"] = await fetch_rows()
        can_view.used()

If you are deciding whether to show a link or a button, you can test the decision and leave it unmarked. Calling ``.used()`` is synchronous, marks successful prerequisites too, and has no effect on a denied or already used decision. Each call to ``.allowed_check()`` creates a separate decision even if the underlying permission result was cached.

Use :ref:`datasette_allowed_check_many` to check several actions at once. :ref:`datasette_allowed`, :ref:`datasette_allowed_many` and :ref:`datasette_ensure_permission` automatically mark successful checks as used. You can inspect the distinction on ``/-/permissions`` and in the :ref:`plugin_hook_request_permission_checks` hook.

.. _datasette_allowed_many:

await .allowed_many(\*, actions, resource, actor=None)
------------------------------------------------------

``actions`` - list of strings
    The names of the actions to permission check.

``resource`` - Resource object
    A Resource object representing the database, table, or other resource that each action is checked against. Omit for global actions.

``actor`` - dictionary, optional
    The authenticated actor. This is usually ``request.actor``. Defaults to ``None`` for unauthenticated requests.

Checks several actions against the same resource for the same actor, returning a dictionary mapping each action name to ``True`` or ``False``. The whole batch - including any actions pulled in through ``also_requires`` dependencies - is resolved with a single SQL query against the internal database, so this is much faster than calling :ref:`datasette.allowed() <datasette_allowed>` once per action.

Example usage:

.. code-block:: python

    from datasette.resources import TableResource

    results = await datasette.allowed_many(
        actions=["insert-row", "delete-row", "drop-table"],
        resource=TableResource(
            database="fixtures", table="facetable"
        ),
        actor=request.actor,
    )
    # {"insert-row": True, "delete-row": True, "drop-table": False}

Each result is stored in the per-request permission check cache, so subsequent ``datasette.allowed()`` calls for the same checks within the same request are served from that cache. Every successful check counts as used. Use :ref:`datasette_allowed_check_many` to record usage selectively.

Actions for which no plugin provides any permission rules are resolved to ``False`` directly, without being included in the SQL query at all.

.. _datasette_allowed_check_many:

await .allowed_check_many(\*, actions, resource=None, actor=None)
-----------------------------------------------------------------

Accepts the same arguments as :ref:`datasette_allowed_many` and returns a dictionary mapping each requested action name to a :ref:`PermissionDecision <datasette_allowed_check>`. Call ``.used()`` on the decisions you act on. This also marks their successful prerequisites.

For example, a plugin can fetch rows and tell the client whether to show a delete button. Only the permission to view the table was exercised.

.. code-block:: python

    from datasette.resources import TableResource

    decisions = await datasette.allowed_check_many(
        actions=["view-table", "delete-row"],
        resource=TableResource("fixtures", "places"),
        actor=request.actor,
    )
    if decisions["view-table"]:
        result["rows"] = await fetch_rows()
        decisions["view-table"].used()
        result["can_delete"] = decisions["delete-row"].allowed

Datasette uses this method to populate the request cache before running the ``table_actions`` and ``database_actions`` plugin hooks. Plugins can check the same actions again without additional queries. Each call gets fresh decisions with independent usage tracking.

.. _datasette_allowed_resources:

await .allowed_resources(action, actor=None, \*, parent=None, include_is_private=False, include_reasons=False, limit=100, next=None)
------------------------------------------------------------------------------------------------------------------------------------

Returns a ``PaginatedResources`` object containing resources that the actor can access for the specified action, with support for keyset pagination.

``action`` - string
    The action name (e.g., "view-table", "view-database")

``actor`` - dictionary, optional
    The authenticated actor. Defaults to ``None`` for unauthenticated requests.

``parent`` - string, optional
    Optional parent filter (e.g., database name) to limit results

``include_is_private`` - boolean, optional
    If True, adds a ``.private`` attribute to each Resource indicating whether anonymous users can access it

``include_reasons`` - boolean, optional
    If True, adds a ``.reasons`` attribute with a list of strings describing why access was granted (useful for debugging)

``limit`` - integer, optional
    Maximum number of results to return per page (1-1000, default 100)

``next`` - string, optional
    Keyset token from a previous page for pagination

The method returns a ``PaginatedResources`` object (from ``datasette.utils``) with the following attributes:

``resources`` - list
    List of ``Resource`` objects for the current page

``next`` - string or None
    Token for the next page, or ``None`` if no more results exist

Example usage:

.. code-block:: python

    # Get first page of tables
    page = await datasette.allowed_resources(
        "view-table",
        actor=request.actor,
        parent="fixtures",
        limit=50,
    )

    for table in page.resources:
        print(table.parent, table.child)
        if hasattr(table, "private"):
            print(f"  Private: {table.private}")

    # Get next page if available
    if page.next:
        next_page = await datasette.allowed_resources(
            "view-table", actor=request.actor, next=page.next
        )

    # Iterate through all results automatically
    page = await datasette.allowed_resources(
        "view-table", actor=request.actor
    )
    async for table in page.all():
        print(table.parent, table.child)

    # With reasons for debugging
    page = await datasette.allowed_resources(
        "view-table", actor=request.actor, include_reasons=True
    )
    for table in page.resources:
        print(f"{table.child}: {table.reasons}")

The ``page.all()`` async generator automatically handles pagination, fetching additional pages and yielding all resources one at a time.

This method uses :ref:`datasette_allowed_resources_sql` under the hood and is an efficient way to list the databases, tables or other resources that an actor can access for a specific action.

.. _datasette_allowed_resources_sql:

await .allowed_resources_sql(\*, action, actor=None, parent=None, include_is_private=False)
-------------------------------------------------------------------------------------------

Builds the SQL query that Datasette uses to determine which resources an actor may access for a specific action. Returns a ``(sql: str, params: dict)`` namedtuple that can be executed against the internal ``catalog_*`` database tables. ``parent`` can be used to limit results to a specific database, and ``include_is_private`` adds a column indicating whether anonymous users would be denied access to that resource.

Plugins that need to execute custom analysis over the raw allow/deny rules can use this helper to run the same query that powers the ``/-/allowed`` debugging interface.

The SQL query built by this method will return the following columns:

- ``parent``: The parent resource identifier (or NULL)
- ``child``: The child resource identifier (or NULL)
- ``reason``: The reason from the rule that granted access
- ``is_private``: (if ``include_is_private``) 1 if anonymous users cannot access, 0 otherwise

.. _datasette_ensure_permission:

await .ensure_permission(action, resource=None, actor=None)
-----------------------------------------------------------

``action`` - string
    The action to check. See :ref:`actions` for a list of available actions.

``resource`` - Resource object (optional)
    The resource to check the permission against. Must be an instance of ``InstanceResource``, ``DatabaseResource``, or ``TableResource`` from the ``datasette.resources`` module. If omitted, defaults to ``InstanceResource()`` for instance-level permissions.

``actor`` - dictionary (optional)
    The authenticated actor. This is usually ``request.actor``.

This is a convenience wrapper around :ref:`datasette_allowed` that raises a ``datasette.Forbidden`` exception if the permission check fails. Use this when you want to enforce a permission check and halt execution if the actor is not authorized.

Example:

.. code-block:: python

    from datasette.resources import TableResource

    # Will raise Forbidden if actor cannot view the table
    await datasette.ensure_permission(
        action="view-table",
        resource=TableResource(
            database="fixtures", table="cities"
        ),
        actor=request.actor,
    )

    # For instance-level actions, resource can be omitted:
    await datasette.ensure_permission(
        action="permissions-debug", actor=request.actor
    )

.. _datasette_check_visibility:

await .check_visibility(actor, action, resource=None)
-----------------------------------------------------

``actor`` - dictionary or None
    The authenticated actor, or ``None`` for an anonymous request. This is usually ``request.actor``.

``action`` - string
    The name of the action that is being permission checked.

``resource`` - Resource object, optional
    The resource being checked, as a Resource object such as ``DatabaseResource(database=...)``, ``TableResource(database=..., table=...)``, or ``QueryResource(database=..., query=...)``. Only some permissions apply to a resource.

This convenience method can be used to answer the question "should this item be considered private, in that it is visible to me but it is not visible to anonymous users?"

It returns a tuple of two booleans, ``(visible, private)``. ``visible`` indicates if the actor can see this resource. ``private`` will be ``True`` if an anonymous user would not be able to view the resource.

This example checks if the user can access a specific table, and sets ``private`` so that a padlock icon can later be displayed:

.. code-block:: python

    from datasette.resources import TableResource

    visible, private = await datasette.check_visibility(
        request.actor,
        action="view-table",
        resource=TableResource(database=database, table=table),
    )

.. _datasette_create_token:

await .create_token(actor_id, expires_after=None, restrictions=None, handler=None)
----------------------------------------------------------------------------------

``actor_id`` - string
    The ID of the actor to create a token for.

``expires_after`` - int, optional
    The number of seconds after which the token should expire.

``restrictions`` - :ref:`TokenRestrictions <TokenRestrictions>`, optional
    A :ref:`TokenRestrictions <TokenRestrictions>` object limiting which actions the token can perform.

``handler`` - string, optional
    The name of a specific token handler to use. If omitted, the first registered handler is used. See :ref:`plugin_hook_register_token_handler`.

This is an ``async`` method that returns an :ref:`API token <CreateTokenView>` string which can be used to authenticate requests to the Datasette API. The default ``SignedTokenHandler`` returns tokens of the format ``dstok_...``.

All tokens must have an ``actor_id`` string indicating the ID of the actor which the token will act on behalf of.

Tokens default to lasting forever, but can be set to expire after a given number of seconds using the ``expires_after`` argument. The following code creates a token for ``user1`` that will expire after an hour:

.. code-block:: python

    token = await datasette.create_token(
        actor_id="user1",
        expires_after=3600,
    )

.. _TokenRestrictions:

TokenRestrictions
~~~~~~~~~~~~~~~~~

The ``TokenRestrictions`` class uses a builder pattern to specify which actions a token is allowed to perform. Import it from ``datasette.tokens``:

.. code-block:: python

    from datasette.tokens import TokenRestrictions

    restrictions = (
        TokenRestrictions()
        .allow_all("view-instance")
        .allow_all("view-table")
        .allow_database("docs", "view-query")
        .allow_resource("docs", "attachments", "insert-row")
        .allow_resource("docs", "attachments", "update-row")
    )

The builder methods are:

- ``allow_all(action)`` - allow an action across all databases and resources
- ``allow_database(database, action)`` - allow an action on a specific database
- ``allow_resource(database, resource, action)`` - allow an action on a specific resource (table, SQL view or :ref:`stored query <stored_queries>`) within a database

Each method returns the ``TokenRestrictions`` instance so calls can be chained.

``TokenRestrictions`` also provides an ``abbreviated(datasette)`` method which returns the restrictions as a dictionary using the compact format described in :ref:`authentication_cli_create_token_restrict`, with action names replaced by their registered abbreviations. It returns the inner dictionary only - the ``"_r"`` wrapping key shown in that section is not included. Returns ``None`` if no restrictions are set. This is useful when writing a custom :ref:`plugin_hook_register_token_handler` that needs to embed restrictions in a token payload.

For example, the following restrictions:

.. code-block:: python

    restrictions = (
        TokenRestrictions()
        .allow_all("view-instance")
        .allow_database("docs", "view-query")
        .allow_resource("docs", "attachments", "insert-row")
    )
    restrictions.abbreviated(datasette)

Returns this dictionary, using the abbreviations registered for each action:

.. code-block:: python

    {
        "a": ["vi"],
        "d": {"docs": ["vq"]},
        "r": {"docs": {"attachments": ["ir"]}},
    }

The following example creates a token that can access ``view-instance`` and ``view-table`` across everything, can additionally use ``view-query`` for anything in the ``docs`` database and is allowed to execute ``insert-row`` and ``update-row`` in the ``attachments`` table in that database:

.. code-block:: python

    token = await datasette.create_token(
        actor_id="user1",
        restrictions=(
            TokenRestrictions()
            .allow_all("view-instance")
            .allow_all("view-table")
            .allow_database("docs", "view-query")
            .allow_resource("docs", "attachments", "insert-row")
            .allow_resource("docs", "attachments", "update-row")
        ),
    )

.. _datasette_verify_token:

await .verify_token(token)
--------------------------

``token`` - string
    The token string to verify.

This is an ``async`` method that verifies an API token by trying each registered token handler in order. Returns an actor dictionary from the first handler that recognizes the token, or ``None`` if no handler accepts it.

.. code-block:: python

    actor = await datasette.verify_token(token)
    if actor:
        # Token was valid
        print(actor["id"])

.. _datasette_get_database:

.get_database(name)
-------------------

``name`` - string, optional
    The name of the database - optional.

Returns the specified database object. Raises a ``KeyError`` if the database does not exist. Call this method without an argument to return the first connected database.

.. _get_internal_database:

.get_internal_database()
------------------------

Returns a database object for reading and writing to the private :ref:`internal database <internals_internal>`.

.. _datasette_get_set_metadata:

Getting, setting and deleting metadata
--------------------------------------

Metadata about the instance, databases, tables and columns is stored in tables in :ref:`internals_internal`. The following methods are the supported API for plugins to read and update that stored metadata.

.. _datasette_get_instance_metadata:

await .get_instance_metadata(self)
~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~

Returns metadata keys and values for the entire Datasette instance as a dictionary.
Internally queries the ``metadata_instance`` table inside the :ref:`internal database <internals_internal>`.

.. _datasette_get_database_metadata:

await .get_database_metadata(self, database_name)
~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~

``database_name`` - string
    The name of the database to query.

Returns metadata keys and values for the specified database as a dictionary.
Internally queries the ``metadata_databases`` table inside the :ref:`internal database <internals_internal>`.

.. _datasette_get_resource_metadata:

await .get_resource_metadata(self, database_name, resource_name)
~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~

``database_name`` - string
    The name of the database to query.
``resource_name`` - string
    The name of the resource (table, view, or stored query) inside ``database_name`` to query.

Returns metadata keys and values for the specified "resource" as a dictionary.
A "resource" in this context can be a table, view, or stored query.
Internally queries the ``metadata_resources`` table inside the :ref:`internal database <internals_internal>`.

.. _datasette_get_column_metadata:

await .get_column_metadata(self, database_name, resource_name, column_name)
~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~

``database_name`` - string
    The name of the database to query.
``resource_name`` - string
    The name of the resource (table, view, or stored query) inside ``database_name`` to query.
``column_name`` - string
    The name of the column inside ``resource_name`` to query.


Returns metadata keys and values for the specified column, resource, and table as a dictionary.
Internally queries the ``metadata_columns`` table inside the :ref:`internal database <internals_internal>`.

.. _datasette_set_instance_metadata:

await .set_instance_metadata(self, key, value)
~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~

``key`` - string
    The metadata entry key to insert (ex ``title``, ``description``, etc.)
``value`` - string
    The value of the metadata entry to insert.

Adds a new metadata entry for the entire Datasette instance.
Any previous instance-level metadata entry with the same ``key`` will be overwritten.
Internally upserts the value into the  the ``metadata_instance`` table inside the :ref:`internal database <internals_internal>`.

.. _datasette_set_database_metadata:

await .set_database_metadata(self, database_name, key, value)
~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~

``database_name`` - string
    The database the metadata entry belongs to.
``key`` - string
    The metadata entry key to insert (ex ``title``, ``description``, etc.)
``value`` - string
    The value of the metadata entry to insert.

Adds a new metadata entry for the specified database.
Any previous database-level metadata entry with the same ``key`` will be overwritten.
Internally upserts the value into the  the ``metadata_databases`` table inside the :ref:`internal database <internals_internal>`.

.. _datasette_set_resource_metadata:

await .set_resource_metadata(self, database_name, resource_name, key, value)
~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~

``database_name`` - string
    The database the metadata entry belongs to.
``resource_name`` - string
    The resource (table, view, or stored query) the metadata entry belongs to.
``key`` - string
    The metadata entry key to insert (ex ``title``, ``description``, etc.)
``value`` - string
    The value of the metadata entry to insert.

Adds a new metadata entry for the specified "resource".
Any previous resource-level metadata entry with the same ``key`` will be overwritten.
Internally upserts the value into the  the ``metadata_resources`` table inside the :ref:`internal database <internals_internal>`.

.. _datasette_set_column_metadata:

await .set_column_metadata(self, database_name, resource_name, column_name, key, value)
~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~

``database_name`` - string
    The database the metadata entry belongs to.
``resource_name`` - string
    The resource (table, view, or stored query) the metadata entry belongs to.
``column-name`` - string
    The column the metadata entry belongs to.
``key`` - string
    The metadata entry key to insert (ex ``title``, ``description``, etc.)
``value`` - string
    The value of the metadata entry to insert.

Adds a new metadata entry for the specified column.
Any previous column-level metadata entry with the same ``key`` will be overwritten.
Internally upserts the value into the  the ``metadata_columns`` table inside the :ref:`internal database <internals_internal>`.

.. _datasette_delete_metadata:

Deleting metadata
~~~~~~~~~~~~~~~~~

Plugins can use these methods to delete stored metadata.

- ``await datasette.delete_instance_metadata(key=None)``
- ``await datasette.delete_database_metadata(database_name, key=None)``
- ``await datasette.delete_resource_metadata(database_name, resource_name, key=None)``
- ``await datasette.delete_column_metadata(database_name, resource_name, column_name, key=None)``

Pass a ``key`` to delete that entry. Omit ``key`` or pass ``None`` to clear the entries at the specified level. Deleting a missing entry succeeds.

.. _datasette_stored_queries:

Stored queries
--------------

:ref:`Stored queries <stored_queries>` are stored in the ``queries`` table in the :ref:`internal database <internals_internal>`. Plugins can use the following methods to add, update, list and remove stored queries.

.. _datasette_add_query:

await .add_query(database, name, sql, ...)
~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~

Adds a stored query.

.. code-block:: python

    async def add_query(
        self,
        database,
        name,
        sql,
        *,
        title=None,
        description=None,
        description_html=None,
        hide_sql=False,
        fragment=None,
        parameters=None,
        is_write=False,
        is_private=False,
        is_trusted=False,
        source="plugin",
        owner_id=None,
        on_success_message=None,
        on_success_message_sql=None,
        on_success_redirect=None,
        on_error_message=None,
        on_error_redirect=None,
        replace=True,
    ): ...

``database`` - string
    The name of the database this query should belong to.
``name`` - string
    The name of the stored query, used in the URL for that query.
``sql`` - string
    The SQL for the stored query.
``title`` - string, optional
    A display title for the query.
``description`` - string, optional
    A plain text description.
``description_html`` - string, optional
    An HTML description.
``hide_sql`` - boolean, optional
    Set to ``True`` to hide the SQL by default on the query page.
``fragment`` - string, optional
    A URL fragment to append to query links, for example ``"chart"``.
``parameters`` - list of strings, optional
    Explicit parameter names for the query form. If omitted, Datasette derives parameters from the SQL.
``is_write`` - boolean, optional
    Set to ``True`` for writable queries. They will the run against the SQLite write connection for the database.
``is_private`` - boolean, optional
    Set to ``True`` for private queries. Private queries can only be viewed, updated or deleted by their owner.
``is_trusted`` - boolean, optional
    Set to ``True`` for :ref:`trusted stored queries <trusted_stored_queries>`.
``source`` - string, optional
    Identifies where the query came from. Defaults to ``"plugin"``.
``owner_id`` - string, optional
    Actor ID of the query owner, used by private query permissions.
``on_success_message``, ``on_success_message_sql``, ``on_success_redirect``, ``on_error_message``, ``on_error_redirect`` - strings, optional
    Options for :ref:`writable queries <queries_writable>`.
``replace`` - boolean, optional
    Defaults to ``True``, which replaces any existing stored query with the same ``database`` and ``name``. Set this to ``False`` to raise a SQLite integrity error if the query already exists.

Example:

.. code-block:: python

    await datasette.add_query(
        database="fixtures",
        name="recent_rows",
        sql="select * from facetable order by created desc limit 10",
        title="Recent rows",
        source="my-plugin",
    )

.. _datasette_update_query:

await .update_query(database, name, ...)
~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~

Updates fields for an existing stored query. Only keyword arguments that are provided will be changed.

The available keyword arguments are the same as those for :ref:`datasette_add_query`, except for ``replace``. Pass ``None`` to clear optional text fields and options such as ``on_success_redirect``. Passing ``hide_sql=False`` removes the ``hide_sql`` option.

Example:

.. code-block:: python

    await datasette.update_query(
        database="fixtures",
        name="recent_rows",
        title="Latest rows",
        is_private=True,
        owner_id="alice",
    )

.. _datasette_get_query:

await .get_query(database, name)
~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~

Returns a ``StoredQuery`` dataclass instance, or ``None`` if the query does not exist.

``StoredQuery`` has the following attributes: ``database``, ``name``, ``sql``, ``title``, ``description``, ``description_html``, ``hide_sql``, ``fragment``, ``parameters``, ``is_write``, ``is_private``, ``is_trusted``, ``source``, ``owner_id``, ``on_success_message``, ``on_success_message_sql``, ``on_success_redirect``, ``on_error_message`` and ``on_error_redirect``.

``parameters`` is a list of explicit parameter names.

.. _datasette_list_queries:

await .list_queries(database=None, ...)
~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~

Lists stored queries visible to the specified actor.

.. code-block:: python

    async def list_queries(
        self,
        database=None,
        *,
        actor=None,
        limit=50,
        cursor=None,
        q=None,
        is_write=None,
        is_private=None,
        is_trusted=None,
        source=None,
        owner_id=None,
        include_private=False,
    ): ...

``database`` - string, optional
    Restrict results to a specific database. Omit this to list queries across all databases.
``actor`` - dictionary, optional
    The authenticated actor. Results are filtered using that actor's ``view-query`` permission.
``limit`` - integer, optional
    Number of queries to return. Values are clamped to the range 1-1000.
``cursor`` - string, optional
    Pagination cursor from the previous page's ``next`` value.
``q`` - string, optional
    Search string matched against query name, title, description and SQL.
``is_write``, ``is_private``, ``is_trusted`` - boolean, optional
    Filter by those stored query flags.
``source`` - string, optional
    Filter by query source.
``owner_id`` - string, optional
    Filter by owner actor ID.
``include_private`` - boolean, optional
    Set to ``True`` to populate a ``private`` boolean on each returned ``StoredQuery`` indicating if anonymous users would be unable to view that query.

The return value is a ``StoredQueryPage`` dataclass instance with these attributes:

``queries`` - list of StoredQuery instances
    Stored queries in the same format returned by :ref:`datasette_get_query`.
``next`` - string or None
    Pagination cursor for the next page, if one exists.
``has_more`` - boolean
    ``True`` if another page of results is available.
``limit`` - integer
    The limit used for this page.

.. _datasette_count_queries:

await .count_queries(database=None, ...)
~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~

Counts stored queries visible to the specified actor. This accepts the same filtering keyword arguments as :ref:`datasette_list_queries`, except for ``limit``, ``cursor`` and ``include_private``.

.. _datasette_remove_query:

await .remove_query(database, name, source=None)
~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~

Removes a stored query.

``database`` - string
    The database the query belongs to.
``name`` - string
    The query name.
``source`` - string, optional
    If provided, only a query with this source will be removed.

.. _datasette_column_types:

Column types
------------

Column types are stored in the ``column_types`` table in the :ref:`internal database <internals_internal>`. The following methods provide the API for reading and modifying column type assignments.

.. _datasette_get_column_type:

await .get_column_type(database, resource, column)
~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~

``database`` - string
    The name of the database.
``resource`` - string
    The name of the table or view.
``column`` - string
    The name of the column.

Returns a ``ColumnType`` subclass instance with ``.config`` populated for the specified column, or ``None`` if no column type is assigned.

.. code-block:: python

    ct = await datasette.get_column_type(
        "mydb", "mytable", "email_col"
    )
    if ct:
        print(ct.name)  # "email"
        print(ct.config)  # None or {...}

.. _datasette_get_column_types:

await .get_column_types(database, resource)
~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~

``database`` - string
    The name of the database.
``resource`` - string
    The name of the table or view.

Returns a dictionary mapping column names to ``ColumnType`` subclass instances (with ``.config`` populated) for all columns that have assigned types on the given resource.

.. code-block:: python

    ct_map = await datasette.get_column_types("mydb", "mytable")
    for col_name, ct in ct_map.items():
        print(col_name, ct.name, ct.config)

.. _datasette_set_column_type:

await .set_column_type(database, resource, column, column_type, config=None)
~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~

``database`` - string
    The name of the database.
``resource`` - string
    The name of the table or view.
``column`` - string
    The name of the column.
``column_type`` - string
    The column type name to assign, e.g. ``"email"``.
``config`` - dict, optional
    Optional configuration dict for the column type.

Assigns a column type to a column. Overwrites any existing assignment for that column.
Raises ``ValueError`` if the column type declares ``sqlite_types`` and the target column does not match one of those SQLite types.

.. code-block:: python

    await datasette.set_column_type(
        "mydb",
        "mytable",
        "location",
        "point",
        config={"srid": 4326},
    )

.. _datasette_remove_column_type:

await .remove_column_type(database, resource, column)
~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~

``database`` - string
    The name of the database.
``resource`` - string
    The name of the table or view.
``column`` - string
    The name of the column.

Removes the column type assignment for the specified column.

.. code-block:: python

    await datasette.remove_column_type(
        "mydb", "mytable", "location"
    )

.. _datasette_get_label_column:

await .get_label_column(database, table)
~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~

``database`` - string
    The name of the database.
``table`` - string
    The name of the table.

Returns the label column or :ref:`label template <table_configuration_label_template>` saved for the table with ``set_label_column()``, or ``None``. Use :ref:`db.table_label(table) <database_table_label>` for the label the table actually uses.

.. _datasette_set_label_column:

await .set_label_column(database, table, label_column)
~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~

``database`` - string
    The name of the database.
``table`` - string
    The name of the table.
``label_column`` - string or None
    A column name, a :ref:`label template <table_configuration_label_template>` such as ``"{app_label}: {model}"``, or ``None`` to remove the saved label.

Saves the :ref:`label column <table_configuration_label_column>` for a table in the internal database, where it takes priority over the ``label_column`` table configuration. This is what the :ref:`set label column API <TableSetLabelColumnView>` uses. Raises ``datasette.labels.LabelTemplateError``, a subclass of ``ValueError``, if the table does not exist, the template cannot be parsed, or it names a column the table does not have.

.. code-block:: python

    await datasette.set_label_column(
        "mydb", "django_content_type", "{app_label}: {model}"
    )

.. _datasette_add_database:

.add_database(db, name=None, \*, route=None)
--------------------------------------------

``db`` - datasette.database.Database instance
    The database to be attached.

``name`` - string, optional
    The name to be used for this database . If not specified Datasette will pick one based on the filename or memory name.

``route`` - string, optional
    This will be used in the URL path. If not specified, it will default to the same thing as the ``name``.

The ``datasette.add_database(db)`` method lets you add a new database to the current Datasette instance.

The ``db`` parameter should be an instance of the ``datasette.database.Database`` class. For example:

.. code-block:: python

    from datasette.database import Database

    datasette.add_database(
        Database(
            datasette,
            path="path/to/my-new-database.db",
        )
    )

This will add a mutable database and serve it at ``/my-new-database``.

Use ``is_mutable=False`` to add an immutable database.

``.add_database()`` returns the Database instance, with its name set as the ``database.name`` attribute. Any time you are working with a newly added database you should use the return value of ``.add_database()``, for example:

.. code-block:: python

    db = datasette.add_database(
        Database(datasette, memory_name="statistics")
    )
    await db.execute_write(
        "CREATE TABLE foo(id integer primary key)"
    )

.. _datasette_add_memory_database:

.add_memory_database(memory_name, name=None, \*, route=None)
------------------------------------------------------------

Adds a shared in-memory database with the specified name:

.. code-block:: python

    datasette.add_memory_database("statistics")

This is a shortcut for the following:

.. code-block:: python

    from datasette.database import Database

    datasette.add_database(
        Database(datasette, memory_name="statistics")
    )

Using either of these patterns will result in the in-memory database being served at ``/statistics``.

The ``name`` and ``route`` parameters are optional and work the same way as they do for :ref:`datasette_add_database`.

.. _datasette_remove_database:

.remove_database(name)
----------------------

``name`` - string
    The name of the database to be removed.

This removes a database that has been previously added. ``name=`` is the unique name of that database.

.. _datasette_close:

.close()
--------

Release all resources held by this ``Datasette`` instance. This calls :ref:`database_close` on every attached database (including the internal database), shuts down the thread pool executor used to run SQL queries, and unlinks the temporary file used to back the internal database if one was created.

``close()`` is synchronous, idempotent and one-way: after a call to ``close()`` any attempt to use the Datasette instance to execute SQL will raise a ``datasette.database.DatasetteClosedError`` exception. A closed ``Datasette`` cannot be reopened — callers that need a fresh instance should construct a new one.

If a call to ``Database.close()`` on one of the attached databases raises an exception, ``Datasette.close()`` will continue trying to close the remaining databases and will re-raise the first exception after every database has been processed.

When Datasette is being served over ASGI the ``close()`` method is wired up to the lifespan shutdown event, so resources are released cleanly on ``SIGTERM`` / ``SIGINT``. See :ref:`datasette_lifecycle` for where ``close()`` fits into the full startup-to-shutdown sequence.

.. _datasette_add_background_task:

.add_background_task(func, name=None)
-------------------------------------

``func`` - async callable
    A coroutine function taking one positional argument, the ``Datasette`` instance. Core calls ``await func(datasette)``.

``name`` - string, optional
    A name for the task, used to identify it in the ``/-/tasks`` introspection endpoint (:ref:`JsonDataView_tasks`) and in log messages. Defaults to ``func.__qualname__``. If the resulting name collides with an already-registered task, a ``-2``, ``-3``, ... suffix is appended.

Registers supervised background work and returns a :ref:`BackgroundTask <BackgroundTask>` handle. Tasks registered during startup launch after all startup hooks finish; tasks registered after launch start immediately.

See :ref:`internals_background_tasks` for examples, launch behavior, task supervision and cancellation.

.. _datasette_start_background_tasks:

await .start_background_tasks()
-------------------------------

Runs startup (if it has not already run) and launches every task registered with :ref:`datasette_add_background_task`.

See :ref:`internals_background_tasks` for when tasks launch automatically, and :ref:`internals_background_tasks_explicit` for examples and startup considerations in tests and headless programs.

.. _datasette_track_event:

await .track_event(event)
-------------------------

``event`` - ``Event``
    An instance of a subclass of ``datasette.events.Event``.

Plugins can call this to track events, using classes they have previously registered. See :ref:`plugin_event_tracking` for details.

The event will then be passed to all plugins that have registered to receive events using the :ref:`plugin_hook_track_event` hook.

Example usage, assuming the plugin has previously registered the ``BanUserEvent`` class:

.. code-block:: python

    await datasette.track_event(
        BanUserEvent(user={"id": 1, "username": "cleverbot"})
    )

.. _datasette_sign:

.sign(value, namespace="default")
---------------------------------

``value`` - any serializable type
    The value to be signed.

``namespace`` - string, optional
    An alternative namespace, see the `itsdangerous salt documentation <https://itsdangerous.palletsprojects.com/en/1.1.x/serializer/#the-salt>`__.

Utility method for signing values, such that you can safely pass data to and from an untrusted environment. This is a wrapper around the `itsdangerous <https://itsdangerous.palletsprojects.com/>`__ library.

This method returns a signed string, which can be decoded and verified using :ref:`datasette_unsign`.

.. _datasette_unsign:

.unsign(value, namespace="default")
-----------------------------------

``signed`` - any serializable type
    The signed string that was created using :ref:`datasette_sign`.

``namespace`` - string, optional
    The alternative namespace, if one was used.

Returns the original, decoded object that was passed to :ref:`datasette_sign`. If the signature is not valid this raises a ``itsdangerous.BadSignature`` exception.

.. _datasette_add_message:

.add_message(request, message, type=datasette.INFO)
---------------------------------------------------

``request`` - Request
    The current Request object

``message`` - string
    The message string

``type`` - constant, optional
    The message type - ``datasette.INFO``, ``datasette.WARNING`` or ``datasette.ERROR``

Datasette's flash messaging mechanism allows you to add a message that will be displayed to the user on the next page that they visit. Messages are persisted in a ``ds_messages`` cookie. This method adds a message to that cookie.

You can try out these messages (including the different visual styling of the three message types) using the ``/-/messages`` debugging tool.

.. _datasette_absolute_url:

.absolute_url(request, path)
----------------------------

``request`` - Request
    The current Request object

``path`` - string
    A path, for example ``/dbname/table.json``

Returns the absolute URL for the given path, including the protocol and host. For example:

.. code-block:: python

    absolute_url = datasette.absolute_url(
        request, "/dbname/table.json"
    )
    # Would return "http://localhost:8001/dbname/table.json"

The current request object is used to determine the hostname and protocol that should be used for the returned URL. The :ref:`setting_force_https_urls` configuration setting is taken into account.

.. _datasette_setting:

.setting(key)
-------------

``key`` - string
    The name of the setting, e.g. ``base_url``.

Returns the configured value for the specified :ref:`setting <settings>`. This can be a string, boolean or integer depending on the requested setting.

For example:

.. code-block:: python

    downloads_are_allowed = datasette.setting(
        "default_allow_download"
    )

.. _datasette_add_cors_headers:

.add_cors_headers(request, headers)
-----------------------------------

``request`` - Request
    The current Request object

``headers`` - dictionary
    The headers of the response, which this method modifies in place

Adds the :ref:`CORS headers <json_api_cors>` to ``headers`` if Datasette is configured to send them in response to this request. Plugins that return their own JSON responses can use this:

.. code-block:: python

    from datasette import Response


    async def my_view(datasette, request):
        headers = {}
        datasette.add_cors_headers(request, headers)
        return Response.json({"ok": True}, headers=headers)

If Datasette was started with ``--cors`` this adds ``Access-Control-Allow-Origin: *`` and the other headers listed in :ref:`json_api_cors`. If the :ref:`cors block <configuration_reference_cors>` of the configuration lists origins, the headers are only added if the request's ``Origin`` header matches one of them, and ``Access-Control-Allow-Origin`` is set to that origin. Otherwise ``headers`` is left unchanged.

.. _datasette_capped_time_limit_ms:

.capped_time_limit_ms(time_limit_ms)
------------------------------------

``time_limit_ms`` - integer
    A time limit in milliseconds.

Returns ``time_limit_ms``, or the value of the :ref:`setting_sql_time_limit_ms` setting if that is lower.

The ``custom_time_limit=`` argument to :ref:`db.execute() <database_execute>` can set a time limit that is longer than ``sql_time_limit_ms``. Use this method for a time limit that should only ever shorten that setting, such as one that comes from a request or from plugin configuration:

.. code-block:: python

    time_limit_ms = datasette.capped_time_limit_ms(
        int(request.args["_timelimit"])
    )
    results = await db.execute(
        sql, custom_time_limit=time_limit_ms
    )

Datasette uses this method for the ``?_timelimit=`` query string argument and for the :ref:`setting_facet_time_limit_ms` and :ref:`setting_facet_suggest_time_limit_ms` settings.

.. _datasette_resolve_database:

.resolve_database(request)
--------------------------

``request`` - :ref:`internals_request`
    A request object

If you are implementing your own custom views, you may need to resolve the database that the user is requesting based on a URL path. If the regular expression for your route declares a ``database`` named group, you can use this method to resolve the database object.

This returns a :ref:`Database <internals_database>` instance.

If the database cannot be found, it raises a ``datasette.utils.asgi.DatabaseNotFound`` exception - which is a subclass of ``datasette.utils.asgi.NotFound`` with a ``.database_name`` attribute set to the name of the database that was requested.

.. _datasette_resolve_table:

.resolve_table(request)
-----------------------

``request`` - :ref:`internals_request`
    A request object

This assumes that the regular expression for your route declares both a ``database`` and a ``table`` named group.

It returns a ``ResolvedTable`` named tuple instance with the following fields:

``db`` - :ref:`Database <internals_database>`
    The database object

``table`` - string
    The name of the table (or view)

``is_view`` - boolean
    ``True`` if this is a view, ``False`` if it is a table

If the database or table cannot be found it raises a ``datasette.utils.asgi.DatabaseNotFound`` exception.

If the table does not exist it raises a ``datasette.utils.asgi.TableNotFound`` exception - a subclass of ``datasette.utils.asgi.NotFound`` with ``.database_name`` and ``.table`` attributes.

.. _datasette_resolve_row:

.resolve_row(request)
---------------------

``request`` - :ref:`internals_request`
    A request object

This method assumes your route declares named groups for ``database``, ``table`` and ``pks``.

It returns a ``ResolvedRow`` named tuple instance with the following fields:

``db`` - :ref:`Database <internals_database>`
    The database object

``table`` - string
    The name of the table

``sql`` - string
    SQL snippet that can be used in a ``WHERE`` clause to select the row

``params`` - dict
    Parameters that should be passed to the SQL query

``pks`` - list
    List of primary key column names

``pk_values`` - list
    List of primary key values decoded from the URL

``row`` - :ref:`Row <internals_row>`
    The row itself

It also has a ``row_pk_values`` property: the primary key values read from ``row``, in the types SQLite stored them as. For an integer primary key this is ``[1]``, where ``pk_values`` is ``["1"]``. For a table without a primary key it is ``[rowid]``.

If the database or table cannot be found it raises a ``datasette.utils.asgi.DatabaseNotFound`` exception.

If the table does not exist it raises a ``datasette.utils.asgi.TableNotFound`` exception.

If the row cannot be found it raises a ``datasette.utils.asgi.RowNotFound`` exception. This has ``.database_name``, ``.table`` and ``.pk_values`` attributes, extracted from the request path.

.. _internals_datasette_client:

datasette.client
----------------

Plugins can make internal simulated HTTP requests to the Datasette instance within which they are running. This ensures that all of Datasette's external JSON APIs are also available to plugins, while avoiding the overhead of making an external HTTP call to access those APIs.

The ``datasette.client`` object is a wrapper around the `HTTPX2 Python library <https://httpx2.pydantic.dev/>`__, providing an async-friendly API that is similar to the widely used `Requests library <https://requests.readthedocs.io/>`__.

It offers the following methods:

``await datasette.client.get(path, **kwargs)`` - returns HTTPX2 Response
    Execute an internal GET request against that path.

``await datasette.client.post(path, **kwargs)`` - returns HTTPX2 Response
    Execute an internal POST request. Use ``data={"name": "value"}`` to pass form parameters.

``await datasette.client.options(path, **kwargs)`` - returns HTTPX2 Response
    Execute an internal OPTIONS request.

``await datasette.client.head(path, **kwargs)`` - returns HTTPX2 Response
    Execute an internal HEAD request.

``await datasette.client.put(path, **kwargs)`` - returns HTTPX2 Response
    Execute an internal PUT request.

``await datasette.client.patch(path, **kwargs)`` - returns HTTPX2 Response
    Execute an internal PATCH request.

``await datasette.client.delete(path, **kwargs)`` - returns HTTPX2 Response
    Execute an internal DELETE request.

``await datasette.client.request(method, path, **kwargs)`` - returns HTTPX2 Response
    Execute an internal request with the given HTTP method against that path.

These methods can be used with :ref:`internals_datasette_urls` - for example:

.. code-block:: python

    table_json = (
        await datasette.client.get(
            datasette.urls.table(
                "fixtures", "facetable", format="json"
            )
        )
    ).json()

``datasette.client`` methods automatically take the current :ref:`setting_base_url` setting into account, whether or not you use the ``datasette.urls`` family of methods to construct the path.

For documentation on available ``**kwargs`` options and the shape of the HTTPX2 Response object refer to the `HTTPX2 Async documentation <https://httpx2.pydantic.dev/async/>`__.

.. _internals_datasette_client_actor:

Authenticating as an actor
~~~~~~~~~~~~~~~~~~~~~~~~~~

All ``datasette.client`` methods accept an optional ``actor=`` parameter. When set to a dictionary describing an actor, the request is made with a signed ``ds_actor`` cookie identifying that actor — as if the request had been made by a user who is signed in as that actor.

This is a convenient shorthand equivalent to signing the cookie manually using ``datasette.client.actor_cookie()``.

Example usage:

.. code-block:: python

    response = await datasette.client.get(
        "/-/actor.json", actor={"id": "root"}
    )
    assert response.json() == {"actor": {"id": "root"}}

This parameter works with all HTTP methods (``get``, ``post``, ``put``, ``patch``, ``delete``, ``options``, ``head``) and the generic ``request`` method.

Passing both ``actor=`` and a ``ds_actor`` cookie via ``cookies=`` raises a ``TypeError``. Other unrelated cookies can be combined with ``actor=``.

Bypassing permission checks
~~~~~~~~~~~~~~~~~~~~~~~~~~~

All ``datasette.client`` methods accept an optional ``skip_permission_checks=True`` parameter. When set, all permission checks will be bypassed for that request, allowing access to any resource regardless of the configured permissions.

This is useful for plugins and internal operations that need to access all resources without being subject to permission restrictions.

Example usage:

.. code-block:: python

    # Regular request - respects permissions
    response = await datasette.client.get(
        "/private-db/secret-table.json"
    )
    # May return 403 Forbidden if access is denied

    # With skip_permission_checks - bypasses all permission checks
    response = await datasette.client.get(
        "/private-db/secret-table.json",
        skip_permission_checks=True,
    )
    # Will return 200 OK and the data, regardless of permissions

This parameter works with all HTTP methods (``get``, ``post``, ``put``, ``patch``, ``delete``, ``options``, ``head``) and the generic ``request`` method.

.. warning::

    Use ``skip_permission_checks=True`` with caution. It completely bypasses Datasette's permission system and should only be used in trusted plugin code or internal operations where you need guaranteed access to resources.

.. _internals_datasette_is_client:

Detecting internal client requests
~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~

``datasette.in_client()`` - returns bool
    Returns ``True`` if the current code is executing within a ``datasette.client`` request, ``False`` otherwise.

This method is useful for plugins that need to behave differently when called through ``datasette.client`` versus when handling external HTTP requests.

Example usage:

.. code-block:: python

    async def fetch_documents(datasette):
        if not datasette.in_client():
            return Response.text(
                "Only available via internal client requests",
                status=403,
            )
        ...

Note that ``datasette.in_client()`` is independent of ``skip_permission_checks``. A request made through ``datasette.client`` will always have ``in_client()`` return ``True``, regardless of whether ``skip_permission_checks`` is set.

.. _internals_datasette_urls:

datasette.urls
--------------

The ``datasette.urls`` object contains methods for building URLs to pages within Datasette. Plugins should use this to link to pages, since these methods take into account any :ref:`setting_base_url` configuration setting that might be in effect.

``datasette.urls.instance(*, format=None)``
    Returns the URL to the Datasette instance root page. This is usually ``"/"``.

``datasette.urls.path(path, *, format=None)``
    Takes a path and returns the full path, taking ``base_url`` into account.

    For example, ``datasette.urls.path("-/logout")`` will return the path to the logout page, which will be ``"/-/logout"`` by default or ``/prefix-path/-/logout`` if ``base_url`` is set to ``/prefix-path/``

``datasette.urls.logout()``
    Returns the URL to the logout page, usually ``"/-/logout"``

``datasette.urls.static(path)``
    Returns the URL of one of Datasette's default static assets, for example ``"/-/static/app.css"``

``datasette.urls.static_plugins(plugin_name, path)``
    Returns the URL of one of the static assets belonging to a plugin.

    ``datasette.urls.static_plugins("datasette_cluster_map", "datasette-cluster-map.js")`` would return ``"/-/static-plugins/datasette_cluster_map/datasette-cluster-map.js"``

``datasette.urls.database(database_name, *, format=None)``
    Returns the URL to a database page, for example ``"/fixtures"``

``datasette.urls.table(database_name, table_name, *, format=None)``
    Returns the URL to a table page, for example ``"/fixtures/facetable"``

``datasette.urls.query(database_name, query_name, *, format=None)``
    Returns the URL to a query page, for example ``"/fixtures/pragma_cache_size"``

``datasette.urls.row(database_name, table_name, row_path, *, format=None)``
    Returns the URL to a row page, for example ``"/fixtures/facetable/1"``

    ``row_path`` should be a list or tuple of the primary key values for the row, in the order of the table's primary key columns. Datasette will :ref:`tilde-encode <internals_tilde_encoding>` each value and join them with commas. For a table without a primary key, pass the ``rowid``.

    .. code-block:: python

        datasette.urls.row("fixtures", "facetable", [1])
        # "/fixtures/facetable/1"
        datasette.urls.row(
            "fixtures", "compound_primary_key", ["a/b", "c"]
        )
        # "/fixtures/compound_primary_key/a~2Fb,c"

    ``row_path`` can also be a string. Strings are used as they are, without any encoding, so they must already be tilde-encoded.

``datasette.urls.row_blob(database_name, table_name, row_path, column)``
    Returns the URL that serves the binary content of a single ``BLOB`` column for a row, for example ``"/fixtures/binary_data/1.blob?_blob_column=data"``

    ``row_path`` accepts the same values as ``datasette.urls.row()``. The column name is URL-encoded for you.

.. _internals_datasette_urls_modify:

``datasette.urls.modify(target, *, add=None, replace=None, remove=None, format=None)``
    Returns a modified copy of a URL. Use this to build links that change the query string of the current page, such as sort, filter and pagination links.

    ``target`` is either the current :ref:`request <internals_request>` or a path string, which can include a query string. A request uses the path and query string of that request, with any ``base_url`` prefix handled for you. A string should be a path without the ``base_url`` prefix, or a ``PrefixedUrlString`` returned by another ``datasette.urls`` method.

    The changes are applied in this order:

    - ``remove`` - a key, or a list or set of keys and ``(key, value)`` tuples, or a ``{key: value}`` dictionary. A key removes every value for that key. A key and value pair removes only that value, leaving other values for the same key in place.
    - ``replace`` - a dictionary or list of ``(key, value)`` tuples. Any existing values for each key are dropped and the new value is used in their place. A value of ``None`` removes the key.
    - ``add`` - a dictionary or list of ``(key, value)`` tuples. These are added to the end of the query string, keeping any existing values for the same key.

    In ``add`` and ``replace`` a value can be a list, which sets several values for that key. Query string arguments with blank values, such as ``?name=``, are preserved. Existing arguments are left exactly as they were unless something is removed or replaced, in which case the whole query string is re-encoded.

    ``format`` works like the ``format=`` argument to the other methods. When ``target`` is a request for a page such as ``/fixtures/facetable.json`` the existing ``.json`` extension is replaced. Pass ``format=False`` to remove the extension from a request without adding a new one, which gives the path to the HTML version of the page.

    .. code-block:: python

        # request is for /fixtures/facetable?_sort=state&_facet=state&_next=10
        datasette.urls.modify(
            request, replace={"_sort_desc": "city"}, remove="_sort"
        )
        # "/fixtures/facetable?_facet=state&_next=10&_sort_desc=city"
        datasette.urls.modify(
            request,
            add={"_facet": "city"},
            remove=["_next", ("_facet", "state")],
        )
        # "/fixtures/facetable?_sort=state&_facet=city"
        datasette.urls.modify(
            "/fixtures/facetable?_size=10", add={"_labels": "on"}
        )
        # "/fixtures/facetable?_size=10&_labels=on"

    The same operations are available for a query string on its own as ``datasette.utils.modify_query_string(query_string, add=None, replace=None, remove=None)``.

These functions can be accessed via the ``{{ urls }}`` object in Datasette templates, for example:

.. code-block:: jinja

    <a href="{{ urls.instance() }}">Homepage</a>
    <a href="{{ urls.database("fixtures") }}">Fixtures database</a>
    <a href="{{ urls.table("fixtures", "facetable") }}">facetable table</a>
    <a href="{{ urls.query("fixtures", "pragma_cache_size") }}">pragma_cache_size query</a>
    <a href="{{ urls.row("fixtures", "facetable", [1]) }}">facetable row 1</a>
    <a href="{{ urls.modify(request, replace={"_size": 50}, remove="_next") }}">50 rows per page</a>

Use the ``format="json"`` (or ``"csv"`` or other formats supported by plugins) arguments to get back URLs to the JSON representation. This is the path with ``.json`` added on the end.

These methods each return a ``datasette.utils.PrefixedUrlString`` object, which is a subclass of the Python ``str`` type. This allows the logic that considers the ``base_url`` setting to detect if that prefix has already been applied to the path.

.. _datasette_lifecycle:

Application lifecycle
=====================

Datasette guarantees a fixed sequence of events between the moment a ``Datasette`` instance is constructed and the moment its resources are released:

1. ``Datasette(...)`` — the constructor runs synchronously and does not run plugin hooks.
2. **Startup** — ``await datasette.invoke_startup()`` runs once: it populates the internal database's catalog of table schemas (:ref:`internals_internal`), loads canned queries and column type configuration, then calls every registered :ref:`plugin_hook_startup` hook, in plugin registration order. When Datasette is being served, table-count precomputation for immutable databases runs immediately before this, as part of the same startup sequence.
3. **Background-task launch** — once *every* ``startup`` hook has finished (not before), every task registered with :ref:`datasette_add_background_task` — by any plugin — is launched. A task registered by one plugin's ``startup`` hook can safely depend on state set up by another plugin's ``startup`` hook, because launch only happens after the whole round of hooks completes.
4. **Serving** — the instance handles requests (or, for headless or CLI use, does whatever the embedding program does with it).
5. **Shutdown** — triggered by the ASGI ``lifespan.shutdown`` event (Ctrl-C, ``SIGTERM``) or the end of a ``datasette serve`` process: every :ref:`plugin_hook_shutdown` hook runs first, while background tasks are still alive, so a plugin can tell its own task to wind down gracefully; every still-running background task is then cancelled and given a five-second grace period to actually stop; finally every database connection is released via :ref:`datasette_close`.

.. admonition:: Startup hooks run on the event loop that serves requests

   In every trigger path below, ``startup`` hooks run on the same ``asyncio`` event loop that goes on to accept connections. It is safe to create loop-bound primitives — ``asyncio.Lock``, ``asyncio.Queue``, ``asyncio.Event``, a raw ``asyncio.create_task()`` call — inside a ``startup`` hook, and to register long-lived background work with :ref:`datasette_add_background_task` there.

Three trigger paths
-------------------

- ``datasette serve`` (CLI) — startup and ``uvicorn.Server.serve()`` both run inside a single ``asyncio.run()`` call, so there is exactly one event loop for the whole life of the process.
- **ASGI lifespan** — ``Datasette.app()`` wires startup and background-task launch into the ``on_startup`` list, and shutdown into the ``on_shutdown`` list, of an internal ``AsgiLifespan`` wrapper. A spec-compliant ASGI server (uvicorn, hypercorn, and others) sends the ``lifespan.startup`` message and waits for ``lifespan.startup.complete`` before delivering any ``http`` or ``websocket`` scope, so startup — including every plugin's own internal-database migrations — is guaranteed to have finished before any request reaches Datasette, including requests seen by plugin :ref:`asgi_wrapper <plugin_asgi_wrapper>` middleware. If a ``startup`` hook raises, ``AsgiLifespan`` sends ``lifespan.startup.failed`` with the exception message instead of hanging or crashing ambiguously, so the host can abort the boot cleanly.
- **First-request fallback** — an internal ``AsgiRunOnFirstRequest`` wrapper runs the same startup work as a safety net for hosts that never send ASGI lifespan events at all: some ASGI mounts, a bare ``app()`` embedded inside another framework, and :ref:`datasette.client <internals_datasette_client>` / test clients, which drive requests directly over ``httpx2.ASGITransport`` without ever emitting ``lifespan.startup``. It runs startup exactly once, the first time any non-lifespan scope arrives, guarded by a lock so that concurrent early requests can't run it twice.

All three paths call the same idempotent internal methods, so it is safe for more than one of them to fire — lifespan startup completing and then a first request arriving afterwards is a no-op the second time. A host that never sends lifespan events and never goes through the CLI degrades to first-request timing: startup runs on the first request instead of before it, exactly as Datasette always worked prior to this lifecycle guarantee. This is a deliberate fallback rather than a regression — see :ref:`internals_background_tasks` for how to opt out of launching background tasks (the ``--get`` CLI path) or drive startup and launch explicitly (tests, headless embedders).

.. _internals_background_tasks:

Background tasks
================

Datasette can supervise long-lived background work for plugins, such as polling for updates. Register work using :ref:`datasette_add_background_task` and use the returned :ref:`BackgroundTask <BackgroundTask>` handle to inspect or cancel it. See :ref:`datasette_lifecycle` for how background tasks fit into the application's startup and shutdown sequence.

Registering tasks
-----------------

Use :ref:`datasette_add_background_task` to register an async callable, typically from a :ref:`plugin_hook_startup` hook. The callable takes one argument, the ``Datasette`` instance. Tasks can also be registered later, including from a request handler.

Registration is separate from launch. Calling this from a ``startup`` hook — the common case — buffers the task; core launches every registered task once *all* ``startup`` hooks have completed, as described in :ref:`datasette_lifecycle`. Calling it after launch has already happened — for example from a request handler, to start a per-job task dynamically — starts the task immediately instead.

.. code-block:: python

    import asyncio
    from datasette import hookimpl


    async def poll_for_updates(datasette):
        while True:
            await do_one_poll(datasette)
            await asyncio.sleep(60)


    @hookimpl
    def startup(datasette):
        datasette.add_background_task(
            poll_for_updates, name="my-plugin-poller"
        )

Datasette supervises each registered task:

- Keeps the task alive.
- Logs exceptions other than ``asyncio.CancelledError``, with their tracebacks, to the ``datasette.background_tasks`` logger. The exception is recorded on the handle's ``.exception``, and its ``.state`` becomes ``crashed``.
- Cancels running tasks during shutdown and gives them five seconds to stop. See :ref:`datasette_lifecycle`.

Datasette remembers the 100 most recently finished tasks - those that completed, crashed or were cancelled - so they can be listed by ``/-/tasks``. Older finished tasks are forgotten, so it is safe to register a task for each job in a long-running process. A ``BackgroundTask`` handle that your plugin has kept continues to work after Datasette has forgotten the task, and the name of a forgotten task can be used again.

.. _internals_background_tasks_launch:

Launch matrix
-------------

Whether registered tasks actually launch depends on how the instance is being run:

.. list-table::
   :header-rows: 1

   * - Trigger
     - Launches registered tasks?
   * - ASGI lifespan (real server deployments)
     - Yes, after ``lifespan.startup`` completes
   * - First-request fallback (lifespan-less hosts)
     - Yes, on the first request — parity with the lifespan case
   * - ``datasette serve --get``
     - Never
   * - Tests / headless embedders
     - Only if you call :ref:`datasette_start_background_tasks` explicitly

``datasette --get`` never launches background tasks, even though its one-shot request flows through the same first-request fallback as everything else: it sets an internal flag before making that request specifically to suppress the launch, since a one-shot CLI invocation has no server loop left running afterwards to keep any launched tasks alive.

.. _internals_background_tasks_explicit:

Starting tasks explicitly
-------------------------

Call :ref:`datasette_start_background_tasks` to run startup (if it has not already run) and launch every task registered with :ref:`datasette_add_background_task`. This is the explicit equivalent of what happens automatically via ASGI lifespan or the first-request fallback in a served deployment — the entry point for tests and headless embedders (a cron-style CLI command that wants supervised background work without running a server) that need background tasks without going through either of those paths.

.. code-block:: python

    datasette = Datasette(memory=True)
    await datasette.start_background_tasks()

.. _BackgroundTask:

BackgroundTask objects
----------------------

:ref:`datasette_add_background_task` returns a ``BackgroundTask`` handle with the following attributes:

``.name`` - string
    The task's (unique) name.

``.state`` - string
    One of ``registered`` (added but not yet launched), ``running``, ``completed`` (returned cleanly), ``crashed`` (raised an exception) or ``cancelled``.

``.task`` - ``asyncio.Task`` or ``None``
    The underlying ``asyncio.Task``, once launched. ``None`` while still ``registered``.

``.exception`` - ``BaseException`` or ``None``
    The exception that crashed the task, if ``.state`` is ``crashed``.

``.started_at`` - string or ``None``
    ISO 8601 UTC timestamp of when the task was launched.

``.function`` - string
    The callable's dotted module and qualified name, for example ``my_plugin.jobs.poll_for_updates``.

``.cancel()``
    Cancel the task. If it has already launched, this cancels the underlying ``asyncio.Task`` — ``.state`` becomes ``cancelled`` once the cancellation is observed. If it has not launched yet, it is removed from the queue so it never runs.

This is also the shape of each entry returned by the ``/-/tasks`` JSON introspection endpoint — see :ref:`JsonDataView_tasks`.

.. _internals_permission_classes:

Permission classes and utilities
================================

.. _internals_permission_sql:

PermissionSQL class
-------------------

The ``PermissionSQL`` class is used by plugins to contribute SQL-based permission rules through the :ref:`plugin_hook_permission_resources_sql` hook. This enables efficient permission checking across multiple resources by leveraging SQLite's query engine.

.. code-block:: python

    from datasette.permissions import PermissionSQL


    @dataclass
    class PermissionSQL:
        source: str  # Plugin name for auditing
        sql: str  # SQL query returning permission rules
        params: Dict[str, Any]  # Parameters for the SQL query

**Attributes:**

``source`` - string
    An identifier for the source of these permission rules, typically the plugin name. This is used for debugging and auditing.

``sql`` - string
    A SQL query that returns permission rules. The query must return rows with the following columns:

    - ``parent`` (TEXT or NULL) - The parent resource identifier (e.g., database name)
    - ``child`` (TEXT or NULL) - The child resource identifier (e.g., table name)
    - ``allow`` (INTEGER) - 1 for allow, 0 for deny
    - ``reason`` (TEXT) - A human-readable explanation of why this permission was granted or denied

``params`` - dictionary
    A dictionary of parameters to bind into the SQL query. Parameter names should not include the ``:`` prefix.

.. _permission_sql_parameters:

Available SQL parameters
~~~~~~~~~~~~~~~~~~~~~~~~

When writing SQL for ``PermissionSQL``, the following parameters are automatically available:

``:actor`` - JSON string or NULL
    The full actor dictionary serialized as JSON. Use SQLite's ``json_extract()`` function to access fields:

    .. code-block:: sql

        json_extract(:actor, '$.role') = 'admin'
        json_extract(:actor, '$.team') = 'engineering'

``:actor_id`` - string or NULL
    The actor's ``id`` field, for simple equality comparisons:

    .. code-block:: sql

        :actor_id = 'alice'

``:action`` - string
    The action being checked (e.g., ``"view-table"``, ``"insert-row"``, ``"execute-sql"``).

**Example usage:**

Here's an example plugin that grants view-table permissions to users with an "analyst" role for tables in the "analytics" database:

.. code-block:: python

    from datasette import hookimpl
    from datasette.permissions import PermissionSQL


    @hookimpl
    def permission_resources_sql(datasette, actor, action):
        if action != "view-table":
            return None

        return PermissionSQL(
            source="my_analytics_plugin",
            sql="""
                SELECT 'analytics' AS parent,
                       NULL AS child,
                       1 AS allow,
                       'Analysts can view analytics database' AS reason
                WHERE json_extract(:actor, '$.role') = 'analyst'
                  AND :action = 'view-table'
            """,
            params={},
        )

A more complex example that uses custom parameters:

.. code-block:: python

    @hookimpl
    def permission_resources_sql(datasette, actor, action):
        if not actor:
            return None

        user_teams = actor.get("teams", [])

        return PermissionSQL(
            source="team_permissions_plugin",
            sql="""
                SELECT
                    team_database AS parent,
                    team_table AS child,
                    1 AS allow,
                    'User is member of team: ' || team_name AS reason
                FROM team_permissions
                WHERE user_id = :user_id
                  AND :action IN ('view-table', 'insert-row', 'update-row')
            """,
            params={"user_id": actor.get("id")},
        )

**Permission resolution rules:**

When multiple ``PermissionSQL`` objects return conflicting rules for the same resource, Datasette applies the following precedence:

1. **Specificity**: Child-level rules (with both ``parent`` and ``child``) override parent-level rules (with only ``parent``), which override root-level rules (with neither ``parent`` nor ``child``)
2. **Deny over allow**: At the same specificity level, deny (``allow=0``) takes precedence over allow (``allow=1``)
3. **Implicit deny**: If no rules match a resource, access is denied by default

.. _internals_database:

Database class
==============

Instances of the ``Database`` class can be used to execute queries against attached SQLite databases, and to run introspection against their schemas.

.. _database_constructor:

Database(ds, path=None, \*, is_mutable=True, is_memory=False, memory_name=None, mode=None, is_temp_disk=False)
--------------------------------------------------------------------------------------------------------------

The ``Database()`` constructor can be used by plugins, in conjunction with :ref:`datasette_add_database`, to create and register new databases.

The arguments are as follows:

``ds`` - :ref:`internals_datasette` (required)
    The Datasette instance you are attaching this database to.

``path`` - string
    Path to a SQLite database file on disk.

``is_mutable`` - boolean
    Set this to ``False`` to cause Datasette to open the file in immutable mode.

``is_memory`` - boolean
    Use this to create non-shared memory connections.

``memory_name`` - string or ``None``
    Use this to create a named in-memory database. Unlike regular memory databases these can be accessed by multiple threads and will persist an changes made to them for the lifetime of the Datasette server process.

``mode`` - string or ``None``
    The ``mode`` to use in the `SQLite URI <https://www.sqlite.org/uri.html>`__ when opening the file at ``path``. Use ``"rwc"`` to create the file if it does not exist yet. Every connection to the file is opened using this mode, including those used to run read queries. The default of ``None`` opens read connections as read-only, or as immutable if ``is_mutable`` is ``False``. This has no effect on in-memory databases.

``is_temp_disk`` - boolean
    Set this to ``True`` to create a temporary file-backed database. This creates a SQLite database in a temporary file on disk (using Python's ``tempfile.mkstemp()``) with WAL mode enabled for better concurrent read/write performance. The temporary file is automatically cleaned up when the database is closed or when the process exits.

    Unlike named in-memory databases (``memory_name``), temporary disk databases support concurrent readers and writers without locking errors, because WAL mode allows readers and writers to operate simultaneously. This makes them suitable for use cases like the internal database where concurrent access is common.

    When ``is_temp_disk=True``, the ``path``, ``is_mutable``, and ``mode`` parameters are set automatically and should not be provided.

The first argument is the ``datasette`` instance you are attaching to and the second is the ``path``. Every other argument is optional and must be passed as a keyword argument:

.. code-block:: python

    from datasette.database import Database

    db = datasette.add_database(
        Database(
            datasette, "/path/to/data.db", is_mutable=False
        )
    )

.. _database_hash:

db.hash
-------

If the database was opened in immutable mode, this property returns the 64 character SHA-256 hash of the database contents as a string. Otherwise it returns ``None``.

.. _database_execute:

await db.execute(sql, ...)
--------------------------

Executes a SQL query against the database and returns the resulting rows (see :ref:`database_results`).

``sql`` - string (required)
    The SQL query to execute. This can include ``?`` or ``:named`` parameters.

``params`` - list or dict
    A list or dictionary of values to use for the parameters. List for ``?``, dictionary for ``:named``.

``truncate`` - boolean
    Should the rows returned by the query be truncated at the maximum page size? Defaults to ``True``, set this to ``False`` to disable truncation.

``custom_time_limit`` - integer ms
    A custom time limit for this query, used instead of the :ref:`setting_sql_time_limit_ms` setting. This can be lower or higher than that setting. If a query takes longer than this it will be terminated early and raise a ``datasette.database.QueryInterrupted`` exception. Do not pass a value from an untrusted source without capping it first using :ref:`datasette.capped_time_limit_ms() <datasette_capped_time_limit_ms>`, as Datasette does for the ``?_timelimit=`` query string argument.

``page_size`` - integer
    The page size of a paginated query, which fetches one more row than this to find out if there is a next page. If this is the same as :ref:`setting_max_returned_rows`, a truncated query returns that extra row. Without it, a truncated query returns at most ``max_returned_rows`` rows.

``log_sql_errors`` - boolean
    Should any SQL errors be logged to the console in addition to being raised as an error? Defaults to ``True``.

.. _database_results:

Results
-------

The ``db.execute()`` method returns a single ``Results`` object. This can be used to access the rows returned by the query.

Iterating over a ``Results`` object will yield :ref:`Row objects <internals_row>`. Each of these can be treated as a tuple or can be accessed using ``row["column"]`` syntax:

.. code-block:: python

    info = []
    results = await db.execute("select name from sqlite_master")
    for row in results:
        info.append(row["name"])

The ``Results`` object also has the following properties and methods:

``.truncated`` - boolean
    Indicates if this query was truncated - if it returned more results than the specified ``page_size``. If this is true then the results object will only provide access to the first ``page_size`` rows in the query result. You can disable truncation by passing ``truncate=False`` to the ``db.query()`` method.

``.columns`` - :ref:`Columns <internals_row_columns>`
    The columns returned by the query. ``results.columns.names`` is a tuple of the column names. Every row in ``.rows`` shares this same object as its ``row.columns``.

``.rows`` - list of :ref:`Row <internals_row>`
    This property provides direct access to the list of rows returned by the database. You can access specific rows by index using ``results.rows[0]``.

``.with_columns(columns)`` - ``Results``
    Returns a copy of these results that uses a different :ref:`Columns <internals_row_columns>` object. Datasette uses this on table and row pages to attach the details of the table's columns to the rows.

``.dicts()`` - list of ``dict``
    This method returns a list of Python dictionaries, one for each row.

``.first()`` - row or None
    Returns the first row in the results, or ``None`` if no rows were returned.

``.single_value()``
    Returns the value of the first column of the first row of results - but only if the query returned a single row with a single column. Raises a ``datasette.database.MultipleValues`` exception otherwise.

``.__len__()``
    Calling ``len(results)`` returns the (truncated) number of returned results.

.. _internals_row:

Row
---

Datasette represents each row returned by a query as a ``datasette.Row`` object. These are returned by :ref:`db.execute() <database_execute>` and passed to plugin hooks such as :ref:`render_cell() <plugin_hook_render_cell>`.

``Row`` is not specific to SQLite. It describes the row in terms that apply to any database, so code written against it does not depend on the ``sqlite3`` module.

Values can be read by column name or by position, and a row behaves as a sequence of its values:

.. code-block:: python

    row = (
        await db.execute("select id, name from dogs")
    ).first()
    row["name"]  # By column name
    row[1]  # By position
    id, name = row  # Iterating yields the values
    len(row)
    "Cleo" in row  # True if any value equals "Cleo"
    dict(row)  # {"id": 1, "name": "Cleo"}

``row["column"]`` raises a ``KeyError`` if there is no column with that name, and ``row[5]`` raises an ``IndexError`` if there are not that many values. Column names are case-sensitive. If a query returns two columns with the same name, ``row["name"]`` returns the first and both are available by position.

Rows are immutable, and two rows are equal if they have the same values and the same column names.

``row.keys()`` - list of strings
    The names of the columns.

``row.columns`` - :ref:`Columns <internals_row_columns>`
    The columns for this row. Every row from the same query shares the same object.

``row.labels`` - dictionary
    A read-only dictionary of labels for the foreign keys in this row that Datasette has resolved, mapping the column name to the label of the row it refers to. The value in the row itself is always the stored key.

    A column is only included if a label was found, so ``"owner_id" in row.labels`` tells you whether that foreign key was resolved for this row. The dictionary is empty for rows returned by ``db.execute()``. Datasette adds labels on table and row pages, see :ref:`expand_foreign_keys`.

``Row.from_dict(d, labels=None)`` - ``Row``
    Builds a row from a ``{column_name: value}`` dictionary, with an optional ``{column_name: label}`` dictionary of labels. Use this to construct rows in the tests for a plugin.

.. _internals_row_columns:

Columns and Column
~~~~~~~~~~~~~~~~~~

``datasette.Columns`` is an immutable sequence of ``datasette.Column`` objects. It is used for the columns in a set of results, and :ref:`db.table_column_details() <database_table_column_details>` returns one describing the columns of a table.

.. code-block:: python

    columns = results.columns
    columns.names  # ("id", "name")
    columns[0]  # Column(name="id", ...)
    columns["name"]  # Column(name="name", ...)
    "name" in columns  # True
    for column in columns:
        print(column.name, column.type)

``columns.names`` - tuple of strings
    The names of the columns.

Each ``Column`` has the following attributes. Only ``name`` is always available. The others describe a column of a table, and are ``None`` for the columns of an arbitrary SQL query. Datasette fills them in on table and row pages.

``column.name`` - string
    The name of the column.

``column.type`` - string or None
    The type the column was declared with, exactly as the database reports it, for example ``INTEGER`` or ``varchar(30)``. ``None`` if the column was declared without a type.

    This is separate from the :ref:`column types <datasette_column_types>` that Datasette itself can assign to a column. It describes the column, not the values in it: SQLite will store a string in a column declared as ``INTEGER``. SQLite accepts any name as a declared type, and the capitalization of the string can differ between SQLite versions, with older versions reporting ``integer`` where newer versions report ``INTEGER``.

``column.notnull`` - integer or None
    ``1`` if the column has a ``NOT NULL`` constraint, otherwise ``0``.

``column.default_value`` - string or None
    The default value for the column, as a SQL expression. ``None`` if it has no default.

``column.pk_position`` - integer or None
    The position of the column in the primary key of its table, starting at ``1``, or ``0`` if it is not part of the primary key. A table with a compound primary key has columns with positions ``1``, ``2`` and so on.

``column.hidden`` - boolean or None
    ``True`` for a hidden column of a virtual table, such as the column an FTS table names after itself. Hidden columns are not returned by ``select *``. Always ``False`` on versions of SQLite before 3.26, which do not report them.

``column.generated`` - string or None
    ``"virtual"`` or ``"stored"`` if this is a `generated column <https://www.sqlite.org/gencol.html>`__, otherwise ``None``. A generated column cannot be written to.

.. _database_execute_fn:

await db.execute_fn(fn)
-----------------------

Executes a given callback function against a read-only database connection running in a thread. The function will be passed a SQLite connection, and the return value from the function will be returned by the ``await``.

Example usage:

.. code-block:: python

    def get_version(conn):
        return conn.execute(
            "select sqlite_version()"
        ).fetchall()[0][0]


    version = await db.execute_fn(get_version)

Rows fetched from this connection are :ref:`Row <internals_row>` objects, the same as those returned by ``db.execute()``.

The call is traced as a ``db.query`` OpenTelemetry span carrying ``datasette.callback`` (the function's qualified name) rather than ``db.query.text``, since the SQL is whatever the function chooses to run - see :ref:`internals_telemetry`. Passing a named function gives the span a readable identity; a lambda reports ``<lambda>``.

.. _database_execute_write:

await db.execute_write(sql, params=None, \*, block=True, request=None, return_all=False, returning_limit=10, transaction=True, time_limit_ms=2000)
--------------------------------------------------------------------------------------------------------------------------------------------------

SQLite only allows one database connection to write at a time. Datasette handles this for you by maintaining a queue of writes to be executed against a given database. Plugins can submit write operations to this queue and they will be executed in the order in which they are received.

This method can be used to queue up a non-SELECT SQL query to be executed against a single write connection to the database.

You can pass additional SQL parameters as a tuple or dictionary.

The optional ``request=`` argument is used internally by Datasette to pass request context to :ref:`write_wrapper plugin hooks <plugin_hook_write_wrapper>`.

The method will block until the operation is completed, and the return value will be an ``ExecuteWriteResult`` object. This imitates a subset of the ``sqlite3.Cursor`` object:

``.rowcount``
    The number of rows modified by the statement, or ``-1`` if that number is unavailable.

``.lastrowid``
    The row ID of the last modified row, as returned by ``sqlite3.Cursor.lastrowid``.

``.description``
    The same column metadata exposed by Python's `sqlite3.Cursor.description <https://docs.python.org/3/library/sqlite3.html#sqlite3.Cursor.description>`__: one tuple per returned column, or ``None`` if the statement does not return rows.

``.truncated``
    ``True`` if the statement returned more rows than ``returning_limit``.

``.fetchall()``
    Returns any rows buffered by Datasette from the statement, such as rows from SQLite's ``RETURNING`` clause, as a list of :ref:`Row <internals_row>` objects. This may be limited by ``returning_limit`` unless ``return_all=True`` was used. This method empties the buffer, so calling it again will return an empty list.

SQLite statements using ``RETURNING`` must have their rows consumed before the transaction can commit. Datasette will fetch up to ``returning_limit + 1`` rows before committing, store up to ``returning_limit`` rows on the result object and set ``.truncated`` if there were more. The default ``returning_limit`` is ``10``.

When ``.truncated`` is ``True``, ``.rowcount`` will be ``-1``. SQLite only reports the final row count for a ``RETURNING`` statement after every returned row has been fetched, and Datasette has deliberately stopped fetching rows after ``returning_limit`` to avoid buffering a potentially large result in memory.

If you need to retrieve every row returned by a statement, pass ``return_all=True``. This will buffer all returned rows in memory before committing.

If you pass ``block=False`` this behavior changes to "fire and forget" - queries will be added to the write queue and executed in a separate thread while your code can continue to do other things. The method will return a UUID representing the queued task.

Each call to ``execute_write()`` will be executed inside a transaction. Pass
``transaction=False`` for statements such as ``VACUUM`` that cannot run inside
a transaction.

Write statements have a default time limit of 2,000ms. Pass a different value
using ``time_limit_ms=`` or use ``time_limit_ms=None`` to allow the statement to
run without a time limit.

This write limit is independent of the ``sql_time_limit_ms`` setting used for
read queries. Changing that setting does not change the default write limit.

.. _database_execute_write_script:

await db.execute_write_script(sql, \*, block=True)
--------------------------------------------------

Like ``execute_write()`` but can be used to send multiple SQL statements in a single string separated by semicolons, using the ``sqlite3`` `conn.executescript() <https://docs.python.org/3/library/sqlite3.html#sqlite3.Cursor.executescript>`__ method.

Each call to ``execute_write_script()`` will be executed inside a transaction.

.. _database_execute_write_many:

await db.execute_write_many(sql, params_seq, \*, block=True)
------------------------------------------------------------

Like ``execute_write()`` but uses the ``sqlite3`` `conn.executemany() <https://docs.python.org/3/library/sqlite3.html#sqlite3.Cursor.executemany>`__ method. This will efficiently execute the same SQL statement against each of the parameters in the ``params_seq`` iterator, for example:

.. code-block:: python

    await db.execute_write_many(
        "insert into characters (id, name) values (?, ?)",
        [(1, "Melanie"), (2, "Selma"), (2, "Viktor")],
    )

Each call to ``execute_write_many()`` will be executed inside a transaction.

.. _database_execute_write_fn:

await db.execute_write_fn(fn, \*, block=True, transaction=True)
---------------------------------------------------------------

This method works like ``.execute_write()``, but instead of a SQL statement you give it a callable Python function. Your function will be queued up and then called when the write connection is available, passing that connection as the argument to the function.

The function can then perform multiple actions, safe in the knowledge that it has exclusive access to the single writable connection for as long as it is executing.

Rows fetched from this connection are :ref:`Row <internals_row>` objects.

Like ``execute_fn()``, the call is traced as a ``db.query`` OpenTelemetry span carrying ``datasette.callback`` rather than ``db.query.text``, above the write-queue spans - see :ref:`internals_telemetry`. A named function gives the span a readable identity; a lambda reports ``<lambda>``.

.. warning::

    ``fn`` needs to be a regular function, not an ``async def`` function.

For example:

.. code-block:: python

    def delete_and_return_count(conn):
        conn.execute("delete from some_table where id > 5")
        return conn.execute(
            "select count(*) from some_table"
        ).fetchone()[0]


    try:
        num_rows_left = await database.execute_write_fn(
            delete_and_return_count
        )
    except Exception as e:
        print("An error occurred:", e)

Your function can optionally accept a ``track_event`` parameter in addition to ``conn``.  If it does, it will be passed a callable that can be used to queue events for dispatch after the write transaction commits successfully.  Events queued this way are discarded if the write raises an exception.

.. code-block:: python

    from datasette.events import AlterTableEvent


    def my_write(conn, track_event):
        before_schema = conn.execute(
            "select sql from sqlite_master where name = 'my_table'"
        ).fetchone()[0]
        conn.execute(
            "alter table my_table add column new_col text"
        )
        after_schema = conn.execute(
            "select sql from sqlite_master where name = 'my_table'"
        ).fetchone()[0]
        track_event(
            AlterTableEvent(
                actor=None,
                database="mydb",
                table="my_table",
                before_schema=before_schema,
                after_schema=after_schema,
            )
        )


    await database.execute_write_fn(my_write)

The value returned from ``await database.execute_write_fn(...)`` will be the return value from your function.

If your function raises an exception that exception will be propagated up to the ``await`` line.

By default Datasette manages the transaction. For nested transactions, use `sqlite_utils.Database(conn).atomic() <https://sqlite-utils.datasette.io/en/stable/python-api.html#grouping-changes-with-db-atomic>`__. Pass ``transaction=False`` to manage transactions yourself.

For example, archive an article and record the change in an audit log:

.. code-block:: python

    import sqlite_utils


    def archive_article(conn):
        db = sqlite_utils.Database(conn)
        with db.atomic():
            db["articles"].update(1, {"archived": True})
            db["audit_log"].insert(
                {"article_id": 1, "action": "archive"}
            )


    await database.execute_write_fn(archive_article)

If you specify ``block=False`` the method becomes fire-and-forget, queueing your function to be executed and then allowing your code after the call to ``.execute_write_fn()`` to continue running while the underlying thread waits for an opportunity to run your function. A UUID representing the queued task will be returned. Any exceptions in your code will be silently swallowed.

.. _database_execute_isolated_fn:

await db.execute_isolated_fn(fn)
--------------------------------

This method works is similar to :ref:`execute_write_fn() <database_execute_write_fn>` but executes the provided function in an entirely isolated SQLite connection, which is opened, used and then closed again in a single call to this method.

The :ref:`prepare_connection() <plugin_hook_prepare_connection>` plugin hook is not executed against this connection, and Datasette does not configure it in any other way. Rows fetched from it are plain tuples, not :ref:`Row <internals_row>` objects.

This allows plugins to execute database operations that might conflict with how database connections are usually configured. For example, running a ``VACUUM`` operation while bypassing any restrictions placed by the `datasette-sqlite-authorizer <https://github.com/datasette/datasette-sqlite-authorizer>`__ plugin.

Running ``VACUUM`` using this method also ensures it won't trigger incorrect :class:`~datasette.events.RenameTableEvent` events, since ``execute_isolated_fn()`` does not trigger the Datasette mechanism that detects renamed tables in a way that can be confused by a ``VACUUM``.

Plugins can also use this method to load potentially dangerous SQLite extensions, use them to perform an operation and then have them safely unloaded at the end of the call, without risk of exposing them to other connections.

Functions run using ``execute_isolated_fn()`` share the same queue as ``execute_write_fn()``, which guarantees that no writes can be executed at the same time as the isolated function is executing.

The return value of the function will be returned by this method. Any exceptions raised by the function will be raised out of the ``await`` line as well.

.. _database_close:

db.close()
----------

Release all resources held by this ``Database`` instance. This shuts down the background write thread (if one was started by a previous call to :ref:`database_execute_write_fn` or similar), closes the write connection, and closes any cached read connections.

After ``db.close()`` has been called, any further call to :ref:`database_execute`, :ref:`database_execute_fn`, :ref:`database_execute_write`, :ref:`database_execute_write_fn`, :ref:`database_execute_write_many`, :ref:`database_execute_write_script` or :ref:`database_execute_isolated_fn` will raise a ``datasette.database.DatasetteClosedError`` exception.

``close()`` is idempotent — calling it a second time is a no-op. It is one-way: a closed ``Database`` cannot be reopened.

.. _internals_database_introspection:

Database introspection
----------------------

The ``Database`` class also provides properties and methods for introspecting the database.

``db.name`` - string
    The name of the database - usually the filename without the ``.db`` prefix.

``db.size`` - integer
    The size of the database file in bytes. 0 for ``:memory:`` databases.

``db.mtime_ns`` - integer or None
    The last modification time of the database file in nanoseconds since the epoch. ``None`` for ``:memory:`` databases.

``db.is_mutable`` - boolean
    Is this database mutable, and allowed to accept writes?

``db.is_memory`` - boolean
    Is this database an in-memory database?

``db.is_temp_disk`` - boolean
    Is this database a temporary file-backed database? See :ref:`database_constructor` for details. Temporary disk databases report ``hash`` as ``None`` but have real values for ``size`` and ``mtime_ns`` since they are backed by a file on disk.

``await db.attached_databases()`` - list of named tuples
    Returns a list of additional databases that have been connected to this database using the SQLite ATTACH command. Each named tuple has fields ``seq``, ``name`` and ``file``.

``await db.table_exists(table)`` - boolean
    Check if a table called ``table`` exists.

``await db.view_exists(view)`` - boolean
    Check if a view called ``view`` exists.

``await db.table_names()`` - list of strings
    List of names of tables in the database.

``await db.view_names()`` - list of strings
    List of names of views in the database.

``await db.table_columns(table)`` - list of strings
    Names of columns in a specific table.

.. _database_table_column_details:

``await db.table_column_details(table)`` - :ref:`Columns <internals_row_columns>`
    Full details of the columns in a specific table or view, as a ``Columns`` object containing a ``datasette.Column`` for each one. Each has ``name``, ``type``, ``notnull``, ``default_value``, ``pk_position``, ``hidden`` and ``generated`` attributes, described in :ref:`internals_row_columns`. ``columns["name"]`` looks up a column by name.

``await db.primary_keys(table)`` - list of strings
    Names of the columns that are part of the primary key for this table.

``await db.fts_table(table)`` - string or None
    The name of the FTS table associated with this table, if one exists.

``await db.label_column_for_table(table)`` - string or None
    The label column that is associated with this table - either saved using :ref:`datasette_set_label_column`, set using the ``"label_column"`` key in configuration or automatically detected, see :ref:`table_configuration_label_column`. ``None`` if the table has no label column, or if its label is a :ref:`label template <table_configuration_label_template>` that combines several columns - use ``table_label()`` for those.

.. _database_table_label:

``await db.table_label(table, ignore_saved=False)`` - ``TableLabel`` or None
    How the rows of this table are labelled, or ``None`` if they have no label. ``ignore_saved=True`` returns the label the table would use without a label saved using :ref:`datasette_set_label_column`. A ``datasette.labels.TableLabel`` has these properties and methods:

    ``.column`` - string or None
        The label column, or ``None`` if the label is a template.
    ``.template`` - string or None
        The label template, such as ``"{app_label}: {model}"``, or ``None`` if the label is a single column.
    ``.columns`` - list of strings
        The columns the label uses.
    ``.source`` - string
        ``"saved"``, ``"configured"`` or ``"detected"``.
    ``.sql(alias=None)`` - string
        A SQL expression for the label, which can be used in a ``select`` against the table. ``alias`` is the table alias to qualify its columns with.
    ``.render(row)`` - string or None
        The label of a row, which can be a dictionary, as text. ``None`` if the row has no label.

``await db.label_sql_for_table(table, alias=None)`` - string or None
    A SQL expression for the label of each row of this table, or ``None`` if it has no label. For a single column label that is the escaped column name, and for a :ref:`label template <table_configuration_label_template>` it builds the label text from the template's columns. Use it as it is in a ``select`` against the table, without quoting it as a column name. ``alias`` is the table alias to qualify its columns with:

    .. code-block:: python

        label_sql = await db.label_sql_for_table(
            "django_content_type", alias="t"
        )
        if label_sql:
            results = await db.execute(
                f"select t.id, {label_sql} as label "
                "from django_content_type t where t.id = ?",
                [3],
            )

``await db.detected_label_column(table)`` - string or None
    The label column that Datasette detects for this table, ignoring any saved or configured label column.

``await db.foreign_keys_for_table(table)`` - list of dictionaries
    Details of columns in this table which are foreign keys to other tables. A list of dictionaries where each dictionary is shaped like this: ``{"column": string, "other_table": string, "other_column": string}``.

``await db.hidden_table_names()`` - list of strings
    List of tables which Datasette "hides" by default - usually these are tables associated with SQLite's full-text search feature, the SpatiaLite extension or tables hidden using the :ref:`table_configuration_hidden` feature.

``await db.get_table_definition(table)`` - string
    Returns the SQL definition for the table - the ``CREATE TABLE`` statement and any associated ``CREATE INDEX`` statements.

``await db.get_view_definition(view)`` - string
    Returns the SQL definition of the named view.

``await db.get_all_foreign_keys()`` - dictionary
    Dictionary representing both incoming and outgoing foreign keys for every table in this database. Each key is a table name that points to a dictionary with two keys, ``"incoming"`` and ``"outgoing"``, each of which is a list of dictionaries with keys ``"column"``, ``"other_table"`` and ``"other_column"``. For example:

    .. code-block:: json

        {
          "documents": {
            "incoming": [
              {
                "other_table": "pages",
                "column": "id",
                "other_column": "document_id"
              }
            ],
            "outgoing": []
          },
          "pages": {
            "incoming": [
              {
                "other_table": "organization_pages",
                "column": "id",
                "other_column": "page_id"
              }
            ],
            "outgoing": [
              {
                "other_table": "documents",
                "column": "document_id",
                "other_column": "id"
              }
            ]
          },
          "organization": {
            "incoming": [
              {
                "other_table": "organization_pages",
                "column": "id",
                "other_column": "organization_id"
              }
            ],
            "outgoing": []
          },
          "organization_pages": {
            "incoming": [],
            "outgoing": [
              {
                "other_table": "pages",
                "column": "page_id",
                "other_column": "id"
              },
              {
                "other_table": "organization",
                "column": "organization_id",
                "other_column": "id"
              }
            ]
          }
        }

.. _internals_telemetry:

OpenTelemetry
=============

Datasette uses the `opentelemetry-api <https://pypi.org/project/opentelemetry-api/>`__ library to provide `OpenTelemetry <https://opentelemetry.io>`__ traces and metrics for Datasette applications.

Datasette emits telemetry under the ``datasette`` instrumentation scope. To enable tracing, run Datasette under the ``opentelemetry-instrument`` agent.

Plugins can emit their own spans and metrics alongside these, using the same registry classes and test helpers core uses - see :ref:`plugin_telemetry`.

.. _internals_telemetry_turning_on:

Turning tracing on
------------------

Install an OpenTelemetry SDK, an exporter and the instrumentation agent, then launch Datasette through ``opentelemetry-instrument``:

.. code-block:: bash

    pip install opentelemetry-distro opentelemetry-exporter-otlp

    OTEL_SERVICE_NAME=datasette \
    OTEL_METRICS_EXPORTER=console \
    OTEL_LOGS_EXPORTER=console \
    OTEL_TRACES_EXPORTER=console \
      opentelemetry-instrument datasette mydb.db

Or using ``uv run``:

.. code-block:: bash

    OTEL_SERVICE_NAME=datasette \
    OTEL_METRICS_EXPORTER=console \
    OTEL_LOGS_EXPORTER=console \
    OTEL_TRACES_EXPORTER=console \
    uv run \
      --with opentelemetry-distro \
      --with opentelemetry-exporter-otlp \
      opentelemetry-instrument datasette mydb.db

This will output pretty-printed JSON telemetry to your console, representing requests and database queries executed by Datasette.

To use an exporter endpoint, set ``OTEL_EXPORTER_OTLP_ENDPOINT`` to a URL, set ``OTEL_TRACES_EXPORTER`` to ``otlp``, and set the other exporters to ``none``:

.. code-block:: bash

    OTEL_SERVICE_NAME=datasette \
    OTEL_EXPORTER_OTLP_ENDPOINT=http://localhost:4317 \
    OTEL_METRICS_EXPORTER=none \
    OTEL_LOGS_EXPORTER=none \
    OTEL_TRACES_EXPORTER=otlp \
      opentelemetry-instrument datasette mydb.db

On macOS one easy option for a port 4317 OTLP endpoint is `otel-tui <https://github.com/ymtdzzz/otel-tui>`__:

.. code-block:: bash

    brew install ymtdzzz/tap/otel-tui
    otel-tui

Traces sent to port 4317 by Datasette will now display in a TUI in your terminal.

A few things catch people out:

- **You must use "opentelemetry-instrument datasette"**. Running just ``OTEL_TRACES_EXPORTER=console datasette mydb.db`` produces no telemetry.
- **Spans do not appear immediately.** The SDK's default ``BatchSpanProcessor`` flushes on a timer, every 5 seconds. Either wait, or stop the process - shutdown triggers a final flush - or set ``OTEL_BSP_SCHEDULE_DELAY=1000`` while you are experimenting.
- **Always set** ``OTEL_SERVICE_NAME``. Without it the SDK's default resource reports a ``service.name`` of ``unknown_service``, and your traces will be filed under that instead of under a name you can search for.

.. _internals_telemetry_requests:

Span reference
--------------

Datasette emits six spans. One covers the HTTP request, and is the root everything else raised while serving that request hangs from. Four describe the database layer - one per query, one for the work that query does inside a SQL worker thread, and two more for the write queue. The sixth covers startup. Attribute names use the ``datasette.*`` prefix for Datasette-specific data, alongside standard OpenTelemetry attributes such as ``db.system``.

A request to a table page produces a span named, in full::

    GET /(?P<database>[^\/\.]+)/(?P<table>[^\/\.]+)(\.(?P<format>\w+))?$

.. [[[cog
    from telemetry_doc import spans
    spans(cog)
.. ]]]

``{http.request.method} {http.route}``
    One span per HTTP request, containing spans from plugin middleware and database operations. Named for the HTTP method and matched route, or just the method if no route matches. Incoming ``traceparent`` headers are extracted using the global propagator to continue the caller's trace. Incoming ``baggage`` is not propagated into plugin or downstream context in this release. Set ``OTEL_PROPAGATORS=none`` to disable extraction. For public instances, strip trace context headers at your proxy if callers should not supply trace context.

    Kind: ``SERVER``.

    Attributes:

    - ``http.request.method`` - The HTTP request method. Methods outside the nine defined by RFC 9110 and RFC 5789 are recorded as ``_OTHER``.
    - ``http.route`` *(optional)* - The regular expression for the matched route, for example ``/(?P<database>[^\/\.]+)/(?P<table>[^\/\.]+)(\.(?P<format>\w+))?$`` for a table page. Use this attribute to group requests by route. Omitted when no route matches.
    - ``url.path`` - The URL path, excluding the query string.
    - ``url.scheme`` - ``http`` or ``https``.
    - ``server.address`` *(optional)* - The ``Host`` header, including any ``:port`` suffix. This value is supplied by the client.
    - ``user_agent.original`` *(optional)* - The ``User-Agent`` header, verbatim. Omitted if the client sent none.
    - ``http.response.status_code`` *(optional)* - The HTTP response status code. Omitted if no response was started.
    - ``error.type`` *(optional)* - The exception class name for a failed operation. On HTTP spans, also set to the status code as a string for 5xx responses. A 4xx response alone does not set this attribute or an error status.
    - ``datasette.internal_client`` *(optional)* - ``True`` for requests made through ``datasette.client``. Calls made inside another request produce a nested ``SERVER`` span. Filter on this attribute to exclude internal requests from request counts. Omitted for requests received over the network.

``db.query``
    A SQL operation, including time spent queued for a worker thread. For ``block=False`` writes, the span ends after the write is queued. Callback methods record ``datasette.callback`` in place of ``db.query.text``.

    Kind: ``CLIENT``.

    Attributes:

    - ``db.system`` - Always ``sqlite``.
    - ``db.namespace`` - Name of the database being queried.
    - ``db.query.text`` *(optional)* - The SQL, truncated to 2048 characters. Bound parameter values are not recorded. For callback methods, ``datasette.callback`` is recorded instead.
    - ``datasette.callback`` *(optional)* - The qualified name of the Python callable passed to ``execute_fn()``, ``execute_write_fn()`` or ``execute_isolated_fn()``, for example ``TableInsertView.post.<locals>.insert_or_upsert_rows``. Set instead of ``db.query.text``. Lambdas appear as ``<lambda>``; use a named function for a more descriptive span.
    - ``db.operation.name`` *(optional)* - The statement's leading keyword, such as ``SELECT``, ``INSERT`` or ``CREATE``, if it matches the supported allowlist. Statements beginning with a common table expression report ``WITH``. Omitted for unrecognized keywords and ``execute_write_script()``.
    - ``datasette.param_count`` *(optional)* - Number of bound parameters. Recorded instead of the values themselves.
    - ``datasette.param_sets`` *(optional)* - Number of parameter sets consumed by ``execute_write_many()``. The parameter values are not recorded.
    - ``datasette.time_limit_ms`` *(optional)* - Time limit applied to the read query, in milliseconds: :ref:`setting_sql_time_limit_ms` or the ``custom_time_limit`` passed by the caller.
    - ``datasette.rows_returned`` *(optional)* - Number of rows returned by a successful read query.
    - ``datasette.truncated`` *(optional)* - True if the result was cut short by :ref:`setting_max_returned_rows`.
    - ``datasette.interrupted`` *(optional)* - True if the query exceeded its time limit. The span status is set to ``ERROR`` unless the caller used a ``custom_time_limit`` shorter than :ref:`setting_sql_time_limit_ms`, in which case the status is left unset.
    - ``datasette.sql_error_suppressed`` *(optional)* - True for a non-timeout SQL error with ``log_sql_errors=False``. The exception is still raised, but the span status is left unset.
    - ``datasette.executescript`` *(optional)* - True for ``execute_write_script()``, which runs multiple statements.
    - ``datasette.executemany`` *(optional)* - True for ``execute_write_many()``, which runs one statement against many parameter sets.

``db.query.execute``
    The read executing inside a SQL worker thread. Child of ``db.query``; the gap between the two is time spent waiting for a thread.

    No attributes.

``db.write.queue_wait``
    Time a write spent waiting in its database's write queue. For ``block=True``, this is a child of ``db.query``. For ``block=False``, it is a root span linked to the span that queued the write, since the write can outlive that request.

    No attributes.

``db.write.execute``
    The write executing on the write thread. For ``block=True``, this is a child of ``db.query``. For ``block=False``, it is a root span linked to the span that queued the write.

    Attributes:

    - ``datasette.isolated_connection`` - True if the write ran on its own connection rather than the shared write connection.
    - ``datasette.transaction`` - False for statements such as ``VACUUM`` that cannot run inside a transaction.

``datasette.startup``
    Startup work performed by ``invoke_startup()``, including registration hooks, schema catalog updates, saved queries, column type configuration and the ``startup`` hook. Runs during instance startup, either before serving requests or as part of the first request.

    No attributes.

.. [[[end]]]

.. _internals_telemetry_metrics:

Metric reference
----------------

Spans describe events; metrics describe levels and rates. Metrics can be used to answer questions like "Am I saturating my :ref:`setting_num_sql_threads` threads right now?". Trace sampling drops a portion of traces but does not drop any metrics.

Datasette configures duration histograms in **seconds**. OpenTelemetry's default boundaries are tuned for milliseconds but these would file every SQLite query into a single bucket, making quantile queries meaningless.

This reference is also generated from ``datasette/telemetry_registry.py``:

.. [[[cog
    from telemetry_doc import metrics
    metrics(cog)
.. ]]]

``db.client.operation.duration``
    Histogram, unit ``s``. Duration of a SQL operation, including callback-based calls such as ``execute_fn()``. For ``block=False`` writes, measures enqueue time.

    Bucket boundaries: ``0.0001``, ``0.0005``, ``0.001``, ``0.005``, ``0.01``, ``0.05``, ``0.1``, ``0.5``, ``1``, ``5``, ``10``.

    Attributes:

    - ``db.system`` - Always ``sqlite``.
    - ``db.namespace`` - Name of the database being queried.
    - ``datasette.operation`` - Whether the operation was a read or a write. One of: ``read``, ``write``.
    - ``error.type`` *(optional)* - The exception class name for a failed operation. On HTTP spans, also set to the status code as a string for 5xx responses. A 4xx response alone does not set this attribute or an error status.

``datasette.write.queue_wait``
    Histogram, unit ``s``. Time each write waited in its database's write queue.

    Bucket boundaries: ``0.0001``, ``0.0005``, ``0.001``, ``0.005``, ``0.01``, ``0.05``, ``0.1``, ``0.5``, ``1``, ``5``, ``10``.

    Attributes:

    - ``db.namespace`` - Name of the database being queried.

``datasette.sql.queries.interrupted``
    Counter, unit ``{query}``. Queries cancelled for exceeding :ref:`setting_sql_time_limit_ms`. A rising rate can indicate that queries need optimization or a higher time limit. Caller-selected timeouts shorter than this limit, such as those used for facet suggestion, are excluded.

    Attributes:

    - ``db.namespace`` - Name of the database being queried.

``datasette.sql.threads.limit``
    Observable gauge, unit ``{thread}``. Maximum concurrent read queries, configured by :ref:`setting_num_sql_threads`. Not reported when ``num_sql_threads`` is ``0``.

    No attributes.

``datasette.sql.threads.queue_depth``
    Observable gauge, unit ``{query}``. Read queries waiting for a free SQL thread. Sustained values above zero indicate a saturated read pool.

    No attributes.

``datasette.sql.queries.pending``
    Observable gauge, unit ``{query}``. Read queries submitted to the pool and not yet complete. Sum across databases and compare with ``datasette.sql.threads.limit`` to assess pool usage.

    Attributes:

    - ``db.namespace`` - Name of the database being queried.

``datasette.write.queue_depth``
    Observable gauge, unit ``{write}``. Writes waiting for a database's single write thread. Increasing ``num_sql_threads`` does not increase write concurrency. Not reported for databases that have never been written to.

    Attributes:

    - ``db.namespace`` - Name of the database being queried.

``datasette.connections.open``
    Observable gauge, unit ``{connection}``. Open SQLite connections managed by Datasette.

    Attributes:

    - ``db.namespace`` - Name of the database being queried.

.. [[[end]]]

Exemplars
~~~~~~~~~

An OpenTelemetry `exemplar <https://opentelemetry.io/docs/specs/otel/metrics/data-model/#exemplars>`__ attaches a trace ID and span ID to one sample backing a histogram measurement. Where a spike in ``db.client.operation.duration`` alone tells you "queries were slow sometime in this minute", the exemplar attached to one of the samples in that spike gives you the trace ID of an actual slow query to open:

.. code-block:: text

    db.client.operation.duration count=4
      exemplars: 4
        value=0.001564s trace_id=ddfaf45fd4e14913497d7efeac95f381 span_id=fd5792bdbb01e533
        value=0.006320s trace_id=34aea775ade11a3c5f716695731000fe span_id=25ed9e29dd84dbee
        value=0.045253s trace_id=a65cb58d1460a179f0d04046ff51ed0d span_id=7f34d6378c85d062
        value=0.305240s trace_id=6089f4c515c221c0ca7bb53667b37ac8 span_id=0516f4a6641eaa0b

.. _internals_telemetry_privacy:

Privacy and safety
------------------

Datasette does not configure a telemetry exporter itself. If you enable one, traces may contain sensitive information:

- **SQL text is truncated to 2048 characters.** Literal values in that text are retained. Bound SQL parameter values are not added as attributes; ``datasette.param_count`` records only their count.
- **Request spans include URL paths, host names and User-Agent headers.** Paths can include identifying values such as row primary keys. Core does not add actor identifiers, cookies, authorization headers, client IP addresses or a ``url.query`` attribute.
- **Exception messages and tracebacks may be recorded.** These can contain data from requests or database operations.

Review what your application and plugins record before exporting telemetry to an external service. Restrict access to exported data and configure redaction or filtering where needed.

.. _internals_csrf:

CSRF protection
===============

Datasette protects against Cross-Site Request Forgery by inspecting the browser-set ``Sec-Fetch-Site`` and ``Origin`` headers on every unsafe (non-``GET``/``HEAD``/``OPTIONS``) request, following the approach described in `Filippo Valsorda's article <https://words.filippo.io/csrf/>`__ and implemented in Go 1.25's ``http.CrossOriginProtection``.

A request is rejected with a ``403`` response if:

- It carries ``Sec-Fetch-Site`` with any value other than ``same-origin`` or ``none``, or
- It has no ``Sec-Fetch-Site`` header but does carry an ``Origin`` header whose host does not match the request ``Host``.

Requests from non-browser clients (``curl``, server-to-server scripts, etc.) do not send ``Sec-Fetch-Site`` or ``Origin`` and pass through unchanged - CSRF is a browser-only attack.

No token, cookie, or hidden form field is needed. Any ``<form method="POST">`` inside Datasette or a plugin will be accepted from the same origin without modification.

.. _internals_internal:

Datasette's internal database
=============================

Datasette maintains an "internal" SQLite database used for configuration, caching, and storage. Plugins can store configuration, settings, and other data inside this database. By default, Datasette will use a temporary in-memory SQLite database as the internal database, which is created at startup and destroyed at shutdown.

To persist internal data across Datasette instances, use the ``--internal`` option to specify the path to a SQLite database:

.. code-block:: bash

    datasette mydatabase.db --internal internal.db

You can also set the ``DATASETTE_INTERNAL`` environment variable to specify this path without passing ``--internal`` each time:

.. code-block:: bash

    export DATASETTE_INTERNAL=/path/to/internal.db
    datasette mydatabase.db

Datasette maintains tables called ``catalog_databases``, ``catalog_tables``, ``catalog_views``, ``catalog_columns``, ``catalog_indexes``, ``catalog_foreign_keys`` with details of the attached databases and their schemas. The ``hidden`` column on ``catalog_tables`` is ``1`` for :ref:`hidden tables <DatabaseView_hidden>`. These tables should not be considered a stable API - they may change between Datasette releases.

.. _internals_internal_database_names:

Database names and moved files
~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~

Stored queries, metadata and data saved by plugins refer to databases by name. An internal database that uses ``--internal`` records which file each name belongs to, in the ``database_names`` table. If ``a/blog.db`` was opened first it will always be called ``blog``, and ``b/blog.db`` will be ``blog_2`` even when it is opened by itself.

Names belong to paths, so replacing a file with a new version keeps everything saved for it. A name used in :ref:`configuration <configuration>` or passed to :ref:`datasette_add_database` is always used for that database, even if it belongs to another file.

A file that has been moved gets a new name. If its schema and row counts are similar to those of a file that no longer exists, Datasette will suggest a :ref:`datasette database-names <cli_help_database_names___help>` command that gives it the old name.

Several Datasette processes can use the same internal database at once. It keeps catalog details for every file that has been opened, but queries against ``catalog_*`` tables only return databases attached to the current process. Use ``main.catalog_tables`` to query every file that owns a name. Databases that do not own their name, such as those in memory, are only visible to their own process. Plugins should not assume that they are running in the only process, for example by treating every unfinished task as interrupted when they start.

The internal database uses SQLite's WAL mode, so it should not be stored on a network drive.

Metadata is stored in tables ``metadata_instance``, ``metadata_databases``, ``metadata_resources`` and ``metadata_columns``. Plugins can interact with these tables via the :ref:`get_*_metadata(), set_*_metadata() and delete_*_metadata() methods <datasette_get_set_metadata>`.

The internal database is not exposed in the Datasette application by default, which means private data can safely be stored without worry of accidentally leaking information through the default Datasette interface and API. However, other plugins do have full read and write access to the internal database.

Plugins can access this database by calling ``internal_db = datasette.get_internal_database()`` and then executing queries using the :ref:`Database API <internals_database>`.

Plugin authors are asked to practice good etiquette when using the internal database, as all plugins use the same database to store data. For example:

1. Use a unique prefix when creating tables, indices, and triggers in the internal database. If your plugin is called ``datasette-xyz``, then prefix names with ``datasette_xyz_*``.
2. Avoid long-running write statements that may stall or block other plugins that are trying to write at the same time.
3. Use temporary tables or shared in-memory attached databases when possible.
4. Avoid implementing features that could expose private data stored in the internal database by other plugins.

.. _internals_internal_schema:

Internal database schema
------------------------

The internal database schema is as follows:

.. [[[cog
    from metadata_doc import internal_schema
    internal_schema(cog)
.. ]]]

.. code-block:: sql

    CREATE TABLE "_sqlite_migrations" (
       "id" INTEGER PRIMARY KEY,
       "migration_set" TEXT,
       "name" TEXT,
       "applied_at" TEXT
    );
    CREATE UNIQUE INDEX "idx__sqlite_migrations_migration_set_name"
        ON "_sqlite_migrations" ("migration_set", "name");
    CREATE TABLE catalog_databases (
        database_name TEXT PRIMARY KEY,
        path TEXT,
        is_memory INTEGER,
        schema_version INTEGER
    );
    CREATE TABLE catalog_tables (
        database_name TEXT,
        table_name TEXT,
        rootpage INTEGER,
        sql TEXT,
        hidden INTEGER NOT NULL DEFAULT 0,
        PRIMARY KEY (database_name, table_name),
        FOREIGN KEY (database_name) REFERENCES catalog_databases(database_name)
    );
    CREATE TABLE catalog_views (
        database_name TEXT,
        view_name TEXT,
        rootpage INTEGER,
        sql TEXT,
        PRIMARY KEY (database_name, view_name),
        FOREIGN KEY (database_name) REFERENCES catalog_databases(database_name)
    );
    CREATE TABLE catalog_columns (
        database_name TEXT,
        table_name TEXT,
        cid INTEGER,
        name TEXT,
        type TEXT,
        "notnull" INTEGER,
        default_value TEXT, -- renamed from dflt_value
        is_pk INTEGER, -- renamed from pk
        hidden INTEGER,
        PRIMARY KEY (database_name, table_name, name),
        FOREIGN KEY (database_name) REFERENCES catalog_databases(database_name),
        FOREIGN KEY (database_name, table_name) REFERENCES catalog_tables(database_name, table_name)
    );
    CREATE TABLE catalog_indexes (
        database_name TEXT,
        table_name TEXT,
        seq INTEGER,
        name TEXT,
        "unique" INTEGER,
        origin TEXT,
        partial INTEGER,
        PRIMARY KEY (database_name, table_name, name),
        FOREIGN KEY (database_name) REFERENCES catalog_databases(database_name),
        FOREIGN KEY (database_name, table_name) REFERENCES catalog_tables(database_name, table_name)
    );
    CREATE TABLE catalog_foreign_keys (
        database_name TEXT,
        table_name TEXT,
        id INTEGER,
        seq INTEGER,
        "table" TEXT,
        "from" TEXT,
        "to" TEXT,
        on_update TEXT,
        on_delete TEXT,
        match TEXT,
        PRIMARY KEY (database_name, table_name, id, seq),
        FOREIGN KEY (database_name) REFERENCES catalog_databases(database_name),
        FOREIGN KEY (database_name, table_name) REFERENCES catalog_tables(database_name, table_name)
    );
    CREATE TABLE metadata_instance (
        key text,
        value text,
        unique(key)
    );
    CREATE TABLE metadata_databases (
        database_name text,
        key text,
        value text,
        unique(database_name, key)
    );
    CREATE TABLE metadata_resources (
        database_name text,
        resource_name text,
        key text,
        value text,
        unique(database_name, resource_name, key)
    );
    CREATE TABLE metadata_columns (
        database_name text,
        resource_name text,
        column_name text,
        key text,
        value text,
        unique(database_name, resource_name, column_name, key)
    );
    CREATE TABLE column_types (
        database_name TEXT NOT NULL,
        resource_name TEXT NOT NULL,
        column_name TEXT NOT NULL,
        column_type TEXT NOT NULL,
        config TEXT,
        PRIMARY KEY (database_name, resource_name, column_name)
    );
    CREATE TABLE queries (
        database_name TEXT NOT NULL,
        name TEXT NOT NULL,
        sql TEXT NOT NULL,
        title TEXT,
        description TEXT,
        description_html TEXT,
        options TEXT NOT NULL DEFAULT '{}',
        parameters TEXT NOT NULL DEFAULT '[]',
        is_write INTEGER NOT NULL DEFAULT 0 CHECK (is_write IN (0, 1)),
        is_private INTEGER NOT NULL DEFAULT 0 CHECK (is_private IN (0, 1)),
        is_trusted INTEGER NOT NULL DEFAULT 0 CHECK (is_trusted IN (0, 1)),
        source TEXT NOT NULL DEFAULT 'user',
        owner_id TEXT,
        created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
        updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
        PRIMARY KEY (database_name, name)
    );
    CREATE INDEX queries_owner_idx
        ON queries(owner_id);
    CREATE TABLE label_columns (
        database_name TEXT NOT NULL,
        resource_name TEXT NOT NULL,
        label_column TEXT NOT NULL,
        PRIMARY KEY (database_name, resource_name)
    );
    CREATE TABLE database_names (
        name TEXT PRIMARY KEY,
        path TEXT NOT NULL,
        file_key TEXT,
        preferred INTEGER NOT NULL DEFAULT 1,
        last_opened TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
    );
    CREATE INDEX database_names_path_idx ON database_names(path);
    CREATE TABLE database_row_counts (
        database_name TEXT NOT NULL,
        table_name TEXT NOT NULL,
        row_count INTEGER NOT NULL,
        PRIMARY KEY (database_name, table_name)
    );

.. [[[end]]]

.. _internals_utils:

The datasette.utils module
==========================

The ``datasette.utils`` module contains various utility functions used by Datasette. As a general rule you should consider anything in this module to be unstable - functions and classes here could change without warning or be removed entirely between Datasette releases, without being mentioned in the release notes.

The exception to this rule is anything that is documented here. If you find a need for an undocumented utility function in your own work, consider `opening an issue <https://github.com/simonw/datasette/issues/new>`__ requesting that the function you are using be upgraded to documented and supported status.

.. _internals_utils_parse_metadata:

parse_metadata(content)
-----------------------

This function accepts a string containing either JSON or YAML, expected to be of the format described in :ref:`metadata`. It returns a nested Python dictionary representing the parsed data from that string.

If the metadata cannot be parsed as either JSON or YAML the function will raise a ``utils.BadMetadataError`` exception.

.. autofunction:: datasette.utils.parse_metadata

.. _internals_utils_BadMetadataError:

.. autoclass:: datasette.utils.BadMetadataError

.. _internals_utils_await_me_maybe:

await_me_maybe(value)
---------------------

Utility function for calling ``await`` on a return value if it is awaitable, otherwise returning the value. This is used by Datasette to support plugin hooks that can optionally return awaitable functions. Read more about this function in `The “await me maybe” pattern for Python asyncio <https://simonwillison.net/2020/Sep/2/await-me-maybe/>`__.

.. autofunction:: datasette.utils.await_me_maybe

.. _internals_utils_named_parameters:

named_parameters(sql)
---------------------

Derive the list of ``:named`` parameters referenced in a SQL query.

.. autofunction:: datasette.utils.named_parameters

.. _internals_tilde_encoding:

Tilde encoding
--------------

Datasette uses a custom encoding scheme in some places, called **tilde encoding**. This is primarily used for table names and row primary keys, to avoid any confusion between ``/`` characters in those values and the Datasette URLs that reference them.

Tilde encoding uses the same algorithm as `URL percent-encoding <https://developer.mozilla.org/en-US/docs/Glossary/percent-encoding>`__, but with the ``~`` tilde character used in place of ``%``.

Any character other than ``ABCDEFGHIJKLMNOPQRSTUVWXYZ abcdefghijklmnopqrstuvwxyz0123456789_-`` will be replaced by the numeric equivalent preceded by a tilde. For example:

- ``/`` becomes ``~2F``
- ``.`` becomes ``~2E``
- ``%`` becomes ``~25``
- ``~`` becomes ``~7E``
- Space becomes ``+``
- ``polls/2022.primary`` becomes ``polls~2F2022~2Eprimary``

Note that the space character is a special case: it will be replaced with a ``+`` symbol.

.. _internals_utils_tilde_encode:

.. autofunction:: datasette.utils.tilde_encode

.. _internals_utils_tilde_decode:

.. autofunction:: datasette.utils.tilde_decode

.. _internals_utils_call_with_supported_arguments:

call_with_supported_arguments(fn, \*\*kwargs)
---------------------------------------------

Call ``fn``, passing it only those keyword arguments that match its function signature. This implements a dependency injection pattern - the caller provides all available arguments, and the function receives only the ones it declares as parameters.

This is useful in plugins that want to define callback functions that only declare the arguments they need. For example:

.. code-block:: python

    from datasette.utils import call_with_supported_arguments


    def my_callback(request, datasette): ...


    # This will pass only request and datasette, ignoring other kwargs:
    call_with_supported_arguments(
        my_callback,
        request=request,
        datasette=datasette,
        database=database,
        table=table,
    )

.. autofunction:: datasette.utils.call_with_supported_arguments

.. _internals_utils_async_call_with_supported_arguments:

await async_call_with_supported_arguments(fn, \*\*kwargs)
---------------------------------------------------------

Async version of :ref:`call_with_supported_arguments <internals_utils_call_with_supported_arguments>`. Use this for ``async def`` callback functions.

.. autofunction:: datasette.utils.async_call_with_supported_arguments

.. _internals_utils_escape_sqlite:

escape_sqlite(s)
----------------

Use this to safely include a table or column name in a SQL query. Values should still be passed as query parameters - this function is only for identifiers.

.. code-block:: python

    from datasette.utils import escape_sqlite

    sql = "select * from {} where {} = :value".format(
        escape_sqlite(table), escape_sqlite(column)
    )

.. autofunction:: datasette.utils.escape_sqlite

.. _internals_utils_escape_fts:

escape_fts(query)
-----------------

Escapes a search string provided by a user for use with SQLite full-text search. The same logic is available to SQL queries as the ``escape_fts()`` SQL function, see :ref:`full_text_search_custom_sql`.

.. autofunction:: datasette.utils.escape_fts

.. _internals_utils_to_css_class:

to_css_class(s)
---------------

Datasette uses this function to derive the CSS classes and custom template names for databases, tables and columns, as described in :ref:`customization`.

.. autofunction:: datasette.utils.to_css_class

.. _internals_utils_modify_query_string:

modify_query_string(query_string, add=None, replace=None, remove=None)
----------------------------------------------------------------------

Add, replace or remove arguments in a query string. :ref:`datasette.urls.modify() <internals_datasette_urls>` offers the same operations for a full path or a request.

.. code-block:: python

    from datasette.utils import modify_query_string

    modify_query_string(
        "_size=10&_next=20",
        replace={"_size": 50},
        remove="_next",
    )
    # "_size=50"

.. autofunction:: datasette.utils.modify_query_string

.. _internals_utils_actor_matches_allow:

actor_matches_allow(actor, allow)
---------------------------------

Checks an actor against an ``"allow"`` block. See :ref:`authentication_actor_matches_allow`. This can also be imported using ``from datasette import actor_matches_allow``.

.. autofunction:: datasette.utils.actor_matches_allow

.. _internals_utils_add_cors_headers:

add_cors_headers(headers)
-------------------------

This adds the headers that Datasette's ``--cors`` option sends, listed in :ref:`json_api_cors`, including ``Access-Control-Allow-Origin: *``. It does not check whether CORS is enabled, or which origins the :ref:`configuration <configuration_reference_cors>` allows. Plugins that return their own JSON responses should usually call :ref:`datasette.add_cors_headers(request, headers) <datasette_add_cors_headers>` instead, which does both.

.. code-block:: python

    from datasette import Response
    from datasette.utils import add_cors_headers


    async def my_view(request):
        headers = {}
        add_cors_headers(headers)
        return Response.json({"ok": True}, headers=headers)

.. autofunction:: datasette.utils.add_cors_headers

.. _internals_utils_StartupError:

StartupError
------------

.. autoclass:: datasette.utils.StartupError

.. _internals_utils_PrefixedUrlString:

PrefixedUrlString
-----------------

.. autoclass:: datasette.utils.PrefixedUrlString

.. _internals_utils_PaginatedResources:

PaginatedResources
------------------

.. autoclass:: datasette.utils.PaginatedResources

.. _internals_utils_sqlite3:

sqlite3
-------

``datasette.utils.sqlite3`` is the SQLite module that Datasette itself is using. This is `pysqlite3 <https://github.com/coleifer/pysqlite3>`__ if that package is installed, otherwise it is the ``sqlite3`` module from the Python standard library.

Plugins should import this in place of the standard library module, so that their connections and exception handling use the same SQLite library as Datasette:

.. code-block:: python

    from datasette.utils import sqlite3

    try:
        conn.execute(sql)
    except sqlite3.OperationalError as ex:
        ...

.. _internals_tracer:

JSON encoding
-------------

.. _internals_utils_CustomJSONEncoder:

.. autoclass:: datasette.utils.CustomJSONEncoder

datasette.tracer
================

Running Datasette with ``--setting trace_debug 1`` enables trace debug output, which can then be viewed by adding ``?_trace=1`` to the query string for any page.

You can see an example of this at the bottom of `latest.datasette.io/fixtures/facetable?_trace=1 <https://latest.datasette.io/fixtures/facetable?_trace=1>`__. The JSON output shows full details of every SQL query that was executed to generate the page.

The `datasette-pretty-traces <https://datasette.io/plugins/datasette-pretty-traces>`__ plugin can be installed to provide a more readable display of this information.

You can add your own custom traces to the JSON output using the ``trace()`` context manager. This takes a string that identifies the type of trace being recorded, and records any keyword arguments as additional JSON keys on the resulting trace object.

The start and end time, duration and a traceback of where the trace was executed will be automatically attached to the JSON object.

This example uses trace to record the start, end and duration of any HTTP GET requests made using the function:

.. code-block:: python

    from datasette.tracer import trace
    import httpx2


    async def fetch_url(url):
        with trace("fetch-url", url=url):
            async with httpx2.AsyncClient() as client:
                return await client.get(url)

.. _internals_tracer_trace_child_tasks:

Tracing child tasks
-------------------

If your code uses a mechanism such as ``asyncio.gather()`` to execute code in additional tasks you may find that some of the traces are missing from the display.

You can use the ``trace_child_tasks()`` context manager to ensure these child tasks are correctly handled.

.. code-block:: python

    from datasette import tracer

    with tracer.trace_child_tasks():
        results = await asyncio.gather(
            # ... async tasks here
        )

This example uses the :ref:`register_routes() <plugin_register_routes>` plugin hook to add a page at ``/parallel-queries`` which executes two SQL queries in parallel using ``asyncio.gather()`` and returns their results.

.. code-block:: python

    from datasette import hookimpl
    from datasette import tracer


    @hookimpl
    def register_routes():
        async def parallel_queries(datasette):
            db = datasette.get_database()
            with tracer.trace_child_tasks():
                one, two = await asyncio.gather(
                    db.execute("select 1"),
                    db.execute("select 2"),
                )
            return Response.json(
                {
                    "one": one.single_value(),
                    "two": two.single_value(),
                }
            )

        return [
            (r"/parallel-queries$", parallel_queries),
        ]

Note that running parallel SQL queries in this way has `been known to cause problems in the past <https://github.com/simonw/datasette/issues/2189>`__, so treat this example with caution.

Adding ``?_trace=1`` will show that the trace covers both of those child tasks.

.. _internals_shortcuts:

Import shortcuts
================

The following commonly used symbols can be imported directly from the ``datasette`` module:

.. code-block:: python

    from datasette import Response
    from datasette import Forbidden
    from datasette import NotFound
    from datasette import hookimpl
    from datasette import actor_matches_allow
