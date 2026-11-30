.. _many_to_many:

Many-to-many relationships
==========================

A many-to-many relationship connects rows in one table to any number of rows in another table, and the other way round. A movie can have many actors, and an actor can appear in many movies.

SQLite models this with a **junction table**, which has a foreign key to each of the two tables it connects. Each row in a junction table is a **link** between one row of each table. Datasette detects junction tables and shows each row's **related rows** - the rows it is linked to - on the table and row pages. The way two tables are connected through one junction table is called a **relationship**, and each relationship has a :ref:`name <many_to_many_names>`.

.. image:: many-to-many-table.webp
   :width: 1064px
   :alt: A movies table in Datasette. A column headed "people via movie_actors" shows each movie's actors as pills split in two, such as "Sigourney Weaver | Ripley", and a column headed "genres via movie_genres" shows plain pills such as "Science fiction".

The ``movies`` table in this screenshot shows two relationships. Its actors come through a ``movie_actors`` junction table that also records each actor's ``role``, shown in the second half of each pill. Its genres come through a ``movie_genres`` junction table with no other columns.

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

.. _many_to_many_detection:

How relationships are detected
------------------------------

A table is treated as a junction table for another table if it has exactly two foreign keys, each on a single column, and at least one of them points at that other table.

Kinds of junction table
~~~~~~~~~~~~~~~~~~~~~~~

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

A plain junction table stays plain even if nothing stops a pair from appearing twice, since a second row with nothing but the same two keys says nothing more. Hidden columns of virtual tables are not counted as columns, but generated columns are. ``WITHOUT ROWID`` makes no difference. Some examples, for a table with foreign keys ``a`` and ``b``:

.. list-table::
   :header-rows: 1

   * - Columns, primary key and indexes
     - Kind
   * - ``a``, ``b``, with no primary key, or primary key ``(a, b)``
     - Plain
   * - ``id INTEGER PRIMARY KEY``, ``a``, ``b``
     - Plain
   * - ``a INTEGER PRIMARY KEY``, ``b``: one foreign key is the primary key, and there are no other columns
     - Plain
   * - ``a``, ``b``, ``role``, primary key ``(a, b)`` or ``(b, a)``
     - Extra columns
   * - ``id INTEGER PRIMARY KEY``, ``a``, ``b``, ``role``, with a unique index or ``UNIQUE`` constraint on ``(a, b)``
     - Extra columns
   * - ``a``, ``b``, ``role``, no primary key, with a unique index on ``(a, b)``
     - Extra columns
   * - ``id INTEGER PRIMARY KEY``, ``a``, ``b``, ``note``, with no unique index on the pair
     - Repeatable
   * - The same with a unique index on ``(a, b, note)``, or a partial unique index on ``(a, b)`` with a ``where`` clause
     - Repeatable
   * - ``id INT PRIMARY KEY`` or ``id TEXT PRIMARY KEY``, ``a``, ``b``: the ``id`` is a column of its own, not the rowid
     - Repeatable
   * - ``a``, ``b``, ``note``, no primary key
     - Repeatable
   * - ``a``, ``b``, ``n``, primary key ``(a, b, n)``
     - Repeatable
   * - ``a INTEGER PRIMARY KEY``, ``b``, ``note``: one foreign key is the primary key and there are other columns. Only a key on exactly the two foreign key columns counts, so this is repeatable, although each ``a`` can only appear once
     - Repeatable
   * - ``a``, ``b`` and a generated column, no primary key
     - Repeatable

To make a repeatable junction table's links editable from the related rows, add a unique index on its two foreign key columns, if each pair should only appear once, or list the relationship in the :ref:`m2m table configuration <table_configuration_m2m>`.

The ``junction_kind`` key of the :ref:`m2m extra <json_api_m2m_extra>` says which kind a relationship's junction table is: ``plain``, ``extra_columns`` or ``repeatable``.

.. _many_to_many_repeatable:

Repeatable junction tables
~~~~~~~~~~~~~~~~~~~~~~~~~~

A repeatable junction table, such as ``reviews (id, movie_id, user_id, stars, body)``, has columns of its own, and the same pair of rows can appear in it more than once: a user can review a movie twice. Relationships through repeatable junction tables are shown, and can be filtered and faceted by, with one pill for each link. Links through a repeatable junction table can't be edited from the related rows, because a row can be linked to the same row several times; edit them on the junction table itself. The row edit and insert dialogs of the two tables have no link field for them, the link :ref:`write API <M2MWriteView>` and the ``m2m`` key of the row update and insert APIs refuse them, and deleting a row does not delete them unless they are named. Their rows are edited like those of any other table, on the junction table's own pages or with the ordinary row APIs: a review is edited on the ``reviews`` table. The right half of each split pill links to the junction table row, where it can be edited.

They are also only shown if the foreign key column that points at the table is indexed, as the first column of an index without a ``where`` clause. Tables like these are often large tables of data, where showing the relationship without an index would make the page slow:

.. code-block:: sql

    create index reviews_movie_id on reviews(movie_id);

Listing a relationship in the :ref:`m2m table configuration <table_configuration_m2m>` lets actors with the :ref:`permissions <many_to_many_permissions>` add, remove and change its links from the rows they link, whatever the kind of its junction table, and shows it whether or not it is indexed.

Tables that are not junction tables
~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~

A table with three or more foreign keys is not treated as a junction table. Nor is a table with a foreign key to itself, such as a ``categories`` table with a ``parent_id``, unless it is a plain junction table or a junction table with extra columns. Relationships through tables like these can still be shown by listing them in the :ref:`m2m table configuration <table_configuration_m2m>`.

Relationships are only shown for tables with a single-column primary key. Tables with a compound primary key, tables without a primary key that use ``rowid``, and views do not show them.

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

A junction table's **extra columns** are all of its columns apart from its two foreign keys, a single-column ``INTEGER`` primary key and generated columns. They describe each link, such as the ``role`` column in ``movie_actors``, which records the part each actor played in each movie.

Their values are :ref:`shown in pills <many_to_many_pill_columns>` on the table and row pages, can be set and changed in the :ref:`row edit dialog <many_to_many_editing>`, and are returned by the JSON API as the ``through`` object of each link. A link that is added without a value for an extra column gets that column's default value, or ``null``. A column that is ``NOT NULL`` and has no default, such as ``job text not null``, must be given a value. Removing a link deletes its junction table row, along with the values of its extra columns.

A :ref:`repeatable junction table <many_to_many_repeatable>` can link the same pair of rows more than once: ``reviews (id, movie_id, user_id, stars, body)`` has one row for each review, and a user can review a movie twice. Its links can only be edited from the related rows if the relationship is listed in the :ref:`m2m table configuration <table_configuration_m2m>`. For a relationship like that:

- the related row is counted once. It has one pill, or a split pill for each link when :ref:`its extra column values are shown <many_to_many_pill_columns>`.
- removing the related row removes every link between the two rows - every one of that user's reviews of that movie.
- the extra columns of its links cannot be changed through the relationship, since a related row does not identify a single link. Edit them in the junction table itself.

.. _many_to_many_configuration:

Configuring relationships
-------------------------

The ``m2m`` table configuration key controls which relationships are shown for a table. Set it to ``false`` to show none, or to a list of relationship names to show exactly those, in that order, with optional labels and :ref:`pill columns <many_to_many_pill_columns>`. Listing a relationship also lets its links be edited from the rows they link when it goes through a :ref:`repeatable junction table <many_to_many_repeatable>`. See :ref:`table_configuration_m2m`.

.. _many_to_many_labels:

Labels
~~~~~~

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
-----------------

Each relationship is shown as a column at the end of the table, after the table's own columns. The column heading is the label of the relationship - usually the name of the related table - followed by the junction table, for example "people via movie_actors". The "via movie_actors" part links to the junction table, ``/m2m/movie_actors``. These are not columns of the table, so they do not have the column options menu used for sorting and faceting. In the narrow card layout used on small screens, each card labels the relationship's value "people (via movie_actors)", as plain text.

Each cell shows up to 5 related rows as :ref:`pills <many_to_many_pill_columns>`, in descending order of the key stored in the junction table. If a row has more related rows than that, the cell ends with an "N total" link to the related table filtered to just the rows related to this one, for example ``/m2m/people?_m2m.movie_actors=41``. Related rows are counted up to 10,000: a row with more than that shows "10,000+ total". If the query for a relationship takes too long, its cells show "timed out", see :ref:`many_to_many_performance`.

.. _many_to_many_row_page:

On the row page
---------------

The row page has a "Related rows" section, before the "Referenced by" section, with a heading for each relationship, such as "people via movie_actors". Each heading is followed by up to 20 related rows, shown as pills in the same way as on the table page, or "None" if there are none. If there are any, the heading includes an "N total" link to the full list of related rows.

.. image:: many-to-many-row-page.webp
   :width: 780px
   :alt: The Related rows section of the row page for the movie Alien. Under "people via movie_actors 3 total" are split pills such as "Sigourney Weaver | Ripley". Under "people via movie_crew 3 total" are pills such as "Ridley Scott | Director · Directing · +1". Under "genres via movie_genres 2 total" are plain pills, "Horror" and "Science fiction". Under "users via reviews 2 total" are three pills: two for popcorn_pat, "3 · Slow first half." and "5 · Much better second time.", and one for nightowl, "5 · Still terrifying."

Here ``movie_crew`` is a junction table with three extra columns, so its pills show two values and "+1", and ``reviews`` is a :ref:`repeatable junction table <many_to_many_repeatable>` in which popcorn_pat has reviewed Alien twice, so popcorn_pat has two pills but is counted once in "2 total".

