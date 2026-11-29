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

Datasette detects junction tables like this one and shows the related rows on the table and row pages, as an extra column for each relationship. The same data is available from the :ref:`JSON API <json_api_m2m>`, tables can be filtered by it using :ref:`?_m2m.TABLE=value <json_api_table_m2m>`, also available from the :ref:`table page filter form <many_to_many_filter_form>`, and faceted by it using :ref:`?_facet_m2m=TABLE <facet_by_m2m>`, and links can be added and removed using the :ref:`write API <M2MWriteView>` or the row edit dialog. Deleting a row can :ref:`delete its links too <many_to_many_deleting>`. Relationships can be :ref:`created and removed <many_to_many_creating>` from the create table and alter table dialogs.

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

The values of extra columns are shown, and can be edited, in the :ref:`row edit dialog <many_to_many_editing>`. The values of one or two of them can also be :ref:`shown in each related row's pill <many_to_many_pill_columns>` on the table and row pages. They are available from the JSON API, in the ``through`` key of each of the :ref:`links <json_api_m2m_links>` of an item of the :ref:`m2m extra <json_api_m2m_extra>`, and from the :ref:`m2m_through extra <json_api_m2m_through>`. Text values longer than 100 characters are cut to their first 100 characters on the table and row pages and in the ``m2m`` and ``m2m_rows`` extras, unless ``?_m2m_full=1`` is added to the JSON URL. The row edit dialog always gets them in full.

Values for extra columns can be set when a link is added. Columns that are not given a value are left empty, or set to their default values. A column that is ``NOT NULL`` and has no default, such as ``job text not null``, must be given a value. Removing a link deletes its junction table row, so it also deletes the values of its extra columns.

Some junction tables can link the same pair of rows more than once. ``reviews (id, movie_id, user_id, stars, body)``, :ref:`configured <table_configuration_m2m>` as a relationship, has one row for each review, and a user can review a movie twice. The relationship counts that user once, shows a pill for each of their reviews, and removing them removes every one of their reviews of that movie. A pair of rows can only be linked once if the junction table's primary key, or a unique index, is exactly its two foreign key columns. The extra columns of a junction table that can link a pair more than once cannot be edited through the relationship, since a link does not identify a single junction row: edit them in the junction table itself.

.. _many_to_many_pill_columns:

Extra columns in pills
~~~~~~~~~~~~~~~~~~~~~~

On the table page, in the narrow card layout and in the "Related rows" section of the row page, each related row is shown as a pill that links to its row page. If the junction table has one or two extra columns, not counting columns of its primary key, and every one of them holds text or numbers, each link is shown as a split pill: the related row's label on the left, linking to that row, and the link's values on the right, separated by a middle dot on a lighter background, linking to the junction table row that holds them. For example ``The Electric Carnival | Editor``, or ``The Electric Carnival | Editor · Editing`` for two columns. A column holds text or numbers if its declared type has text, integer, real or numeric `affinity <https://www.sqlite.org/datatype3.html#type_affinity>`__, or it has no declared type. A junction table with a ``BLOB`` extra column, or with three or more extra columns, shows none of them unless it is configured.

- Empty values, ``null`` or an empty string, are left out, along with their separator. A link with no values to show gets a plain pill, the same as a relationship with no extra columns.
- If a pair of rows is linked by more than one junction row, there is a split pill for each junction row, with the same label and that row's values, such as ``user1 | 2 · First impression`` and ``user1 | 5 · Second viewing``. Up to 10 junction rows are shown for each pair, followed by a "+ more" link to the junction table filtered to every row for that pair if there are more. The "N total" link still counts related rows, so user1 counts once.
- Long values are shortened with an ellipsis before the label is, so the label stays readable. Text values longer than 100 characters are cut to 100 characters before they reach the page. Hovering over each half shows its text in full, the right half with the junction table and column names, such as ``movie_crew row: job: Editor``.

Use ``pill_columns`` in the :ref:`m2m table configuration <table_configuration_m2m>` to choose which extra columns are shown for a relationship, up to three of them, or to show none:

.. [[[cog
    from metadata_doc import config_example
    import textwrap
    config_example(cog, textwrap.dedent(
      """
        databases:
          m2m:
            tables:
              movies:
                m2m:
                - movie_actors
                - name: movie_crew
                  pill_columns:
                  - job
                - name: reviews
                  pill_columns: false
      """).strip()
    )
.. ]]]

.. tab:: datasette.yaml

    .. code-block:: yaml

        databases:
          m2m:
            tables:
              movies:
                m2m:
                - movie_actors
                - name: movie_crew
                  pill_columns:
                  - job
                - name: reviews
                  pill_columns: false

