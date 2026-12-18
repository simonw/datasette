// Small bootstrap for the row/table editing UI.
//
// The editing dialogs live in edit-tools.js and the files next to it, which
// are large. This loader wires up click handlers for the buttons that open
// those dialogs and only fetches the files a dialog needs the first time
// one of its buttons is used (or hovered/focused, so the code is usually
// ready by the time the click lands): edit-tools.js, the helpers they all
// share, plus the files listed for that dialog in ACTIONS below.
//
// The URLs of those files, with their cache-busting hashes, are passed
// using data-edit-tools-src (edit-tools.js) and data-edit-tools-NAME-src
// (edit-tools-NAME.js) attributes on the <script> tag that loads this file,
// see _edit_tools_loader.html.
//
// A dialog can also use files that are not part of the editing tools, see
// SHARED_FILES below.
(function () {
  var currentScript = document.currentScript;
  var scriptPromises = {};
  var pendingOpen = false;

  function tablePageData() {
    return window._datasetteTableData || {};
  }

  function databasePageData() {
    return window._datasetteDatabaseData || {};
  }

  // Keep the elapsed time current on hover and keyboard focus even before
  // the bulk edit dialogs have loaded.
  function updateUndoTitle(button) {
    var entry = tablePageData().bulkUndo;
    if (!entry) {
      button.removeAttribute("title");
      return;
    }
    var minutes = Math.floor(
      (Date.now() - Date.parse(entry.created_at)) / 60000,
    );
    var elapsed = "just now";
    if (minutes >= 1) {
      var unit = minutes >= 1440 ? "day" : minutes >= 60 ? "hour" : "minute";
      var size = { day: 1440, hour: 60, minute: 1 }[unit];
      elapsed = new Intl.RelativeTimeFormat("en").format(
        -Math.floor(minutes / size),
        unit,
      );
    }
    button.title = [
      entry.row_count.toLocaleString("en-US") +
        (entry.row_count === 1 ? " row" : " rows"),
      entry.columns.join(", "),
      elapsed,
    ].join(" · ");
  }

  // Files the dialogs use which other parts of Datasette use too, mapped
  // to the global each one defines. One that the page has already loaded
  // is not fetched again: the table page loads drag-reorder.js for its
  // column chooser. The URL of NAME.js is passed as data-NAME-src.
  var SHARED_FILES = { "drag-reorder": "DatasetteDragReorder" };

  // Each action maps a button selector to the function that opens the
  // corresponding dialog, the files besides edit-tools.js that define
  // it, and the shared files it uses.
  var ACTIONS = [
    {
      selector: 'button[data-database-action="create-table"]',
      open: "openTableCreateDialog",
      files: ["table"],
      shared: ["drag-reorder"],
      enabled: function () {
        return !!databasePageData().createTable;
      },
      // Dropping a file onto the page opens this dialog with it, see
      // bindPageFileDrop()
      dropFile: {
        open: "openTableCreateDialogWithFile",
        // Several files at once are each made into a table
        openMany: "openTableCreateDialogWithFiles",
        enabled: function () {
          return !!databasePageData().createTable.canInsertRows;
        },
        title: "Create a new table",
        text: function () {
          return [
            "Drop one or more CSV, TSV or JSON files to create a table from each in ",
            databasePageData().createTable.databaseName,
          ];
        },
      },
    },
    {
      selector: 'button[data-table-action="alter-table"]',
      open: "openTableAlterDialog",
      files: ["table"],
      shared: ["drag-reorder"],
      enabled: function () {
        return !!tablePageData().alterTable;
      },
    },
    {
      selector: 'button[data-table-action="extract-columns"]',
      open: "openExtractColumnsDialog",
      files: ["extract"],
      enabled: function () {
        return !!tablePageData().extractColumns;
      },
    },
    {
      selector: 'button[data-table-action="insert-row"]',
      open: "openRowInsertDialog",
      files: ["rows", "links"],
      enabled: function () {
        return !!tablePageData().insertRow;
      },
      dropFile: {
        open: "openRowInsertDialogWithFile",
        title: "Insert rows",
        text: function () {
          var data = tablePageData();
          return [
            "Drop a CSV, TSV or JSON file to insert its rows into ",
            data.table || data.insertRow.tableName,
          ];
        },
      },
    },
    {
      selector: 'button[data-row-action="edit"]',
      open: "openRowEditDialog",
      files: ["rows", "links"],
    },
    {
      selector: 'button[data-row-action="delete"]',
      open: "openRowDeleteDialog",
      files: ["delete"],
    },
    {
      selector: 'button[data-table-action="bulk-update"]',
      open: "openBulkUpdateDialog",
      files: ["bulk-update"],
      enabled: function () {
        return !!tablePageData().bulkUpdate;
      },
    },
    {
      selector: 'button[data-table-action="bulk-delete"]',
      open: "openBulkDeleteDialog",
      files: ["bulk-update"],
      enabled: function () {
        return !!tablePageData().bulkDelete;
      },
    },
    {
      selector: 'button[data-table-action="toggle-select-rows"]',
      open: "toggleBulkRowSelection",
      files: ["bulk-update"],
      enabled: function () {
        return !!(tablePageData().bulkUpdate || tablePageData().bulkDelete);
      },
    },
    {
      selector: 'button[data-table-action="bulk-undo"]',
      open: "openBulkUndoDialog",
      files: ["bulk-update"],
      enabled: function () {
        return !!(tablePageData().bulkUpdate || tablePageData().bulkDelete);
      },
    },
  ];

  // Fetches the file whose URL is in attribute, once. label names the file
  // in errors.
  function loadScriptFrom(attribute, label) {
    if (scriptPromises[attribute]) {
      return scriptPromises[attribute];
    }
    var src = currentScript && currentScript.getAttribute(attribute);
    scriptPromises[attribute] = new Promise(function (resolve, reject) {
      if (!src) {
        reject(new Error(label + " URL not configured"));
        return;
      }
      var script = document.createElement("script");
      script.src = src;
      script.async = true;
      script.onload = function () {
        script.dataset.datasetteLoaded = "true";
        resolve();
      };
      script.onerror = function () {
        script.remove();
        reject(new Error("Could not load " + src));
      };
      document.head.appendChild(script);
    }).catch(function (error) {
      // Allow a later click to retry
      delete scriptPromises[attribute];
      throw error;
    });
    return scriptPromises[attribute];
  }

  // name is "" for edit-tools.js, or NAME for edit-tools-NAME.js
  function loadScript(name) {
    return loadScriptFrom(
      name ? "data-edit-tools-" + name + "-src" : "data-edit-tools-src",
      "edit-tools" + (name ? "-" + name : "") + ".js",
    );
  }

  // For a dialog to fetch a file that only part of it uses, the first
  // time that part is used: edit-tools-import.js, which the create table
  // and insert row dialogs use to import data. See loadImportTools().
  window.datasetteLoadEditTools = loadScript;

  // name is a key of SHARED_FILES
  function loadSharedScript(name) {
    if (window[SHARED_FILES[name]]) {
      return Promise.resolve();
    }
    return loadScriptFrom("data-" + name + "-src", name + ".js");
  }

  function isLoaded(tools, action) {
    return !!(
      tools &&
      typeof tools[action.open] === "function" &&
      !tools[action.open].loadsFirst
    );
  }

  // Resolves to window.datasetteEditTools once all of the files action
  // needs have run, which adds action.open to it
  function loadEditTools(action) {
    return Promise.all(
      [""]
        .concat(action.files)
        .map(loadScript)
        .concat((action.shared || []).map(loadSharedScript)),
    ).then(function () {
      var tools = window.datasetteEditTools;
      if (!isLoaded(tools, action)) {
        throw new Error("edit-tools.js did not initialize");
      }
      addLoadingOpeners(tools);
      return tools;
    });
  }

  // window.datasetteEditTools has every open function once any of the
  // files has loaded: one whose files have not loaded yet loads them first
  function addLoadingOpeners(tools) {
    ACTIONS.forEach(function (action) {
      if (tools[action.open]) {
        return;
      }
      var opener = function (button, manager) {
        return loadEditTools(action).then(function (tools) {
          return tools[action.open](button, manager);
        });
      };
      opener.loadsFirst = true;
      tools[action.open] = opener;
    });
  }

  function matchAction(target, actions) {
    if (!target || !target.closest) {
      return null;
    }
    for (var i = 0; i < actions.length; i += 1) {
      var button = target.closest(actions[i].selector);
      if (button) {
        return { action: actions[i], button: button };
      }
    }
    return null;
  }

  // Opens action's dialog, loading it first if need be. how(tools, button)
  // does the opening.
  function openDialog(action, button, how) {
    if (pendingOpen) {
      return;
    }
    pendingOpen = true;
    if (button) {
      button.setAttribute("aria-busy", "true");
    }
    loadEditTools(action)
      .then(function (editTools) {
        return how(editTools, button);
      })
      .catch(function (error) {
        console.error(error);
        window.DatasetteModal.alert({
          message: "Could not load the editing tools. Please try again.",
        });
      })
      .finally(function () {
        pendingOpen = false;
        if (button) {
          button.removeAttribute("aria-busy");
        }
      });
  }

  // Files whose name or type says they hold text that the import dialogs
  // can read. Others, such as spreadsheets and images, are turned away
  // before a dialog opens. The same test as isImportableFile() in
  // edit-tools.js.
  function isImportableFile(file) {
    if (/\.(csv|tsv|tab|txt|json)$/i.test(file.name || "")) {
      return true;
    }
    return /^text\//.test(file.type) || file.type === "application/json";
  }

  // The first file on the clipboard, or null
  function clipboardFile(clipboardData) {
    var files = clipboardData && clipboardData.files;
    return files && files.length ? files[0] : null;
  }

  // Whether a paste would go into a form field or other editable element,
  // such as the SQL editor
  function isEditable(target) {
    return !!(
      target &&
      target.closest &&
      (target.isContentEditable ||
        target.closest("input, textarea, select, [contenteditable]"))
    );
  }

  function isFileDrag(ev) {
    var types = ev.dataTransfer && ev.dataTransfer.types;
    return !!types && Array.prototype.indexOf.call(types, "Files") !== -1;
  }

  function buildDropOverlay(dropFile) {
    var overlay = document.createElement("div");
    overlay.className = "page-file-drop";
    overlay.hidden = true;
    // Only a pointer can drag a file here; the same dialog is in the
    // page's menus for everyone else
    overlay.setAttribute("aria-hidden", "true");
    var panel = document.createElement("div");
    panel.className = "page-file-drop-panel";
    var title = document.createElement("p");
    title.className = "page-file-drop-title";
    title.textContent = dropFile.title;
    var text = document.createElement("p");
    text.className = "page-file-drop-text";
    var parts = dropFile.text();
    text.appendChild(document.createTextNode(parts[0]));
    var name = document.createElement("strong");
    name.textContent = parts[1];
    text.appendChild(name);
    panel.appendChild(title);
    panel.appendChild(text);
    overlay.appendChild(panel);
    document.body.appendChild(overlay);
    return overlay;
  }

  // Dragging a file over the page shows a drop zone covering it. Dropping
  // the file there opens action's dialog with the file in it, as if it
  // had been dropped onto the dialog's own textarea. So does pasting a
  // file, when nothing that can be typed in has focus.
  function bindPageFileDrop(action, manager) {
    var dropFile = action.dropFile;
    var overlay = null;

    function openWithFile(file) {
      openDialog(
        action,
        document.querySelector(action.selector),
        function (tools, button) {
          return tools[dropFile.open](button, manager, file);
        },
      );
    }

    // Opens the dialog with several files, which says which of them it
    // cannot use. False if none of them can be, and nothing was opened.
    function openWithFiles(files) {
      if (!files.some(isImportableFile)) {
        return false;
      }
      openDialog(
        action,
        document.querySelector(action.selector),
        function (tools, button) {
          return tools[dropFile.openMany](button, manager, files);
        },
      );
      return true;
    }

    // The dialogs tell people about this, see dataDropZoneHtml() in
    // edit-tools.js
    document.body.classList.add("datasette-page-file-drop");
    // dragenter and dragleave fire for each element the drag passes over,
    // so the drag has left the page once every enter has had its leave
    var depth = 0;

    function isShown() {
      return !!overlay && !overlay.hidden;
    }

    function hide() {
      depth = 0;
      if (overlay) {
        overlay.hidden = true;
      }
    }

    document.addEventListener("dragenter", function (ev) {
      if (!isFileDrag(ev)) {
        return;
      }
      if (!isShown()) {
        // A dialog that is open has drop targets of its own
        if (pendingOpen || document.querySelector("dialog[open]")) {
          return;
        }
        overlay = overlay || buildDropOverlay(dropFile);
        overlay.hidden = false;
        // Fetched now, to be ready by the time the file is dropped
        loadEditTools(action).catch(function () {});
      }
      ev.preventDefault();
      depth += 1;
    });

    document.addEventListener("dragover", function (ev) {
      if (!isShown()) {
        return;
      }
      ev.preventDefault();
      ev.dataTransfer.dropEffect = "copy";
    });

    document.addEventListener("dragleave", function () {
      if (!isShown()) {
        return;
      }
      depth -= 1;
      if (depth <= 0) {
        hide();
      }
    });

    document.addEventListener("dragend", hide);

    document.addEventListener("drop", function (ev) {
      if (!isShown()) {
        return;
      }
      // Without this the browser would leave the page to show the file
      ev.preventDefault();
      hide();
      var files = ev.dataTransfer && ev.dataTransfer.files;
      if (!files || !files.length) {
        return;
      }
      if (files.length > 1) {
        var message = "Drop one file at a time.";
        if (dropFile.openMany) {
          // Copied now: the list is emptied once the event is over
          if (openWithFiles(Array.prototype.slice.call(files))) {
            return;
          }
          message = "None of those look like CSV, TSV or JSON files.";
        }
        window.DatasetteModal.alert({ message: message });
        return;
      }
      var file = files[0];
      if (!isImportableFile(file)) {
        window.DatasetteModal.alert({
          message:
            (file.name || "That file") +
            " does not look like a CSV, TSV or JSON file.",
        });
        return;
      }
      openWithFile(file);
    });

    document.addEventListener("paste", function (ev) {
      if (
        pendingOpen ||
        isEditable(ev.target) ||
        document.querySelector("dialog[open]")
      ) {
        return;
      }
      var pasted = Array.prototype.slice.call(
        (ev.clipboardData && ev.clipboardData.files) || [],
      );
      if (pasted.length > 1 && dropFile.openMany) {
        if (openWithFiles(pasted)) {
          ev.preventDefault();
        }
        return;
      }
      var file = clipboardFile(ev.clipboardData);
      // Anything else, such as a picture, is left alone
      if (!file || !isImportableFile(file)) {
        return;
      }
      ev.preventDefault();
      openWithFile(file);
    });
  }

  function validateJsonColumnField(field) {
    var value = field.input.value;
    if (value.trim() === "") {
      field.clearValidity();
      return true;
    }
    try {
      JSON.parse(value);
      field.clearValidity();
      return true;
    } catch (error) {
      field.setValidity(
        "Invalid JSON" + (error && error.message ? ": " + error.message : ""),
      );
      return false;
    }
  }

  // Registered eagerly (rather than from edit-tools-rows.js) so it keeps its
  // place in plugin registration order - the first makeColumnField() to
  // return a control wins.
  function registerBuiltinColumnFieldPlugins(manager) {
    if (!manager || !manager.registerPlugin) {
      return;
    }
    manager.registerPlugin("datasette-json-column", {
      version: "1.0",
      makeColumnField: function (context) {
        if (!context.columnType || context.columnType.type !== "json") {
          return;
        }
        return {
          useTextarea: true,
          render: function (field) {
            field.input.addEventListener("input", function () {
              validateJsonColumnField(field);
            });
            field.input.addEventListener("change", function () {
              validateJsonColumnField(field);
            });
            validateJsonColumnField(field);
            return field.input;
          },
          focus: function (field) {
            field.input.focus();
          },
        };
      },
    });
  }

  document.addEventListener("datasette_init", function (evt) {
    var manager = evt.detail;
    registerBuiltinColumnFieldPlugins(manager);

    if (!window.fetch || !window.HTMLDialogElement) {
      return;
    }
    var actions = ACTIONS.filter(function (action) {
      return !action.enabled || action.enabled();
    });
    if (!actions.length) {
      return;
    }

    var undoButton = document.querySelector(
      'button[data-table-action="bulk-undo"]',
    );
    if (undoButton) {
      updateUndoTitle(undoButton);
    }

    function preload(ev) {
      var match = matchAction(ev.target, actions);
      if (match) {
        if (match.button === undoButton) {
          updateUndoTitle(undoButton);
        }
        loadEditTools(match.action).catch(function () {});
      }
    }
    document.addEventListener("pointerover", preload);
    document.addEventListener("focusin", preload);

    // For code that opens a dialog from something other than one of the
    // buttons in ACTIONS, such as an item in a column's menu. name is the
    // action's open function, which is passed options as its third
    // argument. Returns false if the action is not available
    window.datasetteEditToolsLoader = {
      updateUndoTitle: updateUndoTitle,
      open: function (name, button, options) {
        var action = actions.find(function (candidate) {
          return candidate.open === name;
        });
        if (!action) {
          return false;
        }
        openDialog(action, button, function (tools, button) {
          return tools[action.open](button, manager, options);
        });
        return true;
      },
    };

    document.addEventListener("click", function (ev) {
      var match = matchAction(ev.target, actions);
      if (!match) {
        return;
      }
      ev.preventDefault();
      openDialog(match.action, match.button, function (tools, button) {
        return tools[match.action.open](button, manager);
      });
    });

    var bulkUpdateAction = actions.filter(function (action) {
      return action.open === "openBulkUpdateDialog";
    })[0];
    var bulkDeleteAction = actions.filter(function (action) {
      return action.open === "openBulkDeleteDialog";
    })[0];

    if (bulkUpdateAction) {
      window.datasetteOpenBulkUpdate = function (options) {
        var opts = options || {};
        openDialog(
          bulkUpdateAction,
          opts.returnFocusTo || null,
          function (tools) {
            return tools.openBulkUpdateDialog(
              opts.returnFocusTo || null,
              manager,
              opts,
            );
          },
        );
      };
    }
    if (bulkDeleteAction) {
      window.datasetteOpenBulkDelete = function (options) {
        var opts = options || {};
        openDialog(
          bulkDeleteAction,
          opts.returnFocusTo || null,
          function (tools) {
            return tools.openBulkDeleteDialog(
              opts.returnFocusTo || null,
              manager,
              opts,
            );
          },
        );
      };
    }

    function parseBulkHashPayload(raw) {
      if (!raw) {
        return {};
      }
      var decoded = raw;
      try {
        decoded = decodeURIComponent(raw);
      } catch (_err) {}
      try {
        var parsed = JSON.parse(decoded);
        return parsed && typeof parsed === "object" ? parsed : {};
      } catch (_err) {
        return null;
      }
    }

    function consumeBulkHashTrigger() {
      var hash = window.location.hash || "";
      var action = null;
      var raw = "";
      if (hash === "#bulk-update" || hash.indexOf("#bulk-update=") === 0) {
        action = bulkUpdateAction;
        raw =
          hash.indexOf("=") !== -1 ? hash.slice("#bulk-update=".length) : "";
      } else if (
        hash === "#bulk-delete" ||
        hash.indexOf("#bulk-delete=") === 0
      ) {
        action = bulkDeleteAction;
        raw =
          hash.indexOf("=") !== -1 ? hash.slice("#bulk-delete=".length) : "";
      } else {
        return;
      }

      // Remove fragment so reloading the page does not re-open the dialog
      try {
        window.history.replaceState(
          null,
          "",
          window.location.pathname + window.location.search,
        );
      } catch (_err) {}

      if (!action) {
        return;
      }

      var payload = parseBulkHashPayload(raw);
      if (payload === null) {
        window.DatasetteModal.alert({
          message:
            "Could not read the bulk operation configuration from this URL.",
        });
        return;
      }

      openDialog(action, null, function (tools) {
        return tools[action.open](null, manager, payload);
      });
    }

    consumeBulkHashTrigger();
    window.addEventListener("hashchange", consumeBulkHashTrigger);

    // A page has at most one dialog that a file can be dropped onto
    var dropAction = actions.filter(function (action) {
      return (
        action.dropFile &&
        (!action.dropFile.enabled || action.dropFile.enabled())
      );
    })[0];
    if (dropAction && window.DataTransfer) {
      bindPageFileDrop(dropAction, manager);
    }
  });
})();