The "via movie_actors" part of the heading links to the junction table filtered to the links of this row, the rows whose column that points at this table holds this row's value, such as ``/m2m/movie_actors?movie_id=40``. For a :ref:`self-referential relationship <many_to_many_self_referential>` that is the column for that direction, so movie 40's ``related_movies.movie_id`` heading links to ``/m2m/related_movies?related_id=40``. If the junction table's foreign key points at a column other than the primary key, such as a ``slug``, the filter uses this row's value of that column.

.. _many_to_many_pill_columns:

Pills
-----

Each related row is shown as a pill that links to its row page, on the table page, in the narrow card layout and in the "Related rows" section of the row page.

If the junction table has :ref:`extra columns <many_to_many_extra_columns>`, not counting columns of its primary key, each link is shown as a split pill: the related row's label on the left, linking to that row, and on the right, on a lighter background, the link's values, linking to the junction table row that holds them. The values shown are those of the first two extra columns, in table order, that hold text or numbers, separated by a middle dot. If the junction table has more extra columns than that, the values end with "+N", after another middle dot and in a lighter weight, where N is the number of extra columns not shown, including any ``BLOB`` columns. A column holds text or numbers if its declared type has text, integer, real or numeric `affinity <https://www.sqlite.org/datatype3.html#type_affinity>`__, or it has no declared type. ``BLOB`` columns are never shown, only counted.

For example, with ``movie_actors (movie_id, person_id, role)``, ``movie_crew (movie_id, person_id, job, department, credited)`` and ``reviews (id, movie_id, user_id, stars, body)``:

- ``movie_actors``: ``Ada Lovelace | Lead``
- ``movie_crew``: ``The Electric Carnival | Editor · Editing · +1``
- ``reviews``: ``user1 | 2 · First impression: not for me.``
- a junction table with only ``BLOB`` extra columns: ``Ada Lovelace | +2``
- a junction table with no extra columns, such as ``movie_tags (id, movie_id, tag_id)``: a plain ``space`` pill, since its rows hold nothing but the link

How each link is shown:

- Empty values, ``null`` or an empty string, are left out, along with their separator. A link with no values to show has a right half of just "+N", such as ``The Velvet Garden | +1``, if the junction table has other extra columns, so the junction table row can still be reached. If it has none, links with no values to show share one plain pill.
- If a pair of rows is linked more than once, there is a split pill for each link, with the same label and that link's values, such as ``user1 | 2 · First impression`` and ``user1 | 5 · Second viewing``. Up to 10 links are shown for each related row, followed by a "+ more" link to the junction table filtered to every link between that pair. The "N total" count still counts related rows, so user1 counts once.
- Text values longer than 100 characters are cut to their first 100 characters, unless the URL has ``?_m2m_full=1``. The row edit dialog always gets them in full. Long values are shortened with an ellipsis before the label is, so the label stays readable, and "+N" stays visible after them.
- Hovering over the left half shows the label in full. The right half's tooltip, which is also its accessible name, lists every extra column of the link and its value, including those that are not shown, such as ``movie_crew row: job: Editor, department: Editing, credited: 1``. ``null`` values are shown as ``null``, empty strings as ``(empty)``, binary values as ``<Binary: N bytes>``, and values cut to 100 characters end with an ellipsis.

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

Here ``movie_actors`` shows its ``role`` column, as it would without configuration, ``movie_crew``, which has three extra columns, shows ``job`` followed by "+2", such as ``Ada Lovelace | Editor · +2``, and ``reviews`` shows plain pills, with no values and no right half. ``pill_columns: []`` is the same as ``false``. A list names exactly the columns to show, in that order, and can name any extra columns that hold text or numbers, however many extra columns the junction table has. "+N" counts the junction table's other extra columns. If it is not a list of column names or ``false``, names more than three columns, a column that is not an extra column of the junction table, or a ``BLOB`` column, the pills for that relationship show no values and no right half. The error is shown in the tooltip of the relationship's column heading on the table page, and given as ``pill_columns_error`` in the :ref:`m2m extra <json_api_m2m_extra>`, for example "Unknown column in pill_columns for movie_crew on movies: jobb. Its extra columns are: job, department, credited".

Changing what is shown
----------------------

- Add ``?_m2m_size=N`` to the URL of a table or row page to show a different number of related rows for each relationship, up to 100. ``?_m2m_size=0`` shows just the "N total" links.
- Add ``?_nom2m=1`` to remove the relationship columns from the table page and the "Related rows" section from the row page, which also skips their queries. ``?_m2m.`` filters, the filter form and ``?_facet_m2m=`` facets still work with it.
- Use the :ref:`m2m table configuration <table_configuration_m2m>` to turn relationships off for a table, or to choose which ones are shown.

.. _many_to_many_filter_form:

Filtering and faceting
----------------------

``?_m2m.NAME=value`` filters a table to the rows that are related to a row of the related table, by relationship name and the key of that row: ``/m2m/people?_m2m.movie_actors=1`` returns the people linked to movie 1. ``__not``, ``__in`` and ``__notin`` lookups match rows that are not related to it, related to any of a list of keys, or related to none of them. The "N total" links use these filters. They are described in full in :ref:`json_api_table_m2m`.

