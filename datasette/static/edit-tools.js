// Helpers shared by Datasette's editing dialogs.
//
// The dialogs are split across several files, which edit-tools-loader.js
// fetches on demand, each time together with this one:
//
// - edit-tools-table.js: the create table and alter table dialogs
// - edit-tools-extract.js: the extract columns dialog
// - edit-tools-rows.js: the insert row and edit row dialogs
// - edit-tools-links.js: the many-to-many link editor in those dialogs
// - edit-tools-delete.js: the delete row dialog
// - edit-tools-import.js: importing CSV, TSV and JSON, for the create
//   table and insert row dialogs. Neither loads it when it opens: they
//   call loadImportTools() once they are being used to import data.
//
// They are classic scripts sharing the page's global scope, so each can
// call the functions defined here, and each adds the functions that open
// its dialogs to window.datasetteEditTools.

// Create an element. props sets: class (className), text (textContent),
// attrs (setAttribute for each), dataset (dataset[key] for each), on
// (addEventListener for each) and any other key as a property, such as
// type, id, value, hidden or disabled - applied in the order given. Each
// further argument is appended as a child: a node, a string as text, or
// null for no child.
function _E(tag, props) {
  var node = document.createElement(tag);
  Object.keys(props || {}).forEach(function (key) {
    var value = props[key];
    if (key === "class") {
      node.className = value;
    } else if (key === "text") {
      node.textContent = value;
    } else if (key === "attrs" || key === "dataset" || key === "on") {
      Object.keys(value).forEach(function (name) {
        if (key === "attrs") {
          node.setAttribute(name, value[name]);
        } else if (key === "dataset") {
          node.dataset[name] = value[name];
        } else {
          node.addEventListener(name, value[name]);
        }
      });
    } else {
      node[key] = value;
    }
  });
  for (var i = 2; i < arguments.length; i += 1) {
    var child = arguments[i];
    if (child === null) {
      continue;
    }
    node.appendChild(
      typeof child === "string" ? document.createTextNode(child) : child,
    );
  }
  return node;
}

function importToolsLoaded() {
  return typeof runRowImport === "function";
}

// Resolves once edit-tools-import.js has loaded. A dialog calls this as
// soon as it is switched to importing data, so that the file has usually
// arrived by the time there is something to import.
function loadImportTools() {
  if (importToolsLoaded()) {
    return Promise.resolve();
  }
  if (!window.datasetteLoadEditTools) {
    return Promise.reject(new Error("edit-tools-import.js is not available"));
  }
  return window.datasetteLoadEditTools("import").then(function () {
    if (!importToolsLoaded()) {
      throw new Error("edit-tools-import.js did not initialize");
    }
  });
}

var IMPORT_TOOLS_LOAD_ERROR =
  "Could not load the import tools. Check your connection and try again.";

// The drop zone under the "Paste TSV, CSV, or JSON" textarea of the
// create table from data and insert multiple rows dialogs. prefix is the
// dialog's class prefix: the button is PREFIX-open-file. page is "database"
// or "table", the page that a file can also be dropped onto to open the
// dialog with it. The tip saying so is only shown on a page where that
// works, see bindPageFileDrop() in edit-tools-loader.js. multiple is true
// if several files can be dropped or opened at once.
function dataDropZoneHtml(prefix, page, multiple) {
  var drop = multiple
    ? "Drop one or more CSV, TSV or JSON files here"
    : "Drop a CSV, TSV or JSON file here";
  var open = multiple ? "Open files" : "Open a file";
  var tip = multiple
    ? "drop files anywhere on the " +
      page +
      " page to open this dialog with them already loaded."
    : "drop a file anywhere on the " +
      page +
      " page to open this dialog with it already loaded.";
  return `<div class="data-drop-zone ${prefix}-drop-zone">
    <p class="data-drop-zone-main"><svg class="data-drop-zone-icon" aria-hidden="true" xmlns="http://www.w3.org/2000/svg" width="22" height="22" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.75" stroke-linecap="round" stroke-linejoin="round"><path d="M15 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V7Z"></path><path d="M14 2v4a2 2 0 0 0 2 2h4"></path><path d="M12 12v6"></path><path d="m15 15-3-3-3 3"></path></svg><span class="data-drop-zone-text">${drop}</span><button type="button" class="modal-btn modal-btn-ghost data-drop-zone-open ${prefix}-open-file">${open}</button></p>
    <p class="data-drop-zone-tip"><svg aria-hidden="true" xmlns="http://www.w3.org/2000/svg" width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M15 14c.2-1 .7-1.7 1.5-2.5 1-.9 1.5-2.2 1.5-3.5A6 6 0 0 0 6 8c0 1 .2 2.2 1.5 3.5.7.7 1.3 1.5 1.5 2.5"></path><path d="M9 18h6"></path><path d="M10 22h4"></path></svg><span>Tip: you can also ${tip}</span></p>
  </div>`;
}

