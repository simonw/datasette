// The create table and alter table dialogs, including their
// "Relationships" sections. Needs edit-tools.js; see the notes there.

var TABLE_CREATE_DIALOG_ID = "table-create-dialog";

var tableCreateDialogState = null;

var TABLE_CREATE_AUTOMATIC_PK = "__datasette_automatic_pk__";

var TABLE_ALTER_DIALOG_ID = "table-alter-dialog";

var tableAlterDialogState = null;

function databaseCreateTableData() {
  return (
    window._datasetteDatabaseData && window._datasetteDatabaseData.createTable
  );
}

var SQLITE_COLUMN_TYPE_LABELS = {
  float: "floating point number",
  real: "floating point number",
  blob: "blob - binary data",
};

function sqliteColumnTypeLabel(type) {
  return SQLITE_COLUMN_TYPE_LABELS[type] || type;
}

function populateSqliteColumnTypeSelect(select, type, options) {
  options.forEach(function (option) {
    var optionElement = _E("option", {
      value: option,
      text: sqliteColumnTypeLabel(option),
    });
    select.appendChild(optionElement);
  });
  select.value = options.indexOf(type) === -1 ? options[0] : type;
}

function updateSelectPlaceholder(select, placeholderClass) {
  select.classList.toggle(placeholderClass, !select.value);
}

function createCustomColumnTypeSelect(options, className, placeholderClass) {
  var select = _E("select", {
    class: className,
    attrs: { "aria-label": "Custom column type" },
  });
  var blankOption = _E("option", { value: "", text: "- custom type -" });
  select.appendChild(blankOption);
  options.forEach(function (option) {
    var optionElement = _E("option", {
      value: option.name,
      text: option.description
        ? option.description + " (" + option.name + ")"
        : option.name,
    });
    select.appendChild(optionElement);
  });
  updateSelectPlaceholder(select, placeholderClass);
  return select;
}

function normalizeDefaultExpressionOption(option) {
  if (typeof option === "string") {
    return {
      value: option,
      label: option.replace(/_/g, " "),
      sqliteType: "",
    };
  }
  option = option || {};
  return {
    value: option.value || "",
    label: option.label || option.value || "",
    sqliteType: option.sqliteType || "",
  };
}

function defaultExpressionOptionForValue(options, value) {
  var match = null;
  (options || []).some(function (option) {
    var normalized = normalizeDefaultExpressionOption(option);
    if (normalized.value === value) {
      match = normalized;
      return true;
    }
    return false;
  });
  return match;
}

function defaultExpressionLabelForValue(options, value) {
  var option = defaultExpressionOptionForValue(options, value);
  return option && option.label
    ? option.label
    : value
      ? value.replace(/_/g, " ")
      : "";
}

function applyDefaultExpressionColumnType(row, prefix, options, columnTypes) {
  var defaultExprSelect = row.querySelector("." + prefix + "-default-expr");
  var typeSelect = row.querySelector("." + prefix + "-column-type");
  if (!defaultExprSelect || !typeSelect || !defaultExprSelect.value) {
    return false;
  }
  var option = defaultExpressionOptionForValue(
    options,
    defaultExprSelect.value,
  );
  if (
    option &&
    option.sqliteType &&
    (columnTypes || []).indexOf(option.sqliteType) !== -1 &&
    typeSelect.value !== option.sqliteType
  ) {
    typeSelect.value = option.sqliteType;
    return true;
  }
  return false;
}

function createDefaultExpressionSelect(
  options,
  className,
  placeholderClass,
  value,
) {
  var select = _E("select", { class: className });
  var blankOption = _E("option", { value: "", text: "- default expr -" });
  select.appendChild(blankOption);
  options.forEach(function (option) {
    var normalized = normalizeDefaultExpressionOption(option);
    if (!normalized.value) {
      return;
    }
    var optionElement = _E("option", {
      value: normalized.value,
      text: normalized.label,
    });
    select.appendChild(optionElement);
  });
  select.value = value || "";
  updateSelectPlaceholder(select, placeholderClass);
  return select;
}

function createSchemaDialogDefaultControls(prefix, index, expressions, column) {
  var defaultInput = _E("input", {
    id: prefix + "-column-default-" + index,
    class: prefix + "-input " + prefix + "-default",
    type: "text",
    autocomplete: "off",
    value: column && column.defaultValue ? column.defaultValue : "",
  });
  var defaultExprSelect = createDefaultExpressionSelect(
    expressions,
    prefix + "-input " + prefix + "-default-expr",
    prefix + "-input-placeholder",
    column && column.defaultExpr,
  );
  defaultExprSelect.id = prefix + "-column-default-expr-" + index;

  return {
    controls: _E(
      "div",
      { class: prefix + "-default-options" },
      createSchemaDialogDetailField(
        prefix,
        "default-field",
        defaultInput.id,
        "Default value",
        defaultInput,
        null,
      ),
      createSchemaDialogDetailField(
        prefix,
        "default-expr-field",
        defaultExprSelect.id,
        "Or default expression",
        defaultExprSelect,
        null,
      ),
    ),
    defaultInput: defaultInput,
    defaultExprSelect: defaultExprSelect,
  };
}

function syncSchemaDialogDefaultControls(row, prefix) {
  if (!row) {
    return;
  }
  var defaultInput = row.querySelector("." + prefix + "-default");
  var defaultExprSelect = row.querySelector("." + prefix + "-default-expr");
  if (!defaultInput || !defaultExprSelect) {
    return;
  }
  updateSelectPlaceholder(defaultExprSelect, prefix + "-input-placeholder");
}

var COLUMN_REMOVE_ICON =
  '<svg aria-hidden="true" xmlns="http://www.w3.org/2000/svg" width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M3 6h18"></path><path d="M8 6V4a2 2 0 0 1 2-2h4a2 2 0 0 1 2 2v2"></path><path d="M19 6l-1 14a2 2 0 0 1-2 2H8a2 2 0 0 1-2-2L5 6"></path></svg>';

var COLUMN_OPTIONS_ICON =
  '<svg aria-hidden="true" xmlns="http://www.w3.org/2000/svg" width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="m9 6 6 6-6 6"></path></svg>';

function createSchemaDialogIconButton(prefix, modifier, ariaLabel, title, svg) {
  var button = _E("button", {
    type: "button",
    class: prefix + "-icon-button " + prefix + "-" + modifier,
    attrs: { "aria-label": ariaLabel },
    title: title,
    dataset: { defaultTitle: title },
    innerHTML: svg,
  });
  return button;
}

// The handle a column row is dragged by to reorder it, see drag-reorder.js
function createSchemaDialogDragHandle(prefix) {
  var handle = DatasetteDragReorder.createHandle({ label: "Reorder column" });
  handle.classList.add(prefix + "-drag-handle");
  handle.dataset.defaultTitle = handle.title;
  return handle;
}

function createSchemaDialogMoreOptionsButton(prefix, details) {
  var expandButton = _E("button", {
    type: "button",
    class: prefix + "-more-options",
    attrs: {
      "aria-controls": details.id,
      "aria-expanded": details.hidden ? "false" : "true",
    },
    innerHTML: COLUMN_OPTIONS_ICON,
  });
  expandButton.appendChild(_E("span", { text: "Options" }));
  return expandButton;
}

// Describes the options set for a column, such as "Primary key" or "Not
// null, default 1", so they can be seen without expanding every row
function schemaColumnOptionsSummary(prefix, parts) {
  var summary = [];
  if (parts.pkInput.checked) {
    summary.push("primary key");
  }
  var target = selectedSchemaDialogForeignKeyOption(parts.foreignKeySelect);
  if (target && target.value) {
    summary.push("links to " + target.dataset.fkTable);
  }
  if (parts.customTypeSelect && parts.customTypeSelect.value) {
    summary.push(parts.customTypeSelect.selectedOptions[0].textContent.trim());
  }
  if (parts.notNullInput.checked) {
    summary.push("not null");
  }
  if (parts.defaultInput.value) {
    summary.push("default " + parts.defaultInput.value);
  } else if (parts.defaultExprSelect.value) {
    summary.push(
      "default " +
        parts.defaultExprSelect.selectedOptions[0].textContent.trim(),
    );
  }
  var text = summary.join(", ");
  return text.charAt(0).toUpperCase() + text.slice(1);
}

function updateSchemaColumnOptionsSummary(prefix, parts) {
  var element = parts.optionsSummary;
  element.textContent = schemaColumnOptionsSummary(prefix, parts);
  element.title = element.textContent;
  element.hidden = !element.textContent;
}

function toggleSchemaDialogMoreOptions(button, details) {
  var isExpanded = button.getAttribute("aria-expanded") === "true";
  details.hidden = isExpanded;
  button.setAttribute("aria-expanded", isExpanded ? "false" : "true");
}

function schemaDialogRows(state, prefix) {
  return Array.prototype.slice.call(
    state.columnList.querySelectorAll("." + prefix + "-column-row"),
  );
}

function schemaDialogRowIsPrimaryKey(row, prefix) {
  var input = row && row.querySelector("." + prefix + "-primary-key-input");
  return !!(input && input.checked);
}

// Primary key columns are listed first and cannot be reordered, and other
// columns cannot be dragged above them: drag-reorder.js keeps a row with a
// disabled handle where it is
function updateSchemaDialogDragHandles(state, prefix) {
  if (!state || !state.columnList) {
    return;
  }
  schemaDialogRows(state, prefix).forEach(function (row) {
    var isPrimaryKey = schemaDialogRowIsPrimaryKey(row, prefix);
    var handle = row.querySelector("." + prefix + "-drag-handle");
    handle.disabled = state.isSaving || isPrimaryKey;
    handle.title = isPrimaryKey
      ? "Primary key columns are always listed first"
      : handle.dataset.defaultTitle;
  });
}

// Dragging a column row's handle, or pressing the arrow keys with it
// focused, moves the row
function bindSchemaDialogColumnReorder(state, prefix) {
  DatasetteDragReorder.attach(state.columnList, {
    itemSelector: "." + prefix + "-column-row",
    onReorder: function () {
      clearSchemaDialogError(state);
      schemaDialogRowsChanged(state, prefix);
    },
  });
}

function normalizeSchemaDialogPrimaryKeyRows(state, prefix) {
  var rows = schemaDialogRows(state, prefix);
  rows
    .filter(function (row) {
      return schemaDialogRowIsPrimaryKey(row, prefix);
    })
    .concat(
      rows.filter(function (row) {
        return !schemaDialogRowIsPrimaryKey(row, prefix);
      }),
    )
    .forEach(function (row) {
      state.columnList.appendChild(row);
    });
}

// The create table dialog's options come from the database page, the alter
// table dialog's from the table page
function schemaDialogData(prefix) {
  return (
    (prefix === "table-alter" ? tableAlterData() : databaseCreateTableData()) ||
    {}
  );
}

function schemaDialogColumnTypes(prefix) {
  var data = schemaDialogData(prefix);
  return data.columnTypes && data.columnTypes.length
    ? data.columnTypes
    : ["text", "integer", "float", "blob"];
}

function schemaDialogDefaultExpressions(prefix) {
  return schemaDialogData(prefix).defaultExpressions || [];
}

function schemaDialogCustomColumnTypes(prefix) {
  return schemaDialogData(prefix).customColumnTypes || [];
}

function schemaDialogCustomColumnType(prefix, name) {
  var options = schemaDialogCustomColumnTypes(prefix);
  for (var i = 0; i < options.length; i += 1) {
    if (options[i].name === name) {
      return options[i];
    }
  }
  return null;
}

function customTypeAppliesToSqliteType(option, sqliteType) {
  return (
    option &&
    option.sqliteTypes &&
    option.sqliteTypes.indexOf(sqliteType) !== -1
  );
}

function schemaDialogTypeAffinity(type) {
  if (type === "float") {
    return "real";
  }
  return type;
}

function foreignKeyTypesCompatible(sourceAffinity, targetAffinity) {
  if (sourceAffinity === targetAffinity) {
    return true;
  }
  var numericAffinities = ["integer", "real", "numeric"];
  if (sourceAffinity === "numeric") {
    return numericAffinities.indexOf(targetAffinity) !== -1;
  }
  if (targetAffinity === "numeric") {
    return numericAffinities.indexOf(sourceAffinity) !== -1;
  }
  return false;
}

function foreignKeyTargetKey(target) {
  return target.fk_table + "\u001f" + target.fk_column;
}

function foreignKeyTargetLabel(target) {
  return (
    target.fk_table +
    "." +
    target.fk_column +
    " (" +
    sqliteColumnTypeLabel(target.type) +
    ")"
  );
}

function appendForeignKeyTargetOption(select, target) {
  var optionElement = _E("option", {
    value: foreignKeyTargetKey(target),
    dataset: {
      fkTable: target.fk_table,
      fkColumn: target.fk_column,
      fkType: target.type,
    },
    text: foreignKeyTargetLabel(target),
  });
  select.appendChild(optionElement);
  return optionElement;
}

function sqliteColumnTypeForForeignKeyTarget(type) {
  var affinity = schemaDialogTypeAffinity(type);
  if (affinity === "real" || affinity === "numeric") {
    return "float";
  }
  if (["text", "integer", "blob"].indexOf(affinity) !== -1) {
    return affinity;
  }
  return "";
}

function selectedSchemaDialogForeignKeyOption(foreignKeySelect) {
  return foreignKeySelect && foreignKeySelect.selectedOptions
    ? foreignKeySelect.selectedOptions[0]
    : null;
}

function setBlankSchemaDialogColumnNameFromForeignKey(
  row,
  prefix,
  foreignKeyOption,
) {
  var nameInput = row.querySelector("." + prefix + "-column-name");
  if (
    nameInput &&
    !nameInput.value.trim() &&
    foreignKeyOption &&
    foreignKeyOption.dataset.fkTable &&
    foreignKeyOption.dataset.fkColumn
  ) {
    nameInput.value =
      foreignKeyOption.dataset.fkTable +
      "_" +
      foreignKeyOption.dataset.fkColumn;
  }
}

function tableCreateForeignKeyTargetsUrl() {
  var data = databaseCreateTableData() || {};
  if (data.foreignKeyTargetsPath) {
    return data.foreignKeyTargetsPath;
  }
  if (!data.path) {
    return null;
  }
  return data.path.replace(/\/-\/create$/, "/-/foreign-key-targets");
}

function populateSchemaDialogForeignKeySelect(
  select,
  state,
  prefix,
  sourceType,
  options,
) {
  options = options || {};
  var previousKey = select.value || select.dataset.selectedKey || "";
  select.textContent = "";

  var blankOption = _E("option", { value: "", text: "- no foreign key -" });
  select.appendChild(blankOption);

  if (state.foreignKeyTargetsLoading) {
    var loadingOption = _E("option", {
      value: "",
      disabled: true,
      text: "Loading foreign keys...",
    });
    select.appendChild(loadingOption);
  } else if (state.foreignKeyTargetsError) {
    var errorOption = _E("option", {
      value: "",
      disabled: true,
      text: "Could not load foreign keys",
    });
    select.appendChild(errorOption);
  } else {
    var sourceAffinity = schemaDialogTypeAffinity(sourceType);
    (state.foreignKeyTargets || []).forEach(function (target) {
      if (
        options.filterByType !== false &&
        !foreignKeyTypesCompatible(sourceAffinity, target.type)
      ) {
        return;
      }
      appendForeignKeyTargetOption(select, target);
    });
  }

  select.value = previousKey;
  if (
    previousKey &&
    select.value !== previousKey &&
    select.dataset.currentFkTable &&
    select.dataset.currentFkColumn
  ) {
    appendForeignKeyTargetOption(select, {
      fk_table: select.dataset.currentFkTable,
      fk_column: select.dataset.currentFkColumn,
      type: select.dataset.currentFkType || sourceType,
    });
    select.value = previousKey;
  }
  if (select.value !== previousKey) {
    select.value = "";
  }
  select.dataset.selectedKey = select.value;
  select.disabled = state.isSaving || select.options.length <= 1;
  updateSelectPlaceholder(select, prefix + "-input-placeholder");
}

function syncSchemaDialogForeignKeyOptions(row, state, prefix, options) {
  var typeSelect = row.querySelector("." + prefix + "-column-type");
  var foreignKeySelect = row.querySelector(
    "." + prefix + "-foreign-key-target",
  );
  if (!typeSelect || !foreignKeySelect) {
    return;
  }
  populateSchemaDialogForeignKeySelect(
    foreignKeySelect,
    state,
    prefix,
    typeSelect.value,
    options,
  );
}

function syncSchemaDialogCustomTypeAndForeignKey(row, state, prefix) {
  var customTypeSelect = row.querySelector(
    "." + prefix + "-custom-column-type",
  );
  var foreignKeySelect = row.querySelector(
    "." + prefix + "-foreign-key-target",
  );
  if (!foreignKeySelect) {
    return;
  }

  var hasCustomType = customTypeSelect && !!customTypeSelect.value;
  var hasForeignKey = !!foreignKeySelect.value;

  if (customTypeSelect && hasForeignKey) {
    customTypeSelect.value = "";
    updateSelectPlaceholder(customTypeSelect, prefix + "-input-placeholder");
    hasCustomType = false;
  }

  if (hasCustomType) {
    foreignKeySelect.value = "";
    foreignKeySelect.dataset.selectedKey = "";
    updateSelectPlaceholder(foreignKeySelect, prefix + "-input-placeholder");
    hasForeignKey = false;
  }

  if (customTypeSelect) {
    customTypeSelect.disabled = state.isSaving;
  }
  foreignKeySelect.disabled =
    state.isSaving || foreignKeySelect.options.length <= 1;
}

function handleSchemaDialogForeignKeyChange(row, state, prefix, options) {
  options = options || {};
  var foreignKeySelect = row.querySelector(
    "." + prefix + "-foreign-key-target",
  );
  var typeSelect = row.querySelector("." + prefix + "-column-type");
  var customTypeSelect = row.querySelector(
    "." + prefix + "-custom-column-type",
  );
  if (!foreignKeySelect) {
    return;
  }
  foreignKeySelect.dataset.selectedKey = foreignKeySelect.value;
  updateSelectPlaceholder(foreignKeySelect, prefix + "-input-placeholder");

  var foreignKeyOption = selectedSchemaDialogForeignKeyOption(foreignKeySelect);
  setBlankSchemaDialogColumnNameFromForeignKey(row, prefix, foreignKeyOption);

  var columnTypes = options.columnTypes || [];
  var foreignKeyColumnType =
    foreignKeyOption && foreignKeyOption.dataset.fkType
      ? sqliteColumnTypeForForeignKeyTarget(foreignKeyOption.dataset.fkType)
      : "";
  if (
    options.matchType &&
    typeSelect &&
    foreignKeyColumnType &&
    columnTypes.indexOf(foreignKeyColumnType) !== -1 &&
    typeSelect.value !== foreignKeyColumnType
  ) {
    typeSelect.value = foreignKeyColumnType;
    syncSchemaDialogForeignKeyOptions(
      row,
      state,
      prefix,
      options.foreignKeyOptions,
    );
  }

  if (customTypeSelect && foreignKeySelect.value) {
    customTypeSelect.value = "";
    updateSelectPlaceholder(customTypeSelect, prefix + "-input-placeholder");
  }
  syncSchemaDialogCustomTypeAndForeignKey(row, state, prefix);
}

function refreshSchemaDialogForeignKeyControls(state, prefix, options) {
  schemaDialogRows(state, prefix).forEach(function (row) {
    syncSchemaDialogForeignKeyOptions(row, state, prefix, options);
    syncSchemaDialogCustomTypeAndForeignKey(row, state, prefix);
  });
}

async function loadSchemaDialogForeignKeyTargets(state, prefix, url, options) {
  if (!url || !window.fetch) {
    state.foreignKeyTargets = [];
    state.foreignKeyTargetsLoading = false;
    refreshSchemaDialogForeignKeyControls(state, prefix, options);
    return;
  }
  state.foreignKeyTargets = [];
  state.foreignKeyTargetsError = null;
  state.foreignKeyTargetsLoading = true;
  refreshSchemaDialogForeignKeyControls(state, prefix, options);
  try {
    var response = await fetch(url, {
      headers: {
        Accept: "application/json",
      },
    });
    var data = await response.json();
    if (!response.ok || data.ok === false) {
      throw rowMutationRequestError(response, data);
    }
    state.foreignKeyTargets = data.targets || [];
  } catch (error) {
    state.foreignKeyTargets = [];
    state.foreignKeyTargetsError = error;
  } finally {
    state.foreignKeyTargetsLoading = false;
    refreshSchemaDialogForeignKeyControls(state, prefix, options);
  }
}

function updateTableCreateColumnRules(state) {
  normalizeSchemaDialogPrimaryKeyRows(state, "table-create");
  schemaDialogRows(state, "table-create").forEach(function (row) {
    syncSchemaColumnForeignKeyOptions(row, state, "table-create");
    syncSchemaDialogCustomTypeAndForeignKey(row, state, "table-create");
    syncSchemaDialogDefaultControls(row, "table-create");
  });
  updateSchemaDialogDragHandles(state, "table-create");
}

async function loadTableCreateForeignKeyTargets(state) {
  return loadSchemaDialogForeignKeyTargets(
    state,
    "table-create",
    tableCreateForeignKeyTargetsUrl(),
    { filterByType: false },
  );
}

function tableCreateIsDataMode(state) {
  return state && state.mode === "data";
}

// The create from data mode goes through these phases, as state.dataPhase:
// "edit" (the textarea or file), "preview", "import" (the table has been
// created and its rows are being inserted) and "done" (an import that
// stopped early, or left something to say, showing what happened)
function tableCreateDataPhase(state) {
  return tableCreateIsDataMode(state) ? state.dataPhase || "edit" : null;
}

function tableCreateSaveButtonText(state) {
  var phase = tableCreateDataPhase(state);
  var batch = state.batch;
  if (phase === "edit") {
    return "Preview rows";
  }
  if (phase === "import") {
    return "Importing...";
  }
  if (phase === "done") {
    return batch ? "Done" : "View table";
  }
  if (batch && phase === "preview") {
    if (batch.index < batch.items.length - 1) {
      return "Next file";
    }
    if (batch.items.length > 1) {
      return "Create " + batch.items.length + " tables";
    }
  }
  return "Create table";
}

function tableCreateCancelButtonText(state) {
  var phase = tableCreateDataPhase(state);
  var batch = state.batch;
  if (phase === "preview") {
    // The first of several files has nothing to go back to
    return batch && batch.index === 0 ? "Cancel" : "Back";
  }
  if (phase === "import") {
    if (state.dataImport && state.dataImport.stopping) {
      return "Stopping...";
    }
    return batch && batch.items.length > 1 ? "Stop imports" : "Stop import";
  }
  if (phase === "done") {
    return "Close";
  }
  return "Cancel";
}

function tableCreateCanInsertRows() {
  var data = databaseCreateTableData() || {};
  return !!data.canInsertRows;
}

function syncTableCreateModeUi(state) {
  if (!state) {
    return;
  }
  var isDataMode = tableCreateIsDataMode(state);
  state.columnsPanel.hidden = isDataMode;
  state.dataPanel.hidden = !isDataMode;
  var phase = tableCreateDataPhase(state);
  var importing = phase === "import" || phase === "done";
  state.dataEditor.hidden = phase !== "edit";
  state.dataPreview.hidden = phase !== "preview";
  state.dataImportElement.hidden = !importing;
  state.createFromDataLink.hidden = isDataMode || !tableCreateCanInsertRows();
  var batch = isDataMode ? state.batch : null;
  state.manualCreateLink.hidden = !isDataMode || importing || !!batch;
  // Several files: which one this is, and then a table name for each
  state.batchStep.hidden = !(batch && phase === "preview");
  state.tableNameField.hidden = !!batch && importing;
  // Every table of a finished batch has its own link, so only Done is left
  state.cancelButton.hidden = !!batch && phase === "done";
  if (state.m2mSection) {
    // Relationships can only be added to a table created manually
    state.m2mSection.element.hidden = isDataMode;
  }
}

function updateTableCreateDialogButtons(state) {
  if (!state) {
    return;
  }
  syncTableCreateModeUi(state);
  var dataImport = state.dataImport;
  var importRunning = !!(dataImport && dataImport.running);
  // A running import can be stopped, unless it is waiting for an answer
  // to a question, which has its own button for that
  state.cancelButton.disabled = importRunning
    ? dataImport.stopping || dataImport.asking
    : state.isSaving;
  state.saveButton.disabled = state.isSaving;
  state.addColumnButton.disabled = state.isSaving;
  state.cancelButton.textContent = tableCreateCancelButtonText(state);
  state.saveButton.textContent =
    state.isSaving && !importRunning
      ? "Creating..."
      : tableCreateSaveButtonText(state);
  // The name of a table that has been created cannot be changed here
  state.tableName.disabled =
    state.isSaving || tableCreateDataPhase(state) === "done";
}

function tableCreateDialogSignature(state) {
  if (!state || !state.form) {
    return "";
  }
  var signature = {
    table: state.tableName.value,
    // A file is not read to see if it has changed
    data: state.dataFile
      ? [
          "file",
          state.dataFile.name,
          state.dataFile.size,
          state.dataFile.lastModified,
        ]
      : state.dataTextarea
        ? state.dataTextarea.value
        : "",
    dataPrimaryKey: state.dataPkSelect
      ? state.dataPkSelect.value
      : TABLE_CREATE_AUTOMATIC_PK,
    m2m: tableCreateM2MSignature(state),
    columns: schemaDialogRows(state, "table-create").map(function (row) {
      return {
        name: row.querySelector(".table-create-column-name").value,
        type: row.querySelector(".table-create-column-type").value,
        customType:
          (
            row.querySelector(".table-create-custom-column-type") || {
              value: "",
            }
          ).value || "",
        pk: row.querySelector(".table-create-primary-key-input").checked,
        notNull: row.querySelector(".table-create-not-null-input").checked,
        defaultValue: row.querySelector(".table-create-default").value,
        defaultExpr: row.querySelector(".table-create-default-expr").value,
        foreignKey:
          (
            row.querySelector(".table-create-foreign-key-target") || {
              value: "",
            }
          ).value || "",
      };
    }),
  };
  return JSON.stringify(signature);
}

function tableCreateDialogHasChanges(state) {
  if (!state || state.isSaving) {
    return false;
  }
  return (
    !!state.batch ||
    tableCreateDialogSignature(state) !== state.initialSignature
  );
}