``?_facet_m2m=NAME`` facets a table by the rows related to it, counting the rows related to each one. Datasette suggests these facets for tables that have a junction table. See :ref:`facet_by_m2m`.

The filter form
~~~~~~~~~~~~~~~

The filter form at the top of the table page shows each ``?_m2m.`` filter in the URL as a row, like a column filter. The first list in the row shows the relationship, labelled with the related table and the junction table, for example "blog_tag (via blog_blogmark_tags)". The second shows how it is matched:

- "has" (``?_m2m.NAME=value``) - rows related to that row.
- "does not have" (``?_m2m.NAME__not=value``) - rows not related to it.
- "has any of" (``?_m2m.NAME__in=value1,value2``) - rows related to at least one of the listed keys.
- "has none of" (``?_m2m.NAME__notin=value1,value2``) - rows related to none of them.

For "has" and "does not have", the value box shows the :ref:`label <many_to_many_labels>` of the related row, such as ``coding-agents``, rather than its key. Typing in the box searches the related table by label, and choosing a suggestion filters by that row's key. Text that was typed without choosing a suggestion is matched when the form is submitted, against labels (ignoring case) and keys: if nothing matches exactly, the form says so and is not submitted. "has any of" and "has none of" take a comma-separated list of keys.

To add a filter, choose a relationship from the "Related tables" group at the end of the column list in the empty row at the bottom of the form, then choose a related row. Remove a filter with its delete button, or by choosing "- remove filter -", then apply the filters. A table filtered by the same relationship more than once, such as ``?_m2m.blog_blogmark_tags=1&_m2m.blog_blogmark_tags=2`` (rows related to both), shows one row for each value.

The list includes every relationship that the actor can use as a filter: first the relationships shown as columns on the table page, then any others that ``?_m2m.`` accepts for the table, such as junction tables with more than two foreign keys. The search is only available when the actor can view the related table and the junction table's foreign key points at the related table's primary key; otherwise the value box takes the key. Without JavaScript the value box also takes the key, for example ``5972``.

.. _many_to_many_editing:

Editing links in the row dialogs
--------------------------------

The row edit dialog, available from the table page and from the "Edit row" item in the row actions menu on the row page, has a field for each relationship the actor can edit, under a "Related rows" heading after the row's columns. The insert row dialog has the same fields, for choosing rows to link the new row to. Relationships through :ref:`repeatable junction tables <many_to_many_repeatable>` have no field, unless they are :ref:`configured <table_configuration_m2m>`. The search box is only available when the junction table's foreign key points at the related table's primary key.

The rows that are currently linked are shown as chips:

- Use the × button on a chip to remove that link.
- If the junction table has :ref:`extra columns <many_to_many_extra_columns>`, each chip shows their values after the label, such as "Ada Lovelace · Lead", with long values shortened. Hover over the chip to see every column and its full value. A row that is linked more than once shows the number of links, such as "user1 · 2 rows", and hovering lists each one.
- To change the extra columns of a link, use the ✎ button on its chip, or click the values. A form opens under the chip with a field for each extra column, the same fields that the dialog uses for the row's own columns. "Done" shows the new values on the chip, marked "edited", and the ↺ button undoes the change.
- When you remove a link that has extra column values, the dialog says what will be deleted, for example "Ada Lovelace will be removed when you save, deleting role: Lead." This always describes the values in the database, even if they were edited in the dialog. Removing a row that is linked more than once says how many junction table rows will be deleted. Use the ↺ button to keep the link, along with any edits to it.
- If the junction table can link the same pair of rows more than once, its extra columns are shown but cannot be edited, and new links are saved with them empty. A note links to the junction table, where they can be edited.
- A row with more than 10 links has a "Filter linked" box. Links that are staged to be added, removed or changed are always shown, whatever the filter is and however many links have been loaded, so the chips always show everything that saving will change, and the summary above them counts the same changes.

To add a link, type in the search box above the chips to search the related table, then choose a row from the suggestions:

- Rows that are already linked are marked as such in the suggestions. If a search finds no rows, the suggestions say so, for example "No matching tags rows".
- If the junction table has extra columns, the form opens for the new link. Columns left blank are saved empty, or with their default value. A ``NOT NULL`` column with no default, such as ``job``, must be filled in before the form can be closed with "Done", or the row saved. Only one form is open at a time: choosing another row while a form has a missing value adds nothing, and says to finish or cancel that form first, keeping the search text.
- If no suggestion has exactly the label that was typed, ignoring case, the suggestions end with "+ Create tags row "No-match"". Choosing it, with the mouse, by touch or with the arrow keys and Enter, adds a "New" chip for a new ``tags`` row with that label, along with its link. Nothing is created until the row is saved, and the × button on the chip takes it off again. Choosing it again for the same text does not add a second chip. If the junction table has required extra columns, the form for them opens first, as for any other new link. If the label column is unique and a row with exactly that label exists when the row is saved, that row is linked instead.
- Creating a row is only offered when the actor has the :ref:`actions_insert_row` permission on the related table, and a row can be created from just its label: the related table has a :ref:`label column <many_to_many_labels>`, its primary key is either a single ``INTEGER`` primary key that SQLite assigns or the label column itself, and every other column can be null or has a default. The ``can_create`` key of the :ref:`m2m extra <json_api_m2m_extra>` says when it is offered.
- Text left in the search box stops the row being saved. The box is focused and says why, for example "No tags row matches "No-match". Pick a suggestion, create it, or clear this box." ("create it," is left out when creating is not offered), or "Pick a suggestion or clear this box." when the text matches rows. The message goes away when the box is emptied or a suggestion is chosen.

