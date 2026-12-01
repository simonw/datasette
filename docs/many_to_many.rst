.. _many_to_many:

Many-to-many relationships
==========================

A many-to-many relationship connects rows in one table to any number of rows in another table, and the other way round. A movie can have many actors, and an actor can appear in many movies.

SQLite models this with a **junction table**, which has a foreign key to each of the two tables it connects. Each row in a junction table is a **link** between one row of each table. Datasette detects junction tables and shows each row's **related rows** - the rows it is linked to - on the table and row pages. The way two tables are connected through one junction table is called a **relationship**, and each relationship has a :ref:`name <many_to_many_names>`.

.. The screenshots on this page are of the example database in https://github.com/simonw/misc-datasette-notes/tree/main/many-to-many/docs-screenshot - take_screenshots.py in that folder regenerates the row page, link editor, delete dialog and Relationships images with Playwright, and its README describes the first one, which was taken by hand from an earlier version of that database.

.. image:: many-to-many-table.webp
   :width: 1064px
   :alt: A movies table in Datasette. A column headed "people via movie_actors" shows each movie's actors as pills split in two, such as "Sigourney Weaver | Ripley", and a column headed "genres via movie_genres" shows plain pills such as "Science fiction".

The ``movies`` table in this screenshot shows two relationships. Its actors come through a ``movie_actors`` junction table that also records each actor's ``role``, shown in the second half of each pill. Its genres come through a ``movie_genres`` junction table with no other columns.

The first part of this page explains how to use relationships. The :ref:`reference <many_to_many_reference>` that follows covers each part in full.

An example
----------

Here are two tables and a junction table that connects them:

.. code-block:: sql

    create table movies (id integer primary key, title text);
    create table people (id integer primary key, name text);
    create table movie_actors (
        movie_id integer references movies(id),
        person_id integer references people(id),
        role text,
        primary key (movie_id, person_id)
    );
    create index movie_actors_person_id on movie_actors(person_id);

With no configuration, Datasette:

- adds a column headed "people via movie_actors" to the end of the ``movies`` table page. Each cell lists the people linked to that movie, each as a **pill** - a small link to that person's row page - showing the person's ``name`` and, linking to the junction table row, the ``role`` from the junction table, such as ``Ada Lovelace | Lead``.
- adds a "Related rows" section to each movie's row page, with up to 20 of its actors.
- adds the same column, headed "movies via movie_actors", to the ``people`` table page, and a "Related rows" section to each person's row page.
- lets you filter people to just the actors in movie 1 with ``/db/people?_m2m.movie_actors=1``, and facet movies by actor with ``?_facet_m2m=movie_actors``.
- lets actors with permission to edit rows add and remove actors in the row edit dialog, and set the ``role`` for each.
- returns the same data as JSON, from ``/db/movies.json?_extra=m2m``.

The ``role`` column is one of the junction table's :ref:`extra columns <many_to_many_extra_columns>`, which describe each link.

.. _many_to_many_guide_tables:

Which tables are junction tables
--------------------------------

A table is a junction table if it has exactly two foreign keys, each on a single column, and no more than three other columns. A table with four or more, such as an ``assets`` table with an ``uploader``, a ``release`` and its own ``name``, ``url`` and ``size``, holds things in its own right and is not treated as one. Every junction table is one of three kinds:

- A **plain junction table** has nothing but its two foreign keys, such as ``movie_genres``.
- A **junction table with extra columns** has columns that describe each link, such as ``role`` in ``movie_actors``, and each pair of rows can only appear in it once.
- A **repeatable junction table** has columns of its own, and the same pair of rows can appear in it more than once, such as a ``reviews`` table where a user can review a movie twice.

Links through plain junction tables and junction tables with extra columns can be added, removed and changed from the rows they link, with no configuration. A relationship through a repeatable junction table is only shown if its foreign key column is indexed, and its links are edited on the junction table itself, unless the relationship is :ref:`configured <many_to_many_guide_configuration>`.

Relationships are only shown for tables with a single-column primary key. Each relationship has a name, usually the name of its junction table, which is used in URLs and configuration.

See :ref:`many_to_many_detection` for the exact rules, :ref:`many_to_many_repeatable`, :ref:`many_to_many_names` and :ref:`many_to_many_self_referential` for junction tables that connect a table to itself.

.. _many_to_many_guide_viewing:

Seeing related rows
-------------------

On the table page, each relationship is shown as a column at the end of the table, headed with the related table and the junction table, such as "people via movie_actors". Each cell shows up to 5 related rows as pills, each linking to the related row's page. If a row has more related rows than that, the cell ends with an "N total" link to all of them.

If the junction table has extra columns, each link is shown as a **split pill**: the related row's label on the left, and on the right the link's values, such as ``Sigourney Weaver | Ripley``, linking to the junction table row that holds them.

On the row page, a "Related rows" section has a heading for each relationship, followed by up to 20 related rows shown the same way:

.. image:: many-to-many-row-page.webp
   :width: 780px
   :alt: The Related rows section of the row page for the movie Alien. Under "people via movie_actors 3 total" are split pills such as "Sigourney Weaver | Ripley". Under "people via movie_crew 3 total" are pills such as "Ridley Scott | Director · Directing · +1". Under "genres via movie_genres 2 total" are plain pills, "Horror" and "Science fiction". Under "users via reviews 2 total" are three pills: two for popcorn_pat, "3 · Slow first half." and "5 · Much better second time.", and one for nightowl, "5 · Still terrifying."

Here ``movie_crew`` is a junction table with three extra columns, so its pills show two values and "+1", and ``reviews`` is a :ref:`repeatable junction table <many_to_many_repeatable>` in which popcorn_pat has reviewed Alien twice, so popcorn_pat has two pills but is counted once in "2 total".

Add ``?_m2m_size=N`` to the URL to show a different number of related rows, or ``?_nom2m=1`` to hide them.

See :ref:`many_to_many_table_page`, :ref:`many_to_many_row_page`, :ref:`many_to_many_pill_columns` and :ref:`many_to_many_changing`.