function setTableCreateDialogSaving(state, isSaving) {
  state.isSaving = isSaving;
  state.modal.busy = isSaving;
  state.columnList
    .querySelectorAll("input, select, button")
    .forEach(function (control) {
      control.disabled = isSaving;
    });
  state.fields
    .querySelectorAll(
      ".table-create-data input, .table-create-data select, .table-create-data textarea, .table-create-data button",
    )
    .forEach(function (control) {
      control.disabled = isSaving;
    });
  state.tableName.disabled = isSaving;
  if (state.m2mSection) {
    state.m2mSection.element
      .querySelectorAll("input, select, button")
      .forEach(function (control) {
        control.disabled = isSaving;
      });
  }
  if (!isSaving) {
    updateTableCreateColumnRules(state);
  }
  updateTableCreateDialogButtons(state);
  updateSchemaDialogDragHandles(state, "table-create");
}

function clearSchemaDialogError(state) {
  state.error.hidden = true;
  state.error.textContent = "";
  state.dialog.removeAttribute("aria-describedby");
}

function showSchemaDialogError(state, message) {
  state.error.hidden = false;
  // An error about one of the request's relationships, such as
  // "operations.0: Cannot create a many-to-many relationship with ...",
  // reads the same without the position in a request the dialog built
  state.error.textContent = String(message).replace(
    /^(operations|m2m)\.\d+: /,
    "",
  );
  state.dialog.setAttribute("aria-describedby", state.error.id);
  state.error.focus();
}

// Asks before closing a dialog with changes, see confirmDiscardInDialog()
function confirmDiscardSchemaDialogChanges(hasChanges, message) {
  return hasChanges ? confirmDiscardInDialog(message) : true;
}

function syncSchemaColumnForeignKeyOptions(row, state, prefix) {
  syncSchemaDialogForeignKeyOptions(row, state, prefix, {
    filterByType: false,
  });
}

function syncSchemaDialogCustomTypeForSqliteType(row, prefix) {
  var typeSelect = row.querySelector("." + prefix + "-column-type");
  var customTypeSelect = row.querySelector(
    "." + prefix + "-custom-column-type",
  );
  if (!typeSelect || !customTypeSelect || !customTypeSelect.value) {
    return;
  }
  var option = schemaDialogCustomColumnType(prefix, customTypeSelect.value);
  if (!customTypeAppliesToSqliteType(option, typeSelect.value)) {
    customTypeSelect.value = "";
    updateSelectPlaceholder(customTypeSelect, prefix + "-input-placeholder");
  }
}

function createSchemaDialogCheck(
  prefix,
  modifier,
  inputClass,
  checked,
  title,
  text,
) {
  return _E(
    "label",
    { class: prefix + "-detail-check " + prefix + "-" + modifier },
    _E("input", { type: "checkbox", class: inputClass, checked: checked }),
    _E(
      "span",
      null,
      _E("span", { class: prefix + "-detail-label", text: title }),
      // The space keeps the title and help apart in the checkbox's name
      " ",
      _E("span", { class: prefix + "-detail-help", text: text }),
    ),
  );
}

// A labelled control in a column's options. help is the element with its help
// text, or null
function createSchemaDialogDetailField(
  prefix,
  modifier,
  id,
  labelText,
  control,
  help,
) {
  return _E(
    "div",
    { class: prefix + "-detail-field " + prefix + "-" + modifier },
    _E("label", {
      class: prefix + "-detail-label",
      attrs: { for: id },
      text: labelText,
    }),
    control,
    help,
  );
}

// The values a column row starts with. The create table dialog passes
// {name, type, customType, notNull, primaryKey, defaultValue, defaultExpr,
// expanded}; the alter table dialog passes a column from the table page
// ({name, type, column_type, notnull, is_pk, has_default, default,
// default_expr, foreign_key}) with existing: true, or {type} for a new one.
function schemaColumnRowValues(prefix, column) {
  if (prefix !== "table-alter") {
    return {
      customType: column && column.customType ? column.customType : "",
      notNull: !!(column && column.notNull),
      primaryKey: !!(column && column.primaryKey),
      defaultValue: column && column.defaultValue,
      defaultExpr: column && column.defaultExpr,
      foreignKey: "",
    };
  }
  var existing = !!(column && column.existing);
  var defaultExpr =
    existing && column.has_default && column.default_expr
      ? column.default_expr
      : "";
  return {
    existing: existing,
    customType:
      existing && column.column_type ? column.column_type.type || "" : "",
    notNull: !!(column && column.notnull),
    primaryKey: !!(column && column.is_pk),
    defaultValue:
      existing && column.has_default && !defaultExpr && column.default !== null
        ? String(column.default)
        : "",
    defaultExpr: defaultExpr,
    foreignKey:
      existing && column.foreign_key
        ? foreignKeyTargetKey(column.foreign_key)
        : "",
  };
}

// The alter table dialog remembers each existing column's original
// definition on its row, to work out what changed
function schemaColumnRowDataset(column, values) {
  var existing = values.existing;
  return {
    existing: existing ? "1" : "0",
    originalName: existing ? column.name || "" : "",
    originalType: existing ? column.type || "text" : "",
    originalNotNull: existing && column.notnull ? "1" : "0",
    originalHasDefault: existing && column.has_default ? "1" : "0",
    originalDefault: values.defaultValue,
    originalDefaultExpr: values.defaultExpr,
    originalPk: existing && column.is_pk ? "1" : "0",
    originalCustomType: values.customType,
    originalForeignKey: values.foreignKey,
  };
}

// One column of the create table or alter table dialog: drag handle, name,
// type, "Options" button with a summary of the options that are set, and
// remove button, then the options themselves: custom type, foreign key,
// default, not null and primary key. prefix is "table-create" or
// "table-alter"; see schemaColumnRowValues() for column.
//
// The two dialogs differ in what follows a change: the alter table dialog
// re-checks whether its Review button is enabled after every change, while
// the create table dialog re-applies its column rules (primary keys first,
// foreign key and default controls) after one that can move rows. The alter
// table dialog also records dropped existing columns, labels their button
// "Drop column" and selects a column's current foreign key; choosing a
// custom type clears the foreign key in the create table dialog first, while
// in the alter table dialog an existing foreign key wins.
function createSchemaColumnRow(state, column, prefix) {
  var parts = buildSchemaColumnRow(state, column, prefix);
  bindSchemaColumnRowClearError(state, parts);
  bindSchemaColumnRowDefaults(state, prefix, parts);
  bindSchemaColumnRowTypeAndKeys(state, prefix, parts);
  bindSchemaColumnRowRemove(state, prefix, parts);

  syncSchemaDialogDefaultControls(parts.row, prefix);
  if (parts.alter) {
    schemaColumnRowForeignKeyChanged(state, prefix, parts);
  }
  // These events bubble, so this runs after the controls' own listeners,
  // which can change each other's values
  ["input", "change"].forEach(function (type) {
    parts.row.addEventListener(type, function () {
      updateSchemaColumnOptionsSummary(prefix, parts);
    });
  });
  updateSchemaColumnOptionsSummary(prefix, parts);
  return parts.row;
}

// Creates the elements of one column row for createSchemaColumnRow(),
// returning them with the values they were made from
function buildSchemaColumnRow(state, column, prefix) {
  var alter = prefix === "table-alter";
  var index = state.nextColumnIndex;
  state.nextColumnIndex += 1;
  var parts = {
    alter: alter,
    index: index,
    values: schemaColumnRowValues(prefix, column),
    columnTypes: schemaDialogColumnTypes(prefix),
    defaultExpressions: schemaDialogDefaultExpressions(prefix),
    placeholderClass: prefix + "-input-placeholder",
  };

  parts.row = _E("div", {
    class: prefix + "-column-row",
    dataset: alter ? schemaColumnRowDataset(column, parts.values) : {},
  });
  parts.details = _E("div", {
    class: prefix + "-column-details",
    id: prefix + "-column-details-" + index,
    hidden: !(column && column.expanded),
  });
  parts.expandButton = createSchemaDialogMoreOptionsButton(
    prefix,
    parts.details,
  );
  parts.optionsSummary = _E("span", {
    id: prefix + "-options-summary-" + index,
    class: prefix + "-options-summary",
  });
  parts.expandButton.setAttribute("aria-describedby", parts.optionsSummary.id);

  parts.nameInput = _E("input", {
    id: prefix + "-column-name-" + index,
    class: prefix + "-input " + prefix + "-column-name",
    type: "text",
    required: true,
    autocomplete: "off",
    placeholder: "column name",
    value: column && column.name ? column.name : "",
  });
  parts.typeSelect = _E("select", {
    class: prefix + "-input " + prefix + "-column-type",
    attrs: { "aria-label": "Column type" },
  });
  populateSqliteColumnTypeSelect(
    parts.typeSelect,
    column && column.type,
    parts.columnTypes,
  );

  buildSchemaColumnRowOptions(column, prefix, parts);

  parts.dragHandle = createSchemaDialogDragHandle(prefix);
  var removeLabel =
    alter && parts.values.existing ? "Drop column" : "Remove column";
  parts.removeButton = createSchemaDialogIconButton(
    prefix,
    "remove-column",
    removeLabel,
    removeLabel,
    COLUMN_REMOVE_ICON,
  );

  appendSchemaColumnRowParts(prefix, parts);
  return parts;
}

// The controls under "Options" in a column row, added to parts: the custom
// type (appended to the details straight away), the default, not null,
// primary key and foreign key
function buildSchemaColumnRowOptions(column, prefix, parts) {
  var index = parts.index;
  var values = parts.values;
  parts.customTypeSelect = null;
  if (schemaDialogCustomColumnTypes(prefix).length) {
    parts.customTypeSelect = buildSchemaColumnRowCustomType(prefix, parts);
  }

  parts.defaultControls = createSchemaDialogDefaultControls(
    prefix,
    index,
    parts.defaultExpressions,
    { defaultValue: values.defaultValue, defaultExpr: values.defaultExpr },
  );
  parts.defaultInput = parts.defaultControls.defaultInput;
  parts.defaultExprSelect = parts.defaultControls.defaultExprSelect;

  parts.notNullLabel = createSchemaDialogCheck(
    prefix,
    "not-null",
    prefix + "-not-null-input",
    values.notNull,
    "Not null",
    "This value cannot be left unset",
  );
  parts.pkLabel = createSchemaDialogCheck(
    prefix,
    "primary-key",
    prefix + "-primary-key-input",
    values.primaryKey,
    "Primary key",
    "This ID uniquely identifies the record",
  );
  parts.notNullInput = parts.notNullLabel.querySelector("input");
  parts.pkInput = parts.pkLabel.querySelector("input");

  parts.foreignKeySelect = buildSchemaColumnRowForeignKeySelect(
    column,
    prefix,
    parts,
  );
}

// The custom type select, appended to the row's details with its label
// and help text
function buildSchemaColumnRowCustomType(prefix, parts) {
  var index = parts.index;
  var placeholderClass = parts.placeholderClass;
  var customTypeHelpId = prefix + "-column-custom-type-help-" + index;
  var customTypeSelect = createCustomColumnTypeSelect(
    schemaDialogCustomColumnTypes(prefix),
    prefix + "-input " + prefix + "-custom-column-type",
    placeholderClass,
  );
  customTypeSelect.id = prefix + "-column-custom-type-" + index;
  customTypeSelect.setAttribute("aria-describedby", customTypeHelpId);
  customTypeSelect.value = parts.values.customType;
  updateSelectPlaceholder(customTypeSelect, placeholderClass);
  parts.details.appendChild(
    createSchemaDialogDetailField(
      prefix,
      "custom-type-field",
      customTypeSelect.id,
      "Custom type",
      customTypeSelect,
      _E("p", {
        id: customTypeHelpId,
        class: prefix + "-detail-help",
        text: "Controls how Datasette displays and edits this column",
      }),
    ),
  );
  return customTypeSelect;
}

// The foreign key select; in the alter table dialog it starts with the
// column's current foreign key, if it has one
function buildSchemaColumnRowForeignKeySelect(column, prefix, parts) {
  var alter = parts.alter;
  var values = parts.values;
  var foreignKeySelect = _E("select", {
    id: prefix + "-column-foreign-key-" + parts.index,
    class: prefix + "-input " + prefix + "-foreign-key-target",
    attrs: {
      "aria-label": "Foreign key target",
      "aria-describedby": prefix + "-column-foreign-key-help-" + parts.index,
    },
    dataset: alter ? { selectedKey: values.foreignKey } : {},
  });
  if (alter && column && column.foreign_key) {
    foreignKeySelect.dataset.currentFkTable = column.foreign_key.fk_table;
    foreignKeySelect.dataset.currentFkColumn = column.foreign_key.fk_column;
    appendForeignKeyTargetOption(foreignKeySelect, {
      fk_table: column.foreign_key.fk_table,
      fk_column: column.foreign_key.fk_column,
      type: column.type || "text",
    });
    foreignKeySelect.value = values.foreignKey;
  }
  return foreignKeySelect;
}

// Puts the column row's elements together: the details first, then the
// main line and the details in the row
function appendSchemaColumnRowParts(prefix, parts) {
  var details = parts.details;
  details.appendChild(
    createSchemaDialogDetailField(
      prefix,
      "foreign-key-field",
      parts.foreignKeySelect.id,
      "Foreign key",
      parts.foreignKeySelect,
      _E("p", {
        id: prefix + "-column-foreign-key-help-" + parts.index,
        class: prefix + "-detail-help",
        text: "Links this column to another table",
      }),
    ),
  );
  details.appendChild(parts.defaultControls.controls);
  details.appendChild(parts.notNullLabel);
  details.appendChild(parts.pkLabel);
  parts.row.appendChild(
    _E(
      "div",
      { class: prefix + "-column-main" },
      _E("label", {
        class: prefix + "-column-label",
        attrs: { for: parts.nameInput.id },
        text: "Column",
      }),
      parts.dragHandle,
      parts.nameInput,
      parts.typeSelect,
      parts.expandButton,
      parts.optionsSummary,
      parts.removeButton,
    ),
  );
  parts.row.appendChild(details);
}

// After any change to a column row: the alter table dialog's Review button
// depends on whether anything changed
function schemaColumnRowChanged(state, parts) {
  if (parts.alter) {
    updateTableAlterSaveButtonState(state);
  }
}

// After a change that can move column rows or change which are primary keys
function schemaDialogRowsChanged(state, prefix) {
  if (prefix === "table-alter") {
    updateSchemaDialogDragHandles(state, prefix);
    updateTableAlterSaveButtonState(state);
  } else {
    updateTableCreateColumnRules(state);
  }
}

function schemaColumnRowForeignKeyChanged(state, prefix, parts) {
  syncSchemaColumnForeignKeyOptions(parts.row, state, prefix);
  syncSchemaDialogCustomTypeAndForeignKey(parts.row, state, prefix);
}

// Any input or change to a column row's controls clears the dialog's error
function bindSchemaColumnRowClearError(state, parts) {
  [
    parts.nameInput,
    parts.typeSelect,
    parts.notNullInput,
    parts.defaultInput,
    parts.defaultExprSelect,
    parts.pkInput,
    parts.foreignKeySelect,
  ]
    .concat(parts.customTypeSelect ? [parts.customTypeSelect] : [])
    .forEach(function (control) {
      ["input", "change"].forEach(function (type) {
        control.addEventListener(type, function () {
          clearSchemaDialogError(state);
          schemaColumnRowChanged(state, parts);
        });
      });
    });
}

// A default value and a default expression replace each other
function bindSchemaColumnRowDefaults(state, prefix, parts) {
  var row = parts.row;
  var defaultInput = parts.defaultInput;
  var defaultExprSelect = parts.defaultExprSelect;
  defaultInput.addEventListener("input", function () {
    if (defaultInput.value) {
      defaultExprSelect.value = "";
      syncSchemaDialogDefaultControls(row, prefix);
    }
    schemaColumnRowChanged(state, parts);
  });
  defaultExprSelect.addEventListener("change", function () {
    if (defaultExprSelect.value) {
      defaultInput.value = "";
    }
    if (
      applyDefaultExpressionColumnType(
        row,
        prefix,
        parts.defaultExpressions,
        parts.columnTypes,
      )
    ) {
      syncSchemaDialogCustomTypeForSqliteType(row, prefix);
      schemaColumnRowForeignKeyChanged(state, prefix, parts);
    }
    syncSchemaDialogDefaultControls(row, prefix);
    schemaColumnRowChanged(state, parts);
  });
}

// The primary key checkbox, "Options" button, type, custom type
// and foreign key
function bindSchemaColumnRowTypeAndKeys(state, prefix, parts) {
  var row = parts.row;
  var typeSelect = parts.typeSelect;
  var customTypeSelect = parts.customTypeSelect;
  var foreignKeySelect = parts.foreignKeySelect;
  parts.pkInput.addEventListener("change", function () {
    if (parts.alter) {
      normalizeSchemaDialogPrimaryKeyRows(state, prefix);
    }
    schemaDialogRowsChanged(state, prefix);
  });
  parts.expandButton.addEventListener("click", function () {
    toggleSchemaDialogMoreOptions(parts.expandButton, parts.details);
  });
  typeSelect.addEventListener("change", function () {
    syncSchemaDialogCustomTypeForSqliteType(row, prefix);
    schemaColumnRowForeignKeyChanged(state, prefix, parts);
    schemaColumnRowChanged(state, parts);
  });
  if (customTypeSelect) {
    customTypeSelect.addEventListener("change", function () {
      updateSelectPlaceholder(customTypeSelect, parts.placeholderClass);
      if (!parts.alter && customTypeSelect.value) {
        foreignKeySelect.value = "";
        foreignKeySelect.dataset.selectedKey = "";
      }
      var option = schemaDialogCustomColumnType(prefix, customTypeSelect.value);
      if (
        option &&
        option.fixedSqliteType &&
        parts.columnTypes.indexOf(option.fixedSqliteType) !== -1
      ) {
        typeSelect.value = option.fixedSqliteType;
        syncSchemaColumnForeignKeyOptions(row, state, prefix);
      }
      syncSchemaDialogCustomTypeAndForeignKey(row, state, prefix);
      schemaColumnRowChanged(state, parts);
    });
  }
  foreignKeySelect.addEventListener("change", function () {
    handleSchemaDialogForeignKeyChange(row, state, prefix, {
      columnTypes: parts.columnTypes,
      foreignKeyOptions: { filterByType: false },
      matchType: true,
    });
    schemaColumnRowChanged(state, parts);
  });
}

function bindSchemaColumnRowRemove(state, prefix, parts) {
  var row = parts.row;
  parts.removeButton.addEventListener("click", function () {
    if (state.isSaving) {
      return;
    }
    if (row.dataset.existing === "1") {
      state.deletedColumns.push(row.dataset.originalName);
    }
    row.remove();
    clearSchemaDialogError(state);
    schemaDialogRowsChanged(state, prefix);
    var nextInput = state.columnList.querySelector(
      "." + prefix + "-column-name",
    );
    if (nextInput) {
      nextInput.focus();
    } else {
      state.addColumnButton.focus();
    }
  });
}

// Sets the custom column types chosen in a create or alter table dialog,
// one request each, once the table exists, to the URL urlFor() returns.
// errorPrefix starts the message if one fails.
async function assignSchemaDialogColumnTypes(assignments, urlFor, errorPrefix) {
  if (!assignments.length) {
    return;
  }
  var url = urlFor();
  if (!url) {
    throw new Error("Could not find the set column type URL.");
  }
  for (var i = 0; i < assignments.length; i += 1) {
    var assignment = assignments[i];
    var response = await fetch(url, {
      method: "POST",
      headers: {
        "Content-Type": "application/json",
        Accept: "application/json",
      },
      body: JSON.stringify({
        column: assignment.column,
        column_type: assignment.columnType
          ? {
              type: assignment.columnType,
            }
          : null,
      }),
    });
    var data = null;
    try {
      data = await response.json();
    } catch (_error) {
      data = null;
    }
    if (!response.ok || (data && data.ok === false)) {
      var error = rowMutationRequestError(response, data);
      throw new Error(
        errorPrefix +
          " could not set custom type for " +
          assignment.column +
          ": " +
          error.message,
      );
    }
  }
}

function addTableCreateColumn(state, column) {
  var row = createSchemaColumnRow(
    state,
    column || { type: "text" },
    "table-create",
  );
  state.columnList.appendChild(row);
  updateTableCreateColumnRules(state);
  return row;
}

function resetTableCreateDialog(state) {
  state.mode = "manual";
  state.nextColumnIndex = 0;
  state.tableName.value = "";
  state.dataTextarea.value = "";
  state.dataFile = null;
  syncTableCreateDataFileUi(state);
  resetTableCreateDataPreview(state);
  state.columnList.textContent = "";
  addTableCreateColumn(state, {
    name: "id",
    type: "integer",
    primaryKey: true,
  });
  addTableCreateColumn(state, {
    name: "",
    type: "text",
    primaryKey: false,
  });
  updateTableCreateColumnRules(state);
  if (state.m2mSection) {
    resetTableCreateM2M(state);
  }
  updateTableCreateDialogButtons(state);
  state.initialSignature = tableCreateDialogSignature(state);
}

function showTableCreateDataMode(state) {
  if (!state || state.isSaving || !tableCreateCanInsertRows()) {
    return;
  }
  state.mode = "data";
  // Fetched now, to be ready by the time there is data to preview
  loadImportTools().catch(function () {});
  clearSchemaDialogError(state);
  updateTableCreateDialogButtons(state);
  if (state.dataPreviewReady && state.dataPkSelect) {
    focusTableCreateDataPreview(state);
  } else if (state.dataFile) {
    state.dataFileRemoveButton.focus();
  } else {
    state.dataTextarea.focus();
  }
}

function showTableCreateManualMode(state) {
  if (!state || state.isSaving) {
    return;
  }
  state.mode = "manual";
  clearSchemaDialogError(state);
  updateTableCreateDialogButtons(state);
  var firstInput = state.columnList.querySelector(".table-create-column-name");
  if (firstInput) {
    firstInput.focus();
  } else {
    state.tableName.focus();
  }
}

function collectTableCreatePayload(state) {
  var payload = {
    table: state.tableName.value.trim(),
    columns: [],
  };
  var primaryKeys = [];
  schemaDialogRows(state, "table-create").forEach(function (row) {
    var name = row.querySelector(".table-create-column-name").value.trim();
    var type = row.querySelector(".table-create-column-type").value;
    var column = { name: name, type: type };
    var foreignKeySelect = row.querySelector(
      ".table-create-foreign-key-target",
    );
    var foreignKeyOption =
      foreignKeySelect && foreignKeySelect.selectedOptions
        ? foreignKeySelect.selectedOptions[0]
        : null;
    if (
      foreignKeyOption &&
      foreignKeyOption.dataset.fkTable &&
      foreignKeyOption.dataset.fkColumn
    ) {
      column.fk_table = foreignKeyOption.dataset.fkTable;
      column.fk_column = foreignKeyOption.dataset.fkColumn;
    }
    if (row.querySelector(".table-create-not-null-input").checked) {
      column.not_null = true;
    }
    var defaultExpr = row.querySelector(".table-create-default-expr").value;
    var defaultValue = row.querySelector(".table-create-default").value;
    if (defaultExpr) {
      column.default_expr = defaultExpr;
    } else if (defaultValue) {
      column.default = defaultValue;
    }
    payload.columns.push(column);
    if (row.querySelector(".table-create-primary-key-input").checked) {
      primaryKeys.push(name);
    }
  });
  if (primaryKeys.length === 1) {
    payload.pk = primaryKeys[0];
  } else if (primaryKeys.length > 1) {
    payload.pks = primaryKeys;
  }
  return payload;
}

function collectTableCreateColumnTypeAssignments(state) {
  var assignments = [];
  schemaDialogRows(state, "table-create").forEach(function (row) {
    var customTypeSelect = row.querySelector(
      ".table-create-custom-column-type",
    );
    if (!customTypeSelect || !customTypeSelect.value) {
      return;
    }
    assignments.push({
      column: row.querySelector(".table-create-column-name").value.trim(),
      columnType: customTypeSelect.value,
      sqliteType: row.querySelector(".table-create-column-type").value,
    });
  });
  return assignments;
}

function validateTableCreatePayload(payload) {
  var tableNameError = validateTableCreateTableName(payload.table);
  if (tableNameError) {
    return tableNameError;
  }
  if (!payload.columns.length) {
    return "At least one column is required.";
  }
  var seen = {};
  var supportedTypes = schemaDialogColumnTypes("table-create");
  for (var i = 0; i < payload.columns.length; i += 1) {
    var column = payload.columns[i];
    if (!column.name) {
      return "Column name is required.";
    }
    if (column.name.indexOf("\n") !== -1) {
      return "Column names cannot contain newlines.";
    }
    var columnKey = column.name.toLowerCase();
    if (seen[columnKey]) {
      return "Duplicate column name: " + column.name;
    }
    seen[columnKey] = true;
    if (supportedTypes.indexOf(column.type) === -1) {
      return "Unsupported column type: " + column.type;
    }
    if (column.default && column.default_expr) {
      return "Use either a default value or a default expression.";
    }
  }
  return null;
}

function validateTableCreateTableName(tableName) {
  if (!tableName) {
    return "Table name is required.";
  }
  if (tableName.indexOf("\n") !== -1) {
    return "Table name cannot contain newlines.";
  }
  if (/^sqlite_/i.test(tableName)) {
    return "Table name cannot start with sqlite_.";
  }
  return null;
}

function validateTableCreateColumnTypeAssignments(assignments) {
  for (var i = 0; i < assignments.length; i += 1) {
    var assignment = assignments[i];
    var option = schemaDialogCustomColumnType(
      "table-create",
      assignment.columnType,
    );
    if (!option) {
      return "Unknown custom column type: " + assignment.columnType;
    }
    if (!customTypeAppliesToSqliteType(option, assignment.sqliteType)) {
      return (
        "Custom type " +
        assignment.columnType +
        " cannot be used with SQLite type " +
        assignment.sqliteType +
        "."
      );
    }
  }
  return null;
}

function normalizeCreateTableDataJsonValue(value) {
  if (typeof value === "undefined") {
    return null;
  }
  if (Array.isArray(value) || (value && typeof value === "object")) {
    return JSON.stringify(value);
  }
  return value;
}

function createTableDataColumnObjects(names) {
  return names.map(function (name) {
    return { name: name };
  });
}

