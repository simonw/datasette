.. _javascript_plugins:

JavaScript in plugins
=====================

Datasette can run custom JavaScript in several different ways:

- Datasette plugins written in Python can use the :ref:`extra_js_urls() <plugin_hook_extra_js_urls>` or :ref:`extra_body_script() <plugin_hook_extra_body_script>` plugin hooks to inject JavaScript into a page
- Datasette instances with :ref:`custom templates <customization_custom_templates>` can include additional JavaScript in those templates
- The ``extra_js_urls`` key in ``datasette.yaml`` :ref:`can be used to include extra JavaScript <configuration_reference_css_js>`

There are no limitations on what this JavaScript can do. It is executed directly by the browser, so it can manipulate the DOM, fetch additional data and do anything else that JavaScript is capable of.

.. warning::
    Custom JavaScript has security implications, especially for authenticated Datasette instances where the JavaScript might run in the context of the authenticated user. It's important to carefully review any JavaScript you run in your Datasette instance.

.. _javascript_modules:

JavaScript modules
------------------

Datasette's own JavaScript is written as `JavaScript modules <https://developer.mozilla.org/en-US/docs/Web/JavaScript/Guide/Modules>`__, and plugins are encouraged to do the same.

Every page includes an `import map <https://developer.mozilla.org/en-US/docs/Web/HTML/Reference/Elements/script/type/importmap>`__ that gives each JavaScript and CSS file in Datasette's static directory, and in the ``static/`` directory of each installed plugin, a name that resolves to that file's cache-busted URL. Modules should import those files using their names:

.. code-block:: javascript

    import { something } from "datasette-your-plugin/helpers.js";

Datasette's files are named ``datasette/FILENAME`` and a plugin's files are named ``PLUGIN-NAME/PATH``. Relative imports between a plugin's own modules, such as ``import "./helpers.js"``, resolve to the same cache-busted URLs. See :ref:`datasette_import_map` for details.

Datasette sends files requested using those URLs with a ``Cache-Control`` header that lets browsers cache them indefinitely, so a module that is imported this way is only downloaded again once it has changed.

.. _javascript_data_ds_module:

Loading JavaScript when it is needed
~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~

JavaScript that is only used once someone clicks something, such as the code for a dialog, does not need to be loaded with the page. Add a ``data-ds-module`` attribute naming a module to the element that is clicked:

.. code-block:: html

    <button type="button" data-ds-module="datasette-your-plugin/dialog.js">
      Open dialog
    </button>

The first time that element is clicked, Datasette imports the module and calls its default export, passing the element and the click event:

.. code-block:: javascript

    // datasette_your_plugin/static/dialog.js
    import { helper } from "./helpers.js";

    export default function open(button, event) {
        // Show the dialog
    }

Later clicks call the same function again, without importing the module a second time. If the element opens a menu and says so with ``aria-haspopup="menu"``, the down and up arrow keys do the same as a click, and the function is passed that ``keydown`` event. Datasette starts importing the module as soon as the pointer moves over the element or it gets the keyboard focus, so it has usually loaded by the time the click happens. Modules loaded this way should not do anything when they are imported apart from defining things, since they can be imported without being used.

If the module cannot be loaded, a link with a ``data-ds-module`` attribute is followed, a button with a ``commandfor`` attribute runs its command and a ``<summary>`` opens its ``<details>`` element, as they would if JavaScript was not available. Otherwise Datasette shows an error message. The next click tries again, but Safari remembers a module that failed to load, or one that imports a module that failed to load, until the page is reloaded.

.. _javascript_load_stylesheet:

Loading CSS when it is needed
~~~~~~~~~~~~~~~~~~~~~~~~~~~~~

CSS that is only used by something loaded this way, such as a dialog, can be loaded at the same time using ``loadStylesheet()`` from Datasette's ``stylesheets.js`` module. Pass it the stylesheet's name from the import map. It returns a promise that resolves once the stylesheet has loaded, so wait for it before showing what it styles:

.. code-block:: javascript

    import { loadStylesheet } from "datasette/stylesheets.js";

    export default async function open(button) {
        await loadStylesheet("datasette-your-plugin/dialog.css");
        // Show the dialog
    }

Each stylesheet is only added to the page once. It goes after Datasette's own stylesheets, but before any stylesheets added using :ref:`extra_css_urls <plugin_hook_extra_css_urls>`, so custom CSS can still override it.

.. _javascript_datasette_init:

The datasette_init event
------------------------

Datasette emits a custom event called ``datasette_init`` when the page is loaded. This event is dispatched on the ``document`` object, and includes a ``detail`` object with a reference to the :ref:`datasetteManager <javascript_datasette_manager>` object.

