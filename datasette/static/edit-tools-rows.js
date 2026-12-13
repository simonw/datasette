// The insert row and edit row dialogs, including bulk insert and the
// fields for each column. Needs edit-tools.js and edit-tools-links.js,
// whose link editor these dialogs show for each many-to-many relationship,
// and which builds its forms with the field functions here. See the notes
// in edit-tools.js.

var ROW_EDIT_DIALOG_ID = "row-edit-dialog";

var rowEditDialogState = null;

var ROW_EDIT_BINARY_IMAGE_PREVIEW_MAX_BYTES = 10 * 1024 * 1024;

function hideRowMutationStatus() {
  var status = document.querySelector(".row-mutation-status");
  if (!status) {
    return;
  }
  status.hidden = true;
  status.classList.remove("row-mutation-status-error");
  status.textContent = "";
}

// Row paths are built by encode_key_value() in datasette/utils/__init__.py.
// Text is tilde-encoded. $empty is the empty string, and i:345, f:... and
// b:... are an integer, a float and a binary value.
function encodeKeyValue(value, typed) {
  if (typeof value === "number" && typed) {
    // A float cannot be told apart from an integer here, so only encode
    // values that are certain to be integers
    return Number.isSafeInteger(value) ? "i:" + value : null;
  }
  if (typeof value !== "string" && typeof value !== "number") {
    // null has no row path, and binary values arrive as base64 objects
    return null;
  }
  return value === "" ? "$empty" : tildeEncode(value);
}

function insertedRowStatusMessage(rowId, rowLabel) {
  var message = "Inserted row " + rowId;
  if (rowLabel && rowLabel !== rowId) {
    message += " (" + rowLabel + ")";
  }
  return message + ".";
}

function tableInsertData() {
  return tablePageData().insertRow;
}

function tableForeignKeys() {
  return tablePageData().foreignKeys || {};
}

function foreignKeyAutocompleteUrl(column) {
  return tableForeignKeys()[column] || null;
}

function autocompleteRowPk(row) {
  var pks = (row && row.pks) || {};
  var keys = Object.keys(pks);
  if (keys.length !== 1) {
    return null;
  }
  return pks[keys[0]];
}

function foreignKeyAutocompleteInputValue(row) {
  return row?._exactIntegerKey ?? autocompleteRowPk(row);
}

function exactForeignKeyAutocompleteResults(rows) {
  return rows.map(function (row) {
    var pk = autocompleteRowPk(row);
    if (!Number.isInteger(pk) || Number.isSafeInteger(pk)) {
      return row;
    }
    // The JSON number has already been rounded by the browser. For
    // integer primary keys, the server's URL path preserves the digits.
    var match = /^(?:i:)?(-?\d+)$/.exec(row.path || "");
    if (match && Number(match[1]) === pk) {
      return Object.assign({}, row, { _exactIntegerKey: match[1] });
    }
    return row;
  });
}

function foreignKeyAutocompleteNumberLiteral(row, pk) {
  if (row._exactIntegerKey !== undefined) {
    return row._exactIntegerKey;
  }
  var decimal = JSON.stringify(pk);
  var path = row.path || "";
  if (path.startsWith("f:")) {
    // The typed URL key says the number was stored as a REAL.
    return /^-?\d+$/.test(decimal) ? decimal + ".0" : decimal;
  }
  var key = tildeDecode(path.replace(/^i:/, ""));
  try {
    if (JSON.parse(key) === pk) {
      return key;
    }
  } catch (_error) {
    // The path is not a JSON number.
  }
  return decimal;
}

function foreignKeyRowUrl(autocompleteUrl, row) {
  var url = new URL(autocompleteUrl, location.href);
  if (!/\/-\/autocomplete\/?$/.test(url.pathname)) {
    return null;
  }
  // The server encodes the row path, as only it knows the column types
  if (!row || !row.path) {
    return null;
  }
  url.pathname =
    url.pathname.replace(/\/-\/autocomplete\/?$/, "") + "/" + row.path;
  url.search = "";
  url.hash = "";
  return url.toString();
}

function foreignKeyLabelText(row) {
  var pk = foreignKeyAutocompleteInputValue(row);
  var label = row && row.label;
  if (
    label !== null &&
    typeof label !== "undefined" &&
    String(label) !== String(pk)
  ) {
    return String(label);
  }
  return "View row";
}

function rowEditMetaTextWithoutCurrentValue(meta) {
  return (meta.dataset.baseMeta || "")
    .split(" · ")
    .filter(function (part) {
      return part !== "Current value: NULL";
    })
    .join(" · ");
}

function updateRowEditForeignKeySeparator(meta) {
  var separator = meta.querySelector(".row-edit-fk-separator");
  if (!separator) {
    return;
  }
  var baseMeta = meta.querySelector(".row-edit-base-meta");
  var hasBaseMeta = !!(baseMeta && baseMeta.textContent);
  separator.textContent = hasBaseMeta ? " · " : "";
  separator.hidden = !hasBaseMeta;
}

function updateRowEditFieldMetaHidden(meta) {
  var baseMeta = meta.querySelector(".row-edit-base-meta");
  var hasBaseMeta = !!(baseMeta && baseMeta.textContent);
  var foreignKeyLinkWrap = meta.querySelector(".row-edit-fk-link-wrap");
  var hasForeignKeyLink = foreignKeyLinkWrap && !foreignKeyLinkWrap.hidden;
  meta.hidden =
    meta.dataset.reserveSpace !== "1" && !hasBaseMeta && !hasForeignKeyLink;
}

function setRowEditBaseMetaText(meta, text) {
  var baseMeta = meta.querySelector(".row-edit-base-meta");
  if (!baseMeta) {
    return;
  }
  baseMeta.textContent = text || "";
  updateRowEditForeignKeySeparator(meta);
  updateRowEditFieldMetaHidden(meta);
}

function setForeignKeyMetaLink(meta, autocompleteUrl, row) {
  var wrap = meta.querySelector(".row-edit-fk-link-wrap");
  if (!wrap) {
    return;
  }
  var pkSpan = wrap.querySelector(".row-edit-fk-pk");
  var link = wrap.querySelector("a");
  var pk = foreignKeyAutocompleteInputValue(row);
  var url =
    pk === null || typeof pk === "undefined"
      ? null
      : foreignKeyRowUrl(autocompleteUrl, row);
  if (!url) {
    wrap.hidden = true;
    pkSpan.textContent = "";
    link.removeAttribute("href");
    link.textContent = "";
    link.removeAttribute("aria-label");
    setRowEditBaseMetaText(meta, meta.dataset.baseMeta || "");
    updateRowEditFieldMetaHidden(meta);
    return;
  }
  setRowEditBaseMetaText(meta, rowEditMetaTextWithoutCurrentValue(meta));
  var pkText = String(pk);
  var linkText = foreignKeyLabelText(row);
  pkSpan.textContent = pkText;
  link.href = url;
  link.textContent = linkText;
  link.setAttribute(
    "aria-label",
    "Open referenced row " + pkText + " " + linkText + " in a new tab",
  );
  wrap.hidden = false;
  updateRowEditFieldMetaHidden(meta);
}

async function resolveForeignKeyMetaLink(
  control,
  autocompleteUrl,
  meta,
  prepareResults,
  isCurrent,
) {
  var value = control.value.trim();
  if (!value) {
    setForeignKeyMetaLink(meta, autocompleteUrl, null);
    return;
  }

  var url = new URL(autocompleteUrl, location.href);
  url.searchParams.set("q", value);
  try {
    var response = await fetch(url.toString(), {
      headers: {
        Accept: "application/json",
      },
    });
    if (!response.ok) {
      throw new Error("HTTP " + response.status);
    }
    var data = await response.json();
    if (!isCurrent() || control.value.trim() !== value) {
      return;
    }
    var rows = (data && data.rows) || [];
    if (prepareResults) {
      rows = prepareResults(rows);
    }
    var row = rows.find(function (candidate) {
      var pk = foreignKeyAutocompleteInputValue(candidate);
      return pk !== null && typeof pk !== "undefined" && String(pk) === value;
    });
    setForeignKeyMetaLink(meta, autocompleteUrl, row || null);
  } catch (_error) {
    if (isCurrent() && control.value.trim() === value) {
      setForeignKeyMetaLink(meta, autocompleteUrl, null);
    }
  }
}

function tableInsertUrl() {
  var data = tableInsertData();
  if (data && data.path) {
    return new URL(data.path, location.href).toString();
  }
  var url = tableBaseUrl();
  url.pathname = url.pathname.replace(/\/$/, "") + "/-/insert";
  return url.toString();
}

function tableUpsertUrl() {
  var data = tableInsertData();
  if (data && data.upsertPath) {
    return new URL(data.upsertPath, location.href).toString();
  }
  return null;
}

function rowJsonUrl(row) {
  var url = rowResourceUrl(row);
  if (!url) {
    return "";
  }
  url.pathname = url.pathname + ".json";
  url.searchParams.set("_extra", "columns,column_types,column_details,m2m");
  // The first page of each many-to-many relationship, for its editor
  url.searchParams.set("_m2m_size", "20");
  // Extra column values in full: the edit forms are filled from them, so a
  // shortened value would be saved over the real one
  url.searchParams.set("_m2m_truncate", "0");
  return url.toString();
}

function rowUpdateUrl(row) {
  var url = rowResourceUrl(row);
  if (!url) {
    return "";
  }
  url.pathname = url.pathname.replace(/\/$/, "") + "/-/update";
  if (isRowPage()) {
    url.searchParams.set("_message", "1");
  }
  return url.toString();
}

function rowFragmentUrl(row) {
  var rowId = row.getAttribute("data-row");
  return rowFragmentUrlById(rowId);
}

function rowFragmentUrlById(rowId) {
  if (!rowId) {
    return "";
  }
  var url = tableBaseUrl();
  url.search = new URL(location.href).search;
  url.pathname = url.pathname.replace(/\/$/, "") + "/-/fragment";
  url.searchParams.delete("_next");
  url.searchParams.set("_row", rowId);
  url.searchParams.set("_nocount", "1");
  url.searchParams.set("_nofacet", "1");
  url.searchParams.set("_nosuggest", "1");
  return url.toString();
}

// Everything the insert and edit row dialogs, and the link editor inside
// them, know about the page they were opened from. openRowInsertDialog()
// and openRowEditDialog() build one when they open the dialog and keep it
// as rowEditDialogState.context; the dialogs reach the page only through
// it. This one reads a table or row page: button is the button that opened
// the dialog, inside the row to edit for the edit dialog. Most of it is
// read when asked for, as it was before there was a context, rather than
// copied when the dialog opens.
function rowDialogContextFromPage(button, manager) {
  var row;
  function rowElement() {
    if (typeof row === "undefined") {
      row = rowElementForActionButton(button);
    }
    return row;
  }
  return {
    manager: manager,
    // The element focus returns to when the dialog closes
    returnFocusTo: button,
    // window._datasetteTableData, or {}
    pageData: function () {
      return tablePageData();
    },
    // The insertRow part of it: columns, primary keys, the table name and
    // insert URLs. Undefined if rows cannot be inserted.
    insertData: function () {
      return tableInsertData();
    },
    // The database, table and table URL that column field plugins are told
    tableIdentity: function () {
      var pageData = tablePageData();
      return {
        database: pageData.database || null,
        table:
          pageData.table ||
          (tableInsertData() && tableInsertData().tableName) ||
          null,
        tableUrl: pageData.tableUrl || null,
      };
    },
    foreignKeyAutocompleteUrl: function (column) {
      return foreignKeyAutocompleteUrl(column);
    },
    // The many-to-many relationships a new row can be linked with
    m2mColumns: function () {
      return tableM2MColumns();
    },
    // A URL from the server, which may be relative, as a URL object
    resolveUrl: function (url) {
      return new URL(url, location.href);
    },
    // The table's own URL, with no query string
    tableUrl: function () {
      return tableBaseUrl().toString();
    },
    insertUrl: function () {
      return tableInsertUrl();
    },
    upsertUrl: function () {
      return tableUpsertUrl();
    },
    // The edit dialog's row: its element in the page, its row path, the
    // primary key and label shown for it, and the URLs to load, save and
    // re-render it
    rowElement: rowElement,
    rowId: function () {
      return rowElement().getAttribute("data-row") || "";
    },
    rowLabel: function () {
      return rowDisplayLabel(rowElement());
    },
    rowTitle: function () {
      return rowTitleLabel(rowElement());
    },
    rowJsonUrl: function () {
      return rowJsonUrl(rowElement());
    },
    rowUpdateUrl: function () {
      return rowUpdateUrl(rowElement());
    },
    rowFragmentUrl: function () {
      return rowFragmentUrl(rowElement());
    },
    // The status line above the table
    statusElement: function () {
      return ensureRowMutationStatus(manager);
    },
    showStatus: function (message, isError) {
      return showRowMutationStatus(manager, message, isError);
    },
    hideStatus: function () {
      hideRowMutationStatus();
    },
    // After saving: insertedRowId is the new row's path, or null if it has
    // none; linkSummary is the text about saved links for the status line.
    // Each closes the dialog.
    rowInserted: function (state, insertedRowId) {
      return showInsertedRowOnPage(state, insertedRowId);
    },
    // After "Insert and add another": like rowInserted(), but the dialog
    // stays open with blank fields
    rowInsertedAddAnother: function (state, insertedRowId) {
      return showInsertedRowOnPageAndAddAnother(state, insertedRowId);
    },
    rowUpdated: function (state, linkSummary) {
      return showUpdatedRowOnPage(state, linkSummary);
    },
    // After the dialog closes, when rows were inserted in bulk: go to url,
    // or reload the page if there is none
    reloadAfterClose: function (url) {
      if (url) {
        location.href = url;
      } else {
        location.reload();
      }
    },
  };
}

// A form loaded for another table supplies every part of the insert
// context that would otherwise come from the table page.
function rowInsertDialogContext(button, manager, options) {
  var context = rowDialogContextFromPage(button, manager);
  if (!options.formUrl) {
    return context;
  }
  var data = {};
  return Object.assign(context, {
    setInsertData: function (insertData) {
      data = insertData;
    },
    pageData: function () {
      return data;
    },
    insertData: function () {
      return data;
    },
    tableIdentity: function () {
      return {
        database: data.database,
        table: data.tableName,
        tableUrl: data.tableUrl,
      };
    },
    foreignKeyAutocompleteUrl: function (column) {
      return (data.foreignKeys || {})[column] || null;
    },
    m2mColumns: function () {
      return data.m2mColumns || [];
    },
    tableUrl: function () {
      return context.resolveUrl(data.tableUrl).toString();
    },
    insertUrl: function () {
      return data.path && context.resolveUrl(data.path).toString();
    },
    upsertUrl: function () {
      return data.upsertPath && context.resolveUrl(data.upsertPath).toString();
    },
    rowInsertedAddAnother: null,
    rowInserted: function (state, insertedRowId) {
      state.modal.close({ restoreFocus: false });
      var tableUrl = context.tableUrl();
      location.href = insertedRowId ? tableUrl + "/" + insertedRowId : tableUrl;
    },
  });
}

function isBase64JsonValue(value) {
  if (!value || typeof value !== "object" || Array.isArray(value)) {
    return false;
  }
  var keys = Object.keys(value);
  return (
    keys.length === 2 &&
    Object.prototype.hasOwnProperty.call(value, "$base64") &&
    Object.prototype.hasOwnProperty.call(value, "encoded") &&
    value.$base64 === true &&
    typeof value.encoded === "string"
  );
}

function shouldUseBinaryControl(value, options) {
  options = options || {};
  var sqliteType = (options.sqliteType || "").toLowerCase();
  return (
    isBase64JsonValue(value) ||
    sqliteType === "blob" ||
    options.valueKind === "binary"
  );
}

function binaryEncodedValue(value) {
  return isBase64JsonValue(value) ? value.encoded : "";
}

function binaryByteLengthFromBase64(encoded) {
  encoded = (encoded || "").replace(/\s/g, "");
  if (!encoded) {
    return 0;
  }
  var padding = 0;
  if (encoded.slice(-2) === "==") {
    padding = 2;
  } else if (encoded.slice(-1) === "=") {
    padding = 1;
  }
  return Math.max(0, Math.floor((encoded.length * 3) / 4) - padding);
}