// The names of the columns of data that is being previewed, from its
// headers, so that a file with a blank or repeated header can still be
// imported. A blank header is named untitled_ and the column's position,
// as sqlite-utils names the columns of a file that has no headers. A
// header that was already used, ignoring case, gets _2, _3 and so on.
// Line breaks become spaces. Returns {names, renamed}, where renamed
// lists the columns that did not get their header as their name:
// {position, header, name, reason}, reason being "blank" or "duplicate".
function tableCreateDataColumnNames(headers) {
  if (!headers.length) {
    throw new Error("No columns found to preview.");
  }
  var baseNames = headers.map(function (header, index) {
    var name = String(header)
      .replace(/\s*[\r\n]+\s*/g, " ")
      .trim();
    return name || "untitled_" + (index + 1);
  });
  // A name made up for one column must not take the header of another
  var reserved = {};
  baseNames.forEach(function (name) {
    reserved[name.toLowerCase()] = true;
  });
  var used = {};
  var renamed = [];
  var names = baseNames.map(function (baseName, index) {
    var name = baseName;
    var blank = !String(headers[index]).trim();
    if (used[name.toLowerCase()]) {
      var suffix = 2;
      while (
        reserved[(baseName + "_" + suffix).toLowerCase()] ||
        used[(baseName + "_" + suffix).toLowerCase()]
      ) {
        suffix += 1;
      }
      name = baseName + "_" + suffix;
    }
    used[name.toLowerCase()] = true;
    if (blank || name !== baseName) {
      renamed.push({
        position: index + 1,
        header: baseName,
        name: name,
        reason: blank ? "blank" : "duplicate",
      });
    }
    return name;
  });
  return { names: names, renamed: renamed };
}

// Why the preview's columns are not named after their headers, if any
// are not: a sentence for each, up to a few of them
function tableCreateDataRenamedText(renamed) {
  var shown = 5;
  var sentences = renamed.slice(0, shown).map(function (column) {
    if (column.reason === "blank") {
      return (
        "Column " +
        column.position +
        " has no header, so it is named " +
        column.name +
        "."
      );
    }
    return (
      "Column " +
      column.position +
      " repeats the header " +
      column.header +
      ", so it is named " +
      column.name +
      "."
    );
  });
  if (renamed.length > shown) {
    var more = renamed.length - shown;
    sentences.push(
      more +
        " more column" +
        (more === 1 ? " was" : "s were") +
        " renamed for the same reasons.",
    );
  }
  sentences.push("You can change the name of any column below.");
  return sentences.join(" ");
}

function parseJsonCreateTableRows(text) {
  var parsed = parseJsonObjectRows(text);

  var columnNames = [];
  var columnMap = {};
  parsed.forEach(function (item, index) {
    if (!item || typeof item !== "object" || Array.isArray(item)) {
      throw new Error("JSON row " + (index + 1) + " must be an object.");
    }
    Object.keys(item).forEach(function (name) {
      if (!columnMap[name]) {
        columnMap[name] = true;
        columnNames.push(name);
      }
    });
  });
  if (!columnNames.length) {
    throw new Error("No columns found to preview.");
  }

  var rows = parsed.map(function (item) {
    var row = {};
    columnNames.forEach(function (name) {
      row[name] = Object.prototype.hasOwnProperty.call(item, name)
        ? normalizeCreateTableDataJsonValue(item[name])
        : null;
    });
    return row;
  });
  return {
    columns: createTableDataColumnObjects(columnNames),
    rows: rows,
  };
}

// A number with a leading zero, such as the ZIP code 01234, is text: stored
// as a number it would lose the zero
function createTableDelimitedValueIsInteger(value) {
  return /^[-+]?(0|[1-9]\d*)$/.test(String(value).trim());
}

// Decimal numbers only. Number() would also accept 0x1A, 0b11 and 0o17,
// and store them as 26, 3 and 15.
function createTableDelimitedValueIsFloat(value) {
  return /^[-+]?((0|[1-9]\d*)(\.\d*)?|\.\d+)([eE][-+]?\d+)?$/.test(
    String(value).trim(),
  );
}

function inferCreateTableDelimitedColumnType(values) {
  var nonBlankValues = values.filter(function (value) {
    return String(value).trim() !== "";
  });
  if (!nonBlankValues.length) {
    return "text";
  }
  if (nonBlankValues.every(createTableDelimitedValueIsInteger)) {
    return "integer";
  }
  if (nonBlankValues.every(createTableDelimitedValueIsFloat)) {
    return "float";
  }
  return "text";
}

function detectCreateTableDataDelimiter(text) {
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
  return null;
}

// The type of a JSON column, from all of its values
function inferCreateTableJsonColumnType(values) {
  var type = null;
  for (var i = 0; i < values.length; i += 1) {
    var value = values[i];
    if (value === null) {
      continue;
    }
    var valueType;
    if (
      typeof value === "boolean" ||
      (typeof value === "number" && Number.isInteger(value))
    ) {
      valueType = "integer";
    } else if (typeof value === "number") {
      valueType = "float";
    } else {
      return "text";
    }
    type = type === null || type === valueType ? valueType : "float";
  }
  return type || "text";
}

// What the create table dialog is creating a table from: the text in its
// textarea, or the file that was opened if it was too large to put there
function tableCreateDataBlob(state) {
  return state.dataFile || new Blob([state.dataTextarea.value]);
}

function tableCreateMaxPostBodyBytes() {
  return (databaseCreateTableData() || {}).maxPostBodyBytes || 0;
}

// The preview of JSON text: every row, as its columns and lists of values
function tableCreateJsonPreview(text) {
  var parsed = parseJsonCreateTableRows(text.trim());
  var keys = parsed.columns.map(function (column) {
    return column.name;
  });
  var rows = parsed.rows.map(function (row) {
    return keys.map(function (key) {
      return row[key];
    });
  });
  var columnNames = tableCreateDataColumnNames(keys);
  return {
    kind: "json",
    columns: columnNames.names.map(function (name, index) {
      return {
        name: name,
        type: inferCreateTableJsonColumnType(
          rows.map(function (row) {
            return row[index];
          }),
        ),
        skip: false,
      };
    }),
    renamed: columnNames.renamed,
    rows: rows,
    complete: true,
  };
}

// The preview of CSV or TSV, from a sample of it: {text, complete}, see
// readImportSample(). Column types are detected from the sample's rows.
function tableCreateDelimitedPreview(sample) {
  var delimiter = detectCreateTableDataDelimiter(sample.text);
  var parsed = parseImportSample(sample, delimiter, {
    maxRowChars: importMaxRowChars(tableCreateMaxPostBodyBytes()),
    // One more for the header row
    limit: IMPORT_SAMPLE_ROWS + 1,
  });
  if (!parsed.rows.length) {
    throw new Error("No rows found to preview.");
  }

  var columnNames = tableCreateDataColumnNames(parsed.rows[0]);
  var headers = columnNames.names;
  var dataRows = parsed.rows.slice(1);
  if (!dataRows.length) {
    throw new Error("No data rows found to preview.");
  }

  dataRows.forEach(function (row, index) {
    if (row.length > headers.length) {
      throw new Error(
        "Row " +
          (index + 1) +
          " has " +
          row.length +
          " values, but only " +
          headers.length +
          " columns were provided.",
      );
    }
  });

  return {
    kind: "delimited",
    delimiter: delimiter,
    columns: headers.map(function (name, columnIndex) {
      return {
        name: name,
        type: inferCreateTableDelimitedColumnType(
          dataRows.map(function (row) {
            return row[columnIndex] || "";
          }),
        ),
        skip: false,
      };
    }),
    renamed: columnNames.renamed,
    rows: dataRows,
    complete: parsed.complete,
  };
}

// The preview of text that is all in memory
function tableCreateTextPreview(text) {
  if (!text.trim()) {
    throw new Error("Paste rows before previewing.");
  }
  if (importTextLooksLikeJson(text)) {
    return tableCreateJsonPreview(text);
  }
  var complete = text.length <= IMPORT_SAMPLE_BYTES;
  return tableCreateDelimitedPreview({
    text: complete ? text : text.slice(0, IMPORT_SAMPLE_BYTES),
    complete: complete,
  });
}

// The preview of a file, which reads only the start of it unless it is JSON
async function tableCreateFilePreview(file) {
  var sample = await readImportSample(file);
  if (sample.complete) {
    if (!sample.text.trim()) {
      throw new Error("That file is empty.");
    }
    return tableCreateTextPreview(sample.text);
  }
  if (importTextLooksLikeJson(sample.text)) {
    if (file.size > IMPORT_JSON_MAX_BYTES) {
      throw new Error(
        "JSON files larger than " +
          importBytesText(IMPORT_JSON_MAX_BYTES) +
          " cannot be imported. CSV and TSV files can be any size.",
      );
    }
    return tableCreateJsonPreview(await readTextFile(file));
  }
  return tableCreateDelimitedPreview(sample);
}

// The value that will be stored for a value from a CSV or TSV file, in a
// column of this type. SQLite converts the text of a number to a number
// when it is stored in an integer or float column, so numbers are sent
// as their text: this keeps integers too large for JavaScript intact.
function tableCreateDelimitedValue(raw, type) {
  if (type === "text") {
    return raw;
  }
  var trimmed = raw.trim();
  return trimmed === "" ? null : trimmed;
}

function tableCreateDelimitedValueMatchesType(trimmed, type) {
  return type === "integer"
    ? createTableDelimitedValueIsInteger(trimmed)
    : createTableDelimitedValueIsFloat(trimmed);
}

// The preview's rows as lists of the values that will be stored
function tableCreatePreviewValues(preview, limit) {
  return preview.rows.slice(0, limit).map(function (row) {
    return preview.columns.map(function (column, index) {
      if (preview.kind === "json") {
        return row[index];
      }
      return tableCreateDelimitedValue(row[index] || "", column.type);
    });
  });
}

function tableCreateDataRecommendedPrimaryKey(preview) {
  var rows = tableCreatePreviewValues(preview, IMPORT_SAMPLE_ROWS);
  var candidates = [];
  preview.columns.forEach(function (column, columnIndex) {
    if (column.skip) {
      return;
    }
    var distinctValues = {};
    var maxLength = 0;
    var valid = rows.length > 0;
    rows.forEach(function (row) {
      if (!valid) {
        return;
      }
      var value = row[columnIndex];
      if (value === null || typeof value === "undefined") {
        valid = false;
        return;
      }
      var text = String(value).trim();
      if (!text || text.length >= 20 || /\s/.test(text)) {
        valid = false;
        return;
      }
      if (distinctValues[text]) {
        valid = false;
        return;
      }
      distinctValues[text] = true;
      maxLength = Math.max(maxLength, text.length);
    });
    if (valid) {
      candidates.push({
        name: column.name,
        maxLength: maxLength,
        columnIndex: columnIndex,
      });
    }
  });
  candidates.sort(function (left, right) {
    if (left.maxLength !== right.maxLength) {
      return left.maxLength - right.maxLength;
    }
    return left.columnIndex - right.columnIndex;
  });
  return candidates.length ? candidates[0].name : TABLE_CREATE_AUTOMATIC_PK;
}

function tableCreateDataPreviewSummary(state, preview) {
  var shown = Math.min(preview.rows.length, IMPORT_PREVIEW_ROWS);
  if (preview.complete) {
    if (shown === preview.rows.length) {
      return "Previewing " + shown + " row" + (shown === 1 ? "." : "s.");
    }
    return (
      "Previewing the first " +
      shown +
      " of " +
      importRowsText(preview.rows.length) +
      "."
    );
  }
  return (
    "Previewing the first " +
    shown +
    " rows of " +
    (state.dataFile
      ? "this " + importBytesText(state.dataFile.size) + " file."
      : "this data.") +
    " Column types are detected from the first " +
    importRowsText(preview.rows.length) +
    "."
  );
}

function renderTableCreateDataPreviewRows(tbody, preview) {
  tbody.textContent = "";
  tableCreatePreviewValues(preview, IMPORT_PREVIEW_ROWS).forEach(
    function (row) {
      var tr = _E("tr");
      row.forEach(function (value, index) {
        var td = _E("td");
        td.textContent = bulkInsertPreviewValue(
          typeof value === "undefined" ? null : value,
        );
        if (value === null || typeof value === "undefined") {
          td.classList.add("table-create-data-preview-null");
        }
        if (preview.columns[index].skip) {
          td.classList.add("table-create-data-preview-skipped");
        }
        tr.appendChild(td);
      });
      tbody.appendChild(tr);
    },
  );
}

// The value of a column's type select that leaves it out of the table
var TABLE_CREATE_SKIP_COLUMN = "skip";

// The primary key choices: the automatic ID, then each column that will
// be imported. The choice is kept as the column it was, so that it
// follows that column when it is renamed.
function renderTableCreateDataPkOptions(state, preview) {
  var pkSelect = state.dataPkSelect;
  var selected = pkSelect.selectedOptions[0];
  var selectedIndex =
    selected && selected.dataset.columnIndex
      ? Number(selected.dataset.columnIndex)
      : null;
  pkSelect.textContent = "";
  pkSelect.appendChild(
    _E("option", {
      value: TABLE_CREATE_AUTOMATIC_PK,
      text: "Automatic ID column",
    }),
  );
  preview.columns.forEach(function (column, index) {
    if (column.skip) {
      return;
    }
    var option = _E("option", {
      value: column.name.trim(),
      text: column.name.trim() || "(column " + (index + 1) + ")",
    });
    option.dataset.columnIndex = String(index);
    if (index === selectedIndex) {
      option.selected = true;
    }
    pkSelect.appendChild(option);
  });
}

// Marks the names that cannot be used: blank, or the same as the name of
// another column that will be imported
function syncTableCreateDataColumnNameValidity(state, preview) {
  var counts = {};
  preview.columns.forEach(function (column) {
    if (!column.skip) {
      var key = column.name.trim().toLowerCase();
      counts[key] = (counts[key] || 0) + 1;
    }
  });
  state.dataPreview
    .querySelectorAll(".table-create-data-preview-column-name")
    .forEach(function (input, index) {
      var column = preview.columns[index];
      var key = column.name.trim().toLowerCase();
      var invalid = !column.skip && (!key || counts[key] > 1);
      if (invalid) {
        input.setAttribute("aria-invalid", "true");
      } else {
        input.removeAttribute("aria-invalid");
      }
    });
}

function renderTableCreateDataPreview(state, preview) {
  state.dataPreview.textContent = "";

  var summary = _E("p", {
    class: "table-create-data-preview-summary",
    text: tableCreateDataPreviewSummary(state, preview),
  });
  state.dataPreview.appendChild(summary);
  if (preview.renamed && preview.renamed.length) {
    state.dataPreview.appendChild(
      _E("p", {
        class: "table-create-data-preview-renamed",
        text: tableCreateDataRenamedText(preview.renamed),
      }),
    );
  }

  var pkField = _E("div", { class: "table-create-data-pk-field" });
  var pkLabel = _E("label", {
    class: "table-create-data-label",
    attrs: { for: "table-create-data-primary-key" },
    text: "Primary key",
  });
  var pkSelect = _E("select", {
    id: "table-create-data-primary-key",
    class: "table-create-input table-create-data-primary-key",
  });
  pkSelect.addEventListener("change", function () {
    clearSchemaDialogError(state);
  });
  state.dataPkSelect = pkSelect;
  renderTableCreateDataPkOptions(state, preview);
  pkSelect.value = tableCreateDataRecommendedPrimaryKey(preview);
  pkField.appendChild(pkLabel);
  pkField.appendChild(pkSelect);
  state.dataPreview.appendChild(pkField);

  var tableWrap = _E("div", { class: "table-create-data-preview-table-wrap" });
  var table = _E("table", { class: "table-create-data-preview-table" });
  var thead = _E("thead");
  var headerRow = _E("tr");
  var tbody = _E("tbody");
  preview.columns.forEach(function (column, index) {
    var position = index + 1;
    // The name, which starts as the header and can be changed
    var nameInput = _E("input", {
      type: "text",
      class: "table-create-data-preview-column-name",
      attrs: {
        "aria-label": "Name of column " + position,
        autocomplete: "off",
        spellcheck: "false",
      },
    });
    nameInput.value = column.name;
    nameInput.addEventListener("input", function () {
      column.name = nameInput.value;
      clearSchemaDialogError(state);
      renderTableCreateDataPkOptions(state, preview);
      syncTableCreateDataColumnNameValidity(state, preview);
    });
    // The detected type, which can be changed, or skip to leave the
    // column out of the table
    var typeSelect = _E("select", {
      class: "table-create-data-preview-type",
      attrs: { "aria-label": "Type of column " + position },
    });
    ["text", "integer", "float"].forEach(function (type) {
      typeSelect.appendChild(_E("option", { value: type, text: type }));
    });
    typeSelect.appendChild(
      _E("option", { value: TABLE_CREATE_SKIP_COLUMN, text: "skip column" }),
    );
    typeSelect.value = column.skip ? TABLE_CREATE_SKIP_COLUMN : column.type;
    var th = _E("th", { scope: "col" }, nameInput, typeSelect);
    typeSelect.addEventListener("change", function () {
      column.skip = typeSelect.value === TABLE_CREATE_SKIP_COLUMN;
      if (!column.skip) {
        column.type = typeSelect.value;
      }
      nameInput.disabled = column.skip;
      th.classList.toggle("table-create-data-preview-skipped", column.skip);
      clearSchemaDialogError(state);
      renderTableCreateDataPkOptions(state, preview);
      syncTableCreateDataColumnNameValidity(state, preview);
      renderTableCreateDataPreviewRows(tbody, preview);
    });
    headerRow.appendChild(th);
  });
  thead.appendChild(headerRow);
  table.appendChild(thead);
  renderTableCreateDataPreviewRows(tbody, preview);
  table.appendChild(tbody);
  tableWrap.appendChild(table);
  state.dataPreview.appendChild(tableWrap);
  state.dataPreview.hidden = false;
}

function resetTableCreateDataPreview(state) {
  state.dataPreviewData = null;
  state.dataPreviewReady = false;
  state.dataPhase = "edit";
  state.dataImport = null;
  state.dataPkSelect = null;
  state.dataPreview.hidden = true;
  state.dataPreview.textContent = "";
  if (state.batch) {
    // The file of the step that was showing
    state.dataFile = null;
    state.batch = null;
  }
  if (state.batchImports) {
    state.batchImports.remove();
    state.batchImports = null;
  }
  if (state.dataImportPanel) {
    state.dataImportPanel.reset();
    state.dataImportSummary.textContent = "";
  }
  syncTableCreateModeUi(state);
}

function tableCreateTableNameFromFileName(fileName) {
  var baseName = (fileName || "").replace(/^.*[\\/]/, "");
  var nameWithoutExtension = baseName.replace(/\.[^.]*$/, "");
  return nameWithoutExtension
    .trim()
    .replace(/\s+/g, "_")
    .toLowerCase()
    .replace(/[^a-z0-9_]/g, "");
}

// Shows the file that the table will be created from, in place of the
// textarea, if it was too large to put there
function syncTableCreateDataFileUi(state) {
  var file = state.dataFile;
  state.dataTextarea.hidden = !!file;
  state.dataFileInfo.hidden = !file;
  state.dataFileName.textContent = file
    ? file.name + " (" + importBytesText(file.size) + ")"
    : "";
}

function removeTableCreateDataFile(state) {
  state.dataFile = null;
  syncTableCreateDataFileUi(state);
  resetTableCreateDataPreview(state);
  clearSchemaDialogError(state);
  updateTableCreateDialogButtons(state);
  state.dataTextarea.focus();
}

// A small file is put in the textarea, where it can be edited. A larger
// one is kept as a file, and only ever read a piece at a time.
async function loadTableCreateDataTextFile(state, file) {
  if (!file) {
    return;
  }
  try {
    await loadImportTools();
  } catch (_error) {
    showSchemaDialogError(state, IMPORT_TOOLS_LOAD_ERROR);
    return;
  }
  try {
    var text = null;
    if (file.size <= IMPORT_TEXTAREA_MAX_BYTES) {
      text = await readTextFile(file);
    }
    var tableName = tableCreateTableNameFromFileName(file.name);
    if (tableName) {
      state.tableName.value = tableName;
      state.tableName.dispatchEvent(new Event("input", { bubbles: true }));
    }
    clearSchemaDialogError(state);
    if (text !== null) {
      state.dataFile = null;
      syncTableCreateDataFileUi(state);
      state.dataTextarea.value = text;
      state.dataTextarea.dispatchEvent(new Event("input", { bubbles: true }));
      state.dataTextarea.focus();
      return;
    }
    state.dataTextarea.value = "";
    state.dataFile = file;
    syncTableCreateDataFileUi(state);
    // There is nothing to edit, so go straight to the preview
    await previewTableCreateDataRows(state);
  } catch (_error) {
    showSchemaDialogError(state, "Could not read that text file.");
  }
}

// Focuses the preview's first control, the primary key select. Not on a
// touch screen, where a select that takes focus by itself looks as if it
// had been tapped: the button that moves on is focused there instead.
function focusTableCreateDataPreview(state) {
  var touch =
    window.matchMedia && window.matchMedia("(pointer: coarse)").matches;
  (touch || !state.dataPkSelect
    ? state.saveButton
    : state.dataPkSelect
  ).focus();
}

function showTableCreateDataPreview(state, preview) {
  state.dataPreviewData = preview;
  state.dataPreviewReady = true;
  state.dataPhase = "preview";
  renderTableCreateDataPreview(state, preview);
  updateTableCreateDialogButtons(state);
}

// Shows the preview. Text in the textarea is previewed straight away, if
// edit-tools-import.js has loaded, which it usually has: switching to
// this mode loads it. A file has to be read first, so this returns a
// promise for that.
function previewTableCreateDataRows(state) {
  clearSchemaDialogError(state);
  resetTableCreateDataPreview(state);
  if (!importToolsLoaded()) {
    return loadImportTools().then(
      function () {
        return previewTableCreateDataRows(state);
      },
      function () {
        showSchemaDialogError(state, IMPORT_TOOLS_LOAD_ERROR);
        updateTableCreateDialogButtons(state);
      },
    );
  }
  function failed(error) {
    showSchemaDialogError(state, error.message || "Could not preview rows.");
    updateTableCreateDialogButtons(state);
  }
  if (state.dataFile) {
    var file = state.dataFile;
    return tableCreateFilePreview(file).then(function (preview) {
      if (state.dataFile === file) {
        showTableCreateDataPreview(state, preview);
      }
    }, failed);
  }
  try {
    showTableCreateDataPreview(
      state,
      tableCreateTextPreview(state.dataTextarea.value),
    );
  } catch (error) {
    failed(error);
  }
  return Promise.resolve();
}

function tableCreateDataUsesAutomaticId(state) {
  return (
    !state.dataPkSelect ||
    state.dataPkSelect.value === TABLE_CREATE_AUTOMATIC_PK
  );
}

// The create table request for the previewed data: the table with its
// columns, and no rows. Those are inserted afterwards.
function collectTableCreateDataPayload(state) {
  var automaticId = tableCreateDataUsesAutomaticId(state);
  var columns = state.dataPreviewData.columns
    .filter(function (column) {
      return !column.skip;
    })
    .map(function (column) {
      return { name: column.name.trim(), type: column.type };
    });
  if (automaticId) {
    columns.unshift({ name: "id", type: "integer" });
  }
  return {
    table: state.tableName.value.trim(),
    columns: columns,
    pk: automaticId ? "id" : state.dataPkSelect.value,
  };
}

function validateTableCreateDataPayload(payload, state) {
  var tableNameError = validateTableCreateTableName(payload.table);
  if (tableNameError) {
    return tableNameError;
  }
  if (!state.dataPreviewData.rows.length) {
    return "No rows found to create.";
  }
  var columns = state.dataPreviewData.columns;
  var seen = {};
  var imported = 0;
  for (var i = 0; i < columns.length; i += 1) {
    if (columns[i].skip) {
      continue;
    }
    imported += 1;
    var name = columns[i].name.trim();
    if (!name) {
      return "Column " + (i + 1) + " needs a name.";
    }
    if (/[\r\n]/.test(name)) {
      return "Column names cannot contain newlines.";
    }
    var key = name.toLowerCase();
    if (seen[key]) {
      return "Duplicate column name: " + name;
    }
    seen[key] = true;
  }
  if (!imported) {
    return "Every column is skipped. Choose at least one column to import.";
  }
  if (tableCreateDataUsesAutomaticId(state) && seen.id) {
    return (
      "Automatic ID column cannot be used because the pasted data " +
      "already has an id column."
    );
  }
  return null;
}

function fallbackTableUrl(tableName) {
  var data = databaseCreateTableData() || {};
  if (!data.path) {
    return null;
  }
  return data.path.replace(/\/-\/create$/, "/" + encodeURIComponent(tableName));
}

// The URL of an API of the table that was just created
function tableCreateTableApiUrl(responseData, payload, path) {
  var tableUrl =
    responseData.table_url ||
    fallbackTableUrl(responseData.table || payload.table);
  if (!tableUrl) {
    return null;
  }
  var url = new URL(tableUrl, location.href);
  url.hash = "";
  url.search = "";
  url.pathname = url.pathname.replace(/\/$/, "") + path;
  return url.toString();
}

function tableCreateSetColumnTypeUrl(responseData, payload) {
  return tableCreateTableApiUrl(responseData, payload, "/-/set-column-type");
}

// The function that turns each row of the previewed data into the values
// to insert. An automatic ID is the number of the row, so that sending
// rows a second time cannot add them twice. mismatches counts, for each
// column, the values that are not of the column's type.
function tableCreateDataRowMapper(preview, automaticId, mismatches) {
  var types = preview.columns.map(function (column) {
    return column.type;
  });
  var skipped = preview.columns.map(function (column) {
    return !!column.skip;
  });
  var count = types.length;
  if (preview.kind === "json") {
    return function (row, rowNumber) {
      var values = row.filter(function (_value, index) {
        return !skipped[index];
      });
      return automaticId ? [rowNumber].concat(values) : values;
    };
  }
  return function (row, rowNumber) {
    if (row.length > count) {
      throw new Error(
        "has " +
          row.length +
          " values, but only " +
          count +
          " columns were provided.",
      );
    }
    var values = automaticId ? [rowNumber] : [];
    for (var i = 0; i < count; i += 1) {
      if (skipped[i]) {
        continue;
      }
      var raw = i < row.length ? row[i] : "";
      var type = types[i];
      var value = tableCreateDelimitedValue(raw, type);
      if (
        type !== "text" &&
        value !== null &&
        !tableCreateDelimitedValueMatchesType(value, type)
      ) {
        mismatches[i] += 1;
        value = raw;
      }
      values.push(value);
    }
    return values;
  };
}