Your JavaScript code can listen out for this event using ``document.addEventListener()`` like this:

.. code-block:: javascript

    document.addEventListener("datasette_init", function (evt) {
        const manager = evt.detail;
        console.log("Datasette version:", manager.VERSION);
    });

.. _javascript_datasette_manager:

datasetteManager
----------------

The ``datasetteManager`` object

``VERSION`` - string
    The version of Datasette

``plugins`` - ``Map()``
    A Map of currently loaded plugin names to plugin implementations

``registerPlugin(name, implementation)``
    Call this to register a plugin, passing its name and implementation

``makeColumnField(context)``
    Calls the ``makeColumnField()`` hook on registered plugins, returning the first custom insert/edit field control that matches the provided field context. This is used internally by Datasette's row insert and edit dialogs.

``selectors`` - object
    An object providing named aliases to useful CSS selectors, :ref:`listed below <javascript_datasette_manager_selectors>`

.. _javascript_plugin_objects:

JavaScript plugin objects
-------------------------

JavaScript plugins are blocks of code that can be registered with Datasette using the ``registerPlugin()`` method on the :ref:`datasetteManager <javascript_datasette_manager>` object.

The ``implementation`` object passed to this method should include a ``version`` key defining the plugin version, and one or more of the following named functions providing the implementation of the plugin:

.. _javascript_plugins_makeJumpSections:

makeJumpSections(context)
~~~~~~~~~~~~~~~~~~~~~~~~~

This method should return a JavaScript array of objects defining additional sections to be added to the blank state of the ``/`` jump menu, before the user starts typing a search.

It should return an array of objects, each with the following:

``id`` - string
    A unique string ID for the section, for example ``agent-chat``
``render(node, context)`` - function
    A function that will be called with a DOM node to render the section into

Datasette passes a ``context`` object to both ``makeJumpSections(context)`` and ``render(node, context)``. It has the following keys:

``navigationSearch``
    The ``<navigation-search>`` custom element instance.
``container`` - only for ``render()``
    The ``.results-container`` element used by the jump menu.
``input`` - only for ``render()``
    The ``.search-input`` element used by the jump menu.

This example shows how a plugin might add a button for starting a new chat:

.. code-block:: javascript

    document.addEventListener('datasette_init', function(ev) {
      ev.detail.registerPlugin('agent-plugin', {
        version: 0.1,
        makeJumpSections: (context) => {
          return [
            {
              id: 'agent-chat',
              render: (node, context) => {
                node.innerHTML = '<button type="button">Start a new chat</button>';
                node.querySelector('button').addEventListener('click', () => {
                  location.href = '/-/agent/new';
                });
              }
            }
          ];
        }
      });
    });

.. _javascript_plugins_makeHomepageSections:

makeHomepageSections(context)
~~~~~~~~~~~~~~~~~~~~~~~~~~~~~

This method should return a JavaScript array of objects defining additional sections to be shown on the Datasette homepage, between the search box and the list of queries, tables and views.

It returns objects in the same shape as :ref:`javascript_plugins_makeJumpSections`, plus an optional ``title``:

``id`` - string
    A unique string ID for the section, for example ``agent-chat``
``title`` - string, optional
    A heading for the section. Datasette renders it in the same style as the other homepage section headings, above the node passed to ``render()``.
``render(node, context)`` - function
    A function that will be called with a DOM node to render the section into

The ``context`` object passed to both functions has one key:

``container``
    The ``.homepage-sections`` element that the section nodes are added to.

Plugins are responsible for deciding if a section should be shown - for example by only registering the plugin for users who have permission to use the feature. A plugin that already implements ``makeJumpSections`` can often reuse the same ``render()`` function here.

.. code-block:: javascript

    document.addEventListener('datasette_init', function(ev) {
      ev.detail.registerPlugin('agent-plugin', {
        version: 0.1,
        makeHomepageSections: (context) => {
          return [
            {
              id: 'agent-chat',
              title: 'Datasette Agent',
              render: (node, context) => {
                node.innerHTML = '<a href="/-/agent">Ask a question about this data</a>';
              }
            }
          ];
        }
      });
    });

.. _javascript_plugins_makeAboveTablePanelConfigs:

makeAboveTablePanelConfigs()
~~~~~~~~~~~~~~~~~~~~~~~~~~~~

This method should return a JavaScript array of objects defining additional panels to be added to the top of the table page. Each object should have the following:

``id`` - string
    A unique string ID for the panel, for example ``map-panel``
``label`` - string
    A human-readable label for the panel
``render(node)`` - function
    A function that will be called with a DOM node to render the panel into

This example shows how a plugin might define a single panel:

.. code-block:: javascript

    document.addEventListener('datasette_init', function(ev) {
      ev.detail.registerPlugin('panel-plugin', {
        version: 0.1,
        makeAboveTablePanelConfigs: () => {
          return [
            {
              id: 'first-panel',
              label: 'First panel',
              render: node => {
                node.innerHTML = '<h2>My custom panel</h2><p>This is a custom panel that I added using a JavaScript plugin</p>';
              }
            }
          ]
        }
      });
    });

When a page with a table loads, all registered plugins that implement ``makeAboveTablePanelConfigs()`` will be called and panels they return will be added to the top of the table page.

The panels are displayed as a set of tabs, one for each panel, with the first panel selected to start with. The ``label`` is used as the text of the tab, so it should be short and should describe the panel on its own.

The tabs follow the `WAI-ARIA tabs pattern <https://www.w3.org/WAI/ARIA/apg/patterns/tabs/>`__. The tab for the panel that is currently displayed has ``aria-selected="true"`` and is styled as selected, and each panel is a ``role="tabpanel"`` element labelled by its tab. Keyboard users can move between the tabs with the left and right arrow keys and the ``Home`` and ``End`` keys, then press ``Tab`` to move into the selected panel.

The ``node`` passed to ``render()`` is that ``role="tabpanel"`` element. Plugins should not change its ``role``, ``id``, ``tabindex``, ``hidden`` or ``aria-labelledby`` attributes.

.. _javascript_plugins_makeColumnActions:

makeColumnActions(columnDetails)
~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~

This method, if present, will be called when Datasette is rendering the cog action menu icons that appear at the top of the table view. By default these include options like "Sort ascending/descending" and "Facet by this", but plugins can return additional actions to be included in this menu.

The method will be called with a ``columnDetails`` object with the following keys:

``columnName`` - string
    The name of the column
``columnNotNull`` - boolean
    True if the column is defined as NOT NULL
``columnType`` - string
    The SQLite data type of the column
``isPk`` - boolean
    True if the column is part of the primary key

It should return a JavaScript array of objects each with a ``label`` and ``onClick`` property:

``label`` - string
    The human-readable label for the action
``onClick(evt)`` - function
    A function that will be called when the action is clicked

The ``evt`` object passed to the ``onClick`` is the standard browser event object that triggered the click.

This example plugin adds two menu items - one to copy the column name to the clipboard and another that displays the column metadata in an ``alert()`` window:

.. code-block:: javascript

    document.addEventListener('datasette_init', function(ev) {
      ev.detail.registerPlugin('column-name-plugin', {
        version: 0.1,
        makeColumnActions: (columnDetails) => {
          return [
            {
              label: 'Copy column to clipboard',
              onClick: async (evt) => {
                await navigator.clipboard.writeText(columnDetails.columnName)
              }
            },
            {
              label: 'Alert column metadata',
              onClick: () => alert(JSON.stringify(columnDetails, null, 2))
            }
          ];
        }
      });
    });

.. _javascript_plugins_makeColumnField:

makeColumnField(context)
~~~~~~~~~~~~~~~~~~~~~~~~

This method, if present, can provide a custom form field for a column in Datasette's row insert and edit dialogs.

It is designed for plugins that :ref:`register custom column types <plugin_register_column_types>` using the Python ``register_column_types()`` plugin hook. For example, a plugin that defines a ``file`` column type can use ``makeColumnField()`` to replace a plain text input with a file picker, and a plugin that defines a rich text column type can use it to enhance the field with an editor.

Datasette calls ``makeColumnField(context)`` on each registered JavaScript plugin when it renders an editable insert/edit field. Plugins should inspect the ``context`` object and only return a control object if they can handle that field. Otherwise, use a bare ``return;``.

The first plugin to return a truthy control object is used for that field. Plugins are called in registration order. If a plugin raises an exception, Datasette logs the error to the browser console and continues to the next plugin.

The row dialog tracks the value that will be sent to the insert/update API. The ``context`` object describes the column and form environment; custom controls should read and write field values using the ``field`` helper object passed to ``render(field)``.

Context object
^^^^^^^^^^^^^^

``makeColumnField(context)`` is called with a context object describing the field. The current context object has these keys:

``mode`` - string
    ``"insert"`` or ``"edit"``.

``database`` - string or null
    The database name.

``table`` - string or null
    The table name.

``tableUrl`` - string or null
    The path to the table page, including any configured :ref:`base URL prefix <setting_base_url>`.

``column`` - string
    The column name.

``columnType`` - object or null
    The configured Datasette column type for this column, if one exists. This is ``null`` if no column type has been configured.

    If present, this object has exactly these keys:

    ``type`` - string
        The :ref:`registered column type name <plugin_register_column_types>`, matching the ``name`` attribute of the Python ``ColumnType`` subclass.

    ``config`` - object
        Configuration for this specific column type assignment. This is ``{}`` if no configuration has been set.