// The first file on the clipboard, or null
function firstClipboardFile(clipboardData) {
  if (!clipboardData) {
    return null;
  }
  if (clipboardData.files && clipboardData.files.length) {
    return clipboardData.files[0];
  }
  var items = clipboardData.items || [];
  for (var i = 0; i < items.length; i += 1) {
    if (items[i].kind === "file") {
      return items[i].getAsFile();
    }
  }
  return null;
}

// Whether a file's name or type says it holds text that the import
// dialogs can read. The same test as isImportableFile() in
// edit-tools-loader.js.
function isImportableFile(file) {
  if (/\.(csv|tsv|tab|txt|json)$/i.test(file.name || "")) {
    return true;
  }
  return /^text\//.test(file.type) || file.type === "application/json";
}

// A pasted file that the import dialogs can read, or null. Copying cells
// in a spreadsheet also puts a picture of them on the clipboard, which is
// left alone so that their text is pasted as usual.
function importableClipboardFile(clipboardData) {
  var file = firstClipboardFile(clipboardData);
  return file && isImportableFile(file) ? file : null;
}

// Pasted files for a dialog that takes several at once: every file on
// the clipboard if any of them can be read, so that the dialog can say
// which were left out. Otherwise an empty list, and the paste is left
// alone.
function importableClipboardFiles(clipboardData) {
  var files = Array.prototype.slice.call(
    (clipboardData && clipboardData.files) || [],
  );
  if (files.length > 1) {
    return files.some(isImportableFile) ? files : [];
  }
  var file = importableClipboardFile(clipboardData);
  return file ? [file] : [];
}

function ensureRowMutationStatus(manager) {
  var status = document.querySelector(".row-mutation-status");
  if (status) {
    return status;
  }

  status = _E("p", {
    class: "row-mutation-status",
    hidden: true,
    attrs: { role: "status", "aria-live": "polite", tabindex: "-1" },
  });

  var tableWrapper = document.querySelector(manager.selectors.tableWrapper);
  if (tableWrapper && tableWrapper.parentNode) {
    tableWrapper.parentNode.insertBefore(status, tableWrapper);
  } else {
    document.body.appendChild(status);
  }
  return status;
}

function showRowMutationStatus(manager, message, isError) {
  var status = ensureRowMutationStatus(manager);
  status.hidden = false;
  status.classList.toggle("row-mutation-status-error", !!isError);
  status.textContent = message;
  return status;
}

function jsonRowIsObject(item) {
  return !!(item && typeof item === "object" && !Array.isArray(item));
}