// What happened to an import, for the end of the create table dialog.
// summary is the element to fill in, dataImport the table that was
// imported into and preview the data it came from. onDrop is called by
// the button that drops the table of an import that did not finish.
function renderTableCreateDataImportSummary(
  summary,
  dataImport,
  preview,
  stats,
  mismatches,
  onDrop,
) {
  summary.textContent = "";
  var ignored = stats.rowsIgnored || 0;
  var rows = importRowsText(stats.rowsSent - ignored);
  var were = stats.rowsSent - ignored === 1 ? " was" : " were";
  var text;
  if (stats.status === "complete") {
    text = "Imported " + rows + " into " + dataImport.table + ".";
  } else if (stats.status === "failed") {
    text =
      stats.error +
      " " +
      rows +
      were +
      " imported into " +
      dataImport.table +
      " before that.";
  } else {
    text =
      "Import stopped. " +
      rows +
      were +
      " imported into " +
      dataImport.table +
      " before it stopped.";
  }
  if (ignored) {
    text +=
      " " +
      importRowsText(ignored) +
      (ignored === 1 ? " was" : " were") +
      " left out as " +
      (ignored === 1 ? "a duplicate." : "duplicates.");
  }
  if (stats.rowsSkipped) {
    text +=
      " " +
      importRowsText(stats.rowsSkipped) +
      (stats.rowsSkipped === 1 ? " was skipped." : " were skipped.");
  }
  summary.appendChild(
    _E("p", { class: "table-create-data-import-result", text: text }),
  );

  var mismatched = preview.columns.filter(function (_column, index) {
    return mismatches[index] > 0;
  });
  if (mismatched.length) {
    summary.appendChild(
      _E("p", {
        text: "Some values did not match the type of their column, and were stored as they are:",
      }),
    );
    var list = _E("ul", { class: "table-create-data-import-mismatches" });
    preview.columns.forEach(function (column, index) {
      if (mismatches[index] > 0) {
        list.appendChild(
          _E("li", {
            text:
              column.name +
              ": " +
              importNumberText(mismatches[index]) +
              (mismatches[index] === 1 ? " value is" : " values are") +
              " not " +
              (column.type === "integer" ? "an integer" : "a number"),
          }),
        );
      }
    });
    summary.appendChild(list);
  }

  if (stats.status !== "complete" && dataImport.dropUrl) {
    summary.appendChild(
      _E("button", {
        type: "button",
        class: "modal-btn modal-btn-ghost table-create-data-drop-table",
        text: "Drop table " + dataImport.table,
        on: { click: onDrop },
      }),
    );
  }
}

// Drops a table that an import created. Throws an Error if it could not.
async function requestTableCreateDataDrop(dropUrl) {
  var response = await fetch(dropUrl, {
    method: "POST",
    headers: {
      "Content-Type": "application/json",
      Accept: "application/json",
    },
    body: JSON.stringify({ confirm: true }),
  });
  var responseData = null;
  try {
    responseData = await response.json();
  } catch (_error) {
    responseData = null;
  }
  if (!response.ok || (responseData && responseData.ok === false)) {
    throw rowMutationRequestError(response, responseData);
  }
}

// Drops the table that an import which did not finish created, and goes
// back to the preview so that it can be tried again
async function dropTableCreateDataTable(state) {
  var dataImport = state.dataImport;
  if (!dataImport || !dataImport.dropUrl || state.isSaving) {
    return;
  }
  clearSchemaDialogError(state);
  setTableCreateDialogSaving(state, true);
  try {
    await requestTableCreateDataDrop(dataImport.dropUrl);
    state.dataImport = null;
    state.dataPhase = "preview";
    state.dataImportPanel.reset();
    state.dataImportSummary.textContent = "";
    setTableCreateDialogSaving(state, false);
    state.saveButton.focus();
  } catch (error) {
    setTableCreateDialogSaving(state, false);
    showSchemaDialogError(state, error.message || "Could not drop table");
  }
}

// Goes to the table that the import created
function viewTableCreateDataTable(state) {
  var tableUrl = state.dataImport && state.dataImport.tableUrl;
  state.modal.close({ restoreFocus: false });
  if (tableUrl) {
    location.href = tableUrl;
  } else {
    location.reload();
  }
}

// Makes a create table request, resolving to the API's response. Throws
// an Error if the table could not be created.
async function requestTableCreateDataTable(data, payload) {
  var response = await fetch(data.path, {
    method: "POST",
    headers: {
      "Content-Type": "application/json",
      Accept: "application/json",
    },
    body: JSON.stringify(payload),
  });
  var responseData = null;
  try {
    responseData = await response.json();
  } catch (_error) {
    responseData = null;
  }
  if (!response.ok || !responseData || responseData.ok === false) {
    throw rowMutationRequestError(response, responseData);
  }
  return responseData;
}

// The table that a create table request made, which rows are about to be
// imported into
function tableCreateDataImportState(data, responseData, payload) {
  return {
    table: responseData.table || payload.table,
    tableUrl:
      responseData.table_url ||
      fallbackTableUrl(responseData.table || payload.table),
    dropUrl: data.canDropTable
      ? tableCreateTableApiUrl(responseData, payload, "/-/drop")
      : null,
    running: true,
    stopping: false,
    asking: false,
  };
}

// Inserts the rows of previewed data into the table that was created for
// it, resolving to {stats, mismatches}: see runRowImport() and
// tableCreateDataRowMapper().
//
// options:
//   data         - databaseCreateTableData()
//   preview      - the preview of the data
//   blob         - the CSV or TSV itself, which is not read for JSON
//   payload      - the create table request that was made
//   responseData - and the response to it
//   automaticId  - true if the table has an automatic ID column
//   panel        - the createImportProgressPanel() to show progress in
//   isCancelled  - function returning true once the import should stop
//   onAsking     - function (asking), called with true when the import
//                  asks a question and false once it has been answered
async function importTableCreateDataRows(options) {
  var data = options.data;
  var preview = options.preview;
  var payload = options.payload;
  var panel = options.panel;
  var mismatches = preview.columns.map(function () {
    return 0;
  });
  var stats;
  try {
    stats = await runRowImport({
      source:
        preview.kind === "json"
          ? arrayImportSource(preview.rows)
          : delimitedImportSource(options.blob, preview.delimiter, {
              maxRowChars: importMaxRowChars(data.maxPostBodyBytes),
              skipRows: 1,
            }),
      mapRow: tableCreateDataRowMapper(
        preview,
        options.automaticId,
        mismatches,
      ),
      columns: payload.columns.map(function (column) {
        return column.name;
      }),
      url: tableCreateTableApiUrl(options.responseData, payload, "/-/insert"),
      // Rows with an automatic ID cannot be duplicates of each other
      body: options.automaticId ? { ignore: true } : {},
      ignoreWhenResending: true,
      canIgnore: true,
      maxPostBodyBytes: data.maxPostBodyBytes,
      isCancelled: options.isCancelled,
      onProgress: function (progress) {
        panel.update(progress);
      },
      ask: async function (question) {
        options.onAsking(true);
        var answer = await panel.ask(question);
        options.onAsking(false);
        return answer;
      },
    });
  } catch (error) {
    stats = {
      status: "failed",
      error: error.message || "The import failed.",
      rowsSent: 0,
      rowsSkipped: 0,
      bytesRead: 0,
      totalBytes: 1,
    };
  }
  return { stats: stats, mismatches: mismatches };
}

// Whether an import finished with nothing to say about it
function tableCreateDataImportIsClean(stats, mismatches) {
  return (
    stats.status === "complete" &&
    !stats.rowsSkipped &&
    !stats.rowsIgnored &&
    !mismatches.some(function (count) {
      return count > 0;
    })
  );
}

// Creates the table for the previewed data, then imports its rows
async function createTableFromDataPreview(state) {
  var data = databaseCreateTableData();
  if (!data || !data.path) {
    showSchemaDialogError(state, "Could not find the create table URL.");
    return;
  }
  var preview = state.dataPreviewData;
  var payload = collectTableCreateDataPayload(state);
  var validationError = validateTableCreateDataPayload(payload, state);
  if (validationError) {
    showSchemaDialogError(state, validationError);
    return;
  }
  var automaticId = tableCreateDataUsesAutomaticId(state);
  clearSchemaDialogError(state);
  setTableCreateDialogSaving(state, true);
  var responseData = null;
  try {
    responseData = await requestTableCreateDataTable(data, payload);
  } catch (error) {
    setTableCreateDialogSaving(state, false);
    showSchemaDialogError(state, error.message || "Could not create table");
    return;
  }

  var dataImport = tableCreateDataImportState(data, responseData, payload);
  state.dataImport = dataImport;
  state.dataPhase = "import";
  var panel = ensureTableCreateDataImportPanel(state);
  panel.reset();
  state.dataImportSummary.textContent = "";
  updateTableCreateDialogButtons(state);

  var stopWarning = warnBeforeLeavingDuringImport();
  var result = await importTableCreateDataRows({
    data: data,
    preview: preview,
    blob: tableCreateDataBlob(state),
    payload: payload,
    responseData: responseData,
    automaticId: automaticId,
    panel: panel,
    isCancelled: function () {
      return dataImport.stopping;
    },
    onAsking: function (asking) {
      dataImport.asking = asking;
      updateTableCreateDialogButtons(state);
    },
  });
  var stats = result.stats;
  var mismatches = result.mismatches;
  stopWarning();
  dataImport.running = false;
  dataImport.stats = stats;
  if (tableCreateDataImportIsClean(stats, mismatches)) {
    viewTableCreateDataTable(state);
    return;
  }
  state.dataPhase = "done";
  panel.update(stats);
  renderTableCreateDataImportSummary(
    state.dataImportSummary,
    dataImport,
    preview,
    stats,
    mismatches,
    function () {
      dropTableCreateDataTable(state);
    },
  );
  setTableCreateDialogSaving(state, false);
  state.saveButton.focus();
}

// The progress of the import of one table, then what happened to it
function ensureTableCreateDataImportPanel(state) {
  if (!state.dataImportPanel) {
    state.dataImportPanel = createImportProgressPanel("imported");
    state.dataImportSummary = _E("div", {
      class: "table-create-data-import-summary",
      attrs: { role: "status" },
    });
    state.dataImportElement.appendChild(state.dataImportPanel.element);
    state.dataImportElement.appendChild(state.dataImportSummary);
  }
  return state.dataImportPanel;
}

// Several files that were dropped, pasted or opened together make a
// batch: state.batch is {items, index, leftOut}. Each item is a file and
// the table to create from it: {file, preview, tableName, pkColumnIndex},
// then {payload, automaticId} once its step has been confirmed. The
// preview phase shows one item at a time, item number index, and nothing
// is created until the last has been confirmed. Then every table is
// created and imported into at once. leftOut lists the files that could
// not be used, as {name, reason}.

// Starts a batch from files, or shows why none of them can be used
async function loadTableCreateDataFiles(state, files) {
  files = Array.prototype.slice.call(files || []);
  if (files.length < 2) {
    await loadTableCreateDataTextFile(state, files[0]);
    return;
  }
  try {
    await loadImportTools();
  } catch (_error) {
    showSchemaDialogError(state, IMPORT_TOOLS_LOAD_ERROR);
    return;
  }
  var results = await Promise.all(
    files.map(function (file) {
      if (!isImportableFile(file)) {
        return { file: file, reason: "not a CSV, TSV or JSON file" };
      }
      return tableCreateFilePreview(file).then(
        function (preview) {
          return { file: file, preview: preview };
        },
        function (error) {
          return {
            file: file,
            reason: error.message || "Could not preview rows.",
          };
        },
      );
    }),
  );
  if (!state.dialog.open || !tableCreateIsDataMode(state) || state.isSaving) {
    return;
  }
  var items = [];
  var leftOut = [];
  var usedNames = {};
  results.forEach(function (result) {
    if (!result.preview) {
      leftOut.push({
        name: result.file.name || "A file",
        reason: result.reason,
      });
      return;
    }
    // Two files of the same name get different table names
    var base = tableCreateTableNameFromFileName(result.file.name);
    var tableName = base;
    for (var n = 2; tableName && usedNames[tableName]; n += 1) {
      tableName = base + "_" + n;
    }
    usedNames[tableName] = true;
    items.push({
      file: result.file,
      preview: result.preview,
      tableName: tableName,
    });
  });
  if (!items.length) {
    showSchemaDialogError(
      state,
      "None of those files can be used. " +
        leftOut
          .map(function (file) {
            return file.name + ": " + file.reason.replace(/\.$/, "") + ".";
          })
          .join(" "),
    );
    return;
  }
  resetTableCreateDataPreview(state);
  state.dataTextarea.value = "";
  state.dataFile = null;
  syncTableCreateDataFileUi(state);
  state.batch = { items: items, index: 0, leftOut: leftOut };
  showTableCreateBatchStep(state, 0);
}

// Shows the preview of one file of the batch, as it was left
function showTableCreateBatchStep(state, index) {
  var batch = state.batch;
  var item = batch.items[index];
  batch.index = index;
  clearSchemaDialogError(state);
  state.dataFile = item.file;
  state.tableName.value = item.tableName;
  renderTableCreateBatchStep(state);
  showTableCreateDataPreview(state, item.preview);
  // The primary key that was chosen, unless its column is now skipped
  if (typeof item.pkColumnIndex !== "undefined") {
    var chosen = TABLE_CREATE_AUTOMATIC_PK;
    Array.prototype.forEach.call(state.dataPkSelect.options, function (option) {
      if (
        item.pkColumnIndex !== null &&
        option.dataset.columnIndex === String(item.pkColumnIndex)
      ) {
        chosen = option.value;
      }
    });
    state.dataPkSelect.value = chosen;
  }
  state.fields.scrollTop = 0;
  focusTableCreateDataPreview(state);
}

// Which file of the batch this is, and the files that were left out
function renderTableCreateBatchStep(state) {
  var batch = state.batch;
  var file = batch.items[batch.index].file;
  state.batchCount.textContent =
    batch.index +
    1 +
    "/" +
    batch.items.length +
    (batch.items.length === 1 ? " file" : " files");
  state.batchFileName.textContent =
    (file.name || "Unnamed file") + " (" + importBytesText(file.size) + ")";
  state.batchLeftOut.textContent = "";
  state.batchLeftOut.hidden = !batch.leftOut.length;
  if (batch.leftOut.length) {
    state.batchLeftOut.appendChild(
      _E("p", {
        text:
          batch.leftOut.length === 1
            ? "1 file was left out:"
            : batch.leftOut.length + " files were left out:",
      }),
    );
    var list = _E("ul");
    batch.leftOut.forEach(function (leftOut) {
      list.appendChild(
        _E("li", { text: leftOut.name + ": " + leftOut.reason }),
      );
    });
    state.batchLeftOut.appendChild(list);
  }
}

// Keeps what the step that is showing has been set to
function storeTableCreateBatchStep(state) {
  var item = state.batch.items[state.batch.index];
  item.tableName = state.tableName.value;
  var selected = state.dataPkSelect && state.dataPkSelect.selectedOptions[0];
  item.pkColumnIndex =
    selected && selected.dataset.columnIndex
      ? Number(selected.dataset.columnIndex)
      : null;
}

function tableCreateBatchTableNameError(batch, item, tableName) {
  var key = tableName.toLowerCase();
  for (var i = 0; i < batch.items.length; i += 1) {
    var other = batch.items[i];
    if (other !== item && other.tableName.trim().toLowerCase() === key) {
      return (
        (other.file.name || "Another file") +
        " is also set to create a table called " +
        tableName +
        ". Give one of them a different name."
      );
    }
  }
  return null;
}

// Confirms the step that is showing and moves on to the next file, or
// creates the tables if that was the last one
async function advanceTableCreateBatch(state) {
  var batch = state.batch;
  var item = batch.items[batch.index];
  storeTableCreateBatchStep(state);
  var payload = collectTableCreateDataPayload(state);
  var validationError =
    validateTableCreateDataPayload(payload, state) ||
    tableCreateBatchTableNameError(batch, item, payload.table);
  if (validationError) {
    showSchemaDialogError(state, validationError);
    return;
  }
  item.payload = payload;
  item.automaticId = tableCreateDataUsesAutomaticId(state);
  if (batch.index < batch.items.length - 1) {
    showTableCreateBatchStep(state, batch.index + 1);
    return;
  }
  await createTablesFromBatch(state);
}

function backTableCreateBatch(state) {
  storeTableCreateBatchStep(state);
  showTableCreateBatchStep(state, state.batch.index - 1);
}

// Leaves the file that is showing out of the batch
function skipTableCreateBatchFile(state) {
  var batch = state.batch;
  if (!batch || state.isSaving || tableCreateDataPhase(state) !== "preview") {
    return;
  }
  batch.items.splice(batch.index, 1);
  if (!batch.items.length) {
    // Nothing left: back to choosing data
    resetTableCreateDataPreview(state);
    syncTableCreateDataFileUi(state);
    state.tableName.value = "";
    clearSchemaDialogError(state);
    updateTableCreateDialogButtons(state);
    state.dataTextarea.focus();
    return;
  }
  showTableCreateBatchStep(
    state,
    Math.min(batch.index, batch.items.length - 1),
  );
}

// Creates every table of the batch and imports their rows, all at once,
// showing the progress of each. Stays open afterwards to show what
// happened, with a link to each table.
async function createTablesFromBatch(state) {
  var data = databaseCreateTableData();
  var batch = state.batch;
  clearSchemaDialogError(state);
  // Stands for all of the imports: Stop imports sets its stopping
  var all = { running: true, stopping: false, asking: false };
  state.dataImport = all;
  state.dataPhase = "import";
  ensureTableCreateDataImportPanel(state).reset();
  state.dataImportSummary.textContent = "";
  var list = _E("div", { class: "table-create-batch-imports" });
  batch.items.forEach(function (item) {
    item.panel = createImportProgressPanel("imported");
    item.title = _E("strong", {
      class: "table-create-batch-import-table",
      text: item.payload.table,
    });
    item.summary = _E("div", {
      class: "table-create-data-import-summary",
      attrs: { role: "status" },
    });
    item.element = _E(
      "section",
      { class: "table-create-batch-import", dataset: { status: "running" } },
      _E(
        "p",
        { class: "table-create-batch-import-title" },
        item.title,
        _E("span", {
          class: "table-create-batch-import-file",
          text: " from " + (item.file.name || "unnamed file"),
        }),
      ),
      item.panel.element,
      item.summary,
    );
    list.appendChild(item.element);
  });
  state.batchImports = list;
  state.dataImportElement.appendChild(list);
  setTableCreateDialogSaving(state, true);
  state.fields.scrollTop = 0;

  var stopWarning = warnBeforeLeavingDuringImport();
  await Promise.all(
    batch.items.map(function (item) {
      return runTableCreateBatchItem(data, item, all);
    }),
  );
  stopWarning();
  all.running = false;
  state.dataPhase = "done";
  setTableCreateDialogSaving(state, false);
  state.saveButton.focus();
}

// Creates the table of one item of the batch and imports its rows
async function runTableCreateBatchItem(data, item, all) {
  var payload = item.payload;
  var panel = item.panel;
  panel.update({
    status: "running",
    rowsSent: 0,
    rowsSkipped: 0,
    bytesRead: 0,
    totalBytes: 0,
  });
  var responseData;
  try {
    responseData = await requestTableCreateDataTable(data, payload);
  } catch (error) {
    panel.reset();
    item.element.dataset.status = "failed";
    item.summary.appendChild(
      _E("p", {
        class: "table-create-data-import-result",
        text:
          "Could not create this table: " +
          (error.message || "the request failed") +
          (/[.!?]$/.test(error.message || "") ? "" : "."),
      }),
    );
    return;
  }
  var dataImport = tableCreateDataImportState(data, responseData, payload);
  item.dataImport = dataImport;
  var result = await importTableCreateDataRows({
    data: data,
    preview: item.preview,
    blob: item.file,
    payload: payload,
    responseData: responseData,
    automaticId: item.automaticId,
    panel: panel,
    isCancelled: function () {
      return all.stopping;
    },
    onAsking: function (asking) {
      dataImport.asking = asking;
    },
  });
  dataImport.running = false;
  dataImport.stats = result.stats;
  panel.update(result.stats);
  item.element.dataset.status = result.stats.status;
  if (dataImport.tableUrl) {
    item.title.textContent = "";
    item.title.appendChild(
      _E("a", { href: dataImport.tableUrl, text: dataImport.table }),
    );
  }
  if (!tableCreateDataImportIsClean(result.stats, result.mismatches)) {
    renderTableCreateDataImportSummary(
      item.summary,
      dataImport,
      item.preview,
      result.stats,
      result.mismatches,
      function () {
        dropTableCreateBatchTable(item);
      },
    );
  }
}

// Drops the table that an import of the batch which did not finish created
async function dropTableCreateBatchTable(item) {
  var dataImport = item.dataImport;
  var button = item.summary.querySelector(".table-create-data-drop-table");
  var previousError = item.summary.querySelector(
    ".table-create-batch-import-error",
  );
  if (previousError) {
    previousError.remove();
  }
  button.disabled = true;
  try {
    await requestTableCreateDataDrop(dataImport.dropUrl);
  } catch (error) {
    button.disabled = false;
    item.summary.appendChild(
      _E("p", {
        class: "table-create-batch-import-error",
        attrs: { role: "alert" },
        text: error.message || "Could not drop table",
      }),
    );
    return;
  }
  item.element.dataset.status = "dropped";
  item.panel.reset();
  item.title.textContent = dataImport.table;
  item.summary.textContent = "";
  item.summary.appendChild(
    _E("p", {
      class: "table-create-data-import-result",
      text: "Dropped table " + dataImport.table + ".",
    }),
  );
}

async function saveTableCreateDialog(state) {
  if (state.isSaving) {
    return;
  }
  var data = databaseCreateTableData();
  if (!data || !data.path) {
    showSchemaDialogError(state, "Could not find the create table URL.");
    return;
  }
  if (tableCreateIsDataMode(state)) {
    var phase = tableCreateDataPhase(state);
    if (phase === "edit") {
      await previewTableCreateDataRows(state);
    } else if (phase === "preview") {
      if (state.batch) {
        await advanceTableCreateBatch(state);
      } else {
        await createTableFromDataPreview(state);
      }
    } else if (phase === "done") {
      if (state.batch) {
        // The tables exist now, so show them in the list of tables
        state.modal.close({ restoreFocus: false });
        location.reload();
      } else {
        viewTableCreateDataTable(state);
      }
    }
    return;
  }
  clearSchemaDialogError(state);
  var prepared = prepareTableCreateRequest(state);
  if (!prepared) {
    return;
  }
  await submitTableCreateRequest(
    state,
    data,
    prepared.payload,
    prepared.columnTypeAssignments,
  );
}

// The create table request for the columns and relationships in the
// dialog, as {payload, columnTypeAssignments}, or null after showing why
// it cannot be made. Adds a relationship that was chosen but not added yet.
function prepareTableCreateRequest(state) {
  var payload = collectTableCreatePayload(state);
  var columnTypeAssignments = collectTableCreateColumnTypeAssignments(state);
  var validationError = validateTableCreatePayload(payload);
  if (validationError) {
    showSchemaDialogError(state, validationError);
    return null;
  }
  var columnTypeValidationError = validateTableCreateColumnTypeAssignments(
    columnTypeAssignments,
  );
  if (columnTypeValidationError) {
    showSchemaDialogError(state, columnTypeValidationError);
    return null;
  }
  if (m2mSchemaInlineFormHasChoice(state)) {
    // A relationship that was chosen but not added yet
    if (!stageTableCreateM2M(state)) {
      return null;
    }
  }
  var m2mValidationError = validateTableCreateM2M(state, payload);
  if (m2mValidationError) {
    showSchemaDialogError(state, m2mValidationError);
    return null;
  }
  if (state.m2mStaged.length) {
    payload.m2m = tableCreateM2MPlan(state).map(function (planned) {
      return planned.request;
    });
  }
  return { payload: payload, columnTypeAssignments: columnTypeAssignments };
}

// Creates the table, sets its custom column types and goes to its page,
// or shows the error
async function submitTableCreateRequest(
  state,
  data,
  payload,
  columnTypeAssignments,
) {
  setTableCreateDialogSaving(state, true);
  try {
    var response = await fetch(data.path, {
      method: "POST",
      headers: {
        "Content-Type": "application/json",
        Accept: "application/json",
      },
      body: JSON.stringify(payload),
    });
    var responseData = null;
    try {
      responseData = await response.json();
    } catch (_error) {
      responseData = null;
    }
    if (!response.ok || (responseData && responseData.ok === false)) {
      throw rowMutationRequestError(response, responseData);
    }
    await assignSchemaDialogColumnTypes(
      columnTypeAssignments,
      function () {
        return tableCreateSetColumnTypeUrl(responseData, payload);
      },
      "Created table, but",
    );
    var tableUrl =
      responseData.table_url ||
      fallbackTableUrl(responseData.table || payload.table);
    state.modal.close({ restoreFocus: false });
    if (tableUrl) {
      location.href = tableUrl;
    } else {
      location.reload();
    }
  } catch (error) {
    setTableCreateDialogSaving(state, false);
    showSchemaDialogError(state, error.message || "Could not create table");
  }
}

function ensureTableCreateDialog(manager) {
  if (tableCreateDialogState) {
    return tableCreateDialogState;
  }
  if (!window.HTMLDialogElement) {
    return null;
  }

  var modal = DatasetteModal.create();
  var dialog = modal.dialog;
  var createM2MSection = buildTableCreateDialog(modal);
  tableCreateDialogState = tableCreateDialogInitialState(
    modal,
    manager,
    createM2MSection,
  );
  bindTableCreateDialogEditor(tableCreateDialogState, modal);
  bindSchemaDialogColumnReorder(tableCreateDialogState, "table-create");
  bindTableCreateDataFile(tableCreateDialogState);
  bindTableCreateDataDrop(tableCreateDialogState);

  tableCreateDialogState.dataTextarea.addEventListener("input", function () {
    resetTableCreateDataPreview(tableCreateDialogState);
    clearSchemaDialogError(tableCreateDialogState);
    updateTableCreateDialogButtons(tableCreateDialogState);
  });

  modal.beforeClose = function (source) {
    if (tableCreateDataPhase(tableCreateDialogState) === "done") {
      // The table has been created: show it in the list of tables
      location.reload();
      return true;
    }
    return confirmDiscardSchemaDialogChanges(
      tableCreateDialogHasChanges(tableCreateDialogState),
      tableCreateDialogState.batch &&
        tableCreateDialogState.batch.items.length > 1
        ? "Discard these new tables?"
        : "Discard this new table?",
    );
  };

  dialog.addEventListener("close", function () {
    var state = tableCreateDialogState;
    clearSchemaDialogError(state);
    setTableCreateDialogSaving(state, false);
  });

  return tableCreateDialogState;
}