``sqliteType`` - string or null
    The SQLite affinity for this column, if known. This is one of ``"TEXT"``, ``"INTEGER"``, ``"REAL"``, ``"BLOB"``, ``"NUMERIC"`` or ``null`` if Datasette could not determine the affinity.

``notNull`` - boolean
    True if the column is defined as ``NOT NULL``.

``isPk`` - boolean
    True if this column is part of the table's primary key.

``defaultExpression`` - string or null
    The SQLite default expression for the column, if available. This is ``null`` if the column has no SQLite default. For example, a column defined with ``DEFAULT (datetime('now'))`` will have ``"datetime('now')"`` here. This is the expression from the table schema, not the actual value SQLite will insert.

``form`` - ``HTMLFormElement`` or null
    The row insert/edit form element.

``dialog`` - ``HTMLDialogElement`` or null
    The modal dialog element.

Returned control object
^^^^^^^^^^^^^^^^^^^^^^^

A plugin that wants to handle a field should return an object. Datasette currently recognizes these properties:

``useTextarea`` - boolean, optional
    If true, Datasette creates a ``<textarea>`` as the underlying ``field.input`` before calling ``render()``. If omitted, Datasette chooses either an ``<input>`` or ``<textarea>`` based on the column type and current value.

``render(field)`` - function
    Called once to render the custom field UI. ``field`` is a helper object described below.

    The recommended pattern is to return a DOM node from ``render()``. Datasette appends that node to ``field.root``, a ``<div>`` inside the control area for that field in the row insert/edit dialog. A plugin can alternatively manipulate ``field.root`` directly and return nothing.

``focus(field)`` - function, optional
    Called when Datasette wants to focus this field, for example when focusing the first editable field in the dialog. Use this to focus the most useful interactive element inside the custom UI.

``destroy(field)`` - function, optional
    Called when Datasette tears down the insert/edit form. Use this to remove event listeners, close nested pickers, revoke object URLs, clear timers, or release other resources.

The field helper object
^^^^^^^^^^^^^^^^^^^^^^^

The ``field`` object passed to ``render(field)``, ``focus(field)`` and ``destroy(field)`` provides stable IDs, DOM elements and value helpers for integrating with the row insert/edit dialog:

``context`` - object
    The original context object passed to ``makeColumnField()``.

``id`` - string
    The ID Datasette assigned to ``field.input``, the backing ``<input>`` or ``<textarea>`` element.

``labelId`` - string
    The ID of the visible field label.

``descriptionId`` - string
    The ID of the field metadata/help text. This metadata can include details such as ``Primary key``, ``Required``, ``Current value: NULL`` or ``Custom type: file``.

``root`` - ``HTMLElement``
    The empty ``<div>`` container created by Datasette for this custom field. It is inside the control area for the field in the row insert/edit dialog, next to the field label and above the field metadata. Datasette appends the DOM node returned by ``render(field)`` to this element. Plugins can alternatively manipulate this element directly and return nothing from ``render(field)``.

``input`` - ``HTMLInputElement`` or ``HTMLTextAreaElement``
    The core-owned backing form control. Plugins can keep this visible, wrap it or hide it, but should use the value helper methods below rather than mutating ``input.value`` directly.

``control``
    An alias for ``input``.

``meta`` - ``HTMLElement`` or null
    The field metadata/help text element.

``form`` - ``HTMLFormElement`` or null
    The containing row insert/edit form.

``dialog`` - ``HTMLDialogElement`` or null
    The containing modal dialog.

``getValue()`` - function
    Returns the current value for this field.

    Datasette uses string values by default. Insert fields for ``"INTEGER"`` and ``"REAL"`` SQLite columns return numbers, or ``null`` if left blank. Plugins can use strings, numbers, booleans or ``null``. If a plugin is editing structured data stored in a SQLite ``TEXT`` column, such as JSON, it should serialize that data to a string before calling ``setValue()``.

``setValue(value)`` - function
    Sets the current value for this field. ``value`` should be a string, number, boolean or ``null``.

    Calling ``setValue()`` also stops using the SQLite default for the field, if it was previously selected.

``getInitialValue()`` - function
    Returns the submitted-value representation the field had when the form was rendered. For edit forms this is the raw row value from the database. For insert forms this is the blank starting value.

``hasChanged()`` - function
    Returns true if the field has changed since Datasette last considered it unmodified. By default that means the field state when the insert/edit form was rendered.

``clearValue()`` - function
    Sets the value to ``null``.