.. image:: many-to-many-link-editor.webp
   :width: 744px
   :alt: The row edit dialog for Alien, scrolled to its "people via movie_actors" field. The search box holds "Harry", and its suggestions, open above it, are "Harry Dean Stanton (12)" and "+ Create people row "Harry"". Below the box, "3 linked · 1 to add, 1 to remove" and the chips: "Ian Holm · Ash" marked NEW, "John Hurt · Kane", "Tom Skerritt · Dallas" struck through and marked REMOVED with an undo button, and "Sigourney Weaver · Ripley", followed by "Tom Skerritt will be removed when you save, deleting role: Dallas."

Changes are shown in the dialog, and only saved when the row is saved. Saving is atomic: the row and all of its link changes, including new related rows, are saved by one request, in one transaction. If any part of it fails, such as a missing permission or a value that SQLite rejects, nothing is saved, and the dialog stays open with everything still staged, showing the error, and also under the relationship it is about. While the dialog is saving, the related rows fields cannot be changed. Up to 1,000 link changes can be saved at once.

The dialogs use the ``m2m`` key of the :ref:`row update <RowUpdateView_m2m>` and :ref:`row insert <TableInsertView_m2m>` APIs. The permissions they need are listed under :ref:`many_to_many_permissions`.

.. _many_to_many_deleting:

Deleting rows
-------------

Datasette does not turn on SQLite's foreign key enforcement, so deleting a row does not delete anything that points at it, even where a foreign key is declared with ``ON DELETE CASCADE``. Its links are left behind, along with the values of their :ref:`extra columns <many_to_many_extra_columns>`, pointing at the deleted row's old ID, and so are rows in other tables with a foreign key to it. If a new row is later given the same primary key, it inherits those links and references.

The delete row dialog, on the table page and in the row actions menu of the row page, says what points at the row before it is deleted, and what will happen to it:

- A single line, such as "Linked to 19 rows via 6 tables", that opens when clicked to show one line for each relationship that has links, such as "9 people rows via movie_actors, including role", giving the number of rows in the related table. Counts stop at 10,000, shown as "10,000+", in the single line too: "Linked to 10,000+ rows via 3 tables". The extra columns of the junction table are named, since their values are deleted or left behind with the links. A junction table that can link the same pair of rows more than once also shows its number of rows, such as "2 users rows via reviews (3 reviews rows)". For a relationship that is not shown, the number is the junction table's rows that point at the row. A :ref:`repeatable junction table <many_to_many_repeatable>` whose relationship is not configured is not listed here: it is treated like any other table that references the row, described below.
- A warning for each table that references the row through a foreign key that cannot be cleared, with the reason, linking to those rows: "4 screenings rows reference this row through ``movie_id``, which can't be blank, and will be left pointing at this deleted row's old ID." A column can't be cleared if it is ``NOT NULL`` or part of its table's primary key, or if the actor does not have the :ref:`actions_update_row` permission on its table ("which you don't have permission to change"). Junction tables whose links are listed above are not listed again here.

Then come the options. Above them a single sentence says what leaving a checkbox unticked does: "Anything left unticked stays behind, pointing at this deleted row's old ID.", or, when there is only one checkbox, "If the box below is left unticked, those rows keep pointing at this deleted row's old ID." It is left out when there are no checkboxes.