function rowEditBinaryValue(encoded) {
  return {
    $base64: true,
    encoded: encoded || "",
  };
}

function formatRowEditBinarySize(byteLength) {
  var number = byteLength.toLocaleString();
  return "Binary: " + number + " byte" + (byteLength === 1 ? "" : "s");
}

function base64ToUint8Array(encoded) {
  var binary = window.atob(encoded || "");
  var bytes = new Uint8Array(binary.length);
  for (var i = 0; i < binary.length; i += 1) {
    bytes[i] = binary.charCodeAt(i);
  }
  return bytes;
}

function uint8ArrayToBase64(bytes) {
  var chunks = [];
  var chunkSize = 0x8000;
  for (var i = 0; i < bytes.length; i += chunkSize) {
    chunks.push(
      String.fromCharCode.apply(null, bytes.subarray(i, i + chunkSize)),
    );
  }
  return window.btoa(chunks.join(""));
}

function rowEditBinaryImageMimeType(bytes) {
  if (!bytes || !bytes.length) {
    return null;
  }
  if (
    bytes.length >= 8 &&
    bytes[0] === 0x89 &&
    bytes[1] === 0x50 &&
    bytes[2] === 0x4e &&
    bytes[3] === 0x47 &&
    bytes[4] === 0x0d &&
    bytes[5] === 0x0a &&
    bytes[6] === 0x1a &&
    bytes[7] === 0x0a
  ) {
    return "image/png";
  }
  if (
    bytes.length >= 3 &&
    bytes[0] === 0xff &&
    bytes[1] === 0xd8 &&
    bytes[2] === 0xff
  ) {
    return "image/jpeg";
  }
  if (
    bytes.length >= 6 &&
    bytes[0] === 0x47 &&
    bytes[1] === 0x49 &&
    bytes[2] === 0x46 &&
    bytes[3] === 0x38 &&
    (bytes[4] === 0x37 || bytes[4] === 0x39) &&
    bytes[5] === 0x61
  ) {
    return "image/gif";
  }
  if (
    bytes.length >= 12 &&
    bytes[0] === 0x52 &&
    bytes[1] === 0x49 &&
    bytes[2] === 0x46 &&
    bytes[3] === 0x46 &&
    bytes[8] === 0x57 &&
    bytes[9] === 0x45 &&
    bytes[10] === 0x42 &&
    bytes[11] === 0x50
  ) {
    return "image/webp";
  }
  if (
    bytes.length >= 12 &&
    bytes[4] === 0x66 &&
    bytes[5] === 0x74 &&
    bytes[6] === 0x79 &&
    bytes[7] === 0x70 &&
    bytes[8] === 0x61 &&
    bytes[9] === 0x76 &&
    bytes[10] === 0x69 &&
    (bytes[11] === 0x66 || bytes[11] === 0x73)
  ) {
    return "image/avif";
  }
  if (bytes.length >= 2 && bytes[0] === 0x42 && bytes[1] === 0x4d) {
    return "image/bmp";
  }
  return null;
}

function valueToEditText(value) {
  if (value === null || typeof value === "undefined") {
    return "";
  }
  if (isBase64JsonValue(value)) {
    return value.encoded;
  }
  if (typeof value === "object") {
    return JSON.stringify(value, null, 2);
  }
  return String(value);
}

function shouldUseTextarea(value, columnType) {
  if (columnType && columnType.type === "textarea") {
    return true;
  }
  if (isBase64JsonValue(value)) {
    return false;
  }
  if (value && typeof value === "object") {
    return true;
  }
  var text = valueToEditText(value);
  return text.length > 80 || /[\r\n]/.test(text);
}

function rowEditValueKind(value) {
  if (isBase64JsonValue(value)) {
    return "binary";
  }
  if (value === null || typeof value === "undefined") {
    return "null";
  }
  if (typeof value === "number" || typeof value === "bigint") {
    return "number";
  }
  if (typeof value === "boolean") {
    return "boolean";
  }
  return "string";
}

function rowEditControlElement(control, autocompleteUrl) {
  if (!autocompleteUrl || control.nodeName !== "INPUT") {
    return control;
  }
  var autocomplete = _E(
    "datasette-autocomplete",
    { attrs: { src: autocompleteUrl, "suggest-on-focus": "" } },
    control,
  );
  return autocomplete;
}

function revokeRowEditBinaryPreview(wrapper) {
  if (wrapper && wrapper._rowEditBinaryPreviewUrl) {
    URL.revokeObjectURL(wrapper._rowEditBinaryPreviewUrl);
    wrapper._rowEditBinaryPreviewUrl = null;
  }
}

function updateRowEditBinaryPreview(wrapper, encoded, byteLength) {
  var preview = wrapper.querySelector(".row-edit-binary-preview");
  if (!preview) {
    return;
  }
  revokeRowEditBinaryPreview(wrapper);
  preview.hidden = true;
  preview.textContent = "";
  if (
    !encoded ||
    byteLength >= ROW_EDIT_BINARY_IMAGE_PREVIEW_MAX_BYTES ||
    !window.atob ||
    !window.Blob ||
    !window.URL ||
    !URL.createObjectURL
  ) {
    return;
  }

  var bytes;
  try {
    bytes = base64ToUint8Array(encoded);
  } catch (_error) {
    return;
  }
  var mimeType = rowEditBinaryImageMimeType(bytes);
  if (!mimeType) {
    return;
  }

  var image = _E("img", { alt: "" });
  var objectUrl = URL.createObjectURL(new Blob([bytes], { type: mimeType }));
  wrapper._rowEditBinaryPreviewUrl = objectUrl;

  var showPreview = function () {
    if (wrapper._rowEditBinaryPreviewUrl === objectUrl) {
      preview.hidden = false;
    }
  };
  var hidePreview = function () {
    if (wrapper._rowEditBinaryPreviewUrl === objectUrl) {
      revokeRowEditBinaryPreview(wrapper);
      preview.hidden = true;
      preview.textContent = "";
    }
  };
  image.onload = showPreview;
  image.onerror = hidePreview;
  image.src = objectUrl;
  preview.appendChild(image);
}

function updateRowEditBinaryDisplay(wrapper, control, fileName) {
  var kind = rowEditControlValueKind(control);
  var size = wrapper.querySelector(".row-edit-binary-size");
  var name = wrapper.querySelector(".row-edit-binary-name");
  var clear = wrapper.querySelector(".row-edit-binary-clear");
  var byteLength =
    kind === "binary" ? binaryByteLengthFromBase64(control.value) : null;

  if (size) {
    size.textContent =
      kind === "binary"
        ? formatRowEditBinarySize(byteLength)
        : "No binary data";
  }
  if (name) {
    name.textContent = fileName || "";
    name.hidden = !fileName;
  }
  if (clear) {
    clear.hidden = control.dataset.notNull === "1" || kind !== "binary";
  }
  if (kind === "binary") {
    updateRowEditBinaryPreview(wrapper, control.value, byteLength);
  } else {
    updateRowEditBinaryPreview(wrapper, "", 0);
  }
}

function setRowEditBinaryControlValue(control, encoded, fileName) {
  control.value = encoded || "";
  control.dataset.currentValueKind = "binary";
  updateRowEditBinaryDisplay(control._rowEditBinaryWrapper, control, fileName);
  control.dispatchEvent(new Event("input", { bubbles: true }));
}

function clearRowEditBinaryControlValue(control) {
  control.value = "";
  control.dataset.currentValueKind = "null";
  updateRowEditBinaryDisplay(control._rowEditBinaryWrapper, control, "");
  control.dispatchEvent(new Event("input", { bubbles: true }));
}

function readRowEditBinaryFile(file) {
  return new Promise(function (resolve, reject) {
    var reader = new FileReader();
    reader.onload = function () {
      try {
        var bytes = new Uint8Array(reader.result || new ArrayBuffer(0));
        resolve({
          encoded: uint8ArrayToBase64(bytes),
          name: file && file.name ? file.name : "",
        });
      } catch (error) {
        reject(error);
      }
    };
    reader.onerror = function () {
      reject(reader.error || new Error("Could not read file"));
    };
    reader.readAsArrayBuffer(file);
  });
}

function rowEditBinaryValueFromText(text) {
  var encoder = new TextEncoder();
  var bytes = encoder.encode(text || "");
  return {
    encoded: uint8ArrayToBase64(bytes),
    name: "Pasted text",
  };
}

function handleRowEditBinaryFile(control, file) {
  if (!file) {
    return;
  }
  readRowEditBinaryFile(file)
    .then(function (value) {
      setRowEditBinaryControlValue(control, value.encoded, value.name);
    })
    .catch(function (error) {
      console.error("Could not read binary file", error);
    });
}

function createRowEditBinaryControlElement(control, value, options, labelId) {
  var wrapper = _E("div", {
    class: "row-edit-binary-control",
    dataset: { column: control.name },
    attrs: { role: "group", tabindex: "0", "aria-labelledby": labelId },
  });

  var preview = _E("div", { class: "row-edit-binary-preview", hidden: true });

  var status = _E("div", { class: "row-edit-binary-status" });
  var size = _E("span", { class: "row-edit-binary-size" });
  var name = _E("span", { class: "row-edit-binary-name", hidden: true });
  status.appendChild(size);
  status.appendChild(name);

  var actions = createRowEditBinaryActions(control, wrapper);

  var dropTarget = _E("div", {
    class: "row-edit-binary-drop-target",
    text: "Drop or paste file contents",
  });
  bindRowEditBinaryDropAndPaste(control, wrapper);

  control.type = "hidden";
  control._rowEditBinaryWrapper = wrapper;
  wrapper.appendChild(control);
  wrapper.appendChild(preview);
  wrapper.appendChild(status);
  wrapper.appendChild(actions);
  wrapper.appendChild(dropTarget);

  updateRowEditBinaryDisplay(wrapper, control, "");
  return wrapper;
}

// The "Attach file" and "Set NULL" buttons of a binary control
function createRowEditBinaryActions(control, wrapper) {
  var actions = _E("div", { class: "row-edit-binary-actions" });
  var fileLabel = _E("label", {
    class: "row-edit-binary-file-button",
    text: "Attach file",
  });
  var fileInput = _E("input", {
    type: "file",
    attrs: { "aria-label": "Attach file for " + control.name },
    on: {
      change: function () {
        if (fileInput.files && fileInput.files.length) {
          handleRowEditBinaryFile(control, fileInput.files[0]);
        }
      },
    },
  });
  fileLabel.appendChild(fileInput);
  actions.appendChild(fileLabel);

  var clearButton = _E("button", {
    type: "button",
    class: "row-edit-binary-clear",
    text: "Set NULL",
    on: {
      click: function () {
        clearRowEditBinaryControlValue(control);
        wrapper.focus();
      },
    },
  });
  actions.appendChild(clearButton);
  return actions;
}

// Dropping or pasting a file, or pasting text, onto a binary control
function bindRowEditBinaryDropAndPaste(control, wrapper) {
  ["dragenter", "dragover"].forEach(function (eventName) {
    wrapper.addEventListener(eventName, function (ev) {
      ev.preventDefault();
      wrapper.classList.add("row-edit-binary-dragover");
    });
  });
  ["dragleave", "drop"].forEach(function (eventName) {
    wrapper.addEventListener(eventName, function () {
      wrapper.classList.remove("row-edit-binary-dragover");
    });
  });
  wrapper.addEventListener("drop", function (ev) {
    ev.preventDefault();
    var file = ev.dataTransfer && ev.dataTransfer.files[0];
    handleRowEditBinaryFile(control, file);
  });
  wrapper.addEventListener("paste", function (ev) {
    var file = firstClipboardFile(ev.clipboardData);
    if (file) {
      ev.preventDefault();
      handleRowEditBinaryFile(control, file);
      return;
    }
    var text = ev.clipboardData && ev.clipboardData.getData("text");
    if (text) {
      ev.preventDefault();
      var pasted = rowEditBinaryValueFromText(text);
      setRowEditBinaryControlValue(control, pasted.encoded, pasted.name);
    }
  });
}

function columnTypeForContext(columnType) {
  if (!columnType) {
    return null;
  }
  return {
    type: columnType.type,
    config: columnType.config || {},
  };
}

function defaultExpressionForContext(expression) {
  if (expression === null || typeof expression === "undefined") {
    return null;
  }
  return expression;
}

function columnFormControlContext(column, isPk, columnType, options) {
  // options.context is the dialog's context, see rowDialogContextFromPage()
  var identity = (
    options.context || rowDialogContextFromPage(null, options.manager)
  ).tableIdentity();
  var defaultExpression = defaultExpressionForContext(
    options.defaultExpression,
  );
  return {
    mode: options.mode || "edit",
    database: identity.database,
    table: identity.table,
    tableUrl: identity.tableUrl,
    column: column,
    columnType: columnTypeForContext(columnType),
    sqliteType: options.sqliteType || null,
    notNull: !!options.notnull,
    isPk: !!isPk,
    defaultExpression: defaultExpression,
    form: options.form || null,
    dialog: options.dialog || null,
  };
}

function makeColumnField(manager, context) {
  if (!manager || !manager.makeColumnField) {
    return null;
  }
  return manager.makeColumnField(context);
}

function createColumnFieldApi(options) {
  var control = options.control;
  var context = options.context;
  var field = {
    context: context,
    id: options.id,
    labelId: options.labelId,
    descriptionId: options.descriptionId,
    root: null,
    form: options.form || null,
    dialog: options.dialog || null,
    input: control,
    control: control,
    meta: options.meta || null,
    validationMessageElement: null,
    getValue: function () {
      return valueFromRowEditControl(control);
    },
    setValue: function (value) {
      setColumnFieldValue(field, control, value);
    },
    getInitialValue: function () {
      return initialValueFromRowEditControl(control);
    },
    hasChanged: function () {
      return rowEditControlHasChanged(control);
    },
    clearValue: function () {
      field.setValue(null);
    },
    isUsingSqliteDefault: function () {
      return control.dataset.useSqliteDefault === "1";
    },
    useSqliteDefault: function () {
      useColumnFieldSqliteDefault(field, control, context);
    },
    stopUsingSqliteDefault: function () {
      stopColumnFieldSqliteDefault(field, control);
    },
    syncSqliteDefaultUi: function () {},
    markClean: function () {
      markRowEditControlClean(control);
    },
    setValidity: function (message) {
      setColumnFieldValidity(field, control, message);
    },
    clearValidity: function () {
      field.setValidity("");
    },
  };
  field.markClean();
  return field;
}

// field.setValue() of the column field API
function setColumnFieldValue(field, control, value) {
  if (
    value !== null &&
    typeof value !== "undefined" &&
    typeof value === "object"
  ) {
    throw new TypeError(
      "field.setValue() accepts strings, numbers, booleans or null; serialize objects before setting the field value",
    );
  }
  field.stopUsingSqliteDefault();
  control.value = valueToEditText(value);
  control.dataset.currentValueKind = rowEditValueKind(value);
}

// field.useSqliteDefault() of the column field API
function useColumnFieldSqliteDefault(field, control, context) {
  if (
    context.defaultExpression === null ||
    typeof context.defaultExpression === "undefined"
  ) {
    return;
  }
  control.dataset.useSqliteDefault = "1";
  control.disabled = true;
  control.value = "";
  control.dataset.currentValueKind = "null";
  field.syncSqliteDefaultUi();
}

// field.stopUsingSqliteDefault() of the column field API
function stopColumnFieldSqliteDefault(field, control) {
  if (control.dataset.useSqliteDefault !== "1") {
    return;
  }
  control.dataset.useSqliteDefault = "0";
  control.disabled = false;
  field.syncSqliteDefaultUi();
}

// field.setValidity() of the column field API
function setColumnFieldValidity(field, control, message) {
  message = message || "";
  control.setCustomValidity(message);
  if (message) {
    control.setAttribute("aria-invalid", "true");
  } else {
    control.removeAttribute("aria-invalid");
  }
  var validationMessage = ensureColumnFieldValidationMessage(field);
  if (validationMessage) {
    validationMessage.textContent = message;
    validationMessage.hidden = !message;
  }
}