``markClean()`` - function
    Tells Datasette to treat the field's current state as unmodified. After calling this method, ``hasChanged()`` returns false until the field value changes again or its SQLite-default state changes.

    This is useful when a plugin rewrites the starting value into an equivalent representation while initializing its editor. For example, a rich text editor might normalize empty HTML or reserialize its initial document before the user has made any edits.

``isUsingSqliteDefault()`` - function
    Returns true if the insert dialog is currently set to omit this column and use the SQLite default.

``setValidity(message)`` - function
    Sets a custom validation message for this field, marks the backing input with ``aria-invalid="true"`` and shows the message in the field metadata area. Pass an empty string to clear the error.

``clearValidity()`` - function
    Clears any custom validation message previously set by ``setValidity()``.

Submitted value contract
^^^^^^^^^^^^^^^^^^^^^^^^

The ``field.setValue()`` method accepts the following value types:

* string
* number
* boolean
* ``null``

These values are used as column values in requests to the :ref:`insert rows <TableInsertView>` and :ref:`update row <RowUpdateView>` JSON APIs.

Plugins should not pass objects or arrays to ``field.setValue()``. If a column stores structured data in SQLite, such as JSON in a ``TEXT`` column, the plugin should serialize that data first and submit the serialized string. Client-side parsing can still be useful for validation or editor state, but the submitted value should match the SQLite value Datasette should write.

Value helpers
^^^^^^^^^^^^^

Custom fields should use ``field.getValue()`` and ``field.setValue(value)`` for value handling:

.. code-block:: javascript

    const currentValue = field.getValue();
    field.setValue("new value");
    field.setValue(null);

Plugins can keep the core input visible, wrap it in a custom element, or hide it and provide a richer interface. If the input is hidden, the custom UI must still expose an accessible name, state and keyboard interaction.

``field.setValue()`` updates both ``field.input`` and the value used in the insert/update request.

For example, a file picker that stores a selected file ID can hide the backing input and call ``field.setValue()`` when the selection changes:

.. code-block:: javascript

    field.input.type = "hidden";
    field.setValue(fileId);

For insert forms with a SQLite default, ``field.isUsingSqliteDefault()`` indicates whether Datasette will omit that column from the insert payload. Calling ``field.setValue(value)`` automatically stops using the SQLite default.

Lazy loading large controls
^^^^^^^^^^^^^^^^^^^^^^^^^^^

The JavaScript file that registers ``makeColumnField()`` should be small. If the actual control is large, load it from inside ``render()`` using dynamic ``import()``. That way the heavier code is only downloaded after a user opens an insert/edit dialog containing a matching column type.

.. code-block:: javascript

    const editorUrl = new URL("./editor.js", import.meta.url).href;

    document.addEventListener("datasette_init", function (event) {
      event.detail.registerPlugin("my-editor", {
        version: "0.1",

        makeColumnField(context) {
          if (!context.columnType || context.columnType.type !== "my-editor") {
            return;
          }
          return {
            useTextarea: true,
            render(field) {
              import(editorUrl).then(function () {
                // Enhance field.input here.
              });
              return field.input;
            }
          };
        }
      });
    });

Example: textarea-backed custom element
^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^

This example handles a ``markdown-editor`` column type by asking Datasette for a textarea and wrapping that textarea in a custom ``<my-markdown-editor>`` Web Component element:

.. code-block:: javascript

    document.addEventListener("datasette_init", function (event) {
      event.detail.registerPlugin("markdown-editor", {
        version: "0.1",

        makeColumnField(context) {
          if (!context.columnType || context.columnType.type !== "markdown-editor") {
            return;
          }

          return {
            useTextarea: true,

            render(field) {
              const editor = document.createElement("my-markdown-editor");
              editor.appendChild(field.input);

              if (field.labelId) {
                field.input.setAttribute("aria-labelledby", field.labelId);
              }
              if (field.descriptionId) {
                field.input.setAttribute("aria-describedby", field.descriptionId);
              }

              return editor;
            },

            focus(field) {
              const editor = field.root.querySelector("my-markdown-editor");
              if (editor && editor.focus) {
                editor.focus();
              } else {
                field.input.focus();
              }
            }
          };
        }
      });
    });

Accessibility
^^^^^^^^^^^^^

Custom fields are responsible for preserving the accessibility of the form:

- The visible field label should name the control. Use ``field.labelId`` with ``aria-labelledby`` when wrapping or replacing the visible input.
- Field metadata should remain available to assistive technology. Use ``field.descriptionId`` with ``aria-describedby``.
- Keyboard users must be able to operate every part of the custom field.
- If the field opens an inline picker or other nested UI, ``Escape`` should close that nested UI first and return focus to a sensible element.
- If a control performs asynchronous loading, expose loading and error states in the UI. Use appropriate ARIA live regions where the state change is important to understand the field.
- If a plugin hides ``field.input``, the replacement UI must still make the current value and available actions clear.

