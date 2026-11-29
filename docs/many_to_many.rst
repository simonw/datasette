.. _many_to_many:

Many-to-many relationships
==========================

A many-to-many relationship connects rows in one table to any number of rows in another table, and the other way round. A movie can have many actors and an actor can appear in many movies.

SQLite models these using a junction table, which has a foreign key to each of the two tables it connects:

.. code-block:: sql

    create table movies (id integer primary key, title text);
    create table people (id integer primary key, name text);
    create table movie_actors (
        movie_id integer references movies(id),
        person_id integer references people(id),
        role text,
        primary key (movie_id, person_id)
    );

Datasette detects junction tables like this one and shows the related rows on the table and row pages, as an extra column for each relationship. The same data is available from the :ref:`JSON API <json_api_m2m>`, tables can be filtered by it using :ref:`?_m2m.TABLE=value <json_api_table_m2m>`, also available from the :ref:`table page filter form <many_to_many_filter_form>`, and faceted by it using :ref:`?_facet_m2m=TABLE <facet_by_m2m>`, and links can be added and removed using the :ref:`write API <M2MWriteView>` or the row edit dialog. Deleting a row can :ref:`delete its links too <many_to_many_deleting>`.

.. _many_to_many_detection:

How junction tables are detected
--------------------------------

A table is treated as a junction table for another table when it has exactly two foreign keys, each on a single column, and at least one of them points at the other table.

A junction table is a simple junction table if it also meets this rule:

- Either its primary key is exactly those two columns, or it has no columns other than those two apart from an optional single-column ``INTEGER`` primary key.

The first form allows :ref:`extra columns <many_to_many_extra_columns>` describing the link, such as the ``role`` column in ``movie_actors`` above. Both of these are simple junction tables too:

.. code-block:: sql

    -- Just the two foreign keys
    create table movie_genres (
        movie_id integer references movies(id),
        genre_slug text references genres(slug)
    );
    -- The two foreign keys and an integer primary key
    create table movie_tags (
        id integer primary key,
        movie_id integer references movies(id),
        tag_id integer references tags(id)
    );

A table such as ``reviews (id, movie_id, user_id, stars, body)`` is a junction table, but not a simple one, because it has other columns and its primary key is not the two foreign keys. Its rows hold data of their own, not just links. Relationships through junction tables that are not simple are shown, and can be used for filtering and faceting, but they are read-only: links cannot be added, removed or changed through them, in the row edit dialog or using the :ref:`write API <M2MWriteView>`, and deleting a row does not delete them. They are also only shown if the foreign key column that points at the table is indexed, as the first column of an index, since tables like these are often large tables of data where showing the relationship without an index would make the page slow:

.. code-block:: sql

    create index reviews_movie_id on reviews(movie_id);

Listing a relationship in the :ref:`m2m table configuration <table_configuration_m2m>` makes it editable, as long as the actor has the :ref:`permissions <many_to_many_permissions>`, whether or not its junction table is simple, and shows it with or without an index. The ``simple_junction`` key of the :ref:`m2m extra <json_api_m2m_extra>` says whether a relationship's junction table is simple.

A table with three or more foreign keys is not treated as a junction table, and nor is a table with a foreign key to itself, such as a ``categories`` table with a ``parent_id``, unless it is a simple junction table. You can still show relationships through tables like these by listing them in the configuration.

Relationships are only shown for tables with a single-column primary key. Tables with a compound primary key, tables without a primary key that use ``rowid``, and views do not show them.

.. _many_to_many_extra_columns:

Extra columns
-------------

A junction table can have columns of its own that describe each link, such as the ``role`` column in ``movie_actors``, which records the part each actor played in each movie. These are called extra columns: all of the junction table's columns apart from its two foreign keys, an ``INTEGER`` primary key and generated columns.

The values of extra columns are shown, and can be edited, in the :ref:`row edit dialog <many_to_many_editing>`. They are available from the JSON API, in the ``through`` key of each item of the :ref:`m2m extra <json_api_m2m_extra>` and from the :ref:`m2m_through extra <json_api_m2m_through>`. They are not shown on the table page or in the "Related rows" section of the row page.

Values for extra columns can be set when a link is added. Columns that are not given a value are left empty, or set to their default values. A column that is ``NOT NULL`` and has no default, such as ``job text not null``, must be given a value. Removing a link deletes its junction table row, so it also deletes the values of its extra columns.