.. tab:: datasette.json

    .. code-block:: json

        {
          "databases": {
            "m2m": {
              "tables": {
                "movies": {
                  "m2m": [
                    "movie_actors",
                    {
                      "name": "movie_crew",
                      "pill_columns": [
                        "job"
                      ]
                    },
                    {
                      "name": "reviews",
                      "pill_columns": false
                    }
                  ]
                }
              }
            }
          }
        }
.. [[[end]]]

Here ``movie_actors`` shows its ``role`` column by default, ``movie_crew``, which has three extra columns, shows ``job``, and ``reviews`` shows nothing. ``pill_columns: []`` also shows nothing. A list can name any extra columns that hold text or numbers, whatever the number of extra columns. If it names a column that is not an extra column of the junction table, or a ``BLOB`` column, or more than three columns, the pills for that relationship show no values, and the error is given as ``pill_columns_error`` in the :ref:`m2m extra <json_api_m2m_extra>` and in the tooltip of the relationship's column heading on the table page, for example "Unknown column in pill_columns for movie_crew on movies: jobb. Its extra columns are: job, department, credited".

The :ref:`m2m extra <json_api_m2m_extra>` says which columns are shown as ``pill_columns``, and the :ref:`m2m_rows extra <json_api_m2m_rows>` includes their values. ``?_nom2m=1`` removes the pills along with the rest of the relationship columns and sections.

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

Each cell shows up to 5 related rows as pills linking to their row pages, with the values of :ref:`extra columns <many_to_many_pill_columns>` where there are any to show. If a row has more related rows than that, the cell ends with an "N total" link to the related table filtered to just the rows related to this one, for example ``/m2m/people?_m2m.movie_actors=41``.

Related rows are counted up to 10,000. A row with more than that shows "10,000+ total".

Add ``?_m2m_size=N`` to the URL to show a different number of related rows in each cell, up to a maximum of 100. ``?_m2m_size=0`` shows just the "N total" links.

Add ``?_nom2m=1`` to the URL to turn the relationship columns off, which also skips their queries. ``?_m2m.`` filters, the filter form and ``?_facet_m2m=`` facets still work with it. Table and row JSON only include many-to-many data when one of the :ref:`m2m extras <json_api_m2m>` is requested, so ``?_nom2m=1`` is not needed there; with it, ``?_extra=m2m`` returns ``{}`` and ``?_extra=m2m_rows`` adds nothing, while ``?_extra=m2m_through`` is unaffected.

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

The row page shows a "Related rows" section, before the "Referenced by" section, with a heading for each relationship. Each heading is followed by up to 20 of the related rows, shown as pills in the same way as on the table page, or "None" if there are no related rows. If there are any, the heading includes an "N total" link to the full list of related rows. ``?_m2m_size=`` works on the row page too, and ``?_nom2m=1`` removes the "Related rows" section and skips its queries.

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

Creating relationships requires :ref:`actions_create_table`, and removing them requires :ref:`actions_drop_table` on the junction table, see :ref:`many_to_many_creating`.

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

These queries only run for the HTML table and row pages, and for JSON that asks for the ``m2m`` or ``m2m_rows`` :ref:`extras <json_api_m2m>`. Use ``?_nom2m=1`` or the :ref:`m2m table configuration <table_configuration_m2m>` to turn them off for the HTML pages.

.. _many_to_many_json:

SQLite's JSON functions
~~~~~~~~~~~~~~~~~~~~~~~

The queries that fetch related rows for display use SQLite's `JSON functions <https://www.sqlite.org/json1.html>`__, such as ``json_each()`` and ``json_group_array()``. These are built into SQLite 3.38.0 and later, unless it was compiled with ``-DSQLITE_OMIT_JSON``. Earlier versions only have them if they were compiled with ``-DSQLITE_ENABLE_JSON1``, as most builds of those versions were.

On a build of SQLite without them, relationships are not displayed, and nothing fails:

- The table and row pages have no relationship columns or "Related rows" section, the filter form has no "Related tables" group (``?_m2m.`` filters in the URL are kept when the form is submitted), and ``?_facet_m2m=`` facets are not suggested.
- The row edit and insert row dialogs have no fields for relationships, and the delete row dialog does not offer to delete links.
- ``?_extra=m2m`` returns ``{}`` with an ``m2m_error`` key that says why, ``?_extra=m2m_rows`` adds nothing to the rows, and ``?_extra=m2m_through`` adds no ``through`` column and reports ``m2m_through_error``. See :ref:`json_api_m2m`.