function ensureColumnFieldValidationMessage(field) {
  if (field.validationMessageElement) {
    return field.validationMessageElement;
  }
  if (!field.meta) {
    return null;
  }
  var validationMessage = _E("span", {
    id: field.id + "-validation-error",
    class: "row-edit-field-validation-error",
    hidden: true,
    attrs: { role: "alert" },
  });
  field.meta.appendChild(validationMessage);
  field.validationMessageElement = validationMessage;
  return validationMessage;
}

function renderColumnField(pluginControl, fieldApi) {
  if (!pluginControl || !pluginControl.render) {
    return null;
  }
  var pluginWrap = _E("div", {
    class: "row-edit-plugin-control",
    dataset: {
      pluginName: pluginControl.pluginName || "",
      column: fieldApi.context.column,
    },
  });
  if (fieldApi.context.columnType && fieldApi.context.columnType.type) {
    pluginWrap.dataset.columnType = fieldApi.context.columnType.type;
  }
  fieldApi.root = pluginWrap;
  try {
    var rendered = pluginControl.render(fieldApi);
    if (rendered && rendered.nodeType) {
      pluginWrap.appendChild(rendered);
    }
  } catch (error) {
    console.error("Error rendering column form control", error);
    return null;
  }
  pluginWrap._datasetteColumnField = pluginControl;
  pluginWrap._datasetteColumnFormField = fieldApi;
  return pluginWrap;
}

function focusRowEditPluginControl(field) {
  var pluginWrap = field.querySelector(".row-edit-plugin-control");
  if (!pluginWrap) {
    return false;
  }
  var pluginControl = pluginWrap._datasetteColumnField;
  var fieldApi = pluginWrap._datasetteColumnFormField;
  if (pluginControl && pluginControl.focus) {
    try {
      pluginControl.focus(fieldApi);
      return true;
    } catch (error) {
      console.error("Error focusing column form control", error);
    }
  }
  return false;
}

function focusFirstRowEditControl(state, options) {
  options = options || {};
  var fields = state.fields.querySelectorAll(".row-edit-field");
  for (var i = 0; i < fields.length; i += 1) {
    var field = fields[i];
    var control = field.querySelector(".row-edit-input");
    if (!control) {
      continue;
    }
    if (options.skipReadonly && (control.readOnly || control.disabled)) {
      continue;
    }
    if (focusRowEditPluginControl(field)) {
      return true;
    }
    var binaryControl = field.querySelector(".row-edit-binary-control");
    if (binaryControl) {
      binaryControl.focus();
      return true;
    }
    control.focus();
    return true;
  }
  return false;
}

function destroyRowEditFields(state) {
  if (!state || !state.fields) {
    return;
  }
  state.fields
    .querySelectorAll(".row-edit-plugin-control")
    .forEach(function (pluginWrap) {
      var pluginControl = pluginWrap._datasetteColumnField;
      var fieldApi = pluginWrap._datasetteColumnFormField;
      if (pluginControl && pluginControl.destroy) {
        try {
          pluginControl.destroy(fieldApi);
        } catch (error) {
          console.error("Error destroying column form control", error);
        }
      }
    });
  state.fields
    .querySelectorAll(".row-edit-binary-control")
    .forEach(function (binaryControl) {
      revokeRowEditBinaryPreview(binaryControl);
    });
  state.fields.innerHTML = "";
  state.m2mEditors = [];
}

function createRowEditField(column, value, isPk, columnType, index, options) {
  options = options || {};
  var field = _E("div", { class: "row-edit-field" });
  var defaultExpression = defaultExpressionForContext(
    options.defaultExpression,
  );
  var hasDefaultExpression = defaultExpression !== null;
  var useSqliteDefault = hasDefaultExpression && options.useSqliteDefault;

  var fieldId = "row-edit-field-" + index;
  var metaId = "row-edit-field-meta-" + index;
  var labelId = "row-edit-field-label-" + index;
  var label = _E("label", {
    class: "row-edit-label",
    id: labelId,
    attrs: { for: fieldId },
    text: column,
  });

  var controlWrap = _E("div", { class: "row-edit-control-wrap" });

  var context = columnFormControlContext(column, isPk, columnType, options);
  var isBinaryField =
    options.prefilled && value !== null
      ? isBase64JsonValue(value)
      : shouldUseBinaryControl(value, options);
  var pluginControl = isBinaryField
    ? null
    : makeColumnField(options.manager, context);
  var control = createRowEditFieldControl(column, value, isPk, columnType, {
    fieldId: fieldId,
    metaId: metaId,
    isBinaryField: isBinaryField,
    pluginControl: pluginControl,
    hasDefaultExpression: hasDefaultExpression,
    useSqliteDefault: useSqliteDefault,
    options: options,
  });
  var meta = createRowEditFieldMeta(value, control, isPk, columnType, {
    metaId: metaId,
    defaultExpression: defaultExpression,
    hasDefaultExpression: hasDefaultExpression,
    useSqliteDefault: useSqliteDefault,
    options: options,
  });
  var fieldApi = createColumnFieldApi({
    id: fieldId,
    labelId: labelId,
    descriptionId: metaId,
    control: control,
    meta: meta,
    input: control,
    form: options.form || null,
    dialog: options.dialog || null,
    context: context,
  });
  field._datasetteColumnFormField = fieldApi;
  var pluginControlElement = renderColumnField(pluginControl, fieldApi);
  var controlElement =
    (isBinaryField &&
      createRowEditBinaryControlElement(control, value, options, labelId)) ||
    pluginControlElement ||
    rowEditControlElement(control, options.autocompleteUrl);
  if (options.autocompleteUrl && !pluginControlElement && !isBinaryField) {
    bindRowEditForeignKeyMetaLink(control, controlElement, meta, options);
  }

  if (hasDefaultExpression) {
    appendRowEditDefaultControls(controlWrap, controlElement, {
      column: column,
      control: control,
      defaultExpression: defaultExpression,
      fieldApi: fieldApi,
      metaId: metaId,
    });
  } else {
    controlWrap.appendChild(controlElement);
  }
  if (options.initialLabel) {
    var initialLabel = _E("span", {
      class: "row-edit-fk-initial-label",
      text: options.initialLabel,
    });
    if (meta.dataset.baseMeta) {
      initialLabel.prepend(document.createTextNode(" · "));
    }
    meta.appendChild(initialLabel);
    meta.hidden = false;
    control.addEventListener(
      "input",
      function () {
        initialLabel.remove();
        updateRowEditFieldMetaHidden(meta);
      },
      { once: true },
    );
  }
  if (meta.textContent || options.autocompleteUrl) {
    controlWrap.appendChild(meta);
  }
  field.appendChild(label);
  field.appendChild(controlWrap);
  return field;
}

// The row-edit-input element that holds a column's value, with its initial
// value and state in its dataset
function createRowEditFieldControl(column, value, isPk, columnType, parts) {
  var options = parts.options;
  var fieldId = parts.fieldId;
  var metaId = parts.metaId;
  var isBinaryField = parts.isBinaryField;
  var pluginControl = parts.pluginControl;
  var hasDefaultExpression = parts.hasDefaultExpression;
  var useSqliteDefault = parts.useSqliteDefault;
  var useTextarea =
    !isBinaryField &&
    ((pluginControl && pluginControl.useTextarea === true) ||
      shouldUseTextarea(value, columnType));
  var control = useTextarea ? _E("textarea") : _E("input");
  var initialValue = isBinaryField
    ? binaryEncodedValue(value)
    : (options.initialNumberLiteral ?? valueToEditText(value));
  var initialValueKind = options.valueKind || rowEditValueKind(value);
  if (isBinaryField) {
    initialValueKind = isBase64JsonValue(value) ? "binary" : "null";
  }
  control.className = "row-edit-input";
  control.id = fieldId;
  control.name = column;
  control.value = initialValue;
  setRowEditNumberLiteral(control, options.initialNumberLiteral);
  if (options.prefilled) {
    control.dataset.prefilled = "1";
  }
  control.setAttribute("aria-describedby", metaId);
  control.dataset.initialValue = initialValue;
  control.dataset.initialValueKind = initialValueKind;
  control.dataset.primaryKey = isPk ? "1" : "0";
  control.dataset.currentValueKind = control.dataset.initialValueKind;
  if (isBinaryField) {
    control.dataset.binaryField = "1";
    control.dataset.notNull = options.notnull ? "1" : "0";
  }
  if (hasDefaultExpression) {
    control.dataset.useSqliteDefault = useSqliteDefault ? "1" : "0";
  }
  if (useSqliteDefault) {
    control.disabled = true;
  }
  if (
    options.omitIfBlank ||
    (isBinaryField && options.mode === "insert" && !options.prefilled)
  ) {
    control.dataset.omitIfBlank = "1";
  }

  if (isBinaryField) {
    control.type = "hidden";
  } else if (control.nodeName === "TEXTAREA") {
    control.rows = Math.min(8, Math.max(3, control.value.split("\n").length));
  } else {
    control.type = "text";
  }

  if (isPk && options.primaryKeyReadonly !== false) {
    control.readOnly = true;
  }
  return control;
}

// The row-edit-field-meta element below a column's control: primary key,
// required, default, current NULL value, custom type, and for a foreign key
// a link to the referenced row. Also sets the control's NULL placeholder.
function createRowEditFieldMeta(value, control, isPk, columnType, parts) {
  var options = parts.options;
  var metaId = parts.metaId;
  var defaultExpression = parts.defaultExpression;
  var hasDefaultExpression = parts.hasDefaultExpression;
  var useSqliteDefault = parts.useSqliteDefault;
  var meta = _E("span", { id: metaId, class: "row-edit-field-meta" });
  if (options.autocompleteUrl) {
    meta.classList.add("row-edit-field-meta-autocomplete");
    meta.dataset.reserveSpace = "1";
  }
  var metaParts = [];
  if (isPk) {
    metaParts.push("Primary key");
  }
  if (options.notnull) {
    metaParts.push("Required");
  }
  if (hasDefaultExpression && !useSqliteDefault) {
    metaParts.push("SQLite default: " + defaultExpression);
  }
  if (value === null) {
    metaParts.push("Current value: NULL");
    control.placeholder = "NULL";
  }
  if (columnType && columnType.type) {
    metaParts.push("Custom type: " + columnType.type);
  }
  meta.dataset.baseMeta = metaParts.join(" · ");
  var baseMeta = _E("span", {
    class: "row-edit-base-meta",
    text: meta.dataset.baseMeta,
  });
  meta.appendChild(baseMeta);
  if (options.autocompleteUrl) {
    var foreignKeyLinkWrap = _E("span", {
      class: "row-edit-fk-link-wrap",
      hidden: true,
    });
    var foreignKeySeparator = _E("span", {
      class: "row-edit-fk-separator",
      text: meta.dataset.baseMeta ? " · " : "",
      hidden: !meta.dataset.baseMeta,
    });
    foreignKeyLinkWrap.appendChild(foreignKeySeparator);
    var foreignKeyPk = _E("span", { class: "row-edit-fk-pk" });
    foreignKeyLinkWrap.appendChild(foreignKeyPk);
    foreignKeyLinkWrap.appendChild(document.createTextNode(" "));
    var foreignKeyLink = _E("a", {
      class: "row-edit-fk-link",
      target: "_blank",
      rel: "noopener noreferrer",
    });
    foreignKeyLinkWrap.appendChild(foreignKeyLink);
    meta.appendChild(foreignKeyLinkWrap);
    updateRowEditFieldMetaHidden(meta);
  }
  return meta;
}

// Keep the foreign key link in a column's meta in step with its value
function bindRowEditForeignKeyMetaLink(control, controlElement, meta, options) {
  var prepareResults;
  if (options.prefilled && options.mode === "insert") {
    prepareResults = exactForeignKeyAutocompleteResults;
    controlElement.prepareResults = prepareResults;
  }
  var linkRequestId = 0;
  function resolveLink() {
    var requestId = ++linkRequestId;
    resolveForeignKeyMetaLink(
      control,
      options.autocompleteUrl,
      meta,
      prepareResults,
      function () {
        return requestId === linkRequestId;
      },
    );
  }
  control.addEventListener("input", function () {
    linkRequestId += 1;
    setRowEditNumberLiteral(control);
    setForeignKeyMetaLink(meta, options.autocompleteUrl, null);
  });
  control.addEventListener("change", resolveLink);
  controlElement.addEventListener(
    "datasette-autocomplete-select",
    function (ev) {
      linkRequestId += 1;
      var row = ev.detail && ev.detail.row;
      if (prepareResults && row) {
        var pk = autocompleteRowPk(row);
        control.value = row._exactIntegerKey ?? valueToEditText(pk);
        control.dataset.currentValueKind = rowEditValueKind(pk);
        setRowEditNumberLiteral(
          control,
          typeof pk === "number"
            ? foreignKeyAutocompleteNumberLiteral(row, pk)
            : undefined,
        );
      }
      setForeignKeyMetaLink(meta, options.autocompleteUrl, row);
    },
  );
  if (!options.initialLabel) {
    resolveLink();
  }
}

// The "default <expression>" block with its "Set value" button, shown while
// the field uses the SQLite default, and the control with its "Use default"
// button, shown otherwise
function appendRowEditDefaultControls(controlWrap, controlElement, parts) {
  var column = parts.column;
  var control = parts.control;
  var defaultExpression = parts.defaultExpression;
  var fieldApi = parts.fieldApi;
  var metaId = parts.metaId;
  var defaultBlock = _E("div", {
    class: "row-edit-default",
    attrs: { "aria-describedby": metaId },
  });

  var defaultText = _E(
    "span",
    { class: "row-edit-default-text" },
    document.createTextNode("default "),
  );
  var defaultCode = _E("code", {
    class: "row-edit-default-code",
    text: defaultExpression,
  });
  defaultText.appendChild(defaultCode);

  var setValueButton = _E("button", {
    type: "button",
    class: "row-edit-default-button row-edit-default-set-value",
    text: "Set value",
    attrs: { "aria-label": "Set value for " + column },
  });

  var customWrap = _E("div", {
    class: "row-edit-custom-value",
    hidden: true,
  });

  var useSqliteDefaultButton = _E("button", {
    type: "button",
    class: "row-edit-default-button",
    text: "Use default",
    attrs: { "aria-label": "Use SQLite default for " + column },
  });

  setValueButton.addEventListener("click", function () {
    fieldApi.stopUsingSqliteDefault();
    control.focus();
  });

  useSqliteDefaultButton.addEventListener("click", function () {
    fieldApi.useSqliteDefault();
    setValueButton.focus();
  });

  defaultBlock.appendChild(defaultText);
  defaultBlock.appendChild(setValueButton);
  customWrap.appendChild(controlElement);
  customWrap.appendChild(useSqliteDefaultButton);
  controlWrap.appendChild(defaultBlock);
  controlWrap.appendChild(customWrap);
  fieldApi.syncSqliteDefaultUi = function () {
    var usingDefault = fieldApi.isUsingSqliteDefault();
    defaultBlock.hidden = !usingDefault;
    customWrap.hidden = usingDefault;
  };
  fieldApi.syncSqliteDefaultUi();
}

function clearRowEditDialogError(state) {
  state.error.hidden = true;
  state.error.textContent = "";
}

function showRowEditDialogError(state, message, options) {
  state.error.hidden = false;
  state.error.textContent = message;
  if (!options || options.focus !== false) {
    state.error.focus();
  }
}

function rowEditIsMultipleInsert(state) {
  return state.mode === "insert" && state.insertMode === "multiple";
}

function syncRowEditInsertModeUi(state) {
  var isInsert = state.mode === "insert";
  var isMultiple = rowEditIsMultipleInsert(state);
  state.fields.hidden = isMultiple;
  state.bulkInsertPanel.hidden = !isMultiple;
  state.bulkInsertEditor.hidden = !isMultiple || state.bulkInsertPreviewReady;
  state.bulkInsertPreview.hidden = !isMultiple || !state.bulkInsertPreviewReady;
  state.bulkInsertLink.hidden =
    !isInsert || isMultiple || state.insertOptions.allowMultiple === false;
  state.singleInsertLink.hidden = !isInsert || !isMultiple;
}