.. _many_to_many_guide_filtering:

Filtering and faceting
----------------------

The "N total" links lead to the related table, filtered to the rows related to one row with a filter such as ``?_m2m.movie_actors=1``. These filters can also match rows that are not related to a row, or that are related to any or none of a list of rows.

To add a filter like this yourself, use the filter form at the top of the table page: choose a relationship from the "Related tables" group at the end of the column list, then type to search for a related row by its label.

``?_facet_m2m=movie_actors`` facets a table by its related rows, counting the rows related to each one. Datasette suggests these facets for tables that have a junction table.

See :ref:`many_to_many_filter_form` for the full syntax and the filter form.

.. _many_to_many_guide_editing:

Editing links
-------------

The row edit dialog and the insert row dialog have a field for each relationship you can edit, under a "Related rows" heading. The rows that are linked are shown as chips:

- To add a link, type in the search box above the chips to search the related table, then choose a row. If no row has the label you typed, you can create one, if the related table allows it and you have permission to insert rows into it.
- To remove a link, use the × button on its chip.
- To change the extra columns of a link, such as an actor's ``role``, use the ✎ button on its chip.

.. image:: many-to-many-link-editor.webp
   :width: 744px
   :alt: The row edit dialog for Alien, scrolled to its "people via movie_actors" field. The search box holds "Harry", and its suggestions, open above it, are "Harry Dean Stanton (12)" and "+ Create people row "Harry"". Below the box, "3 linked · 1 to add, 1 to remove" and the chips: "Ian Holm · Ash" marked NEW, "John Hurt · Kane", "Tom Skerritt · Dallas" struck through and marked REMOVED with an undo button, and "Sigourney Weaver · Ripley", followed by "Tom Skerritt will be removed when you save, deleting role: Dallas."

Nothing is changed until you save the row. The row and all of its link changes are then saved together, in one transaction.

Links through a repeatable junction table have no field here, unless the relationship is configured: edit them on the junction table itself.

See :ref:`many_to_many_editing` for everything the dialogs do, and :ref:`many_to_many_permissions` for the permissions they need.

.. _many_to_many_guide_deleting:

Deleting a row
--------------

Datasette does not turn on SQLite's foreign key enforcement, so deleting a row does not delete its links. Instead, the delete row dialog says what points at the row before it is deleted, and offers to deal with it in the same transaction:

- A checkbox, checked by default, deletes the row's links.
- Rows in other tables that reference the row through a foreign key get a checkbox to clear that reference.

Anything left unticked stays behind, pointing at the deleted row's old ID.

.. image:: many-to-many-delete-dialog.webp
   :width: 464px
   :alt: The delete row dialog for row 1 of movies, Alien. A collapsed line reads "Linked to 8 rows via 3 tables", followed by "This can't be undone." Below that, "Anything left unticked stays behind, pointing at this deleted row's old ID." and three ticked checkboxes: "Also delete 8 linked rows", with the note "3 movie_actors rows, 3 movie_crew rows and 2 movie_genres rows.", then "Clear movie_id in 3 reviews rows" and "Clear movie_id in 2 trailers rows", each noting that the rows are kept but will no longer say which movies row they belonged to. The Delete button reads "Delete row and 8 linked rows, clear 5 references".

``reviews`` is a repeatable junction table whose relationship is not configured, so, like ``trailers``, it gets a checkbox to clear its ``movie_id`` rather than having its rows deleted with the links.

See :ref:`many_to_many_deleting` for the full dialog.

.. _many_to_many_guide_creating:

Adding and removing relationships
---------------------------------

The alter table dialog has a "Relationships" section after the columns, listing the table's junction tables.

- "Add relationship…" links the table to another table, to itself, or to a new table. This creates a plain junction table, named after the two tables, such as ``movies_tags``.
- "Remove" drops a relationship's junction table, deleting all of its links. Repeatable junction tables cannot be removed here.

These changes are made along with any changes to the columns, when you click "Apply changes".

.. image:: many-to-many-relationships.webp
   :width: 767px
   :alt: The Relationships section of the alter table dialog for movies, with the message "Added a relationship with awards. It is created when you apply the changes." It lists people via movie_actors, 10 links, with extra columns role; people via movie_crew, 9 links, with extra columns job, department and credited; genres via movie_genres, 7 links, struck through and marked WILL BE REMOVED, with an Undo button; users via reviews, 6 links, with extra columns stars and body and the text "Edit or remove this on the reviews table", where reviews is a link; and awards via awards_movies, marked NEW, with an Undo button. Below the list is the "Add relationship…" button.

The create table dialog has the same section, for creating a table with relationships to other tables in one go.

See :ref:`many_to_many_creating` for the junction tables that are created and the dialogs in full.

.. _many_to_many_guide_configuration:

Configuration
-------------

Relationships are shown without any configuration, up to 10 for each table: the first 10 that are detected, see :ref:`many_to_many_detection_limit`. The ``m2m`` table configuration key turns them off for a table, with ``false``, or lists exactly which ones to show, in order, however many there are:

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
                - movie_genres
                - movie_actors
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
                - movie_genres
                - movie_actors

.. tab:: datasette.json

    .. code-block:: json

        {
          "databases": {
            "m2m": {
              "tables": {
                "movies": {
                  "m2m": [
                    "movie_genres",
                    "movie_actors"
                  ]
                }
              }
            }
          }
        }
.. [[[end]]]

Each item in the list can also set a label for the relationship and which extra columns its pills show. Listing a relationship through a repeatable junction table also lets its links be added and removed from the rows they link. Set ``label_column`` on the related table to choose the text shown for its rows.

See :ref:`many_to_many_configuration` and :ref:`table_configuration_m2m`.

.. _many_to_many_guide_api:

Using the JSON API
------------------

Table and row JSON include relationships when they are asked for with ``?_extra=m2m``, such as ``/db/movies.json?_extra=m2m``. Other APIs add, remove and change links, and create and remove relationships. CSV and TSV exports never include relationships.

See :ref:`many_to_many_api`.

.. _many_to_many_reference:

Reference
---------

The sections below describe each part of the many-to-many features in full.

.. _many_to_many_detection:

How relationships are detected
~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~

A table is treated as a junction table for another table if it has exactly two foreign keys, each on a single column, at least one of them points at that other table, and it has no more than three :ref:`extra columns <many_to_many_extra_columns>`. A table with four or more extra columns is a table of things in its own right, such as an ``assets (id, uploader, release, name, url, size, content_type)`` table: its rows are shown on the row page of each row they point to, as a table that points at the row, and not as a relationship. A relationship through such a table can still be listed in the :ref:`m2m configuration <many_to_many_guide_configuration>`.

Kinds of junction table
^^^^^^^^^^^^^^^^^^^^^^^

Every junction table is one of three kinds:

- A **plain junction table** has nothing but its two foreign key columns, apart from an optional single-column ``INTEGER`` primary key, such as ``movie_genres`` and ``movie_tags`` below.
- A **junction table with extra columns** has columns that describe each link, its :ref:`extra columns <many_to_many_extra_columns>`, and each pair of rows appears in it only once: its primary key, or a unique index or constraint without a ``where`` clause, is exactly its two foreign key columns, in either order. ``movie_actors`` above, with its ``role``, is one.
- A **repeatable junction table** has columns of its own, and the same pair of rows can appear in it more than once, such as a ``reviews (id, movie_id, user_id, stars, body)`` table where a user can review a movie twice. These are described :ref:`below <many_to_many_repeatable>`.

Plain junction tables and junction tables with extra columns are **junction tables whose links can be edited**: links can be added, removed and changed through them from the rows they link, including the values of their extra columns, in the row edit and insert dialogs and with the :ref:`write API <M2MWriteView>`, without any configuration. A link is found by its pair of rows, whatever the junction table's primary key. These are plain junction tables:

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

A plain junction table stays plain even if nothing stops a pair from appearing twice, since a second row with nothing but the same two keys says nothing more.

Hidden columns of virtual tables and generated columns are not counted as columns. ``WITHOUT ROWID`` makes no difference.

Some examples, for a table with foreign keys ``a`` and ``b``:

.. list-table::
   :header-rows: 1

   * - Columns, primary key and indexes
     - Kind
   * - ``a``, ``b``, with no primary key, or primary key ``(a, b)``
     - Plain
   * - ``id INTEGER PRIMARY KEY``, ``a``, ``b``
     - Plain
   * - ``a``, ``b``, ``role``, primary key ``(a, b)`` or ``(b, a)``
     - Extra columns
   * - ``id INTEGER PRIMARY KEY``, ``a``, ``b``, ``role``, with a unique index or ``UNIQUE`` constraint on ``(a, b)``
     - Extra columns
   * - ``id INTEGER PRIMARY KEY``, ``a``, ``b``, ``note``, with no unique index on the pair, or only a partial one with a ``where`` clause
     - Repeatable
   * - ``a``, ``b``, ``n``, primary key ``(a, b, n)``: only a key on exactly the two foreign key columns counts
     - Repeatable
   * - ``id TEXT PRIMARY KEY``, ``a``, ``b``: the ``id`` is a column of its own, not the rowid
     - Repeatable

To make a repeatable junction table's links editable from the related rows, add a unique index on its two foreign key columns, if each pair should only appear once, or list the relationship in the :ref:`m2m table configuration <table_configuration_m2m>`.

The ``junction_kind`` key of the :ref:`m2m extra <json_api_m2m_extra>` says which kind a relationship's junction table is: ``plain``, ``extra_columns`` or ``repeatable``.

Tables that are not junction tables
^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^

A table with three or more foreign keys is not treated as a junction table. Nor is a table with a foreign key to itself, such as a ``categories`` table with a ``parent_id``, unless it is a plain junction table or a junction table with extra columns. Relationships through tables like these can still be shown by listing them in the :ref:`m2m table configuration <table_configuration_m2m>`.

.. _many_to_many_detection_limit:

At most 10 relationships for each table
^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^

A table without an ``m2m`` configuration list shows at most 10 relationships: the first 10 that are detected, in the order of their junction tables' names, counting a :ref:`self-referential junction table <many_to_many_self_referential>` as two, one for each direction. One of those 10 that cannot be shown, for example because the actor cannot view its related table, is not replaced by the next one, so fewer than 10 may be shown.

The others are not shown, just as if a configuration list had left them out. They are not columns on the table page, sections on the row page, entries in the ``m2m`` extra or fields in the row edit and insert dialogs, but ``?_m2m.`` filters, ``?_facet_m2m=``, the filter form's "Related tables", the write APIs and the delete row dialog work with them as before, and ``GET /<database>/<table>/-/m2m`` and the alter table dialog list them as not shown. The table and row pages say how many relationships were detected, and the ``m2m`` extra has an :ref:`m2m_capped <json_api_m2m_extra>` key with that number. The number counts every relationship detected from the database schema, including any that the actor cannot see or that are not shown for another reason.

To show more than 10, or to choose which ones are shown, list them in the :ref:`m2m table configuration <table_configuration_m2m>`.

Relationships are only shown for tables with a single-column primary key. Tables with a compound primary key, tables without a primary key that use ``rowid``, and views do not show them.

.. _many_to_many_repeatable:

Repeatable junction tables
~~~~~~~~~~~~~~~~~~~~~~~~~~

A repeatable junction table has columns of its own and can link the same pair of rows more than once. In ``reviews (id, movie_id, user_id, stars, body)`` a user can review a movie twice, and there is one row for each review.

Relationships through these tables are shown with one pill for each link, and can be filtered and faceted. They differ from other relationships in three ways:

- **Links are edited on the junction table, not from the related rows.** A review is edited on the ``reviews`` table, and the right half of each split pill links to its row there. The row edit and insert dialogs have no field for these links, and the link :ref:`write API <M2MWriteView>` and the ``m2m`` key of the row update and insert APIs refuse them.
- **Deleting a row does not delete its links.** The :ref:`delete row dialog <many_to_many_deleting>` offers to clear the column that points at the deleted row instead, and the row delete API refuses to delete them.
- **The relationship is only shown if the foreign key column that points at the table is indexed**, as the first column of an index without a ``where`` clause. These are often large tables, where showing the relationship without an index would make the page slow:

  .. code-block:: sql

      create index reviews_movie_id on reviews(movie_id);