function extractJsonObjectRows(parsed) {
  if (Array.isArray(parsed)) {
    return parsed;
  }
  if (!jsonRowIsObject(parsed)) {
    throw new Error(
      "JSON must be an array of objects, or an object containing an array of objects.",
    );
  }

  var bestRows = null;
  Object.keys(parsed).forEach(function (key) {
    var value = parsed[key];
    if (!Array.isArray(value) || !value.every(jsonRowIsObject)) {
      return;
    }
    if (!bestRows || value.length > bestRows.length) {
      bestRows = value;
    }
  });
  if (!bestRows) {
    throw new Error(
      "JSON object must contain at least one root key with an array of objects.",
    );
  }
  return bestRows;
}

function parseJsonObjectRows(text) {
  var parsed;
  try {
    parsed = JSON.parse(text);
  } catch (error) {
    throw new Error("Invalid JSON: " + error.message);
  }
  var rows = extractJsonObjectRows(parsed);
  if (!rows.length) {
    throw new Error("No rows found to preview.");
  }
  return rows;
}

// Asks before throwing away unsaved changes, using a nested dialog because
// native prompts such as window.confirm() can be silently dismissed by
// embedded browsers. Returns a promise for modal.beforeClose(), which keeps
// the dialog open unless the user chooses to discard.
function confirmDiscardInDialog(message) {
  return DatasetteModal.confirm({
    message: message,
    confirmLabel: "Discard",
    cancelLabel: "Keep editing",
    danger: true,
  });
}

function rowMutationRequestError(response, data) {
  if (data && data.errors) {
    return new Error(data.errors.join(" "));
  }
  if (data && data.error) {
    return new Error(data.error);
  }
  if (data && data.title) {
    return new Error(data.title);
  }
  return new Error("Request failed with HTTP " + response.status);
}

function tildeDecode(value) {
  if (!value) {
    return "";
  }
  var placeholder = "__datasette_percent_placeholder__";
  try {
    return decodeURIComponent(
      value.replace(/%/g, placeholder).replace(/~/g, "%").replace(/\+/g, " "),
    ).replace(new RegExp(placeholder, "g"), "%");
  } catch (_error) {
    return value;
  }
}

function tildeEncode(value) {
  var bytes = new TextEncoder().encode(String(value));
  var encoded = "";
  bytes.forEach(function (byte) {
    var isSafe =
      (byte >= 65 && byte <= 90) ||
      (byte >= 97 && byte <= 122) ||
      (byte >= 48 && byte <= 57) ||
      byte === 95 ||
      byte === 45;
    if (isSafe) {
      encoded += String.fromCharCode(byte);
    } else if (byte === 32) {
      encoded += "+";
    } else {
      encoded += "~" + byte.toString(16).toUpperCase().padStart(2, "0");
    }
  });
  return encoded;
}

function rowDisplayLabel(row) {
  // The server writes the primary key as text for people to read. Custom
  // templates from before data-row-display only have the encoded row path.
  if (row.hasAttribute("data-row-display")) {
    return row.getAttribute("data-row-display");
  }
  return tildeDecode(row.getAttribute("data-row") || "");
}

function rowTitleLabel(row) {
  return row.getAttribute("data-row-label") || "";
}

function tableBaseUrl() {
  var tableUrl =
    window._datasetteTableData && window._datasetteTableData.tableUrl;
  var url = new URL(tableUrl || location.href, location.href);
  url.hash = "";
  url.search = "";
  return url;
}

function tablePageData() {
  return window._datasetteTableData || {};
}

function isRowPage() {
  return document.body && document.body.classList.contains("row");
}

function rowElementForActionButton(button) {
  return (
    button.closest("[data-row]") ||
    (button.getAttribute("data-row") ? button : null)
  );
}

function rowResourceUrl(row) {
  var rowId = row.getAttribute("data-row");
  if (!rowId) {
    return null;
  }
  var url = tableBaseUrl();
  url.pathname = url.pathname.replace(/\/$/, "") + "/" + rowId;
  return url;
}