// Fills in the create table dialog and adds it to the page, returning its
// relationships section
function buildTableCreateDialog(modal) {
  var dialog = modal.dialog;
  dialog.id = TABLE_CREATE_DIALOG_ID;
  dialog.className = "table-create-dialog";
  dialog.setAttribute("aria-labelledby", "table-create-title");
  dialog.innerHTML = `
    <div class="modal-header">
      <span class="modal-title" id="table-create-title">Create table</span>
    </div>
    <form class="table-create-form" method="post" novalidate>
      <p class="table-create-error" id="table-create-error" role="alert" tabindex="-1" hidden></p>
      <div class="modal-body table-create-fields">
        <div class="table-create-batch-step" hidden>
          <p class="table-create-batch-file"><span class="table-create-batch-count"></span> <span class="table-create-batch-file-name"></span> <button type="button" class="button-as-link table-create-batch-skip">Skip this file</button></p>
          <div class="table-create-batch-left-out" hidden></div>
        </div>
        <div class="table-create-field table-create-table-name-field">
          <label class="table-create-label" for="table-create-name">Table name</label>
          <input class="table-create-input table-create-table-name" id="table-create-name" type="text" name="table" required autocomplete="off">
        </div>
        <div class="table-create-columns">
          <div class="table-create-column-headings" aria-hidden="true">
            <span></span>
            <span>Column</span>
            <span>Type</span>
          </div>
          <div class="table-create-column-list"></div>
          <button type="button" class="table-create-add-column"><svg aria-hidden="true" xmlns="http://www.w3.org/2000/svg" width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M5 12h14"></path><path d="M12 5v14"></path></svg><span>Add column</span></button>
        </div>
        <div class="table-create-data" hidden>
          <div class="table-create-data-editor">
            <p class="table-create-data-note"><label for="table-create-data-textarea">Paste TSV, CSV, or JSON</label></p>
            <input class="table-create-data-file-input" type="file" multiple accept=".csv,.tsv,.json,.txt,text/csv,text/tab-separated-values,application/json,text/plain" hidden>
            <textarea class="table-create-input table-create-data-textarea" id="table-create-data-textarea" name="_create_rows" rows="7" spellcheck="false"></textarea>
            <p class="table-create-data-file" hidden><span class="table-create-data-file-name"></span> <button type="button" class="button-as-link table-create-data-file-remove">Remove</button></p>
            ${dataDropZoneHtml("table-create-data", "database", true)}
          </div>
          <div class="table-create-data-preview" hidden></div>
          <div class="table-create-data-import" hidden></div>
        </div>
      </div>
      <div class="modal-footer">
        <a href="#" class="table-create-mode-link table-create-from-data">Create table from data</a>
        <a href="#" class="table-create-mode-link table-create-manual" hidden>Create table manually</a>
        <button type="button" class="modal-btn modal-btn-ghost table-create-cancel">Cancel</button>
        <button type="submit" class="modal-btn modal-btn-primary table-create-save">Create table</button>
      </div>
    </form>
  `;
  var createM2MSection = createM2MSchemaSection(
    "table-create-m2m-section",
    "Link each row of the new table to any number of rows in other tables. The junction tables for these are created with the table.",
  );
  createM2MSection.element.classList.add("table-create-m2m");
  dialog
    .querySelector(".table-create-fields")
    .insertBefore(
      createM2MSection.element,
      dialog.querySelector(".table-create-data"),
    );
  document.body.appendChild(modal);
  return createM2MSection;
}

// The create table dialog's state: its elements, and what it is creating
function tableCreateDialogInitialState(modal, manager, createM2MSection) {
  var dialog = modal.dialog;
  return {
    modal: modal,
    dialog: dialog,
    form: dialog.querySelector(".table-create-form"),
    title: dialog.querySelector(".modal-title"),
    error: dialog.querySelector(".table-create-error"),
    fields: dialog.querySelector(".table-create-fields"),
    tableName: dialog.querySelector(".table-create-table-name"),
    tableNameField: dialog.querySelector(".table-create-table-name-field"),
    batchStep: dialog.querySelector(".table-create-batch-step"),
    batchCount: dialog.querySelector(".table-create-batch-count"),
    batchFileName: dialog.querySelector(".table-create-batch-file-name"),
    batchSkipButton: dialog.querySelector(".table-create-batch-skip"),
    batchLeftOut: dialog.querySelector(".table-create-batch-left-out"),
    columnsPanel: dialog.querySelector(".table-create-columns"),
    columnList: dialog.querySelector(".table-create-column-list"),
    addColumnButton: dialog.querySelector(".table-create-add-column"),
    dataPanel: dialog.querySelector(".table-create-data"),
    dataEditor: dialog.querySelector(".table-create-data-editor"),
    dataDropZone: dialog.querySelector(".table-create-data-drop-zone"),
    dataTextarea: dialog.querySelector(".table-create-data-textarea"),
    dataOpenFileButton: dialog.querySelector(".table-create-data-open-file"),
    dataFileInput: dialog.querySelector(".table-create-data-file-input"),
    dataPreview: dialog.querySelector(".table-create-data-preview"),
    createFromDataLink: dialog.querySelector(".table-create-from-data"),
    manualCreateLink: dialog.querySelector(".table-create-manual"),
    cancelButton: dialog.querySelector(".table-create-cancel"),
    saveButton: dialog.querySelector(".table-create-save"),
    isSaving: false,
    mode: "manual",
    dataFileInfo: dialog.querySelector(".table-create-data-file"),
    dataFileName: dialog.querySelector(".table-create-data-file-name"),
    dataFileRemoveButton: dialog.querySelector(
      ".table-create-data-file-remove",
    ),
    dataImportElement: dialog.querySelector(".table-create-data-import"),
    // The file to create the table from, if it is too large for the textarea
    dataFile: null,
    dataPhase: "edit",
    // The preview of the data, see tableCreateDelimitedPreview()
    dataPreviewData: null,
    // The table that has been created and is being imported into
    dataImport: null,
    dataPreviewReady: false,
    dataPkSelect: null,
    // Several files to create tables from, see loadTableCreateDataFiles()
    batch: null,
    // The progress of each of their imports
    batchImports: null,
    initialSignature: "",
    nextColumnIndex: 0,
    foreignKeyTargets: [],
    foreignKeyTargetsError: null,
    foreignKeyTargetsLoading: false,
    manager: manager,
    m2mSection: createM2MSection,
    m2mStaged: [],
    m2mForm: null,
  };
}

// The relationships add button, the form's submit, the add column and
// Cancel buttons, the links between the two modes and the table name
function bindTableCreateDialogEditor(state, modal) {
  state.m2mSection.addButton.addEventListener("click", function () {
    showTableCreateM2MForm(state);
  });

  state.form.addEventListener("submit", function (ev) {
    ev.preventDefault();
    saveTableCreateDialog(state);
  });

  state.addColumnButton.addEventListener("click", function () {
    if (state.isSaving) {
      return;
    }
    var row = addTableCreateColumn(state, { type: "text" });
    clearSchemaDialogError(state);
    row.querySelector(".table-create-column-name").focus();
  });

  state.cancelButton.addEventListener("click", function () {
    var phase = tableCreateDataPhase(state);
    if (phase === "import") {
      // Stops once the rows being sent have been saved
      if (state.dataImport && state.dataImport.running) {
        state.dataImport.stopping = true;
        updateTableCreateDialogButtons(state);
      }
      return;
    }
    if (phase === "done") {
      // The table exists now, so show it in the list of tables
      state.modal.close({ restoreFocus: false });
      location.reload();
      return;
    }
    if (phase === "preview" && !state.isSaving && state.batch) {
      if (state.batch.index > 0) {
        backTableCreateBatch(state);
      } else {
        modal.requestClose("cancel");
      }
      return;
    }
    if (phase === "preview" && !state.isSaving) {
      resetTableCreateDataPreview(state);
      updateTableCreateDialogButtons(state);
      if (state.dataFile) {
        state.dataFileRemoveButton.focus();
      } else {
        state.dataTextarea.focus();
      }
      return;
    }
    modal.requestClose("cancel");
  });

  state.batchSkipButton.addEventListener("click", function () {
    skipTableCreateBatchFile(state);
  });

  state.createFromDataLink.addEventListener("click", function (ev) {
    ev.preventDefault();
    showTableCreateDataMode(state);
  });
  // Start fetching the import tools as the link is about to be used. Not
  // on focus: opening the dialog can focus the link.
  state.createFromDataLink.addEventListener("pointerover", function () {
    loadImportTools().catch(function () {});
  });

  state.manualCreateLink.addEventListener("click", function (ev) {
    ev.preventDefault();
    showTableCreateManualMode(state);
  });

  state.tableName.addEventListener("input", function () {
    clearSchemaDialogError(state);
    // Junction table names follow the table name
    renderTableCreateM2M(state);
    if (state.m2mForm) {
      state.m2mForm.populate();
    }
    refreshTableCreateM2MNames(state, M2M_SCHEMA_LOOKUP_DELAY_MS);
  });
}

// The "open a file" button and its file input
function bindTableCreateDataFile(state) {
  state.dataOpenFileButton.addEventListener("click", function () {
    state.dataFileInput.click();
  });

  state.dataFileInput.addEventListener("change", async function (ev) {
    // Several files are each made into a table
    await loadTableCreateDataFiles(state, ev.target.files);
    ev.target.value = "";
  });

  state.dataFileRemoveButton.addEventListener("click", function () {
    removeTableCreateDataFile(state);
  });
}

// Dropping a file anywhere in the data editor: onto the drop zone, the
// textarea or the file that has taken its place. Or pasting one.
function bindTableCreateDataDrop(state) {
  var target = state.dataEditor;
  var dropZone = state.dataDropZone;
  target.addEventListener("dragenter", function (ev) {
    ev.preventDefault();
    dropZone.classList.add("is-drop-target");
  });

  target.addEventListener("dragover", function (ev) {
    ev.preventDefault();
    dropZone.classList.add("is-drop-target");
  });

  target.addEventListener("dragleave", function () {
    dropZone.classList.remove("is-drop-target");
  });

  target.addEventListener("drop", async function (ev) {
    ev.preventDefault();
    dropZone.classList.remove("is-drop-target");
    var files = ev.dataTransfer && ev.dataTransfer.files;
    if (!files || !files.length) {
      return;
    }
    await loadTableCreateDataFiles(state, files);
  });

  target.addEventListener("dragend", function () {
    dropZone.classList.remove("is-drop-target");
  });

  // Pasting a CSV, TSV or JSON file, rather than its text
  target.addEventListener("paste", async function (ev) {
    var files = importableClipboardFiles(ev.clipboardData);
    if (!files.length) {
      return;
    }
    ev.preventDefault();
    await loadTableCreateDataFiles(state, files);
  });
}

function openTableCreateDialog(button, manager) {
  var data = databaseCreateTableData();
  if (!data) {
    return;
  }
  var state = ensureTableCreateDialog(manager);
  if (!state) {
    return;
  }

  var menu = button && button.closest("details");
  if (menu) {
    menu.open = false;
  }
  state.manager = manager;

  state.title.textContent = "Create a table in " + data.databaseName;
  clearSchemaDialogError(state);
  resetTableCreateDialog(state);
  loadTableCreateForeignKeyTargets(state);
  state.modal.show({ returnFocusTo: button });
  state.tableName.focus();
  return state;
}

// Opens the dialog in "Create table from data" mode with file in it, and
// previews its rows. Used when a file is dropped or pasted onto the
// database page, see edit-tools-loader.js. button is the "Create table"
// button, which focus returns to.
async function openTableCreateDialogWithFile(button, manager, file) {
  if (!tableCreateCanInsertRows()) {
    return;
  }
  var state = openTableCreateDialog(button, manager);
  if (!state) {
    return;
  }
  showTableCreateDataMode(state);
  await loadTableCreateDataTextFile(state, file);
  // A large file has been previewed already, and one that could not be
  // read has left nothing to preview
  if (
    tableCreateDataPhase(state) === "edit" &&
    (state.dataFile || state.dataTextarea.value)
  ) {
    await previewTableCreateDataRows(state);
  }
  if (tableCreateDataPhase(state) === "preview") {
    focusTableCreateDataPreview(state);
  }
}

// Opens the dialog with several files in it, to create a table from each:
// see loadTableCreateDataFiles()
async function openTableCreateDialogWithFiles(button, manager, files) {
  if (files.length === 1) {
    await openTableCreateDialogWithFile(button, manager, files[0]);
    return;
  }
  if (!tableCreateCanInsertRows()) {
    return;
  }
  var state = openTableCreateDialog(button, manager);
  if (!state) {
    return;
  }
  showTableCreateDataMode(state);
  await loadTableCreateDataFiles(state, files);
}

function tableAlterData() {
  return tablePageData().alterTable;
}

function tableAlterForeignKeyTargetsUrl() {
  var data = tableAlterData() || {};
  return data.foreignKeyTargetsPath || null;
}

function tableAlterRowSignature(row) {
  var foreignKeySelect = row.querySelector(".table-alter-foreign-key-target");
  var foreignKeyValue = foreignKeySelect
    ? foreignKeySelect.value || foreignKeySelect.dataset.selectedKey || ""
    : "";
  var foreignKeyOption =
    foreignKeySelect && foreignKeySelect.selectedOptions
      ? foreignKeySelect.selectedOptions[0]
      : null;
  return {
    existing: row.dataset.existing === "1",
    originalName: row.dataset.originalName || "",
    name: row.querySelector(".table-alter-column-name").value,
    type: row.querySelector(".table-alter-column-type").value,
    customType:
      (
        row.querySelector(".table-alter-custom-column-type") || {
          value: "",
        }
      ).value || "",
    notNull: row.querySelector(".table-alter-not-null-input").checked,
    defaultValue: row.querySelector(".table-alter-default").value,
    defaultExpr: row.querySelector(".table-alter-default-expr").value,
    pk: row.querySelector(".table-alter-primary-key-input").checked,
    foreignKey: foreignKeyValue,
    foreignKeyTable:
      foreignKeyOption && foreignKeyOption.dataset.fkTable
        ? foreignKeyOption.dataset.fkTable
        : "",
    foreignKeyColumn:
      foreignKeyOption && foreignKeyOption.dataset.fkColumn
        ? foreignKeyOption.dataset.fkColumn
        : "",
  };
}

function tableAlterDialogSignature(state) {
  if (!state || !state.form) {
    return "";
  }
  return JSON.stringify({
    tableName: state.tableNameInput ? state.tableNameInput.value.trim() : "",
    columns: schemaDialogRows(state, "table-alter").map(tableAlterRowSignature),
    deletedColumns: state.deletedColumns.slice(),
    m2mAdded: tableAlterM2MPlan(state).map(function (planned) {
      return planned.request;
    }),
    m2mRemoved: (state.m2mRemoved || []).slice().sort(),
  });
}

function tableAlterDialogHasChanges(state) {
  return (
    !!state &&
    !state.isSaving &&
    tableAlterDialogSignature(state) !== state.initialSignature
  );
}

function updateTableAlterSaveButtonState(state) {
  if (!state || !state.saveButton) {
    return;
  }
  state.saveButton.disabled =
    state.isSaving ||
    (state.mode !== "review" &&
      tableAlterDialogSignature(state) === state.initialSignature &&
      !m2mSchemaInlineFormHasChoice(state)) ||
    tableAlterReviewNeedsConfirmation(state);
}

function setTableAlterDialogSaving(state, isSaving) {
  state.isSaving = isSaving;
  state.modal.busy = isSaving;
  state.cancelButton.disabled = isSaving;
  state.addColumnButton.disabled = isSaving;
  state.backButton.disabled = isSaving;
  state.dropButton.disabled = isSaving;
  state.dropConfirmButton.disabled = isSaving;
  state.dropConfirmButton.textContent =
    isSaving && state.mode === "drop" ? "Dropping..." : "Drop table";
  state.review
    .querySelectorAll(".m2m-schema-confirm-input")
    .forEach(function (checkbox) {
      checkbox.disabled = isSaving || checkbox.dataset.loading === "1";
    });
  state.saveButton.textContent = isSaving
    ? state.mode === "review"
      ? "Applying..."
      : "Preparing..."
    : tableAlterSaveButtonText(state);
  state.fields
    .querySelectorAll("input, select, button")
    .forEach(function (control) {
      control.disabled = isSaving;
    });
  if (!isSaving) {
    state.columnList
      .querySelectorAll(".table-alter-default-expr")
      .forEach(function (select) {
        syncSchemaDialogDefaultControls(
          select.closest(".table-alter-column-row"),
          "table-alter",
        );
      });
    refreshSchemaDialogForeignKeyControls(state, "table-alter");
  }
  updateSchemaDialogDragHandles(state, "table-alter");
  updateTableAlterSaveButtonState(state);
}

function tableAlterSaveButtonText(state) {
  return state && state.mode === "review" ? "Apply changes" : "Review changes";
}

function addTableAlterColumn(state, column) {
  var row = createSchemaColumnRow(
    state,
    column || { type: "text" },
    "table-alter",
  );
  state.columnList.appendChild(row);
  return row;
}

function resetTableAlterDialog(state, data) {
  state.nextColumnIndex = 0;
  state.deletedColumns = [];
  state.originalTableName = data.tableName || "";
  state.tableNameInput.value = state.originalTableName;
  state.tableOptions.open = false;
  state.originalPrimaryKeys = (data.primaryKeys || []).slice();
  state.originalColumnNames = (data.columns || []).map(function (column) {
    return column.name;
  });
  state.columnList.textContent = "";
  (data.columns || []).forEach(function (column) {
    addTableAlterColumn(
      state,
      Object.assign({}, column, {
        existing: true,
      }),
    );
  });
  normalizeSchemaDialogPrimaryKeyRows(state, "table-alter");
  state.initialSignature = tableAlterDialogSignature(state);
  showTableAlterEditor(state);
}

function collectTableAlterRows(state) {
  return schemaDialogRows(state, "table-alter").map(function (row) {
    var signature = tableAlterRowSignature(row);
    signature.originalType = row.dataset.originalType || "";
    signature.originalNotNull = row.dataset.originalNotNull === "1";
    signature.originalHasDefault = row.dataset.originalHasDefault === "1";
    signature.originalDefault = row.dataset.originalDefault || "";
    signature.originalDefaultExpr = row.dataset.originalDefaultExpr || "";
    signature.originalPk = row.dataset.originalPk === "1";
    signature.originalCustomType = row.dataset.originalCustomType || "";
    signature.originalForeignKey = row.dataset.originalForeignKey || "";
    return signature;
  });
}

function validateTableAlterRows(state, rows) {
  var tableName = state.tableNameInput.value.trim();
  if (!tableName) {
    return "Table name is required.";
  }
  if (tableName.indexOf("\n") !== -1) {
    return "Table names cannot contain newlines.";
  }
  if (/^sqlite_/.test(tableName)) {
    return "Table names cannot start with sqlite_.";
  }
  if (!rows.length) {
    return "At least one column is required.";
  }
  var seen = {};
  var supportedTypes = schemaDialogColumnTypes("table-alter");
  for (var i = 0; i < rows.length; i += 1) {
    var row = rows[i];
    var name = row.name.trim();
    if (!name) {
      return "Column name is required.";
    }
    if (name.indexOf("\n") !== -1) {
      return "Column names cannot contain newlines.";
    }
    var columnKey = name.toLowerCase();
    if (seen[columnKey]) {
      return "Duplicate column name: " + name;
    }
    seen[columnKey] = true;
    if (supportedTypes.indexOf(row.type) === -1) {
      return "Unsupported column type: " + row.type;
    }
    if (row.customType) {
      var option = schemaDialogCustomColumnType("table-alter", row.customType);
      if (!option) {
        return "Unknown custom column type: " + row.customType;
      }
      if (!customTypeAppliesToSqliteType(option, row.type)) {
        return (
          "Custom type " +
          row.customType +
          " cannot be used with SQLite type " +
          row.type +
          "."
        );
      }
    }
    if (row.defaultValue && row.defaultExpr) {
      return "Use either a default value or a default expression.";
    }
    if (!row.existing && row.notNull && !row.defaultValue && !row.defaultExpr) {
      return "New NOT NULL columns need a default or default expression.";
    }
  }
  var pkColumns = rows.filter(function (row) {
    return row.pk;
  });
  if (state.originalPrimaryKeys.length && !pkColumns.length) {
    return "At least one primary key column is required.";
  }
  return null;
}

function collectTableAlterColumnTypeAssignments(rows) {
  var assignments = [];
  if (!schemaDialogCustomColumnTypes("table-alter").length) {
    return assignments;
  }
  rows.forEach(function (row) {
    var renamed = row.existing && row.name.trim() !== row.originalName;
    if (row.customType === row.originalCustomType && !renamed) {
      return;
    }
    if (!row.customType && !row.originalCustomType) {
      return;
    }
    assignments.push({
      column: row.name.trim(),
      columnType: row.customType || null,
      sqliteType: row.type,
    });
  });
  return assignments;
}

function tableAlterPkIdentityColumns(rows) {
  return rows
    .filter(function (row) {
      return row.pk;
    })
    .map(function (row) {
      return row.existing ? row.originalName : row.name.trim();
    });
}

function tableAlterPkChanged(state, rows) {
  return (
    JSON.stringify(tableAlterPkIdentityColumns(rows)) !==
    JSON.stringify(state.originalPrimaryKeys)
  );
}

function tableAlterNaturalColumnOrder(state, rows) {
  var existingRowsByOriginalName = {};
  var newRows = [];
  rows.forEach(function (row) {
    if (row.existing) {
      existingRowsByOriginalName[row.originalName] = row;
    } else {
      newRows.push(row);
    }
  });
  var naturalOrder = [];
  state.originalColumnNames.forEach(function (originalName) {
    var row = existingRowsByOriginalName[originalName];
    if (row) {
      naturalOrder.push(row.name.trim());
    }
  });
  newRows.forEach(function (row) {
    naturalOrder.push(row.name.trim());
  });
  return naturalOrder;
}

function tableAlterColumnsReordered(state, rows) {
  var finalOrder = rows.map(function (row) {
    return row.name.trim();
  });
  return (
    JSON.stringify(finalOrder) !==
    JSON.stringify(tableAlterNaturalColumnOrder(state, rows))
  );
}

function tableAlterForeignKeyIdentity(row) {
  return [
    row.name.trim(),
    row.foreignKeyTable || "",
    row.foreignKeyColumn || "",
  ].join("\u001f");
}

function tableAlterOriginalForeignKeyIdentity(row) {
  return [row.originalName || "", row.originalForeignKey].join("\u001f");
}

function tableAlterForeignKeyRows(rows) {
  return rows
    .filter(function (row) {
      return row.foreignKey && row.foreignKeyTable && row.foreignKeyColumn;
    })
    .map(function (row) {
      return {
        column: row.name.trim(),
        fk_table: row.foreignKeyTable,
        fk_column: row.foreignKeyColumn,
      };
    });
}

function tableAlterForeignKeysChanged(rows) {
  var original = rows
    .filter(function (row) {
      return row.existing && row.originalForeignKey;
    })
    .map(tableAlterOriginalForeignKeyIdentity);
  var final = rows
    .filter(function (row) {
      return row.foreignKey && row.foreignKeyTable && row.foreignKeyColumn;
    })
    .map(tableAlterForeignKeyIdentity);
  return JSON.stringify(original) !== JSON.stringify(final);
}

function collectTableAlterPayload(state) {
  var rows = collectTableAlterRows(state);
  var validationError = validateTableAlterRows(state, rows);
  if (validationError) {
    return { error: validationError };
  }

  var operations = [];
  var tableName = state.tableNameInput.value.trim();
  if (tableName !== state.originalTableName) {
    operations.push({
      op: "rename_table",
      args: { to: tableName },
    });
  }
  var columnTypeAssignments = collectTableAlterColumnTypeAssignments(rows);
  rows.forEach(function (row) {
    tableAlterColumnOperations(row).forEach(function (operation) {
      operations.push(operation);
    });
  });

  state.deletedColumns.forEach(function (name) {
    operations.push({ op: "drop_column", args: { name: name } });
  });

  tableAlterTableOperations(state, rows).forEach(function (operation) {
    operations.push(operation);
  });

  var m2m = collectTableAlterM2MOperations(state, rows);
  if (m2m.error) {
    return { error: m2m.error };
  }
  operations = operations.concat(m2m.operations);

  if (!operations.length && !columnTypeAssignments.length) {
    return { error: "No changes to apply." };
  }
  return {
    payload: operations.length ? { operations: operations } : null,
    columnTypeAssignments: columnTypeAssignments,
    m2m: m2m,
  };
}

// The add_column operation for a new column row, or the rename_column and
// alter_column operations for an existing one that changed
function tableAlterColumnOperations(row) {
  var operations = [];
  var name = row.name.trim();
  if (!row.existing) {
    var addArgs = {
      name: name,
      type: row.type,
      not_null: row.notNull,
    };
    if (row.defaultExpr) {
      addArgs.default_expr = row.defaultExpr;
    } else if (row.defaultValue || row.notNull) {
      addArgs.default = row.defaultValue;
    }
    operations.push({ op: "add_column", args: addArgs });
    return operations;
  }

  var originalName = row.originalName;
  if (name !== originalName) {
    operations.push({
      op: "rename_column",
      args: { name: originalName, to: name },
    });
  }

  var alterArgs = { name: originalName };
  if (row.type !== row.originalType) {
    alterArgs.type = row.type;
  }
  if (row.notNull !== row.originalNotNull) {
    alterArgs.not_null = row.notNull;
  }
  if (row.defaultExpr !== row.originalDefaultExpr) {
    if (row.defaultExpr) {
      alterArgs.default_expr = row.defaultExpr;
    } else {
      alterArgs.default = row.defaultValue === "" ? null : row.defaultValue;
    }
  } else if (row.originalHasDefault) {
    if (row.defaultValue !== row.originalDefault) {
      alterArgs.default = row.defaultValue === "" ? null : row.defaultValue;
    }
  } else if (row.defaultValue) {
    alterArgs.default = row.defaultValue;
  }
  if (Object.keys(alterArgs).length > 1) {
    operations.push({ op: "alter_column", args: alterArgs });
  }
  return operations;
}