Listing the relationship in the :ref:`m2m table configuration <table_configuration_m2m>` changes all three: its links can then be added and removed from the rows they link, given the :ref:`permissions <many_to_many_permissions>`, they can be deleted along with a row, and the relationship is shown whether or not it is indexed. For a configured relationship like that:

- the related row is counted once. It has one pill, or a split pill for each link when :ref:`its extra column values are shown <many_to_many_pill_columns>`.
- a related row that is linked already can be linked again, with other values for the extra columns: a second review by the same user. Adding a link with the same values as one that exists does nothing.
- removing the related row removes every link between the two rows - every one of that user's reviews of that movie.
- the extra columns of its links cannot be changed through the relationship, since a related row does not identify a single link. Edit them in the junction table itself.

.. _many_to_many_names:

Relationship names
~~~~~~~~~~~~~~~~~~

Each relationship has a name. It is used in the :ref:`m2m table configuration <table_configuration_m2m>`, by the ``?_m2m.NAME=`` filters, by the write APIs and as the relationship's key in the JSON API.

The name is usually the name of the junction table, such as ``movie_actors``. When the junction table's name is not enough to identify the relationship, the name is ``junction.column``, where ``column`` is the junction table column that points at the related table.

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

This gives two relationships, one in each direction:

- ``related_movies.related_id``, labelled ``movies (related_id)``, lists the movies in the ``related_id`` column of the links whose ``movie_id`` is the current movie.
- ``related_movies.movie_id``, labelled ``movies (movie_id)``, lists the movies in the ``movie_id`` column of the links whose ``related_id`` is the current movie.

.. _many_to_many_extra_columns:

Extra columns
~~~~~~~~~~~~~

A junction table's **extra columns** are all of its columns apart from its two foreign keys, a single-column ``INTEGER`` primary key and generated columns. They describe each link, such as the ``role`` column in ``movie_actors``, which records the part each actor played in each movie. A column of the junction table's primary key that is not one of its foreign keys is an extra column too, such as ``role`` in ``movie_actors (movie_id, person_id, role)`` with ``primary key (movie_id, person_id, role)``, where it tells apart the links between the same two rows.

Their values are :ref:`shown in pills <many_to_many_pill_columns>` on the table and row pages, can be set and changed in the :ref:`row edit dialog <many_to_many_editing>`, and are returned by the JSON API as the ``through`` object of each link.

- A link that is added without a value for an extra column gets that column's default value, or ``null``.
- A column that is ``NOT NULL`` and has no default, such as ``job text not null``, must be given a value.
- Removing a link deletes its junction table row, along with the values of its extra columns.

The extra columns of links through a :ref:`repeatable junction table <many_to_many_repeatable>` cannot be changed through the relationship, even when it is configured. Edit them in the junction table itself.

.. _many_to_many_configuration:

Configuring relationships
~~~~~~~~~~~~~~~~~~~~~~~~~

The ``m2m`` table configuration key controls which relationships are shown for a table. Without it a table shows the first 10 that are detected, see :ref:`many_to_many_detection_limit`. Set it to ``false`` to show none, or to a list of relationship names to show exactly those, in that order, however many there are, with optional labels and :ref:`pill columns <many_to_many_pill_columns>`. Listing a relationship also lets its links be added and removed from the rows they link when it goes through a :ref:`repeatable junction table <many_to_many_repeatable>`. See :ref:`table_configuration_m2m`.

.. _many_to_many_labels:

Labels
^^^^^^

Related rows are shown using the :ref:`label column <table_configuration_label_column>` of the related table. If the related table has no label column, or a row's label is empty, the value of the key is shown instead. To control the text shown for related rows, set ``label_column`` in the configuration for the related table:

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

.. _many_to_many_table_page:

On the table page
~~~~~~~~~~~~~~~~~

Each relationship is shown as a column at the end of the table, after the table's own columns. The column heading is the label of the relationship - usually the name of the related table - followed by the junction table, for example "people via movie_actors". The "via movie_actors" part links to the junction table, ``/m2m/movie_actors``.

These are not columns of the table, so they do not have the column options menu used for sorting and faceting.

Each cell shows up to 5 related rows as :ref:`pills <many_to_many_pill_columns>`, in descending order of the key stored in the junction table. If a row has more related rows than that, the cell ends with an "N total" link to the related table filtered to just the rows related to this one, for example ``/m2m/people?_m2m.movie_actors=41``.

Related rows are counted up to 10,000: a row with more than that shows "10,000+ total". If the query for a relationship takes too long, its cells show "timed out", see :ref:`many_to_many_performance`.

.. _many_to_many_row_page:

On the row page
~~~~~~~~~~~~~~~

The row page has a "Related rows" section, before the "Referenced by" section, with a heading for each relationship, such as "people through movie_actors". Each heading is followed by up to 20 related rows, shown as pills in the same way as on the table page, or "None" if there are none. If there are any, the heading includes an "N total" link to the full list of related rows. The :ref:`screenshot above <many_to_many_guide_viewing>` shows an example.

The same section then lists the other tables with a foreign key that points at the row, each under a heading such as "reviews where movie_id = this", with an "N total" link to those rows and pills for up to 20 of them, most recent first by primary key. A pill shows the row's :ref:`label column <table_configuration_label_column>`. For a table without one, such as a junction table whose relationship is not shown, it shows the label of the row that table's other foreign key points to, if that row has one, and otherwise the row's primary key. The junction tables of the relationships shown above are not repeated. Tables with no rows that point at this one are listed together in a single sentence at the end.

The "through movie_actors" part of the heading links to the junction table filtered to the links of this row, such as ``/m2m/movie_actors?movie_id=40``. If the junction table's foreign key points at a column other than the primary key, such as a ``slug``, the filter uses this row's value of that column.