function updateRowEditDialogButtons(state) {
  state.saveButton.disabled =
    state.isLoading ||
    state.isSaving ||
    !state.hasLoaded ||
    state.bulkInsertInserted ||
    (rowEditIsMultipleInsert(state) &&
      !state.bulkInsertPreviewReady &&
      !!state.bulkInsertLiveValidationError);
  state.saveAndAddAnotherButton.hidden =
    state.mode !== "insert" ||
    rowEditIsMultipleInsert(state) ||
    !state.context?.rowInsertedAddAnother ||
    !!state.insertOptions.onSaved;
  state.saveAndAddAnotherButton.disabled =
    state.saveAndAddAnotherButton.hidden || state.saveButton.disabled;
  state.saveAndAddAnotherButton.textContent =
    state.isSaving && state.isSavingAddAnother
      ? "Inserting..."
      : "Insert and add another";
  var running = state.bulkInsertRunning;
  // A running import can be stopped, unless it is waiting for an answer
  // to a question, which has its own button for that
  state.cancelButton.disabled = running
    ? running.stopping || running.asking
    : state.isSaving;
  syncRowEditInsertModeUi(state);
  state.cancelButton.textContent = running
    ? running.stopping
      ? "Stopping..."
      : "Stop import"
    : rowEditIsMultipleInsert(state) &&
        state.bulkInsertPreviewReady &&
        !state.bulkInsertInserted
      ? "Back"
      : state.bulkInsertInserted && !state.insertOptions.onSaved
        ? "Close and view table"
        : state.bulkInsertInserted || state.insertedAnother
          ? "Close"
          : "Cancel";
  var saveLabel = rowEditIsMultipleInsert(state)
    ? state.bulkInsertInserted
      ? "Inserted"
      : state.bulkInsertPreviewReady
        ? bulkInsertSaveLabel(state)
        : "Preview rows"
    : state.mode === "insert"
      ? "Insert row"
      : "Save";
  state.saveButton.textContent =
    state.isSaving && !state.isSavingAddAnother
      ? rowEditIsMultipleInsert(state)
        ? bulkInsertConflictMode(state) === "upsert"
          ? "Updating..."
          : "Inserting..."
        : "Saving..."
      : saveLabel;
  state.form.setAttribute(
    "aria-busy",
    state.isLoading || state.isSaving ? "true" : "false",
  );
}

function setRowEditDialogLoading(state, isLoading) {
  state.isLoading = isLoading;
  state.loading.hidden = !isLoading;
  updateRowEditDialogButtons(state);
}

function setRowEditDialogSaving(state, isSaving) {
  state.isSaving = isSaving;
  state.modal.busy = isSaving;
  // Changes made while the request is on its way would not be in it, and
  // would be lost when the fields are reset after it succeeds
  (state.m2mEditors || []).forEach(function (item) {
    m2mEditorSetBusy(item.editor, isSaving);
  });
  updateRowEditDialogButtons(state);
}

function setRowEditNumberLiteral(control, literal) {
  if (literal === undefined) {
    delete control.dataset.numberLiteral;
    delete control.dataset.numberLiteralValue;
  } else {
    control.dataset.numberLiteral = literal;
    control.dataset.numberLiteralValue = control.value;
  }
}

function valueFromRowEditControl(control) {
  var value = control.value;
  var kind = rowEditControlValueKind(control);
  if (kind === "binary") {
    return rowEditBinaryValue(value);
  }
  var trimmed = value.trim();
  if (
    control.dataset.prefilled === "1" &&
    kind === "number" &&
    /^[+-]?\d+$/.test(trimmed) &&
    !Number.isSafeInteger(Number(trimmed))
  ) {
    // A prefilled foreign key can be edited from a small number to another
    // SQLite integer that cannot be represented by a JavaScript Number.
    var integer = BigInt(trimmed);
    if (integer >= -9223372036854775808n && integer <= 9223372036854775807n) {
      return integer;
    }
  }
  return valueFromRowEditText(control.name, value, kind);
}

function valueFromRowEditText(name, value, initialValueKind) {
  var trimmed = value.trim();

  if (initialValueKind === "binary") {
    return rowEditBinaryValue(value);
  }
  if (initialValueKind === "null" && value === "") {
    return null;
  }
  if (initialValueKind === "number") {
    if (trimmed === "") {
      return null;
    }
    var numberValue = Number(trimmed);
    if (Number.isNaN(numberValue)) {
      throw new Error(name + " must be a number");
    }
    return numberValue;
  }
  if (initialValueKind === "boolean") {
    if (/^(true|1|yes)$/i.test(trimmed)) {
      return true;
    }
    if (/^(false|0|no)$/i.test(trimmed)) {
      return false;
    }
    throw new Error(name + " must be true or false");
  }
  return value;
}

function initialValueFromRowEditControl(control) {
  return valueFromRowEditText(
    control.name,
    control.dataset.initialValue || "",
    control.dataset.initialValueKind || "string",
  );
}

function rowEditControlValueKind(control) {
  return (
    control.dataset.currentValueKind ||
    control.dataset.initialValueKind ||
    "string"
  );
}

function rowEditControlCleanValue(control) {
  if (Object.prototype.hasOwnProperty.call(control.dataset, "cleanValue")) {
    return control.dataset.cleanValue;
  }
  return control.dataset.initialValue || "";
}

function rowEditControlCleanValueKind(control) {
  return (
    control.dataset.cleanValueKind ||
    control.dataset.initialValueKind ||
    "string"
  );
}

function rowEditControlCleanUsesSqliteDefault(control) {
  if (
    Object.prototype.hasOwnProperty.call(
      control.dataset,
      "cleanUseSqliteDefault",
    )
  ) {
    return control.dataset.cleanUseSqliteDefault === "1";
  }
  return false;
}

function markRowEditControlClean(control) {
  control.dataset.cleanValue = control.value;
  control.dataset.cleanValueKind = rowEditControlValueKind(control);
  control.dataset.cleanUseSqliteDefault =
    control.dataset.useSqliteDefault === "1" ? "1" : "0";
}

function cleanValueFromRowEditControl(control) {
  return valueFromRowEditText(
    control.name,
    rowEditControlCleanValue(control),
    rowEditControlCleanValueKind(control),
  );
}

function rowEditValuesMatch(left, right) {
  if (left === right) {
    return true;
  }
  if (left && right && typeof left === "object" && typeof right === "object") {
    return JSON.stringify(left) === JSON.stringify(right);
  }
  return false;
}

function rowEditControlHasChanged(control) {
  var usingSqliteDefault = control.dataset.useSqliteDefault === "1";
  var cleanUsesSqliteDefault = rowEditControlCleanUsesSqliteDefault(control);
  if (usingSqliteDefault || cleanUsesSqliteDefault) {
    return usingSqliteDefault !== cleanUsesSqliteDefault;
  }
  if (
    control.value === rowEditControlCleanValue(control) &&
    rowEditControlValueKind(control) === rowEditControlCleanValueKind(control)
  ) {
    return false;
  }
  try {
    return !rowEditValuesMatch(
      valueFromRowEditControl(control),
      cleanValueFromRowEditControl(control),
    );
  } catch (_error) {
    return true;
  }
}

function collectRowFormValues(state) {
  var values = Object.create(null);
  state.fields.querySelectorAll(".row-edit-input").forEach(function (control) {
    // Fields for a many-to-many link's extra columns are saved with the link
    if (control.closest(".m2m-editor")) {
      return;
    }
    if (
      state.mode === "edit" &&
      (control.readOnly || control.dataset.primaryKey === "1")
    ) {
      return;
    }
    if (control.dataset.useSqliteDefault === "1") {
      return;
    }
    if (
      control.dataset.omitIfBlank === "1" &&
      control.value === "" &&
      rowEditControlValueKind(control) !== "binary"
    ) {
      return;
    }
    if (
      state.mode === "edit" &&
      control.value === (control.dataset.initialValue || "") &&
      (control.dataset.currentValueKind ||
        control.dataset.initialValueKind ||
        "string") === (control.dataset.initialValueKind || "string")
    ) {
      return;
    }
    var value =
      state.mode === "insert" &&
      rowEditControlValueKind(control) === "number" &&
      control.value === control.dataset.numberLiteralValue
        ? new RowInsertNumberLiteral(control.dataset.numberLiteral)
        : valueFromRowEditControl(control);
    if (state.mode === "edit") {
      try {
        if (
          rowEditValuesMatch(value, initialValueFromRowEditControl(control))
        ) {
          return;
        }
      } catch (_error) {
        // If the original value cannot be parsed using the field's current
        // type, treat the field as changed and submit the corrected value.
      }
    }
    values[control.name] = value;
  });
  return values;
}

function rowEditDialogHasChanges(state) {
  if (!state || !state.hasLoaded || state.isLoading) {
    return false;
  }
  if (state.bulkInsertInserted) {
    return false;
  }
  if (state.mode === "insert" && bulkInsertHasInput(state)) {
    return true;
  }
  var fields = state.fields.querySelectorAll(".row-edit-field");
  for (var i = 0; i < fields.length; i += 1) {
    var fieldApi = fields[i]._datasetteColumnFormField;
    if (fieldApi && fieldApi.hasChanged && fieldApi.hasChanged()) {
      return true;
    }
  }
  return false;
}

function confirmDiscardRowEditChanges(state) {
  if (!rowEditDialogHasChanges(state)) {
    return true;
  }
  var message =
    state.mode === "insert"
      ? "Discard this new row?"
      : "Discard unsaved changes to this row?";
  return confirmDiscardInDialog(message);
}

function setRowInsertDialogTitle(state) {
  var insertData = state.context.insertData() || {};
  var title = rowEditIsMultipleInsert(state)
    ? "Insert multiple rows"
    : "Insert row";
  setRowDialogTitle(
    state.title,
    insertData.tableName ? title + " into " + insertData.tableName : title,
  );
}

function showMultipleRowInsert(state) {
  if (
    !state ||
    state.mode !== "insert" ||
    state.isSaving ||
    state.insertOptions.allowMultiple === false
  ) {
    return;
  }
  state.insertMode = "multiple";
  if (!importToolsLoaded()) {
    // Fetched now, to be ready by the time there are rows to preview.
    // The input is checked again once it has arrived.
    loadImportTools().then(
      function () {
        if (rowEditIsMultipleInsert(state) && !state.bulkInsertPreviewReady) {
          syncBulkInsertFileUi(state);
          syncBulkInsertConflictUi(state);
          syncBulkInsertTextareaValidation(state);
          updateRowEditDialogButtons(state);
        }
      },
      function () {},
    );
  }
  if (state.bulkInsertPreviewReady || state.bulkInsertInserted) {
    resetBulkInsertPreview(state);
  }
  clearRowEditDialogError(state);
  setRowInsertDialogTitle(state);
  syncBulkInsertConflictUi(state);
  syncBulkInsertTextareaValidation(state);
  updateRowEditDialogButtons(state);
  if (state.bulkInsertFile) {
    state.bulkInsertFileRemoveButton.focus();
  } else {
    state.bulkInsertTextarea.focus();
  }
}

function showSingleRowInsert(state) {
  if (!state || state.mode !== "insert" || state.isSaving) {
    return;
  }
  state.insertMode = "single";
  clearRowEditDialogError(state);
  setRowInsertDialogTitle(state);
  updateRowEditDialogButtons(state);
  if (!focusFirstRowEditControl(state, { skipReadonly: true })) {
    state.saveButton.focus();
  }
}

function bulkInsertConflictMode(state) {
  if (!state || !state.bulkInsertHasPrimaryKeyColumns) {
    return "insert";
  }
  return state.bulkInsertConflictMode || "ignore";
}

function syncBulkInsertConflictUi(state) {
  if (!state || !state.bulkInsertConflictField) {
    return;
  }
  var insertData = state.context.insertData() || {};
  var primaryKeys = insertData.primaryKeys || [];
  var hasPrimaryKeys = primaryKeys.length > 0;
  var hasPrimaryKeyColumns =
    hasPrimaryKeys &&
    bulkInsertInputIncludesPrimaryKeyColumns(state, primaryKeys);
  state.bulkInsertHasPrimaryKeyColumns = hasPrimaryKeyColumns;
  var canUpsert = hasPrimaryKeyColumns && !!state.currentUpsertUrl;
  var upsertOption = state.bulkInsertConflictSelect.querySelector(
    'option[value="upsert"]',
  );
  if (upsertOption) {
    upsertOption.disabled = !canUpsert;
    upsertOption.hidden = !canUpsert;
  }
  if (
    !hasPrimaryKeyColumns ||
    (!canUpsert && bulkInsertConflictMode(state) === "upsert")
  ) {
    state.bulkInsertConflictMode = hasPrimaryKeys ? "ignore" : "insert";
    state.bulkInsertConflictSelect.value = state.bulkInsertConflictMode;
  }
  state.bulkInsertConflictField.hidden = !hasPrimaryKeyColumns;
  state.bulkInsertConflictSelect.value = bulkInsertConflictMode(state);
  var helpText = "";
  if (bulkInsertConflictMode(state) === "upsert") {
    helpText =
      "Rows with existing primary keys will be updated; new primary keys will be inserted.";
  } else if (bulkInsertConflictMode(state) === "ignore") {
    helpText = "Rows with existing primary keys will be skipped.";
  } else {
    helpText = "Rows with existing primary keys will stop the import.";
  }
  state.bulkInsertConflictHelp.textContent = helpText;
}

function bulkInsertSaveLabel(state) {
  if (!state.bulkInsertPreviewReady) {
    return "Preview rows";
  }
  if (bulkInsertConflictMode(state) === "upsert") {
    return "Update or insert rows";
  }
  return "Insert these rows";
}

// The rows to insert come from the text in the textarea, or from the file
// that was opened if it was too large to put there
function bulkInsertHasInput(state) {
  return !!(
    state.bulkInsertFile ||
    (state.bulkInsertTextarea && state.bulkInsertTextarea.value.trim())
  );
}

function bulkInsertBlob(state) {
  return state.bulkInsertFile || new Blob([state.bulkInsertTextarea.value]);
}

// Shows the file that rows will be inserted from, in place of the textarea
function syncBulkInsertFileUi(state) {
  var file = state.bulkInsertFile;
  state.bulkInsertTextarea.hidden = !!file;
  state.bulkInsertFileInfo.hidden = !file;
  state.bulkInsertFileName.textContent =
    file && importToolsLoaded()
      ? file.name + " (" + importBytesText(file.size) + ")"
      : file
        ? file.name
        : "";
}

function clearBulkInsertFile(state) {
  state.bulkInsertFile = null;
  state.bulkInsertFileSample = null;
  state.bulkInsertFileText = null;
  state.bulkInsertPlanCache = null;
  syncBulkInsertFileUi(state);
}

// A small file is put in the textarea, where it can be edited. A larger
// one is kept as a file: only the start of it is read here, for the
// preview, unless it is JSON, which has to be read whole.
async function loadBulkInsertTextFile(state, file) {
  if (!file) {
    return;
  }
  try {
    await loadImportTools();
  } catch (_error) {
    showRowEditDialogError(state, IMPORT_TOOLS_LOAD_ERROR);
    return;
  }
  try {
    if (file.size <= IMPORT_TEXTAREA_MAX_BYTES) {
      var text = await readTextFile(file);
      clearBulkInsertFile(state);
      state.bulkInsertTextarea.value = text;
      state.bulkInsertTextarea.dispatchEvent(
        new Event("input", { bubbles: true }),
      );
      state.bulkInsertTextarea.focus();
      return;
    }
    var sample = await readImportSample(file);
    var fileText = null;
    if (importTextLooksLikeJson(sample.text)) {
      if (file.size > IMPORT_JSON_MAX_BYTES) {
        showRowEditDialogError(
          state,
          "JSON files larger than " +
            importBytesText(IMPORT_JSON_MAX_BYTES) +
            " cannot be imported. CSV and TSV files can be any size.",
        );
        return;
      }
      fileText = await readTextFile(file);
    }
    state.bulkInsertTextarea.value = "";
    state.bulkInsertFile = file;
    state.bulkInsertFileSample = sample;
    state.bulkInsertFileText = fileText;
    state.bulkInsertPlanCache = null;
    syncBulkInsertFileUi(state);
    resetBulkInsertPreview(state);
    syncBulkInsertTextareaValidation(state);
    updateRowEditDialogButtons(state);
    state.bulkInsertFileRemoveButton.focus();
  } catch (_error) {
    showRowEditDialogError(state, "Could not read that text file.");
  }
}