Everything else works, because it does not use the JSON functions: :ref:`?_m2m.NAME= filters <json_api_table_m2m>`, :ref:`?_facet_m2m= <facet_by_m2m>`, the :ref:`many-to-many write API <M2MWriteView>`, the ``m2m`` key of the row update and row insert APIs (their responses have the counts but not the related rows, and an ``m2m_error`` key), deleting a row with its links and clearing references, listing relationships with ``GET /<database>/<table>/-/m2m`` (:ref:`M2MRelationshipsView`), and creating and removing relationships.

Datasette's own permission checks also use the JSON functions, so a build without them is not supported by Datasette as a whole. This only describes what the many-to-many features do on one.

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
- Type in the search box above the chips to search the related table, then choose a row from the suggestions to link it. Rows that are already linked are marked as such in the suggestions. If the junction table has extra columns, the form opens for the new link. Columns left blank are saved empty, or with their default value. A ``NOT NULL`` column with no default, such as ``job``, must be filled in before the form can be closed with "Done", or the row saved. Only one form is open at a time: choosing another row while a form has a missing value adds nothing, and says to finish or cancel that form first, keeping the search text.
- If a search finds no rows, the suggestions say so, for example "No matching tags rows".
- If no suggestion has exactly the label that was typed, ignoring case, the suggestions end with "+ Create tags row "No-match"". Choosing it, with the mouse, by touch or with the arrow keys and Enter, adds a "New" chip for a new ``tags`` row with that label, along with its link. Nothing is created until the row is saved, and the × button on the chip takes it off again. Choosing it again for the same text does not add a second chip. If the junction table has required extra columns, the form for them opens first, as for any other new link. This is only offered when the actor has the :ref:`actions_insert_row` permission on the related table, and when a row can be created from just its label: the related table has a :ref:`label column <many_to_many_labels>`, its primary key is a single ``INTEGER`` primary key that SQLite assigns or is the label column itself, and every other column can be null or has a default. If the label column is unique and a row with exactly that label already exists when the row is saved, that row is linked instead. The ``can_create`` key of the :ref:`m2m extra <json_api_m2m_extra>` says when this is offered.
- Text left in the search box when the row is saved is not ignored. The dialog is not saved: the box is focused and says why, for example "No tags row matches "No-match". Pick a suggestion, create it, or clear this box." ("create it," is left out when creating is not offered), or "Pick a suggestion or clear this box." when the text matches rows. The message goes away when the box is emptied or a suggestion is chosen.
- If the junction table can link the same pair of rows more than once, its extra columns are shown but cannot be edited, and new links are saved with them empty. A note links to the junction table, where they can be edited.
- Changes are shown in the dialog and are only saved when the row is saved. While the dialog is saving, the related rows fields cannot be changed; if saving fails they can be changed again, with everything still staged. A row with more than 10 links has a "Filter linked" box. Links that are staged to be added, removed or changed are always shown, whatever the filter is and however many links have been loaded, so the chips always show everything that saving will change, and the summary above them counts the same changes.

The insert row dialog has the same fields for choosing rows to link the new row to.

The row edit dialog requires the :ref:`actions_update_row` permission on the table, and the insert row dialog requires :ref:`actions_insert_row` on the table. Adding links through either dialog also requires the :ref:`actions_insert_row` permission on the junction table, removing them requires :ref:`actions_delete_row` on the junction table, and changing the extra columns of existing links requires :ref:`actions_update_row` on the junction table. The search box is only available when the junction table's foreign key points at the related table's primary key.

Saving is atomic: the row and all of its link changes, including new related rows, are saved by one request, in one transaction. If any part of it fails, such as a missing permission or a value that SQLite rejects, nothing is saved, and the dialog stays open with everything still staged, showing the error, and also under the relationship it is about. The dialogs use the ``m2m`` key of the :ref:`row update <RowUpdateView_m2m>` and :ref:`row insert <TableInsertView_m2m>` APIs, which take the same changes as the :ref:`many-to-many write API <M2MWriteView>`, including its :ref:`create items <M2MWriteView_create>`. Up to 1,000 link changes can be saved at once.

.. _many_to_many_creating:

Creating and removing relationships
-----------------------------------

Actors with the :ref:`actions_create_table` permission can create a many-to-many relationship between two tables, which creates a junction table for it. For ``movies`` and ``tags`` this is:

.. code-block:: sql

    CREATE TABLE movies_tags (
       movies_id INTEGER NOT NULL REFERENCES movies(id),
       tags_id INTEGER NOT NULL REFERENCES tags(id),
       PRIMARY KEY (movies_id, tags_id)
    );
    CREATE INDEX idx_movies_tags_tags_id ON movies_tags (tags_id);

