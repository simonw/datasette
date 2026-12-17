.. _using_python:

Using Datasette from Python
===========================

Use Datasette from a Python script to read a SQLite database through its :ref:`JSON API <json_api>`.
:ref:`datasette.client <internals_datasette_client>` sends requests directly to the Datasette instance in your script, without starting a web server.

This script creates a temporary ``sales.db`` database with one order and fetches the ``orders`` table as JSON.
Save it as ``read_orders.py`` and run ``python read_orders.py`` in an environment where Datasette is installed.

.. code-block:: python

    import asyncio
    import sqlite3
    from contextlib import closing
    from pathlib import Path
    from tempfile import TemporaryDirectory

    from datasette.app import Datasette


    async def main():
        with TemporaryDirectory() as directory:
            path = Path(directory) / "sales.db"
            with closing(sqlite3.connect(path)) as connection:
                connection.execute(
                    "CREATE TABLE orders (id INTEGER PRIMARY KEY, status TEXT)"
                )
                connection.execute(
                    "INSERT INTO orders VALUES (?, ?)",
                    (1, "delivered"),
                )
                connection.commit()

            with closing(Datasette([path])) as datasette:
                response = await datasette.client.get(
                    datasette.urls.table(
                        "sales", "orders", format="json"
                    ),
                    params={"_shape": "array"},
                )
                response.raise_for_status()
                print(response.text)


    asyncio.run(main())

The script prints this JSON array.

.. code-block:: json

    [{"id": 1, "status": "delivered"}]

To use an existing SQLite file, pass its path to ``Datasette([...])`` and update the database name (the filename without its extension) and table name in ``datasette.urls.table()``.
The :ref:`_shape=array option <json_api_shapes>` returns the rows as JSON objects in an array.
``closing()`` calls ``datasette.close()`` to release database connections when the script finishes using the instance.