.. _many_to_many_referenced_by:

Incoming references
~~~~~~~~~~~~~~~~~~~

A many-to-many relationship is an incoming reference followed by one more hop: another table's foreign key points at this table, and that table's own foreign key points on to a third table. Datasette also shows the incoming references themselves, for any table whose rows are pointed at by foreign keys in other tables. If ``people`` has an ``id`` that a ``dogs.owner_id`` column references, the ``people`` table page gains a "Referenced by" column counting each person's dogs.

A reference is shown when all of these hold:

- The table has a single-column primary key, and is not a view.
- The referencing table is not already displayed on this table as a many-to-many junction: a junction is shown once, as its many-to-many column.
- The actor can view the referencing table.
- The referencing column can use an index: it is the first column of an index on the referencing table, or of its primary key. A reference that is named in the :ref:`related configuration <table_configuration_related>` is shown whether or not its column is indexed.

On the table page, references that have not been promoted (see below) are gathered into one "Referenced by" column, before the many-to-many columns. Each cell lists the references with a count of at least one, as links such as "5 dogs rows" to the referencing table filtered to this row, for example ``/db/dogs?owner_id=1``. If one table references this table through two columns, each count says which column it counts, for example "3 messages rows (sender_id)". A cell lists at most 8 counts, then an "and N more" link to the row page. Counts are worked out up to 10,000: a reference with more than that shows "10,000+", and if the counts query takes too long the cell shows "timed out" instead. On narrow screens each count appears in the row's card under a "Referenced by" heading.

A reference can be **promoted** to a column of its own, showing the referencing rows as pills in the same way as a many-to-many column, by naming it in the :ref:`related configuration <table_configuration_related>`. ``?_m2m_size=`` changes how many pills a promoted column shows, and ``?_nom2m=1`` hides the counts column and the promoted columns along with the many-to-many ones.

Table JSON can include the references with the ``?_extra=referenced_by`` extra, described in :ref:`json_api_referenced_by`, which lists the references of a table.

.. _many_to_many_pill_columns:

Pills
~~~~~

Each related row is shown as a pill that links to its row page.

If the junction table has :ref:`extra columns <many_to_many_extra_columns>`, each link is shown as a split pill: the related row's label on the left, linking to that row, and on the right the link's values, linking to the junction table row that holds them.

- The values shown are those of the first two extra columns, in table order, that hold text or numbers. ``BLOB`` columns are never shown.
- If the junction table has more extra columns than that, the values end with "+N", where N is the number of extra columns not shown.
- Empty values, ``null`` or an empty string, are left out.
- Text values longer than 100 characters are cut to their first 100 characters, unless the URL has ``?_m2m_truncate=0``.
- The right half's tooltip lists every extra column of the link and its value, including those that are not shown.

For example, with ``movie_actors (movie_id, person_id, role)``, ``movie_crew (movie_id, person_id, job, department, credited)`` and ``reviews (id, movie_id, user_id, stars, body)``:

- ``movie_actors``: ``Ada Lovelace | Lead``
- ``movie_crew``: ``The Electric Carnival | Editor · Editing · +1``
- ``reviews``: ``user1 | 2 · First impression: not for me.``
- a junction table with no extra columns, such as ``movie_tags (id, movie_id, tag_id)``: a plain ``space`` pill, since its rows hold nothing but the link

If a pair of rows is linked more than once, there is a split pill for each link, such as ``user1 | 2 · First impression`` and ``user1 | 5 · Second viewing``. Up to 10 links are shown for each related row, followed by a "+ more" link to the junction table filtered to every link between that pair. The "N total" count still counts related rows, so user1 counts once.

Use ``pill_columns`` in the :ref:`m2m table configuration <table_configuration_m2m>` to choose which extra columns are shown for a relationship, up to three of them, or to show none and give the pills no right half:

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

Here ``movie_actors`` shows its ``role`` column, as it would without configuration, ``movie_crew``, which has three extra columns, shows ``job`` followed by "+2", such as ``Ada Lovelace | Editor · +2``, and ``reviews`` shows plain pills.

- ``pill_columns: []`` is the same as ``false``.
- A list names exactly the columns to show, in that order. It can name any extra columns that hold text or numbers.
- If the value is not valid - not a list of column names or ``false``, more than three columns, a column that is not an extra column of the junction table, or a ``BLOB`` column - the pills for that relationship show no values. The error is shown in the tooltip of the relationship's column heading on the table page, and given as ``pill_columns_error`` in the :ref:`m2m extra <json_api_m2m_extra>`.

.. _many_to_many_changing:

Changing what is shown
~~~~~~~~~~~~~~~~~~~~~~

- Add ``?_m2m_size=N`` to the URL of a table or row page to show a different number of related rows for each relationship, up to 100. ``?_m2m_size=0`` shows just the "N total" links.
- Add ``?_nom2m=1`` to remove the relationship columns from the table page and the "Related rows" section from the row page, which also skips their queries. ``?_m2m.`` filters, the filter form and ``?_facet_m2m=`` facets still work with it.
- Use the :ref:`m2m table configuration <table_configuration_m2m>` to turn relationships off for a table, or to choose which ones are shown.

.. _many_to_many_filter_form:

Filter and facet parameters
~~~~~~~~~~~~~~~~~~~~~~~~~~~

``?_m2m.NAME=value`` filters a table to the rows that are related to a row of the related table, by relationship name and the key of that row: ``/m2m/people?_m2m.movie_actors=1`` returns the people linked to movie 1. ``__not``, ``__in`` and ``__notin`` lookups match rows that are not related to it, related to any of a list of keys, or related to none of them. The "N total" links use these filters. They are described in full in :ref:`json_api_table_m2m`.

``?_facet_m2m=NAME`` facets a table by the rows related to it, counting the rows related to each one. Datasette suggests these facets for tables that have a junction table. See :ref:`facet_by_m2m`.

The filter form
^^^^^^^^^^^^^^^

