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
      script.onload = resolve;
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

    function preload(ev) {
      var match = matchAction(ev.target, actions);
      if (match) {
        loadEditTools(match.action).catch(function () {});
      }
    }
    document.addEventListener("pointerover", preload);
    document.addEventListener("focusin", preload);

    // Loads the files an action needs, then opens its dialog. button is
    // the element that opened it, which gets focus back afterwards
    function openAction(action, button, options) {
      if (pendingOpen) {
        return;
      }
      pendingOpen = true;
      button.setAttribute("aria-busy", "true");
      loadEditTools(action)
        .then(function (editTools) {
          editTools[action.open](button, manager, options);
        })
        .catch(function (error) {
          console.error(error);
          window.DatasetteModal.alert({
            message: "Could not load the editing tools. Please try again.",
          });
        })
        .finally(function () {
          pendingOpen = false;
          button.removeAttribute("aria-busy");
        });
    }

    // For code that opens a dialog from something other than one of the
    // buttons in ACTIONS, such as an item in a column's menu. name is the
    // action's open function, which is passed options as its third
    // argument. Returns false if the action is not available
    window.datasetteEditToolsLoader = {
      open: function (name, button, options) {
        var action = actions.find(function (candidate) {
          return candidate.open === name;
        });
        if (!action) {
          return false;
        }
        openAction(action, button, options);
        return true;
      },
    };

    document.addEventListener("click", function (ev) {
      var match = matchAction(ev.target, actions);
      if (!match) {
        return;
      }
      ev.preventDefault();
      openAction(match.action, match.button);
    });
  });
})();