function nextRowActionFocusTarget(row, action) {
  var selector = 'button[data-row-action="' + action + '"]:not([disabled])';
  var sibling = row.nextElementSibling;
  while (sibling) {
    var nextButton = sibling.querySelector(selector);
    if (nextButton) {
      return nextButton;
    }
    sibling = sibling.nextElementSibling;
  }

  sibling = row.previousElementSibling;
  while (sibling) {
    var previousButton = sibling.querySelector(selector);
    if (previousButton) {
      return previousButton;
    }
    sibling = sibling.previousElementSibling;
  }

  return null;
}

function readTextFile(file) {
  if (file.text) {
    return file.text();
  }
  return new Promise(function (resolve, reject) {
    var reader = new FileReader();
    reader.onload = function () {
      resolve(reader.result || "");
    };
    reader.onerror = function () {
      reject(reader.error);
    };
    reader.readAsText(file);
  });
}

function splitDelimitedRows(text, delimiter) {
  var rows = [];
  var row = [];
  var cell = "";
  var inQuotes = false;

  for (var i = 0; i < text.length; i += 1) {
    var character = text[i];
    if (inQuotes) {
      if (character === '"') {
        if (text[i + 1] === '"') {
          cell += '"';
          i += 1;
        } else {
          inQuotes = false;
        }
      } else {
        cell += character;
      }
      continue;
    }

    if (character === '"') {
      inQuotes = true;
    } else if (character === delimiter) {
      row.push(cell);
      cell = "";
    } else if (character === "\n" || character === "\r") {
      row.push(cell);
      rows.push(row);
      row = [];
      cell = "";
      if (character === "\r" && text[i + 1] === "\n") {
        i += 1;
      }
    } else {
      cell += character;
    }
  }

  if (inQuotes) {
    throw new Error("Unclosed quoted value.");
  }
  row.push(cell);
  rows.push(row);

  while (rows.length && bulkInsertDelimitedRowIsBlank(rows[rows.length - 1])) {
    rows.pop();
  }
  return rows;
}

function bulkInsertDelimitedRowIsBlank(row) {
  return row.every(function (value) {
    return value.trim() === "";
  });
}

function delimiterPreviewRows(text, delimiter) {
  try {
    return splitDelimitedRows(text, delimiter);
  } catch (_error) {
    return [];
  }
}

function splitSingleColumnRows(text) {
  var rows = text.split(/\r\n|\n|\r/).map(function (line) {
    return [line];
  });
  while (rows.length && bulkInsertDelimitedRowIsBlank(rows[rows.length - 1])) {
    rows.pop();
  }
  return rows;
}

function bulkInsertPreviewValue(value) {
  if (value === null) {
    return "null";
  }
  if (typeof value === "object") {
    return JSON.stringify(value);
  }
  return String(value);
}

function m2mNumberText(count) {
  return Number(count).toLocaleString("en-US");
}

// The junction_kind values of the two kinds of junction table whose links
// can be edited without configuration. The third is "repeatable"
var M2M_JUNCTION_PLAIN = "plain";
var M2M_JUNCTION_EXTRA_COLUMNS = "extra_columns";

// Links can be added, removed and changed through plain junction tables
// and junction tables with extra columns without configuration. Not
// through a repeatable junction table, or a kind this code does not know
function m2mLinksEditableByDefault(kind) {
  return kind === M2M_JUNCTION_PLAIN || kind === M2M_JUNCTION_EXTRA_COLUMNS;
}

// Ends text with a full stop, unless it ends with one already
function m2mSentence(text) {
  return /[.!?…]$/.test(text) ? text : text + ".";
}

function m2mJoinNames(names) {
  if (names.length < 2) {
    return names.join("");
  }
  return names.slice(0, -1).join(", ") + " and " + names[names.length - 1];
}

async function m2mFetchJson(url) {
  var response = await fetch(url, {
    headers: {
      Accept: "application/json",
    },
  });
  var data = null;
  try {
    data = await response.json();
  } catch (_error) {
    data = null;
  }
  if (!response.ok || (data && data.ok === false)) {
    throw rowMutationRequestError(response, data);
  }
  return data;
}