function bulkInsertTemplateText(state) {
  return (state.bulkInsertTemplateColumns || []).join("\t");
}

async function copyTextToClipboard(text) {
  if (navigator.clipboard && navigator.clipboard.writeText) {
    await navigator.clipboard.writeText(text);
    return;
  }
  var textarea = _E("textarea", { value: text, attrs: { readonly: "" } });
  textarea.style.position = "fixed";
  textarea.style.top = "-1000px";
  textarea.style.left = "-1000px";
  document.body.appendChild(textarea);
  textarea.select();
  var copied = document.execCommand("copy");
  textarea.remove();
  if (!copied) {
    throw new Error("copy failed");
  }
}

function setBulkInsertCopyButtonReady(state) {
  state.copyTemplateButton.textContent = "";
  var wideLabel = _E("span", {
    class: "row-edit-copy-template-label-wide",
    text: "Copy spreadsheet template",
  });
  state.copyTemplateButton.appendChild(wideLabel);
  var narrowLabel = _E("span", {
    class: "row-edit-copy-template-label-narrow",
    text: "Copy template",
  });
  state.copyTemplateButton.appendChild(narrowLabel);
}

function setBulkInsertCopyButtonCopied(state) {
  state.copyTemplateButton.textContent = "Copied";
  clearTimeout(state.copyTemplateResetTimer);
  state.copyTemplateResetTimer = setTimeout(function () {
    setBulkInsertCopyButtonReady(state);
  }, 1500);
}

function resetBulkInsertPreview(state) {
  state.bulkInsertPlan = null;
  state.bulkInsertPreviewReady = false;
  state.bulkInsertInserted = false;
  state.bulkInsertPreview.hidden = true;
  state.bulkInsertPreview.textContent = "";
  state.bulkInsertProgress.hidden = true;
  if (state.bulkInsertProgressPanel) {
    state.bulkInsertProgressPanel.reset();
  }
  syncBulkInsertConflictUi(state);
  syncRowEditInsertModeUi(state);
}

function normalizeBulkInsertCell(column, value) {
  if (typeof value === "undefined") {
    return column.notnull ? "" : null;
  }
  if (value === null) {
    return column.notnull ? "" : null;
  }
  if (value === "" && column.notnull) {
    return "";
  }
  if (column.value_kind === "number" && typeof value === "string") {
    var number = valueFromRowEditText(column.name, value, "number");
    // An integer too large for JavaScript is sent as its digits, which
    // SQLite turns back into the integer when it stores it
    if (
      typeof number === "number" &&
      !Number.isSafeInteger(number) &&
      /^[-+]?\d+$/.test(value.trim())
    ) {
      return value.trim();
    }
    return number;
  }
  return value;
}

function rowObjectForBulkInsert(valuesByColumn, columns) {
  var row = {};
  columns.forEach(function (column) {
    var hasValue = Object.prototype.hasOwnProperty.call(
      valuesByColumn,
      column.name,
    );
    if (!hasValue) {
      return;
    }
    row[column.name] = normalizeBulkInsertCell(
      column,
      valuesByColumn[column.name],
    );
  });
  return row;
}

function detectBulkInsertDelimiter(text, columns) {
  var firstLine =
    text.split(/\r\n|\n|\r/).find(function (line) {
      return line.trim() !== "";
    }) || "";
  var csvRows = delimiterPreviewRows(firstLine, ",");
  var tsvRows = delimiterPreviewRows(firstLine, "\t");
  var csvColumns = csvRows.length ? csvRows[0].length : 0;
  var tsvColumns = tsvRows.length ? tsvRows[0].length : 0;

  if (firstLine.indexOf("\t") !== -1 && firstLine.indexOf(",") === -1) {
    return "\t";
  }
  if (tsvColumns > csvColumns) {
    return "\t";
  }
  if (csvColumns > 1) {
    return ",";
  }
  if (tsvColumns > 1) {
    return "\t";
  }
  if (columns.length === 1 || bulkInsertColumnMap(columns)[firstLine.trim()]) {
    return null;
  }
  throw new Error("Could not detect CSV or TSV columns.");
}

function bulkInsertColumnMap(columns) {
  var map = {};
  columns.forEach(function (column) {
    map[column.name] = column;
  });
  return map;
}

// How JSON rows will be inserted: {kind, sendColumns, rows, complete}.
// rows has every row, as a list of values in the order of sendColumns,
// the columns of the table that any of the rows has a value for.
function bulkInsertJsonPlan(text, columns) {
  var parsed = parseJsonBulkInsertRows(text.trim(), columns);
  var used = {};
  parsed.forEach(function (row) {
    Object.keys(row).forEach(function (name) {
      used[name] = true;
    });
  });
  var sendColumns = columns.filter(function (column) {
    return used[column.name];
  });
  return {
    kind: "json",
    sendColumns: sendColumns.map(function (column) {
      return column.name;
    }),
    rows: parsed.map(function (row) {
      return sendColumns.map(function (column) {
        return Object.prototype.hasOwnProperty.call(row, column.name)
          ? row[column.name]
          : normalizeBulkInsertCell(column);
      });
    }),
    complete: true,
  };
}

// How CSV or TSV will be inserted, worked out from a sample of it, see
// readImportSample(): {kind, delimiter, hasHeader, headers, sendColumns,
// rows, complete}. headers has the name of the column each value of a
// row is for, sendColumns the columns that are inserted and rows the
// sample's rows, without the header.
function bulkInsertDelimitedPlan(sample, columns, maxPostBodyBytes) {
  var delimiter = detectBulkInsertDelimiter(sample.text, columns);
  var parsed = parseImportSample(sample, delimiter, {
    maxRowChars: importMaxRowChars(maxPostBodyBytes),
    // One more for a header row
    limit: IMPORT_SAMPLE_ROWS + 1,
  });
  var rows = parsed.rows;
  if (!rows.length) {
    throw new Error("No rows found to preview.");
  }

  var columnMap = bulkInsertColumnMap(columns);
  var header = rows[0].map(function (value) {
    return value.trim();
  });
  var headerMatches = header.filter(function (name) {
    return !!columnMap[name];
  }).length;
  var hasHeader = headerMatches > 0;
  var dataRows = hasHeader ? rows.slice(1) : rows;
  var headers = hasHeader
    ? header
    : columns.map(function (column) {
        return column.name;
      });
  var seenHeaders = {};

  if (hasHeader) {
    headers.forEach(function (name) {
      if (!name) {
        return;
      }
      if (!columnMap[name]) {
        throw new Error("Unknown column " + name + " in header row.");
      }
      if (seenHeaders[name]) {
        throw new Error("Duplicate column " + name + " in header row.");
      }
      seenHeaders[name] = true;
    });
  }

  if (!dataRows.length) {
    throw new Error("No data rows found to preview.");
  }

  var sendColumns;
  if (hasHeader) {
    sendColumns = headers.filter(function (name) {
      return !!name;
    });
  } else {
    // Without a header values are for the table's columns in order. The
    // columns after the last value that any row has are left to their
    // defaults.
    var supplied = dataRows.reduce(function (count, row) {
      return Math.max(count, row.length);
    }, 0);
    sendColumns = headers.slice(0, supplied);
  }

  return {
    kind: "delimited",
    delimiter: delimiter,
    hasHeader: hasHeader,
    headers: headers,
    sendColumns: sendColumns,
    rows: dataRows,
    complete: parsed.complete,
  };
}

// The function that turns each row of the input into the list of values
// to insert, in the order of plan.sendColumns. It throws an Error for a
// row that cannot be inserted: its message follows the number of the row,
// unless the error has a standalone property.
function bulkInsertRowMapper(plan, columns, upsertPrimaryKeys) {
  var columnMap = bulkInsertColumnMap(columns);
  var sendColumns = plan.sendColumns.map(function (name) {
    return columnMap[name];
  });
  var keyIndexes = (upsertPrimaryKeys || []).map(function (key) {
    return plan.sendColumns.indexOf(key);
  });

  function checkPrimaryKeys(values) {
    var missing = (upsertPrimaryKeys || []).filter(function (_key, index) {
      var value = keyIndexes[index] === -1 ? null : values[keyIndexes[index]];
      return value === null || typeof value === "undefined";
    });
    if (missing.length) {
      throw new Error(
        "is missing primary key " +
          missing.join(", ") +
          ". Upsert requires primary key values for every row.",
      );
    }
    return values;
  }

  if (plan.kind === "json") {
    return checkPrimaryKeys;
  }

  var headers = plan.headers;
  var headerColumns = headers.map(function (name) {
    return columnMap[name] || null;
  });
  var positions = sendColumns.map(function (column) {
    return headers.indexOf(column.name);
  });
  return function (row) {
    if (row.length > headers.length) {
      throw new Error(
        "has " +
          row.length +
          " values, but only " +
          headers.length +
          " columns were provided.",
      );
    }
    if (!plan.hasHeader && row.length > sendColumns.length) {
      throw new Error(
        "has " +
          row.length +
          " values, but the rows before it had " +
          sendColumns.length +
          " at most.",
      );
    }
    var values = [];
    for (var i = 0; i < sendColumns.length; i += 1) {
      var position = positions[i];
      try {
        values.push(
          normalizeBulkInsertCell(
            sendColumns[i],
            position < row.length ? row[position] : undefined,
          ),
        );
      } catch (error) {
        // "score must be a number"
        error.standalone = true;
        throw error;
      }
    }
    return checkPrimaryKeys(values);
  };
}

// Works out how the dialog's input will be inserted, or throws an Error
// that says why it cannot be. The input's sample rows are all checked.
function buildBulkInsertPlan(state) {
  var columns = state.bulkInsertColumnDetails;
  var insertData = state.context.insertData() || {};
  var plan;
  if (state.bulkInsertFile) {
    plan =
      state.bulkInsertFileText !== null
        ? bulkInsertJsonPlan(state.bulkInsertFileText, columns)
        : bulkInsertDelimitedPlan(
            state.bulkInsertFileSample,
            columns,
            insertData.maxPostBodyBytes,
          );
  } else {
    var text = state.bulkInsertTextarea.value;
    if (!text.trim()) {
      throw new Error("Paste rows before previewing.");
    }
    if (importTextLooksLikeJson(text)) {
      plan = bulkInsertJsonPlan(text, columns);
    } else {
      var complete = text.length <= IMPORT_SAMPLE_BYTES;
      plan = bulkInsertDelimitedPlan(
        {
          text: complete ? text : text.slice(0, IMPORT_SAMPLE_BYTES),
          complete: complete,
        },
        columns,
        insertData.maxPostBodyBytes,
      );
    }
  }
  if (plan.kind === "delimited") {
    var mapRow = bulkInsertRowMapper(plan, columns, null);
    plan.rows.forEach(function (row, index) {
      try {
        mapRow(row);
      } catch (error) {
        if (error.standalone) {
          throw error;
        }
        throw new Error("Row " + (index + 1) + " " + error.message);
      }
    });
  }
  return plan;
}

// The plan for the dialog's input as {plan} or {error}, or null if
// edit-tools-import.js has not loaded yet. It is worked out again only
// when the input has changed.
function bulkInsertPlanResult(state) {
  if (!importToolsLoaded()) {
    return null;
  }
  var text = state.bulkInsertTextarea.value;
  var cache = state.bulkInsertPlanCache;
  if (cache && cache.file === state.bulkInsertFile && cache.text === text) {
    return cache.result;
  }
  var result;
  try {
    result = { plan: buildBulkInsertPlan(state) };
  } catch (error) {
    result = { error: error.message || "Could not preview rows." };
  }
  state.bulkInsertPlanCache = {
    file: state.bulkInsertFile,
    text: text,
    result: result,
  };
  return result;
}

function bulkInsertInputIncludesPrimaryKeyColumns(state, primaryKeys) {
  if (!primaryKeys.length || !bulkInsertHasInput(state)) {
    return false;
  }
  var result = bulkInsertPlanResult(state);
  if (!result || !result.plan) {
    return false;
  }
  return primaryKeys.every(function (key) {
    return result.plan.sendColumns.indexOf(key) !== -1;
  });
}

function bulkInsertLiveValidationShouldWait(message) {
  return (
    message === "Paste rows before previewing." ||
    message === "No data rows found to preview." ||
    message.indexOf("Invalid JSON:") === 0
  );
}

function bulkInsertLiveValidationError(state) {
  if (!bulkInsertHasInput(state)) {
    return null;
  }
  var result = bulkInsertPlanResult(state);
  if (!result || !result.error) {
    return null;
  }
  return bulkInsertLiveValidationShouldWait(result.error) ? null : result.error;
}

function syncBulkInsertTextareaValidation(state) {
  if (!rowEditIsMultipleInsert(state) || state.bulkInsertPreviewReady) {
    state.bulkInsertLiveValidationError = null;
    return;
  }
  state.bulkInsertLiveValidationError = bulkInsertLiveValidationError(state);
  if (state.bulkInsertLiveValidationError) {
    showRowEditDialogError(state, state.bulkInsertLiveValidationError, {
      focus: false,
    });
  } else {
    clearRowEditDialogError(state);
  }
}

function parseJsonBulkInsertRows(text, columns) {
  var parsed = parseJsonObjectRows(text);

  var columnMap = bulkInsertColumnMap(columns);
  return parsed.map(function (item, index) {
    if (!item || typeof item !== "object" || Array.isArray(item)) {
      throw new Error("JSON row " + (index + 1) + " must be an object.");
    }
    Object.keys(item).forEach(function (key) {
      if (!columnMap[key]) {
        throw new Error(
          "JSON row " + (index + 1) + " has unknown column " + key + ".",
        );
      }
    });
    return rowObjectForBulkInsert(item, columns);
  });
}

function bulkInsertPreviewCell(column, hasValue, value) {
  if (!hasValue && column.is_auto_pk) {
    return {
      text: "auto",
      className: "row-edit-bulk-preview-auto",
    };
  }
  if (value === null) {
    return {
      text: bulkInsertPreviewValue(value),
      className: "row-edit-bulk-preview-null",
    };
  }
  return {
    text: hasValue ? bulkInsertPreviewValue(value) : "",
    className: "",
  };
}

// The rows of the plan that the preview shows, as objects
function bulkInsertPreviewRowObjects(state, plan) {
  var mapRow = bulkInsertRowMapper(plan, state.bulkInsertColumnDetails, null);
  return plan.rows.slice(0, IMPORT_PREVIEW_ROWS).map(function (row) {
    var values = mapRow(row);
    var object = {};
    plan.sendColumns.forEach(function (name, index) {
      object[name] = values[index];
    });
    return object;
  });
}

function bulkInsertPreviewSummary(state, plan) {
  var shown = Math.min(plan.rows.length, IMPORT_PREVIEW_ROWS);
  if (plan.complete) {
    if (shown === plan.rows.length) {
      return "Previewing " + shown + " row" + (shown === 1 ? "." : "s.");
    }
    return (
      "Previewing the first " +
      shown +
      " of " +
      importRowsText(plan.rows.length) +
      "."
    );
  }
  return (
    "Previewing the first " +
    shown +
    " rows of " +
    (state.bulkInsertFile
      ? "this " + importBytesText(state.bulkInsertFile.size) + " file."
      : "this data.")
  );
}