- A checkbox, checked by default, deletes the links through plain junction tables and junction tables with extra columns (:ref:`many_to_many_detection`), for example "Also delete 20 linked rows". A note under it says how many rows that is in each junction table, such as "9 movie_actors rows and 11 movie_genres rows." A row that is linked to itself through a :ref:`self-referential junction table <many_to_many_self_referential>` is counted once. Relationships whose junction table the actor cannot delete rows from, which needs the :ref:`actions_delete_row` permission, are listed separately as links that will be left behind.
- Relationships through :ref:`repeatable junction tables <many_to_many_repeatable>`, such as a :ref:`configured <table_configuration_m2m>` ``reviews`` table whose rows have stars and text of their own, get a choice of three, under a heading such as "3 reviews rows (each has its own stars and body)": "Keep them, and clear their ``movie_id``", which keeps the rows and sets the column that points at the deleted row to null, and is only offered if that column can be cleared; "Delete them"; and "Leave them pointing at this deleted row's old ID". The first is the default, or the last when the column can't be cleared, or "Delete them" if the foreign key is declared with ``ON DELETE CASCADE``.
- Each other table that references the row through a column that can be cleared gets a checkbox, checked by default, such as "Clear ``user_id`` in 4 reviews rows", with the note "The rows are kept, but will no longer say which users row they belonged to." A table that references the row through two columns gets a checkbox for each. Rows of a junction table whose links can be deleted with the row are never offered as a column to clear, even when the :ref:`m2m table configuration <table_configuration_m2m>` hides the relationship or relationships cannot be shown at all because SQLite lacks its JSON functions: they are deleted with the checkbox above, or, if the actor cannot delete them, listed as links that will be left behind. Repeatable junction tables whose relationships are not configured are treated like any other referencing table: their foreign key can be cleared, but their rows are never deleted.

The notes say the same whatever is chosen. The Delete button says what will happen: "Delete row", "Delete row and 20 linked rows", "Delete row, clear 4 references" or "Delete row and 20 linked rows, clear 4 references". Rows deleted through the choice for a repeatable junction table count as linked rows. Clearing references, deleting the links and deleting the row happen in one transaction. The dialog's body scrolls as one column below the title, with the Cancel and Delete buttons always in view under it.

.. image:: many-to-many-delete-dialog.webp
   :width: 464px
   :alt: The delete row dialog for row 1 of movies, Alien. A collapsed line reads "Linked to 8 rows via 3 tables", followed by "This can't be undone." Below that, "Anything left unticked stays behind, pointing at this deleted row's old ID." and three ticked checkboxes: "Also delete 8 linked rows", with the note "3 movie_actors rows, 3 movie_crew rows and 2 movie_genres rows.", then "Clear movie_id in 3 reviews rows" and "Clear movie_id in 2 trailers rows", each noting that the rows are kept but will no longer say which movies row they belonged to. The Delete button reads "Delete row and 8 linked rows, clear 5 references".

``reviews`` is a repeatable junction table whose relationship is not configured, so, like ``trailers``, it gets a checkbox to clear its ``movie_id`` rather than having its rows deleted with the links.

A row that nothing points at gets the plain dialog. While the dialog is finding out what points at the row it says "Checking what links to this row…", and the Delete button keeps focus but does nothing, so pressing Enter straight away cannot delete the row without its links. If the dialog cannot find out what points at the row, it says so, and the row can then be deleted, without deleting links or clearing references.

The dialog uses the ``delete_m2m`` and ``clear_references`` keys of the :ref:`row delete API <RowDeleteView_delete_m2m>`, and the ``m2m`` and ``referenced_by`` row extras to find out what points at the row. ``referenced_by`` says which references come from junction tables, so the dialog does not depend on which relationships are shown.

.. _many_to_many_creating:

Creating and removing relationships
-----------------------------------

Creating a relationship between two tables creates a plain junction table for it. For ``movies`` and ``tags`` this is:

.. code-block:: sql

    CREATE TABLE movies_tags (
       movies_id INTEGER NOT NULL REFERENCES movies(id),
       tags_id INTEGER NOT NULL REFERENCES tags(id),
       PRIMARY KEY (movies_id, tags_id)
    );
    CREATE INDEX idx_movies_tags_tags_id ON movies_tags (tags_id);

- The junction table is named after the two tables, in alphabetical order, as `sqlite-utils <https://sqlite-utils.datasette.io/>`__ names them, or it can be given a name of its own. If that name is taken by a table you can see, ``_2``, ``_3`` and so on are added. If it is taken by a table you cannot see, Datasette says that name is not available rather than choosing ``_2``, which would reveal that the table exists, and the dialogs let you choose another name.
- Its columns are named ``<table>_id`` and have the same declared type as the primary key they reference, so a link to a table with a ``text`` primary key, such as ``genres (slug text primary key)``, uses a ``TEXT`` column. A declared type that is not a plain type name, such as ``VARCHAR(255)`` or ``DECIMAL(10, 2)``, is left out, so that column has no type.
- Its primary key is made of the two columns, so each pair of rows can only be linked once, and also indexes the first column. The index is for looking up links from the other table.
- It has no :ref:`extra columns <many_to_many_extra_columns>`. Add them afterwards by altering the junction table, and the row edit dialog will show them on each link.
- A table can be linked to itself: the junction table for ``movies`` and ``movies`` is ``movies_movies``, with the columns ``movies_id`` and ``related_movies_id``, and gives two :ref:`self-referential relationships <many_to_many_self_referential>`.

Both tables need a single-column primary key. A relationship cannot be created for a table with a compound primary key, or for a table with no primary key that uses ``rowid``.