Plugins should not submit the row themselves from inside ``makeColumnField()`` controls. Datasette owns the insert/edit dialog lifecycle, form submission, API call, error handling and row refresh.

.. _javascript_plugins_modals:

Reusable modal dialogs
----------------------

Plugins can use ``DatasetteModal`` to create dialogs with the same appearance and keyboard behavior as Datasette's built-in dialogs. The component provides a native modal dialog, shared styles, Escape and backdrop dismissal, busy-state dismissal guards and focus restoration.

``DatasetteModal`` is exported by Datasette's ``modal.js`` :ref:`module <javascript_modules>`:

.. code-block:: javascript

    import { DatasetteModal } from "datasette/modal.js";

JavaScript that is not a module can import it using ``import()``:

.. code-block:: javascript

    const { DatasetteModal } = await import("datasette/modal.js");

Importing ``modal.js`` also defines the ``<datasette-modal>`` element, so import it before adding a ``<datasette-modal>`` to the page yourself.

Creating a dialog
~~~~~~~~~~~~~~~~~

``DatasetteModal.create()`` returns a detached ``<datasette-modal>`` element containing a native ``<dialog>``. Access that native element through ``modal.dialog``. Populate its content before appending the wrapper to the page, then call ``modal.show()`` to open it.

This example module uses the :ref:`datasette_init event <javascript_datasette_init>` to add a button that opens a dialog:

.. literalinclude:: shots/modal-example.js
   :language: javascript

Clicking that button opens this dialog:

.. only:: not latex

    .. image:: images/modal-example.webp
       :width: 584px
       :alt: A dialog titled Example dialog, with the text "This dialog uses Datasette's shared styles and keyboard behavior." and a Close button in the footer, shown in front of a dimmed Datasette page

Opening and closing
~~~~~~~~~~~~~~~~~~~

``modal.show(options)``
    Opens the native dialog using ``showModal()``. ``options`` is an optional object with these optional properties:

    - ``returnFocusTo`` (DOM element): Focus returns to this element when the dialog closes. Defaults to the element with keyboard focus immediately before the dialog opens.
    - ``initialFocus`` (DOM element or function): An element inside the dialog whose ``focus()`` method will be called, or a function called with no arguments that moves focus itself.

    Use this to focus on an input field when the dialog opens.

``modal.close(options)``
    Closes the dialog directly. ``options`` is an optional object with one optional property:

    - ``restoreFocus`` (boolean): Whether closing returns focus to the element recorded by ``show()``. Defaults to ``true``.

``modal.requestClose(source)``
    Alternative to ``.close()`` that requests dismissal through the busy-state and ``beforeClose`` guards described below. Returns ``true`` if it closes the dialog, or ``false`` if the dialog is already closed or a guard prevents dismissal. It also returns ``false`` if ``beforeClose`` returns a promise, because the dialog has not closed yet. Close and Cancel buttons should use this method.

    ``source`` is an optional string that is passed to ``beforeClose`` and identifies what requested dismissal. Datasette supplies ``"escape"`` for the Escape key or a native cancel event and ``"backdrop"`` for a click outside the dialog. ``source`` defaults to ``"cancel"``.

Listen for the native dialog's ``close`` event to clean up resources such as pending requests or custom fields:

.. code-block:: javascript

    modal.dialog.addEventListener("close", () => {
        // Clean up content-specific resources here.
    });

If the dialog is no longer needed, remove the wrapper with ``modal.remove()``.

Dismissal guards and busy state
~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~

You can set ``modal.beforeClose`` to a function that receives the ``source`` string described above and returns ``false`` in order to keep the dialog open.

.. code-block:: javascript

    let uploading = false;
    modal.beforeClose = (source) => !uploading;

The function can also be ``async``, or return a promise. The dialog stays open while the promise is pending, then closes when it resolves unless it resolves to ``false``. Further dismissal requests are ignored until the promise settles, and a promise that rejects keeps the dialog open.

Use ``source`` to decide what to do. This example asks the user if they want to discard unsaved changes - for example if they click outside the modal or hit Escape - but doesn't ask them if they clicked a button like the Close one above that sets the ``source`` string to ``cancel``:

.. code-block:: javascript

    modal.beforeClose = async (source) => {
        if (source === "cancel") return true;
        return await DatasetteModal.confirm({
            message: "Discard unsaved changes?",
            confirmLabel: "Discard",
            cancelLabel: "Keep editing",
            danger: true,
        });
    };