function renderBulkInsertPreview(state, plan) {
  var rows = bulkInsertPreviewRowObjects(state, plan);
  state.bulkInsertPreview.textContent = "";
  var summary = _E("p", {
    class: "row-edit-bulk-preview-summary",
    text: bulkInsertPreviewSummary(state, plan),
  });
  state.bulkInsertPreview.appendChild(summary);

  var tableWrap = _E("div", { class: "row-edit-bulk-preview-table-wrap" });
  var table = _E("table", { class: "row-edit-bulk-preview-table" });
  var thead = _E("thead");
  var headerRow = _E("tr");
  state.bulkInsertColumnDetails.forEach(function (column) {
    var th = _E("th", { scope: "col", text: column.name });
    headerRow.appendChild(th);
  });
  thead.appendChild(headerRow);
  table.appendChild(thead);

  var tbody = _E("tbody");
  rows.forEach(function (row) {
    var tr = _E("tr");
    state.bulkInsertColumnDetails.forEach(function (column) {
      var td = _E("td");
      var hasValue = Object.prototype.hasOwnProperty.call(row, column.name);
      var value = hasValue ? row[column.name] : "";
      var cell = bulkInsertPreviewCell(column, hasValue, value);
      td.textContent = cell.text;
      if (cell.className) {
        td.className = cell.className;
      }
      tr.appendChild(td);
    });
    tbody.appendChild(tr);
  });
  table.appendChild(tbody);
  tableWrap.appendChild(table);
  state.bulkInsertPreview.appendChild(tableWrap);
  state.bulkInsertPreview.hidden = false;
}

// Shows the preview. If edit-tools-import.js has not loaded yet, which
// switching to this mode starts, this waits for it first.
function previewBulkInsertRows(state) {
  clearRowEditDialogError(state);
  resetBulkInsertPreview(state);
  if (!importToolsLoaded()) {
    return loadImportTools().then(
      function () {
        return previewBulkInsertRows(state);
      },
      function () {
        showRowEditDialogError(state, IMPORT_TOOLS_LOAD_ERROR);
        updateRowEditDialogButtons(state);
      },
    );
  }
  syncBulkInsertConflictUi(state);
  var result = bulkInsertPlanResult(state);
  if (result.plan) {
    state.bulkInsertPlan = result.plan;
    state.bulkInsertPreviewReady = true;
    renderBulkInsertPreview(state, result.plan);
  } else {
    showRowEditDialogError(state, result.error);
  }
  updateRowEditDialogButtons(state);
  return Promise.resolve();
}

function bulkInsertProgressWords(state) {
  var mode = bulkInsertConflictMode(state);
  if (mode === "upsert") {
    return {
      active: "Upserting",
      complete: "upserted",
    };
  }
  return {
    active: "Inserting",
    complete: "inserted",
  };
}

// Inserts the rows that were previewed, and all of the rows after them
async function insertBulkPreviewRows(state) {
  var plan = state.bulkInsertPlan;
  if (!plan || state.bulkInsertInserted) {
    return;
  }
  var conflictMode = bulkInsertConflictMode(state);
  var url =
    conflictMode === "upsert" ? state.currentUpsertUrl : state.currentInsertUrl;
  if (!url) {
    showRowEditDialogError(
      state,
      conflictMode === "upsert"
        ? "Could not find the row upsert URL."
        : "Could not find the row insert URL.",
    );
    return;
  }
  var insertData = state.context.insertData() || {};
  var columns = state.bulkInsertColumnDetails;
  var mapRow = bulkInsertRowMapper(
    plan,
    columns,
    conflictMode === "upsert" ? insertData.primaryKeys || [] : null,
  );

  if (!state.bulkInsertProgressPanel) {
    state.bulkInsertProgressPanel = createImportProgressPanel("inserted", {
      element: "row-edit-bulk-progress-panel",
      bar: "row-edit-bulk-progress-bar",
      status: "row-edit-bulk-progress-status",
    });
    state.bulkInsertProgress.textContent = "";
    state.bulkInsertProgress.appendChild(state.bulkInsertProgressPanel.element);
  }
  var panel = state.bulkInsertProgressPanel;
  panel.reset();
  panel.verb = bulkInsertProgressWords(state).complete;
  state.bulkInsertProgress.hidden = false;

  var running = { stopping: false, asking: false };
  state.bulkInsertRunning = running;
  clearRowEditDialogError(state);
  setRowEditDialogSaving(state, true);
  var stopWarning = warnBeforeLeavingDuringImport();
  var stats;
  try {
    stats = await runRowImport({
      source:
        plan.kind === "json"
          ? arrayImportSource(plan.rows)
          : delimitedImportSource(bulkInsertBlob(state), plan.delimiter, {
              maxRowChars: importMaxRowChars(insertData.maxPostBodyBytes),
              skipRows: plan.hasHeader ? 1 : 0,
            }),
      mapRow: mapRow,
      columns: plan.sendColumns,
      url: url,
      body: conflictMode === "ignore" ? { ignore: true } : {},
      // Rows that are skipped or updated if they exist already cannot
      // be added twice
      safeToResend: conflictMode !== "insert",
      canIgnore: conflictMode === "insert",
      maxPostBodyBytes: insertData.maxPostBodyBytes,
      isCancelled: function () {
        return running.stopping;
      },
      onProgress: function (progress) {
        panel.update(progress);
      },
      ask: async function (question) {
        running.asking = true;
        updateRowEditDialogButtons(state);
        var answer = await panel.ask(question);
        running.asking = false;
        updateRowEditDialogButtons(state);
        return answer;
      },
    });
  } catch (error) {
    stats = {
      status: "failed",
      error: error.message || "Could not insert rows.",
      rowsSent: 0,
      rowsSkipped: 0,
      bytesRead: 0,
      totalBytes: 1,
    };
  }
  stopWarning();
  state.bulkInsertRunning = null;
  panel.update(stats);
  if (stats.rowsSent > 0 || stats.status === "complete") {
    // Some rows are in the table now, so this is as far as the dialog goes
    state.bulkInsertInserted = true;
    if (state.insertOptions.onSaved) {
      state.insertSavedResult = stats;
    } else {
      state.shouldReloadOnClose = stats.rowsSent > 0;
      state.redirectOnCloseUrl = state.context.tableUrl();
    }
  } else if (stats.status === "failed") {
    showRowEditDialogError(state, stats.error);
  }
  setRowEditDialogSaving(state, false);
}

function findDataRowElement(root, rowId) {
  var elements = root.querySelectorAll("[data-row]");
  for (var i = 0; i < elements.length; i += 1) {
    if (elements[i].getAttribute("data-row") === rowId) {
      return elements[i];
    }
  }
  return null;
}

async function fetchUpdatedRowElement(state) {
  if (!state.currentFragmentUrl || !state.currentRowId) {
    return null;
  }
  var response = await fetch(state.currentFragmentUrl, {
    headers: {
      Accept: "text/html",
    },
  });
  var html = await response.text();
  if (!response.ok) {
    throw new Error("Could not refresh row: HTTP " + response.status);
  }
  var doc = new DOMParser().parseFromString(html, "text/html");
  return findDataRowElement(doc, state.currentRowId);
}

function addInsertedRowToPage(rowElement) {
  var importedRow = document.importNode(rowElement, true);
  var firstRow = document.querySelector("[data-row]");
  if (firstRow && firstRow.parentNode) {
    firstRow.parentNode.insertBefore(importedRow, firstRow);
  } else {
    var tbody = document.querySelector("table.rows-and-columns tbody");
    if (!tbody) {
      return null;
    }
    tbody.appendChild(importedRow);
  }
  var zeroResults = document.querySelector(".zero-results");
  if (zeroResults) {
    zeroResults.remove();
  }
  return importedRow;
}

// options.addAnother: after inserting a row, keep the dialog open with
// blank fields for the next one
async function saveRowEditDialog(state, options) {
  if (state.isLoading || state.isSaving || !state.hasLoaded) {
    return;
  }
  var addAnother =
    !!(options && options.addAnother) && !state.saveAndAddAnotherButton.hidden;
  if (rowEditIsMultipleInsert(state)) {
    if (!state.bulkInsertPreviewReady) {
      await previewBulkInsertRows(state);
    } else if (!state.bulkInsertInserted) {
      await insertBulkPreviewRows(state);
    }
    return;
  }
  clearRowEditDialogError(state);
  // Forms for links' extra columns that are still open are applied first;
  // a missing required value stops the save
  var m2mFormError = applyRowEditM2MForms(state);
  if (m2mFormError) {
    showRowEditDialogError(state, m2mFormError, { focus: false });
    return;
  }
  // So that a second click cannot start another save while this checks
  state.isSaving = true;
  var leftover = false;
  try {
    leftover = await blockRowEditM2MLeftoverText(state);
  } finally {
    state.isSaving = false;
  }
  if (leftover) {
    return;
  }
  state.isSavingAddAnother = addAnother;
  setRowEditDialogSaving(state, true);

  try {
    var url = rowEditSaveUrl(state);
    var formValues = collectRowFormValues(state);
    var m2mChanges = rowEditM2MChanges(state);
    var hasRowChanges = Object.keys(formValues).length > 0;
    if (state.mode === "edit" && !hasRowChanges && !m2mChanges.length) {
      state.context.hideStatus();
      state.modal.close();
      return;
    }
    var request = buildRowEditSaveRequest(
      state,
      url,
      formValues,
      m2mChanges,
      hasRowChanges,
    );
    clearRowEditM2MErrors(m2mChanges);
    var data = await sendRowEditSaveRequest(
      request.url,
      request.payload,
      m2mChanges,
    );
    var linkResults = rowEditM2MResults(m2mChanges, data);

    if (state.mode === "insert") {
      await handleRowInsertSaved(state, data, addAnother);
      return;
    }

    await handleRowUpdateSaved(state, linkResults);
  } catch (error) {
    setRowEditDialogSaving(state, false);
    showRowEditDialogError(state, error.message || "Could not save row");
  }
}

// The URL the insert or edit row dialog saves to; throws if there is none
function rowEditSaveUrl(state) {
  var url =
    state.mode === "insert" ? state.currentInsertUrl : state.currentUpdateUrl;
  if (!url) {
    throw new Error(
      state.mode === "insert"
        ? "Could not find the row insert URL"
        : "Could not find the row update URL",
    );
  }
  return url;
}

// The URL and JSON payload that save the row and its links; throws if there
// are too many link changes to save at once
function buildRowEditSaveRequest(
  state,
  url,
  formValues,
  m2mChanges,
  hasRowChanges,
) {
  // The row and its links are saved by one request, in one transaction:
  // if any part fails nothing is saved, and the dialog stays open with
  // everything still staged
  var payload =
    state.mode === "insert"
      ? { row: formValues, return: true }
      : { return: true };
  if (state.mode === "edit" && hasRowChanges) {
    payload.update = formValues;
  }
  if (m2mChanges.length) {
    var m2mPayload = rowEditM2MPayload(m2mChanges);
    if (m2mPayload.count > M2M_MAX_REQUEST_ITEMS) {
      throw new Error(
        "Too many changes to related rows to save at once: " +
          m2mNumberText(m2mPayload.count) +
          ", and at most " +
          m2mNumberText(M2M_MAX_REQUEST_ITEMS) +
          " can be saved together. Save some of them, then the rest.",
      );
    }
    payload.m2m = m2mPayload.m2m;
  }
  if (state.mode === "edit" && !hasRowChanges) {
    // Only links changed, so the row page does not say "Updated row"
    var linksOnlyUrl = state.context.resolveUrl(url);
    linksOnlyUrl.searchParams.delete("_message");
    url = linksOnlyUrl.toString();
  }
  return { url: url, payload: payload };
}

// Keep a numeric foreign key's original JSON literal, so an integral SQLite
// REAL such as 2.0 doesn't become the INTEGER 2, and a large INTEGER doesn't
// lose precision. A literal is used only while the field remains unchanged.
class RowInsertNumberLiteral {
  constructor(text) {
    this.text = text;
  }

  value() {
    var number = JSON.parse(this.text);
    return /^-?\d+$/.test(this.text) && !Number.isSafeInteger(number)
      ? BigInt(this.text)
      : number;
  }
}

function rowEditSaveBody(payload) {
  if (
    !payload.row ||
    !Object.values(payload.row).some(function (value) {
      return (
        typeof value === "bigint" || value instanceof RowInsertNumberLiteral
      );
    })
  ) {
    return JSON.stringify(payload);
  }
  var fields = Object.entries(payload.row).map(function ([name, value]) {
    var json;
    if (value instanceof RowInsertNumberLiteral) {
      json = value.text;
    } else if (typeof value === "bigint") {
      json = value.toString();
    } else {
      json = JSON.stringify(value);
    }
    return JSON.stringify(name) + ":" + json;
  });
  return (
    "{" +
    Object.entries(payload)
      .map(function ([name, value]) {
        return (
          JSON.stringify(name) +
          ":" +
          (name === "row"
            ? "{" + fields.join(",") + "}"
            : JSON.stringify(value))
        );
      })
      .join(",") +
    "}"
  );
}

// POST the save request; returns the response JSON, or throws an error
// describing what failed
async function sendRowEditSaveRequest(url, payload, m2mChanges) {
  var response = await fetch(url, {
    method: "POST",
    headers: {
      "Content-Type": "application/json",
      Accept: "application/json",
    },
    body: rowEditSaveBody(payload),
  });
  var data = null;
  try {
    data = await response.json();
  } catch (_error) {
    data = null;
  }
  if (!response.ok || !data || data.ok === false) {
    throw rowEditM2MRequestError(m2mChanges, response, data);
  }
  return data;
}

// After a row was inserted: the context shows it, and closes the dialog,
// or with addAnother clears the fields for the next row
async function handleRowInsertSaved(state, data, addAnother) {
  if (state.insertOptions.onSaved) {
    state.insertSavedResult = data;
    state.modal.close();
    return;
  }
  // The insert API returns the path of each row it returns
  var insertedRowId =
    data && data.row_paths && data.row_paths.length ? data.row_paths[0] : null;
  if (addAnother) {
    await state.context.rowInsertedAddAnother(state, insertedRowId);
    return;
  }
  await state.context.rowInserted(state, insertedRowId);
}

// rowInsertedAddAnother() for a table page: show the new row in the table
// behind the dialog, then clear the dialog's fields for the next row
async function showInsertedRowOnPageAndAddAnother(state, insertedRowId) {
  var message = "Inserted row.";
  if (insertedRowId) {
    state.currentRowId = insertedRowId;
    state.currentFragmentUrl = rowFragmentUrlById(insertedRowId);
    message = insertedRowStatusMessage(insertedRowId);
    try {
      var insertedRow = await fetchUpdatedRowElement(state);
      if (insertedRow) {
        message = insertedRowStatusMessage(
          rowDisplayLabel(insertedRow),
          rowTitleLabel(insertedRow),
        );
        addInsertedRowToPage(insertedRow);
      }
    } catch (_error) {
      // The row was saved; the table shows it once the page is refreshed
    }
    state.currentRowId = null;
    state.currentFragmentUrl = null;
  }
  // Also said on the page, for after the dialog closes
  state.context.showStatus(message, false);
  state.insertedAnother = true;
  state.isSavingAddAnother = false;
  setRowEditDialogSaving(state, false);
  renderRowInsertFields(state, state.context.insertData());
  state.summary.textContent = message;
  state.summary.hidden = false;
  // Ready to type the next row
  focusFirstRowEditControl(state, { skipReadonly: true });
}

// rowInserted() for a table page: show the new row in the table, or say
// why it is not shown, and close the dialog
async function showInsertedRowOnPage(state, insertedRowId) {
  if (!insertedRowId) {
    state.modal.close({ restoreFocus: false });
    var missingIdStatus = state.context.showStatus(
      "Inserted row. Refresh the page to see it.",
      false,
    );
    missingIdStatus.focus();
    return;
  }

  state.currentRowId = insertedRowId;
  state.currentFragmentUrl = rowFragmentUrlById(insertedRowId);
  var insertedRow = null;
  try {
    insertedRow = await fetchUpdatedRowElement(state);
  } catch (_error) {
    state.modal.close({ restoreFocus: false });
    var refreshFailedStatus = state.context.showStatus(
      "Inserted row, but could not refresh the table row. Refresh the page to see it.",
      true,
    );
    refreshFailedStatus.focus();
    return;
  }
  if (insertedRow) {
    var insertedStatusMessage = insertedRowStatusMessage(
      rowDisplayLabel(insertedRow),
      rowTitleLabel(insertedRow),
    );
    var addedRow = addInsertedRowToPage(insertedRow);
    state.modal.close({ restoreFocus: false });
    state.context.showStatus(insertedStatusMessage, false);
    if (addedRow) {
      var insertedFocusTarget =
        addedRow.querySelector('button[data-row-action="edit"]') || addedRow;
      insertedFocusTarget.focus();
    }
  } else {
    state.modal.close({ restoreFocus: false });
    var filteredStatus = state.context.showStatus(
      "Inserted row. It does not match the current filters.",
      false,
    );
    filteredStatus.focus();
  }
}