The filter form at the top of the table page lists relationships in a "Related tables" group at the end of its column list, and shows each ``?_m2m.`` filter in the URL as a row. A relationship can be matched in four ways:

- "has" (``?_m2m.NAME=value``) - rows related to that row.
- "does not have" (``?_m2m.NAME__not=value``) - rows not related to it.
- "has any of" (``?_m2m.NAME__in=value1,value2``) - rows related to at least one of the listed keys.
- "has none of" (``?_m2m.NAME__notin=value1,value2``) - rows related to none of them.

For "has" and "does not have", the value box searches the related table by :ref:`label <many_to_many_labels>` and filters by the key of the row that is chosen. Text typed without choosing a suggestion is matched against labels (ignoring case) and keys when the form is submitted: if nothing matches exactly, the form says so and is not submitted. "has any of" and "has none of" take a comma-separated list of keys.

The list includes every relationship that the actor can use as a filter: first the relationships shown as columns on the table page, then any others that ``?_m2m.`` accepts for the table, such as junction tables with more than two foreign keys.

The search is only available when the actor can view the related table and the junction table's foreign key points at the related table's primary key. Otherwise, and without JavaScript, the value box takes the key.

.. _many_to_many_editing:

Editing links in the row dialogs
~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~

The row edit dialog has a field for each relationship the actor can edit, under a "Related rows" heading after the row's columns. The insert row dialog has the same fields, for choosing rows to link the new row to.

- Relationships through :ref:`repeatable junction tables <many_to_many_repeatable>` have no field, unless they are :ref:`configured <table_configuration_m2m>`. When they are, links can be added and removed. A row that is linked already can be chosen again to add another link to it, with extra column values of its own. The extra columns of existing links are shown without being editable.
- Searching for rows to link is only available when the junction table's foreign key points at the related table's primary key.

When a link is added through a junction table with :ref:`extra columns <many_to_many_extra_columns>`, a form opens for their values. Columns left blank are saved empty, or with their default value. A ``NOT NULL`` column with no default, such as ``job``, must be filled in.

Removing a link deletes its junction table row, along with the values of its extra columns. The dialog says which values will be deleted before the row is saved.

A new related row can be created from the search box, from just the label that was typed. This is offered when:

- the actor has the :ref:`actions_insert_row` permission on the related table,
- the related table has a :ref:`label column <many_to_many_labels>`,
- its primary key is either a single ``INTEGER`` primary key that SQLite assigns or the label column itself, and
- every other column can be null or has a default.

If the label column is unique and a row with exactly that label exists when the row is saved, that row is linked instead. The ``can_create`` key of the :ref:`m2m extra <json_api_m2m_extra>` says when creating is offered.

Nothing is changed until the row is saved. The row and all of its link changes, including new related rows, are then saved by one request, in one transaction: if any part of it fails, such as a missing permission or a value that SQLite rejects, nothing is saved, and the dialog stays open with the changes still in place. Up to 1,000 link changes can be saved at once.

The dialogs use the ``m2m`` key of the :ref:`row update <RowUpdateView_m2m>` and :ref:`row insert <TableInsertView_m2m>` APIs. The permissions they need are listed under :ref:`many_to_many_permissions`.

.. _many_to_many_deleting:

Deleting rows
~~~~~~~~~~~~~

Datasette does not turn on SQLite's foreign key enforcement, so deleting a row does not delete anything that points at it, even where a foreign key is declared with ``ON DELETE CASCADE``. Its links are left behind, along with the values of their :ref:`extra columns <many_to_many_extra_columns>`, pointing at the deleted row's old ID, and so are rows in other tables with a foreign key to it. If a new row is later given the same primary key, it inherits those links and references.

The delete row dialog says what points at the row before it is deleted: how many rows it is linked to through each relationship, counted up to 10,000, and how many rows of other tables reference it. It then offers these options:

- **Delete the links.** A checkbox, checked by default, deletes the row's links through plain junction tables and junction tables with extra columns (:ref:`many_to_many_detection`). This needs the :ref:`actions_delete_row` permission on each junction table: links the actor cannot delete are listed as links that will be left behind.
- **Clear references.** Each other table that references the row through a foreign key gets a checkbox, checked by default, that keeps its rows and sets that column to null. If Datasette could not work out which of those tables are junction tables, the error is logged and the checkboxes start unchecked, since clearing a junction table's foreign key would leave rows that link nothing. A column can't be cleared if it is ``NOT NULL`` or part of its table's primary key, or if the actor does not have the :ref:`actions_update_row` permission on its table. The dialog warns about those references, which are left pointing at the deleted row's old ID.
- **Repeatable junction tables.** A :ref:`repeatable junction table <many_to_many_repeatable>` whose relationship is not configured is treated like any other table that references the row: its foreign key can be cleared, but its rows are never deleted. If the relationship is :ref:`configured <table_configuration_m2m>`, there is a choice of three: keep its rows and clear their foreign key, delete them, or leave them as they are. The first is the default, or the last when the column can't be cleared, or deleting them if the foreign key is declared with ``ON DELETE CASCADE``.

Anything left unticked stays behind, pointing at the deleted row's old ID. Clearing references, deleting the links and deleting the row happen in one transaction.

Links through a junction table that the :ref:`m2m table configuration <table_configuration_m2m>` hides are still deleted by the links checkbox, not offered as a column to clear.

If the dialog cannot find out what points at the row, it says so, and the row can then be deleted without deleting links or clearing references.

The dialog uses the ``delete_m2m`` and ``clear_references`` keys of the :ref:`row delete API <RowDeleteView_delete_m2m>`, and the ``m2m``, ``foreign_key_tables`` and ``foreign_key_details`` row extras to find out what points at the row.

.. _many_to_many_creating:

Creating and removing relationships
~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~

Creating a relationship between two tables creates a plain junction table for it. For ``movies`` and ``tags`` this is:

.. code-block:: sql

    CREATE TABLE movies_tags (
       movies_id INTEGER NOT NULL REFERENCES movies(id),
       tags_id INTEGER NOT NULL REFERENCES tags(id),
       PRIMARY KEY (movies_id, tags_id)
    );
    CREATE INDEX idx_movies_tags_tags_id ON movies_tags (tags_id);