Some junction tables can link the same pair of rows more than once. ``reviews (id, movie_id, user_id, stars, body)``, :ref:`configured <table_configuration_m2m>` as a relationship, has one row for each review, and a user can review a movie twice. The relationship shows that user once, and removing them removes every one of their reviews of that movie. A pair of rows can only be linked once if the junction table's primary key, or a unique index, is exactly its two foreign key columns. The extra columns of a junction table that can link a pair more than once cannot be edited through the relationship, since a link does not identify a single junction row: edit them in the junction table itself.

.. _many_to_many_names:

Relationship names
------------------

Each relationship has a name, which is used for its column in the JSON API, in the :ref:`m2m table configuration <table_configuration_m2m>`, by the :ref:`write API <M2MWriteView>` and by the ``?_m2m.NAME=`` filters.

The name is usually the name of the junction table, such as ``movie_actors``. When the name of the junction table is not enough to identify the relationship, the name is ``junction.column``, where ``column`` is the junction table column that points at the related table.

Table and column names that contain a full stop are :ref:`tilde encoded <internals_tilde_encoding>` in relationship names, so ``.`` becomes ``~2E``.

.. _many_to_many_self_referential:

Self-referential relationships
~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~

A junction table can connect a table to itself, with both of its foreign keys pointing at the same table:

.. code-block:: sql

    create table related_movies (
        movie_id integer references movies(id),
        related_id integer references movies(id),
        primary key (movie_id, related_id)
    );

This produces two relationships, one in each direction:

- ``related_movies.related_id``, labelled ``movies (related_id)``, lists the movies in the ``related_id`` column of the junction rows where ``movie_id`` is the current movie.
- ``related_movies.movie_id``, labelled ``movies (movie_id)``, lists the movies in the ``movie_id`` column of the junction rows where ``related_id`` is the current movie.

.. _many_to_many_table_page:

On the table page
-----------------

Each relationship is shown as an extra column at the end of the table, after the table's own columns. The column heading is the name of the related table followed by the name of the junction table, for example "people via movie_actors". These are not columns of the table, so they do not have the column options menu used for sorting and faceting.

Each cell shows up to 5 related rows, linking to their row pages. If a row has more related rows than that, the cell ends with an "N total" link to the related table filtered to just the rows related to this one, for example ``/m2m/people?_m2m.movie_actors=41``.

Related rows are counted up to 10,000. A row with more than that shows "10,000+ total".

Add ``?_m2m_size=N`` to the URL to show a different number of related rows in each cell, up to a maximum of 100. ``?_m2m_size=0`` shows just the "N total" links.

Add ``?_nom2m=1`` to the URL to turn the relationship columns off.

.. _many_to_many_filter_form:

Filtering from the table page
-----------------------------

Relationships can be used as filters from the filter form at the top of the table page. Each :ref:`?_m2m.NAME=value <json_api_table_m2m>` filter in the URL is shown as a row in the form, like a column filter. The first list in the row shows the relationship, labelled with the related table and the junction table, for example "blog_tag (via blog_blogmark_tags)". The second shows how it is matched:

- "has" (``?_m2m.NAME=value``) - rows related to that row.
- "does not have" (``?_m2m.NAME__not=value``) - rows not related to it.
- "has any of" (``?_m2m.NAME__in=value1,value2``) - rows related to at least one of the listed keys.
- "has none of" (``?_m2m.NAME__notin=value1,value2``) - rows related to none of them.

For "has" and "does not have", the value box shows the :ref:`label <many_to_many_labels>` of the related row, such as ``coding-agents``, rather than its key. Typing in the box searches the related table by label, and choosing a suggestion filters by that row's key. Text that was typed without choosing a suggestion is matched when the form is submitted, against labels (ignoring case) and keys: if nothing matches exactly, the form says so and is not submitted. "has any of" and "has none of" take a comma-separated list of keys.

To add a filter, choose a relationship from the "Related tables" group at the end of the column list in the empty row at the bottom of the form, then choose a related row. Remove a filter with its delete button, or by choosing "- remove filter -", then apply the filters. A table filtered by the same relationship more than once, such as ``?_m2m.blog_blogmark_tags=1&_m2m.blog_blogmark_tags=2`` (rows related to both), shows one row for each value.

The list includes every relationship that the actor can use as a filter: first the relationships shown as columns on the table page, then any others that ``?_m2m.`` accepts for this table, such as junction tables with more than two foreign keys. The search is only available when the actor can view the related table and the junction table's foreign key points at its primary key; otherwise the value box takes the key.