// The set_primary_key, reorder_columns and set_foreign_keys operations,
// for those that changed
function tableAlterTableOperations(state, rows) {
  var operations = [];
  var pkColumns = rows
    .filter(function (row) {
      return row.pk;
    })
    .map(function (row) {
      return row.name.trim();
    });
  if (tableAlterPkChanged(state, rows)) {
    operations.push({ op: "set_primary_key", args: { columns: pkColumns } });
  }

  if (tableAlterColumnsReordered(state, rows)) {
    operations.push({
      op: "reorder_columns",
      args: {
        columns: rows.map(function (row) {
          return row.name.trim();
        }),
      },
    });
  }

  if (tableAlterForeignKeysChanged(rows)) {
    operations.push({
      op: "set_foreign_keys",
      args: {
        foreign_keys: tableAlterForeignKeyRows(rows),
      },
    });
  }
  return operations;
}

function tableAlterQuotedName(name) {
  return '"' + name + '"';
}

function tableAlterReadableDefaultExpression(value) {
  return defaultExpressionLabelForValue(
    schemaDialogDefaultExpressions("table-alter"),
    value,
  );
}

function tableAlterReadableValue(value) {
  if (value === null) {
    return "NULL";
  }
  return '"' + String(value) + '"';
}

function tableAlterOperationSummary(operation) {
  var args = operation.args || {};
  if (operation.op === "rename_table") {
    return {
      text: "Rename table to " + tableAlterQuotedName(args.to) + ".",
      damaging: false,
    };
  }
  if (operation.op === "add_column") {
    return tableAlterAddColumnSummary(args);
  }
  if (operation.op === "rename_column") {
    return {
      text:
        "Rename column " +
        tableAlterQuotedName(args.name) +
        " to " +
        tableAlterQuotedName(args.to) +
        ".",
      damaging: false,
    };
  }
  if (operation.op === "alter_column") {
    return tableAlterAlterColumnSummary(args);
  }
  if (operation.op === "drop_column") {
    return {
      text: "Drop column " + tableAlterQuotedName(args.name) + ".",
      damaging: true,
    };
  }
  if (operation.op === "set_primary_key") {
    return {
      text:
        "Set primary key to " +
        (args.columns || []).map(tableAlterQuotedName).join(", ") +
        ".",
      damaging: false,
    };
  }
  if (operation.op === "reorder_columns") {
    return {
      text:
        "Set column order to " +
        (args.columns || []).map(tableAlterQuotedName).join(", ") +
        ".",
      damaging: false,
    };
  }
  if (operation.op === "set_foreign_keys") {
    return tableAlterSetForeignKeysSummary(args);
  }
  return {
    text: "Run " + operation.op + ".",
    damaging: false,
  };
}

// tableAlterOperationSummary() for an add_column operation's args
function tableAlterAddColumnSummary(args) {
  var addDetails = ["as " + args.type];
  if (args.not_null) {
    addDetails.push("with values required");
  }
  if (args.default_expr) {
    addDetails.push(
      "defaulting to " + tableAlterReadableDefaultExpression(args.default_expr),
    );
  } else if (Object.prototype.hasOwnProperty.call(args, "default")) {
    addDetails.push(
      "with default value " + tableAlterReadableValue(args.default),
    );
  }
  return {
    text:
      "Add column " +
      tableAlterQuotedName(args.name) +
      " " +
      addDetails.join(", ") +
      ".",
    damaging: false,
  };
}

// tableAlterOperationSummary() for an alter_column operation's args
function tableAlterAlterColumnSummary(args) {
  var changes = [];
  if (args.type) {
    changes.push("set type to " + args.type);
  }
  if (Object.prototype.hasOwnProperty.call(args, "not_null")) {
    changes.push(
      args.not_null ? "not null (require values)" : "allow unset values",
    );
  }
  if (args.default_expr) {
    changes.push(
      "default to " + tableAlterReadableDefaultExpression(args.default_expr),
    );
  } else if (Object.prototype.hasOwnProperty.call(args, "default")) {
    changes.push(
      args.default === null
        ? "remove the default value"
        : "set default value to " + tableAlterReadableValue(args.default),
    );
  }
  return {
    text:
      "Change column " +
      tableAlterQuotedName(args.name) +
      ": " +
      changes.join(", ") +
      ".",
    damaging: false,
  };
}

// tableAlterOperationSummary() for a set_foreign_keys operation's args
function tableAlterSetForeignKeysSummary(args) {
  var foreignKeys = args.foreign_keys || [];
  return {
    text: foreignKeys.length
      ? "Set foreign keys to " +
        foreignKeys
          .map(function (foreignKey) {
            return (
              tableAlterQuotedName(foreignKey.column) +
              " -> " +
              foreignKey.fk_table +
              "." +
              foreignKey.fk_column
            );
          })
          .join(", ") +
        "."
      : "Remove all foreign keys.",
    damaging: false,
  };
}

function tableAlterColumnTypeAssignmentSummary(assignment) {
  return {
    text: assignment.columnType
      ? "Set custom type for column " +
        tableAlterQuotedName(assignment.column) +
        " to " +
        assignment.columnType +
        "."
      : "Remove custom type from column " +
        tableAlterQuotedName(assignment.column) +
        ".",
    damaging: false,
  };
}

function tableAlterReviewItems(result) {
  var items = [];
  var operations = result.payload ? result.payload.operations || [] : [];
  operations.forEach(function (operation) {
    if (operation.op === "add_m2m" || operation.op === "drop_m2m") {
      // Listed by tableAlterM2MReviewItems()
      return;
    }
    items.push(tableAlterOperationSummary(operation));
  });
  (result.columnTypeAssignments || []).forEach(function (assignment) {
    items.push(tableAlterColumnTypeAssignmentSummary(assignment));
  });
  return items;
}

function tableAlterReviewHasDamagingItems(items) {
  return items.some(function (item) {
    return item.damaging;
  });
}

function appendTableAlterReviewText(element, text) {
  text.split(/("[^"]+")/g).forEach(function (part) {
    if (!part) {
      return;
    }
    if (part.charAt(0) === '"' && part.charAt(part.length - 1) === '"') {
      var name = _E("code", {
        class: "table-alter-review-name",
        text: part.slice(1, -1),
      });
      element.appendChild(name);
    } else {
      element.appendChild(document.createTextNode(part));
    }
  });
}

function tableAlterSetColumnTypeUrl(tableUrl) {
  if (tableUrl) {
    return tableUrl.replace(/\/$/, "") + "/-/set-column-type";
  }
  var data = tableAlterData();
  if (!data || !data.path) {
    return null;
  }
  var url = new URL(data.path, location.href);
  url.pathname = url.pathname.replace(/\/-\/alter\/?$/, "/-/set-column-type");
  return url.toString();
}

function tableAlterPageUrl(result) {
  var url = new URL(location.href);
  // Show all columns, including any that were just added.
  url.searchParams.delete("_col");
  url.searchParams.delete("_nocol");

  // SQLite column names are case-insensitive for ASCII letters.
  function columnKey(name) {
    return name.replace(/[A-Z]/g, (c) => c.toLowerCase());
  }
  var changes = new Map();
  var operations = result.payload ? result.payload.operations : [];
  operations.forEach(function ({ op, args }) {
    if (op === "rename_column" || op === "drop_column") {
      changes.set(
        columnKey(args.name),
        op === "rename_column" ? args.to : null,
      );
    }
  });
  if (!changes.size) {
    return url;
  }

  // Keep repeated parameters in order and apply each rename only once.
  var params = new URLSearchParams();
  url.searchParams.forEach(function (value, key) {
    var facet = [
      "_facet",
      "_facet_column",
      "_facet_date",
      "_facet_array",
    ].includes(key);
    if (facet || ["_sort", "_sort_desc", "_label"].includes(key)) {
      // A facet can also be a JSON object containing the column name.
      var config = null;
      if (facet && value.startsWith("{")) {
        try {
          config = JSON.parse(value);
        } catch {
          // Leave unrecognized values alone.
        }
      }
      var field = config && (config.column ? "column" : "simple");
      var column = config ? config[field] : value;
      var renamed =
        typeof column === "string" ? changes.get(columnKey(column)) : undefined;
      if (renamed === null) {
        return;
      }
      if (renamed !== undefined) {
        if (config) {
          config[field] = renamed;
          value = JSON.stringify(config);
        } else {
          value = renamed;
        }
      }
    } else if (!key.startsWith("_") || key.includes("__")) {
      // A selected facet value is a filter, e.g. city=1 or tags__arraycontains=a.
      var lookup = key.lastIndexOf("__");
      var name = lookup === -1 ? key : key.slice(0, lookup);
      var to = changes.get(columnKey(name));
      if (to === null) {
        return;
      }
      if (to !== undefined) {
        var suffix = lookup === -1 ? "" : key.slice(lookup);
        if (!suffix && (to.startsWith("_") || to.includes("__"))) {
          suffix = "__exact";
        }
        key = to + suffix;
      }
    }
    params.append(key, value);
  });
  url.search = params.toString();
  return url;
}

function tableAlterResultRenamesTable(result) {
  return !!(
    result &&
    result.payload &&
    (result.payload.operations || []).some(function (operation) {
      return operation.op === "rename_table";
    })
  );
}

function showTableAlterEditor(state) {
  state.mode = "edit";
  state.reviewResult = null;
  state.dialog.classList.remove("table-alter-reviewing");
  state.fields.hidden = false;
  state.review.hidden = true;
  state.review.textContent = "";
  state.backButton.hidden = true;
  var data = tableAlterData();
  state.dropButton.hidden = !(data && data.dropPath);
  state.dropConfirmButton.hidden = true;
  state.saveButton.hidden = false;
  state.saveButton.textContent = tableAlterSaveButtonText(state);
  updateSchemaDialogDragHandles(state, "table-alter");
  updateTableAlterSaveButtonState(state);
}

// Dropping is confirmed in the dialog itself, because embedded browsers can
// silently dismiss native prompts
function showTableAlterDropConfirmation(state) {
  var data = tableAlterData();
  if (state.isSaving || !data || !data.dropPath) {
    return;
  }
  clearSchemaDialogError(state);
  state.mode = "drop";
  state.reviewResult = null;
  state.fields.hidden = true;
  state.review.hidden = false;
  state.review.textContent = "";
  state.backButton.hidden = false;
  state.dropButton.hidden = true;
  state.saveButton.hidden = true;
  state.dropConfirmButton.hidden = false;

  var heading = _E("h3", {
    class: "table-alter-review-title",
    tabIndex: -1,
    text: "Drop table",
  });
  state.review.appendChild(heading);

  var warning = _E("p", {
    class: "table-alter-review-warning",
    attrs: { role: "alert" },
    text:
      'Permanently delete the table "' +
      data.tableName +
      '"? This will delete all of its data and cannot be undone.',
  });
  state.review.appendChild(warning);
  heading.focus();
}

function showTableAlterReview(state, result) {
  var items = tableAlterReviewItems(result);
  state.mode = "review";
  state.reviewResult = result;
  state.dialog.classList.add("table-alter-reviewing");
  state.fields.hidden = true;
  state.review.hidden = false;
  state.review.textContent = "";
  state.backButton.hidden = false;
  state.dropButton.hidden = true;
  state.saveButton.textContent = tableAlterSaveButtonText(state);
  updateTableAlterSaveButtonState(state);

  var heading = _E("h3", {
    class: "table-alter-review-title",
    tabIndex: -1,
    text: "Review changes",
  });
  state.review.appendChild(heading);

  var m2m = result.m2m || { additions: [], removals: [] };
  var hasM2M = m2m.additions.length + m2m.removals.length > 0;
  var intro = _E("p", {
    class: "table-alter-review-intro",
    text: hasM2M
      ? "These changes will be applied together. If one of them fails, none of them are."
      : "These changes will be applied to the table.",
  });
  state.review.appendChild(intro);

  var warnings = [];
  if (tableAlterReviewHasDamagingItems(items)) {
    warnings.push("Warning: data in dropped columns will be permanently lost.");
  }
  if (m2m.removals.length) {
    warnings.push(
      (warnings.length ? "" : "Warning: ") +
        "Removing a relationship drops its junction table and deletes its rows, which cannot be undone. Tick the box under each one to confirm it.",
    );
  }
  if (warnings.length) {
    var warning = _E("p", {
      class: "table-alter-review-warning",
      attrs: { role: "alert" },
      text: warnings.join(" "),
    });
    state.review.appendChild(warning);
  }

  var list = _E("ol", { class: "table-alter-review-list" });
  items.forEach(function (item) {
    var listItem = _E("li");
    appendTableAlterReviewText(listItem, item.text);
    if (item.damaging) {
      listItem.className = "table-alter-review-damaging";
    }
    list.appendChild(listItem);
  });
  if (hasM2M) {
    tableAlterM2MReviewItems(state, m2m).forEach(function (item) {
      list.appendChild(item.element);
    });
  }
  state.review.appendChild(list);
  updateTableAlterSaveButtonState(state);
  heading.focus();
}

async function applyTableAlterChanges(state, result) {
  if (state.isSaving) {
    return;
  }
  if (!result) {
    showSchemaDialogError(state, "Could not find the reviewed changes.");
    return;
  }
  var data = tableAlterData();
  if (!data || !data.path) {
    showSchemaDialogError(state, "Could not find the alter table URL.");
    return;
  }
  clearSchemaDialogError(state);
  if (result.error) {
    showSchemaDialogError(state, result.error);
    return;
  }
  setTableAlterDialogSaving(state, true);
  try {
    var responseData = null;
    if (result.payload) {
      var response = await fetch(data.path, {
        method: "POST",
        headers: {
          "Content-Type": "application/json",
          Accept: "application/json",
        },
        body: JSON.stringify(result.payload),
      });
      try {
        responseData = await response.json();
      } catch (_error) {
        responseData = null;
      }
      if (!response.ok || (responseData && responseData.ok === false)) {
        throw rowMutationRequestError(response, responseData);
      }
    }
    var tableUrl = responseData && responseData.table_url;
    await assignSchemaDialogColumnTypes(
      result.columnTypeAssignments || [],
      function () {
        return tableAlterSetColumnTypeUrl(tableUrl);
      },
      "Saved schema changes, but",
    );
    state.modal.close({ restoreFocus: false });
    if (tableAlterResultRenamesTable(result) && tableUrl) {
      window.location.href = tableUrl;
    } else {
      var url = tableAlterPageUrl(result);
      if (url.href !== location.href) {
        // Table pages can be cached for a few seconds (default_cache_ttl),
        // and a cached copy of that page would list the old columns
        try {
          await fetch(url.href, {
            cache: "reload",
            credentials: "same-origin",
          });
        } catch (err) {
          // Go there anyway
        }
        location.replace(url.href);
        return;
      }
      location.reload();
    }
  } catch (error) {
    setTableAlterDialogSaving(state, false);
    showSchemaDialogError(state, error.message || "Could not alter table");
  }
}

function tableAlterDatabaseUrl() {
  var data = tableAlterData();
  if (!data || !data.path) {
    return null;
  }
  var url = new URL(data.path, location.href);
  url.pathname = url.pathname.replace(/\/[^/]+\/-\/alter\/?$/, "");
  url.search = "";
  url.hash = "";
  return url.toString();
}

async function dropTableFromAlterDialog(state) {
  if (state.isSaving) {
    return;
  }
  var data = tableAlterData();
  if (!data || !data.dropPath || state.mode !== "drop") {
    return;
  }
  clearSchemaDialogError(state);
  setTableAlterDialogSaving(state, true);
  try {
    var response = await fetch(data.dropPath, {
      method: "POST",
      headers: {
        "Content-Type": "application/json",
        Accept: "application/json",
      },
      body: JSON.stringify({ confirm: true }),
    });
    var responseData = null;
    try {
      responseData = await response.json();
    } catch (_error) {
      responseData = null;
    }
    if (!response.ok || (responseData && responseData.ok === false)) {
      throw rowMutationRequestError(response, responseData);
    }
    state.modal.close({ restoreFocus: false });
    window.location.href = tableAlterDatabaseUrl() || "/";
  } catch (error) {
    setTableAlterDialogSaving(state, false);
    showSchemaDialogError(state, error.message || "Could not drop table");
  }
}

async function saveTableAlterDialog(state) {
  if (state.isSaving || state.mode === "drop") {
    return;
  }
  if (state.mode === "review") {
    if (!state.reviewResult) {
      showSchemaDialogError(state, "Could not find the reviewed changes.");
      return;
    }
    await applyTableAlterChanges(state, state.reviewResult);
    return;
  }
  clearSchemaDialogError(state);
  if (m2mSchemaInlineFormHasChoice(state)) {
    // A relationship that was chosen but not added yet
    if (!stageM2MSchemaInlineForm(state)) {
      return;
    }
  }
  var result = collectTableAlterPayload(state);
  if (result.error) {
    showSchemaDialogError(state, result.error);
    return;
  }
  showTableAlterReview(state, result);
}

function ensureTableAlterDialog(manager) {
  if (tableAlterDialogState) {
    return tableAlterDialogState;
  }
  if (!window.HTMLDialogElement) {
    return null;
  }

  var modal = DatasetteModal.create();
  var dialog = modal.dialog;
  var alterM2MSection = buildTableAlterDialog(modal);
  tableAlterDialogState = tableAlterDialogInitialState(
    modal,
    manager,
    alterM2MSection,
  );
  bindTableAlterDialogEditor(tableAlterDialogState);
  bindSchemaDialogColumnReorder(tableAlterDialogState, "table-alter");
  bindTableAlterDialogFooter(tableAlterDialogState, modal);

  modal.beforeClose = function (source) {
    return (
      source === "cancel" ||
      confirmDiscardSchemaDialogChanges(
        tableAlterDialogHasChanges(tableAlterDialogState),
        "Discard table changes?",
      )
    );
  };

  dialog.addEventListener("close", function () {
    var state = tableAlterDialogState;
    clearSchemaDialogError(state);
    setTableAlterDialogSaving(state, false);
  });

  return tableAlterDialogState;
}

// Fills in the alter table dialog and adds it to the page, returning its
// relationships section
function buildTableAlterDialog(modal) {
  var dialog = modal.dialog;
  dialog.id = TABLE_ALTER_DIALOG_ID;
  dialog.className = "table-alter-dialog";
  dialog.setAttribute("aria-labelledby", "table-alter-title");
  dialog.innerHTML = `
    <div class="modal-header">
      <span class="modal-title" id="table-alter-title">Alter table</span>
    </div>
    <form class="table-alter-form" method="post" novalidate>
      <p class="table-alter-error" id="table-alter-error" role="alert" tabindex="-1" hidden></p>
      <div class="modal-body table-alter-fields">
        <div class="table-alter-columns">
          <div class="table-alter-column-headings" aria-hidden="true">
            <span></span>
            <span>Column</span>
            <span>Type</span>
          </div>
          <div class="table-alter-column-list"></div>
          <button type="button" class="table-alter-add-column"><svg aria-hidden="true" xmlns="http://www.w3.org/2000/svg" width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M5 12h14"></path><path d="M12 5v14"></path></svg><span>Add column</span></button>
        </div>
        <details class="table-alter-table-options">
          <summary>Rename table</summary>
          <div class="table-alter-table-name-field">
            <label class="table-alter-detail-label" for="table-alter-table-name">New table name</label>
            <input id="table-alter-table-name" class="table-alter-input table-alter-table-name" type="text" autocomplete="off" placeholder="table name" required>
          </div>
        </details>
      </div>
      <div class="modal-body table-alter-review" hidden></div>
      <div class="modal-footer">
        <button type="button" class="modal-btn modal-btn-danger table-alter-drop" hidden>Drop table</button>
        <button type="button" class="modal-btn modal-btn-ghost table-alter-back" hidden>Back</button>
        <button type="button" class="modal-btn modal-btn-ghost table-alter-cancel">Cancel</button>
        <button type="button" class="modal-btn modal-btn-danger table-alter-drop-confirm" hidden>Drop table</button>
        <button type="submit" class="modal-btn modal-btn-primary table-alter-save">Review changes</button>
      </div>
    </form>
  `;
  var alterM2MSection = createM2MSchemaSection(
    "table-alter-m2m-section",
    "Many-to-many relationships link each row of this table to any number of rows in another table, through a junction table.",
  );
  alterM2MSection.element.classList.add("table-alter-m2m");
  dialog
    .querySelector(".table-alter-fields")
    .insertBefore(
      alterM2MSection.element,
      dialog.querySelector(".table-alter-table-options"),
    );
  document.body.appendChild(modal);
  return alterM2MSection;
}

// The alter table dialog's state: its elements, and what it is editing
function tableAlterDialogInitialState(modal, manager, alterM2MSection) {
  var dialog = modal.dialog;
  return {
    modal: modal,
    dialog: dialog,
    form: dialog.querySelector(".table-alter-form"),
    title: dialog.querySelector(".modal-title"),
    error: dialog.querySelector(".table-alter-error"),
    fields: dialog.querySelector(".table-alter-fields"),
    tableOptions: dialog.querySelector(".table-alter-table-options"),
    tableNameInput: dialog.querySelector(".table-alter-table-name"),
    review: dialog.querySelector(".table-alter-review"),
    columnList: dialog.querySelector(".table-alter-column-list"),
    addColumnButton: dialog.querySelector(".table-alter-add-column"),
    backButton: dialog.querySelector(".table-alter-back"),
    dropButton: dialog.querySelector(".table-alter-drop"),
    dropConfirmButton: dialog.querySelector(".table-alter-drop-confirm"),
    cancelButton: dialog.querySelector(".table-alter-cancel"),
    saveButton: dialog.querySelector(".table-alter-save"),
    isSaving: false,
    initialSignature: "",
    originalTableName: "",
    nextColumnIndex: 0,
    deletedColumns: [],
    originalColumnNames: [],
    originalPrimaryKeys: [],
    foreignKeyTargets: [],
    foreignKeyTargetsError: null,
    foreignKeyTargetsLoading: false,
    mode: "edit",
    reviewResult: null,
    manager: manager,
    m2mSection: alterM2MSection,
    m2mData: null,
    m2mStaged: [],
    m2mRemoved: [],
    m2mRemovePreviews: {},
    m2mForm: null,
  };
}

// The relationships add button, the form's submit, the table name and the
// add column button
function bindTableAlterDialogEditor(state) {
  state.m2mSection.addButton.addEventListener("click", function () {
    var state = tableAlterDialogState;
    if (!state.m2mData || state.m2mCannotAdd) {
      return;
    }
    showM2MSchemaInlineForm(state, ensureTableAlterM2MForm(state));
  });

  state.form.addEventListener("submit", function (ev) {
    ev.preventDefault();
    saveTableAlterDialog(state);
  });

  state.tableNameInput.addEventListener("input", function () {
    clearSchemaDialogError(state);
    // Junction table names for new relationships follow the table name
    renderTableAlterM2M(state);
    if (state.m2mForm) {
      state.m2mForm.populate();
    }
    refreshTableAlterM2MNames(state, M2M_SCHEMA_LOOKUP_DELAY_MS);
    updateTableAlterSaveButtonState(state);
  });

  state.addColumnButton.addEventListener("click", function () {
    if (state.isSaving) {
      return;
    }
    var row = addTableAlterColumn(state, {
      type: "text",
      existing: false,
      expanded: true,
    });
    clearSchemaDialogError(state);
    updateSchemaDialogDragHandles(state, "table-alter");
    updateTableAlterSaveButtonState(state);
    row.querySelector(".table-alter-column-name").focus();
  });
}

// The Cancel, Drop table, confirm Drop table and Back buttons
function bindTableAlterDialogFooter(state, modal) {
  state.cancelButton.addEventListener("click", function () {
    modal.requestClose("cancel");
  });

  state.dropButton.addEventListener("click", function () {
    showTableAlterDropConfirmation(state);
  });

  state.dropConfirmButton.addEventListener("click", function () {
    dropTableFromAlterDialog(state);
  });

  state.backButton.addEventListener("click", function () {
    if (state.isSaving) {
      return;
    }
    clearSchemaDialogError(state);
    showTableAlterEditor(state);
    var firstName = state.columnList.querySelector(".table-alter-column-name");
    if (firstName) {
      firstName.focus();
    }
  });
}

function openTableAlterDialog(button, manager) {
  var data = tableAlterData();
  if (!data) {
    return;
  }
  var state = ensureTableAlterDialog(manager);
  if (!state) {
    return;
  }

  var menu = button.closest("details");
  if (menu) {
    menu.open = false;
  }
  state.manager = manager;

  state.title.textContent = "Alter table " + data.tableName;
  clearSchemaDialogError(state);
  // Nothing is staged until the dialog is opened again
  resetTableAlterM2M(state);
  resetTableAlterDialog(state, data);
  loadSchemaDialogForeignKeyTargets(
    state,
    "table-alter",
    tableAlterForeignKeyTargetsUrl(),
    { filterByType: false },
  );
  loadTableAlterM2M(state);
  state.modal.show({ returnFocusTo: button });
  var firstName = state.columnList.querySelector(".table-alter-column-name");
  if (firstName) {
    firstName.focus();
  }
}

// ---------------------------------------------------------------------------
// Many-to-many relationships in the create table and alter table dialogs
//
// Both dialogs have a "Relationships" section, with the same list entries
// and the same inline form for adding one. Nothing is created or dropped
// until the dialog itself is applied. The create table dialog sends its
// relationships with the new table, as the create table API's m2m list.
// The alter table dialog lists the table's junction tables (from
// GET /db/table/-/m2m), marks the ones that will be added or removed, lists
// them in the review step with the column changes, and sends them as
// add_m2m and drop_m2m operations in the same alter table request.
// ---------------------------------------------------------------------------

var M2M_SCHEMA_NEW_TABLE = "__m2m_new_table__";

var M2M_SCHEMA_THIS_TABLE = "__m2m_this_table__";

var M2M_SCHEMA_PLUS_ICON =
  '<svg aria-hidden="true" xmlns="http://www.w3.org/2000/svg" width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M5 12h14"></path><path d="M12 5v14"></path></svg>';

// How many rounds of lookups a suggested junction table name gets: each
// round looks up the names suggested so far, and suggests _2, _3 and so on
// for the ones that are taken
var M2M_SCHEMA_LOOKUP_ROUNDS = 5;

