// Helpers shared by Datasette's editing dialogs.
//
// The dialogs are split across several modules. The buttons that open them
// load them with data-ds-module (see ds-module.js), and they import this one:
//
// - edit-tools-table.js: the create table and alter table dialogs
// - edit-tools-rows.js: the insert row and edit row dialogs
// - edit-tools-links.js: the many-to-many link editor in those dialogs
// - edit-tools-delete.js: the delete row dialog
// - edit-tools-import.js: importing CSV, TSV and JSON, for the create
//   table and insert row dialogs. Neither imports it when it opens: they
//   call loadImportTools() once they are being used to import data, then
//   use it as importTools.

// Create an element. props sets: class (className), text (textContent),
// attrs (setAttribute for each), dataset (dataset[key] for each), on
// (addEventListener for each) and any other key as a property, such as
// type, id, value, hidden or disabled - applied in the order given. Each
// further argument is appended as a child: a node, or a string as text.
import { DatasetteModal } from "datasette/modal.js";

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
    node.appendChild(
      typeof child === "string" ? document.createTextNode(child) : child,
    );
  }
  return node;
}

// edit-tools-import.js, once loadImportTools() has imported it
var importTools = null;

function importToolsLoaded() {
  return importTools !== null;
}

// Resolves once edit-tools-import.js has loaded. A dialog calls this as
// soon as it is switched to importing data, so that the file has usually
// arrived by the time there is something to import.
async function loadImportTools() {
  importTools ??= await import("datasette/edit-tools-import.js");
}

// The datasetteManager object, for the makeColumnField() plugin hook
function datasetteManager() {
  return window.__DATASETTE__;
}

var IMPORT_TOOLS_LOAD_ERROR =
  "Could not load the import tools. Check your connection and try again.";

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

export {
  _E,
  bulkInsertPreviewValue,
  confirmDiscardInDialog,
  datasetteManager,
  delimiterPreviewRows,
  ensureRowMutationStatus,
  IMPORT_TOOLS_LOAD_ERROR,
  importTools,
  importToolsLoaded,
  isRowPage,
  loadImportTools,
  m2mFetchJson,
  m2mJoinNames,
  m2mLinksEditableByDefault,
  m2mNumberText,
  m2mSentence,
  nextRowActionFocusTarget,
  parseJsonObjectRows,
  readTextFile,
  rowDisplayLabel,
  rowElementForActionButton,
  rowMutationRequestError,
  rowResourceUrl,
  rowTitleLabel,
  showRowMutationStatus,
  splitDelimitedRows,
  tableBaseUrl,
  tablePageData,
  tildeEncode,
};