- The junction table is named after the two tables, in alphabetical order, as `sqlite-utils <https://sqlite-utils.datasette.io/>`__ names them, or it can be given a name of its own. If that name is taken by any table, view, index or trigger, ``_2``, ``_3`` and so on are added. A name that is given and taken is an error that says what has it.
- Its columns are named ``<table>_id`` and have the plain SQLite type of the primary key they reference: ``INTEGER``, ``TEXT``, ``REAL``, ``BLOB`` or ``NUMERIC``. A link to a table with a ``text`` or ``varchar(255)`` primary key, such as ``genres (slug text primary key)``, uses a ``TEXT`` column. A primary key with no declared type gets a column with none.
- Its primary key is made of the two columns, so each pair of rows can only be linked once, and also indexes the first column. The index is for looking up links from the other table.
- It has no :ref:`extra columns <many_to_many_extra_columns>`. Add them afterwards by altering the junction table, and the row edit dialog will show them on each link.
- A table can be linked to itself: the junction table for ``movies`` and ``movies`` is ``movies_movies``, with the columns ``movies_id`` and ``related_movies_id``, and gives two :ref:`self-referential relationships <many_to_many_self_referential>`.

Both tables need a single-column primary key. A relationship cannot be created for a table with a compound primary key, or for a table with no primary key that uses ``rowid``.

The new relationship is shown on the table and row pages, and in the row edit dialog, straight away, unless the :ref:`m2m table configuration <table_configuration_m2m>` of the table lists its relationships or turns them off. Datasette does not change the configuration: add the new relationship's name to the list to show it. The dialogs say when this is the case.

Removing a relationship drops its junction table, deleting all of its links and the values of their extra columns. Only relationships through plain junction tables and junction tables with extra columns can be removed this way, since the rows of :ref:`repeatable junction tables <many_to_many_repeatable>` hold data of their own.

.. _many_to_many_creating_ui:

In the alter table dialog
^^^^^^^^^^^^^^^^^^^^^^^^^

The alter table dialog has a "Relationships" section after the columns. It lists the junction tables that link the table to other tables, each with the related table, the junction table, its number of links and any extra columns, and says if a relationship is not shown because of the table's configuration. The :ref:`screenshot above <many_to_many_guide_creating>` shows an example.

- "Add relationship…" links the table to another table in the database, to the table itself, or to a new table. Another table is found by typing part of its name in a search box, which suggests the database's tables using the :ref:`jump API <JumpView>`. The other table needs a single-column primary key: a table without one can be chosen, and is refused, with the reason, when the changes are applied. A new table is created with an ``id`` integer primary key and one text column, ``name`` unless another name is given, which is used as its :ref:`label <many_to_many_labels>`. The junction table name is suggested, and can be changed. The suggestion is the two table names joined by ``_``, with ``_2``, ``_3`` and so on added if a table or view the actor can see already has that name. If the suggested name is not changed, Datasette chooses it when the changes are applied, or the next free name if something the dialog cannot see, such as an index or a table the actor cannot view, already has it. A name that is typed and taken is reported when the changes are applied, and the changes stay in the dialog: undo the relationship and add it again with another name.
- "Remove" is offered for relationships through plain junction tables and junction tables with extra columns, to actors with the :ref:`actions_drop_table` permission on the junction table. A :ref:`repeatable junction table <many_to_many_repeatable>` can't be removed here: its entry links to its own table page.

Nothing is created or dropped straight away. Changes to relationships are reviewed and applied together with changes to the columns, in a single transaction: if any of them fails, none of them are applied. Each relationship to be removed has to be confirmed with a checkbox that says how many rows its junction table holds, since removing it cannot be undone.

In the create table dialog
^^^^^^^^^^^^^^^^^^^^^^^^^^

The create table dialog has the same "Relationships" section, for creating a table with relationships to existing tables, to the new table itself or to other new tables. They are created in the same transaction as the table: if one of them cannot be created, nothing is. The new table needs a single-column primary key. Tables created from data do not have this section.

These dialogs use the :ref:`relationships API <M2MRelationshipsView>`, the ``add_m2m`` and ``drop_m2m`` operations of the :ref:`alter table API <TableAlterView_m2m>` and the ``m2m`` key of the :ref:`create table API <TableCreateView>`. They look up suggested junction table names one at a time with the :ref:`table schema <TableSchemaView>` JSON. The alter table dialog counts the rows of a junction table it is about to drop with the :ref:`drop table API <TableDropView>`, without ``confirm``.

.. _many_to_many_api:

The JSON API
~~~~~~~~~~~~

Table and row JSON only include many-to-many data when it is asked for, using these :ref:`extras <json_api_extra>`, described in :ref:`json_api_m2m`:

- ``?_extra=m2m`` describes each relationship, with the related rows of every row on the page and their links. See :ref:`json_api_m2m_extra`.
- ``?_extra=m2m_through`` returns the extra columns of the links of each row of a table filtered with ``?_m2m.NAME=value``, such as each actor's ``role`` in a movie, keyed by row path. See :ref:`json_api_m2m_through`.

``?_m2m_size=``, ``?_m2m_truncate=0`` and ``?_nom2m=1`` work for JSON as they do for the HTML pages, see :ref:`json_api_table_arguments`.

These APIs change links and relationships:

- ``POST /<database>/<table>/<row-pks>/-/m2m/<relationship>`` adds, removes and changes a row's links: :ref:`M2MWriteView`.
- The ``m2m`` key of the :ref:`row update <RowUpdateView_m2m>` and :ref:`row insert <TableInsertView_m2m>` APIs changes a row's links along with its columns, in one transaction.
- The ``delete_m2m`` and ``clear_references`` keys of the :ref:`row delete API <RowDeleteView_delete_m2m>` delete a row's links, and clear other rows' references to it, along with the row.
- ``GET /<database>/<table>/-/m2m`` lists a table's junction tables: :ref:`M2MRelationshipsView`.
- The ``add_m2m`` and ``drop_m2m`` operations of the :ref:`alter table API <TableAlterView_m2m>` create and remove relationships, on their own or along with other changes to the table, and the ``m2m`` key of the :ref:`create table API <TableCreateView>` creates them along with a new table.