The new relationship is shown on the table and row pages, and in the row edit dialog, straight away, unless the :ref:`m2m table configuration <table_configuration_m2m>` of the table lists its relationships or turns them off. Datasette does not change the configuration: add the new relationship's name to the list to show it. The dialogs say when this is the case.

Removing a relationship drops its junction table, deleting all of its links and the values of their extra columns. Only relationships through plain junction tables and junction tables with extra columns can be removed this way, since the rows of :ref:`repeatable junction tables <many_to_many_repeatable>` hold data of their own.

.. _many_to_many_creating_ui:

In the alter table dialog
~~~~~~~~~~~~~~~~~~~~~~~~~

The alter table dialog has a "Relationships" section after the columns. It lists the junction tables that link the table to other tables, each with the related table, the name of the junction table, linking to it, and the number of links, counted up to 10,000. It also names any extra columns, says if a relationship is not shown because of the table's configuration. A :ref:`repeatable junction table <many_to_many_repeatable>` can't be removed here: its entry says "Edit or remove this on the reviews table", linking to that table.

Nothing is created or dropped straight away. Changes to relationships are made in the dialog alongside changes to the columns, listed together under "Review changes", and applied together by "Apply changes", in a single transaction: if any of them fails, none of them are applied. "Cancel" discards all of them.

"Add relationship…" opens a form below the list for choosing the table to link to, from the tables in the database with a single-column primary key, including the table itself, or "A new table…". A new table is created with an ``id`` integer primary key and one text column, which is used as its :ref:`label <many_to_many_labels>`: give it a name, and a name for that column, which defaults to ``name``. The junction table name is filled in with the suggested name, avoiding names already in use and the names of other relationships being added, and can be changed. Unless it is changed, it follows the table's new name if the table is being renamed. "Add relationship" adds it to the list, marked "New", with an "Undo" button that takes it off again. If the table's :ref:`m2m table configuration <table_configuration_m2m>` lists its relationships, the new entry says that it will not be shown until it is added to that list.

Relationships through plain junction tables and junction tables with extra columns have a "Remove" button, for actors with the :ref:`actions_drop_table` permission on the junction table. It marks the relationship "Will be removed", with an "Undo" button.

.. image:: many-to-many-relationships.webp
   :width: 767px
   :alt: The Relationships section of the alter table dialog for movies, with the message "Added a relationship with awards. It is created when you apply the changes." It lists people via movie_actors, 10 links, with extra columns role; people via movie_crew, 9 links, with extra columns job, department and credited; genres via movie_genres, 7 links, struck through and marked WILL BE REMOVED, with an Undo button; users via reviews, 6 links, with extra columns stars and body and the text "Edit or remove this on the reviews table", where reviews is a link; and awards via awards_movies, marked NEW, with an Undo button. Below the list is the "Add relationship…" button.

The review step lists new relationships as "Create junction table ``awards_people`` linking people to awards", after "Create table ``awards`` with columns id, name" for a new table. It lists each relationship to be removed, such as "Drop junction table ``movie_actors``, deleting 21,466 rows and its role data", giving the exact number of rows in the junction table and naming the extra columns whose data will be lost, with a checkbox, which is not checked, such as "Confirm: delete movie_actors and its 21,466 rows" ("Confirm: delete movie_actors" when it has no rows). "Apply changes" stays disabled until every one of these is checked. A removed relationship cannot be undone once the changes are applied.

In the create table dialog
~~~~~~~~~~~~~~~~~~~~~~~~~~

The create table dialog has the same "Relationships" section, for creating a table with relationships to other tables in one go. "Add relationship…" adds a relationship to an existing table, to the new table itself or to another new table. They are listed with their junction table names, which follow the name of the new table until they are changed, and "Don't create" takes one off the list. The form and the list entries are the same as in the alter table dialog. They are created in the same transaction as the table: if one of them cannot be created, nothing is. The new table needs a single-column primary key. Tables created from data do not have this section.

These dialogs use the :ref:`relationships API <M2MRelationshipsView>`, the ``add_m2m`` and ``drop_m2m`` operations of the :ref:`alter table API <TableAlterView_m2m>` and the ``m2m`` key of the :ref:`create table API <TableCreateView>`. The separate :ref:`create relationship <M2MCreateView>` and :ref:`remove relationship <M2MDropView>` APIs do the same for one relationship at a time.

.. _many_to_many_api:

The JSON API
------------

Table and row JSON only include many-to-many data when it is asked for, using these :ref:`extras <json_api_extra>`, described in :ref:`json_api_m2m`:

- ``?_extra=m2m`` describes each relationship, with the related rows of every row on the page and their links. See :ref:`json_api_m2m_extra`.
- ``?_extra=m2m_rows`` adds the related rows to each row, as an extra key. See :ref:`json_api_m2m_rows`.
- ``?_extra=m2m_through`` adds the extra columns of the link to each row of a table filtered with ``?_m2m.NAME=value``, such as each actor's ``role`` in a movie. See :ref:`json_api_m2m_through`.