Set ``modal.busy = true`` while saving to prevent user dismissal.  While busy, ``requestClose()`` returns ``false`` without calling ``beforeClose``.

If an operation fails, set ``modal.busy = false`` so the user can retry or close the dialog. A successful operation can call ``modal.close()`` even while busy.

.. _javascript_plugins_modal_alert:

Alert dialogs
~~~~~~~~~~~~~

``DatasetteModal.alert(options)`` shows a small dialog containing a message and a single button. It returns a promise that resolves once the user dismisses the dialog, by using the button, pressing Escape or clicking outside the dialog. It can be shown on top of another open dialog.

Use this instead of the browser's ``alert()`` function. Browsers embedded in other applications can dismiss native ``alert()``, ``confirm()`` and ``prompt()`` dialogs without displaying them, so the user never sees the message.

``options`` is an object with these optional properties:

- ``message`` (string): The message to show. Line breaks are preserved. Other values, such as an ``Error``, are converted to a string.
- ``okLabel`` (string): Text for the button. Defaults to ``"OK"``.

.. code-block:: javascript

    try {
        await saveFilter();
    } catch (error) {
        await DatasetteModal.alert({
            message: "Could not save this filter: " + error.message,
        });
    }

Unlike the browser's ``alert()``, this does not pause the script that called it. Code that should run after the user has dismissed the dialog must ``await`` the promise.

Screen readers announce the message when the dialog opens. Keyboard focus moves to the button, then returns to where it was once the dialog is dismissed.

An alert interrupts the user, so keep it for messages that have no better place. An error that relates to a form field or a dialog that is already open is better shown next to that field or inside that dialog.

.. _javascript_plugins_modal_confirm:

Confirmation dialogs
~~~~~~~~~~~~~~~~~~~~

``DatasetteModal.confirm(options)`` shows a small confirmation dialog and returns a promise that resolves to ``true`` if the user confirms, or ``false`` if they cancel, press Escape or click outside the dialog. It can be shown on top of another open dialog.

Use this instead of the browser's ``confirm()`` function, for the same reason as ``DatasetteModal.alert()``: an embedded browser that dismisses the native dialog makes any button that depends on it appear to do nothing.

``options`` is an object with these optional properties:

- ``message`` (string): The question to ask.
- ``confirmLabel`` (string): Text for the confirming button. Defaults to ``"OK"``.
- ``cancelLabel`` (string): Text for the cancelling button. Defaults to ``"Cancel"``.
- ``danger`` (boolean): Set to ``true`` to style the confirming button as a destructive action. Defaults to ``false``.

.. code-block:: javascript

    const confirmed = await DatasetteModal.confirm({
        message: "Delete this saved filter?",
        confirmLabel: "Delete",
        danger: true,
    });
    if (confirmed) {
        // Carry out the action
    }

.. _javascript_plugins_modal_classes:

Shared CSS classes
~~~~~~~~~~~~~~~~~~

The classes in the example above provide built-in styling. This dialog uses every class listed below, including a ``modal-meta`` count in the header and ``footer-info`` text next to ``modal-btn-ghost`` and ``modal-btn-primary`` buttons in the footer:

.. only:: not latex

    .. image:: images/modal-classes.webp
       :width: 584px
       :alt: A dialog titled Export rows with a "3 selected" badge in its header, a list of three plant names in the body, and a footer containing the text "CSV, UTF-8", a Cancel button and a blue Export button

The following classes can be used by your modal:

``datasette-modal``
    Added automatically to the native ``<dialog>`` when the wrapper is connected to the page. Provides the dialog's sizing, background, rounded corners, shadow, backdrop and animations.

``modal-header``
    Adds padding, a bottom border and a horizontal layout for the title and optional metadata.

``modal-title``
    Sets the title's font size, weight and color. Use ``aria-labelledby`` to associate the title with the dialog.

``modal-meta``
    Styles optional metadata, such as a selected-item count, as small monospace text with a rounded background. Text too long to fit next to the ``modal-title`` is cut off with an ellipsis, so consider setting a ``title`` attribute with the full text.

``modal-body``
    Adds padding and makes overflowing content scroll while the header and footer remain visible. Sets ``min-height: 0``, ``overflow: auto`` and ``padding: 16px 24px 24px``.

``modal-footer``
    Adds padding, a top border and a background to the action area. Arranges its contents horizontally, with buttons aligned to the right.

``footer-info``
    Styles supporting text in the footer and lets it fill the space before the action buttons.

``modal-btn``
    Provides base button styling, including padding, rounded corners, font and disabled appearance. Use it together with ``modal-btn-primary`` or ``modal-btn-ghost``.

``modal-btn-primary``
    Gives a button an accent-colored background and white text, suitable for a primary action such as Save.