.. _many_to_many_csv:

CSV and TSV export
^^^^^^^^^^^^^^^^^^

Relationships are never included in :ref:`CSV and TSV exports <csv_export>`. An export has the table's own columns only, with or without ``?_extra=m2m`` or ``?_extra=m2m_through`` in the URL, and whether or not it streams every row. Use the JSON API to export related rows, or export the junction table itself.

.. _many_to_many_performance:

Performance and limits
~~~~~~~~~~~~~~~~~~~~~~

Showing relationships does not change the SQL query used for the table. Instead, Datasette runs one extra query for each relationship, which fetches the related rows and counts for every row on the current page at once. These queries only run for the HTML table and row pages, and for JSON that asks for the ``m2m`` extra.

Each of these queries is subject to the :ref:`setting_facet_time_limit_ms` time limit. If a query takes longer than that, the cells for that relationship show "timed out", and the rest of the page is shown as normal. The same limit applies to the counts in the delete row dialog and to the link counts listed in the alter table dialog. The number of rows the alter table dialog shows before a relationship is removed is an exact count, made under the :ref:`setting_sql_time_limit_ms` time limit: if that is exceeded the dialog says the rows could not be counted.

The queries look up links using the junction table's foreign key columns, so both of those columns should be indexed. A primary key covering both columns, such as ``primary key (movie_id, person_id)``, acts as an index on its first column, so you only need to add an index for the second one:

.. code-block:: sql

    create index movie_actors_person_id on movie_actors(person_id);

Without these indexes, large junction tables are likely to time out. Relationships through :ref:`repeatable junction tables <many_to_many_repeatable>` are not shown at all without an index, unless they are configured.

Limits
^^^^^^

.. list-table::
   :header-rows: 1

   * - Limit
     - Value
   * - Related rows shown for each row on the table page
     - 5, change with ``?_m2m_size=``
   * - Related rows shown for each relationship on the row page, and returned by the write APIs
     - 20, change with ``?_m2m_size=``
   * - Largest ``?_m2m_size=``
     - 100
   * - Related rows counted for each row, and links counted for each junction table
     - 10,000, shown as "10,000+"
   * - Links shown for each related row, when a pair can be linked more than once
     - 10, with a "+ more" link
   * - Characters of each text value of an extra column shown in pills and the ``m2m`` extra
     - 100, unless ``?_m2m_truncate=0``
   * - ``add``, ``update`` and ``remove`` items in one request
     - 1,000 in all, across the three lists of the link API, or across every relationship in the ``m2m`` key of the row update and row insert APIs
   * - Relationships created with one create table request
     - 20
   * - Relationships shown for a table without an ``m2m`` configuration list
     - 10, the first detected: list them in the :ref:`configuration <table_configuration_m2m>` to show more, see :ref:`many_to_many_detection_limit`

.. _many_to_many_json:

SQLite's JSON functions
^^^^^^^^^^^^^^^^^^^^^^^

The queries that fetch related rows for display use SQLite's `JSON functions <https://www.sqlite.org/json1.html>`__. These are built into SQLite 3.38.0 and later, and into most builds of earlier versions.

On a build of SQLite without them, relationships are not displayed and nothing fails: the table and row pages, the filter form and the row dialogs have no relationship columns or fields, and ``?_extra=m2m`` returns ``{}`` with an ``m2m_error`` key that says why. Everything that does not display related rows still works, including ``?_m2m.`` filters, ``?_facet_m2m=``, the write APIs and deleting a row along with its links.

Datasette's own permission checks also use the JSON functions, so a build without them is not supported by Datasette as a whole.

.. _many_to_many_permissions:

Permissions
~~~~~~~~~~~

A relationship is only shown, and only returned by the JSON API, if the actor has the :ref:`actions_view_table` permission for both its junction table and its related table. Links cannot be changed in a database that is :ref:`immutable <performance_immutable_mode>`, or through a :ref:`repeatable junction table <many_to_many_repeatable>` unless the relationship is :ref:`configured <table_configuration_m2m>`.

.. list-table::
   :header-rows: 1

   * - To
     - The actor needs
   * - See a relationship, and use it with ``?_m2m.`` filters and ``?_facet_m2m=``
     - :ref:`actions_view_table` on the junction table, and on the related table to see it on the table and row pages
   * - Add links
     - :ref:`actions_insert_row` on the junction table
   * - Change the extra columns of links
     - :ref:`actions_update_row` on the junction table
   * - Remove links
     - :ref:`actions_delete_row` on the junction table
   * - Create a related row from a label, and link it
     - :ref:`actions_insert_row` on the related table and on the junction table
   * - Edit a row's links with the link API, or with a row update that only changes links
     - :ref:`actions_view_table` on the table, the junction table and the related table, plus the permissions above for the change
   * - Edit a row and its links in the row edit dialog, or with a row update that also changes columns
     - :ref:`actions_update_row` on the table, plus the permissions for the links
   * - Insert a row with its links, in the insert row dialog or with the row insert API
     - :ref:`actions_insert_row` and :ref:`actions_view_table` on the table, plus the permissions for the links
   * - Delete a row along with its links
     - :ref:`actions_delete_row` on the table and on each junction table
   * - Clear references to a deleted row
     - :ref:`actions_update_row` and :ref:`actions_view_table` on each referencing table
   * - List a table's relationships
     - :ref:`actions_view_table` on the table. Only junction tables and related tables the actor can view are listed
   * - Create a relationship
     - :ref:`actions_create_table` on the database, and :ref:`actions_view_table` on both tables
   * - Remove a relationship
     - :ref:`actions_drop_table` on the junction table, and :ref:`actions_view_table` on the table and the junction table

Adding and removing relationships with the :ref:`alter table API <TableAlterView_m2m>` does not need :ref:`actions_alter_table`, unless the same request also changes the table.