// How long to wait after typing in a table name before looking up the
// junction table names that follow it
var M2M_SCHEMA_LOOKUP_DELAY_MS = 300;

// Whether names are taken in the database at databaseUrl, looked up one at
// a time with GET /db/name/-/schema.json and remembered: 200 means there
// is a table or view the actor can see with that name, 404 that there is
// none. Any other response, such as 403 for a table the actor cannot see,
// or a failed request, means it is not known, and the server decides when
// the changes are applied. Indexes and triggers are not looked up either.
function createM2MSchemaNameLookup(databaseUrl) {
  var results = {};
  var pending = {};
  var base = databaseUrl ? databaseUrl.replace(/\/+$/, "") : null;
  async function fetchResult(name) {
    if (!base) {
      return "unknown";
    }
    try {
      var response = await fetch(
        base + "/" + tildeEncode(name) + "/-/schema.json",
        { headers: { Accept: "application/json" } },
      );
      if (response.status === 200) {
        return "taken";
      }
      if (response.status === 404) {
        return "free";
      }
    } catch (_error) {
      // Not known
    }
    return "unknown";
  }
  return {
    // True if the name has been looked up
    known: function (name) {
      return Object.prototype.hasOwnProperty.call(results, name.toLowerCase());
    },
    // The lower-cased names found to be taken, {name: true}
    takenNames: function () {
      var taken = {};
      Object.keys(results).forEach(function (key) {
        if (results[key] === "taken") {
          taken[key] = true;
        }
      });
      return taken;
    },
    check: function (name) {
      var key = name.toLowerCase();
      if (!pending[key]) {
        pending[key] = fetchResult(name).then(function (result) {
          results[key] = result;
          delete pending[key];
          return result;
        });
      }
      return pending[key];
    },
  };
}

// The names taken in a dialog's database that it knows of
function m2mSchemaLookupTakenNames(state) {
  return state.m2mLookup ? state.m2mLookup.takenNames() : {};
}

// The names a dialog looks up: the junction table names it would use that
// follow other names - the form's suggestion, unless a name was typed, and
// those of the staged relationships that were not typed by hand - and the
// name typed for a new table, which the form refuses if it is taken
function m2mSchemaSuggestedNames(state, plan) {
  var names = [];
  var form = state.m2mForm;
  if (
    form &&
    !state.m2mSection.inline.hidden &&
    form.isNewTable() &&
    form.newTable.value.trim()
  ) {
    names.push(form.newTable.value.trim());
  }
  if (
    form &&
    !state.m2mSection.inline.hidden &&
    !form.nameEdited &&
    form.junction.value
  ) {
    names.push(form.junction.value);
  }
  plan.forEach(function (planned) {
    if (!planned.item.nameEdited) {
      names.push(planned.junction);
    }
  });
  return names;
}

// Looks up the junction table names the dialog suggests, after delayMs, and
// shows them again with _2, _3 and so on for the ones that are taken. A
// later call replaces an earlier one that has not finished, so the names
// follow the latest choices, and nothing is looked up while the dialog is
// saving. options: plan() for the staged relationships' plan, and render()
// to list them again.
function refreshM2MSchemaNames(state, delayMs, options) {
  var token = (state.m2mNamesToken || 0) + 1;
  state.m2mNamesToken = token;
  clearTimeout(state.m2mNamesTimer);
  if (!state.m2mLookup) {
    return;
  }
  state.m2mNamesTimer = setTimeout(function () {
    resolveM2MSchemaNames(state, token, options);
  }, delayMs || 0);
}

async function resolveM2MSchemaNames(state, token, options) {
  var lookup = state.m2mLookup;
  function current() {
    return (
      token === state.m2mNamesToken &&
      lookup === state.m2mLookup &&
      !state.isSaving
    );
  }
  for (var round = 0; round < M2M_SCHEMA_LOOKUP_ROUNDS; round += 1) {
    if (!current()) {
      return;
    }
    var before = options.plan();
    var names = m2mSchemaSuggestedNames(state, before).filter(function (name) {
      return !lookup.known(name);
    });
    if (!names.length) {
      return;
    }
    await Promise.all(names.map(lookup.check));
    if (!current()) {
      return;
    }
    var form = state.m2mForm;
    if (form && !form.nameEdited) {
      form.junction.value = form.suggestedName();
    }
    var after = options.plan();
    var junctions = function (plan) {
      return plan
        .map(function (planned) {
          return planned.junction;
        })
        .join("\n");
    };
    if (junctions(before) !== junctions(after)) {
      options.render();
    }
  }
}

function m2mSchemaSameName(a, b) {
  return (
    typeof a === "string" &&
    typeof b === "string" &&
    a.toLowerCase() === b.toLowerCase()
  );
}

// The two table names joined by _ in alphabetical order, as sqlite-utils
// names junction tables, with _2, _3 and so on added if that is taken. The
// API does the same when it is not given a name.
function m2mSchemaSuggestName(table, other, namesSet) {
  var base = [table, other].sort().join("_");
  var name = base;
  var suffix = 2;
  while (namesSet[name.toLowerCase()]) {
    name = base + "_" + suffix;
    suffix += 1;
  }
  return name;
}

function m2mSchemaColumnNames(table, other) {
  if (m2mSchemaSameName(table, other)) {
    return [table + "_id", "related_" + table + "_id"];
  }
  return [table + "_id", other + "_id"];
}

function m2mSchemaLinksText(junction) {
  if (junction.links_timed_out || junction.links === null) {
    return "links could not be counted";
  }
  if (junction.links_capped) {
    return m2mNumberText(junction.links) + "+ links";
  }
  return (
    m2mNumberText(junction.links) + (junction.links === 1 ? " link" : " links")
  );
}

function m2mSchemaCode(text) {
  var code = _E("code", { class: "m2m-schema-code", text: text });
  return code;
}

function m2mSchemaPill(text) {
  var pill = _E("span", { class: "m2m-schema-pill", text: text, title: text });
  return pill;
}

function m2mSchemaAppendText(element, parts) {
  parts.forEach(function (part) {
    if (typeof part === "string") {
      element.appendChild(document.createTextNode(part));
    } else {
      element.appendChild(part);
    }
  });
}

// The form for one relationship, shared by both dialogs. options:
// - idPrefix: for element ids
// - tableName(): the table the relationship is for, by its new name if it
//   is being renamed
// - thisTableName(): the name the table is found under when its tables
//   are searched, if that is different, or null
// - selfOption(): label for the choice of linking the table to itself
// - searchPath(): the /-/jump.json URL that searches the database's
//   tables, with ?type=table&database=
// - takenNames(): lower-cased names known to be used, {name: true}
// - onSuggest(delayMs): called when the suggested junction table name may
//   have changed, so it can be looked up
//
// The table to link to is one of three choices: a table in the database,
// found with a search box, the table itself, or a new table.
function createM2MSchemaForm(options) {
  var root = buildM2MSchemaFormElement(options.idPrefix);
  var form = {
    element: root,
    kinds: root.querySelectorAll(".m2m-schema-kind"),
    search: root.querySelector(".m2m-schema-search"),
    other: root.querySelector(".m2m-schema-other"),
    otherError: root.querySelector(".m2m-schema-other-error"),
    selfLabel: root.querySelector(".m2m-schema-self-label"),
    newPanel: root.querySelector(".m2m-schema-new"),
    newTable: root.querySelector(".m2m-schema-new-table"),
    labelColumn: root.querySelector(".m2m-schema-label-column"),
    newHint: root.querySelector(".m2m-schema-new-hint"),
    junction: root.querySelector(".m2m-schema-junction"),
    junctionHint: root.querySelector(".m2m-schema-junction-hint"),
    error: root.querySelector(".m2m-schema-field-error"),
    // The table chosen from the search box's suggestions
    chosenTable: "",
    nameEdited: false,
    options: options,
  };
  addM2MSchemaFormNaming(form);
  addM2MSchemaFormActions(form);
  bindM2MSchemaForm(form);
  form.populate();
  return form;
}

// form.kind(), otherValue(), otherTableName(), isNewTable(), taken() and
// suggestedName(), for createM2MSchemaForm()
function addM2MSchemaFormNaming(form) {
  var options = form.options;
  // "existing", "self", "new" or "" for none chosen yet
  form.kind = function () {
    var checked = Array.prototype.find.call(form.kinds, function (radio) {
      return radio.checked;
    });
    return checked ? checked.value : "";
  };

  form.setKind = function (kind) {
    form.kinds.forEach(function (radio) {
      radio.checked = radio.value === kind;
    });
  };

  // The chosen table's name, M2M_SCHEMA_THIS_TABLE, M2M_SCHEMA_NEW_TABLE or
  // "" if none has been chosen
  form.otherValue = function () {
    var kind = form.kind();
    if (kind === "existing") {
      return form.chosenTable;
    }
    if (kind === "self") {
      return M2M_SCHEMA_THIS_TABLE;
    }
    if (kind === "new") {
      return M2M_SCHEMA_NEW_TABLE;
    }
    return "";
  };

  form.otherTableName = function () {
    return m2mSchemaFormOtherTableName(form);
  };

  form.isNewTable = function () {
    return form.kind() === "new";
  };

  form.taken = function () {
    var taken = Object.assign({}, options.takenNames());
    if (form.isNewTable() && form.newTable.value.trim()) {
      taken[form.newTable.value.trim().toLowerCase()] = true;
    }
    return taken;
  };

  form.suggestedName = function () {
    var table = options.tableName();
    var other = m2mSchemaFormOtherTableName(form);
    if (!table || !other) {
      return "";
    }
    return m2mSchemaSuggestName(table, other, form.taken());
  };
}

// The rest of the form's methods, for createM2MSchemaForm()
function addM2MSchemaFormActions(form) {
  form.clearError = function () {
    form.error.hidden = true;
    form.error.textContent = "";
    form.otherError.hidden = true;
    form.otherError.textContent = "";
    form.junction.removeAttribute("aria-invalid");
    form.other.removeAttribute("aria-invalid");
  };

  form.update = function () {
    updateM2MSchemaForm(form);
  };

  form.populate = function () {
    populateM2MSchemaForm(form);
  };

  form.reset = function () {
    form.nameEdited = false;
    form.setKind("");
    form.chosenTable = "";
    form.other.value = "";
    if (form.search.close) {
      form.search.close();
    }
    form.newTable.value = "";
    form.labelColumn.value = "name";
    form.populate();
  };

  form.setError = function (message, control) {
    var error = control === form.other ? form.otherError : form.error;
    error.hidden = false;
    error.textContent = message;
    if (control === form.junction || control === form.other) {
      control.setAttribute("aria-invalid", "true");
    }
  };

  // Returns {request, otherTable, junction, isNew, isSelf, nameEdited} or
  // {error, control}
  form.read = function () {
    return readM2MSchemaForm(form);
  };

  form.validate = function () {
    var result = form.read();
    if (result.error) {
      form.setError(result.error, result.control);
      if (result.control) {
        result.control.focus();
      }
    }
    return result;
  };

  form.setDisabled = function (disabled) {
    form.element.querySelectorAll("input, select").forEach(function (control) {
      control.disabled = disabled;
    });
  };
}

// The fields of the relationship form, with ids starting with p
function buildM2MSchemaFormElement(p) {
  return _E("div", {
    class: "m2m-schema-form",
    innerHTML: `
    <fieldset class="m2m-schema-field m2m-schema-choices">
      <legend class="m2m-schema-label">Link each row to rows in</legend>
      <label class="m2m-schema-choice" for="${p}-kind-existing">
        <input type="radio" class="m2m-schema-kind" name="${p}-kind" id="${p}-kind-existing" value="existing">
        <span>A table in this database</span>
      </label>
      <div class="m2m-schema-search-wrap">
        <datasette-autocomplete class="m2m-schema-search" suggest-on-focus empty-message="No matching tables">
          <input class="m2m-schema-input m2m-schema-other" id="${p}-other" type="text" autocomplete="off" spellcheck="false" placeholder="Search tables…" aria-label="Search for a table to link to" aria-describedby="${p}-other-hint ${p}-other-error">
        </datasette-autocomplete>
        <p class="m2m-schema-hint" id="${p}-other-hint">The table needs a single-column primary key.</p>
        <p class="m2m-schema-other-error" id="${p}-other-error" hidden></p>
      </div>
      <label class="m2m-schema-choice" for="${p}-kind-self">
        <input type="radio" class="m2m-schema-kind" name="${p}-kind" id="${p}-kind-self" value="self">
        <span class="m2m-schema-self-label">This table</span>
      </label>
      <label class="m2m-schema-choice" for="${p}-kind-new">
        <input type="radio" class="m2m-schema-kind" name="${p}-kind" id="${p}-kind-new" value="new">
        <span>A new table…</span>
      </label>
    </fieldset>
    <div class="m2m-schema-new" hidden>
      <div class="m2m-schema-field">
        <label class="m2m-schema-label" for="${p}-new-table">New table name</label>
        <input class="m2m-schema-input m2m-schema-new-table" id="${p}-new-table" type="text" autocomplete="off" spellcheck="false">
      </div>
      <div class="m2m-schema-field">
        <label class="m2m-schema-label" for="${p}-label-column">Label column</label>
        <input class="m2m-schema-input m2m-schema-label-column" id="${p}-label-column" type="text" autocomplete="off" spellcheck="false" value="name" aria-describedby="${p}-new-hint">
      </div>
      <p class="m2m-schema-hint m2m-schema-new-hint" id="${p}-new-hint"></p>
    </div>
    <div class="m2m-schema-field">
      <label class="m2m-schema-label" for="${p}-junction">Junction table name</label>
      <input class="m2m-schema-input m2m-schema-junction" id="${p}-junction" type="text" autocomplete="off" spellcheck="false" aria-describedby="${p}-junction-hint ${p}-junction-error">
      <p class="m2m-schema-hint m2m-schema-junction-hint" id="${p}-junction-hint"></p>
      <p class="m2m-schema-field-error" id="${p}-junction-error" hidden></p>
    </div>
  `,
  });
}

function m2mSchemaFormThisTableName(form) {
  return (form.options.thisTableName && form.options.thisTableName()) || null;
}

// True if the chosen table is the table itself, found under its old name
function m2mSchemaFormIsThisTable(form, value) {
  var name = m2mSchemaFormThisTableName(form);
  return !!name && m2mSchemaSameName(value, name);
}

function m2mSchemaFormOtherTableName(form) {
  var value = form.otherValue();
  if (value === M2M_SCHEMA_NEW_TABLE) {
    return form.newTable.value.trim();
  }
  if (
    value === M2M_SCHEMA_THIS_TABLE ||
    m2mSchemaFormIsThisTable(form, value)
  ) {
    return form.options.tableName();
  }
  return value;
}

// Shows the new table fields if a new table is chosen, suggests a junction
// table name unless one was typed, and updates the hints
function updateM2MSchemaForm(form) {
  var options = form.options;
  var isNew = form.isNewTable();
  form.newPanel.hidden = !isNew;
  if (!form.nameEdited) {
    form.junction.value = form.suggestedName();
  }
  var label = form.labelColumn.value.trim() || "name";
  form.newHint.textContent =
    "Created with an integer id primary key and a text " +
    label +
    " column, which labels its rows.";
  var table = options.tableName();
  var other = m2mSchemaFormOtherTableName(form);
  if (table && other) {
    var columns = m2mSchemaColumnNames(table, other);
    form.junctionHint.textContent =
      "One row for each link, with the columns " +
      columns[0] +
      " and " +
      columns[1] +
      ". Add more columns to it later by altering it.";
  } else {
    form.junctionHint.textContent =
      "One row for each link. Add more columns to it later by altering it.";
  }
  form.clearError();
}

// Labels the choice of the table itself, which follows its name, and
// points the search box at the database's tables
function populateM2MSchemaForm(form) {
  var options = form.options;
  form.selfLabel.textContent = options.selfOption();
  var src = options.searchPath ? options.searchPath() : null;
  if (src) {
    form.search.setAttribute("src", src);
  } else {
    form.search.removeAttribute("src");
  }
  form.update();
}

// The search box's suggestions, from the /-/jump.json response's tables
function m2mSchemaSearchRows(form, data) {
  var thisTable = m2mSchemaFormThisTableName(form);
  var seen = {};
  var rows = [];
  ((data && data.matches) || []).forEach(function (match) {
    var table = match.table;
    if (typeof table !== "string" || seen[table]) {
      return;
    }
    seen[table] = true;
    var row = { pks: { table: table }, label: table };
    if (thisTable && m2mSchemaSameName(table, thisTable)) {
      row._note = "(this table)";
    }
    rows.push(row);
  });
  return rows;
}

// For form.read(): {request, otherTable, junction, isNew, isSelf,
// nameEdited} or {error, control}
function readM2MSchemaForm(form) {
  var options = form.options;
  var table = options.tableName();
  var kind = form.kind();
  var value = form.otherValue();
  if (!kind) {
    return { error: "Choose a table to link to.", control: form.other };
  }
  if (kind === "existing" && !value) {
    return {
      error: form.other.value.trim()
        ? "Choose a table from the suggestions."
        : "Search for a table to link to.",
      control: form.other,
    };
  }
  var other = m2mSchemaFormOtherTableName(form);
  if (!other && value === M2M_SCHEMA_THIS_TABLE) {
    return {
      error: "Enter a name for the new table first.",
      control: form.kinds[1],
    };
  }
  var request = {};
  var taken = options.takenNames();
  if (value === M2M_SCHEMA_NEW_TABLE) {
    var newTableError = readM2MSchemaFormNewTable(
      form,
      request,
      other,
      table,
      taken,
    );
    if (newTableError) {
      return newTableError;
    }
  } else {
    request.other_table = other;
  }
  var junction = form.junction.value.trim();
  if (!junction) {
    return {
      error: "Enter a name for the junction table.",
      control: form.junction,
    };
  }
  if (
    form.taken()[junction.toLowerCase()] ||
    m2mSchemaSameName(junction, table)
  ) {
    return {
      error:
        junction +
        " already exists in this database. Choose another name for the junction table.",
      control: form.junction,
    };
  }
  request.name = junction;
  return {
    request: request,
    otherTable: other,
    junction: junction,
    isNew: value === M2M_SCHEMA_NEW_TABLE,
    isSelf:
      value === M2M_SCHEMA_THIS_TABLE || m2mSchemaFormIsThisTable(form, value),
    nameEdited: form.nameEdited,
  };
}

// Checks the new table fields and sets request.new_table, or returns
// {error, control}
function readM2MSchemaFormNewTable(form, request, other, table, taken) {
  if (!other) {
    return {
      error: "Enter a name for the new table.",
      control: form.newTable,
    };
  }
  // Only names this dialog knows of, from looking up the name typed: a
  // clash with another table is reported by the server when the changes
  // are applied
  if (taken[other.toLowerCase()] || m2mSchemaSameName(other, table)) {
    return {
      error:
        other +
        " already exists. Choose it with the search box for a table in this database instead.",
      control: form.newTable,
    };
  }
  var labelColumn = form.labelColumn.value.trim();
  if (!labelColumn) {
    return {
      error: "Enter a name for the label column.",
      control: form.labelColumn,
    };
  }
  if (labelColumn.toLowerCase() === "id") {
    return {
      error:
        "The label column cannot be called id, which is the new table's primary key.",
      control: form.labelColumn,
    };
  }
  request.new_table = { table: other, label_column: labelColumn };
  return null;
}

function bindM2MSchemaForm(form) {
  var options = form.options;
  function suggest(delayMs) {
    if (options.onSuggest) {
      options.onSuggest(delayMs);
    }
  }
  function changed() {
    form.update();
    suggest(0);
    if (options.onChange) {
      options.onChange();
    }
  }
  form.kinds.forEach(function (radio) {
    radio.addEventListener("change", function () {
      changed();
      if (form.isNewTable()) {
        form.newTable.focus();
      } else if (form.kind() === "existing" && !form.chosenTable) {
        form.other.focus();
      }
    });
  });
  form.search.rowsFromResponse = function (data) {
    return m2mSchemaSearchRows(form, data);
  };
  // Typing in the search box chooses a table in the database, and forgets
  // the table chosen before until another suggestion is chosen
  form.other.addEventListener("input", function () {
    var before = form.otherValue();
    form.setKind("existing");
    form.chosenTable = "";
    if (before) {
      changed();
    } else {
      form.clearError();
    }
  });
  form.search.addEventListener("datasette-autocomplete-select", function (ev) {
    ev.stopPropagation();
    var row = ev.detail && ev.detail.row;
    form.setKind("existing");
    form.chosenTable = (row && row.pks && row.pks.table) || "";
    form.other.value = form.chosenTable;
    changed();
  });
  form.newTable.addEventListener("input", function () {
    form.update();
    suggest(M2M_SCHEMA_LOOKUP_DELAY_MS);
  });
  form.labelColumn.addEventListener("input", form.update);
  form.junction.addEventListener("input", function () {
    form.nameEdited = form.junction.value.trim() !== "";
    form.clearError();
  });
}

function createM2MSchemaSection(idPrefix, intro) {
  var section = _E("section", {
    class: "m2m-schema-section",
    attrs: { "aria-labelledby": idPrefix + "-title" },
    innerHTML: `
    <h3 class="m2m-schema-title" id="${idPrefix}-title">Relationships</h3>
    <p class="m2m-schema-intro"></p>
    <p class="m2m-schema-status" role="status"></p>
    <ul class="m2m-schema-list" hidden></ul>
    <p class="m2m-schema-note" hidden></p>
    <div class="m2m-schema-inline" hidden></div>
    <button type="button" class="m2m-schema-add">${M2M_SCHEMA_PLUS_ICON}<span>Add relationship…</span></button>
  `,
  });
  section.querySelector(".m2m-schema-intro").textContent = intro;
  return {
    element: section,
    status: section.querySelector(".m2m-schema-status"),
    list: section.querySelector(".m2m-schema-list"),
    note: section.querySelector(".m2m-schema-note"),
    inline: section.querySelector(".m2m-schema-inline"),
    addButton: section.querySelector(".m2m-schema-add"),
  };
}

function m2mSchemaSetStatus(section, message, isError) {
  section.status.textContent = message || "";
  section.status.hidden = !message;
  section.status.classList.toggle("m2m-schema-status-error", !!isError);
}

// One entry in a Relationships list. options:
// - otherLabel: the related table
// - junction, and junctionUrl to link it to the junction table
// - tags: short notes after the name, such as "3 links" or "new table"
// - badge: "New" or "Will be removed", with kind "new" or "removed"
// - details: sentences shown under it
// - action: {text, label, className, onClick} for its button
function createM2MSchemaItem(options) {
  var item = _E("li", {
    class: "m2m-schema-item",
    dataset: { junction: options.junction },
  });
  if (options.kind) {
    item.classList.add("m2m-schema-item-" + options.kind);
    item.dataset.m2mChange = options.kind;
  }
  var main = _E("div", { class: "m2m-schema-item-main" });
  var name = m2mSchemaCode(options.junction);
  if (options.junctionUrl) {
    var link = _E(
      "a",
      { href: options.junctionUrl, class: "m2m-schema-junction-link" },
      name,
    );
    name = link;
  }
  m2mSchemaAppendText(main, [m2mSchemaPill(options.otherLabel), " via ", name]);
  (options.tags || []).forEach(function (text) {
    var tag = _E("span", { class: "m2m-schema-count", text: text });
    main.appendChild(document.createTextNode(" "));
    main.appendChild(tag);
  });
  if (options.badge) {
    var badge = _E("span", { class: "m2m-schema-badge", text: options.badge });
    main.appendChild(document.createTextNode(" "));
    main.appendChild(badge);
  }
  item.appendChild(main);
  if (options.details && options.details.length) {
    // Strings, and the odd link
    var detail = _E("p", { class: "m2m-schema-item-detail" });
    options.details.forEach(function (part, index) {
      if (index && typeof part === "string" && part.charAt(0) !== " ") {
        detail.appendChild(document.createTextNode(" "));
      }
      detail.appendChild(
        typeof part === "string" ? document.createTextNode(part) : part,
      );
    });
    item.appendChild(detail);
  }
  if (options.action) {
    var button = _E("button", {
      type: "button",
      class: options.action.className,
      text: options.action.text,
      attrs: { "aria-label": options.action.label },
      on: { click: options.action.onClick },
    });
    item.appendChild(button);
  }
  return item;
}

// What a staged relationship is: the form's result, without the junction
// name it was given if that was suggested, so it can follow the table name
function m2mSchemaStagedItem(result) {
  return {
    request: result.request,
    otherTable: result.isSelf ? null : result.otherTable,
    isNew: result.isNew,
    isSelf: result.isSelf,
    junction: result.junction,
    nameEdited: result.nameEdited,
  };
}

// The staged relationships in order, with the junction names they will
// use: names that were not typed by hand are worked out again for the
// current table name, avoiding names in ``taken`` and each other's. Their
// requests only give a name that was typed: otherwise the server chooses
// the same name, or the next free one if something the dialog cannot see,
// such as an index or a table the actor cannot view, has it
function m2mSchemaPlan(staged, table, taken) {
  taken = Object.assign({}, taken);
  if (table) {
    taken[table.toLowerCase()] = true;
  }
  return staged.map(function (item) {
    var other = item.isSelf ? table : item.otherTable;
    if (item.isNew) {
      taken[other.toLowerCase()] = true;
    }
    var junction = item.nameEdited
      ? item.junction
      : m2mSchemaSuggestName(table || "table", other || "table", taken);
    taken[junction.toLowerCase()] = true;
    var request = item.isNew
      ? { new_table: item.request.new_table }
      : { other_table: other };
    if (item.nameEdited) {
      request.name = junction;
    }
    return {
      item: item,
      otherTable: other,
      junction: junction,
      request: request,
    };
  });
}

// ``taken`` plus the table and the names the staged relationships use
function m2mSchemaTakenNames(staged, table, taken) {
  var result = Object.assign({}, taken);
  if (table) {
    result[table.toLowerCase()] = true;
  }
  m2mSchemaPlan(staged, table, taken).forEach(function (planned) {
    result[planned.junction.toLowerCase()] = true;
    if (planned.item.isNew) {
      result[planned.otherTable.toLowerCase()] = true;
    }
  });
  return result;
}