``modal-btn-ghost``
    Gives a button a transparent background, muted text and a border, suitable for a secondary action such as Close or Cancel.

These button classes are also used by Datasette's built-in dialogs.

You can customize layout and sizing without adding extra classes. For example, this CSS uses the dialog's existing ID to widen it while keeping it inside the viewport:

.. code-block:: css

    dialog#my-plugin-dialog {
        width: min(720px, calc(100vw - 32px));
    }

.. _javascript_plugins_row_values:

Replacing values on the row page
--------------------------------

The row page shows each value in an element with the class ``row-field-value``, inside a ``<div class="row-field" data-column="column_name">``.

Text values of more than 400 characters, or more than six lines, are collapsed to their first few lines with a "Show all 2,099 characters" toggle beneath them.

If your plugin replaces the contents of a ``row-field-value`` element with something other than text - a map or a chart, for example - Datasette notices and displays all of it, without the toggle. This works however long after the page has loaded your plugin makes the change.

Elements that are marked-up text do not count: a value containing only text and ``<a>``, ``<abbr>``, ``<b>``, ``<br>``, ``<code>``, ``<em>``, ``<i>``, ``<kbd>``, ``<mark>``, ``<small>``, ``<span>``, ``<strong>``, ``<sub>``, ``<sup>`` or ``<wbr>`` elements is still treated as text, and is still collapsed if it is long.

.. _javascript_plugins_copy_button:

Copy to clipboard buttons
-------------------------

Plugins can use the ``<datasette-copy-button>`` custom element to add a button that copies text to the clipboard. This is the same button that Datasette uses for values on the row page and for the schema on the table and schema pages.

The button shows a copy icon, which changes to a tick for a moment once the text has been copied. The element is available on every page that extends Datasette's ``base.html`` template.

This example uses the :ref:`datasette_init event <javascript_datasette_init>` to add two copy buttons to the page. The first copies the text of another element, the second copies a value set from JavaScript:

.. literalinclude:: shots/copy-button-example.js
   :language: javascript

Here are those two buttons. The second is shown as it looks just after it has been clicked:

.. only:: not latex

    .. image:: images/copy-button-example.webp
       :width: 455px
       :alt: Two lines of text. The first reads "Install this plugin: datasette install my-plugin" followed by a small icon of two overlapping squares. The second reads "Link to this page" followed by a green tick

The element can also be used directly in the HTML of a :ref:`custom template <customization_custom_templates>`:

.. code-block:: html

    <datasette-copy-button value="Text to copy"></datasette-copy-button>

The element adds its own ``<button>`` when the page loads, so nothing is displayed if JavaScript is not available.

Attributes
~~~~~~~~~~

``value``
    The text to copy.

``for``
    The ``id`` of another element on the page. The text of that element is copied instead of ``value``: the current value of an ``<input>``, ``<textarea>`` or ``<select>``, or the text content of any other element. The text is read at the moment the button is clicked.

``name``
    A short description of what will be copied, such as ``install command``. This is used for the accessible name of the button, "Copy install command", and for the message announced to screen readers after a click, "Copied install command to clipboard". Without a ``name`` these are "Copy to clipboard" and "Copied to clipboard".

    Set this whenever a page has more than one copy button, so that people using a screen reader can tell the buttons apart.

``copied``
    Datasette adds this attribute once the text has been copied and removes it again 1.5 seconds later. Use it in CSS selectors, as shown below.

Properties and methods
~~~~~~~~~~~~~~~~~~~~~~

``copyButton.value``
    The text to copy, as a string. Setting this property sets the ``value`` attribute.

``copyButton.copy()``
    Copies the text, as if the button had been clicked. Returns a promise that resolves to ``true`` if the text was copied or ``false`` if the browser refused.

    Browsers only allow writing to the clipboard in response to a user action such as a click, so call this from an event handler.

Styling
~~~~~~~

The element is displayed inline, so it can be used in the middle of a line of text. Position it using CSS on the ``datasette-copy-button`` element itself. The ``<button>`` it contains can be styled as well.

This example places a button in the top right corner of a block of code, with a white background while the tick is showing:

.. code-block:: css

    .my-plugin-code {
        position: relative;
    }
    .my-plugin-code datasette-copy-button {
        position: absolute;
        top: 0.5rem;
        right: 0.5rem;
    }
    .my-plugin-code datasette-copy-button[copied] > button {
        background: white;
    }

.. _javascript_datasette_manager_selectors:

Selectors
---------

These are available on the ``selectors`` property of the :ref:`javascript_datasette_manager` object.

.. literalinclude:: ../datasette/static/datasette-manager.js
   :language: javascript
   :start-at: const DOM_SELECTORS = {
   :end-at: };