Without JavaScript, the value box shows the key, for example ``5972``, and "has" and "does not have" filter on the key typed into it.

.. _many_to_many_row_page:

On the row page
---------------

The row page shows a "Related rows" section, before the "Referenced by" section, with a heading for each relationship. Each heading is followed by up to 20 of the related rows, or "None" if there are no related rows. If there are any, the heading includes an "N total" link to the full list of related rows. ``?_m2m_size=`` and ``?_nom2m=1`` work on the row page too.

.. _many_to_many_csv:

CSV and TSV export
------------------

Many-to-many relationships are never included in :ref:`CSV and TSV exports <csv_export>`. An export has the table's own columns only, with or without ``?_extra=m2m``, ``?_extra=m2m_rows`` or ``?_extra=m2m_through`` in the URL, and whether or not it streams every row. Use the :ref:`JSON API <json_api_m2m>` to export related rows, or export the junction table itself.

.. _many_to_many_labels:

Labels
------

Related rows are shown using the :ref:`label column <table_configuration_label_column>` of the related table. If the related table has no label column, or the label is empty, the value of the key is shown instead. To control the text shown for related rows, set ``label_column`` in the configuration for the related table:

.. [[[cog
    from metadata_doc import config_example
    import textwrap
    config_example(cog, textwrap.dedent(
      """
        databases:
          m2m:
            tables:
              people:
                label_column: name
      """).strip()
    )
.. ]]]

.. tab:: datasette.yaml

    .. code-block:: yaml

        databases:
          m2m:
            tables:
              people:
                label_column: name

.. tab:: datasette.json

    .. code-block:: json

        {
          "databases": {
            "m2m": {
              "tables": {
                "people": {
                  "label_column": "name"
                }
              }
            }
          }
        }
.. [[[end]]]

Related rows are listed in descending order of the key stored in the junction table. If the same pair of rows is linked by more than one junction row it is shown and counted once.

.. _many_to_many_permissions:

Permissions
-----------

A relationship is only shown if the actor has the :ref:`actions_view_table` permission for both the junction table and the related table.

Adding links requires the :ref:`actions_insert_row` permission on the junction table, removing them requires :ref:`actions_delete_row` on the junction table, and changing their :ref:`extra columns <many_to_many_extra_columns>` requires :ref:`actions_update_row` on the junction table. Links cannot be edited in a database that is :ref:`immutable <performance_immutable_mode>`, or through a junction table that is not a :ref:`simple junction table <many_to_many_detection>` unless the relationship is :ref:`configured <table_configuration_m2m>`.

.. _many_to_many_performance:

Performance
-----------

Showing relationships does not change the SQL query used for the table. Instead, Datasette runs one extra query for each relationship, which fetches the related rows and counts for every row on the current page at once.

Each of these queries is subject to the :ref:`setting_facet_time_limit_ms` time limit. If a query takes longer than that, the cells for that relationship show "timed out" and the rest of the page is displayed as normal.

These queries look up rows in the junction table using its foreign key columns, so you should make sure both of those columns are indexed. A primary key covering both columns, such as ``primary key (movie_id, person_id)``, acts as an index on its first column, so you only need to add an index for the second one:

.. code-block:: sql

    create index movie_actors_person_id on movie_actors(person_id);

Without these indexes, large junction tables are likely to time out.

Use ``?_nom2m=1`` or the :ref:`m2m table configuration <table_configuration_m2m>` to turn the extra queries off.

.. _many_to_many_configuration:

Configuring relationships
-------------------------

The ``m2m`` table configuration key controls which relationships are shown for a table. Set it to ``false`` to show none, or to a list of relationship names to show exactly those relationships, in that order. See :ref:`table_configuration_m2m` for details.

.. _many_to_many_editing:

Editing relationships
---------------------

Actors who can edit a row can edit its relationships in the row edit dialog, available from the table page and from the "Edit row" item in the row actions menu on the row page. Each relationship that the actor can edit has its own field under a "Related rows" heading, after the row's columns. Relationships through a junction table that is not :ref:`simple <many_to_many_detection>` have no field, unless they are :ref:`configured <table_configuration_m2m>`:

- The rows that are currently linked are shown as chips. Use the × button on a chip to remove that link.
- If the junction table has :ref:`extra columns <many_to_many_extra_columns>`, each chip shows their values after the label, such as "Ada Lovelace · Lead", with long values shortened. Hover over the chip to see every column and its full value. A row that is linked more than once shows the number of junction rows, such as "user1 · 2 rows", and hovering lists each one.
- To change the extra columns of a link, use the ✎ button on its chip, or click the values. A form opens under the chip with a field for each extra column, the same fields that the dialog uses for the row's own columns. "Done" shows the new values on the chip, marked "edited", and the ↺ button undoes the change. Changing values requires the :ref:`actions_update_row` permission on the junction table.
- When you remove a link that has extra column values, the dialog says what will be deleted, for example "Ada Lovelace will be removed when you save, deleting role: Lead." This always describes the values in the database, even if they were edited in the dialog. Removing a row that is linked more than once says how many junction rows will be deleted. Use the ↺ button to keep the link, along with any edits to it.
- Type in the search box above the chips to search the related table, then choose a row from the suggestions to link it. Rows that are already linked are marked as such in the suggestions. If the junction table has extra columns, the form opens for the new link. Columns left blank are saved empty, or with their default value. A ``NOT NULL`` column with no default, such as ``job``, must be filled in before the form can be closed with "Done", or the row saved.
- If the junction table can link the same pair of rows more than once, its extra columns are shown but cannot be edited, and new links are saved with them empty. A note links to the junction table, where they can be edited.
- Changes are shown in the dialog and are only saved when the row is saved.

The insert row dialog has the same fields for choosing rows to link the new row to.

The row edit dialog requires the :ref:`actions_update_row` permission on the table, and the insert row dialog requires :ref:`actions_insert_row` on the table. Adding links through either dialog also requires the :ref:`actions_insert_row` permission on the junction table, removing them requires :ref:`actions_delete_row` on the junction table, and changing the extra columns of existing links requires :ref:`actions_update_row` on the junction table. The search box is only available when the junction table's foreign key points at the related table's primary key.

The dialogs save these changes using the :ref:`many-to-many write API <M2MWriteView>`, which can also be used directly.

.. _many_to_many_deleting:

Deleting rows
-------------

Datasette does not turn on SQLite's foreign key enforcement, so deleting a row does not delete anything that points at it, even where a foreign key is declared with ``ON DELETE CASCADE``. The junction table rows that linked it to other rows are left behind, along with the values of their :ref:`extra columns <many_to_many_extra_columns>`, pointing at a row that no longer exists. If a new row is later given the same primary key, it inherits those links.

The delete row dialog, on the table page and in the row actions menu of the row page, says what points at the row before it is deleted:

- One line for each relationship that has links, such as "9 people rows via movie_actors, including role", giving the number of rows in the related table. Counts stop at 10,000, shown as "10,000+". The extra columns of the junction table are named, since their values are deleted or left behind with the links. A junction table that can link the same pair of rows more than once also shows its number of rows, such as "2 users rows via reviews (3 reviews rows)".
- A warning for each table that references the row through an ordinary foreign key, such as "3 trailers rows reference this row and will be left pointing at a row that no longer exists", linking to those rows. These rows are never deleted by the dialog. Junction tables shown as relationships are not listed again here.

A checkbox, checked by default, also deletes the links through :ref:`simple junction tables <many_to_many_detection>`, for example "Also delete its 20 links", and says how many rows that deletes from each junction table, such as "Deletes 9 movie_actors rows and 11 movie_genres rows, along with the row". A row that is linked to itself through a :ref:`self-referential junction table <many_to_many_self_referential>` is counted once. The links and the row are deleted in one transaction. Uncheck it to leave the links behind. Relationships whose junction table the actor cannot delete rows from, which needs the :ref:`actions_delete_row` permission, are listed separately as links that will be left behind.

Relationships through a junction table that is not simple, such as a :ref:`configured <table_configuration_m2m>` ``reviews`` table whose rows have stars and text of their own, have a second checkbox, which is not checked by default: "Also delete 3 reviews rows, which hold data of their own". Check it to delete those rows too. Relationships through junction tables that are not simple and are not configured are read-only, so the dialog lists their rows with the other rows that reference the row, which are never deleted.

A row that nothing points at gets the plain dialog. If the dialog cannot find out what points at the row, it says so, and the row can still be deleted.

The dialog deletes links using the ``delete_links`` key of the :ref:`row delete API <RowDeleteView_delete_links>`, which can also be used directly.
