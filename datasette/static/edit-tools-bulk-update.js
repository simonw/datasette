// Bulk update studio dialog and table row selection mode.
// Loaded on demand by edit-tools-loader.js alongside edit-tools.js.
(function () {
  var BULK_UPDATE_DIALOG_ID = "bulk-update-dialog";
  var BULK_DELETE_DIALOG_ID = "bulk-delete-dialog";
  var BULK_UNDO_DIALOG_ID = "bulk-undo-dialog";
  var PREVIEW_DEBOUNCE_MS = 240;

  var dialogState = null;
  var deleteDialogState = null;
  var undoDialogState = null;
  var selectionState = {
    active: false,
    selected: new Set(),
    lastClickedIndex: null,
    manager: null,
  };
  var columnSuggestionsCache = {};

  function bulkConfig() {
    return tablePageData().bulkUpdate || null;
  }

  function bulkDeleteConfig() {
    return tablePageData().bulkDelete || null;
  }

  function bulkUndoEntry() {
    return tablePageData().bulkUndo || null;
  }

  function syncToolbarUndoButton(undoEntry) {
    if (window._datasetteTableData) {
      window._datasetteTableData.bulkUndo = undoEntry || null;
    }
    var btn = document.querySelector('button[data-table-action="bulk-undo"]');
    if (!btn) {
      return;
    }
    window.datasetteEditToolsLoader.updateUndoTitle(btn);
    if (!undoEntry) {
      btn.hidden = true;
      return;
    }
    btn.hidden = false;
    var label = btn.querySelector(".table-bulk-undo-label");
    if (label) {
      label.textContent = "Undo last bulk " + (undoEntry.action || "update");
    }
  }

  function formatNumber(n) {
    if (typeof n !== "number" || isNaN(n)) {
      return "0";
    }
    return n.toLocaleString();
  }

  function pluralize(count, singular, plural) {
    return (
      formatNumber(count) +
      " " +
      (count === 1 ? singular : plural || singular + "s")
    );
  }

  function currentFilterQueryString() {
    return location.search ? location.search.slice(1) : "";
  }

  function valueDisplayText(val) {
    if (val === null || typeof val === "undefined") {
      return null;
    }
    if (typeof val === "object" && val.$base64) {
      return "<binary>";
    }
    return String(val);
  }

  function renderValueBadge(val, className) {
    if (val === null || typeof val === "undefined") {
      return _E("span", {
        class: "bu-val-null" + (className ? " " + className : ""),
        text: "NULL",
      });
    }
    var text = valueDisplayText(val);
    if (text === "") {
      return _E("span", {
        class: "bu-val-empty" + (className ? " " + className : ""),
        text: "(empty)",
      });
    }
    return _E("span", { class: className || "", text: text });
  }

  // Highlight character-level differences for text transforms (find/replace, trim, prefix, suffix)
  function renderHighlightedStringDiff(oldStr, newStr) {
    var prefixLen = 0;
    var maxPrefix = Math.min(oldStr.length, newStr.length);
    while (prefixLen < maxPrefix && oldStr[prefixLen] === newStr[prefixLen]) {
      prefixLen += 1;
    }
    var suffixLen = 0;
    var maxSuffix = Math.min(
      oldStr.length - prefixLen,
      newStr.length - prefixLen,
    );
    while (
      suffixLen < maxSuffix &&
      oldStr[oldStr.length - 1 - suffixLen] ===
        newStr[newStr.length - 1 - suffixLen]
    ) {
      suffixLen += 1;
    }
    var oldMid = oldStr.slice(prefixLen, oldStr.length - suffixLen);
    var newMid = newStr.slice(prefixLen, newStr.length - suffixLen);
    var prefix = oldStr.slice(0, prefixLen);
    var suffix = suffixLen ? oldStr.slice(oldStr.length - suffixLen) : "";

    var wrap = _E("div", { class: "bu-inline-diff" });
    if (prefix) {
      wrap.appendChild(document.createTextNode(prefix));
    }
    if (oldMid) {
      wrap.appendChild(_E("del", { class: "bu-diff-del", text: oldMid }));
    }
    if (newMid) {
      wrap.appendChild(_E("ins", { class: "bu-diff-ins", text: newMid }));
    }
    if (suffix) {
      wrap.appendChild(document.createTextNode(suffix));
    }
    return wrap;
  }

  function renderCellDiff(cell, opInfo) {
    if (!cell.changed) {
      var unchanged = _E("div", { class: "bu-cell-unchanged" });
      unchanged.appendChild(renderValueBadge(cell.old));
      return unchanged;
    }
    var oldStr = valueDisplayText(cell.old);
    var newStr = valueDisplayText(cell.new);
    var opType = typeof opInfo === "string" ? opInfo : opInfo && opInfo.op;
    var convName =
      opInfo && typeof opInfo === "object" ? opInfo.converter : null;
    var useInlineDiff =
      opType === "find_replace" ||
      opType === "trim" ||
      opType === "prefix" ||
      opType === "suffix" ||
      (opType === "convert" &&
        (convName === "trim" ||
          convName === "collapse_whitespace" ||
          convName === "regex_replace" ||
          convName === "strip_html"));
    if (
      oldStr !== null &&
      newStr !== null &&
      oldStr.length <= 240 &&
      newStr.length <= 240 &&
      useInlineDiff
    ) {
      return renderHighlightedStringDiff(oldStr, newStr);
    }

    var wrap = _E("div", { class: "bu-diff-pair" });
    var oldEl = _E("span", { class: "bu-diff-old" });
    oldEl.appendChild(renderValueBadge(cell.old));
    var arrow = _E("span", {
      class: "bu-diff-arrow",
      attrs: { "aria-hidden": "true" },
      text: "→",
    });
    var newEl = _E("span", { class: "bu-diff-new" });
    newEl.appendChild(renderValueBadge(cell.new));
    wrap.appendChild(oldEl);
    wrap.appendChild(arrow);
    wrap.appendChild(newEl);
    return wrap;
  }

  // =========================================================================
  // Table Row Selection Mode
  // =========================================================================

  function tableRowsWithKeys() {
    return Array.prototype.slice.call(
      document.querySelectorAll("table.rows-and-columns tbody tr[data-row]"),
    );
  }

  function getSelectionBar() {
    return document.querySelector(".bulk-select-bar");
  }

  function updateSelectionToggleButtons() {
    var buttons = document.querySelectorAll(
      'button[data-table-action="toggle-select-rows"]',
    );
    buttons.forEach(function (btn) {
      btn.setAttribute(
        "aria-pressed",
        selectionState.active ? "true" : "false",
      );
      btn.classList.toggle("is-active", selectionState.active);
      var label = btn.querySelector("span");
      if (label) {
        label.textContent = selectionState.active
          ? "Done selecting"
          : "Select rows";
      }
    });
  }

  function syncRowCheckboxes() {
    var rows = tableRowsWithKeys();
    var checkedCount = 0;
    rows.forEach(function (tr) {
      var key = tr.getAttribute("data-row");
      var isSelected = selectionState.selected.has(key);
      if (isSelected) {
        checkedCount += 1;
      }
      tr.classList.toggle("is-bulk-selected", isSelected);
      var cb = tr.querySelector(".bu-row-checkbox");
      if (cb) {
        cb.checked = isSelected;
      }
    });
    var headerCb = document.querySelector(
      "table.rows-and-columns thead .bu-select-all-checkbox",
    );
    if (headerCb) {
      headerCb.checked = rows.length > 0 && checkedCount === rows.length;
      headerCb.indeterminate = checkedCount > 0 && checkedCount < rows.length;
    }
    renderSelectionBar(rows.length, checkedCount);
  }

  function renderSelectionBar(pageRowCount, pageCheckedCount) {
    var bar = getSelectionBar();
    if (!bar) {
      return;
    }
    if (!selectionState.active && selectionState.selected.size === 0) {
      bar.hidden = true;
      bar.textContent = "";
      return;
    }
    var config = bulkConfig() || bulkDeleteConfig();
    var canBulkUpdate = !!bulkConfig();
    var canBulkDelete = !!bulkDeleteConfig();
    var selectedCount = selectionState.selected.size;
    bar.hidden = false;
    bar.textContent = "";

    var info = _E("div", { class: "bu-select-bar-info" });
    if (selectedCount === 0) {
      info.appendChild(
        _E("span", {
          class: "bu-select-bar-hint",
          text: "Click checkboxes to select rows (Shift+click for a range).",
        }),
      );
    } else {
      info.appendChild(
        _E("strong", {
          class: "bu-select-bar-count",
          text: pluralize(selectedCount, "row") + " selected",
        }),
      );
      var totalCount =
        config && typeof config.rowCount === "number" ? config.rowCount : null;
      var hasMoreMatching =
        pageRowCount > 0 &&
        pageCheckedCount === pageRowCount &&
        ((totalCount !== null && totalCount > pageRowCount) ||
          !!document.querySelector(".page-position-next"));
      if (hasMoreMatching && canBulkUpdate) {
        var allLabel =
          totalCount !== null
            ? "Update all " +
              formatNumber(totalCount) +
              " matching rows instead"
            : "Update all matching rows across all pages instead";
        var switchAllBtn = _E("button", {
          type: "button",
          class: "bu-select-bar-link",
          text: allLabel,
          on: {
            click: function () {
              openBulkUpdateDialog(switchAllBtn, selectionState.manager, {
                forceScopeMode: "filter",
              });
            },
          },
        });
        info.appendChild(switchAllBtn);
      }
    }

    var actions = _E("div", { class: "bu-select-bar-actions" });
    if (canBulkUpdate) {
      var updateBtn = _E("button", {
        type: "button",
        class: "modal-btn modal-btn-primary bu-select-bar-update",
        disabled: selectedCount === 0,
        text:
          selectedCount > 0
            ? "Bulk update " + pluralize(selectedCount, "row") + "…"
            : "Bulk update selected…",
        on: {
          click: function () {
            openBulkUpdateDialog(updateBtn, selectionState.manager, {
              forceScopeMode: "pks",
            });
          },
        },
      });
      actions.appendChild(updateBtn);
    }

    if (canBulkDelete) {
      var deleteBtn = _E("button", {
        type: "button",
        class: "modal-btn modal-btn-danger bu-select-bar-delete",
        disabled: selectedCount === 0,
        text:
          selectedCount > 0
            ? "Bulk delete " + pluralize(selectedCount, "row") + "…"
            : "Bulk delete selected…",
        on: {
          click: function () {
            openBulkDeleteDialog(deleteBtn, selectionState.manager, {
              forceScopeMode: "pks",
            });
          },
        },
      });
      actions.appendChild(deleteBtn);
    }

    if (selectedCount > 0) {
      actions.appendChild(
        _E("button", {
          type: "button",
          class: "modal-btn modal-btn-ghost bu-select-bar-clear",
          text: "Clear",
          on: {
            click: function () {
              selectionState.selected.clear();
              selectionState.lastClickedIndex = null;
              syncRowCheckboxes();
            },
          },
        }),
      );
    }

    actions.appendChild(
      _E("button", {
        type: "button",
        class: "modal-btn modal-btn-ghost bu-select-bar-done",
        text: "Done",
        on: {
          click: function () {
            disableRowSelection();
          },
        },
      }),
    );

    bar.appendChild(info);
    bar.appendChild(actions);
  }

  function injectSelectionColumn() {
    var table = document.querySelector("table.rows-and-columns");
    if (!table) {
      return;
    }
    table.classList.add("is-bulk-selecting");

    var headerRow = table.querySelector("thead tr");
    if (headerRow && !headerRow.querySelector("th.bu-select-col")) {
      var selectAllCb = _E("input", {
        type: "checkbox",
        class: "bu-select-all-checkbox",
        attrs: { "aria-label": "Select all rows on this page" },
        on: {
          change: function () {
            var rows = tableRowsWithKeys();
            rows.forEach(function (tr) {
              var key = tr.getAttribute("data-row");
              if (selectAllCb.checked) {
                selectionState.selected.add(key);
              } else {
                selectionState.selected.delete(key);
              }
            });
            selectionState.lastClickedIndex = null;
            syncRowCheckboxes();
          },
        },
      });
      var th = _E(
        "th",
        { class: "bu-select-col", attrs: { scope: "col" } },
        selectAllCb,
      );
      headerRow.insertBefore(th, headerRow.firstChild);
    }

    var rows = tableRowsWithKeys();
    rows.forEach(function (tr, idx) {
      if (tr.querySelector("td.bu-select-col")) {
        return;
      }
      var key = tr.getAttribute("data-row");
      var display = rowDisplayLabel(tr) || key;
      var cb = _E("input", {
        type: "checkbox",
        class: "bu-row-checkbox",
        attrs: { "aria-label": "Select row " + display },
        on: {
          click: function (ev) {
            var currentRows = tableRowsWithKeys();
            var currentIdx = currentRows.indexOf(tr);
            var targetChecked = cb.checked;
            if (
              ev.shiftKey &&
              selectionState.lastClickedIndex !== null &&
              currentIdx !== -1
            ) {
              var start = Math.min(selectionState.lastClickedIndex, currentIdx);
              var end = Math.max(selectionState.lastClickedIndex, currentIdx);
              for (var i = start; i <= end; i += 1) {
                var rKey = currentRows[i].getAttribute("data-row");
                if (targetChecked) {
                  selectionState.selected.add(rKey);
                } else {
                  selectionState.selected.delete(rKey);
                }
              }
            } else {
              if (targetChecked) {
                selectionState.selected.add(key);
              } else {
                selectionState.selected.delete(key);
              }
            }
            selectionState.lastClickedIndex = currentIdx;
            syncRowCheckboxes();
          },
        },
      });
      var td = _E("td", { class: "bu-select-col" }, cb);
      tr.insertBefore(td, tr.firstChild);
    });

    syncRowCheckboxes();
  }

  function removeSelectionColumn() {
    var table = document.querySelector("table.rows-and-columns");
    if (!table) {
      return;
    }
    table.classList.remove("is-bulk-selecting");
    table.querySelectorAll(".bu-select-col").forEach(function (el) {
      el.remove();
    });
    table.querySelectorAll("tr.is-bulk-selected").forEach(function (tr) {
      tr.classList.remove("is-bulk-selected");
    });
  }

  function enableRowSelection(manager) {
    selectionState.active = true;
    selectionState.manager = manager || selectionState.manager;
    injectSelectionColumn();
    updateSelectionToggleButtons();
  }

  function disableRowSelection() {
    selectionState.active = false;
    selectionState.selected.clear();
    selectionState.lastClickedIndex = null;
    removeSelectionColumn();
    renderSelectionBar(0, 0);
    updateSelectionToggleButtons();
  }

  function toggleBulkRowSelection(button, manager) {
    if (selectionState.active) {
      disableRowSelection();
    } else {
      enableRowSelection(manager);
    }
  }

  // =========================================================================
  // Operation Model & Helpers
  // =========================================================================

  var nextOpId = 1;

  function columnByName(config, name) {
    return (config.columns || []).find(function (c) {
      return c.name === name;
    });
  }

  function converterByName(config, name) {
    return ((config && config.converters) || []).find(function (c) {
      return c.name === name;
    });
  }

  function defaultConverterOptions(conv) {
    var opts = {};
    ((conv && conv.options) || []).forEach(function (optDef) {
      opts[optDef.name] = optDef.default;
    });
    return opts;
  }

  function defaultOpForColumn(col) {
    return {
      id: nextOpId++,
      column: col.name,
      op: "set",
      value: "",
      find: "",
      replace: "",
      side: "both",
      apply_to_null: false,
      operator: "add",
      mathValue: "1",
      round: "",
      source_column: "",
      template: "",
      expression: "",
      converter: "",
      converterOptions: {},
      on_error: "keep",
      // Map distinct values state
      distinctLoaded: false,
      distinctLoading: false,
      distinctError: null,
      distinctTruncated: false,
      distinctValues: [],
      mapTargets: {}, // key -> { to: string, to_is_null: bool, modified: bool }
      else_mode: "keep",
      else_value: "",
    };
  }

  function distinctEntryKey(entry) {
    if (entry.is_null) {
      return "__NULL__";
    }
    return "V:" + String(entry.value);
  }

  function serializeOperation(op, config) {
    var col = columnByName(config, op.column);
    if (!col) {
      return null;
    }
    if (op.op === "set") {
      return { column: op.column, op: "set", value: op.value };
    }
    if (op.op === "set_null") {
      return { column: op.column, op: "set_null" };
    }
    if (op.op === "fill_empty") {
      return { column: op.column, op: "fill_empty", value: op.value };
    }
    if (op.op === "find_replace") {
      if (!op.find) {
        return { _incomplete: "Enter text to find for " + op.column };
      }
      return {
        column: op.column,
        op: "find_replace",
        find: op.find,
        replace: op.replace || "",
      };
    }
    if (op.op === "trim") {
      return { column: op.column, op: "trim", side: op.side || "both" };
    }
    if (op.op === "lower" || op.op === "upper") {
      return { column: op.column, op: op.op };
    }
    if (op.op === "prefix" || op.op === "suffix") {
      return {
        column: op.column,
        op: op.op,
        value: op.value || "",
        apply_to_null: !!op.apply_to_null,
      };
    }
    if (op.op === "math") {
      var payload = {
        column: op.column,
        op: "math",
        operator: op.operator || "add",
      };
      if (op.operator !== "round") {
        if (String(op.mathValue).trim() === "") {
          return { _incomplete: "Enter a number for " + op.column };
        }
        payload.value = op.mathValue;
      }
      if (String(op.round).trim() !== "") {
        payload.round = op.round;
      }
      return payload;
    }
    if (op.op === "copy_column") {
      if (!op.source_column) {
        return { _incomplete: "Choose a source column for " + op.column };
      }
      return {
        column: op.column,
        op: "copy_column",
        source_column: op.source_column,
      };
    }
    if (op.op === "template") {
      if (!op.template) {
        return { _incomplete: "Enter a template for " + op.column };
      }
      return { column: op.column, op: "template", template: op.template };
    }
    if (op.op === "map_values") {
      if (!op.distinctLoaded || op.distinctLoading || op.distinctError) {
        return { _incomplete: op.distinctError || "Loading distinct values…" };
      }
      var entries = [];
      (op.distinctValues || []).forEach(function (dv) {
        var key = distinctEntryKey(dv);
        var mapping = op.mapTargets[key];
        if (!mapping || !mapping.modified) {
          return;
        }
        entries.push({
          from: dv.is_null ? null : dv.value,
          from_is_null: !!dv.is_null,
          to: mapping.to_is_null ? null : mapping.to,
          to_is_null: !!mapping.to_is_null,
        });
      });
      var mapPayload = {
        column: op.column,
        op: "map_values",
        entries: entries,
        else_mode: op.else_mode || "keep",
      };
      if (op.else_mode === "value") {
        mapPayload.else_value = op.else_value || "";
      }
      return mapPayload;
    }
    if (op.op === "convert") {
      var conv = converterByName(config, op.converter);
      if (!conv) {
        return { _incomplete: "Choose a conversion function for " + op.column };
      }
      var convOpts = Object.assign(
        defaultConverterOptions(conv),
        op.converterOptions || {},
      );
      if (conv.name === "regex_replace" && !String(convOpts.pattern || "")) {
        return { _incomplete: "Enter a regex pattern for " + op.column };
      }
      if (
        conv.name === "split_to_json_array" &&
        !String(convOpts.delimiter || "")
      ) {
        return { _incomplete: "Enter a delimiter for " + op.column };
      }
      return {
        column: op.column,
        op: "convert",
        converter: conv.name,
        options: convOpts,
        on_error: op.on_error || "keep",
      };
    }
    if (op.op === "sql") {
      if (!String(op.expression || "").trim()) {
        return { _incomplete: "Enter a SQL expression for " + op.column };
      }
      return {
        column: op.column,
        op: "sql",
        expression: op.expression.trim(),
      };
    }
    return null;
  }

  function stateSelectedPks(state) {
    if (state && Array.isArray(state.pks) && state.pks.length) {
      return state.pks.slice();
    }
    return Array.from(selectionState.selected);
  }

  function currentScopePayload(state) {
    if (state.scopeMode === "pks") {
      return {
        mode: "pks",
        pks: stateSelectedPks(state),
      };
    }
    return {
      mode: "filter",
      query_string: currentFilterQueryString(),
    };
  }

  function hydrateOperation(rawOp, config) {
    if (!rawOp || typeof rawOp !== "object") {
      return { warning: "Ignored an invalid operation item." };
    }
    var col = columnByName(config, rawOp.column);
    if (!col) {
      return {
        warning:
          "Skipped operation on " +
          JSON.stringify(rawOp.column || "") +
          " (not an editable column in " +
          config.tableName +
          ").",
      };
    }
    var op = defaultOpForColumn(col);
    var otherCol = (config.allColumns || []).find(function (c) {
      return c !== col.name;
    });
    if (otherCol) {
      op.source_column = otherCol;
    }
    var opName = rawOp.op || "set";
    if (opName === "set" || opName === "fill_empty") {
      op.op = opName;
      op.value =
        rawOp.value === null || typeof rawOp.value === "undefined"
          ? ""
          : String(rawOp.value);
      return { op: op };
    }
    if (opName === "set_null") {
      op.op = "set_null";
      return { op: op };
    }
    if (opName === "find_replace") {
      op.op = "find_replace";
      op.find = rawOp.find ? String(rawOp.find) : "";
      op.replace = rawOp.replace ? String(rawOp.replace) : "";
      return { op: op };
    }
    if (opName === "prefix" || opName === "suffix") {
      op.op = opName;
      op.value = rawOp.value ? String(rawOp.value) : "";
      op.apply_to_null = !!rawOp.apply_to_null;
      return { op: op };
    }
    if (opName === "math") {
      op.op = "math";
      op.operator = rawOp.operator || "add";
      op.mathValue =
        rawOp.value === null || typeof rawOp.value === "undefined"
          ? ""
          : String(rawOp.value);
      op.round =
        rawOp.round === null || typeof rawOp.round === "undefined"
          ? ""
          : String(rawOp.round);
      return { op: op };
    }
    if (opName === "copy_column") {
      op.op = "copy_column";
      if (
        rawOp.source_column &&
        (config.allColumns || []).indexOf(rawOp.source_column) !== -1
      ) {
        op.source_column = rawOp.source_column;
      }
      return { op: op };
    }
    if (opName === "template") {
      op.op = "template";
      op.template = rawOp.template ? String(rawOp.template) : "";
      return { op: op };
    }
    if (opName === "map_values") {
      op.op = "map_values";
      op.else_mode = rawOp.else_mode || "keep";
      op.else_value = rawOp.else_value ? String(rawOp.else_value) : "";
      (rawOp.entries || []).forEach(function (entry) {
        if (!entry || typeof entry !== "object") {
          return;
        }
        var fromIsNull = !!entry.from_is_null || entry.from === null;
        var toIsNull = !!entry.to_is_null || entry.to === null;
        var key = fromIsNull ? "__NULL__" : "V:" + String(entry.from);
        op.mapTargets[key] = {
          to: toIsNull ? "" : String(entry.to || ""),
          to_is_null: toIsNull,
          modified: true,
        };
      });
      return { op: op };
    }
    if (opName === "trim" || opName === "lower" || opName === "upper") {
      var legacyConv = converterByName(config, opName);
      if (legacyConv) {
        op.op = "convert";
        op.converter = legacyConv.name;
        op.converterOptions = defaultConverterOptions(legacyConv);
        if (opName === "trim" && rawOp.side) {
          op.converterOptions.side = rawOp.side;
        }
        return { op: op };
      }
      op.op = opName;
      if (opName === "trim" && rawOp.side) {
        op.side = rawOp.side;
      }
      return { op: op };
    }
    if (opName === "convert") {
      var conv = converterByName(config, rawOp.converter);
      if (!conv) {
        return {
          warning:
            "Unknown converter " +
            JSON.stringify(rawOp.converter || "") +
            " for column " +
            col.name +
            ".",
        };
      }
      op.op = "convert";
      op.converter = conv.name;
      op.converterOptions = Object.assign(
        defaultConverterOptions(conv),
        rawOp.options || {},
      );
      op.on_error =
        rawOp.on_error === "null" || rawOp.on_error === "fail"
          ? rawOp.on_error
          : "keep";
      return { op: op };
    }
    if (opName === "sql") {
      if (!config.canSql) {
        return {
          warning:
            "Skipped SQL expression on " +
            col.name +
            " (execute-write-sql permission is required).",
        };
      }
      op.op = "sql";
      op.expression = rawOp.expression ? String(rawOp.expression) : "";
      return { op: op };
    }
    return {
      warning:
        "Unsupported operation " +
        JSON.stringify(opName) +
        " on column " +
        col.name +
        ".",
    };
  }

  async function fetchColumnSuggestions(config, columnName) {
    var cacheKey =
      config.tableName + ":" + columnName + ":" + currentFilterQueryString();
    if (columnSuggestionsCache[cacheKey]) {
      return columnSuggestionsCache[cacheKey];
    }
    var url = new URL(config.columnValuesPath, location.href);
    url.search = location.search;
    url.searchParams.set("column", columnName);
    try {
      var resp = await fetch(url.toString(), {
        headers: { Accept: "application/json" },
      });
      if (!resp.ok) {
        return [];
      }
      var data = await resp.json();
      var values = (data && data.values) || [];
      columnSuggestionsCache[cacheKey] = values;
      return values;
    } catch (_err) {
      return [];
    }
  }

  async function loadDistinctValuesForOp(state, op) {
    var config = state.config;
    var request = {};
    op.distinctRequest = request;
    op.distinctLoading = true;
    op.distinctError = null;
    renderOperations(state);

    try {
      var resp = await fetch(config.distinctPath, {
        method: "POST",
        headers: {
          "Content-Type": "application/json",
          Accept: "application/json",
        },
        body: JSON.stringify({
          column: op.column,
          scope: currentScopePayload(state),
          limit: 60,
        }),
      });
      var data = await resp.json().catch(function () {
        return null;
      });
      if (op.distinctRequest !== request || !state.operations.includes(op)) {
        return;
      }
      if (!resp.ok || !data || data.ok === false) {
        throw rowMutationRequestError(resp, data);
      }
      op.distinctValues = data.values || [];
      op.distinctTruncated = !!data.truncated;
      op.distinctLoaded = true;
      op.distinctLoading = false;
      // Preserve any existing targets for matching keys
      var nextTargets = {};
      op.distinctValues.forEach(function (dv) {
        var key = distinctEntryKey(dv);
        if (op.mapTargets[key]) {
          nextTargets[key] = op.mapTargets[key];
        } else {
          nextTargets[key] = {
            to: dv.is_null ? "" : String(dv.value),
            to_is_null: !!dv.is_null,
            modified: false,
          };
        }
      });
      op.mapTargets = nextTargets;
    } catch (err) {
      if (op.distinctRequest !== request || !state.operations.includes(op)) {
        return;
      }
      op.distinctLoading = false;
      op.distinctError = err.message || "Could not load distinct values";
    }
    if (op.op === "map_values" && state.dialog.open) {
      renderOperations(state);
      schedulePreview(state, true);
    }
  }

  // OpenRefine-inspired smart clustering: group values differing only by case/whitespace
  // and map them to the most frequent trimmed spelling.
  function normalizeDistinctVariants(op) {
    var groups = {};
    (op.distinctValues || []).forEach(function (dv) {
      if (dv.is_null) {
        return;
      }
      var raw = String(dv.value);
      var norm = raw.trim().replace(/\s+/g, " ").toLowerCase();
      if (!norm) {
        return;
      }
      if (!groups[norm]) {
        groups[norm] = [];
      }
      groups[norm].push(dv);
    });

    var mappedCount = 0;
    Object.keys(groups).forEach(function (norm) {
      var items = groups[norm];
      // Pick highest-count item (already sorted desc by count) and trim it
      var canonical = String(items[0].value).trim().replace(/\s+/g, " ");
      items.forEach(function (dv) {
        var raw = String(dv.value);
        if (raw !== canonical) {
          var key = distinctEntryKey(dv);
          op.mapTargets[key] = {
            to: canonical,
            to_is_null: false,
            modified: true,
          };
          mappedCount += 1;
        }
      });
    });
    return mappedCount;
  }

  // =========================================================================
  // Bulk Update Studio Modal
  // =========================================================================

  function ensureDialog(manager) {
    if (dialogState) {
      dialogState.manager = manager;
      return dialogState;
    }
    var modal = DatasetteModal.create();
    var dialog = modal.dialog;
    dialog.id = BULK_UPDATE_DIALOG_ID;
    dialog.className = "bulk-update-dialog";
    dialog.setAttribute("aria-labelledby", "bulk-update-title");
    dialog.innerHTML = `
      <div class="modal-header bu-header">
        <div class="bu-header-title-wrap">
          <h2 class="modal-title" id="bulk-update-title">Bulk update</h2>
          <span class="modal-meta bu-table-meta"></span>
        </div>
        <button type="button" class="bu-close-btn" aria-label="Close">
          <svg aria-hidden="true" width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M18 6 6 18"/><path d="m6 6 12 12"/></svg>
        </button>
      </div>
      <div class="bu-proposal-banner" hidden></div>
      <div class="bu-scope-strip"></div>
      <div class="bu-workbench">
        <div class="bu-builder-pane">
          <div class="bu-pane-header">
            <h3 class="bu-pane-title">Changes to apply</h3>
            <button type="button" class="bu-add-op-btn">+ Add another</button>
          </div>
          <div class="bu-op-list"></div>
          <p class="bu-builder-error" role="alert" hidden></p>
        </div>
        <div class="bu-preview-pane">
          <div class="bu-impact-bar"></div>
          <div class="bu-alerts" aria-live="polite"></div>
          <div class="bu-preview-toolbar">
            <div class="bu-preview-tabs" role="tablist">
              <button type="button" class="bu-tab is-active" role="tab" aria-selected="true" data-bu-tab="diff">Diff preview</button>
              <button type="button" class="bu-tab" role="tab" aria-selected="false" data-bu-tab="sql">Generated SQL</button>
              <button type="button" class="bu-tab" role="tab" aria-selected="false" data-bu-tab="history">Audit log</button>
            </div>
            <label class="bu-changed-only-toggle">
              <input type="checkbox" class="bu-changed-only-checkbox" checked>
              <span>Changed rows only</span>
            </label>
          </div>
          <div class="bu-preview-content">
            <div class="bu-diff-panel" role="tabpanel"></div>
            <div class="bu-sql-panel" role="tabpanel" hidden></div>
            <div class="bu-history-panel" role="tabpanel" hidden></div>
          </div>
        </div>
      </div>
      <div class="modal-footer bu-footer">
        <div class="bu-footer-left">
          <label class="bu-confirm-all-wrap" hidden>
            <input type="checkbox" class="bu-confirm-all-checkbox">
            <span class="bu-confirm-all-label"></span>
          </label>
          <span class="bu-undo-hint" hidden></span>
        </div>
        <div class="bu-footer-actions">
          <button type="button" class="modal-btn modal-btn-ghost bu-cancel-btn">Cancel</button>
          <button type="button" class="modal-btn modal-btn-primary bu-submit-btn" disabled>Update rows</button>
        </div>
      </div>
    `;
    document.body.appendChild(modal);

    dialogState = {
      modal: modal,
      dialog: dialog,
      manager: manager,
      config: null,
      scopeMode: "filter", // "filter" | "pks"
      pks: null,
      operations: [],
      activeTab: "diff",
      changedOnly: true,
      previewTimer: null,
      previewSeq: 0,
      previewLoading: false,
      previewData: null,
      previewError: null,
      isSubmitting: false,
      // Elements
      titleEl: dialog.querySelector("#bulk-update-title"),
      tableMeta: dialog.querySelector(".bu-table-meta"),
      proposalBanner: dialog.querySelector(".bu-proposal-banner"),
      closeBtn: dialog.querySelector(".bu-close-btn"),
      scopeStrip: dialog.querySelector(".bu-scope-strip"),
      opList: dialog.querySelector(".bu-op-list"),
      addOpBtn: dialog.querySelector(".bu-add-op-btn"),
      builderError: dialog.querySelector(".bu-builder-error"),
      impactBar: dialog.querySelector(".bu-impact-bar"),
      alerts: dialog.querySelector(".bu-alerts"),
      tabs: dialog.querySelectorAll(".bu-tab"),
      changedOnlyToggle: dialog.querySelector(".bu-changed-only-toggle"),
      changedOnlyCheckbox: dialog.querySelector(".bu-changed-only-checkbox"),
      diffPanel: dialog.querySelector(".bu-diff-panel"),
      sqlPanel: dialog.querySelector(".bu-sql-panel"),
      historyPanel: dialog.querySelector(".bu-history-panel"),
      confirmAllWrap: dialog.querySelector(".bu-confirm-all-wrap"),
      confirmAllCheckbox: dialog.querySelector(".bu-confirm-all-checkbox"),
      confirmAllLabel: dialog.querySelector(".bu-confirm-all-label"),
      undoHint: dialog.querySelector(".bu-undo-hint"),
      cancelBtn: dialog.querySelector(".bu-cancel-btn"),
      submitBtn: dialog.querySelector(".bu-submit-btn"),
    };

    dialogState.closeBtn.addEventListener("click", function () {
      modal.requestClose("cancel");
    });
    dialogState.cancelBtn.addEventListener("click", function () {
      modal.requestClose("cancel");
    });
    dialogState.addOpBtn.addEventListener("click", function () {
      addOperationCard(dialogState);
    });
    dialogState.tabs.forEach(function (tab) {
      tab.addEventListener("click", function () {
        setActiveTab(dialogState, tab.getAttribute("data-bu-tab"));
      });
    });
    dialogState.changedOnlyCheckbox.addEventListener("change", function () {
      dialogState.changedOnly = dialogState.changedOnlyCheckbox.checked;
      schedulePreview(dialogState, true);
    });
    dialogState.confirmAllCheckbox.addEventListener("change", function () {
      updateSubmitButton(dialogState);
    });
    dialogState.submitBtn.addEventListener("click", function () {
      submitBulkUpdate(dialogState);
    });
    dialog.addEventListener("close", function () {
      clearTimeout(dialogState.previewTimer);
      dialogState.previewSeq++;
      dialogState.isSubmitting = false;
      dialogState.modal.busy = false;
    });

    return dialogState;
  }

  function setActiveTab(state, tabName) {
    state.activeTab = tabName;
    state.tabs.forEach(function (tab) {
      var active = tab.getAttribute("data-bu-tab") === tabName;
      tab.classList.toggle("is-active", active);
      tab.setAttribute("aria-selected", active ? "true" : "false");
    });
    state.diffPanel.hidden = tabName !== "diff";
    state.sqlPanel.hidden = tabName !== "sql";
    state.historyPanel.hidden = tabName !== "history";
    state.changedOnlyToggle.hidden = tabName !== "diff";
    if (tabName === "history") {
      loadHistoryPanel(state);
    }
  }

  function formatRemainingTime(isoStr) {
    if (!isoStr) {
      return "never expires";
    }
    var ms = Date.parse(isoStr) - Date.now();
    if (isNaN(ms) || ms <= 0) {
      return "expiring soon";
    }
    var mins = Math.max(1, Math.ceil(ms / 60000));
    if (mins >= 60 * 24) {
      var days = Math.floor(mins / (60 * 24));
      var remHours = Math.floor((mins % (60 * 24)) / 60);
      return (
        "expires in " + days + "d" + (remHours ? " " + remHours + "h" : "")
      );
    }
    if (mins >= 60) {
      var hours = Math.floor(mins / 60);
      var remMins = mins % 60;
      return "expires in " + hours + "h" + (remMins ? " " + remMins + "m" : "");
    }
    return mins === 1 ? "expires in 1 min" : "expires in " + mins + " mins";
  }

  async function loadHistoryPanel(state) {
    var config = state.config;
    var panel = state.historyPanel;
    if (!config || !config.historyPath) {
      return;
    }
    panel.textContent = "";
    panel.appendChild(
      _E("div", { class: "bu-empty-preview", text: "Loading audit log…" }),
    );
    try {
      var resp = await fetch(config.historyPath, {
        headers: { Accept: "application/json" },
      });
      var data = await resp.json().catch(function () {
        return null;
      });
      if (!resp.ok || !data || data.ok === false) {
        throw rowMutationRequestError(resp, data);
      }
      renderHistoryPanel(state, data);
    } catch (err) {
      panel.textContent = "";
      panel.appendChild(
        _E("div", {
          class: "bu-alert bu-alert-error",
          text: err.message || "Could not load audit log",
        }),
      );
    }
  }

  function historyActionLabel(action) {
    if (action === "delete") return "Delete";
    if (action === "undo_update") return "Undo update";
    if (action === "undo_delete") return "Undo delete";
    return "Update";
  }

  function renderHistoryPanelInto(panel, config, data, onUndone) {
    panel.textContent = "";

    var header = _E("div", { class: "bu-history-header" });
    header.appendChild(
      _E("span", {
        class: "bu-sql-caption",
        text: "Undo backups expire after 1 hour",
      }),
    );
    if (data.audit_log_url) {
      header.appendChild(
        _E("a", {
          class: "bu-history-table-link",
          href: data.audit_log_url,
          text: "Browse audit log →",
        }),
      );
    }
    panel.appendChild(header);

    var entries = (data && data.entries) || [];
    if (!entries.length) {
      panel.appendChild(
        _E("div", {
          class: "bu-empty-preview",
          text:
            "No bulk operations have been executed on " +
            config.tableName +
            " yet.",
        }),
      );
      return;
    }

    var list = _E("div", { class: "bu-history-list" });
    entries.forEach(function (entry) {
      var action = entry.action || "update";
      var isUndoEntry = action === "undo_update" || action === "undo_delete";
      var item = _E("div", { class: "bu-history-item" });

      var top = _E("div", { class: "bu-history-item-top" });
      var meta = _E("div", { class: "bu-history-meta" });
      var heading = _E("div", { class: "bu-history-heading" });
      heading.appendChild(
        _E("span", {
          class: "bu-action-pill bu-action-pill-" + action,
          text: historyActionLabel(action),
        }),
      );
      var colSummary =
        action === "delete" || action === "undo_delete"
          ? ""
          : entry.columns && entry.columns.length
            ? " (" + entry.columns.join(", ") + ")"
            : "";
      heading.appendChild(
        _E("strong", {
          text:
            "#" +
            entry.id +
            " · " +
            pluralize(entry.row_count, "row") +
            colSummary,
        }),
      );
      meta.appendChild(heading);

      var subParts = [entry.created_at];
      if (entry.actor_id) {
        subParts.push("by " + entry.actor_id);
      }
      if (entry.scope_description) {
        subParts.push(entry.scope_description);
      }
      meta.appendChild(
        _E("div", { class: "bu-history-sub", text: subParts.join(" · ") }),
      );
      top.appendChild(meta);

      var controls = _E("div", { class: "bu-history-controls" });
      if (!isUndoEntry && entry.undo_available && entry.undo_table) {
        if (entry.undo_table_url) {
          controls.appendChild(
            _E("a", {
              class: "bu-history-backup-link",
              href: entry.undo_table_url,
              text: entry.undo_table,
              attrs: {
                title:
                  "Inspect backup table (" +
                  formatRemainingTime(entry.expires_at) +
                  ")",
              },
            }),
          );
        }
        var undoBtn = _E("button", {
          type: "button",
          class: "bu-status-btn bu-status-btn-undo",
          text: "Undo",
          attrs: { title: formatRemainingTime(entry.expires_at) },
          on: {
            click: quickUndo(config.undoPath, entry.id, action, onUndone),
          },
        });
        controls.appendChild(undoBtn);
      } else if (!isUndoEntry && entry.blocked_by_id) {
        if (entry.undo_table_url && entry.undo_table) {
          controls.appendChild(
            _E("a", {
              class: "bu-history-backup-link",
              href: entry.undo_table_url,
              text: entry.undo_table,
            }),
          );
        }
        controls.appendChild(
          _E("span", {
            class: "bu-history-badge bu-history-badge-blocked",
            text: "Undo #" + entry.blocked_by_id + " first",
          }),
        );
      } else if (!isUndoEntry && entry.undone_at) {
        controls.appendChild(
          _E("span", {
            class: "bu-history-badge bu-history-badge-undone",
            text: "Undone",
            attrs: {
              title:
                "Undone at " +
                entry.undone_at +
                (entry.undone_by ? " by " + entry.undone_by : ""),
            },
          }),
        );
      } else if (!isUndoEntry) {
        controls.appendChild(
          _E("span", {
            class: "bu-history-badge bu-history-badge-expired",
            text: "Backup expired",
          }),
        );
      }

      top.appendChild(controls);
      item.appendChild(top);

      if (entry.sql) {
        var details = _E(
          "details",
          { class: "bu-history-sql-details" },
          _E("summary", { text: "SQL executed" }),
          _E("pre", { class: "bu-history-sql", text: entry.sql }),
        );
        item.appendChild(details);
      }

      list.appendChild(item);
    });
    panel.appendChild(list);
  }

  function renderHistoryPanel(state, data) {
    renderHistoryPanelInto(
      state.historyPanel,
      state.config,
      data,
      async function () {
        if (state.scopeMode === "pks" && !stateSelectedPks(state).length) {
          state.modal.close();
          return;
        }
        renderScopeStrip(state);
        schedulePreview(state, true);
        await loadHistoryPanel(state);
      },
    );
  }

  function renderScopeStrip(state) {
    var config = state.config;
    var strip = state.scopeStrip;
    strip.textContent = "";

    var explicitPks = Array.isArray(state.pks) && state.pks.length > 0;
    var selectedCount = stateSelectedPks(state).length;
    var left = _E("div", { class: "bu-scope-left" });
    left.appendChild(_E("span", { class: "bu-scope-label", text: "Target:" }));

    if (selectedCount > 0) {
      var seg = _E("div", {
        class: "bu-segmented",
        attrs: { role: "group", "aria-label": "Update scope" },
      });
      var selBtn = _E("button", {
        type: "button",
        class: "bu-seg-btn" + (state.scopeMode === "pks" ? " is-active" : ""),
        text: pluralize(selectedCount, "selected row"),
        on: {
          click: function () {
            if (state.scopeMode !== "pks") {
              state.scopeMode = "pks";
              state.confirmAllCheckbox.checked = false;
              invalidateDistinctLoads(state);
              renderScopeStrip(state);
              schedulePreview(state, true);
            }
          },
        },
      });
      var filterLabel = config.hasFilters
        ? "Filtered rows" +
          (typeof config.rowCount === "number"
            ? " (" + formatNumber(config.rowCount) + ")"
            : "")
        : "All rows" +
          (typeof config.rowCount === "number"
            ? " (" + formatNumber(config.rowCount) + ")"
            : "");
      var fltBtn = _E("button", {
        type: "button",
        class:
          "bu-seg-btn" + (state.scopeMode === "filter" ? " is-active" : ""),
        text: filterLabel,
        on: {
          click: function () {
            if (state.scopeMode !== "filter") {
              state.scopeMode = "filter";
              state.confirmAllCheckbox.checked = false;
              invalidateDistinctLoads(state);
              renderScopeStrip(state);
              schedulePreview(state, true);
            }
          },
        },
      });
      seg.appendChild(selBtn);
      seg.appendChild(fltBtn);
      left.appendChild(seg);
    }

    var badge = _E("span", { class: "bu-scope-pill" });
    if (state.scopeMode === "pks") {
      badge.classList.add("bu-scope-pill-selected");
      badge.textContent = explicitPks
        ? "Only the " + pluralize(selectedCount, "specified row")
        : "Only the " +
          pluralize(selectedCount, "row") +
          " checked on this page";
    } else if (config.hasFilters) {
      badge.classList.add("bu-scope-pill-filtered");
      badge.textContent = config.filterDescription || "Active table filters";
    } else {
      badge.classList.add("bu-scope-pill-all");
      badge.textContent = "Entire table (no filters active)";
    }
    left.appendChild(badge);
    strip.appendChild(left);
  }

  function invalidateDistinctLoads(state) {
    state.operations.forEach(function (op) {
      if (op.op === "map_values") {
        op.distinctLoaded = false;
        loadDistinctValuesForOp(state, op);
      }
    });
  }

  function addOperationCard(state, preferredColumn) {
    var config = state.config;
    var used = new Set(
      state.operations.map(function (o) {
        return o.column;
      }),
    );
    var col =
      (preferredColumn && columnByName(config, preferredColumn)) ||
      config.columns.find(function (c) {
        return !used.has(c.name);
      });
    if (!col) {
      return;
    }
    var op = defaultOpForColumn(col);
    // Pick a sensible default source column for copy_column
    var otherCol = (config.allColumns || []).find(function (c) {
      return c !== col.name;
    });
    if (otherCol) {
      op.source_column = otherCol;
    }
    state.operations.push(op);
    renderOperations(state);
    schedulePreview(state, true);
  }

  function removeOperationCard(state, opId) {
    if (state.operations.length <= 1) {
      return;
    }
    state.operations = state.operations.filter(function (o) {
      return o.id !== opId;
    });
    renderOperations(state);
    schedulePreview(state, true);
  }

  function buildOpSelect(state, op, col) {
    var converters = (state.config && state.config.converters) || [];
    var convByCategory = {};
    var categoryOrder = [];
    converters.forEach(function (c) {
      var cat = c.category || "Convert";
      if (!convByCategory[cat]) {
        convByCategory[cat] = [];
        categoryOrder.push(cat);
      }
      convByCategory[cat].push(["conv:" + c.name, c.label]);
    });

    var usedCategories = new Set();
    function takeCategory(name) {
      usedCategories.add(name);
      return convByCategory[name] || [];
    }

    var textItems = [
      ["find_replace", "Find & replace"],
      ["prefix", "Add prefix"],
      ["suffix", "Add suffix"],
    ].concat(takeCategory("Text"));

    var numberItems = [["math", "Math (+, −, ×, ÷, %, round)"]].concat(
      takeCategory("Numbers & nulls"),
    );

    var groups = [
      {
        label: "Values",
        items: [
          ["set", "Set value"],
          ["fill_empty", "Fill if blank or NULL"],
          ["set_null", "Clear (set to NULL)"],
        ],
      },
      {
        label: "Dates & times",
        items: takeCategory("Dates & times"),
      },
      {
        label: "Text",
        items: textItems,
      },
      {
        label: "Numbers & nulls",
        items: numberItems,
      },
      {
        label: "JSON & web",
        items: takeCategory("JSON & web"),
      },
    ];

    // Append any custom converter categories registered by plugins
    categoryOrder.forEach(function (cat) {
      if (!usedCategories.has(cat)) {
        groups.push({
          label: cat,
          items: convByCategory[cat],
        });
      }
    });

    groups.push(
      {
        label: "Data cleanup",
        items: [["map_values", "Map distinct values…"]],
      },
      {
        label: "Combine",
        items: [
          ["copy_column", "Copy from another column"],
          ["template", "Combine columns (template)"],
        ],
      },
    );
    if (state.config.canSql) {
      groups.push({
        label: "Advanced",
        items: [["sql", "SQL expression"]],
      });
    }

    var currentVal =
      op.op === "convert" ? "conv:" + (op.converter || "") : op.op;

    var select = _E("select", {
      class: "bu-op-select",
      attrs: { "aria-label": "Operation for " + op.column },
      on: {
        change: function () {
          var val = select.value;
          if (val.indexOf("conv:") === 0) {
            var convName = val.slice(5);
            var conv = converterByName(state.config, convName);
            op.op = "convert";
            op.converter = convName;
            op.converterOptions = defaultConverterOptions(conv);
            op.on_error = op.on_error || "keep";
          } else {
            op.op = val;
            op.converter = "";
            if (
              op.op === "map_values" &&
              !op.distinctLoaded &&
              !op.distinctLoading
            ) {
              loadDistinctValuesForOp(state, op);
            }
          }
          renderOperations(state);
          schedulePreview(state, true);
        },
      },
    });

    groups.forEach(function (group) {
      if (!group.items || !group.items.length) {
        return;
      }
      var optgroup = _E("optgroup", { attrs: { label: group.label } });
      group.items.forEach(function (pair) {
        var opt = _E("option", { value: pair[0], text: pair[1] });
        if (pair[0] === currentVal) {
          opt.selected = true;
        }
        optgroup.appendChild(opt);
      });
      select.appendChild(optgroup);
    });
    return select;
  }

  function renderOpControls(state, op, col) {
    var container = _E("div", { class: "bu-op-controls" });
    var config = state.config;

    if (op.op === "set" || op.op === "fill_empty") {
      var inputType = col.value_kind === "number" ? "text" : "text";
      var placeholder =
        op.op === "fill_empty"
          ? "Value for empty / NULL cells"
          : col.foreign_key
            ? "New value (FK → " + col.foreign_key.other_table + ")"
            : "New value for " + col.name;
      var input = _E("input", {
        type: inputType,
        class: "bu-input",
        value: op.value,
        placeholder: placeholder,
        attrs: { "aria-label": placeholder },
        on: {
          input: function () {
            op.value = input.value;
            schedulePreview(state);
          },
        },
      });
      container.appendChild(input);

      // Quick-pick existing values chips (lazy-loaded from /-/column-values)
      var chipsWrap = _E("div", { class: "bu-quick-chips", hidden: true });
      container.appendChild(chipsWrap);
      fetchColumnSuggestions(config, col.name).then(function (values) {
        if (!chipsWrap.isConnected || !values.length) {
          return;
        }
        chipsWrap.hidden = false;
        chipsWrap.appendChild(
          _E("span", { class: "bu-chips-label", text: "Existing:" }),
        );
        values.slice(0, 6).forEach(function (item) {
          var vStr = String(item.value);
          var chip = _E("button", {
            type: "button",
            class: "bu-chip",
            text: vStr.length > 26 ? vStr.slice(0, 25) + "…" : vStr,
            attrs: {
              title:
                "Use " +
                vStr +
                (item.count ? " (" + item.count + " rows)" : ""),
            },
            on: {
              click: function () {
                op.value = vStr;
                input.value = vStr;
                input.focus();
                schedulePreview(state, true);
              },
            },
          });
          chipsWrap.appendChild(chip);
        });
      });
      return container;
    }

    if (op.op === "set_null") {
      if (col.notnull) {
        container.appendChild(
          _E("p", {
            class: "bu-op-note bu-op-note-danger",
            text:
              col.name +
              " has a NOT NULL constraint — clearing it will be blocked.",
          }),
        );
      }
      return container;
    }

    if (op.op === "find_replace") {
      var row = _E("div", { class: "bu-field-pair" });
      var findInput = _E("input", {
        type: "text",
        class: "bu-input",
        value: op.find,
        placeholder: "Find text…",
        attrs: { "aria-label": "Find text in " + col.name },
        on: {
          input: function () {
            op.find = findInput.value;
            schedulePreview(state);
          },
        },
      });
      var replInput = _E("input", {
        type: "text",
        class: "bu-input",
        value: op.replace,
        placeholder: "Replace with… (blank to remove)",
        attrs: { "aria-label": "Replace with in " + col.name },
        on: {
          input: function () {
            op.replace = replInput.value;
            schedulePreview(state);
          },
        },
      });
      row.appendChild(findInput);
      row.appendChild(replInput);
      container.appendChild(row);
      return container;
    }

    if (op.op === "trim") {
      var seg = _E("div", { class: "bu-segmented" });
      [
        ["both", "Both ends"],
        ["left", "Leading"],
        ["right", "Trailing"],
      ].forEach(function (pair) {
        var btn = _E("button", {
          type: "button",
          class: "bu-seg-btn" + (op.side === pair[0] ? " is-active" : ""),
          text: pair[1],
          on: {
            click: function () {
              op.side = pair[0];
              renderOperations(state);
              schedulePreview(state, true);
            },
          },
        });
        seg.appendChild(btn);
      });
      container.appendChild(seg);
      return container;
    }

    if (op.op === "lower" || op.op === "upper") {
      container.appendChild(
        _E("p", {
          class: "bu-op-note",
          text:
            op.op === "lower"
              ? "Converts text in " +
                col.name +
                " to lowercase (NULLs stay NULL)."
              : "Converts text in " +
                col.name +
                " to UPPERCASE (NULLs stay NULL).",
        }),
      );
      return container;
    }

    if (op.op === "prefix" || op.op === "suffix") {
      var textInput = _E("input", {
        type: "text",
        class: "bu-input",
        value: op.value,
        placeholder:
          op.op === "prefix" ? "Text to prepend…" : "Text to append…",
        attrs: {
          "aria-label":
            (op.op === "prefix" ? "Prefix" : "Suffix") + " for " + col.name,
        },
        on: {
          input: function () {
            op.value = textInput.value;
            schedulePreview(state);
          },
        },
      });
      var nullCb = _E("input", {
        type: "checkbox",
        checked: !!op.apply_to_null,
        on: {
          change: function () {
            op.apply_to_null = nullCb.checked;
            schedulePreview(state, true);
          },
        },
      });
      container.appendChild(textInput);
      container.appendChild(
        _E(
          "label",
          { class: "bu-inline-check" },
          nullCb,
          " Also apply to NULL cells",
        ),
      );
      return container;
    }

    if (op.op === "math") {
      var mathSeg = _E("div", { class: "bu-segmented bu-math-ops" });
      [
        ["add", "+"],
        ["subtract", "−"],
        ["multiply", "×"],
        ["divide", "÷"],
        ["percent", "%"],
        ["round", "Round"],
      ].forEach(function (pair) {
        var btn = _E("button", {
          type: "button",
          class: "bu-seg-btn" + (op.operator === pair[0] ? " is-active" : ""),
          text: pair[1],
          attrs: { title: pair[0] },
          on: {
            click: function () {
              op.operator = pair[0];
              if (op.operator === "round" && op.round === "") {
                op.round = "0";
              }
              renderOperations(state);
              schedulePreview(state, true);
            },
          },
        });
        mathSeg.appendChild(btn);
      });
      container.appendChild(mathSeg);

      var mathRow = _E("div", { class: "bu-field-pair" });
      if (op.operator !== "round") {
        var valInput = _E("input", {
          type: "number",
          step: "any",
          class: "bu-input",
          value: op.mathValue,
          placeholder:
            op.operator === "percent" ? "Percent (e.g. 10 or -15)" : "Amount",
          attrs: { "aria-label": "Numeric value for " + col.name },
          on: {
            input: function () {
              op.mathValue = valInput.value;
              schedulePreview(state);
            },
          },
        });
        mathRow.appendChild(valInput);
      }
      var roundInput = _E("input", {
        type: "number",
        min: "0",
        max: "10",
        step: "1",
        class: "bu-input bu-input-compact",
        value: op.round,
        placeholder:
          op.operator === "round"
            ? "Decimal places (0)"
            : "Round decimals (optional)",
        attrs: { "aria-label": "Decimal places to round to" },
        on: {
          input: function () {
            op.round = roundInput.value;
            schedulePreview(state);
          },
        },
      });
      mathRow.appendChild(roundInput);
      container.appendChild(mathRow);
      return container;
    }

    if (op.op === "copy_column") {
      var srcSelect = _E("select", {
        class: "bu-input",
        attrs: { "aria-label": "Source column to copy into " + col.name },
        on: {
          change: function () {
            op.source_column = srcSelect.value;
            schedulePreview(state, true);
          },
        },
      });
      (config.allColumns || []).forEach(function (name) {
        if (name === col.name) {
          return;
        }
        var opt = _E("option", { value: name, text: name });
        if (name === op.source_column) {
          opt.selected = true;
        }
        srcSelect.appendChild(opt);
      });
      container.appendChild(srcSelect);
      return container;
    }

    if (op.op === "template") {
      var tplInput = _E("input", {
        type: "text",
        class: "bu-input bu-input-mono",
        value: op.template,
        placeholder: "e.g. {first_name} {last_name}",
        attrs: { "aria-label": "Template for " + col.name },
        on: {
          input: function () {
            op.template = tplInput.value;
            schedulePreview(state);
          },
        },
      });
      container.appendChild(tplInput);
      container.appendChild(
        renderColumnChips(
          config.allColumns || [],
          tplInput,
          function (name) {
            return "{" + name + "}";
          },
          function () {
            op.template = tplInput.value;
            schedulePreview(state);
          },
        ),
      );
      return container;
    }

    if (op.op === "map_values") {
      return renderMapValuesControl(state, op, col);
    }

    if (op.op === "convert") {
      var conv = converterByName(config, op.converter);
      if (!conv) {
        container.appendChild(
          _E("p", {
            class: "bu-op-note bu-op-note-danger",
            text: "Unknown conversion function.",
          }),
        );
        return container;
      }
      if (!op.converterOptions) {
        op.converterOptions = defaultConverterOptions(conv);
      }
      if (conv.description) {
        container.appendChild(
          _E("p", { class: "bu-op-note", text: conv.description }),
        );
      }
      (conv.options || []).forEach(function (optDef) {
        var currentVal =
          optDef.name in op.converterOptions
            ? op.converterOptions[optDef.name]
            : optDef.default;
        if (optDef.type === "checkbox") {
          var cb = _E("input", {
            type: "checkbox",
            checked: !!currentVal,
            on: {
              change: function () {
                op.converterOptions[optDef.name] = cb.checked;
                schedulePreview(state, true);
              },
            },
          });
          container.appendChild(
            _E("label", { class: "bu-inline-check" }, cb, " " + optDef.label),
          );
        } else if (optDef.type === "select") {
          var field = _E("div", { class: "bu-conv-field" });
          var selectEl = _E("select", {
            class: "bu-input",
            attrs: { "aria-label": optDef.label + " for " + col.name },
            on: {
              change: function () {
                op.converterOptions[optDef.name] = selectEl.value;
                schedulePreview(state, true);
              },
            },
          });
          (optDef.choices || []).forEach(function (choice) {
            var optEl = _E("option", { value: choice[0], text: choice[1] });
            if (choice[0] === currentVal) {
              optEl.selected = true;
            }
            selectEl.appendChild(optEl);
          });
          field.appendChild(
            _E("label", { class: "bu-conv-label", text: optDef.label }),
          );
          field.appendChild(selectEl);
          container.appendChild(field);
        } else {
          var textField = _E("div", { class: "bu-conv-field" });
          var inp = _E("input", {
            type: "text",
            class: "bu-input",
            value:
              currentVal === null || typeof currentVal === "undefined"
                ? ""
                : String(currentVal),
            placeholder: optDef.placeholder || "",
            attrs: { "aria-label": optDef.label + " for " + col.name },
            on: {
              input: function () {
                op.converterOptions[optDef.name] = inp.value;
                schedulePreview(state);
              },
            },
          });
          textField.appendChild(
            _E("label", { class: "bu-conv-label", text: optDef.label }),
          );
          textField.appendChild(inp);
          container.appendChild(textField);
        }
        if (optDef.help) {
          container.appendChild(
            _E("p", { class: "bu-op-note", text: optDef.help }),
          );
        }
      });

      if (conv.uses_python) {
        var errField = _E("div", {
          class: "bu-conv-field bu-conv-on-error-field",
        });
        var errSelect = _E("select", {
          class: "bu-input bu-conv-on-error",
          attrs: { "aria-label": "On conversion error for " + col.name },
          on: {
            change: function () {
              op.on_error = errSelect.value;
              schedulePreview(state, true);
            },
          },
        });
        [
          ["keep", "Keep original value"],
          ["null", "Set to NULL"],
          ["fail", "Block update on error"],
        ].forEach(function (pair) {
          var optEl = _E("option", { value: pair[0], text: pair[1] });
          if (pair[0] === (op.on_error || "keep")) {
            optEl.selected = true;
          }
          errSelect.appendChild(optEl);
        });
        errField.appendChild(
          _E("label", { class: "bu-conv-label", text: "On conversion error" }),
        );
        errField.appendChild(errSelect);
        container.appendChild(errField);
      }
      return container;
    }

    if (op.op === "sql") {
      var sqlArea = _E("textarea", {
        class: "bu-textarea bu-input-mono",
        rows: 2,
        value: op.expression,
        placeholder:
          "SQLite expression, e.g. coalesce(" + col.name + ", '') || '!'",
        attrs: { "aria-label": "SQL expression for " + col.name },
        on: {
          input: function () {
            op.expression = sqlArea.value;
            schedulePreview(state);
          },
        },
      });
      container.appendChild(sqlArea);
      container.appendChild(
        renderColumnChips(
          config.allColumns || [],
          sqlArea,
          function (name) {
            return '"' + name.replace(/"/g, '""') + '"';
          },
          function () {
            op.expression = sqlArea.value;
            schedulePreview(state);
          },
        ),
      );
      return container;
    }

    return container;
  }

  function renderColumnChips(columns, targetEl, formatToken, onInserted) {
    var wrap = _E("div", { class: "bu-quick-chips" });
    wrap.appendChild(_E("span", { class: "bu-chips-label", text: "Insert:" }));
    columns.slice(0, 12).forEach(function (name) {
      wrap.appendChild(
        _E("button", {
          type: "button",
          class: "bu-chip bu-chip-col",
          text: name,
          on: {
            click: function () {
              var token = formatToken(name);
              var start = targetEl.selectionStart || targetEl.value.length;
              var end = targetEl.selectionEnd || start;
              targetEl.value =
                targetEl.value.slice(0, start) +
                token +
                targetEl.value.slice(end);
              targetEl.focus();
              var caret = start + token.length;
              if (targetEl.setSelectionRange) {
                targetEl.setSelectionRange(caret, caret);
              }
              onInserted();
            },
          },
        }),
      );
    });
    return wrap;
  }

  function renderMapValuesControl(state, op, col) {
    var wrap = _E("div", { class: "bu-map-wrap" });

    if (op.distinctLoading) {
      wrap.appendChild(
        _E("p", {
          class: "bu-op-note",
          text: "Loading distinct values in scope…",
        }),
      );
      return wrap;
    }
    if (op.distinctError) {
      wrap.appendChild(
        _E("p", {
          class: "bu-op-note bu-op-note-danger",
          text: op.distinctError,
        }),
      );
      return wrap;
    }
    if (!op.distinctValues.length) {
      wrap.appendChild(
        _E("p", { class: "bu-op-note", text: "No rows in the current scope." }),
      );
      return wrap;
    }

    var tools = _E("div", { class: "bu-map-tools" });
    var normMsg = _E("span", { class: "bu-map-tools-msg" });
    tools.appendChild(
      _E("button", {
        type: "button",
        class: "bu-chip",
        text: "Normalize case/spacing variants",
        on: {
          click: function () {
            var count = normalizeDistinctVariants(op);
            renderOperations(state);
            if (count > 0) {
              schedulePreview(state, true);
            } else {
              var msgEl = state.opList.querySelector(
                '[data-op-id="' + op.id + '"] .bu-map-tools-msg',
              );
              if (msgEl) {
                msgEl.textContent = "No case/spacing variants found";
              }
            }
          },
        },
      }),
    );
    tools.appendChild(
      _E("button", {
        type: "button",
        class: "bu-chip",
        text: "Reset all",
        on: {
          click: function () {
            op.distinctValues.forEach(function (dv) {
              var key = distinctEntryKey(dv);
              op.mapTargets[key] = {
                to: dv.is_null ? "" : String(dv.value),
                to_is_null: !!dv.is_null,
                modified: false,
              };
            });
            renderOperations(state);
            schedulePreview(state, true);
          },
        },
      }),
    );
    tools.appendChild(normMsg);
    wrap.appendChild(tools);

    var tableWrap = _E("div", { class: "bu-map-table-wrap" });
    var table = _E("table", { class: "bu-map-table" });
    var thead = _E(
      "thead",
      null,
      _E(
        "tr",
        null,
        _E("th", { text: "Current value" }),
        _E("th", { class: "bu-map-count-col", text: "Rows" }),
        _E("th", { text: "Map to" }),
      ),
    );
    var tbody = _E("tbody");

    op.distinctValues.forEach(function (dv) {
      var key = distinctEntryKey(dv);
      var target = op.mapTargets[key] || {
        to: dv.is_null ? "" : String(dv.value),
        to_is_null: !!dv.is_null,
        modified: false,
      };
      op.mapTargets[key] = target;

      var tr = _E("tr", { class: target.modified ? "is-mapped" : "" });
      var fromTd = _E("td", { class: "bu-map-from" });
      fromTd.appendChild(renderValueBadge(dv.is_null ? null : dv.value));
      var countTd = _E("td", {
        class: "bu-map-count-col",
        text: formatNumber(dv.count),
      });

      var toTd = _E("td", { class: "bu-map-to" });
      var toInput = _E("input", {
        type: "text",
        class: "bu-input bu-map-input",
        value: target.to_is_null ? "" : target.to,
        placeholder: target.to_is_null ? "NULL" : "(empty)",
        disabled: target.to_is_null,
        on: {
          input: function () {
            target.to = toInput.value;
            target.to_is_null = false;
            target.modified = dv.is_null
              ? true
              : target.to !== String(dv.value);
            tr.classList.toggle("is-mapped", target.modified);
            schedulePreview(state);
          },
        },
      });
      var nullBtn = _E("button", {
        type: "button",
        class: "bu-map-null-btn" + (target.to_is_null ? " is-active" : ""),
        text: "NULL",
        attrs: {
          title: target.to_is_null ? "Switch to value" : "Map to NULL",
          "aria-pressed": target.to_is_null ? "true" : "false",
        },
        on: {
          click: function () {
            target.to_is_null = !target.to_is_null;
            if (!target.to_is_null && dv.is_null) {
              target.to = "";
            }
            target.modified = dv.is_null
              ? !target.to_is_null
              : target.to_is_null || target.to !== String(dv.value);
            toInput.disabled = target.to_is_null;
            toInput.placeholder = target.to_is_null ? "NULL" : "(empty)";
            if (target.to_is_null) {
              toInput.value = "";
            } else {
              toInput.value = target.to;
              toInput.focus();
            }
            nullBtn.classList.toggle("is-active", target.to_is_null);
            nullBtn.setAttribute(
              "aria-pressed",
              target.to_is_null ? "true" : "false",
            );
            tr.classList.toggle("is-mapped", target.modified);
            schedulePreview(state, true);
          },
        },
      });
      var toWrap = _E("div", { class: "bu-map-to-wrap" }, toInput, nullBtn);
      toTd.appendChild(toWrap);

      tr.appendChild(fromTd);
      tr.appendChild(countTd);
      tr.appendChild(toTd);
      tbody.appendChild(tr);
    });

    table.appendChild(thead);
    table.appendChild(tbody);
    tableWrap.appendChild(table);
    wrap.appendChild(tableWrap);

    if (op.distinctTruncated) {
      wrap.appendChild(
        _E("p", {
          class: "bu-op-note",
          text: "Showing top 60 most frequent distinct values. Unlisted values keep their current value.",
        }),
      );
    }
    return wrap;
  }

  function renderOperations(state) {
    var config = state.config;
    var list = state.opList;
    list.textContent = "";

    var usedByOthers = function (currentOp) {
      var set = new Set();
      state.operations.forEach(function (o) {
        if (o.id !== currentOp.id) {
          set.add(o.column);
        }
      });
      return set;
    };

    state.operations.forEach(function (op) {
      var col = columnByName(config, op.column) || config.columns[0];
      var taken = usedByOthers(op);

      var card = _E("div", {
        class: "bu-op-card",
        dataset: { opId: String(op.id) },
      });

      var cardTop = _E("div", { class: "bu-op-card-top" });
      var colSelect = _E("select", {
        class: "bu-col-select",
        attrs: { "aria-label": "Column to update" },
        on: {
          change: function () {
            op.column = colSelect.value;
            op.distinctLoaded = false;
            op.mapTargets = {};
            if (op.op === "map_values") {
              loadDistinctValuesForOp(state, op);
            }
            renderOperations(state);
            schedulePreview(state, true);
          },
        },
      });

      config.columns.forEach(function (c) {
        var label =
          c.name +
          " (" +
          c.declared_type +
          (c.notnull ? ", NOT NULL" : "") +
          ")";
        var opt = _E("option", { value: c.name, text: label });
        if (c.name === op.column) {
          opt.selected = true;
        } else if (taken.has(c.name)) {
          opt.disabled = true;
        }
        colSelect.appendChild(opt);
      });

      cardTop.appendChild(colSelect);
      if (state.operations.length > 1) {
        cardTop.appendChild(
          _E("button", {
            type: "button",
            class: "bu-remove-op-btn",
            text: "×",
            attrs: { "aria-label": "Remove " + op.column },
            on: {
              click: function () {
                removeOperationCard(state, op.id);
              },
            },
          }),
        );
      }

      card.appendChild(cardTop);
      card.appendChild(buildOpSelect(state, op, col));
      card.appendChild(renderOpControls(state, op, col));
      list.appendChild(card);
    });

    state.addOpBtn.disabled = state.operations.length >= config.columns.length;
  }

  // =========================================================================
  // Live Dry-Run Preview
  // =========================================================================

  // Invalidate the old result as soon as anything changes, including while
  // waiting for the debounce timer or an incomplete operation to be filled in.
  function invalidatePreview(state) {
    state.previewSeq++;
    state.previewLoading = true;
    state.previewData = null;
    state.previewPayload = null;
    state.previewError = null;
    state.confirmAllWrap.hidden = true;
    state.confirmAllCheckbox.checked = false;
    state.undoHint.hidden = true;
  }

  function acceptPreview(state, payload, data, renderScope) {
    state.previewData = data;
    state.previewPayload = JSON.stringify(payload);
    if (payload.scope.mode === "filter") {
      // The query may have changed without a page load. The scope label and
      // count should describe the same rows as the preview.
      var description = data.is_unfiltered ? "" : data.scope_description;
      if (
        state.config.filterDescription !== description ||
        state.config.rowCount !== data.scope_count ||
        state.config.hasFilters !== !data.is_unfiltered
      ) {
        state.config.filterDescription = description;
        state.config.rowCount = data.scope_count;
        state.config.hasFilters = !data.is_unfiltered;
        renderScope(state);
      }
    }
  }

  function schedulePreview(state, immediate) {
    clearTimeout(state.previewTimer);
    invalidatePreview(state);
    state.diffPanel.classList.add("is-loading");
    updateSubmitButton(state);
    if (immediate) {
      runPreview(state);
      return;
    }
    state.previewTimer = setTimeout(function () {
      runPreview(state);
    }, PREVIEW_DEBOUNCE_MS);
  }

  function buildSerializedOperations(state) {
    var serialized = [];
    var incomplete = [];
    state.operations.forEach(function (op) {
      var res = serializeOperation(op, state.config);
      if (!res) {
        return;
      }
      if (res._incomplete) {
        incomplete.push(res._incomplete);
      } else {
        serialized.push(res);
      }
    });
    return { operations: serialized, incomplete: incomplete };
  }

  async function runPreview(state) {
    var built = buildSerializedOperations(state);
    if (built.incomplete.length || !built.operations.length) {
      state.previewLoading = false;
      state.diffPanel.classList.remove("is-loading");
      renderPreviewPlaceholder(
        state,
        built.incomplete[0] ||
          "Configure an update to see a live before/after diff.",
      );
      updateSubmitButton(state);
      return;
    }

    var seq = state.previewSeq;
    var payload = {
      scope: currentScopePayload(state),
      operations: built.operations,
    };

    try {
      var resp = await fetch(state.config.path, {
        method: "POST",
        headers: {
          "Content-Type": "application/json",
          Accept: "application/json",
        },
        body: JSON.stringify({
          dry_run: true,
          ...payload,
          changed_only: state.changedOnly,
          preview_limit: 25,
        }),
      });
      var data = await resp.json().catch(function () {
        return null;
      });
      if (seq !== state.previewSeq) {
        return;
      }
      state.previewLoading = false;
      state.diffPanel.classList.remove("is-loading");
      if (!resp.ok || !data || data.ok === false) {
        state.previewData = null;
        state.previewError = rowMutationRequestError(resp, data).message;
        renderPreviewError(state, state.previewError);
      } else {
        acceptPreview(state, payload, data, renderScopeStrip);
        renderPreviewResult(state, data);
      }
    } catch (err) {
      if (seq !== state.previewSeq) {
        return;
      }
      state.previewLoading = false;
      state.diffPanel.classList.remove("is-loading");
      state.previewData = null;
      state.previewError = err.message || "Preview failed";
      renderPreviewError(state, state.previewError);
    }
    updateSubmitButton(state);
  }

  function renderPreviewPlaceholder(state, message) {
    state.impactBar.textContent = "";
    state.alerts.textContent = "";
    state.diffPanel.textContent = "";
    state.diffPanel.appendChild(
      _E("div", { class: "bu-empty-preview", text: message }),
    );
    state.sqlPanel.textContent = "";
    state.sqlPanel.appendChild(
      _E("div", {
        class: "bu-empty-preview",
        text: "SQL will appear once an update is configured.",
      }),
    );
    state.confirmAllWrap.hidden = true;
    state.undoHint.hidden = true;
  }

  function renderPreviewError(state, message) {
    state.impactBar.textContent = "";
    state.alerts.textContent = "";
    state.alerts.appendChild(
      _E("div", { class: "bu-alert bu-alert-error", text: message }),
    );
    state.diffPanel.textContent = "";
    state.sqlPanel.textContent = "";
    state.confirmAllWrap.hidden = true;
    state.undoHint.hidden = true;
  }

  function renderPreviewResult(state, data) {
    // 1. Impact summary line
    var impact = state.impactBar;
    impact.textContent = "";

    var summaryLine = _E("div", { class: "bu-impact-summary" });
    summaryLine.appendChild(
      _E("strong", {
        class:
          "bu-impact-primary" + (data.changed_count > 0 ? " is-changed" : ""),
        text:
          data.changed_count > 0
            ? pluralize(data.changed_count, "row") + " will change"
            : "No rows will change",
      }),
    );
    summaryLine.appendChild(
      _E("span", {
        class: "bu-impact-meta",
        text:
          "· " +
          formatNumber(data.unchanged_count) +
          " unchanged · " +
          formatNumber(data.scope_count) +
          " in scope",
      }),
    );
    impact.appendChild(summaryLine);

    if (data.columns && data.columns.length > 1) {
      var perCol = _E("div", { class: "bu-per-col-row" });
      data.columns.forEach(function (col) {
        var n = (data.per_column_changes && data.per_column_changes[col]) || 0;
        perCol.appendChild(
          _E("span", {
            class: "bu-per-col-pill",
            text: col + ": " + formatNumber(n) + " changed",
          }),
        );
      });
      impact.appendChild(perCol);
    }

    // 2. Alerts (errors & warnings)
    var alerts = state.alerts;
    alerts.textContent = "";
    (data.null_violations || []).forEach(function (v) {
      alerts.appendChild(
        _E("div", {
          class: "bu-alert bu-alert-error",
          text:
            "NOT NULL constraint: " +
            v.column +
            " would become NULL in " +
            pluralize(v.count, "row") +
            ".",
        }),
      );
    });
    (data.column_type_errors || []).forEach(function (errText) {
      alerts.appendChild(
        _E("div", { class: "bu-alert bu-alert-error", text: errText }),
      );
    });
    (data.conversion_errors || []).forEach(function (ce) {
      var sampleVals = (ce.samples || [])
        .slice(0, 3)
        .map(function (s) {
          return JSON.stringify(s.value);
        })
        .join(", ");
      var sampleNote = sampleVals ? " (e.g. " + sampleVals + ")" : "";
      if (ce.on_error === "fail") {
        alerts.appendChild(
          _E("div", {
            class: "bu-alert bu-alert-error",
            text:
              pluralize(ce.count, "value") +
              " in " +
              ce.column +
              " could not be converted by " +
              ce.label +
              sampleNote +
              ' — fix values or change "On conversion error" to continue.',
          }),
        );
      } else {
        var policyText =
          ce.on_error === "null"
            ? "will be set to NULL"
            : "keeping original values";
        alerts.appendChild(
          _E("div", {
            class: "bu-alert bu-alert-warn",
            text:
              pluralize(ce.count, "value") +
              " in " +
              ce.column +
              " could not be converted by " +
              ce.label +
              " (" +
              policyText +
              ")" +
              sampleNote +
              ".",
          }),
        );
      }
    });
    (data.warnings || []).forEach(function (w) {
      alerts.appendChild(
        _E("div", { class: "bu-alert bu-alert-warn", text: w }),
      );
    });

    // 3. Diff preview table
    var diffPanel = state.diffPanel;
    diffPanel.textContent = "";

    var opByCol = {};
    state.operations.forEach(function (o) {
      opByCol[o.column] = o;
    });

    if (!data.preview_rows || !data.preview_rows.length) {
      diffPanel.appendChild(
        _E("div", {
          class: "bu-empty-preview",
          text:
            data.scope_count === 0
              ? "No rows match the current scope."
              : "No rows will change with the current settings.",
        }),
      );
    } else {
      var tableWrap = _E("div", { class: "bu-diff-table-wrap" });
      var table = _E("table", { class: "bu-diff-table" });
      var headRow = _E("tr", null, _E("th", { text: "Row" }));
      data.columns.forEach(function (col) {
        headRow.appendChild(_E("th", { text: col }));
      });
      table.appendChild(_E("thead", null, headRow));

      var tbody = _E("tbody");
      data.preview_rows.forEach(function (row) {
        var tr = _E("tr", {
          class: row.changed ? "is-row-changed" : "is-row-unchanged",
        });
        var pkTd = _E("td", { class: "bu-diff-pk-cell" });
        pkTd.appendChild(_E("code", { text: row.pk_display }));
        if (row.label) {
          pkTd.appendChild(
            _E("span", { class: "bu-diff-row-label", text: row.label }),
          );
        }
        tr.appendChild(pkTd);

        data.columns.forEach(function (col) {
          var cell = row.cells[col];
          var td = _E("td", { class: cell.changed ? "is-cell-changed" : "" });
          td.appendChild(renderCellDiff(cell, opByCol[col]));
          tr.appendChild(td);
        });
        tbody.appendChild(tr);
      });
      table.appendChild(tbody);
      tableWrap.appendChild(table);
      diffPanel.appendChild(tableWrap);

      if (data.preview_truncated) {
        var totalShownBase = state.changedOnly
          ? data.changed_count
          : data.scope_count;
        diffPanel.appendChild(
          _E("p", {
            class: "bu-diff-footnote",
            text:
              "Showing first " +
              formatNumber(data.preview_rows.length) +
              " of " +
              pluralize(totalShownBase, "row") +
              (state.changedOnly ? " that will change." : " in scope."),
          }),
        );
      }
    }

    // 4. Generated SQL panel
    renderSqlPanel(state, data);

    // 5. Footer safety & undo hints
    var needsConfirmAll = !!(data.is_unfiltered && data.changed_count > 0);
    state.confirmAllWrap.hidden = !needsConfirmAll;
    if (needsConfirmAll) {
      state.confirmAllLabel.textContent =
        "Confirm updating all " +
        pluralize(data.changed_count, "row") +
        " in " +
        state.config.tableName;
      state.undoHint.hidden = true;
    } else if (data.changed_count > 0 && data.undo_will_be_available) {
      state.undoHint.hidden = false;
      state.undoHint.textContent = "Undo available for 1 hour.";
    } else {
      state.undoHint.hidden = true;
    }
  }

  function renderSqlPanel(state, data) {
    var panel = state.sqlPanel;
    panel.textContent = "";

    var copyBtn = _E("button", {
      type: "button",
      class: "bu-chip bu-copy-sql-btn",
      text: "Copy SQL",
      on: {
        click: function () {
          if (navigator.clipboard && navigator.clipboard.writeText) {
            navigator.clipboard.writeText(data.sql || "").then(function () {
              copyBtn.textContent = "Copied!";
              setTimeout(function () {
                copyBtn.textContent = "Copy SQL";
              }, 1600);
            });
          }
        },
      },
    });

    panel.appendChild(
      _E(
        "div",
        { class: "bu-sql-header" },
        _E("span", { class: "bu-sql-caption", text: "UPDATE statement" }),
        copyBtn,
      ),
    );
    panel.appendChild(
      _E("pre", { class: "bu-sql-code", text: data.sql || "" }),
    );

    var paramKeys = Object.keys(data.sql_params || {});
    if (paramKeys.length) {
      var pTable = _E("table", { class: "bu-params-table" });
      pTable.appendChild(
        _E(
          "thead",
          null,
          _E(
            "tr",
            null,
            _E("th", { text: "Parameter" }),
            _E("th", { text: "Value" }),
          ),
        ),
      );
      var pBody = _E("tbody");
      paramKeys.forEach(function (k) {
        pBody.appendChild(
          _E(
            "tr",
            null,
            _E("td", null, _E("code", { text: ":" + k })),
            _E(
              "td",
              null,
              _E("code", { text: JSON.stringify(data.sql_params[k]) }),
            ),
          ),
        );
      });
      pTable.appendChild(pBody);
      panel.appendChild(pTable);
    }
  }

  function updateSubmitButton(state) {
    var data = state.previewData;
    if (state.isSubmitting) {
      state.submitBtn.disabled = true;
      state.submitBtn.textContent = "Updating…";
      return;
    }
    if (state.previewLoading || state.previewError || !data) {
      state.submitBtn.disabled = true;
      state.submitBtn.textContent = "Update rows";
      return;
    }
    var hasConversionBlocker = (data.conversion_errors || []).some(
      function (ce) {
        return ce.on_error === "fail" && ce.count > 0;
      },
    );
    var hasBlockers =
      (data.null_violations && data.null_violations.length > 0) ||
      (data.column_type_errors && data.column_type_errors.length > 0) ||
      hasConversionBlocker;
    var needsConfirm = !!(data.is_unfiltered && data.changed_count > 0);
    var confirmed = !needsConfirm || state.confirmAllCheckbox.checked;

    state.submitBtn.textContent =
      data.changed_count > 0
        ? "Update " + pluralize(data.changed_count, "row")
        : "No rows to update";
    state.submitBtn.disabled =
      data.changed_count === 0 || hasBlockers || !confirmed;
  }

  // =========================================================================
  // Execute Bulk Update, In-Place Table Refresh, and One-Click Undo
  // =========================================================================

  // The filter can match a different set of rows after a write or an undo.
  // Read counts and pagination from the same response as the new table body.
  function refreshTableCounts(doc, table) {
    document.title = doc.title;
    var wrapper = table.closest(".table-wrapper") || table;
    var newExport = doc.querySelector("#export-dialog");
    var total = newExport && newExport.dataset.rowsTotal;
    [bulkConfig(), bulkDeleteConfig()].forEach(function (config) {
      if (config) config.rowCount = total ? Number(total) : null;
    });
    var oldExport = document.querySelector("#export-dialog");
    if (newExport && oldExport) {
      ["rowsPage", "rowsMore", "rowsTotal", "countUrl"].forEach(function (key) {
        if (key in newExport.dataset)
          oldExport.dataset[key] = newExport.dataset[key];
        else delete oldExport.dataset[key];
      });
      oldExport
        .querySelectorAll("[data-export-rows]")
        .forEach(function (label) {
          var next = doc.getElementById(label.id);
          if (next) label.replaceWith(next);
        });
    }
    [
      ".table-summary",
      ".facet-results",
      ".page-position:not(.page-position-footer)",
      ".page-position-footer",
      ".zero-results",
    ].forEach(function (selector) {
      var old = document.querySelector(selector);
      var next = doc.querySelector(selector);
      if (old && next) old.replaceWith(next);
      else if (old) old.remove();
      else if (next) {
        if (next.matches(".page-position-footer, .zero-results"))
          wrapper.after(next);
        else wrapper.before(next);
      }
    });
    window.tableCount = null;
    if (window.initCountAll) window.initCountAll();
    if (window.initPagePosition) window.initPagePosition();
  }

  async function refreshTableInPlace(updatedColumns) {
    // Clear the backing set as well as the checkboxes. A selected row can
    // have moved to another page or stopped matching the filters entirely.
    selectionState.selected.clear();
    selectionState.lastClickedIndex = null;
    if (selectionState.active) syncRowCheckboxes();
    columnSuggestionsCache = {};
    var url = tableBaseUrl();
    url.search = location.search;
    try {
      var resp = await fetch(url.toString(), {
        cache: "no-store",
        headers: { Accept: "text/html" },
      });
      if (!resp.ok) {
        location.reload();
        return;
      }
      var html = await resp.text();
      var doc = new DOMParser().parseFromString(html, "text/html");
      var newTbody = doc.querySelector("table.rows-and-columns tbody");
      var oldTable = document.querySelector("table.rows-and-columns");
      var oldTbody = oldTable && oldTable.querySelector("tbody");
      if (newTbody && oldTbody) {
        refreshTableCounts(doc, oldTable);
        // Replace tbody in-place so thead column action cogs, sort links,
        // and drag-reorder listeners stay intact
        oldTbody.replaceWith(newTbody);
        if (selectionState.active) {
          injectSelectionColumn();
        }
        // Subtle flash pulse on cells in the updated columns
        if (updatedColumns && updatedColumns.length) {
          var ths = oldTable.querySelectorAll("thead th[data-column]");
          var colSet = new Set(updatedColumns);
          var matchedClassNames = [];
          ths.forEach(function (th) {
            if (colSet.has(th.getAttribute("data-column"))) {
              Array.prototype.forEach.call(th.classList, function (cls) {
                if (cls.indexOf("col-") === 0) {
                  matchedClassNames.push(cls);
                }
              });
            }
          });
          matchedClassNames.forEach(function (cls) {
            newTbody
              .querySelectorAll("td." + CSS.escape(cls))
              .forEach(function (td) {
                td.classList.add("bu-cell-flash");
              });
          });
        }
      } else {
        location.reload();
      }
    } catch (_err) {
      location.reload();
    }
  }

  function showBulkUpdateStatusBanner(manager, config, result) {
    var existing = document.querySelector(".bu-status-banner");
    if (existing) {
      existing.remove();
    }
    var banner = _E("div", {
      class: "bu-status-banner",
      attrs: { role: "status", "aria-live": "polite", tabindex: "-1" },
    });

    var mainRow = _E("div", { class: "bu-status-banner-main" });
    var msgText =
      "Updated " +
      pluralize(result.updated, "row") +
      " in " +
      config.tableName +
      (result.columns && result.columns.length
        ? " (" + result.columns.join(", ") + ")."
        : ".");
    var msgEl = _E("span", { class: "bu-status-banner-msg", text: msgText });
    mainRow.appendChild(msgEl);

    var actions = _E("div", { class: "bu-status-banner-actions" });
    var backupLink = null;

    if (result.undo_available && result.log_id) {
      if (result.undo_table && result.undo_table_url) {
        backupLink = _E("a", {
          class: "bu-status-link",
          href: result.undo_table_url,
          text: "Backup: " + result.undo_table,
          attrs: { title: "Inspect backup table (expires in 1 hour)" },
        });
        actions.appendChild(backupLink);
      }
      var undoBtn = _E("button", {
        type: "button",
        class: "bu-status-btn bu-status-btn-undo",
        text: "Undo update",
        on: {
          click: quickUndo(
            config.undoPath,
            result.log_id,
            "update",
            function (undoData) {
              msgEl.textContent =
                "Undid bulk update — restored " +
                pluralize(undoData.restored, "row") +
                ".";
              undoBtn.remove();
              if (backupLink) backupLink.remove();
            },
          ),
        },
      });
      actions.appendChild(undoBtn);
    }

    if (result.audit_log_url) {
      actions.appendChild(
        _E("a", {
          class: "bu-status-link",
          href: result.audit_log_url,
          text: "Audit log",
        }),
      );
    }

    var sqlDetail = null;
    if (result.sql) {
      sqlDetail = _E("pre", {
        class: "bu-status-sql",
        text: result.sql,
        hidden: true,
      });
      var sqlBtn = _E("button", {
        type: "button",
        class: "bu-status-btn",
        text: "View SQL",
        on: {
          click: function () {
            sqlDetail.hidden = !sqlDetail.hidden;
            sqlBtn.textContent = sqlDetail.hidden ? "View SQL" : "Hide SQL";
          },
        },
      });
      actions.appendChild(sqlBtn);
    }

    actions.appendChild(
      _E("button", {
        type: "button",
        class: "bu-status-dismiss",
        text: "×",
        attrs: { "aria-label": "Dismiss" },
        on: {
          click: function () {
            banner.remove();
          },
        },
      }),
    );

    mainRow.appendChild(actions);
    banner.appendChild(mainRow);
    if (sqlDetail) {
      banner.appendChild(sqlDetail);
    }

    var anchor =
      document.querySelector(".bulk-select-bar") ||
      document.querySelector(
        manager && manager.selectors
          ? manager.selectors.tableWrapper
          : ".table-wrapper",
      ) ||
      document.querySelector("section.content");
    if (anchor && anchor.classList && anchor.classList.contains("content")) {
      anchor.insertBefore(banner, anchor.firstChild);
    } else if (anchor && anchor.parentNode) {
      anchor.parentNode.insertBefore(banner, anchor);
    } else {
      document.body.appendChild(banner);
    }
    banner.focus({ preventScroll: true });
  }

  async function submitBulkUpdate(state) {
    if (state.isSubmitting || state.submitBtn.disabled) {
      return;
    }
    var built = buildSerializedOperations(state);
    var payload = {
      scope: currentScopePayload(state),
      operations: built.operations,
    };
    if (
      !built.operations.length ||
      built.incomplete.length ||
      state.previewPayload !== JSON.stringify(payload)
    ) {
      schedulePreview(state, true);
      return;
    }
    var data = state.previewData;
    var needsConfirmAll = !!(
      data &&
      data.is_unfiltered &&
      data.changed_count > 0
    );
    if (needsConfirmAll && !state.confirmAllCheckbox.checked) {
      return;
    }

    state.isSubmitting = true;
    state.modal.busy = true;
    state.builderError.hidden = true;
    updateSubmitButton(state);

    try {
      var resp = await fetch(state.config.path, {
        method: "POST",
        headers: {
          "Content-Type": "application/json",
          Accept: "application/json",
        },
        body: JSON.stringify({
          dry_run: false,
          ...payload,
          confirm_all_rows: needsConfirmAll && state.confirmAllCheckbox.checked,
        }),
      });
      var result = await resp.json().catch(function () {
        return null;
      });
      if (!resp.ok || !result || result.ok === false) {
        throw rowMutationRequestError(resp, result);
      }

      await refreshTableInPlace(result.columns || []);
      state.isSubmitting = false;
      state.modal.busy = false;
      state.modal.close({ restoreFocus: false });

      syncToolbarUndoButton(result.undo_entry || null);
      showBulkUpdateStatusBanner(state.manager, state.config, result);
    } catch (err) {
      state.isSubmitting = false;
      state.modal.busy = false;
      state.builderError.hidden = false;
      state.builderError.textContent = err.message || "Bulk update failed";
      updateSubmitButton(state);
    }
  }

  function renderProposalBanner(bannerEl, note, warnings) {
    bannerEl.textContent = "";
    var hasNote = !!(note && String(note).trim());
    var hasWarnings = !!(warnings && warnings.length);
    if (!hasNote && !hasWarnings) {
      bannerEl.hidden = true;
      return;
    }
    bannerEl.hidden = false;
    if (hasNote) {
      var noteRow = _E("div", { class: "bu-proposal-note" });
      noteRow.appendChild(
        _E("span", { class: "bu-proposal-badge", text: "Suggested" }),
      );
      noteRow.appendChild(
        _E("span", { class: "bu-proposal-text", text: String(note).trim() }),
      );
      bannerEl.appendChild(noteRow);
    }
    if (hasWarnings) {
      warnings.forEach(function (w) {
        bannerEl.appendChild(
          _E("div", { class: "bu-proposal-warning", text: w }),
        );
      });
    }
  }

  function openBulkUpdateDialog(button, manager, options) {
    var config = bulkConfig();
    if (!config || !config.columns || !config.columns.length) {
      DatasetteModal.alert({
        message:
          "This table has no editable non-primary-key columns to bulk update.",
      });
      return;
    }
    var opts = options || {};
    var state = ensureDialog(manager);
    state.config = config;
    var explicitPks =
      Array.isArray(opts.pks) && opts.pks.length
        ? opts.pks.map(String)
        : opts.scope && Array.isArray(opts.scope.pks) && opts.scope.pks.length
          ? opts.scope.pks.map(String)
          : null;
    state.pks = explicitPks;

    state.titleEl.textContent = opts.title ? String(opts.title) : "Bulk update";
    state.tableMeta.textContent = config.tableName;
    state.builderError.hidden = true;
    state.confirmAllCheckbox.checked = false;
    state.changedOnly =
      typeof opts.changedOnly === "boolean" ? opts.changedOnly : true;
    state.changedOnlyCheckbox.checked = state.changedOnly;
    state.previewData = null;
    state.previewError = null;
    state.operations = [];
    setActiveTab(
      state,
      opts.tab === "sql" || opts.tab === "history" ? opts.tab : "diff",
    );

    var effectivePksCount = stateSelectedPks(state).length;
    if (explicitPks && explicitPks.length) {
      state.scopeMode = "pks";
    } else if (opts.forceScopeMode === "pks" && effectivePksCount > 0) {
      state.scopeMode = "pks";
    } else if (opts.forceScopeMode === "filter") {
      state.scopeMode = "filter";
    } else {
      state.scopeMode = effectivePksCount > 0 ? "pks" : "filter";
    }

    renderScopeStrip(state);

    var rawOps = Array.isArray(opts.operations)
      ? opts.operations
      : opts.operation
        ? [opts.operation]
        : null;
    var hydrateWarnings = [];
    if (rawOps && rawOps.length) {
      var seenCols = new Set();
      rawOps.forEach(function (rawOp) {
        var res = hydrateOperation(rawOp, config);
        if (res.warning) {
          hydrateWarnings.push(res.warning);
          return;
        }
        if (seenCols.has(res.op.column)) {
          hydrateWarnings.push(
            "Skipped duplicate operation on column " + res.op.column + ".",
          );
          return;
        }
        seenCols.add(res.op.column);
        state.operations.push(res.op);
      });
    }

    renderProposalBanner(state.proposalBanner, opts.note, hydrateWarnings);

    if (state.operations.length) {
      renderOperations(state);
      state.operations.forEach(function (op) {
        if (op.op === "map_values") {
          loadDistinctValuesForOp(state, op);
        }
      });
      schedulePreview(state, true);
    } else {
      addOperationCard(state, opts.initialColumn || null);
    }

    state.modal.show({
      returnFocusTo: opts.returnFocusTo || button,
      initialFocus: function () {
        var firstInput = state.opList.querySelector("input, select, textarea");
        if (firstInput) {
          firstInput.focus();
        }
      },
    });
  }

  // =========================================================================
  // Bulk Delete Confirmation Dialog
  // =========================================================================

  function ensureDeleteDialog(manager) {
    if (deleteDialogState) {
      deleteDialogState.manager = manager;
      return deleteDialogState;
    }
    var modal = DatasetteModal.create();
    var dialog = modal.dialog;
    dialog.id = BULK_DELETE_DIALOG_ID;
    dialog.className = "bulk-update-dialog bulk-delete-dialog";
    dialog.setAttribute("aria-labelledby", "bulk-delete-title");
    dialog.innerHTML = `
      <div class="modal-header bu-header bd-header">
        <div class="bu-header-title-wrap">
          <h2 class="modal-title" id="bulk-delete-title">Bulk delete</h2>
          <span class="modal-meta bd-table-meta"></span>
        </div>
        <button type="button" class="bu-close-btn bd-close-btn" aria-label="Close">
          <svg aria-hidden="true" width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M18 6 6 18"/><path d="m6 6 12 12"/></svg>
        </button>
      </div>
      <div class="bu-proposal-banner bd-proposal-banner" hidden></div>
      <div class="bu-scope-strip bd-scope-strip"></div>
      <div class="bd-body">
        <div class="bd-impact-bar"></div>
        <div class="bu-alerts bd-alerts" aria-live="polite"></div>
        <div class="bu-preview-toolbar">
          <div class="bu-preview-tabs" role="tablist">
            <button type="button" class="bu-tab is-active" role="tab" aria-selected="true" data-bd-tab="rows">Rows to delete</button>
            <button type="button" class="bu-tab" role="tab" aria-selected="false" data-bd-tab="sql">Generated SQL</button>
            <button type="button" class="bu-tab" role="tab" aria-selected="false" data-bd-tab="history">Audit log</button>
          </div>
        </div>
        <div class="bu-preview-content bd-content">
          <div class="bd-rows-panel" role="tabpanel"></div>
          <div class="bd-sql-panel" role="tabpanel" hidden></div>
          <div class="bd-history-panel" role="tabpanel" hidden></div>
        </div>
        <p class="bu-builder-error bd-error" role="alert" hidden></p>
      </div>
      <div class="modal-footer bu-footer">
        <div class="bu-footer-left">
          <label class="bu-confirm-all-wrap bd-confirm-all-wrap" hidden>
            <input type="checkbox" class="bd-confirm-all-checkbox">
            <span class="bd-confirm-all-label"></span>
          </label>
          <span class="bu-undo-hint bd-undo-hint" hidden></span>
        </div>
        <div class="bu-footer-actions">
          <button type="button" class="modal-btn modal-btn-ghost bd-cancel-btn">Cancel</button>
          <button type="button" class="modal-btn modal-btn-danger bd-submit-btn" disabled>Delete rows</button>
        </div>
      </div>
    `;
    document.body.appendChild(modal);

    deleteDialogState = {
      modal: modal,
      dialog: dialog,
      manager: manager,
      config: null,
      scopeMode: "filter",
      pks: null,
      activeTab: "rows",
      previewSeq: 0,
      previewLoading: false,
      previewData: null,
      previewError: null,
      isSubmitting: false,
      titleEl: dialog.querySelector("#bulk-delete-title"),
      tableMeta: dialog.querySelector(".bd-table-meta"),
      proposalBanner: dialog.querySelector(".bd-proposal-banner"),
      closeBtn: dialog.querySelector(".bd-close-btn"),
      scopeStrip: dialog.querySelector(".bd-scope-strip"),
      impactBar: dialog.querySelector(".bd-impact-bar"),
      alerts: dialog.querySelector(".bd-alerts"),
      tabs: dialog.querySelectorAll("[data-bd-tab]"),
      rowsPanel: dialog.querySelector(".bd-rows-panel"),
      sqlPanel: dialog.querySelector(".bd-sql-panel"),
      historyPanel: dialog.querySelector(".bd-history-panel"),
      errorEl: dialog.querySelector(".bd-error"),
      confirmAllWrap: dialog.querySelector(".bd-confirm-all-wrap"),
      confirmAllCheckbox: dialog.querySelector(".bd-confirm-all-checkbox"),
      confirmAllLabel: dialog.querySelector(".bd-confirm-all-label"),
      undoHint: dialog.querySelector(".bd-undo-hint"),
      cancelBtn: dialog.querySelector(".bd-cancel-btn"),
      submitBtn: dialog.querySelector(".bd-submit-btn"),
    };

    deleteDialogState.closeBtn.addEventListener("click", function () {
      modal.requestClose("cancel");
    });
    deleteDialogState.cancelBtn.addEventListener("click", function () {
      modal.requestClose("cancel");
    });
    deleteDialogState.tabs.forEach(function (tab) {
      tab.addEventListener("click", function () {
        setDeleteActiveTab(deleteDialogState, tab.getAttribute("data-bd-tab"));
      });
    });
    deleteDialogState.confirmAllCheckbox.addEventListener(
      "change",
      function () {
        updateDeleteSubmitButton(deleteDialogState);
      },
    );
    deleteDialogState.submitBtn.addEventListener("click", function () {
      submitBulkDelete(deleteDialogState);
    });
    dialog.addEventListener("close", function () {
      deleteDialogState.previewSeq++;
      deleteDialogState.isSubmitting = false;
      deleteDialogState.modal.busy = false;
    });

    return deleteDialogState;
  }

  function setDeleteActiveTab(state, tabName) {
    state.activeTab = tabName;
    state.tabs.forEach(function (tab) {
      var active = tab.getAttribute("data-bd-tab") === tabName;
      tab.classList.toggle("is-active", active);
      tab.setAttribute("aria-selected", active ? "true" : "false");
    });
    state.rowsPanel.hidden = tabName !== "rows";
    state.sqlPanel.hidden = tabName !== "sql";
    state.historyPanel.hidden = tabName !== "history";
    if (tabName === "history") {
      loadDeleteHistoryPanel(state);
    }
  }

  async function loadDeleteHistoryPanel(state) {
    var config = state.config;
    var panel = state.historyPanel;
    if (!config || !config.historyPath) {
      return;
    }
    panel.textContent = "";
    panel.appendChild(
      _E("div", { class: "bu-empty-preview", text: "Loading audit log…" }),
    );
    try {
      var resp = await fetch(config.historyPath, {
        headers: { Accept: "application/json" },
      });
      var data = await resp.json().catch(function () {
        return null;
      });
      if (!resp.ok || !data || data.ok === false) {
        throw rowMutationRequestError(resp, data);
      }
      renderHistoryPanelInto(panel, config, data, async function () {
        if (state.scopeMode === "pks" && !stateSelectedPks(state).length) {
          state.modal.close();
          return;
        }
        renderDeleteScopeStrip(state);
        runDeletePreview(state);
        await loadDeleteHistoryPanel(state);
      });
    } catch (err) {
      panel.textContent = "";
      panel.appendChild(
        _E("div", {
          class: "bu-alert bu-alert-error",
          text: err.message || "Could not load audit log",
        }),
      );
    }
  }

  function renderDeleteScopeStrip(state) {
    var config = state.config;
    var strip = state.scopeStrip;
    strip.textContent = "";

    var explicitPks = Array.isArray(state.pks) && state.pks.length > 0;
    var selectedCount = stateSelectedPks(state).length;
    var left = _E("div", { class: "bu-scope-left" });
    left.appendChild(_E("span", { class: "bu-scope-label", text: "Target:" }));

    if (selectedCount > 0) {
      var seg = _E("div", {
        class: "bu-segmented",
        attrs: { role: "group", "aria-label": "Delete scope" },
      });
      seg.appendChild(
        _E("button", {
          type: "button",
          class: "bu-seg-btn" + (state.scopeMode === "pks" ? " is-active" : ""),
          text: pluralize(selectedCount, "selected row"),
          on: {
            click: function () {
              if (state.scopeMode !== "pks") {
                state.scopeMode = "pks";
                state.confirmAllCheckbox.checked = false;
                renderDeleteScopeStrip(state);
                runDeletePreview(state);
              }
            },
          },
        }),
      );
      var filterLabel = config.hasFilters
        ? "Filtered rows" +
          (typeof config.rowCount === "number"
            ? " (" + formatNumber(config.rowCount) + ")"
            : "")
        : "All rows" +
          (typeof config.rowCount === "number"
            ? " (" + formatNumber(config.rowCount) + ")"
            : "");
      seg.appendChild(
        _E("button", {
          type: "button",
          class:
            "bu-seg-btn" + (state.scopeMode === "filter" ? " is-active" : ""),
          text: filterLabel,
          on: {
            click: function () {
              if (state.scopeMode !== "filter") {
                state.scopeMode = "filter";
                state.confirmAllCheckbox.checked = false;
                renderDeleteScopeStrip(state);
                runDeletePreview(state);
              }
            },
          },
        }),
      );
      left.appendChild(seg);
    }

    var badge = _E("span", { class: "bu-scope-pill" });
    if (state.scopeMode === "pks") {
      badge.classList.add("bu-scope-pill-selected");
      badge.textContent = explicitPks
        ? "Only the " + pluralize(selectedCount, "specified row")
        : "Only the " +
          pluralize(selectedCount, "row") +
          " checked on this page";
    } else if (config.hasFilters) {
      badge.classList.add("bu-scope-pill-filtered");
      badge.textContent = config.filterDescription || "Active table filters";
    } else {
      badge.classList.add("bu-scope-pill-danger");
      badge.textContent = "Entire table (no filters active)";
    }
    left.appendChild(badge);
    strip.appendChild(left);
  }

  async function runDeletePreview(state) {
    invalidatePreview(state);
    var seq = state.previewSeq;
    var payload = { scope: currentScopePayload(state) };
    state.errorEl.hidden = true;
    state.rowsPanel.classList.add("is-loading");
    updateDeleteSubmitButton(state);

    try {
      var resp = await fetch(state.config.path, {
        method: "POST",
        headers: {
          "Content-Type": "application/json",
          Accept: "application/json",
        },
        body: JSON.stringify({
          dry_run: true,
          ...payload,
          preview_limit: 25,
        }),
      });
      var data = await resp.json().catch(function () {
        return null;
      });
      if (seq !== state.previewSeq) {
        return;
      }
      state.previewLoading = false;
      state.rowsPanel.classList.remove("is-loading");
      if (!resp.ok || !data || data.ok === false) {
        state.previewData = null;
        state.previewError = rowMutationRequestError(resp, data).message;
        state.impactBar.textContent = "";
        state.alerts.textContent = "";
        state.alerts.appendChild(
          _E("div", {
            class: "bu-alert bu-alert-error",
            text: state.previewError,
          }),
        );
        state.rowsPanel.textContent = "";
        state.sqlPanel.textContent = "";
      } else {
        acceptPreview(state, payload, data, renderDeleteScopeStrip);
        renderDeletePreviewResult(state, data);
      }
    } catch (err) {
      if (seq !== state.previewSeq) {
        return;
      }
      state.previewLoading = false;
      state.rowsPanel.classList.remove("is-loading");
      state.previewData = null;
      state.previewError = err.message || "Preview failed";
      state.alerts.textContent = "";
      state.alerts.appendChild(
        _E("div", {
          class: "bu-alert bu-alert-error",
          text: state.previewError,
        }),
      );
    }
    updateDeleteSubmitButton(state);
  }

  function renderDeletePreviewResult(state, data) {
    state.impactBar.textContent = "";
    var card = _E(
      "div",
      {
        class: "bd-impact-summary" + (data.scope_count > 0 ? " is-danger" : ""),
      },
      _E("div", {
        class: "bd-impact-count",
        text: pluralize(data.scope_count, "row") + " will be deleted",
      }),
      _E("div", {
        class: "bd-impact-sub",
        text:
          data.scope_count > 0
            ? "Undo available for 1 hour."
            : "No rows match the current scope.",
      }),
    );
    state.impactBar.appendChild(card);

    state.alerts.textContent = "";
    (data.warnings || []).forEach(function (w) {
      state.alerts.appendChild(
        _E("div", {
          class: data.is_unfiltered
            ? "bu-alert bu-alert-error"
            : "bu-alert bu-alert-warn",
          text: w,
        }),
      );
    });

    // Rows preview table
    var panel = state.rowsPanel;
    panel.textContent = "";
    if (!data.preview_rows || !data.preview_rows.length) {
      panel.appendChild(
        _E("div", {
          class: "bu-empty-preview",
          text: "No rows match the current scope.",
        }),
      );
    } else {
      var wrap = _E("div", { class: "bu-diff-table-wrap" });
      var table = _E("table", { class: "bu-diff-table bd-preview-table" });
      var cols = data.preview_columns || [];
      var headRow = _E("tr", null, _E("th", { text: "Row" }));
      cols.forEach(function (c) {
        headRow.appendChild(_E("th", { text: c }));
      });
      table.appendChild(_E("thead", null, headRow));

      var tbody = _E("tbody");
      data.preview_rows.forEach(function (row) {
        var tr = _E("tr", { class: "bd-row-to-delete" });
        var pkTd = _E("td", { class: "bu-diff-pk-cell" });
        pkTd.appendChild(_E("code", { text: row.pk_display }));
        if (row.label) {
          pkTd.appendChild(
            _E("span", { class: "bu-diff-row-label", text: row.label }),
          );
        }
        tr.appendChild(pkTd);
        cols.forEach(function (c) {
          var td = _E("td");
          td.appendChild(renderValueBadge(row.values ? row.values[c] : null));
          tr.appendChild(td);
        });
        tbody.appendChild(tr);
      });
      table.appendChild(tbody);
      wrap.appendChild(table);
      panel.appendChild(wrap);

      if (data.preview_truncated) {
        panel.appendChild(
          _E("p", {
            class: "bu-diff-footnote",
            text:
              "Showing first " +
              formatNumber(data.preview_rows.length) +
              " of " +
              pluralize(data.scope_count, "row") +
              " to be deleted.",
          }),
        );
      }
    }

    // Generated SQL panel
    renderSqlPanelInto(state.sqlPanel, data, "DELETE statement");

    // Footer safety
    var needsConfirmAll = !!(data.is_unfiltered && data.scope_count > 0);
    state.confirmAllWrap.hidden = !needsConfirmAll;
    if (needsConfirmAll) {
      state.confirmAllLabel.textContent =
        "Confirm deleting all " +
        pluralize(data.scope_count, "row") +
        " in " +
        state.config.tableName;
      state.undoHint.hidden = true;
    } else if (data.scope_count > 0) {
      state.undoHint.hidden = false;
      state.undoHint.textContent = "Undo available for 1 hour.";
    } else {
      state.undoHint.hidden = true;
    }
  }

  function renderSqlPanelInto(panel, data, captionText) {
    panel.textContent = "";
    var copyBtn = _E("button", {
      type: "button",
      class: "bu-chip bu-copy-sql-btn",
      text: "Copy SQL",
      on: {
        click: function () {
          if (navigator.clipboard && navigator.clipboard.writeText) {
            navigator.clipboard.writeText(data.sql || "").then(function () {
              copyBtn.textContent = "Copied!";
              setTimeout(function () {
                copyBtn.textContent = "Copy SQL";
              }, 1600);
            });
          }
        },
      },
    });

    panel.appendChild(
      _E(
        "div",
        { class: "bu-sql-header" },
        _E("span", { class: "bu-sql-caption", text: captionText }),
        copyBtn,
      ),
    );
    panel.appendChild(
      _E("pre", { class: "bu-sql-code", text: data.sql || "" }),
    );

    var paramKeys = Object.keys(data.sql_params || {});
    if (paramKeys.length) {
      var pTable = _E("table", { class: "bu-params-table" });
      pTable.appendChild(
        _E(
          "thead",
          null,
          _E(
            "tr",
            null,
            _E("th", { text: "Parameter" }),
            _E("th", { text: "Value" }),
          ),
        ),
      );
      var pBody = _E("tbody");
      paramKeys.forEach(function (k) {
        pBody.appendChild(
          _E(
            "tr",
            null,
            _E("td", null, _E("code", { text: ":" + k })),
            _E(
              "td",
              null,
              _E("code", { text: JSON.stringify(data.sql_params[k]) }),
            ),
          ),
        );
      });
      pTable.appendChild(pBody);
      panel.appendChild(pTable);
    }
  }

  function updateDeleteSubmitButton(state) {
    var data = state.previewData;
    if (state.isSubmitting) {
      state.submitBtn.disabled = true;
      state.submitBtn.textContent = "Deleting…";
      return;
    }
    if (state.previewLoading || state.previewError || !data) {
      state.submitBtn.disabled = true;
      state.submitBtn.textContent = "Delete rows";
      return;
    }
    var needsConfirm = !!(data.is_unfiltered && data.scope_count > 0);
    var confirmed = !needsConfirm || state.confirmAllCheckbox.checked;
    state.submitBtn.textContent =
      data.scope_count > 0
        ? "Delete " + pluralize(data.scope_count, "row")
        : "No rows to delete";
    state.submitBtn.disabled = data.scope_count === 0 || !confirmed;
  }

  function showBulkDeleteStatusBanner(manager, config, result) {
    var existing = document.querySelector(".bu-status-banner");
    if (existing) {
      existing.remove();
    }
    var banner = _E("div", {
      class: "bu-status-banner",
      attrs: { role: "status", "aria-live": "polite", tabindex: "-1" },
    });

    var mainRow = _E("div", { class: "bu-status-banner-main" });
    var msgEl = _E("span", {
      class: "bu-status-banner-msg",
      text:
        "Deleted " +
        pluralize(result.deleted, "row") +
        " from " +
        config.tableName +
        ".",
    });
    mainRow.appendChild(msgEl);

    var actions = _E("div", { class: "bu-status-banner-actions" });
    var backupLink = null;

    if (result.undo_available && result.log_id) {
      if (result.undo_table && result.undo_table_url) {
        backupLink = _E("a", {
          class: "bu-status-link",
          href: result.undo_table_url,
          text: "Backup: " + result.undo_table,
          attrs: { title: "Inspect backup table (expires in 1 hour)" },
        });
        actions.appendChild(backupLink);
      }
      var undoBtn = _E("button", {
        type: "button",
        class: "bu-status-btn bu-status-btn-undo",
        text: "Undo delete",
        on: {
          click: quickUndo(config.undoPath, result.log_id, "delete"),
        },
      });
      actions.appendChild(undoBtn);
    }

    if (result.audit_log_url) {
      actions.appendChild(
        _E("a", {
          class: "bu-status-link",
          href: result.audit_log_url,
          text: "Audit log",
        }),
      );
    }

    var sqlDetail = null;
    if (result.sql) {
      sqlDetail = _E("pre", {
        class: "bu-status-sql",
        text: result.sql,
        hidden: true,
      });
      var sqlBtn = _E("button", {
        type: "button",
        class: "bu-status-btn",
        text: "View SQL",
        on: {
          click: function () {
            sqlDetail.hidden = !sqlDetail.hidden;
            sqlBtn.textContent = sqlDetail.hidden ? "View SQL" : "Hide SQL";
          },
        },
      });
      actions.appendChild(sqlBtn);
    }

    actions.appendChild(
      _E("button", {
        type: "button",
        class: "bu-status-dismiss",
        text: "×",
        attrs: { "aria-label": "Dismiss" },
        on: {
          click: function () {
            banner.remove();
          },
        },
      }),
    );

    mainRow.appendChild(actions);
    banner.appendChild(mainRow);
    if (sqlDetail) {
      banner.appendChild(sqlDetail);
    }

    var anchor =
      document.querySelector(".bulk-select-bar") ||
      document.querySelector(
        manager && manager.selectors
          ? manager.selectors.tableWrapper
          : ".table-wrapper",
      ) ||
      document.querySelector("section.content");
    if (anchor && anchor.classList && anchor.classList.contains("content")) {
      anchor.insertBefore(banner, anchor.firstChild);
    } else if (anchor && anchor.parentNode) {
      anchor.parentNode.insertBefore(banner, anchor);
    } else {
      document.body.appendChild(banner);
    }
    banner.focus({ preventScroll: true });
  }

  async function submitBulkDelete(state) {
    if (state.isSubmitting || state.submitBtn.disabled) {
      return;
    }
    var payload = { scope: currentScopePayload(state) };
    if (state.previewPayload !== JSON.stringify(payload)) {
      runDeletePreview(state);
      return;
    }
    var data = state.previewData;
    var needsConfirmAll = !!(
      data &&
      data.is_unfiltered &&
      data.scope_count > 0
    );
    if (needsConfirmAll && !state.confirmAllCheckbox.checked) {
      return;
    }

    state.isSubmitting = true;
    state.modal.busy = true;
    state.errorEl.hidden = true;
    updateDeleteSubmitButton(state);

    try {
      var resp = await fetch(state.config.path, {
        method: "POST",
        headers: {
          "Content-Type": "application/json",
          Accept: "application/json",
        },
        body: JSON.stringify({
          dry_run: false,
          ...payload,
          confirm_all_rows: needsConfirmAll && state.confirmAllCheckbox.checked,
        }),
      });
      var result = await resp.json().catch(function () {
        return null;
      });
      if (!resp.ok || !result || result.ok === false) {
        throw rowMutationRequestError(resp, result);
      }

      await refreshTableInPlace([]);
      state.isSubmitting = false;
      state.modal.busy = false;
      state.modal.close({ restoreFocus: false });

      syncToolbarUndoButton(result.undo_entry || null);
      showBulkDeleteStatusBanner(state.manager, state.config, result);
    } catch (err) {
      state.isSubmitting = false;
      state.modal.busy = false;
      state.errorEl.hidden = false;
      state.errorEl.textContent = err.message || "Bulk delete failed";
      updateDeleteSubmitButton(state);
    }
  }

  function openBulkDeleteDialog(button, manager, options) {
    var config = bulkDeleteConfig();
    if (!config) {
      return;
    }
    var opts = options || {};
    var state = ensureDeleteDialog(manager);
    state.config = config;
    var explicitPks =
      Array.isArray(opts.pks) && opts.pks.length
        ? opts.pks.map(String)
        : opts.scope && Array.isArray(opts.scope.pks) && opts.scope.pks.length
          ? opts.scope.pks.map(String)
          : null;
    state.pks = explicitPks;

    state.titleEl.textContent = opts.title ? String(opts.title) : "Bulk delete";
    state.tableMeta.textContent = config.tableName;
    renderProposalBanner(state.proposalBanner, opts.note, null);
    state.errorEl.hidden = true;
    state.confirmAllCheckbox.checked = false;
    state.previewData = null;
    state.previewError = null;
    setDeleteActiveTab(
      state,
      opts.tab === "sql" || opts.tab === "history" ? opts.tab : "rows",
    );

    var effectivePksCount = stateSelectedPks(state).length;
    if (explicitPks && explicitPks.length) {
      state.scopeMode = "pks";
    } else if (opts.forceScopeMode === "pks" && effectivePksCount > 0) {
      state.scopeMode = "pks";
    } else if (opts.forceScopeMode === "filter") {
      state.scopeMode = "filter";
    } else {
      state.scopeMode = effectivePksCount > 0 ? "pks" : "filter";
    }

    renderDeleteScopeStrip(state);
    runDeletePreview(state);

    state.modal.show({
      returnFocusTo: opts.returnFocusTo || button,
      initialFocus: state.cancelBtn,
    });
  }

  // =========================================================================
  // Toolbar Bulk Undo Confirmation Dialog (LIFO + Live Expiry Countdown)
  // =========================================================================

  function formatCountdown(ms) {
    if (isNaN(ms) || ms <= 0) {
      return "Expired";
    }
    var totalSeconds = Math.ceil(ms / 1000);
    var days = Math.floor(totalSeconds / 86400);
    var hours = Math.floor((totalSeconds % 86400) / 3600);
    var minutes = Math.floor((totalSeconds % 3600) / 60);
    var seconds = totalSeconds % 60;
    if (days > 0) {
      if (hours > 0) {
        return days + "d " + hours + "h " + minutes + "m";
      }
      if (minutes > 0) {
        return days + "d " + minutes + "m";
      }
      return days + "d";
    }
    if (hours > 0) {
      return (
        hours + "h " + minutes + "m " + String(seconds).padStart(2, "0") + "s"
      );
    }
    if (minutes > 0) {
      return minutes + "m " + String(seconds).padStart(2, "0") + "s";
    }
    return seconds + "s";
  }

  async function requestUndoJson(path, options) {
    var response = await fetch(path, options);
    var data = await response.json().catch(function () {
      return null;
    });
    if (!response.ok || !data || data.ok === false) {
      var error = rowMutationRequestError(response, data);
      error.status = response.status;
      error.data = data;
      throw error;
    }
    return data;
  }

  async function applyUndo(path, id, action) {
    var data = await requestUndoJson(path, {
      method: "POST",
      headers: {
        "Content-Type": "application/json",
        Accept: "application/json",
      },
      body: JSON.stringify({ log_id: id, flash: action === "delete" }),
    });
    if (action === "delete") {
      location.reload();
      return;
    }
    await refreshTableInPlace(data.columns);
    syncToolbarUndoButton(data.next_undo || null);
    return data;
  }

  // The status banner and history panel allow a one-click undo. After a
  // failure, even reopening from that shortcut must go through a preview.
  function quickUndo(path, id, action, onUndone) {
    var checkFirst = false;
    return async function (event) {
      var button = event.currentTarget;
      if (checkFirst) {
        showUndoDialog(button, id, onUndone);
        return;
      }
      button.disabled = true;
      button.textContent = "Undoing…";
      try {
        var data = await applyUndo(path, id, action);
      } catch (err) {
        checkFirst = true;
        button.textContent = "Check again";
        button.disabled = false;
        showUndoDialog(button, id, onUndone, err);
        return;
      }
      if (data && onUndone) await onUndone(data);
    };
  }

  function ensureUndoDialog() {
    if (undoDialogState) return undoDialogState;
    var modal = DatasetteModal.create();
    var dialog = modal.dialog;
    dialog.id = BULK_UNDO_DIALOG_ID;
    dialog.className = "bulk-update-dialog bulk-undo-dialog";
    dialog.setAttribute("aria-labelledby", "bulk-undo-title");
    dialog.innerHTML = `
      <div class="modal-header bu-header">
        <div class="bu-header-title-wrap">
          <h2 class="modal-title" id="bulk-undo-title">Undo last bulk operation</h2>
          <span class="modal-meta bundo-table-meta"></span>
        </div>
        <button type="button" class="bu-close-btn bundo-close-btn" aria-label="Close">
          <svg aria-hidden="true" width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M18 6 6 18"/><path d="m6 6 12 12"/></svg>
        </button>
      </div>
      <div class="bundo-body">
        <div class="bu-builder-error bundo-error" role="alert" hidden></div>
        <div class="bundo-summary"></div>
        <div class="bundo-preview"></div>
        <div class="bundo-sql-wrap"></div>
      </div>
      <div class="modal-footer bu-footer">
        <div class="bu-footer-left">
          <span class="bu-undo-hint bundo-stack-hint" hidden></span>
        </div>
        <div class="bu-footer-actions">
          <button type="button" class="modal-btn modal-btn-ghost bundo-cancel-btn">Cancel</button>
          <button type="button" class="modal-btn modal-btn-primary bundo-submit-btn" disabled>Undo</button>
        </div>
      </div>
    `;
    document.body.appendChild(modal);

    undoDialogState = {
      modal: modal,
      dialog: dialog,
      entry: null,
      logId: null,
      onUndone: null,
      previewController: null,
      expiresAtMs: null,
      countdownTimer: null,
      isSubmitting: false,
      title: dialog.querySelector("#bulk-undo-title"),
      tableMeta: dialog.querySelector(".bundo-table-meta"),
      closeBtn: dialog.querySelector(".bundo-close-btn"),
      summary: dialog.querySelector(".bundo-summary"),
      preview: dialog.querySelector(".bundo-preview"),
      sqlWrap: dialog.querySelector(".bundo-sql-wrap"),
      errorEl: dialog.querySelector(".bundo-error"),
      stackHint: dialog.querySelector(".bundo-stack-hint"),
      cancelBtn: dialog.querySelector(".bundo-cancel-btn"),
      submitBtn: dialog.querySelector(".bundo-submit-btn"),
      expiryPill: null,
    };

    undoDialogState.closeBtn.addEventListener("click", function () {
      modal.requestClose("cancel");
    });
    undoDialogState.cancelBtn.addEventListener("click", function () {
      modal.requestClose("cancel");
    });
    undoDialogState.submitBtn.addEventListener("click", function () {
      if (undoDialogState.entry) {
        submitToolbarUndo(undoDialogState);
      } else {
        loadUndoPreview(undoDialogState);
      }
    });
    dialog.addEventListener("close", function () {
      if (dialog.open) return;
      clearUndoContent(undoDialogState);
      undoDialogState.onUndone = null;
      undoDialogState.isSubmitting = false;
      undoDialogState.modal.busy = false;
    });

    return undoDialogState;
  }

  function updateUndoCountdown(state) {
    if (!state.expiryPill || !state.expiresAtMs) {
      return;
    }
    var remaining = state.expiresAtMs - Date.now();
    if (remaining <= 0) {
      state.expiryPill.textContent = "Backup expired";
      state.expiryPill.classList.remove("is-soon");
      state.expiryPill.classList.add("is-expired");
      state.submitBtn.disabled = true;
      state.submitBtn.textContent = "Backup expired";
      if (state.countdownTimer) {
        clearInterval(state.countdownTimer);
        state.countdownTimer = null;
      }
      if (state.extendBtn) state.extendBtn.hidden = true;
      if (bulkUndoEntry()?.id === state.logId) syncToolbarUndoButton(null);
      return;
    }
    state.expiryPill.textContent = "Expires in " + formatCountdown(remaining);
    state.expiryPill.classList.toggle("is-soon", remaining < 10 * 60 * 1000);
    state.expiryPill.classList.remove("is-expired");
  }

  function setUndoExpiry(state, entry) {
    clearInterval(state.countdownTimer);
    state.countdownTimer = null;
    if (entry.never_expires || !entry.expires_at) {
      state.expiresAtMs = null;
      state.expiryPill.textContent = "Never expires";
      return;
    }
    state.expiresAtMs =
      typeof entry.seconds_remaining === "number"
        ? Date.now() + entry.seconds_remaining * 1000
        : Date.parse(entry.expires_at);
    state.countdownTimer = setInterval(function () {
      updateUndoCountdown(state);
    }, 1000);
    updateUndoCountdown(state);
  }

  async function extendUndoBackup(state, entry, status) {
    if (state.modal.busy || state.extendBtn.disabled) return;
    state.modal.busy = true;
    state.extendBtn.disabled = true;
    state.submitBtn.disabled = true;
    status.textContent = "Extending backup…";
    status.classList.remove("is-error");
    try {
      var result = await requestUndoJson(entry.expiry_path, {
        method: "POST",
        headers: {
          "Content-Type": "application/json",
          Accept: "application/json",
        },
        body: JSON.stringify({ action: "extend_24h" }),
      });
      setUndoExpiry(state, result);
      status.textContent = "Backup extended by 24 hours.";
      // The original status banner may still be visible behind this dialog.
      document
        .querySelectorAll(".bu-status-link, .bu-history-backup-link")
        .forEach(function (link) {
          if (link.getAttribute("href") === entry.undo_table_url) {
            link.title =
              "View backup (" + formatRemainingTime(result.expires_at) + ")";
          }
        });
    } catch (err) {
      status.classList.add("is-error");
      status.textContent = err.message || "Could not extend backup.";
    } finally {
      state.modal.busy = false;
      state.extendBtn.disabled = false;
      state.submitBtn.disabled =
        state.expiresAtMs !== null && state.expiresAtMs <= Date.now();
    }
  }

  function renderUndoSummary(state, entry) {
    var card = _E("div", { class: "bundo-summary-card" });
    var topRow = _E("div", { class: "bundo-summary-top" });
    var headline =
      entry.action === "delete"
        ? pluralize(entry.row_count, "deleted row")
        : pluralize(entry.row_count, "updated row") +
          (entry.columns && entry.columns.length
            ? " (" + entry.columns.join(", ") + ")"
            : "");
    topRow.appendChild(_E("div", { class: "bundo-headline", text: headline }));

    state.expiryPill = _E("span", { class: "bundo-expiry-pill" });
    var retention = _E("div", { class: "bundo-retention" }, state.expiryPill);
    var status = _E("span", {
      class: "bundo-extension-status",
      attrs: { role: "status" },
    });
    if (entry.expiry_path && entry.expires_at && !entry.never_expires) {
      state.extendBtn = _E("button", {
        type: "button",
        class: "modal-btn modal-btn-ghost bundo-extend-btn",
        text: "Extend backup",
        attrs: { title: "Keep this backup for another 24 hours" },
        on: {
          click: function () {
            extendUndoBackup(state, entry, status);
          },
        },
      });
      retention.appendChild(state.extendBtn);
    }
    setUndoExpiry(state, entry);
    topRow.appendChild(retention);
    card.appendChild(topRow);

    var metaParts = [entry.created_at];
    if (entry.actor_id) {
      metaParts.push("by " + entry.actor_id);
    }
    if (entry.scope_description) {
      metaParts.push(entry.scope_description);
    }
    card.appendChild(
      _E("div", { class: "bundo-meta-line", text: metaParts.join(" · ") }),
    );

    var linksRow = _E("div", { class: "bundo-links-row" });
    if (entry.undo_table && entry.undo_table_url) {
      linksRow.appendChild(
        _E("a", {
          class: "bu-history-backup-link",
          href: entry.undo_table_url,
          text: "View backup",
        }),
      );
    }
    if (entry.audit_log_url) {
      linksRow.appendChild(
        _E("a", {
          class: "bu-history-table-link",
          href: entry.audit_log_url,
          text: "Browse audit log →",
        }),
      );
    }
    linksRow.appendChild(status);
    card.appendChild(linksRow);
    state.summary.appendChild(card);
  }

  function renderUndoPreviewDialog(state, data) {
    var entry = data.entry;
    state.entry = entry;
    state.logId = entry.id;
    var action = entry.action || "update";
    state.title.textContent = "Undo bulk " + action + " #" + entry.id;
    state.cancelBtn.textContent = "Cancel";
    renderUndoSummary(state, entry);

    // Preview table
    state.preview.textContent = "";
    var rows = data.preview_rows || [];
    var cols = data.preview_columns || [];
    if (rows.length) {
      state.preview.appendChild(
        _E("h3", {
          class: "bu-pane-title bundo-section-title",
          text:
            action === "delete"
              ? "Rows that will be restored"
              : "Values that will be reverted (current → restored)",
        }),
      );
      var wrap = _E("div", { class: "bu-diff-table-wrap" });
      var table = _E("table", {
        class:
          "bu-diff-table" + (action === "delete" ? " bundo-restore-table" : ""),
      });
      var headRow = _E("tr", null, _E("th", { text: "Row" }));
      cols.forEach(function (c) {
        headRow.appendChild(_E("th", { text: c }));
      });
      table.appendChild(_E("thead", null, headRow));

      var tbody = _E("tbody");
      rows.forEach(function (r) {
        var tr = _E("tr", {
          class: action === "delete" ? "bundo-row-restore" : "",
        });
        var pkTd = _E("td", { class: "bu-diff-pk-cell" });
        pkTd.appendChild(_E("code", { text: r.pk_display }));
        if (action === "update" && r.row_exists === false) {
          pkTd.appendChild(
            _E("span", {
              class: "bu-diff-row-label",
              text: "(row deleted since)",
            }),
          );
        }
        tr.appendChild(pkTd);

        if (action === "delete") {
          cols.forEach(function (c) {
            var td = _E("td");
            td.appendChild(renderValueBadge(r.values ? r.values[c] : null));
            tr.appendChild(td);
          });
        } else {
          cols.forEach(function (c) {
            var cell = r.cells && r.cells[c];
            var td = _E("td");
            if (!cell) {
              td.appendChild(renderValueBadge(null));
            } else if (r.row_exists === false) {
              td.appendChild(
                _E("span", {
                  class: "bu-cell-unchanged",
                  text: "Skipped (missing)",
                }),
              );
            } else if (!cell.changed) {
              var same = _E("div", { class: "bu-cell-unchanged" });
              same.appendChild(renderValueBadge(cell.restore));
              td.appendChild(same);
            } else {
              var pair = _E("div", { class: "bu-diff-pair" });
              var curEl = _E("span", { class: "bu-diff-old" });
              curEl.appendChild(renderValueBadge(cell.current));
              var arrow = _E("span", {
                class: "bu-diff-arrow",
                attrs: { "aria-hidden": "true" },
                text: "→",
              });
              var resEl = _E("span", { class: "bu-diff-new" });
              resEl.appendChild(renderValueBadge(cell.restore));
              pair.appendChild(curEl);
              pair.appendChild(arrow);
              pair.appendChild(resEl);
              td.appendChild(pair);
            }
            tr.appendChild(td);
          });
        }
        tbody.appendChild(tr);
      });
      table.appendChild(tbody);
      wrap.appendChild(table);
      state.preview.appendChild(wrap);

      if (data.preview_truncated) {
        state.preview.appendChild(
          _E("p", {
            class: "bu-diff-footnote",
            text:
              "Showing first " +
              formatNumber(rows.length) +
              " of " +
              pluralize(entry.row_count, "row") +
              ".",
          }),
        );
      }
    }

    // Collapsible original SQL
    state.sqlWrap.textContent = "";
    if (entry.sql) {
      state.sqlWrap.appendChild(
        _E(
          "details",
          { class: "bu-history-sql-details" },
          _E("summary", { text: "Original SQL executed" }),
          _E("pre", { class: "bu-history-sql", text: entry.sql }),
        ),
      );
    }

    // Stack hint
    var earlier = (data.stack_depth || 1) - 1;
    if (earlier > 0) {
      state.stackHint.hidden = false;
      state.stackHint.textContent =
        "Backups available for " +
        pluralize(earlier, "earlier bulk operation") +
        ".";
    } else {
      state.stackHint.hidden = true;
    }

    state.submitBtn.textContent =
      action === "delete"
        ? "Undo delete (restore " + pluralize(entry.row_count, "row") + ")"
        : "Undo update (revert " + pluralize(entry.row_count, "row") + ")";
    state.submitBtn.disabled =
      state.expiresAtMs !== null && state.expiresAtMs - Date.now() <= 0;
  }

  async function submitToolbarUndo(state) {
    if (state.isSubmitting || !state.entry || state.submitBtn.disabled) {
      return;
    }
    var entry = state.entry;
    state.isSubmitting = true;
    state.modal.busy = true;
    state.submitBtn.disabled = true;
    if (state.extendBtn) state.extendBtn.disabled = true;
    state.submitBtn.textContent = "Undoing…";

    try {
      var undoData = await applyUndo(entry.undo_path, entry.id, entry.action);
    } catch (err) {
      showUndoError(state, err);
      return;
    } finally {
      state.isSubmitting = false;
      state.modal.busy = false;
    }
    if (!undoData) return;
    var onUndone = state.onUndone;
    state.modal.close({ restoreFocus: false });
    if (onUndone) {
      await onUndone(undoData);
      return;
    }

    var banner = document.querySelector(".bu-status-banner");
    if (banner) {
      banner.remove();
    }
    var nextBanner = _E("div", {
      class: "bu-status-banner",
      attrs: { role: "status", "aria-live": "polite", tabindex: "-1" },
    });
    var msg =
      "Undid bulk " +
      (entry.action || "update") +
      " #" +
      entry.id +
      " — restored " +
      pluralize(undoData.restored, "row") +
      (undoData.missing
        ? " (" + pluralize(undoData.missing, "row") + " skipped)"
        : "") +
      ".";
    var row = _E("div", { class: "bu-status-banner-main" });
    row.appendChild(_E("span", { class: "bu-status-banner-msg", text: msg }));
    var bActions = _E("div", { class: "bu-status-banner-actions" });
    if (entry.audit_log_url) {
      bActions.appendChild(
        _E("a", {
          class: "bu-status-link",
          href: entry.audit_log_url,
          text: "Audit log",
        }),
      );
    }
    bActions.appendChild(
      _E("button", {
        type: "button",
        class: "bu-status-dismiss",
        text: "×",
        attrs: { "aria-label": "Dismiss" },
        on: {
          click: function () {
            nextBanner.remove();
          },
        },
      }),
    );
    row.appendChild(bActions);
    nextBanner.appendChild(row);
    var anchor =
      document.querySelector(".bulk-select-bar") ||
      document.querySelector(".table-wrapper");
    if (anchor && anchor.parentNode) {
      anchor.parentNode.insertBefore(nextBanner, anchor);
    }
    nextBanner.focus({ preventScroll: true });
  }

  function clearUndoContent(state) {
    if (state.previewController) state.previewController.abort();
    state.previewController = null;
    clearInterval(state.countdownTimer);
    state.countdownTimer = null;
    state.entry = null;
    state.expiresAtMs = null;
    state.expiryPill = null;
    state.extendBtn = null;
    state.errorEl.hidden = true;
    state.errorEl.textContent = "";
    state.stackHint.hidden = true;
    state.summary.textContent = "";
    state.preview.textContent = "";
    state.sqlWrap.textContent = "";
    state.summary.parentElement.scrollTop = 0;
  }

  function showUndoError(state, err) {
    clearUndoContent(state);
    var data = err.data;
    var entry = data && data.entry;
    var conflict = data && data.conflict;
    state.cancelBtn.textContent = "Close";
    state.submitBtn.disabled = [403, 404, 410].includes(err.status);
    state.submitBtn.textContent = state.submitBtn.disabled
      ? "Unavailable"
      : "Check again";
    if (entry && conflict && entry.id === state.logId) {
      state.title.textContent = "Unable to undo this " + entry.action;
      state.errorEl.textContent = conflict.message + " No changes were made.";
      if (conflict.pk_display != null) {
        var row = conflict.row_url
          ? _E("a", {
              href: conflict.row_url,
              text: "View row " + conflict.pk_display,
            })
          : _E("span", { text: "Row " + conflict.pk_display });
        state.errorEl.appendChild(row);
      }
      renderUndoSummary(state, entry);
    } else {
      state.title.textContent = "Unable to undo";
      state.errorEl.textContent = err.message || "Unable to check the backup.";
      if (
        (err.status === 404 || err.status === 410) &&
        bulkUndoEntry()?.id === state.logId
      ) {
        syncToolbarUndoButton(null);
      }
    }
    state.errorEl.hidden = false;
  }

  async function loadUndoPreview(state) {
    clearUndoContent(state);
    state.title.textContent = "Undo last bulk operation";
    state.submitBtn.disabled = true;
    state.submitBtn.textContent = "Checking…";
    state.preview.appendChild(
      _E("div", { class: "bu-empty-preview", text: "Loading backup preview…" }),
    );
    var controller = new AbortController();
    state.previewController = controller;
    // A recheck must never switch to another operation, even if the stack changed.
    var url = new URL(state.previewPath, location.href);
    if (state.logId != null) url.searchParams.set("log_id", state.logId);
    try {
      var data = await requestUndoJson(url, {
        headers: { Accept: "application/json" },
        cache: "no-store",
        signal: controller.signal,
      });
      if (!controller.signal.aborted && state.dialog.open) {
        renderUndoPreviewDialog(state, data);
      }
    } catch (err) {
      if (!controller.signal.aborted && state.dialog.open)
        showUndoError(state, err);
    }
  }

  function showUndoDialog(button, id, onUndone, err) {
    var state = ensureUndoDialog();
    if (state.modal.busy) return;
    state.logId = id;
    state.onUndone = onUndone;
    state.previewPath =
      bulkUndoEntry()?.preview_path ||
      tableBaseUrl().pathname.replace(/\/$/, "") +
        "/-/bulk-update/undo-preview";
    state.tableMeta.textContent = tablePageData().table || "";
    state.cancelBtn.textContent = "Cancel";
    state.modal.show({ returnFocusTo: button, initialFocus: state.cancelBtn });
    if (err) showUndoError(state, err);
    else return loadUndoPreview(state);
  }

  function openBulkUndoDialog(button) {
    return showUndoDialog(button, bulkUndoEntry()?.id);
  }

  window.datasetteEditTools = window.datasetteEditTools || {};
  window.datasetteEditTools.openBulkUpdateDialog = openBulkUpdateDialog;
  window.datasetteEditTools.openBulkDeleteDialog = openBulkDeleteDialog;
  window.datasetteEditTools.openBulkUndoDialog = openBulkUndoDialog;
  window.datasetteEditTools.toggleBulkRowSelection = toggleBulkRowSelection;
})();