// After a row was edited: the context shows the updated row, says what was
// saved, and closes the dialog
async function handleRowUpdateSaved(state, linkResults) {
  markRowEditFieldsSaved(state);
  var linkSummary = linkResults.length
    ? " " + linkResults.join(". ") + "."
    : "";
  await state.context.rowUpdated(state, linkSummary);
}

// rowUpdated() for a table or row page: show the updated row in the table
// (or reload the row page), say what was saved, and close the dialog
async function showUpdatedRowOnPage(state, linkSummary) {
  if (isRowPage()) {
    state.modal.close({ restoreFocus: false });
    location.reload();
    return;
  }

  var updatedRow = await fetchUpdatedRowElement(state);
  var focusTarget = null;
  if (updatedRow && state.currentRow && document.contains(state.currentRow)) {
    var importedRow = document.importNode(updatedRow, true);
    state.currentRow.replaceWith(importedRow);
    state.context.showStatus(
      (state.currentPkPath
        ? "Updated row " + state.currentPkPath + "."
        : "Updated row.") + linkSummary,
      false,
    );
    focusTarget =
      importedRow.querySelector('button[data-row-action="edit"]') ||
      importedRow;
  } else if (state.currentRow && document.contains(state.currentRow)) {
    focusTarget =
      nextRowActionFocusTarget(state.currentRow, "edit") ||
      state.context.statusElement();
    state.currentRow.remove();
    state.context.showStatus(
      state.currentPkPath
        ? "Updated row " +
            state.currentPkPath +
            ". It no longer matches the current filters."
        : "Updated row. It no longer matches the current filters.",
      false,
    );
  }

  state.modal.close({ restoreFocus: false });
  if (focusTarget && document.contains(focusTarget)) {
    focusTarget.focus();
  }
}

function renderRowEditFields(state, data) {
  var row = data.row || null;
  var columns = data.columns || (row ? Object.keys(row) : []);
  var primaryKeys = data.primary_keys || [];
  var columnTypes = data.column_types || {};
  var columnDetails = data.column_details || {};

  state.insertMode = "single";
  destroyRowEditFields(state);
  columns.forEach(function (column, index) {
    var columnDetail = columnDetails[column] || {};
    state.fields.appendChild(
      createRowEditField(
        column,
        row ? row[column] : null,
        primaryKeys.indexOf(column) !== -1,
        columnTypes[column],
        index,
        {
          autocompleteUrl: state.context.foreignKeyAutocompleteUrl(column),
          context: state.context,
          dialog: state.dialog,
          form: state.form,
          manager: state.manager,
          mode: state.mode,
          notnull: columnDetail.notnull,
          primaryKeyReadonly: true,
          sqliteType: columnDetail.sqlite_type,
        },
      ),
    );
  });
  renderRowEditM2MFields(state, data.m2m, state.currentRowId);

  state.hasLoaded = true;
  updateRowEditDialogButtons(state);
  if (!focusFirstRowEditControl(state, { skipReadonly: true })) {
    focusFirstRowEditControl(state) || state.cancelButton.focus();
  }
}

function renderRowInsertFields(state, data) {
  var columns = data.columns || [];
  var bulkColumns = data.bulkColumns || columns;
  var initialValues = state.insertOptions.initialValues || {};
  var initialLabels = state.insertOptions.initialLabels || {};
  // The usual form leaves out an auto-assigned primary key. It still needs
  // a field if the caller prefilled it, e.g. a one-to-one relationship.
  columns = columns.concat(
    bulkColumns.filter(function (column) {
      return column.is_auto_pk && Object.hasOwn(initialValues, column.name);
    }),
  );

  state.insertMode = "single";
  state.bulkInsertColumnDetails = bulkColumns.slice();
  state.bulkInsertColumns = bulkColumns.map(function (column) {
    return column.name;
  });
  state.bulkInsertTemplateColumns = columns.map(function (column) {
    return column.name;
  });
  state.copyTemplateButton.disabled = !state.bulkInsertTemplateColumns.length;
  setBulkInsertCopyButtonReady(state);
  syncBulkInsertConflictUi(state);
  clearTimeout(state.copyTemplateResetTimer);
  state.copyTemplateResetTimer = null;
  resetBulkInsertPreview(state);
  destroyRowEditFields(state);
  columns.forEach(function (column, index) {
    var prefilled = Object.hasOwn(initialValues, column.name);
    var value = prefilled ? initialValues[column.name] : "";
    var initialNumberLiteral;
    if (value instanceof RowInsertNumberLiteral) {
      initialNumberLiteral = value.text;
      value = value.value();
    }
    state.fields.appendChild(
      createRowEditField(
        column.name,
        value,
        !!column.is_pk,
        column.column_type,
        index,
        {
          autocompleteUrl: state.context.foreignKeyAutocompleteUrl(column.name),
          context: state.context,
          dialog: state.dialog,
          form: state.form,
          defaultExpression: column.default,
          initialLabel:
            prefilled && Object.hasOwn(initialLabels, column.name)
              ? initialLabels[column.name]
              : null,
          initialNumberLiteral: initialNumberLiteral,
          manager: state.manager,
          mode: state.mode,
          notnull: column.notnull,
          prefilled: prefilled,
          primaryKeyReadonly: false,
          sqliteType: column.sqlite_type,
          useSqliteDefault: column.default !== null && !prefilled,
          valueKind: prefilled ? rowEditValueKind(value) : column.value_kind,
        },
      ),
    );
  });

  if (!columns.length) {
    var emptyMessage = _E("p", {
      class: "row-edit-empty",
      text: "This row will use the table defaults.",
    });
    state.fields.appendChild(emptyMessage);
  }
  renderRowInsertM2MFields(state);

  state.hasLoaded = true;
  updateRowEditDialogButtons(state);
  var firstDefaultButton = state.fields.querySelector(
    ".row-edit-default-set-value",
  );
  if (firstDefaultButton) {
    firstDefaultButton.focus();
  } else {
    focusFirstRowEditControl(state, { skipReadonly: true }) ||
      state.saveButton.focus();
  }
}

function setRowDialogTitle(title, text, codeText, labelText) {
  title.textContent = "";
  var action = _E("span", { class: "row-dialog-action", text: text });
  title.appendChild(action);
  if (!codeText) {
    return;
  }
  title.appendChild(document.createTextNode(" "));
  var code = _E("code", { text: codeText });
  title.appendChild(code);
  if (labelText && labelText !== codeText) {
    title.appendChild(document.createTextNode(" "));
    var label = _E("span", { class: "row-dialog-label", text: labelText });
    title.appendChild(label);
  }
}

function ensureRowEditDialog(manager) {
  if (rowEditDialogState) {
    return rowEditDialogState;
  }
  if (!window.HTMLDialogElement) {
    return null;
  }

  var modal = DatasetteModal.create();
  var dialog = modal.dialog;
  dialog.id = ROW_EDIT_DIALOG_ID;
  dialog.className = "row-edit-dialog";
  dialog.setAttribute("aria-labelledby", "row-edit-title");
  dialog.innerHTML = rowEditDialogHtml();
  document.body.appendChild(modal);

  rowEditDialogState = createRowEditDialogState(modal, dialog, manager);
  bindRowEditDialogFormEvents(modal);
  bindRowEditBulkInsertFileEvents();
  bindRowEditBulkInsertInputEvents();
  bindRowEditDialogCloseEvents(modal, dialog);

  return rowEditDialogState;
}

// The markup inside the insert / edit row dialog
function rowEditDialogHtml() {
  return `
    <div class="modal-header">
      <span class="modal-title" id="row-edit-title">Edit row</span>
    </div>
    <form class="row-edit-form" method="post">
      <p class="row-edit-summary" id="row-edit-summary" role="status" hidden></p>
      <p class="row-edit-loading" role="status" aria-live="polite">Loading row...</p>
      <p class="row-edit-error" role="alert" tabindex="-1" hidden></p>
      <div class="modal-body row-edit-fields"></div>
      <div class="modal-body row-edit-bulk" hidden>
        <div class="row-edit-bulk-editor">
          <p class="row-edit-bulk-note"><label for="row-edit-bulk-textarea">Paste TSV, CSV, or JSON</label></p>
          <input class="row-edit-bulk-file-input" type="file" accept=".csv,.tsv,.json,.txt,text/csv,text/tab-separated-values,application/json,text/plain" hidden>
          <textarea class="row-edit-input row-edit-bulk-textarea" id="row-edit-bulk-textarea" name="_bulk_rows" rows="7" spellcheck="false"></textarea>
          <p class="row-edit-bulk-file" hidden><span class="row-edit-bulk-file-name"></span> <button type="button" class="button-as-link row-edit-bulk-file-remove">Remove</button></p>
          ${dataDropZoneHtml("row-edit-bulk", "table")}
          <div class="row-edit-bulk-conflict" hidden>
            <label class="row-edit-bulk-conflict-label" for="row-edit-bulk-conflict-mode">If the row exists already</label>
            <div class="row-edit-bulk-conflict-control">
              <select class="row-edit-input row-edit-bulk-conflict-mode" id="row-edit-bulk-conflict-mode" aria-describedby="row-edit-bulk-conflict-help">
                <option value="insert">Stop with an error</option>
                <option value="ignore">Skip existing rows</option>
                <option value="upsert">Update existing and insert new</option>
              </select>
              <p class="row-edit-bulk-conflict-help" id="row-edit-bulk-conflict-help"></p>
            </div>
          </div>
          <div class="row-edit-bulk-actions">
            <button type="button" class="modal-btn modal-btn-ghost row-edit-copy-template"><span class="row-edit-copy-template-label-wide">Copy spreadsheet template</span><span class="row-edit-copy-template-label-narrow">Copy template</span></button>
            <span class="row-edit-bulk-template-note"><span class="row-edit-bulk-template-note-wide">You can paste the template into Google Sheets or Excel.</span><span class="row-edit-bulk-template-note-narrow">Paste into Google Sheets or Excel</span></span>
          </div>
        </div>
        <div class="row-edit-bulk-preview" hidden></div>
        <div class="row-edit-bulk-progress" hidden>
        </div>
      </div>
      <div class="modal-footer">
        <a href="#" class="row-edit-mode-link row-edit-bulk-insert" hidden>Insert multiple rows</a>
        <a href="#" class="row-edit-mode-link row-edit-single-insert" hidden>Insert single row</a>
        <button type="button" class="modal-btn modal-btn-ghost row-edit-cancel">Cancel</button>
        <button type="button" class="modal-btn modal-btn-ghost row-edit-save-add-another" hidden disabled>Insert and add another</button>
        <button type="submit" class="modal-btn modal-btn-primary row-edit-save" disabled>Save</button>
      </div>
    </form>
  `;
}

// The initial rowEditDialogState for a newly built dialog
function createRowEditDialogState(modal, dialog, manager) {
  return {
    modal: modal,
    dialog: dialog,
    form: dialog.querySelector(".row-edit-form"),
    title: dialog.querySelector(".modal-title"),
    summary: dialog.querySelector(".row-edit-summary"),
    loading: dialog.querySelector(".row-edit-loading"),
    error: dialog.querySelector(".row-edit-error"),
    fields: dialog.querySelector(".row-edit-fields"),
    bulkInsertPanel: dialog.querySelector(".row-edit-bulk"),
    bulkInsertEditor: dialog.querySelector(".row-edit-bulk-editor"),
    bulkInsertDropZone: dialog.querySelector(".row-edit-bulk-drop-zone"),
    bulkInsertTextarea: dialog.querySelector(".row-edit-bulk-textarea"),
    bulkInsertPreview: dialog.querySelector(".row-edit-bulk-preview"),
    bulkInsertProgress: dialog.querySelector(".row-edit-bulk-progress"),
    // The progress of an import, see createImportProgressPanel()
    bulkInsertProgressPanel: null,
    bulkInsertFileInfo: dialog.querySelector(".row-edit-bulk-file"),
    bulkInsertFileName: dialog.querySelector(".row-edit-bulk-file-name"),
    bulkInsertFileRemoveButton: dialog.querySelector(
      ".row-edit-bulk-file-remove",
    ),
    // The file to insert rows from, if it is too large for the textarea,
    // with the start of it and, for JSON, all of its text
    bulkInsertFile: null,
    bulkInsertFileSample: null,
    bulkInsertFileText: null,
    bulkInsertPlanCache: null,
    // How the previewed input will be inserted, see buildBulkInsertPlan()
    bulkInsertPlan: null,
    // Set while rows are being inserted: {stopping, asking}
    bulkInsertRunning: null,
    bulkInsertConflictField: dialog.querySelector(".row-edit-bulk-conflict"),
    bulkInsertConflictSelect: dialog.querySelector(
      ".row-edit-bulk-conflict-mode",
    ),
    bulkInsertConflictHelp: dialog.querySelector(
      ".row-edit-bulk-conflict-help",
    ),
    copyTemplateButton: dialog.querySelector(".row-edit-copy-template"),
    bulkInsertOpenFileButton: dialog.querySelector(".row-edit-bulk-open-file"),
    bulkInsertFileInput: dialog.querySelector(".row-edit-bulk-file-input"),
    bulkInsertLink: dialog.querySelector(".row-edit-bulk-insert"),
    singleInsertLink: dialog.querySelector(".row-edit-single-insert"),
    cancelButton: dialog.querySelector(".row-edit-cancel"),
    saveButton: dialog.querySelector(".row-edit-save"),
    saveAndAddAnotherButton: dialog.querySelector(".row-edit-save-add-another"),
    currentRow: null,
    currentRowId: null,
    currentPkPath: null,
    currentInsertUrl: null,
    currentUpsertUrl: null,
    currentUpdateUrl: null,
    currentFragmentUrl: null,
    mode: "edit",
    insertMode: "single",
    bulkInsertConflictMode: "ignore",
    bulkInsertHasPrimaryKeyColumns: false,
    bulkInsertLiveValidationError: null,
    bulkInsertColumns: [],
    bulkInsertTemplateColumns: [],
    bulkInsertColumnDetails: [],
    bulkInsertPreviewReady: false,
    bulkInsertInserted: false,
    shouldReloadOnClose: false,
    redirectOnCloseUrl: null,
    copyTemplateResetTimer: null,
    m2mEditors: [],
    loadId: 0,
    closeCleanupPending: false,
    // Set when the dialog opens, see rowDialogContextFromPage()
    context: null,
    manager: manager,
    isLoading: false,
    isSaving: false,
    // Set while "Insert and add another" is saving
    isSavingAddAnother: false,
    // Set once "Insert and add another" has inserted a row
    insertedAnother: false,
    hasLoaded: false,
  };
}

// Save, cancel, and the links that switch between single and multiple
// row insert
function bindRowEditDialogFormEvents(modal) {
  rowEditDialogState.form.addEventListener("submit", function (ev) {
    ev.preventDefault();
    saveRowEditDialog(rowEditDialogState);
  });

  rowEditDialogState.saveAndAddAnotherButton.addEventListener(
    "click",
    function () {
      saveRowEditDialog(rowEditDialogState, { addAnother: true });
    },
  );

  rowEditDialogState.cancelButton.addEventListener("click", function () {
    if (rowEditDialogState.bulkInsertRunning) {
      // Stops once the rows being sent have been saved
      rowEditDialogState.bulkInsertRunning.stopping = true;
      updateRowEditDialogButtons(rowEditDialogState);
      return;
    }
    if (
      rowEditIsMultipleInsert(rowEditDialogState) &&
      rowEditDialogState.bulkInsertPreviewReady &&
      !rowEditDialogState.bulkInsertInserted &&
      !rowEditDialogState.isSaving
    ) {
      resetBulkInsertPreview(rowEditDialogState);
      updateRowEditDialogButtons(rowEditDialogState);
      if (rowEditDialogState.bulkInsertFile) {
        rowEditDialogState.bulkInsertFileRemoveButton.focus();
      } else {
        rowEditDialogState.bulkInsertTextarea.focus();
      }
      return;
    }
    modal.requestClose("cancel");
  });

  rowEditDialogState.bulkInsertLink.addEventListener("click", function (ev) {
    ev.preventDefault();
    showMultipleRowInsert(rowEditDialogState);
  });

  rowEditDialogState.singleInsertLink.addEventListener("click", function (ev) {
    ev.preventDefault();
    showSingleRowInsert(rowEditDialogState);
  });
}