The junction table is named after the two tables, in alphabetical order, as `sqlite-utils <https://sqlite-utils.datasette.io/>`__ names them, with ``_2`` added if that name is taken by a table you can see, or it can be given a name of its own. If the name is taken by a table you cannot see, Datasette says that name is not available rather than choosing ``_2``, which would reveal that the table exists, and the dialogs let you choose another name. Its columns are named ``<table>_id`` and have the same type as the primary key they reference, so a link to a table with a ``text`` primary key, such as ``genres (slug text primary key)``, uses a ``TEXT`` column. A declared type that is not a plain type name, such as words with an optional size like ``VARCHAR(255)`` or ``DECIMAL(10, 2)``, is left out, so that column has no type. Its primary key is made of the two columns, so each pair of rows can only be linked once, and the index is for looking up links from the other table. A table can be linked to itself: the junction table for ``movies`` and ``movies`` is ``movies_movies``, with the columns ``movies_id`` and ``related_movies_id``, and gives two :ref:`self-referential relationships <many_to_many_self_referential>`.

Both tables need a single-column primary key. A relationship cannot be created for a table with a compound primary key, or for a table with no primary key that uses ``rowid``.

New junction tables have no :ref:`extra columns <many_to_many_extra_columns>`. Add them afterwards by altering the junction table, and the row edit dialog will show them on each link.

The new relationship is shown on the table and row pages, and in the row edit dialog, straight away, unless the :ref:`m2m table configuration <table_configuration_m2m>` of the table lists its relationships, or turns them off. Datasette does not change the configuration: add the new relationship's name to the list to show it. The dialogs say when this is the case.

.. _many_to_many_creating_ui:

In the alter table dialog
~~~~~~~~~~~~~~~~~~~~~~~~~

The alter table dialog has a "Relationships" section after the columns. It lists the junction tables that link the table to other tables, each with the related table, the name of the junction table, linking to it, and the number of links, counted up to 10,000. It also names any extra columns, says if a relationship is not shown because of the table's configuration, and marks relationships through junction tables that are not :ref:`simple <many_to_many_detection>` as read-only.

Nothing is created or dropped straight away. Changes to relationships are made in the dialog alongside changes to the columns, listed together under "Review changes", and applied together by "Apply changes", in a single transaction: if any of them fails, none of them are applied. "Cancel" discards all of them.

"Add relationship…" opens a form below the list for choosing the table to link to, from the tables in the database with a single-column primary key, including the table itself, or "A new table…". A new table is created with an ``id`` integer primary key and one text column, which is used as its :ref:`label <many_to_many_labels>`: give it a name and a name for that column, which defaults to ``name``. The junction table name is filled in with the suggested name, avoiding names already in use and the names of other relationships being added, and can be changed. Unless it is changed, it follows the table's new name if the table is being renamed. "Add relationship" adds it to the list, marked "New", with an "Undo" button that takes it off again. If the table's :ref:`m2m table configuration <table_configuration_m2m>` lists its relationships, the new entry says that it will not be shown until it is added to that list.

Relationships through simple junction tables have a "Remove" button, for actors with the :ref:`actions_drop_table` permission on the junction table. It marks the relationship "Will be removed", with an "Undo" button. The review step lists each relationship to be removed, such as "Drop junction table ``movie_actors``, deleting 21,466 rows and its role data", giving the exact number of rows in the junction table and naming the extra columns whose data will be lost, with a checkbox, which is not checked, such as "Confirm: delete movie_actors and its 21,466 rows" ("Confirm: delete movie_actors" when it has no rows). "Apply changes" stays disabled until every one of these is checked. Removing a relationship drops the junction table, so it cannot be undone once applied.

New relationships are listed in the review step as "Create junction table ``awards_people`` linking people to awards", after "Create table ``awards`` with columns id, name" for a new table.

In the create table dialog
~~~~~~~~~~~~~~~~~~~~~~~~~~

The create table dialog has the same "Relationships" section, for creating a table with relationships to other tables in one go. "Add relationship…" adds a relationship to an existing table, to the new table itself or to another new table. They are listed, with their junction table names, which follow the name of the new table until they are changed, and "Don't create" takes one off the list. The form and the list entries are the same as in the alter table dialog. They are created along with the table when it is created, in the same transaction: if one of them cannot be created, nothing is. The new table needs a single-column primary key. Tables created from data do not have this section.

These dialogs use the :ref:`many-to-many relationships API <M2MRelationshipsView>`, the ``add_m2m`` and ``drop_m2m`` operations of the :ref:`alter table API <TableAlterView_m2m>` and the ``m2m`` key of the :ref:`create table API <TableCreateView>`. These can also be used directly, as can the separate :ref:`create <M2MCreateView>` and :ref:`remove relationship <M2MDropView>` APIs.