function m2mSchemaDuplicateNameError(plan, table) {
  var seen = {};
  for (var i = 0; i < plan.length; i += 1) {
    var key = plan[i].junction.toLowerCase();
    if (seen[key] || key === (table || "").toLowerCase()) {
      return (
        "Two relationships, or a relationship and the table, are both called " +
        plan[i].junction +
        "."
      );
    }
    seen[key] = true;
  }
  return null;
}

// The names a planned relationship will have, as m2m configuration lists
// them: two for a table linked to itself, one in each direction
function m2mSchemaPlannedNames(planned, table) {
  var name = tildeEncode(planned.junction);
  if (!planned.item.isSelf) {
    return [name];
  }
  return m2mSchemaColumnNames(table, table).map(function (column) {
    return name + "." + tildeEncode(column);
  });
}

// Why a new relationship will not be shown, if the table's m2m
// configuration means it will not be
function m2mSchemaNotShownNote(config, names) {
  if (config === "list") {
    return (
      "Not shown on this table's pages, because its m2m configuration lists the relationships to show: add " +
      m2mJoinNames(names) +
      " to that list to show it."
    );
  }
  if (config === "off") {
    return "Not shown on this table's pages, because its m2m configuration turns relationships off.";
  }
  return "";
}

// The inline form for adding a relationship, below a dialog's list.
// formOptions are for createM2MSchemaForm(); onAdd(result) stages it.
function ensureM2MSchemaInlineForm(state, formOptions, onAdd) {
  if (state.m2mForm) {
    return state.m2mForm;
  }
  var form = createM2MSchemaForm(formOptions);
  state.m2mForm = form;
  state.m2mOnAdd = onAdd;
  var buttons = _E("div", {
    class: "m2m-schema-inline-buttons",
    innerHTML: `
    <button type="button" class="modal-btn modal-btn-ghost m2m-schema-inline-cancel">Cancel</button>
    <button type="button" class="modal-btn modal-btn-primary m2m-schema-inline-add">Add relationship</button>
  `,
  });
  state.m2mSection.inline.appendChild(form.element);
  state.m2mSection.inline.appendChild(buttons);
  buttons
    .querySelector(".m2m-schema-inline-cancel")
    .addEventListener("click", function () {
      hideM2MSchemaInlineForm(state, true);
    });
  buttons
    .querySelector(".m2m-schema-inline-add")
    .addEventListener("click", function () {
      stageM2MSchemaInlineForm(state);
    });
  // Enter adds the relationship rather than submitting the dialog, and
  // Escape closes this form rather than the dialog. The search box's
  // suggestions use Enter and Escape themselves when they are open.
  form.element.addEventListener("keydown", function (ev) {
    if (ev.defaultPrevented) {
      if (ev.key === "Escape") {
        ev.stopPropagation();
      }
      return;
    }
    if (ev.key === "Enter" && ev.target.tagName === "INPUT") {
      ev.preventDefault();
      stageM2MSchemaInlineForm(state);
    } else if (ev.key === "Escape") {
      ev.preventDefault();
      ev.stopPropagation();
      hideM2MSchemaInlineForm(state, true);
    }
  });
  return form;
}

function showM2MSchemaInlineForm(state, form) {
  if (state.isSaving) {
    return;
  }
  form.reset();
  state.m2mSection.inline.hidden = false;
  state.m2mSection.addButton.hidden = true;
  form.other.focus();
}

function hideM2MSchemaInlineForm(state, focusAdd) {
  state.m2mSection.inline.hidden = true;
  state.m2mSection.addButton.hidden = !!state.m2mCannotAdd;
  if (state.m2mForm) {
    state.m2mForm.clearError();
  }
  if (focusAdd && !state.m2mSection.addButton.hidden) {
    state.m2mSection.addButton.focus();
  }
  if (state === tableAlterDialogState) {
    updateTableAlterSaveButtonState(state);
  }
}

// True if a relationship was chosen in the open form but not added yet
function m2mSchemaInlineFormHasChoice(state) {
  return !!(
    state.m2mForm &&
    !state.m2mSection.inline.hidden &&
    state.m2mForm.otherValue()
  );
}

function stageM2MSchemaInlineForm(state) {
  var result = state.m2mForm.validate();
  if (result.error) {
    return false;
  }
  state.m2mOnAdd(result);
  hideM2MSchemaInlineForm(state, true);
  return true;
}

// --- Alter table dialog ----------------------------------------------------

function tableAlterM2MPath() {
  var data = tableAlterData() || {};
  return data.m2mPath || null;
}

function m2mSchemaConfigNote(data) {
  if (data.m2m_config === "list") {
    return (
      "The m2m configuration for " +
      data.table +
      " lists the relationships its pages show, so relationships that are not in that list, including new ones, are not shown until they are added to it."
    );
  }
  if (data.m2m_config === "off") {
    return (
      "The m2m configuration for " +
      data.table +
      " turns relationships off, so its pages do not show them."
    );
  }
  return "";
}

function resetTableAlterM2M(state) {
  state.m2mData = null;
  // Names are looked up again each time the dialog opens
  state.m2mLookup = createM2MSchemaNameLookup(tableAlterDatabaseUrl());
  clearTimeout(state.m2mNamesTimer);
  state.m2mStaged = [];
  state.m2mRemoved = [];
  state.m2mRemovePreviews = {};
  state.m2mCannotAdd = true;
  state.m2mSection.list.textContent = "";
  state.m2mSection.list.hidden = true;
  state.m2mSection.note.hidden = true;
  hideM2MSchemaInlineForm(state, false);
  m2mSchemaSetStatus(state.m2mSection, "");
}

async function loadTableAlterM2M(state) {
  var section = state.m2mSection;
  var url = tableAlterM2MPath();
  if (!section || !url) {
    return;
  }
  var token = (state.m2mLoadToken || 0) + 1;
  state.m2mLoadToken = token;
  m2mSchemaSetStatus(section, "Loading relationships…");
  section.addButton.hidden = true;
  try {
    var data = await m2mFetchJson(url);
    if (token !== state.m2mLoadToken) {
      return;
    }
    state.m2mData = data;
    m2mSchemaSetStatus(section, "");
    renderTableAlterM2M(state);
    if (state.m2mForm) {
      state.m2mForm.populate();
    }
  } catch (error) {
    if (token !== state.m2mLoadToken) {
      return;
    }
    state.m2mData = null;
    section.list.hidden = true;
    m2mSchemaSetStatus(
      section,
      "Could not load relationships: " + error.message,
      true,
    );
  }
}

// The table's name once the changes are applied
function tableAlterM2MTableName(state) {
  return (
    (state.tableNameInput && state.tableNameInput.value.trim()) ||
    state.originalTableName
  );
}

function tableAlterM2MPlan(state) {
  if (!state.m2mStaged || !state.m2mStaged.length) {
    return [];
  }
  return m2mSchemaPlan(
    state.m2mStaged,
    tableAlterM2MTableName(state),
    m2mSchemaLookupTakenNames(state),
  );
}

// Looks up the junction table names the alter table dialog suggests: see
// refreshM2MSchemaNames()
function refreshTableAlterM2MNames(state, delayMs) {
  refreshM2MSchemaNames(state, delayMs, {
    plan: function () {
      return tableAlterM2MPlan(state);
    },
    render: function () {
      renderTableAlterM2M(state);
    },
  });
}

function tableAlterM2MJunction(state, name) {
  return ((state.m2mData || {}).junctions || []).find(function (junction) {
    return junction.junction === name;
  });
}

function tableAlterM2MOtherLabel(state, otherTable, isSelf) {
  return isSelf ? tableAlterM2MTableName(state) + " (this table)" : otherTable;
}

function renderTableAlterM2M(state, focus) {
  var section = state.m2mSection;
  var data = state.m2mData;
  section.list.textContent = "";
  if (!data) {
    return;
  }
  var table = tableAlterM2MTableName(state);
  var junctions = data.junctions || [];
  junctions.forEach(function (junction) {
    section.list.appendChild(tableAlterM2MJunctionItem(state, junction));
  });
  tableAlterM2MPlan(state).forEach(function (planned, index) {
    section.list.appendChild(
      tableAlterM2MPlannedItem(state, data, table, planned, index),
    );
  });
  var hasItems = junctions.length + state.m2mStaged.length > 0;
  section.list.hidden = !hasItems;
  updateTableAlterM2MNotes(state, section, data);
  var emptyText = "This table has no many-to-many relationships.";
  if (!hasItems) {
    m2mSchemaSetStatus(section, emptyText);
  } else if (section.status.textContent === emptyText) {
    m2mSchemaSetStatus(section, "");
  }
  if (focus) {
    var item = section.list.querySelector(
      '.m2m-schema-item[data-junction="' + CSS.escape(focus) + '"] button',
    );
    if (item) {
      item.focus();
    }
  }
}

// The list entry for one of the table's existing junction tables, with a
// Remove button, or Undo if it will be removed
function tableAlterM2MJunctionItem(state, junction) {
  var removed = state.m2mRemoved.indexOf(junction.junction) !== -1;
  var otherLabel = tableAlterM2MOtherLabel(
    state,
    junction.other_table,
    junction.self_referential,
  );
  var details = [];
  if (junction.extra_columns && junction.extra_columns.length) {
    details.push("Extra columns: " + junction.extra_columns.join(", ") + ".");
  }
  if (!junction.displayed) {
    details.push("Not shown on this table's pages.");
  }
  if (!m2mLinksEditableByDefault(junction.junction_kind)) {
    // A repeatable junction table: no Remove button
    details.push(
      "Edit or remove this on the ",
      _E("a", { href: junction.junction_url, text: junction.junction }),
      " table.",
    );
  }
  var action = null;
  if (junction.can_remove) {
    action = removed
      ? {
          text: "Undo",
          className: "m2m-schema-undo",
          label:
            "Undo removing the relationship with " +
            otherLabel +
            " via " +
            junction.junction,
          onClick: function () {
            unstageTableAlterM2MRemoval(state, junction);
          },
        }
      : {
          text: "Remove",
          className: "m2m-schema-remove",
          label:
            "Remove the relationship with " +
            otherLabel +
            " via " +
            junction.junction,
          onClick: function () {
            stageTableAlterM2MRemoval(state, junction);
          },
        };
  }
  return createM2MSchemaItem({
    otherLabel: otherLabel,
    junction: junction.junction,
    junctionUrl: junction.junction_url,
    tags: [m2mSchemaLinksText(junction)],
    badge: removed ? "Will be removed" : null,
    kind: removed ? "removed" : null,
    details: details,
    action: action,
  });
}

// The list entry for a relationship that will be added, with an Undo
// button
function tableAlterM2MPlannedItem(state, data, table, planned, index) {
  var otherLabel = tableAlterM2MOtherLabel(
    state,
    planned.otherTable,
    planned.item.isSelf,
  );
  var note = m2mSchemaNotShownNote(
    data.m2m_config,
    m2mSchemaPlannedNames(planned, table),
  );
  return createM2MSchemaItem({
    otherLabel: otherLabel,
    junction: planned.junction,
    tags: planned.item.isNew ? ["new table"] : [],
    badge: "New",
    kind: "new",
    details: note ? [note] : [],
    action: {
      text: "Undo",
      className: "m2m-schema-undo",
      label:
        "Don't add the relationship with " +
        otherLabel +
        " via " +
        planned.junction,
      onClick: function () {
        unstageTableAlterM2M(state, index);
      },
    },
  });
}

// The section's note on why relationships cannot be added or are not
// shown, and whether its add button is shown
function updateTableAlterM2MNotes(state, section, data) {
  var pks = data.primary_keys || [];
  var notes = [];
  var configNote = m2mSchemaConfigNote(data);
  if (configNote) {
    notes.push(configNote);
  }
  if (pks.length !== 1) {
    notes.push(
      "Relationships need a table with a single-column primary key, and " +
        data.table +
        (pks.length ? " has a compound primary key." : " has no primary key."),
    );
  }
  section.note.textContent = notes.join(" ");
  section.note.hidden = !notes.length;
  state.m2mCannotAdd = !(data.can_create && pks.length === 1);
  if (section.inline.hidden) {
    section.addButton.hidden = state.m2mCannotAdd;
  }
}

function tableAlterM2MChanged(state, message) {
  m2mSchemaSetStatus(state.m2mSection, message);
  clearSchemaDialogError(state);
  updateTableAlterSaveButtonState(state);
}

function ensureTableAlterM2MForm(state) {
  return ensureM2MSchemaInlineForm(
    state,
    {
      idPrefix: "table-alter-m2m",
      tableName: function () {
        return tableAlterM2MTableName(state);
      },
      thisTableName: function () {
        return state.originalTableName;
      },
      selfOption: function () {
        return tableAlterM2MTableName(state) + " (this table)";
      },
      searchPath: function () {
        return (tableAlterData() || {}).m2mTableSearchPath || null;
      },
      onChange: function () {
        tableAlterM2MFormChanged(state);
      },
      takenNames: function () {
        return m2mSchemaTakenNames(
          state.m2mStaged,
          tableAlterM2MTableName(state),
          m2mSchemaLookupTakenNames(state),
        );
      },
      onSuggest: function (delayMs) {
        refreshTableAlterM2MNames(state, delayMs);
      },
    },
    function (result) {
      stageTableAlterM2M(state, result);
    },
  );
}

// Called when the inline form opens, closes or changes
function tableAlterM2MFormChanged(state) {
  if (state === tableAlterDialogState) {
    updateTableAlterSaveButtonState(state);
  }
}

function stageTableAlterM2M(state, result) {
  state.m2mStaged.push(m2mSchemaStagedItem(result));
  renderTableAlterM2M(state);
  refreshTableAlterM2MNames(state, 0);
  tableAlterM2MChanged(
    state,
    "Added a relationship with " +
      (result.isSelf ? "this table" : result.otherTable) +
      ". It is created when you apply the changes.",
  );
}

function unstageTableAlterM2M(state, index) {
  if (state.isSaving) {
    return;
  }
  state.m2mStaged.splice(index, 1);
  renderTableAlterM2M(state);
  tableAlterM2MChanged(state, "");
  if (!state.m2mSection.addButton.hidden) {
    state.m2mSection.addButton.focus();
  }
}

function stageTableAlterM2MRemoval(state, junction) {
  if (state.isSaving || state.m2mRemoved.indexOf(junction.junction) !== -1) {
    return;
  }
  state.m2mRemoved.push(junction.junction);
  renderTableAlterM2M(state, junction.junction);
  tableAlterM2MChanged(
    state,
    junction.junction + " will be dropped when you apply the changes.",
  );
}

function unstageTableAlterM2MRemoval(state, junction) {
  if (state.isSaving) {
    return;
  }
  state.m2mRemoved = state.m2mRemoved.filter(function (name) {
    return name !== junction.junction;
  });
  renderTableAlterM2M(state, junction.junction);
  tableAlterM2MChanged(state, "");
}

// The add_m2m and drop_m2m operations, or {error}
function collectTableAlterM2MOperations(state, rows) {
  var plan = tableAlterM2MPlan(state);
  var table = tableAlterM2MTableName(state);
  if (plan.length) {
    var pkCount = rows.filter(function (row) {
      return row.pk;
    }).length;
    if (pkCount !== 1) {
      return {
        error:
          "Relationships need the table to have a single-column primary key.",
      };
    }
    var duplicate = m2mSchemaDuplicateNameError(plan, table);
    if (duplicate) {
      return { error: duplicate };
    }
  }
  var operations = [];
  var removals = [];
  (state.m2mRemoved || []).forEach(function (name) {
    operations.push({ op: "drop_m2m", args: { junction: name } });
    // Only listed junction tables can be staged for removal
    removals.push(tableAlterM2MJunction(state, name));
  });
  plan.forEach(function (planned) {
    operations.push({ op: "add_m2m", args: planned.request });
  });
  return {
    operations: operations,
    additions: plan,
    removals: removals,
    table: table,
    m2mConfig: (state.m2mData || {}).m2m_config || null,
  };
}

// Review step lines for the relationship changes, each {element, damaging}
function tableAlterM2MReviewItems(state, m2m) {
  var items = [];
  m2m.additions.forEach(function (planned) {
    items = items.concat(tableAlterM2MAdditionReviewItems(m2m, planned));
  });
  m2m.removals.forEach(function (junction) {
    items.push(tableAlterM2MRemovalReviewItem(state, junction));
  });
  return items;
}

// The review step lines for one relationship being added: creating its
// new table, if it has one, then its junction table
function tableAlterM2MAdditionReviewItems(m2m, planned) {
  var items = [];
  if (planned.item.isNew) {
    var create = _E("li");
    appendTableAlterReviewText(
      create,
      "Create table " +
        tableAlterQuotedName(planned.otherTable) +
        " with columns " +
        tableAlterQuotedName("id") +
        ", " +
        tableAlterQuotedName(planned.request.new_table.label_column) +
        ".",
    );
    items.push({ element: create, damaging: false });
  }
  var li = _E("li", {
    class: "table-alter-review-m2m",
    dataset: { junction: planned.junction },
  });
  appendTableAlterReviewText(
    li,
    "Create junction table " +
      tableAlterQuotedName(planned.junction) +
      " linking " +
      m2m.table +
      " to " +
      (planned.item.isSelf ? "itself" : planned.otherTable) +
      ".",
  );
  var note = m2mSchemaNotShownNote(
    m2m.m2mConfig,
    m2mSchemaPlannedNames(planned, m2m.table),
  );
  if (note) {
    var noteElement = _E("p", {
      class: "table-alter-review-note",
      text: note,
    });
    li.appendChild(noteElement);
  }
  items.push({ element: li, damaging: false });
  return items;
}

// The review step line for a junction table being dropped, with a
// checkbox to confirm it that is enabled once its rows have been counted
function tableAlterM2MRemovalReviewItem(state, junction) {
  var li = _E("li", {
    class: "table-alter-review-damaging table-alter-review-m2m",
    dataset: { junction: junction.junction },
  });
  var text = _E("span", { class: "table-alter-review-m2m-text" });
  li.appendChild(text);
  var check = _E("label", { class: "m2m-schema-confirm" });
  var checkbox = _E("input", {
    type: "checkbox",
    class: "m2m-schema-confirm-input",
    disabled: true,
    dataset: { loading: "1" },
  });
  var checkText = _E("span");
  check.appendChild(checkbox);
  check.appendChild(checkText);
  li.appendChild(check);
  checkbox.addEventListener("change", function () {
    updateTableAlterSaveButtonState(state);
  });
  var parts = { text: text, checkbox: checkbox, checkText: checkText };
  var cached = state.m2mRemovePreviews[junction.junction];
  if (cached) {
    renderTableAlterM2MRemovalReview(state, junction, parts, cached);
  } else {
    renderTableAlterM2MRemovalReview(state, junction, parts, null);
    fetchTableAlterM2MRemovePreview(state, junction).then(
      function (preview) {
        renderTableAlterM2MRemovalReview(state, junction, parts, preview);
      },
      function (error) {
        renderTableAlterM2MRemovalReview(state, junction, parts, null, error);
      },
    );
  }
  return { element: li, damaging: true, checkbox: checkbox };
}

// What dropping a junction table deletes, after its name: ", deleting
// 21,466 rows and its role data" - rows, not links
function tableAlterM2MRemovalDeletesText(count, extra, rowsText) {
  if (count === 0) {
    return extra.length
      ? ", which has no rows, and its " +
          m2mJoinNames(extra) +
          " column" +
          (extra.length === 1 ? "" : "s")
      : ", which has no rows";
  }
  return (
    ", deleting " +
    rowsText +
    (extra.length ? " and its " + m2mJoinNames(extra) + " data" : "")
  );
}

// Fills in a junction table's review step line, while its rows are being
// counted (no preview or error), once they have been (preview) or if they
// could not be (error)
function renderTableAlterM2MRemovalReview(
  state,
  junction,
  parts,
  preview,
  error,
) {
  var text = parts.text;
  var checkbox = parts.checkbox;
  var checkText = parts.checkText;
  text.textContent = "";
  var count = preview ? preview.row_count : null;
  var extra = junction.extra_columns || [];
  var rowsText =
    count === null
      ? "all its rows"
      : m2mNumberText(count) + (count === 1 ? " row" : " rows");
  var deletes = tableAlterM2MRemovalDeletesText(count, extra, rowsText);
  appendTableAlterReviewText(
    text,
    "Drop junction table " +
      tableAlterQuotedName(junction.junction) +
      deletes +
      ".",
  );
  if (!preview && !error) {
    checkText.textContent = "Counting the rows in " + junction.junction + "…";
    return;
  }
  if (error) {
    text.appendChild(
      document.createTextNode(" Could not count its rows: " + error.message),
    );
  }
  // "Confirm: delete movie_actors and its 21,466 rows", or just
  // "Confirm: delete movie_actors" when it has no rows
  checkText.textContent =
    "Confirm: delete " +
    junction.junction +
    (count === null
      ? " and all its rows"
      : count
        ? " and its " + rowsText
        : "");
  delete checkbox.dataset.loading;
  checkbox.disabled = state.isSaving;
  updateTableAlterSaveButtonState(state);
}

// The number of rows in a junction table, from the drop table API without
// "confirm"
async function fetchTableAlterM2MRemovePreview(state, junction) {
  var response = await fetch(junction.junction_url + "/-/drop", {
    method: "POST",
    headers: {
      "Content-Type": "application/json",
      Accept: "application/json",
    },
    body: JSON.stringify({}),
  });
  var preview = null;
  try {
    preview = await response.json();
  } catch (_error) {
    preview = null;
  }
  if (!response.ok || !preview || preview.ok === false) {
    throw rowMutationRequestError(response, preview);
  }
  state.m2mRemovePreviews[junction.junction] = preview;
  return preview;
}

// True until every relationship removal in the review step is ticked
function tableAlterReviewNeedsConfirmation(state) {
  if (state.mode !== "review" || !state.review) {
    return false;
  }
  return Array.prototype.some.call(
    state.review.querySelectorAll(".m2m-schema-confirm-input"),
    function (checkbox) {
      return !checkbox.checked;
    },
  );
}

// --- Create table dialog ---------------------------------------------------

// The database's URL, from the create table API's path
function tableCreateDatabaseUrl() {
  var data = databaseCreateTableData() || {};
  if (!data.path) {
    return null;
  }
  var url = new URL(data.path, location.href);
  url.pathname = url.pathname.replace(/\/-\/create\/?$/, "");
  url.search = "";
  url.hash = "";
  return url.toString();
}

function tableCreateM2MPlan(state) {
  return m2mSchemaPlan(
    state.m2mStaged,
    state.tableName.value.trim(),
    m2mSchemaLookupTakenNames(state),
  );
}

// Looks up the junction table names the create table dialog suggests: see
// refreshM2MSchemaNames()
function refreshTableCreateM2MNames(state, delayMs) {
  refreshM2MSchemaNames(state, delayMs, {
    plan: function () {
      return tableCreateM2MPlan(state);
    },
    render: function () {
      renderTableCreateM2M(state);
    },
  });
}

function ensureTableCreateM2MForm(state) {
  return ensureM2MSchemaInlineForm(
    state,
    {
      idPrefix: "table-create-m2m",
      tableName: function () {
        return state.tableName.value.trim();
      },
      thisTableName: null,
      searchPath: function () {
        return (databaseCreateTableData() || {}).m2mTableSearchPath || null;
      },
      takenNames: function () {
        return m2mSchemaTakenNames(
          state.m2mStaged,
          state.tableName.value.trim(),
          m2mSchemaLookupTakenNames(state),
        );
      },
      onSuggest: function (delayMs) {
        refreshTableCreateM2MNames(state, delayMs);
      },
      selfOption: function () {
        var name = state.tableName.value.trim();
        return name ? name + " (this new table)" : "This new table";
      },
    },
    function (result) {
      state.m2mStaged.push(m2mSchemaStagedItem(result));
      renderTableCreateM2M(state);
      refreshTableCreateM2MNames(state, 0);
      m2mSchemaSetStatus(
        state.m2mSection,
        "Added a relationship with " +
          (result.isSelf ? "this new table" : result.otherTable) +
          ". It is created with the table.",
      );
    },
  );
}

function showTableCreateM2MForm(state) {
  showM2MSchemaInlineForm(state, ensureTableCreateM2MForm(state));
}

function stageTableCreateM2M(state) {
  ensureTableCreateM2MForm(state);
  return stageM2MSchemaInlineForm(state);
}

function renderTableCreateM2M(state) {
  var section = state.m2mSection;
  section.list.textContent = "";
  var table = state.tableName.value.trim();
  tableCreateM2MPlan(state).forEach(function (planned, index) {
    var otherLabel = planned.item.isSelf
      ? (table || "this new table") + " (this table)"
      : planned.otherTable;
    section.list.appendChild(
      createM2MSchemaItem({
        otherLabel: otherLabel,
        junction: planned.junction,
        tags: planned.item.isNew ? ["new table"] : [],
        action: {
          text: "Don't create",
          className: "m2m-schema-remove",
          label: "Don't create the relationship with " + otherLabel,
          onClick: function () {
            state.m2mStaged.splice(index, 1);
            renderTableCreateM2M(state);
            m2mSchemaSetStatus(section, "");
            section.addButton.focus();
          },
        },
      }),
    );
  });
  section.list.hidden = !state.m2mStaged.length;
}

function resetTableCreateM2M(state) {
  state.m2mStaged = [];
  // Names are looked up again each time the dialog opens
  state.m2mLookup = createM2MSchemaNameLookup(tableCreateDatabaseUrl());
  clearTimeout(state.m2mNamesTimer);
  state.m2mCannotAdd = false;
  renderTableCreateM2M(state);
  hideM2MSchemaInlineForm(state, false);
  m2mSchemaSetStatus(state.m2mSection, "");
}

function tableCreateM2MSignature(state) {
  return (state.m2mStaged || []).map(function (item) {
    return [item.otherTable, item.isNew, item.isSelf, item.junction];
  });
}

function validateTableCreateM2M(state, payload) {
  if (!state.m2mStaged.length) {
    return null;
  }
  if (!payload.pk) {
    return "Relationships need the new table to have a single-column primary key.";
  }
  return m2mSchemaDuplicateNameError(tableCreateM2MPlan(state), payload.table);
}

// Called by edit-tools-loader.js when the corresponding buttons are clicked
window.datasetteEditTools = Object.assign(window.datasetteEditTools || {}, {
  openTableCreateDialog: openTableCreateDialog,
  openTableCreateDialogWithFile: openTableCreateDialogWithFile,
  openTableCreateDialogWithFiles: openTableCreateDialogWithFiles,
  openTableAlterDialog: openTableAlterDialog,
});