// Bulk insert: copying the template and opening a file
function bindRowEditBulkInsertFileEvents() {
  rowEditDialogState.copyTemplateButton.addEventListener(
    "click",
    async function () {
      try {
        await copyTextToClipboard(bulkInsertTemplateText(rowEditDialogState));
        clearRowEditDialogError(rowEditDialogState);
        setBulkInsertCopyButtonCopied(rowEditDialogState);
      } catch (_error) {
        showRowEditDialogError(
          rowEditDialogState,
          "Could not copy the spreadsheet template.",
        );
      }
    },
  );

  rowEditDialogState.bulkInsertOpenFileButton.addEventListener(
    "click",
    function () {
      rowEditDialogState.bulkInsertFileInput.click();
    },
  );

  rowEditDialogState.bulkInsertFileInput.addEventListener(
    "change",
    async function (ev) {
      var files = ev.target.files;
      await loadBulkInsertTextFile(
        rowEditDialogState,
        files && files.length ? files[0] : null,
      );
      ev.target.value = "";
    },
  );

  rowEditDialogState.bulkInsertFileRemoveButton.addEventListener(
    "click",
    function () {
      clearBulkInsertFile(rowEditDialogState);
      resetBulkInsertPreview(rowEditDialogState);
      clearRowEditDialogError(rowEditDialogState);
      syncBulkInsertTextareaValidation(rowEditDialogState);
      updateRowEditDialogButtons(rowEditDialogState);
      rowEditDialogState.bulkInsertTextarea.focus();
    },
  );

  // Start fetching the import tools as the link is about to be used. Not
  // on focus: opening the dialog can focus the link.
  rowEditDialogState.bulkInsertLink.addEventListener(
    "pointerover",
    function () {
      loadImportTools().catch(function () {});
    },
  );
}

// Bulk insert: dropping or pasting a file, editing the textarea, and the
// conflict mode select
function bindRowEditBulkInsertInputEvents() {
  // On the editor, so that a file can also be dropped onto the file that
  // has taken the textarea's place
  rowEditDialogState.bulkInsertEditor.addEventListener(
    "dragenter",
    function (ev) {
      ev.preventDefault();
      rowEditDialogState.bulkInsertDropZone.classList.add("is-drop-target");
    },
  );

  rowEditDialogState.bulkInsertEditor.addEventListener(
    "dragover",
    function (ev) {
      ev.preventDefault();
      rowEditDialogState.bulkInsertDropZone.classList.add("is-drop-target");
    },
  );

  rowEditDialogState.bulkInsertEditor.addEventListener(
    "dragleave",
    function () {
      rowEditDialogState.bulkInsertDropZone.classList.remove("is-drop-target");
    },
  );

  rowEditDialogState.bulkInsertEditor.addEventListener(
    "drop",
    async function (ev) {
      ev.preventDefault();
      rowEditDialogState.bulkInsertDropZone.classList.remove("is-drop-target");
      var files = ev.dataTransfer && ev.dataTransfer.files;
      if (!files || !files.length) {
        return;
      }
      await loadBulkInsertTextFile(rowEditDialogState, files[0]);
    },
  );

  // Pasting a CSV, TSV or JSON file, rather than its text
  rowEditDialogState.bulkInsertEditor.addEventListener(
    "paste",
    async function (ev) {
      var file = importableClipboardFile(ev.clipboardData);
      if (!file) {
        return;
      }
      ev.preventDefault();
      await loadBulkInsertTextFile(rowEditDialogState, file);
    },
  );

  rowEditDialogState.bulkInsertEditor.addEventListener("dragend", function () {
    rowEditDialogState.bulkInsertDropZone.classList.remove("is-drop-target");
  });

  rowEditDialogState.bulkInsertTextarea.addEventListener("input", function () {
    resetBulkInsertPreview(rowEditDialogState);
    syncBulkInsertTextareaValidation(rowEditDialogState);
    updateRowEditDialogButtons(rowEditDialogState);
  });

  rowEditDialogState.bulkInsertConflictSelect.addEventListener(
    "change",
    function () {
      rowEditDialogState.bulkInsertConflictMode =
        rowEditDialogState.bulkInsertConflictSelect.value;
      syncBulkInsertConflictUi(rowEditDialogState);
      resetBulkInsertPreview(rowEditDialogState);
      syncBulkInsertTextareaValidation(rowEditDialogState);
      updateRowEditDialogButtons(rowEditDialogState);
    },
  );
}

// Confirming before discarding changes, and resetting the dialog when it
// closes
function bindRowEditDialogCloseEvents(modal, dialog) {
  modal.beforeClose = function (source) {
    return (
      source === "cancel" || confirmDiscardRowEditChanges(rowEditDialogState)
    );
  };

  dialog.addEventListener("close", function () {
    finishRowEditDialogClose(rowEditDialogState);
  });
}

function finishRowEditDialogClose(state) {
  // Native close events are queued. If the dialog is reopened first, finish
  // closing its previous form before replacing its state.
  if (state.dialog.open || !state.closeCleanupPending) {
    return;
  }
  state.closeCleanupPending = false;
  var context = state.context;
  var shouldReloadOnClose = state.shouldReloadOnClose;
  var redirectOnCloseUrl = state.redirectOnCloseUrl;
  var onSaved = state.insertOptions.onSaved;
  var savedResult = state.insertSavedResult;
  state.insertSavedResult = null;
  state.loadId += 1;
  state.bulkInsertLiveValidationError = null;
  state.shouldReloadOnClose = false;
  state.redirectOnCloseUrl = null;
  clearTimeout(state.copyTemplateResetTimer);
  state.copyTemplateResetTimer = null;
  setBulkInsertCopyButtonReady(state);
  resetBulkInsertPreview(state);
  clearRowEditDialogError(state);
  state.hasLoaded = false;
  destroyRowEditFields(state);
  setRowEditDialogLoading(state, false);
  setRowEditDialogSaving(state, false);
  if (savedResult && onSaved) {
    // Wait for close cleanup before calling a plugin that could reopen
    // the same dialog. Treat a callback failure separately from a write.
    Promise.resolve()
      .then(function () {
        return onSaved(savedResult);
      })
      .catch(console.error);
  } else if (shouldReloadOnClose) {
    context.reloadAfterClose(redirectOnCloseUrl);
  }
}

async function openRowEditDialog(button, manager) {
  var context = rowDialogContextFromPage(button, manager);
  var row = context.rowElement();
  if (!row || !row.getAttribute("data-row")) {
    return;
  }
  var state = ensureRowEditDialog(manager);
  if (!state) {
    return;
  }

  finishRowEditDialogClose(state);
  state.context = context;
  state.manager = context.manager;
  state.mode = "edit";
  state.insertOptions = {};
  state.loading.textContent = "Loading row...";
  state.currentRow = row;
  state.currentRowId = context.rowId();
  state.currentPkPath = context.rowLabel();
  state.currentInsertUrl = null;
  state.currentUpsertUrl = null;
  state.currentUpdateUrl = context.rowUpdateUrl();
  state.currentFragmentUrl = context.rowFragmentUrl();
  state.insertMode = "single";
  if (state.currentUpdateUrl) {
    state.form.action = context.resolveUrl(state.currentUpdateUrl).toString();
  } else {
    state.form.removeAttribute("action");
  }

  state.hasLoaded = false;
  state.loadId += 1;
  var loadId = state.loadId;

  clearRowEditDialogError(state);
  setRowEditDialogLoading(state, true);
  destroyRowEditFields(state);
  state.dialog.removeAttribute("aria-describedby");
  setRowDialogTitle(
    state.title,
    "Edit row",
    state.currentPkPath || "this row",
    context.rowTitle(),
  );
  state.summary.hidden = true;
  state.summary.textContent = "";
  state.insertedAnother = false;
  syncRowEditInsertModeUi(state);

  state.closeCleanupPending = true;
  state.modal.show({ returnFocusTo: context.returnFocusTo });
  state.cancelButton.focus();

  try {
    var response = await fetch(context.rowJsonUrl(), {
      headers: {
        Accept: "application/json",
      },
    });
    var data = await response.json();
    if (loadId !== state.loadId) {
      return;
    }
    if (!response.ok || data.ok === false) {
      throw rowMutationRequestError(response, data);
    }
    setRowEditDialogLoading(state, false);
    renderRowEditFields(state, data);
  } catch (error) {
    if (loadId !== state.loadId) {
      return;
    }
    setRowEditDialogLoading(state, false);
    showRowEditDialogError(state, error.message || "Could not load row");
    state.cancelButton.focus();
  }
}

async function openRowInsertDialog(button, manager, options) {
  options = options || {};
  var context = rowInsertDialogContext(button, manager, options);
  var insertData = context.insertData();
  if (!insertData && !options.formUrl) {
    return;
  }
  var state = ensureRowEditDialog(manager);
  if (!state) {
    return;
  }

  finishRowEditDialogClose(state);
  state.context = context;
  state.manager = context.manager;
  state.mode = "insert";
  state.insertOptions = options;
  state.loading.textContent = "Loading insert form...";
  state.currentRow = null;
  state.currentRowId = null;
  state.currentPkPath = null;
  state.currentInsertUrl = context.insertUrl();
  state.currentUpsertUrl = context.upsertUrl();
  state.currentUpdateUrl = null;
  state.currentFragmentUrl = null;
  state.insertMode = "single";
  state.bulkInsertConflictMode = "ignore";
  state.bulkInsertLiveValidationError = null;
  state.bulkInsertTextarea.value = "";
  clearBulkInsertFile(state);
  state.shouldReloadOnClose = false;
  state.redirectOnCloseUrl = null;
  resetBulkInsertPreview(state);

  state.hasLoaded = false;
  state.loadId += 1;
  var loadId = state.loadId;
  state.form.removeAttribute("action");

  clearRowEditDialogError(state);
  setRowEditDialogLoading(state, !!options.formUrl);
  destroyRowEditFields(state);
  state.summary.hidden = !options.context;
  state.summary.textContent = options.context || "";
  if (options.context) {
    state.dialog.setAttribute("aria-describedby", state.summary.id);
  } else {
    state.dialog.removeAttribute("aria-describedby");
  }
  setRowInsertDialogTitle(state);
  state.insertedAnother = false;
  syncRowEditInsertModeUi(state);

  state.closeCleanupPending = true;
  state.modal.show({ returnFocusTo: context.returnFocusTo });
  if (options.formUrl) {
    state.cancelButton.focus();
    try {
      var response = await fetch(options.formUrl, {
        headers: { Accept: "application/json" },
      });
      insertData = await response.json().catch(function () {
        return null;
      });
      if (!response.ok) {
        throw rowMutationRequestError(response, insertData);
      }
      if (
        !insertData ||
        !insertData.path ||
        !Array.isArray(insertData.columns)
      ) {
        throw new Error("Invalid insert form definition");
      }
      if (
        Object.keys(insertData.foreignKeys || {}).length ||
        (insertData.m2mColumns || []).some(function (relation) {
          return relation.can_add && relation.autocomplete_url;
        })
      ) {
        await window.datasetteLoadEditToolsAutocomplete();
      }
      if (loadId !== state.loadId || !state.dialog.open) {
        return;
      }
      context.setInsertData(insertData);
    } catch (error) {
      if (loadId === state.loadId && state.dialog.open) {
        setRowEditDialogLoading(state, false);
        showRowEditDialogError(
          state,
          "Could not load the insert form. " + error.message,
        );
      }
      return;
    }
  }

  state.currentInsertUrl = context.insertUrl();
  state.currentUpsertUrl = context.upsertUrl();
  if (state.currentInsertUrl) {
    state.form.action = state.currentInsertUrl;
  }
  setRowEditDialogLoading(state, false);
  setRowInsertDialogTitle(state);
  renderRowInsertFields(state, insertData);
  return state;
}

// Opens the dialog in "Insert multiple rows" mode with file in it, and
// previews its rows. Used when a file is dropped or pasted onto the table
// page, see edit-tools-loader.js. button is the "Insert row" button,
// which focus returns to.
async function openRowInsertDialogWithFile(button, manager, file) {
  var state = await openRowInsertDialog(button, manager);
  if (!state) {
    return;
  }
  showMultipleRowInsert(state);
  await loadBulkInsertTextFile(state, file);
  // A file that could not be read has left nothing to preview
  if (!state.bulkInsertFile && !state.bulkInsertTextarea.value) {
    return;
  }
  await previewBulkInsertRows(state);
  if (state.bulkInsertPreviewReady) {
    state.saveButton.focus();
  }
}

function openRelatedRowInsertDialog(button, manager) {
  var link = button
    .closest(".row-m2m-reference")
    .querySelector(".row-m2m-total");
  var tableUrl = new URL(link.href);
  tableUrl.search = "";
  var column = button.dataset.column;
  var rawValue = button.dataset.value;
  var value = JSON.parse(rawValue);
  if (typeof value === "number") {
    value = new RowInsertNumberLiteral(rawValue);
  }
  return openRowInsertDialog(button, manager, {
    formUrl: button.dataset.formUrl,
    initialValues: { [column]: value },
    initialLabels: { [column]: button.dataset.label },
    context: button.dataset.context,
    allowMultiple: false,
    onSaved: function (data) {
      return showInsertedRelatedRow(button, manager, tableUrl, data);
    },
  });
}

var relatedRowsRefreshId = 0;

async function showInsertedRelatedRow(button, manager, tableUrl, data) {
  var refreshId = ++relatedRowsRefreshId;
  var table = button.closest(".row-m2m-reference").dataset.referencedBy;
  var rowPath = data.row_paths && data.row_paths[0];
  var status = showRowMutationStatus(
    manager,
    "Inserted " + table + " row",
    false,
  );
  if (rowPath) {
    status.append(
      " ",
      _E("a", {
        href: tableUrl.toString() + "/" + rowPath,
        text: rowPath,
      }),
    );
  }
  // Reuse the row page's counts and pills. Recount every visible reference:
  // a row can point here through a different column after the user edits it.
  try {
    var response = await fetch(location.href, { cache: "no-cache" });
    if (!response.ok) {
      throw new Error("Could not refresh related rows");
    }
    var doc = new DOMParser().parseFromString(
      await response.text(),
      "text/html",
    );
    if (refreshId !== relatedRowsRefreshId) {
      return;
    }
    var references = Array.from(doc.querySelectorAll(".row-m2m-reference"));
    document.querySelectorAll(".row-m2m-reference").forEach(function (section) {
      var updated = references.find(function (candidate) {
        return (
          candidate.dataset.referencedBy === section.dataset.referencedBy &&
          candidate.dataset.referencedByColumn ===
            section.dataset.referencedByColumn
        );
      });
      if (!updated) {
        return;
      }
      var total = section.querySelector(".row-m2m-total");
      if (total) {
        total.replaceWith(updated.querySelector(".row-m2m-total"));
      }
      section
        .querySelector(".row-m2m-reference-items")
        .replaceWith(updated.querySelector(".row-m2m-reference-items"));
    });
  } catch (_error) {
    if (refreshId === relatedRowsRefreshId) {
      status.append(". Could not refresh related rows.");
    }
  }
}

// After the row itself has been saved, treat its current values as the
// saved ones so that trying again only sends what is left
function markRowEditFieldsSaved(state) {
  state.fields.querySelectorAll(".row-edit-input").forEach(function (control) {
    if (control.closest(".m2m-editor")) {
      return;
    }
    control.dataset.initialValue = control.value;
    control.dataset.initialValueKind = rowEditControlValueKind(control);
    markRowEditControlClean(control);
  });
}

// Called by edit-tools-loader.js when the corresponding buttons are clicked
window.datasetteEditTools = Object.assign(window.datasetteEditTools || {}, {
  openRowInsertDialog: openRowInsertDialog,
  openRelatedRowInsertDialog: openRelatedRowInsertDialog,
  openRowInsertDialogWithFile: openRowInsertDialogWithFile,
  openRowEditDialog: openRowEditDialog,
});