.. _many_to_many_deleting:

Deleting rows
-------------

Datasette does not turn on SQLite's foreign key enforcement, so deleting a row does not delete anything that points at it, even where a foreign key is declared with ``ON DELETE CASCADE``. The junction table rows that linked it to other rows are left behind, along with the values of their :ref:`extra columns <many_to_many_extra_columns>`, pointing at the deleted row's old ID, and so are rows in other tables with a foreign key to it. If a new row is later given the same primary key, it inherits those links and references.

The delete row dialog, on the table page and in the row actions menu of the row page, says what points at the row before it is deleted, and what will happen to it:

- A single line, such as "Linked to 19 rows via 6 tables", that opens when clicked to show one line for each relationship that has links, such as "9 people rows via movie_actors, including role", giving the number of rows in the related table. Counts stop at 10,000, shown as "10,000+", in the single line too: "Linked to 10,000+ rows via 3 tables". The extra columns of the junction table are named, since their values are deleted or left behind with the links. A junction table that can link the same pair of rows more than once also shows its number of rows, such as "2 users rows via reviews (3 reviews rows)".
- A warning for each table that references the row through a foreign key that cannot be cleared, with the reason, linking to those rows: "4 screenings rows reference this row through ``movie_id``, which can't be blank, and will be left pointing at this deleted row's old ID." A column can't be cleared if it is ``NOT NULL`` or part of its table's primary key, or if the actor does not have the :ref:`actions_update_row` permission on its table ("which you don't have permission to change"). Junction tables shown as relationships are not listed again here.

The dialog's body scrolls as one column below the title, with the Cancel and Delete buttons always in view under it. Above the options a single sentence says what leaving a checkbox unticked does: "Anything left unticked stays behind, pointing at this deleted row's old ID.", or, when there is only one checkbox, "If the box below is left unticked, those rows keep pointing at this deleted row's old ID." It is left out when there are no checkboxes.

A checkbox, checked by default, also deletes the links through :ref:`simple junction tables <many_to_many_detection>`, for example "Also delete 20 linked rows". A note under it says how many rows that is in each junction table, such as "9 movie_actors rows and 11 movie_genres rows." A row that is linked to itself through a :ref:`self-referential junction table <many_to_many_self_referential>` is counted once. Relationships whose junction table the actor cannot delete rows from, which needs the :ref:`actions_delete_row` permission, are listed separately as links that will be left behind.

Relationships through a junction table that is not simple, such as a :ref:`configured <table_configuration_m2m>` ``reviews`` table whose rows have stars and text of their own, get a choice of three, under a heading such as "3 reviews rows (each has its own stars and body)":

- "Keep them, and clear their ``movie_id``", the default, which keeps the rows and sets the column that points at the deleted row to null. This is only offered if that column can be cleared.
- "Delete them"
- "Leave them pointing at this deleted row's old ID", the default when the column can't be cleared.

If the foreign key is declared with ``ON DELETE CASCADE``, "Delete them" is the default.

Each other table that references the row through a column that can be cleared gets a checkbox, checked by default, such as "Clear ``user_id`` in 4 reviews rows", with the note "The rows are kept, but will no longer say which users row they belonged to." A table that references the row through two columns gets a checkbox for each. Relationships through junction tables that are not simple and are not configured are read-only, so their rows are treated like any other reference: their foreign key can be cleared, but they are never deleted.

The notes say the same whatever is chosen. The Delete button says what will happen: "Delete row", "Delete row and 20 linked rows", "Delete row, clear 4 references" or "Delete row and 20 linked rows, clear 4 references". Rows deleted through the choice for a junction table that is not simple count as linked rows. Clearing, deleting the links and deleting the row happen in one transaction.

A row that nothing points at gets the plain dialog. While the dialog is finding out what points at the row it says "Checking what links to this row…", and the Delete button keeps focus but does nothing, so pressing Enter straight away cannot delete the row without its links. If the dialog cannot find out what points at the row, it says so, and the row can then be deleted, without deleting links or clearing references.

The dialog uses the ``delete_m2m`` and ``clear_references`` keys of the :ref:`row delete API <RowDeleteView_delete_m2m>`, which can also be used directly. ``delete_m2m`` takes a list of relationship names, and can name any relationship whose links the actor can remove, including relationships that the :ref:`m2m table configuration <table_configuration_m2m>` does not show. Each junction table row deleted records a ``delete-row`` :ref:`event <events>` with its own primary key.