``?_m2m_size=``, ``?_m2m_full=1`` and ``?_nom2m=1`` work for JSON as they do for the HTML pages, see :ref:`json_api_table_arguments`.

These APIs change links and relationships:

- ``POST /<database>/<table>/<row-pks>/-/m2m/<relationship>`` adds, removes and changes a row's links: :ref:`M2MWriteView`.
- The ``m2m`` key of the :ref:`row update <RowUpdateView_m2m>` and :ref:`row insert <TableInsertView_m2m>` APIs changes a row's links along with its columns, in one transaction.
- The ``delete_m2m`` and ``clear_references`` keys of the :ref:`row delete API <RowDeleteView_delete_m2m>` delete a row's links, and clear other rows' references to it, along with the row.
- ``GET /<database>/<table>/-/m2m`` lists a table's junction tables: :ref:`M2MRelationshipsView`.
- ``POST /<database>/<table>/-/m2m/-/create`` and ``POST /<database>/<table>/-/m2m/-/drop`` create and remove a relationship: :ref:`M2MCreateView` and :ref:`M2MDropView`.
- The ``add_m2m`` and ``drop_m2m`` operations of the :ref:`alter table API <TableAlterView_m2m>`, and the ``m2m`` key of the :ref:`create table API <TableCreateView>`, create and remove relationships along with other changes to the table.

.. _many_to_many_csv:

CSV and TSV export
~~~~~~~~~~~~~~~~~~

Relationships are never included in :ref:`CSV and TSV exports <csv_export>`. An export has the table's own columns only, with or without ``?_extra=m2m``, ``?_extra=m2m_rows`` or ``?_extra=m2m_through`` in the URL, and whether or not it streams every row. Use the JSON API to export related rows, or export the junction table itself.

.. _many_to_many_performance:

Performance and limits
----------------------

Showing relationships does not change the SQL query used for the table. Instead, Datasette runs one extra query for each relationship, which fetches the related rows and counts for every row on the current page at once. These queries only run for the HTML table and row pages, and for JSON that asks for the ``m2m`` or ``m2m_rows`` extras.

Each of these queries is subject to the :ref:`setting_facet_time_limit_ms` time limit. If a query takes longer than that, the cells for that relationship show "timed out", and the rest of the page is shown as normal. The same limit applies to the counts in the delete row dialog and the alter table dialog.

The queries look up links using the junction table's foreign key columns, so both of those columns should be indexed. A primary key covering both columns, such as ``primary key (movie_id, person_id)``, acts as an index on its first column, so you only need to add an index for the second one:

.. code-block:: sql

    create index movie_actors_person_id on movie_actors(person_id);

Without these indexes, large junction tables are likely to time out. Relationships through :ref:`repeatable junction tables <many_to_many_repeatable>` are not shown at all without an index, unless they are configured.

Limits
~~~~~~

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
   * - Characters of each text value of an extra column shown in pills and the ``m2m`` and ``m2m_rows`` extras
     - 100, unless ``?_m2m_full=1``
   * - ``add``, ``update`` and ``remove`` items in one request
     - 1,000 in each list for the link API, 1,000 in all for the ``m2m`` key of the row update and row insert APIs
   * - Relationships created with one create table request
     - 20

.. _many_to_many_json:

SQLite's JSON functions
~~~~~~~~~~~~~~~~~~~~~~~

The queries that fetch related rows for display use SQLite's `JSON functions <https://www.sqlite.org/json1.html>`__, such as ``json_each()`` and ``json_group_array()``. These are built into SQLite 3.38.0 and later, unless it was compiled with ``-DSQLITE_OMIT_JSON``. Earlier versions only have them if they were compiled with ``-DSQLITE_ENABLE_JSON1``, as most builds of those versions were.

On a build of SQLite without them, relationships are not displayed, and nothing fails:

- The table and row pages have no relationship columns or "Related rows" section, the filter form has no "Related tables" group (``?_m2m.`` filters in the URL are kept when the form is submitted), and ``?_facet_m2m=`` facets are not suggested.
- The row edit and insert row dialogs have no fields for relationships, and the delete row dialog does not offer to delete links.
- ``?_extra=m2m`` returns ``{}`` with an ``m2m_error`` key that says why, ``?_extra=m2m_rows`` adds nothing to the rows, and ``?_extra=m2m_through`` adds no ``through`` column and reports ``m2m_through_error``.

Everything else works, because it does not use the JSON functions: ``?_m2m.`` filters, ``?_facet_m2m=``, the :ref:`link API <M2MWriteView>`, the ``m2m`` key of the row update and row insert APIs (their responses have the counts but not the related rows, and an ``m2m_error`` key), deleting a row with its links and clearing references, listing relationships with the :ref:`relationships API <M2MRelationshipsView>`, and creating and removing relationships.

Datasette's own permission checks also use the JSON functions, so a build without them is not supported by Datasette as a whole. This only describes what the many-to-many features do on one.

.. _many_to_many_permissions:

Permissions
-----------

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
