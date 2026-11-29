var ROW_DELETE_DIALOG_ID = "row-delete-dialog";
var rowDeleteDialogState = null;
var ROW_EDIT_DIALOG_ID = "row-edit-dialog";
var rowEditDialogState = null;
var ROW_EDIT_BINARY_IMAGE_PREVIEW_MAX_BYTES = 10 * 1024 * 1024;
var TABLE_CREATE_DIALOG_ID = "table-create-dialog";
var tableCreateDialogState = null;
var TABLE_CREATE_AUTOMATIC_PK = "__datasette_automatic_pk__";
var TABLE_ALTER_DIALOG_ID = "table-alter-dialog";
var tableAlterDialogState = null;

function ensureRowMutationStatus(manager) {
  var status = document.querySelector(".row-mutation-status");
  if (status) {
    return status;
  }

  status = document.createElement("p");
  status.className = "row-mutation-status";
  status.hidden = true;
  status.setAttribute("role", "status");
  status.setAttribute("aria-live", "polite");
  status.setAttribute("tabindex", "-1");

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

function hideRowMutationStatus() {
  var status = document.querySelector(".row-mutation-status");
  if (!status) {
    return;
  }
  status.hidden = true;
  status.classList.remove("row-mutation-status-error");
  status.textContent = "";
}

function databaseCreateTableData() {
  return (
    window._datasetteDatabaseData && window._datasetteDatabaseData.createTable
  );
}

function tableCreateColumnTypes() {
  var data = databaseCreateTableData() || {};
  return data.columnTypes && data.columnTypes.length
    ? data.columnTypes
    : ["text", "integer", "float", "blob"];
}

function tableCreateDefaultExpressions() {
  var data = databaseCreateTableData() || {};
  return data.defaultExpressions || [];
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
    var optionElement = document.createElement("option");
    optionElement.value = option;
    optionElement.textContent = sqliteColumnTypeLabel(option);
    select.appendChild(optionElement);
  });
  select.value = options.indexOf(type) === -1 ? options[0] : type;
}

function updateSelectPlaceholder(select, placeholderClass) {
  select.classList.toggle(placeholderClass, !select.value);
}

function createCustomColumnTypeSelect(options, className, placeholderClass) {
  var select = document.createElement("select");
  select.className = className;
  select.setAttribute("aria-label", "Custom column type");
  var blankOption = document.createElement("option");
  blankOption.value = "";
  blankOption.textContent = "- custom type -";
  select.appendChild(blankOption);
  options.forEach(function (option) {
    var optionElement = document.createElement("option");
    optionElement.value = option.name;
    optionElement.textContent = option.description
      ? option.description + " (" + option.name + ")"
      : option.name;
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
  var select = document.createElement("select");
  select.className = className;
  var blankOption = document.createElement("option");
  blankOption.value = "";
  blankOption.textContent = "- default expr -";
  select.appendChild(blankOption);
  options.forEach(function (option) {
    var normalized = normalizeDefaultExpressionOption(option);
    if (!normalized.value) {
      return;
    }
    var optionElement = document.createElement("option");
    optionElement.value = normalized.value;
    optionElement.textContent = normalized.label;
    select.appendChild(optionElement);
  });
  select.value = value || "";
  updateSelectPlaceholder(select, placeholderClass);
  return select;
}

function createSchemaDialogDefaultControls(prefix, index, expressions, column) {
  var defaultDetails = document.createElement("details");
  defaultDetails.className = prefix + "-default-options";
  defaultDetails.open = !!(
    column &&
    (column.defaultValue || column.defaultExpr)
  );
  var summary = document.createElement("summary");
  summary.textContent = "Set a default value";
  defaultDetails.appendChild(summary);

  var defaultGrid = document.createElement("div");
  defaultGrid.className = prefix + "-default-grid";

  var defaultExprId = prefix + "-column-default-expr-" + index;
  var defaultExprField = document.createElement("div");
  defaultExprField.className = prefix + "-detail-field";
  var defaultExprLabel = document.createElement("label");
  defaultExprLabel.className = prefix + "-detail-label";
  defaultExprLabel.setAttribute("for", defaultExprId);
  defaultExprLabel.textContent = "Default expression";
  var defaultExprSelect = createDefaultExpressionSelect(
    expressions,
    prefix + "-input " + prefix + "-default-expr",
    prefix + "-input-placeholder",
    column && column.defaultExpr,
  );
  defaultExprSelect.id = defaultExprId;
  defaultExprSelect.setAttribute("aria-label", "Default expression");
  defaultExprField.appendChild(defaultExprLabel);
  defaultExprField.appendChild(defaultExprSelect);

  var defaultId = prefix + "-column-default-" + index;
  var defaultField = document.createElement("div");
  defaultField.className = prefix + "-detail-field";
  var defaultLabel = document.createElement("label");
  defaultLabel.className = prefix + "-detail-label";
  defaultLabel.setAttribute("for", defaultId);
  defaultLabel.textContent = "or default to a specific value";
  var defaultInput = document.createElement("input");
  defaultInput.id = defaultId;
  defaultInput.className = prefix + "-input " + prefix + "-default";
  defaultInput.type = "text";
  defaultInput.autocomplete = "off";
  defaultInput.placeholder = "default";
  defaultInput.setAttribute("aria-label", "or default to a specific value");
  defaultInput.value = column && column.defaultValue ? column.defaultValue : "";
  defaultField.appendChild(defaultLabel);
  defaultField.appendChild(defaultInput);

  defaultGrid.appendChild(defaultExprField);
  defaultGrid.appendChild(defaultField);
  defaultDetails.appendChild(defaultGrid);

  return {
    controls: defaultDetails,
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

var COLUMN_MOVE_ICONS = {
  top: '<svg aria-hidden="true" xmlns="http://www.w3.org/2000/svg" width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="m18 17-6-6-6 6"></path><path d="m18 11-6-6-6 6"></path></svg>',
  up: '<svg aria-hidden="true" xmlns="http://www.w3.org/2000/svg" width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="m18 15-6-6-6 6"></path></svg>',
  down: '<svg aria-hidden="true" xmlns="http://www.w3.org/2000/svg" width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="m6 9 6 6 6-6"></path></svg>',
  bottom:
    '<svg aria-hidden="true" xmlns="http://www.w3.org/2000/svg" width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="m6 7 6 6 6-6"></path><path d="m6 13 6 6 6-6"></path></svg>',
  remove:
    '<svg aria-hidden="true" xmlns="http://www.w3.org/2000/svg" width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M3 6h18"></path><path d="M8 6V4a2 2 0 0 1 2-2h4a2 2 0 0 1 2 2v2"></path><path d="M19 6l-1 14a2 2 0 0 1-2 2H8a2 2 0 0 1-2-2L5 6"></path></svg>',
};

function createSchemaDialogIconButton(prefix, modifier, ariaLabel, title, svg) {
  var button = document.createElement("button");
  button.type = "button";
  button.className = prefix + "-icon-button " + prefix + "-" + modifier;
  button.setAttribute("aria-label", ariaLabel);
  button.title = title;
  button.dataset.defaultTitle = title;
  button.innerHTML = svg;
  return button;
}

function createSchemaDialogMoveControls(prefix) {
  var moveControls = document.createElement("div");
  moveControls.className = prefix + "-move-controls";

  var moveTopButton = createSchemaDialogIconButton(
    prefix,
    "move-top",
    "Move column to top",
    "Move column to top",
    COLUMN_MOVE_ICONS.top,
  );
  var moveUpButton = createSchemaDialogIconButton(
    prefix,
    "move-up",
    "Move column up",
    "Move column up",
    COLUMN_MOVE_ICONS.up,
  );
  var moveDownButton = createSchemaDialogIconButton(
    prefix,
    "move-down",
    "Move column down",
    "Move column down",
    COLUMN_MOVE_ICONS.down,
  );
  var moveBottomButton = createSchemaDialogIconButton(
    prefix,
    "move-bottom",
    "Move column to bottom",
    "Move column to bottom",
    COLUMN_MOVE_ICONS.bottom,
  );

  moveControls.appendChild(moveTopButton);
  moveControls.appendChild(moveUpButton);
  moveControls.appendChild(moveDownButton);
  moveControls.appendChild(moveBottomButton);

  return {
    controls: moveControls,
    topButton: moveTopButton,
    upButton: moveUpButton,
    downButton: moveDownButton,
    bottomButton: moveBottomButton,
  };
}

function createSchemaDialogMoreOptionsButton(prefix, details) {
  var expandButton = document.createElement("button");
  expandButton.type = "button";
  expandButton.className = prefix + "-more-options";
  expandButton.setAttribute("aria-label", "Toggle column settings");
  expandButton.setAttribute("aria-controls", details.id);
  expandButton.setAttribute("aria-expanded", details.hidden ? "false" : "true");
  updateSchemaDialogMoreOptionsButton(expandButton);
  return expandButton;
}

function updateSchemaDialogMoreOptionsButton(button) {
  var isExpanded = button.getAttribute("aria-expanded") === "true";
  button.textContent = isExpanded ? "v Hide options" : "> Advanced options";
  button.title = isExpanded ? "Hide column settings" : "Show column settings";
}

function toggleSchemaDialogMoreOptions(button, details) {
  var isExpanded = button.getAttribute("aria-expanded") === "true";
  details.hidden = isExpanded;
  button.setAttribute("aria-expanded", isExpanded ? "false" : "true");
  updateSchemaDialogMoreOptionsButton(button);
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

function schemaDialogFirstNonPrimaryRow(state, prefix) {
  var rows = schemaDialogRows(state, prefix);
  for (var i = 0; i < rows.length; i += 1) {
    if (!schemaDialogRowIsPrimaryKey(rows[i], prefix)) {
      return rows[i];
    }
  }
  return null;
}

function updateSchemaDialogMoveButtons(state, prefix) {
  if (!state || !state.columnList) {
    return;
  }
  var firstNonPrimary = schemaDialogFirstNonPrimaryRow(state, prefix);
  var rows = schemaDialogRows(state, prefix);
  var hasPrimaryKeys = rows.some(function (row) {
    return schemaDialogRowIsPrimaryKey(row, prefix);
  });
  var primaryKeyMoveTitle = "Primary key columns are always listed first";
  rows.forEach(function (row) {
    var isPrimaryKey = schemaDialogRowIsPrimaryKey(row, prefix);
    var previous = row.previousElementSibling;
    var next = row.nextElementSibling;
    row
      .querySelectorAll("." + prefix + "-move-controls button")
      .forEach(function (button) {
        button.title = button.dataset.defaultTitle || button.title;
        button.disabled = state.isSaving || isPrimaryKey;
        if (isPrimaryKey) {
          button.title = primaryKeyMoveTitle;
        }
      });
    if (!isPrimaryKey) {
      var topButton = row.querySelector("." + prefix + "-move-top");
      var upButton = row.querySelector("." + prefix + "-move-up");
      var downButton = row.querySelector("." + prefix + "-move-down");
      var bottomButton = row.querySelector("." + prefix + "-move-bottom");
      topButton.disabled =
        state.isSaving || !firstNonPrimary || row === firstNonPrimary;
      upButton.disabled =
        state.isSaving ||
        !previous ||
        schemaDialogRowIsPrimaryKey(previous, prefix);
      downButton.disabled = state.isSaving || !next;
      bottomButton.disabled = state.isSaving || !next;
      if (hasPrimaryKeys && row === firstNonPrimary) {
        topButton.title = primaryKeyMoveTitle;
        upButton.title = primaryKeyMoveTitle;
      }
    }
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

function tableCreateCustomColumnTypes() {
  var data = databaseCreateTableData() || {};
  return data.customColumnTypes || [];
}

function tableCreateCustomColumnType(name) {
  var options = tableCreateCustomColumnTypes();
  for (var i = 0; i < options.length; i += 1) {
    if (options[i].name === name) {
      return options[i];
    }
  }
  return null;
}

function tableCreateCustomTypeAppliesToSqliteType(option, sqliteType) {
  return (
    option &&
    option.sqliteTypes &&
    option.sqliteTypes.indexOf(sqliteType) !== -1
  );
}

function tableCreateDialogRows(state) {
  return schemaDialogRows(state, "table-create");
}

function tableCreateRowIsPrimaryKey(row) {
  return schemaDialogRowIsPrimaryKey(row, "table-create");
}

function tableCreateFirstNonPrimaryRow(state) {
  return schemaDialogFirstNonPrimaryRow(state, "table-create");
}

function updateTableCreateMoveButtons(state) {
  updateSchemaDialogMoveButtons(state, "table-create");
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
  var optionElement = document.createElement("option");
  optionElement.value = foreignKeyTargetKey(target);
  optionElement.dataset.fkTable = target.fk_table;
  optionElement.dataset.fkColumn = target.fk_column;
  optionElement.dataset.fkType = target.type;
  optionElement.textContent = foreignKeyTargetLabel(target);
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

  var blankOption = document.createElement("option");
  blankOption.value = "";
  blankOption.textContent = "- no foreign key -";
  select.appendChild(blankOption);

  if (state.foreignKeyTargetsLoading) {
    var loadingOption = document.createElement("option");
    loadingOption.value = "";
    loadingOption.disabled = true;
    loadingOption.textContent = "Loading foreign keys...";
    select.appendChild(loadingOption);
  } else if (state.foreignKeyTargetsError) {
    var errorOption = document.createElement("option");
    errorOption.value = "";
    errorOption.disabled = true;
    errorOption.textContent = "Could not load foreign keys";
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

function syncTableCreateForeignKeyOptions(row, state) {
  syncSchemaDialogForeignKeyOptions(row, state, "table-create", {
    filterByType: false,
  });
}

function syncTableCreateCustomTypeAndForeignKey(row, state) {
  syncSchemaDialogCustomTypeAndForeignKey(row, state, "table-create");
}

function refreshTableCreateForeignKeyControls(state) {
  tableCreateDialogRows(state).forEach(function (row) {
    syncTableCreateForeignKeyOptions(row, state);
    syncTableCreateCustomTypeAndForeignKey(row, state);
  });
}

function updateTableCreateColumnRules(state) {
  normalizeSchemaDialogPrimaryKeyRows(state, "table-create");
  tableCreateDialogRows(state).forEach(function (row) {
    syncTableCreateForeignKeyOptions(row, state);
    syncTableCreateCustomTypeAndForeignKey(row, state);
    syncSchemaDialogDefaultControls(row, "table-create");
  });
  updateTableCreateMoveButtons(state);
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

function tableCreateSaveButtonText(state) {
  if (tableCreateIsDataMode(state)) {
    return state.dataPreviewReady ? "Create table" : "Preview rows";
  }
  return "Create table";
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
  state.dataEditor.hidden = !isDataMode || state.dataPreviewReady;
  state.dataPreview.hidden = !isDataMode || !state.dataPreviewReady;
  state.createFromDataLink.hidden = isDataMode || !tableCreateCanInsertRows();
  state.manualCreateLink.hidden = !isDataMode;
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
  state.cancelButton.disabled = state.isSaving;
  state.saveButton.disabled = state.isSaving;
  state.addColumnButton.disabled = state.isSaving;
  state.cancelButton.textContent =
    tableCreateIsDataMode(state) && state.dataPreviewReady ? "Back" : "Cancel";
  state.saveButton.textContent = state.isSaving
    ? "Creating..."
    : tableCreateSaveButtonText(state);
}

function tableCreateDialogSignature(state) {
  if (!state || !state.form) {
    return "";
  }
  var signature = {
    table: state.tableName.value,
    data: state.dataTextarea ? state.dataTextarea.value : "",
    dataPrimaryKey: state.dataPkSelect
      ? state.dataPkSelect.value
      : TABLE_CREATE_AUTOMATIC_PK,
    m2m: tableCreateM2MSignature(state),
    columns: tableCreateDialogRows(state).map(function (row) {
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
  return (
    !!state &&
    !state.isSaving &&
    tableCreateDialogSignature(state) !== state.initialSignature
  );
}

function clearTableCreateDialogError(state) {
  state.error.hidden = true;
  state.error.textContent = "";
  state.dialog.removeAttribute("aria-describedby");
}

function showTableCreateDialogError(state, message) {
  state.error.hidden = false;
  state.error.textContent = message;
  state.dialog.setAttribute("aria-describedby", "table-create-error");
  state.error.focus();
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
  updateTableCreateMoveButtons(state);
}

function tableCreateSelectTypeValue(select, type) {
  var options = tableCreateColumnTypes();
  populateSqliteColumnTypeSelect(select, type, options);
}

function updateTableCreateCustomColumnTypePlaceholder(select) {
  updateSelectPlaceholder(select, "table-create-input-placeholder");
}

function createTableCustomColumnTypeSelect() {
  var options = tableCreateCustomColumnTypes();
  return createCustomColumnTypeSelect(
    options,
    "table-create-input table-create-custom-column-type",
    "table-create-input-placeholder",
  );
}

function syncTableCreateCustomTypeForSqliteType(row) {
  var typeSelect = row.querySelector(".table-create-column-type");
  var customTypeSelect = row.querySelector(".table-create-custom-column-type");
  if (!typeSelect || !customTypeSelect || !customTypeSelect.value) {
    return;
  }
  var option = tableCreateCustomColumnType(customTypeSelect.value);
  if (!tableCreateCustomTypeAppliesToSqliteType(option, typeSelect.value)) {
    customTypeSelect.value = "";
    updateTableCreateCustomColumnTypePlaceholder(customTypeSelect);
  }
}

function createTableColumnRow(state, column) {
  var index = state.nextColumnIndex;
  state.nextColumnIndex += 1;

  var row = document.createElement("div");
  row.className = "table-create-column-row";

  var main = document.createElement("div");
  main.className = "table-create-column-main";

  var details = document.createElement("div");
  details.className = "table-create-column-details";
  details.id = "table-create-column-details-" + index;
  details.hidden = !(column && column.expanded);

  var expandButton = createSchemaDialogMoreOptionsButton(
    "table-create",
    details,
  );

  var nameId = "table-create-column-name-" + index;
  var nameLabel = document.createElement("label");
  nameLabel.className = "table-create-column-label";
  nameLabel.setAttribute("for", nameId);
  nameLabel.textContent = "Column";

  var nameInput = document.createElement("input");
  nameInput.id = nameId;
  nameInput.className = "table-create-input table-create-column-name";
  nameInput.type = "text";
  nameInput.required = true;
  nameInput.autocomplete = "off";
  nameInput.placeholder = "column name";
  nameInput.value = column && column.name ? column.name : "";

  var typeSelect = document.createElement("select");
  typeSelect.className = "table-create-input table-create-column-type";
  typeSelect.setAttribute("aria-label", "Column type");
  tableCreateSelectTypeValue(typeSelect, column && column.type);

  var customTypeSelect = null;
  var customTypeField = null;
  if (tableCreateCustomColumnTypes().length) {
    var customTypeId = "table-create-column-custom-type-" + index;
    customTypeField = document.createElement("div");
    customTypeField.className =
      "table-create-detail-field table-create-custom-type-field";
    var customTypeLabel = document.createElement("label");
    customTypeLabel.className = "table-create-detail-label";
    customTypeLabel.setAttribute("for", customTypeId);
    customTypeLabel.textContent = "Custom type";
    var customTypeHelpId = "table-create-column-custom-type-help-" + index;
    var customTypeHelp = document.createElement("p");
    customTypeHelp.id = customTypeHelpId;
    customTypeHelp.className = "table-create-detail-help";
    customTypeHelp.textContent =
      "Controls how Datasette displays and edits this column";
    customTypeSelect = createTableCustomColumnTypeSelect();
    customTypeSelect.id = customTypeId;
    customTypeSelect.setAttribute("aria-describedby", customTypeHelpId);
    customTypeSelect.value =
      column && column.customType ? column.customType : "";
    updateTableCreateCustomColumnTypePlaceholder(customTypeSelect);
    customTypeField.appendChild(customTypeLabel);
    customTypeField.appendChild(customTypeHelp);
    customTypeField.appendChild(customTypeSelect);
  }

  var pkLabel = document.createElement("label");
  pkLabel.className = "table-create-detail-check table-create-primary-key";
  var pkInput = document.createElement("input");
  pkInput.type = "checkbox";
  pkInput.className = "table-create-primary-key-input";
  pkInput.checked = !!(column && column.primaryKey);
  var pkText = document.createElement("span");
  var pkStrong = document.createElement("strong");
  pkStrong.textContent = "Primary key";
  pkText.appendChild(pkStrong);
  pkText.appendChild(
    document.createTextNode(" This ID uniquely identifies the record"),
  );
  pkLabel.appendChild(pkInput);
  pkLabel.appendChild(pkText);

  var foreignKeyId = "table-create-column-foreign-key-" + index;
  var foreignKeyHelpId = "table-create-column-foreign-key-help-" + index;
  var foreignKeyField = document.createElement("div");
  foreignKeyField.className =
    "table-create-detail-field table-create-foreign-key-field";
  var foreignKeyLabel = document.createElement("label");
  foreignKeyLabel.className = "table-create-detail-label";
  foreignKeyLabel.setAttribute("for", foreignKeyId);
  foreignKeyLabel.textContent = "Foreign key";
  var foreignKeyHelp = document.createElement("p");
  foreignKeyHelp.id = foreignKeyHelpId;
  foreignKeyHelp.className = "table-create-detail-help";
  foreignKeyHelp.textContent = "Link this column to another table.";
  var foreignKeySelect = document.createElement("select");
  foreignKeySelect.id = foreignKeyId;
  foreignKeySelect.className =
    "table-create-input table-create-foreign-key-target";
  foreignKeySelect.setAttribute("aria-label", "Foreign key target");
  foreignKeySelect.setAttribute("aria-describedby", foreignKeyHelpId);
  foreignKeyField.appendChild(foreignKeyLabel);
  foreignKeyField.appendChild(foreignKeyHelp);
  foreignKeyField.appendChild(foreignKeySelect);

  var notNullLabel = document.createElement("label");
  notNullLabel.className = "table-create-detail-check table-create-not-null";
  var notNullInput = document.createElement("input");
  notNullInput.type = "checkbox";
  notNullInput.className = "table-create-not-null-input";
  notNullInput.checked = !!(column && column.notNull);
  var notNullText = document.createElement("span");
  var notNullStrong = document.createElement("strong");
  notNullStrong.textContent = "Not null";
  notNullText.appendChild(notNullStrong);
  notNullText.appendChild(
    document.createTextNode(" This value cannot be left unset"),
  );
  notNullLabel.appendChild(notNullInput);
  notNullLabel.appendChild(notNullText);

  var defaultControls = createSchemaDialogDefaultControls(
    "table-create",
    index,
    tableCreateDefaultExpressions(),
    {
      defaultValue: column && column.defaultValue,
      defaultExpr: column && column.defaultExpr,
    },
  );

  var moveControls = createSchemaDialogMoveControls("table-create");

  var removeButton = createSchemaDialogIconButton(
    "table-create",
    "remove-column",
    "Remove column",
    "Remove column",
    COLUMN_MOVE_ICONS.remove,
  );

  main.appendChild(nameLabel);
  main.appendChild(nameInput);
  main.appendChild(typeSelect);
  main.appendChild(moveControls.controls);
  main.appendChild(removeButton);
  main.appendChild(expandButton);

  if (customTypeField) {
    details.appendChild(customTypeField);
  }
  details.appendChild(defaultControls.controls);
  details.appendChild(notNullLabel);
  details.appendChild(pkLabel);
  details.appendChild(foreignKeyField);
  row.appendChild(main);
  row.appendChild(details);

  removeButton.addEventListener("click", function () {
    if (state.isSaving) {
      return;
    }
    row.remove();
    clearTableCreateDialogError(state);
    updateTableCreateColumnRules(state);
    var nextInput = state.columnList.querySelector(".table-create-column-name");
    if (nextInput) {
      nextInput.focus();
    } else {
      state.addColumnButton.focus();
    }
  });

  nameInput.addEventListener("input", function () {
    clearTableCreateDialogError(state);
  });
  typeSelect.addEventListener("change", function () {
    clearTableCreateDialogError(state);
    syncTableCreateCustomTypeForSqliteType(row);
    syncTableCreateForeignKeyOptions(row, state);
    syncTableCreateCustomTypeAndForeignKey(row, state);
  });
  if (customTypeSelect) {
    customTypeSelect.addEventListener("change", function () {
      clearTableCreateDialogError(state);
      updateTableCreateCustomColumnTypePlaceholder(customTypeSelect);
      if (customTypeSelect.value) {
        foreignKeySelect.value = "";
        foreignKeySelect.dataset.selectedKey = "";
      }
      var option = tableCreateCustomColumnType(customTypeSelect.value);
      if (
        option &&
        option.fixedSqliteType &&
        tableCreateColumnTypes().indexOf(option.fixedSqliteType) !== -1
      ) {
        typeSelect.value = option.fixedSqliteType;
        syncTableCreateForeignKeyOptions(row, state);
      }
      syncTableCreateCustomTypeAndForeignKey(row, state);
    });
  }
  pkInput.addEventListener("change", function () {
    clearTableCreateDialogError(state);
    updateTableCreateColumnRules(state);
  });
  notNullInput.addEventListener("change", function () {
    clearTableCreateDialogError(state);
  });
  defaultControls.defaultInput.addEventListener("input", function () {
    if (defaultControls.defaultInput.value) {
      defaultControls.defaultExprSelect.value = "";
      syncSchemaDialogDefaultControls(row, "table-create");
    }
    clearTableCreateDialogError(state);
  });
  defaultControls.defaultExprSelect.addEventListener("change", function () {
    if (defaultControls.defaultExprSelect.value) {
      defaultControls.defaultInput.value = "";
    }
    if (
      applyDefaultExpressionColumnType(
        row,
        "table-create",
        tableCreateDefaultExpressions(),
        tableCreateColumnTypes(),
      )
    ) {
      syncTableCreateCustomTypeForSqliteType(row);
      syncTableCreateForeignKeyOptions(row, state);
      syncTableCreateCustomTypeAndForeignKey(row, state);
    }
    syncSchemaDialogDefaultControls(row, "table-create");
    clearTableCreateDialogError(state);
  });
  foreignKeySelect.addEventListener("change", function () {
    clearTableCreateDialogError(state);
    handleSchemaDialogForeignKeyChange(row, state, "table-create", {
      columnTypes: tableCreateColumnTypes(),
      foreignKeyOptions: { filterByType: false },
      matchType: true,
    });
  });

  expandButton.addEventListener("click", function () {
    toggleSchemaDialogMoreOptions(expandButton, details);
  });

  moveControls.topButton.addEventListener("click", function () {
    var first = tableCreateFirstNonPrimaryRow(state);
    if (
      state.isSaving ||
      tableCreateRowIsPrimaryKey(row) ||
      !first ||
      first === row
    ) {
      return;
    }
    state.columnList.insertBefore(row, first);
    clearTableCreateDialogError(state);
    updateTableCreateColumnRules(state);
    row.querySelector(".table-create-column-name").focus();
  });

  moveControls.upButton.addEventListener("click", function () {
    var previous = row.previousElementSibling;
    if (
      state.isSaving ||
      tableCreateRowIsPrimaryKey(row) ||
      !previous ||
      tableCreateRowIsPrimaryKey(previous)
    ) {
      return;
    }
    state.columnList.insertBefore(row, previous);
    clearTableCreateDialogError(state);
    updateTableCreateColumnRules(state);
    row.querySelector(".table-create-column-name").focus();
  });

  moveControls.downButton.addEventListener("click", function () {
    var next = row.nextElementSibling;
    if (state.isSaving || tableCreateRowIsPrimaryKey(row) || !next) {
      return;
    }
    state.columnList.insertBefore(next, row);
    clearTableCreateDialogError(state);
    updateTableCreateColumnRules(state);
    row.querySelector(".table-create-column-name").focus();
  });

  moveControls.bottomButton.addEventListener("click", function () {
    var last = state.columnList.lastElementChild;
    if (
      state.isSaving ||
      tableCreateRowIsPrimaryKey(row) ||
      !last ||
      last === row
    ) {
      return;
    }
    state.columnList.appendChild(row);
    clearTableCreateDialogError(state);
    updateTableCreateColumnRules(state);
    row.querySelector(".table-create-column-name").focus();
  });

  syncSchemaDialogDefaultControls(row, "table-create");
  return row;
}

function addTableCreateColumn(state, column) {
  var row = createTableColumnRow(state, column || { type: "text" });
  state.columnList.appendChild(row);
  updateTableCreateColumnRules(state);
  return row;
}

function resetTableCreateDialog(state) {
  state.mode = "manual";
  state.nextColumnIndex = 0;
  state.tableName.value = "";
  state.dataTextarea.value = "";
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
  clearTableCreateDialogError(state);
  updateTableCreateDialogButtons(state);
  if (state.dataPreviewReady && state.dataPkSelect) {
    state.dataPkSelect.focus();
  } else {
    state.dataTextarea.focus();
  }
}

function showTableCreateManualMode(state) {
  if (!state || state.isSaving) {
    return;
  }
  state.mode = "manual";
  clearTableCreateDialogError(state);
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
  tableCreateDialogRows(state).forEach(function (row) {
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
  tableCreateDialogRows(state).forEach(function (row) {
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
  var supportedTypes = tableCreateColumnTypes();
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
    var option = tableCreateCustomColumnType(assignment.columnType);
    if (!option) {
      return "Unknown custom column type: " + assignment.columnType;
    }
    if (
      !tableCreateCustomTypeAppliesToSqliteType(option, assignment.sqliteType)
    ) {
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

function validateCreateTableDataHeaders(headers) {
  if (!headers.length) {
    throw new Error("No columns found to preview.");
  }
  var seen = {};
  headers.forEach(function (name, index) {
    if (!name) {
      throw new Error("Column header " + (index + 1) + " is blank.");
    }
    if (name.indexOf("\n") !== -1) {
      throw new Error("Column names cannot contain newlines.");
    }
    var key = name.toLowerCase();
    if (seen[key]) {
      throw new Error("Duplicate column name: " + name);
    }
    seen[key] = true;
  });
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
  validateCreateTableDataHeaders(columnNames);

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

function createTableDelimitedValueIsInteger(value) {
  return /^[-+]?\d+$/.test(String(value).trim());
}

function createTableDelimitedValueIsFloat(value) {
  var trimmed = String(value).trim();
  if (!trimmed) {
    return false;
  }
  var numberValue = Number(trimmed);
  return Number.isFinite(numberValue);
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

function coerceCreateTableDelimitedValue(value, type) {
  var trimmed = String(value).trim();
  if (trimmed === "") {
    return type === "integer" || type === "float" ? null : "";
  }
  if (type === "integer") {
    return parseInt(trimmed, 10);
  }
  if (type === "float") {
    return Number(trimmed);
  }
  return value;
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

function parseDelimitedCreateTableRows(text) {
  var delimiter = detectCreateTableDataDelimiter(text);
  var rows = (
    delimiter === null
      ? splitSingleColumnRows(text)
      : splitDelimitedRows(text, delimiter)
  ).filter(function (row) {
    return !bulkInsertDelimitedRowIsBlank(row);
  });
  if (!rows.length) {
    throw new Error("No rows found to preview.");
  }

  var headers = rows[0].map(function (value) {
    return value.trim();
  });
  validateCreateTableDataHeaders(headers);
  var dataRows = rows.slice(1);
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

  var columnTypes = headers.map(function (_name, columnIndex) {
    return inferCreateTableDelimitedColumnType(
      dataRows.map(function (row) {
        return row[columnIndex] || "";
      }),
    );
  });

  return {
    columns: createTableDataColumnObjects(headers),
    rows: dataRows.map(function (row) {
      var rowObject = {};
      headers.forEach(function (name, columnIndex) {
        rowObject[name] = coerceCreateTableDelimitedValue(
          row[columnIndex] || "",
          columnTypes[columnIndex],
        );
      });
      return rowObject;
    }),
  };
}

function parseCreateTableDataRows(text) {
  var trimmed = text.trim();
  if (!trimmed) {
    throw new Error("Paste rows before previewing.");
  }
  if (trimmed[0] === "[" || trimmed[0] === "{") {
    return parseJsonCreateTableRows(trimmed);
  }
  return parseDelimitedCreateTableRows(trimmed);
}

function tableCreateDataRecommendedPrimaryKey(columns, rows) {
  var candidates = [];
  columns.forEach(function (column, columnIndex) {
    var distinctValues = {};
    var maxLength = 0;
    var valid = rows.length > 0;
    rows.forEach(function (row) {
      if (!valid) {
        return;
      }
      var value = row[column.name];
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

function renderTableCreateDataPreview(state, preview) {
  state.dataPreview.textContent = "";

  var summary = document.createElement("p");
  summary.className = "table-create-data-preview-summary";
  summary.textContent =
    "Previewing " +
    preview.rows.length +
    " row" +
    (preview.rows.length === 1 ? "." : "s.");
  state.dataPreview.appendChild(summary);

  var pkField = document.createElement("div");
  pkField.className = "table-create-data-pk-field";
  var pkLabel = document.createElement("label");
  pkLabel.className = "table-create-data-label";
  pkLabel.setAttribute("for", "table-create-data-primary-key");
  pkLabel.textContent = "Primary key";
  var pkSelect = document.createElement("select");
  pkSelect.id = "table-create-data-primary-key";
  pkSelect.className = "table-create-input table-create-data-primary-key";
  var automaticOption = document.createElement("option");
  automaticOption.value = TABLE_CREATE_AUTOMATIC_PK;
  automaticOption.textContent = "Automatic ID column";
  pkSelect.appendChild(automaticOption);
  preview.columns.forEach(function (column) {
    var option = document.createElement("option");
    option.value = column.name;
    option.textContent = column.name;
    pkSelect.appendChild(option);
  });
  pkSelect.value = tableCreateDataRecommendedPrimaryKey(
    preview.columns,
    preview.rows,
  );
  pkSelect.addEventListener("change", function () {
    clearTableCreateDialogError(state);
  });
  state.dataPkSelect = pkSelect;
  pkField.appendChild(pkLabel);
  pkField.appendChild(pkSelect);
  state.dataPreview.appendChild(pkField);

  var tableWrap = document.createElement("div");
  tableWrap.className = "table-create-data-preview-table-wrap";
  var table = document.createElement("table");
  table.className = "table-create-data-preview-table";
  var thead = document.createElement("thead");
  var headerRow = document.createElement("tr");
  preview.columns.forEach(function (column) {
    var th = document.createElement("th");
    th.scope = "col";
    th.textContent = column.name;
    headerRow.appendChild(th);
  });
  thead.appendChild(headerRow);
  table.appendChild(thead);

  var tbody = document.createElement("tbody");
  preview.rows.forEach(function (row) {
    var tr = document.createElement("tr");
    preview.columns.forEach(function (column) {
      var td = document.createElement("td");
      var value = row[column.name];
      td.textContent = bulkInsertPreviewValue(value);
      if (value === null) {
        td.className = "table-create-data-preview-null";
      }
      tr.appendChild(td);
    });
    tbody.appendChild(tr);
  });
  table.appendChild(tbody);
  tableWrap.appendChild(table);
  state.dataPreview.appendChild(tableWrap);
  state.dataPreview.hidden = false;
}

function resetTableCreateDataPreview(state) {
  state.dataPreviewRows = null;
  state.dataPreviewColumns = [];
  state.dataPreviewReady = false;
  state.dataPkSelect = null;
  state.dataPreview.hidden = true;
  state.dataPreview.textContent = "";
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

async function loadTableCreateDataTextFile(state, file) {
  if (!file) {
    return;
  }
  try {
    var text = await readTextFile(file);
    var tableName = tableCreateTableNameFromFileName(file.name);
    if (tableName) {
      state.tableName.value = tableName;
      state.tableName.dispatchEvent(new Event("input", { bubbles: true }));
    }
    state.dataTextarea.value = text;
    state.dataTextarea.dispatchEvent(new Event("input", { bubbles: true }));
    clearTableCreateDialogError(state);
    state.dataTextarea.focus();
  } catch (_error) {
    showTableCreateDialogError(state, "Could not read that text file.");
  }
}

function previewTableCreateDataRows(state) {
  clearTableCreateDialogError(state);
  resetTableCreateDataPreview(state);
  try {
    var preview = parseCreateTableDataRows(state.dataTextarea.value);
    state.dataPreviewRows = preview.rows;
    state.dataPreviewColumns = preview.columns;
    state.dataPreviewReady = true;
    renderTableCreateDataPreview(state, preview);
    updateTableCreateDialogButtons(state);
  } catch (error) {
    showTableCreateDialogError(
      state,
      error.message || "Could not preview rows.",
    );
    updateTableCreateDialogButtons(state);
  }
}

function collectTableCreateDataPayload(state) {
  var payload = {
    table: state.tableName.value.trim(),
    rows: state.dataPreviewRows || [],
  };
  var primaryKey = state.dataPkSelect
    ? state.dataPkSelect.value
    : TABLE_CREATE_AUTOMATIC_PK;
  payload.pk =
    primaryKey === TABLE_CREATE_AUTOMATIC_PK ? "id" : primaryKey || undefined;
  return payload;
}

function validateTableCreateDataPayload(payload, state) {
  var tableNameError = validateTableCreateTableName(payload.table);
  if (tableNameError) {
    return tableNameError;
  }
  if (!payload.rows.length) {
    return "No rows found to create.";
  }
  if (
    state.dataPkSelect &&
    state.dataPkSelect.value === TABLE_CREATE_AUTOMATIC_PK &&
    payload.rows.some(function (row) {
      return Object.prototype.hasOwnProperty.call(row, "id");
    })
  ) {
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

function tableCreateSetColumnTypeUrl(responseData, payload) {
  var tableUrl =
    responseData.table_url ||
    fallbackTableUrl(responseData.table || payload.table);
  if (!tableUrl) {
    return null;
  }
  var url = new URL(tableUrl, location.href);
  url.hash = "";
  url.search = "";
  url.pathname = url.pathname.replace(/\/$/, "") + "/-/set-column-type";
  return url.toString();
}

async function assignTableCreateColumnTypes(
  responseData,
  payload,
  assignments,
) {
  if (!assignments.length) {
    return;
  }
  var url = tableCreateSetColumnTypeUrl(responseData, payload);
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
        column_type: {
          type: assignment.columnType,
        },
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
        "Created table, but could not set custom type for " +
          assignment.column +
          ": " +
          error.message,
      );
    }
  }
}

async function createTableFromDataPreview(state) {
  var data = databaseCreateTableData();
  if (!data || !data.path) {
    showTableCreateDialogError(state, "Could not find the create table URL.");
    return;
  }
  var payload = collectTableCreateDataPayload(state);
  var validationError = validateTableCreateDataPayload(payload, state);
  if (validationError) {
    showTableCreateDialogError(state, validationError);
    return;
  }
  clearTableCreateDialogError(state);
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
    showTableCreateDialogError(
      state,
      error.message || "Could not create table",
    );
  }
}

async function saveTableCreateDialog(state) {
  if (state.isSaving) {
    return;
  }
  var data = databaseCreateTableData();
  if (!data || !data.path) {
    showTableCreateDialogError(state, "Could not find the create table URL.");
    return;
  }
  if (tableCreateIsDataMode(state)) {
    if (!state.dataPreviewReady) {
      previewTableCreateDataRows(state);
    } else {
      await createTableFromDataPreview(state);
    }
    return;
  }
  clearTableCreateDialogError(state);
  var payload = collectTableCreatePayload(state);
  var columnTypeAssignments = collectTableCreateColumnTypeAssignments(state);
  var validationError = validateTableCreatePayload(payload);
  if (validationError) {
    showTableCreateDialogError(state, validationError);
    return;
  }
  var columnTypeValidationError = validateTableCreateColumnTypeAssignments(
    columnTypeAssignments,
  );
  if (columnTypeValidationError) {
    showTableCreateDialogError(state, columnTypeValidationError);
    return;
  }
  if (m2mSchemaInlineFormHasChoice(state)) {
    // A relationship that was chosen but not added yet
    if (!stageTableCreateM2M(state)) {
      return;
    }
  }
  var m2mValidationError = validateTableCreateM2M(state, payload);
  if (m2mValidationError) {
    showTableCreateDialogError(state, m2mValidationError);
    return;
  }
  if (state.m2mStaged.length) {
    payload.m2m = tableCreateM2MPlan(state).map(function (planned) {
      return planned.request;
    });
  }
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
    await assignTableCreateColumnTypes(
      responseData,
      payload,
      columnTypeAssignments,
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
    showTableCreateDialogError(
      state,
      error.message || "Could not create table",
    );
  }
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

function confirmDiscardTableCreateChanges(state) {
  if (!tableCreateDialogHasChanges(state)) {
    return true;
  }
  return confirmDiscardInDialog("Discard this new table?");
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
        <div class="table-create-field">
          <label class="table-create-label" for="table-create-name">Table name</label>
          <input class="table-create-input table-create-table-name" id="table-create-name" type="text" name="table" required autocomplete="off">
        </div>
        <div class="table-create-columns">
          <div class="table-create-column-headings" aria-hidden="true">
            <span>Column</span>
            <span>Type</span>
            <span>Move</span>
            <span></span>
          </div>
          <div class="table-create-column-list"></div>
          <button type="button" class="table-create-add-column"><svg aria-hidden="true" xmlns="http://www.w3.org/2000/svg" width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M5 12h14"></path><path d="M12 5v14"></path></svg><span>Add column</span></button>
        </div>
        <div class="table-create-data" hidden>
          <div class="table-create-data-editor">
            <p class="table-create-data-note"><label for="table-create-data-textarea">Paste TSV, CSV, or JSON</label>. You can also <button type="button" class="button-as-link table-create-data-open-file">open a file</button> or drop it onto this textarea</p>
            <input class="table-create-data-file-input" type="file" accept=".csv,.tsv,.json,.txt,text/csv,text/tab-separated-values,application/json,text/plain" hidden>
            <textarea class="table-create-input table-create-data-textarea" id="table-create-data-textarea" name="_create_rows" rows="12" spellcheck="false"></textarea>
          </div>
          <div class="table-create-data-preview" hidden></div>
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

  tableCreateDialogState = {
    modal: modal,
    dialog: dialog,
    form: dialog.querySelector(".table-create-form"),
    title: dialog.querySelector(".modal-title"),
    error: dialog.querySelector(".table-create-error"),
    fields: dialog.querySelector(".table-create-fields"),
    tableName: dialog.querySelector(".table-create-table-name"),
    columnsPanel: dialog.querySelector(".table-create-columns"),
    columnList: dialog.querySelector(".table-create-column-list"),
    addColumnButton: dialog.querySelector(".table-create-add-column"),
    dataPanel: dialog.querySelector(".table-create-data"),
    dataEditor: dialog.querySelector(".table-create-data-editor"),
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
    dataPreviewRows: null,
    dataPreviewColumns: [],
    dataPreviewReady: false,
    dataPkSelect: null,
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

  createM2MSection.addButton.addEventListener("click", function () {
    showTableCreateM2MForm(tableCreateDialogState);
  });

  tableCreateDialogState.form.addEventListener("submit", function (ev) {
    ev.preventDefault();
    saveTableCreateDialog(tableCreateDialogState);
  });

  tableCreateDialogState.addColumnButton.addEventListener("click", function () {
    if (tableCreateDialogState.isSaving) {
      return;
    }
    var row = addTableCreateColumn(tableCreateDialogState, { type: "text" });
    clearTableCreateDialogError(tableCreateDialogState);
    row.querySelector(".table-create-column-name").focus();
  });

  tableCreateDialogState.cancelButton.addEventListener("click", function () {
    if (
      tableCreateIsDataMode(tableCreateDialogState) &&
      tableCreateDialogState.dataPreviewReady &&
      !tableCreateDialogState.isSaving
    ) {
      resetTableCreateDataPreview(tableCreateDialogState);
      updateTableCreateDialogButtons(tableCreateDialogState);
      tableCreateDialogState.dataTextarea.focus();
      return;
    }
    modal.requestClose("cancel");
  });

  tableCreateDialogState.createFromDataLink.addEventListener(
    "click",
    function (ev) {
      ev.preventDefault();
      showTableCreateDataMode(tableCreateDialogState);
    },
  );

  tableCreateDialogState.manualCreateLink.addEventListener(
    "click",
    function (ev) {
      ev.preventDefault();
      showTableCreateManualMode(tableCreateDialogState);
    },
  );

  tableCreateDialogState.tableName.addEventListener("input", function () {
    clearTableCreateDialogError(tableCreateDialogState);
    // Junction table names follow the table name
    renderTableCreateM2M(tableCreateDialogState);
    if (tableCreateDialogState.m2mForm) {
      tableCreateDialogState.m2mForm.populate();
    }
  });

  tableCreateDialogState.dataOpenFileButton.addEventListener(
    "click",
    function () {
      tableCreateDialogState.dataFileInput.click();
    },
  );

  tableCreateDialogState.dataFileInput.addEventListener(
    "change",
    async function (ev) {
      var files = ev.target.files;
      await loadTableCreateDataTextFile(
        tableCreateDialogState,
        files && files.length ? files[0] : null,
      );
      ev.target.value = "";
    },
  );

  tableCreateDialogState.dataTextarea.addEventListener(
    "dragenter",
    function (ev) {
      ev.preventDefault();
      tableCreateDialogState.dataTextarea.classList.add(
        "table-create-data-drop-target",
      );
    },
  );

  tableCreateDialogState.dataTextarea.addEventListener(
    "dragover",
    function (ev) {
      ev.preventDefault();
      tableCreateDialogState.dataTextarea.classList.add(
        "table-create-data-drop-target",
      );
    },
  );

  tableCreateDialogState.dataTextarea.addEventListener(
    "dragleave",
    function () {
      tableCreateDialogState.dataTextarea.classList.remove(
        "table-create-data-drop-target",
      );
    },
  );

  tableCreateDialogState.dataTextarea.addEventListener(
    "drop",
    async function (ev) {
      ev.preventDefault();
      tableCreateDialogState.dataTextarea.classList.remove(
        "table-create-data-drop-target",
      );
      var files = ev.dataTransfer && ev.dataTransfer.files;
      if (!files || !files.length) {
        return;
      }
      await loadTableCreateDataTextFile(tableCreateDialogState, files[0]);
    },
  );

  tableCreateDialogState.dataTextarea.addEventListener("dragend", function () {
    tableCreateDialogState.dataTextarea.classList.remove(
      "table-create-data-drop-target",
    );
  });

  tableCreateDialogState.dataTextarea.addEventListener("input", function () {
    resetTableCreateDataPreview(tableCreateDialogState);
    clearTableCreateDialogError(tableCreateDialogState);
    updateTableCreateDialogButtons(tableCreateDialogState);
  });

  modal.beforeClose = function (source) {
    return confirmDiscardTableCreateChanges(tableCreateDialogState);
  };

  dialog.addEventListener("close", function () {
    var state = tableCreateDialogState;
    clearTableCreateDialogError(state);
    setTableCreateDialogSaving(state, false);
  });

  return tableCreateDialogState;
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

  var menu = button.closest("details");
  if (menu) {
    menu.open = false;
  }
  state.manager = manager;

  state.title.textContent = "Create a table in " + data.databaseName;
  clearTableCreateDialogError(state);
  resetTableCreateDialog(state);
  loadTableCreateForeignKeyTargets(state).then(function () {
    if (state.m2mForm) {
      state.m2mForm.populate();
    }
  });
  state.modal.show({ returnFocusTo: button });
  state.tableName.focus();
}

function setRowDeleteDialogBusy(state, isBusy) {
  state.isBusy = isBusy;
  state.modal.busy = isBusy;
  state.confirmButton.disabled = isBusy;
  state.cancelButton.disabled = isBusy;
  if (isBusy) {
    state.confirmButton.textContent = "Deleting...";
  } else {
    updateRowDeleteConfirmLabel(state);
  }
}

function clearRowDeleteDialogError(state) {
  state.error.hidden = true;
  state.error.textContent = "";
}

function showRowDeleteDialogError(state, message) {
  state.error.hidden = false;
  state.error.textContent = message;
  // It is at the end of the scrolling body, which may be out of view
  if (state.error.scrollIntoView) {
    state.error.scrollIntoView({ block: "nearest" });
  }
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

function insertedRowStatusMessage(rowId, rowLabel) {
  var message = "Inserted row " + rowId;
  if (rowLabel && rowLabel !== rowId) {
    message += " (" + rowLabel + ")";
  }
  return message + ".";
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

function tableInsertData() {
  return tablePageData().insertRow;
}

function tableAlterData() {
  return tablePageData().alterTable;
}

function tableAlterColumnTypes() {
  var data = tableAlterData() || {};
  return data.columnTypes && data.columnTypes.length
    ? data.columnTypes
    : ["text", "integer", "float", "blob"];
}

function tableAlterDefaultExpressions() {
  var data = tableAlterData() || {};
  return data.defaultExpressions || [];
}

function tableAlterForeignKeyTargetsUrl() {
  var data = tableAlterData() || {};
  return data.foreignKeyTargetsPath || null;
}

function tableAlterCustomColumnTypes() {
  var data = tableAlterData() || {};
  return data.customColumnTypes || [];
}

function tableAlterCustomColumnType(name) {
  var options = tableAlterCustomColumnTypes();
  for (var i = 0; i < options.length; i += 1) {
    if (options[i].name === name) {
      return options[i];
    }
  }
  return null;
}

function tableAlterCustomTypeAppliesToSqliteType(option, sqliteType) {
  return (
    option &&
    option.sqliteTypes &&
    option.sqliteTypes.indexOf(sqliteType) !== -1
  );
}

function tableAlterDialogRows(state) {
  return schemaDialogRows(state, "table-alter");
}

function syncTableAlterForeignKeyOptions(row, state) {
  syncSchemaDialogForeignKeyOptions(row, state, "table-alter", {
    filterByType: false,
  });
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
    columns: tableAlterDialogRows(state).map(tableAlterRowSignature),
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

function tableAlterRowIsPrimaryKey(row) {
  return schemaDialogRowIsPrimaryKey(row, "table-alter");
}

function tableAlterFirstNonPrimaryRow(state) {
  return schemaDialogFirstNonPrimaryRow(state, "table-alter");
}

function updateTableAlterMoveButtons(state) {
  updateSchemaDialogMoveButtons(state, "table-alter");
}

function normalizeTableAlterPrimaryKeyRows(state) {
  normalizeSchemaDialogPrimaryKeyRows(state, "table-alter");
}

function clearTableAlterDialogError(state) {
  state.error.hidden = true;
  state.error.textContent = "";
  state.dialog.removeAttribute("aria-describedby");
}

function showTableAlterDialogError(state, message) {
  state.error.hidden = false;
  state.error.textContent = message;
  state.dialog.setAttribute("aria-describedby", "table-alter-error");
  state.error.focus();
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
  updateTableAlterMoveButtons(state);
  updateTableAlterSaveButtonState(state);
}

function tableAlterSaveButtonText(state) {
  return state && state.mode === "review" ? "Apply changes" : "Review changes";
}

function tableAlterSelectTypeValue(select, type) {
  var options = tableAlterColumnTypes();
  populateSqliteColumnTypeSelect(select, type, options);
}

function updateTableAlterCustomColumnTypePlaceholder(select) {
  updateSelectPlaceholder(select, "table-alter-input-placeholder");
}

function createTableAlterCustomColumnTypeSelect() {
  var options = tableAlterCustomColumnTypes();
  return createCustomColumnTypeSelect(
    options,
    "table-alter-input table-alter-custom-column-type",
    "table-alter-input-placeholder",
  );
}

function syncTableAlterCustomTypeForSqliteType(row) {
  var typeSelect = row.querySelector(".table-alter-column-type");
  var customTypeSelect = row.querySelector(".table-alter-custom-column-type");
  if (!typeSelect || !customTypeSelect || !customTypeSelect.value) {
    return;
  }
  var option = tableAlterCustomColumnType(customTypeSelect.value);
  if (!tableAlterCustomTypeAppliesToSqliteType(option, typeSelect.value)) {
    customTypeSelect.value = "";
    updateTableAlterCustomColumnTypePlaceholder(customTypeSelect);
  }
}

function createTableAlterColumnRow(state, column) {
  var index = state.nextColumnIndex;
  state.nextColumnIndex += 1;
  var existing = !!(column && column.existing);
  var originalName = existing ? column.name || "" : "";
  var originalCustomType =
    existing && column.column_type ? column.column_type.type || "" : "";
  var originalDefaultExpr =
    existing && column.has_default && column.default_expr
      ? column.default_expr
      : "";
  var originalDefault =
    existing &&
    column.has_default &&
    !originalDefaultExpr &&
    column.default !== null
      ? String(column.default)
      : "";
  var originalForeignKey =
    existing && column.foreign_key
      ? foreignKeyTargetKey(column.foreign_key)
      : "";

  var row = document.createElement("div");
  row.className = "table-alter-column-row";
  row.dataset.existing = existing ? "1" : "0";
  row.dataset.originalName = originalName;
  row.dataset.originalType = existing ? column.type || "text" : "";
  row.dataset.originalNotNull = existing && column.notnull ? "1" : "0";
  row.dataset.originalHasDefault = existing && column.has_default ? "1" : "0";
  row.dataset.originalDefault = originalDefault;
  row.dataset.originalDefaultExpr = originalDefaultExpr;
  row.dataset.originalPk = existing && column.is_pk ? "1" : "0";
  row.dataset.originalCustomType = originalCustomType;
  row.dataset.originalForeignKey = originalForeignKey;

  var main = document.createElement("div");
  main.className = "table-alter-column-main";

  var details = document.createElement("div");
  details.className = "table-alter-column-details";
  details.id = "table-alter-column-details-" + index;
  details.hidden = !(column && column.expanded);

  var expandButton = createSchemaDialogMoreOptionsButton(
    "table-alter",
    details,
  );

  var nameId = "table-alter-column-name-" + index;
  var nameLabel = document.createElement("label");
  nameLabel.className = "table-alter-column-label";
  nameLabel.setAttribute("for", nameId);
  nameLabel.textContent = "Column";

  var nameInput = document.createElement("input");
  nameInput.id = nameId;
  nameInput.className = "table-alter-input table-alter-column-name";
  nameInput.type = "text";
  nameInput.required = true;
  nameInput.autocomplete = "off";
  nameInput.placeholder = "column name";
  nameInput.value = column && column.name ? column.name : "";

  var typeSelect = document.createElement("select");
  typeSelect.className = "table-alter-input table-alter-column-type";
  typeSelect.setAttribute("aria-label", "Column type");
  tableAlterSelectTypeValue(typeSelect, column && column.type);

  var customTypeSelect = null;
  var customTypeField = null;
  if (tableAlterCustomColumnTypes().length) {
    var customTypeId = "table-alter-column-custom-type-" + index;
    customTypeField = document.createElement("div");
    customTypeField.className =
      "table-alter-detail-field table-alter-custom-type-field";
    var customTypeLabel = document.createElement("label");
    customTypeLabel.className = "table-alter-detail-label";
    customTypeLabel.setAttribute("for", customTypeId);
    customTypeLabel.textContent = "Custom type";
    var customTypeHelpId = "table-alter-column-custom-type-help-" + index;
    var customTypeHelp = document.createElement("p");
    customTypeHelp.id = customTypeHelpId;
    customTypeHelp.className = "table-alter-detail-help";
    customTypeHelp.textContent =
      "Controls how Datasette displays and edits this column";
    customTypeSelect = createTableAlterCustomColumnTypeSelect();
    customTypeSelect.id = customTypeId;
    customTypeSelect.setAttribute("aria-describedby", customTypeHelpId);
    customTypeSelect.value = originalCustomType;
    updateTableAlterCustomColumnTypePlaceholder(customTypeSelect);
    customTypeField.appendChild(customTypeLabel);
    customTypeField.appendChild(customTypeHelp);
    customTypeField.appendChild(customTypeSelect);
  }

  var notNullLabel = document.createElement("label");
  notNullLabel.className = "table-alter-detail-check table-alter-not-null";
  var notNullInput = document.createElement("input");
  notNullInput.type = "checkbox";
  notNullInput.className = "table-alter-not-null-input";
  notNullInput.checked = !!(column && column.notnull);
  var notNullText = document.createElement("span");
  var notNullStrong = document.createElement("strong");
  notNullStrong.textContent = "Not null";
  notNullText.appendChild(notNullStrong);
  notNullText.appendChild(
    document.createTextNode(" This value cannot be left unset"),
  );
  notNullLabel.appendChild(notNullInput);
  notNullLabel.appendChild(notNullText);

  var defaultControls = createSchemaDialogDefaultControls(
    "table-alter",
    index,
    tableAlterDefaultExpressions(),
    {
      defaultValue: originalDefault,
      defaultExpr: originalDefaultExpr,
    },
  );
  var defaultInput = defaultControls.defaultInput;
  var defaultExprSelect = defaultControls.defaultExprSelect;

  var foreignKeyId = "table-alter-column-foreign-key-" + index;
  var foreignKeyHelpId = "table-alter-column-foreign-key-help-" + index;
  var foreignKeyField = document.createElement("div");
  foreignKeyField.className =
    "table-alter-detail-field table-alter-foreign-key-field";
  var foreignKeyLabel = document.createElement("label");
  foreignKeyLabel.className = "table-alter-detail-label";
  foreignKeyLabel.setAttribute("for", foreignKeyId);
  foreignKeyLabel.textContent = "Foreign key";
  var foreignKeyHelp = document.createElement("p");
  foreignKeyHelp.id = foreignKeyHelpId;
  foreignKeyHelp.className = "table-alter-detail-help";
  foreignKeyHelp.textContent = "Link this column to another table.";
  var foreignKeySelect = document.createElement("select");
  foreignKeySelect.id = foreignKeyId;
  foreignKeySelect.className =
    "table-alter-input table-alter-foreign-key-target";
  foreignKeySelect.setAttribute("aria-label", "Foreign key target");
  foreignKeySelect.setAttribute("aria-describedby", foreignKeyHelpId);
  foreignKeySelect.dataset.selectedKey = originalForeignKey;
  if (column && column.foreign_key) {
    foreignKeySelect.dataset.currentFkTable = column.foreign_key.fk_table;
    foreignKeySelect.dataset.currentFkColumn = column.foreign_key.fk_column;
    appendForeignKeyTargetOption(foreignKeySelect, {
      fk_table: column.foreign_key.fk_table,
      fk_column: column.foreign_key.fk_column,
      type: column.type || "text",
    });
    foreignKeySelect.value = originalForeignKey;
  }
  foreignKeyField.appendChild(foreignKeyLabel);
  foreignKeyField.appendChild(foreignKeyHelp);
  foreignKeyField.appendChild(foreignKeySelect);

  var pkLabel = document.createElement("label");
  pkLabel.className = "table-alter-detail-check table-alter-primary-key";
  var pkInput = document.createElement("input");
  pkInput.type = "checkbox";
  pkInput.className = "table-alter-primary-key-input";
  pkInput.checked = !!(column && column.is_pk);
  var pkText = document.createElement("span");
  var pkStrong = document.createElement("strong");
  pkStrong.textContent = "Primary key";
  pkText.appendChild(pkStrong);
  pkText.appendChild(
    document.createTextNode(" This ID uniquely identifies the record"),
  );
  pkLabel.appendChild(pkInput);
  pkLabel.appendChild(pkText);

  var moveControls = createSchemaDialogMoveControls("table-alter");

  var removeButton = createSchemaDialogIconButton(
    "table-alter",
    "remove-column",
    existing ? "Drop column" : "Remove column",
    existing ? "Drop column" : "Remove column",
    COLUMN_MOVE_ICONS.remove,
  );
  main.appendChild(nameLabel);
  main.appendChild(nameInput);
  main.appendChild(typeSelect);
  main.appendChild(moveControls.controls);
  main.appendChild(removeButton);
  main.appendChild(expandButton);

  if (customTypeField) {
    details.appendChild(customTypeField);
  }
  details.appendChild(defaultControls.controls);
  details.appendChild(notNullLabel);
  details.appendChild(pkLabel);
  details.appendChild(foreignKeyField);
  row.appendChild(main);
  row.appendChild(details);

  var controls = [
    nameInput,
    typeSelect,
    notNullInput,
    defaultInput,
    defaultExprSelect,
    pkInput,
    foreignKeySelect,
  ];
  if (customTypeSelect) {
    controls.push(customTypeSelect);
  }
  controls.forEach(function (control) {
    control.addEventListener("input", function () {
      clearTableAlterDialogError(state);
      updateTableAlterSaveButtonState(state);
    });
    control.addEventListener("change", function () {
      clearTableAlterDialogError(state);
      updateTableAlterSaveButtonState(state);
    });
  });

  defaultInput.addEventListener("input", function () {
    if (defaultInput.value) {
      defaultExprSelect.value = "";
      syncSchemaDialogDefaultControls(row, "table-alter");
    }
    updateTableAlterSaveButtonState(state);
  });
  defaultExprSelect.addEventListener("change", function () {
    if (defaultExprSelect.value) {
      defaultInput.value = "";
    }
    if (
      applyDefaultExpressionColumnType(
        row,
        "table-alter",
        tableAlterDefaultExpressions(),
        tableAlterColumnTypes(),
      )
    ) {
      syncTableAlterCustomTypeForSqliteType(row);
      syncTableAlterForeignKeyOptions(row, state);
      syncSchemaDialogCustomTypeAndForeignKey(row, state, "table-alter");
    }
    syncSchemaDialogDefaultControls(row, "table-alter");
    updateTableAlterSaveButtonState(state);
  });
  pkInput.addEventListener("change", function () {
    normalizeTableAlterPrimaryKeyRows(state);
    updateTableAlterMoveButtons(state);
    updateTableAlterSaveButtonState(state);
  });

  expandButton.addEventListener("click", function () {
    toggleSchemaDialogMoreOptions(expandButton, details);
  });

  typeSelect.addEventListener("change", function () {
    syncTableAlterCustomTypeForSqliteType(row);
    syncTableAlterForeignKeyOptions(row, state);
    syncSchemaDialogCustomTypeAndForeignKey(row, state, "table-alter");
    updateTableAlterSaveButtonState(state);
  });
  if (customTypeSelect) {
    customTypeSelect.addEventListener("change", function () {
      updateTableAlterCustomColumnTypePlaceholder(customTypeSelect);
      var option = tableAlterCustomColumnType(customTypeSelect.value);
      if (
        option &&
        option.fixedSqliteType &&
        tableAlterColumnTypes().indexOf(option.fixedSqliteType) !== -1
      ) {
        typeSelect.value = option.fixedSqliteType;
        syncTableAlterForeignKeyOptions(row, state);
      }
      syncSchemaDialogCustomTypeAndForeignKey(row, state, "table-alter");
      updateTableAlterSaveButtonState(state);
    });
  }
  foreignKeySelect.addEventListener("change", function () {
    handleSchemaDialogForeignKeyChange(row, state, "table-alter", {
      columnTypes: tableAlterColumnTypes(),
      foreignKeyOptions: { filterByType: false },
      matchType: true,
    });
    updateTableAlterSaveButtonState(state);
  });

  moveControls.topButton.addEventListener("click", function () {
    var first = tableAlterFirstNonPrimaryRow(state);
    if (
      state.isSaving ||
      tableAlterRowIsPrimaryKey(row) ||
      !first ||
      first === row
    ) {
      return;
    }
    state.columnList.insertBefore(row, first);
    clearTableAlterDialogError(state);
    updateTableAlterMoveButtons(state);
    updateTableAlterSaveButtonState(state);
    row.querySelector(".table-alter-column-name").focus();
  });

  moveControls.upButton.addEventListener("click", function () {
    var previous = row.previousElementSibling;
    if (
      state.isSaving ||
      tableAlterRowIsPrimaryKey(row) ||
      !previous ||
      tableAlterRowIsPrimaryKey(previous)
    ) {
      return;
    }
    state.columnList.insertBefore(row, previous);
    clearTableAlterDialogError(state);
    updateTableAlterMoveButtons(state);
    updateTableAlterSaveButtonState(state);
    row.querySelector(".table-alter-column-name").focus();
  });

  moveControls.downButton.addEventListener("click", function () {
    var next = row.nextElementSibling;
    if (state.isSaving || tableAlterRowIsPrimaryKey(row) || !next) {
      return;
    }
    state.columnList.insertBefore(next, row);
    clearTableAlterDialogError(state);
    updateTableAlterMoveButtons(state);
    updateTableAlterSaveButtonState(state);
    row.querySelector(".table-alter-column-name").focus();
  });

  moveControls.bottomButton.addEventListener("click", function () {
    var last = state.columnList.lastElementChild;
    if (
      state.isSaving ||
      tableAlterRowIsPrimaryKey(row) ||
      !last ||
      last === row
    ) {
      return;
    }
    state.columnList.appendChild(row);
    clearTableAlterDialogError(state);
    updateTableAlterMoveButtons(state);
    updateTableAlterSaveButtonState(state);
    row.querySelector(".table-alter-column-name").focus();
  });

  removeButton.addEventListener("click", function () {
    if (state.isSaving) {
      return;
    }
    if (row.dataset.existing === "1") {
      state.deletedColumns.push(row.dataset.originalName);
    }
    row.remove();
    clearTableAlterDialogError(state);
    updateTableAlterMoveButtons(state);
    updateTableAlterSaveButtonState(state);
    var nextInput = state.columnList.querySelector(".table-alter-column-name");
    if (nextInput) {
      nextInput.focus();
    } else {
      state.addColumnButton.focus();
    }
  });

  syncSchemaDialogDefaultControls(row, "table-alter");
  syncTableAlterForeignKeyOptions(row, state);
  syncSchemaDialogCustomTypeAndForeignKey(row, state, "table-alter");
  return row;
}

function addTableAlterColumn(state, column) {
  var row = createTableAlterColumnRow(state, column || { type: "text" });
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
  normalizeTableAlterPrimaryKeyRows(state);
  state.initialSignature = tableAlterDialogSignature(state);
  showTableAlterEditor(state);
}

function collectTableAlterRows(state) {
  return tableAlterDialogRows(state).map(function (row) {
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
  var supportedTypes = tableAlterColumnTypes();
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
      var option = tableAlterCustomColumnType(row.customType);
      if (!option) {
        return "Unknown custom column type: " + row.customType;
      }
      if (!tableAlterCustomTypeAppliesToSqliteType(option, row.type)) {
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
  if (!tableAlterCustomColumnTypes().length) {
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
      return;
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
  });

  state.deletedColumns.forEach(function (name) {
    operations.push({ op: "drop_column", args: { name: name } });
  });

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

function tableAlterQuotedName(name) {
  return '"' + name + '"';
}

function tableAlterReadableDefaultExpression(value) {
  return defaultExpressionLabelForValue(tableAlterDefaultExpressions(), value);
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
    var addDetails = ["as " + args.type];
    if (args.not_null) {
      addDetails.push("with values required");
    }
    if (args.default_expr) {
      addDetails.push(
        "defaulting to " +
          tableAlterReadableDefaultExpression(args.default_expr),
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
  return {
    text: "Run " + operation.op + ".",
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
      var name = document.createElement("code");
      name.className = "table-alter-review-name";
      name.textContent = part.slice(1, -1);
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

async function assignTableAlterColumnTypes(assignments, tableUrl) {
  if (!assignments.length) {
    return;
  }
  var url = tableAlterSetColumnTypeUrl(tableUrl);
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
        "Saved schema changes, but could not set custom type for " +
          assignment.column +
          ": " +
          error.message,
      );
    }
  }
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
  updateTableAlterMoveButtons(state);
  updateTableAlterSaveButtonState(state);
}

// Dropping is confirmed in the dialog itself, because embedded browsers can
// silently dismiss native prompts
function showTableAlterDropConfirmation(state) {
  var data = tableAlterData();
  if (state.isSaving || !data || !data.dropPath) {
    return;
  }
  clearTableAlterDialogError(state);
  state.mode = "drop";
  state.reviewResult = null;
  state.fields.hidden = true;
  state.review.hidden = false;
  state.review.textContent = "";
  state.backButton.hidden = false;
  state.dropButton.hidden = true;
  state.saveButton.hidden = true;
  state.dropConfirmButton.hidden = false;

  var heading = document.createElement("h3");
  heading.className = "table-alter-review-title";
  heading.tabIndex = -1;
  heading.textContent = "Drop table";
  state.review.appendChild(heading);

  var warning = document.createElement("p");
  warning.className = "table-alter-review-warning";
  warning.setAttribute("role", "alert");
  warning.textContent =
    'Permanently delete the table "' +
    data.tableName +
    '"? This will delete all of its data and cannot be undone.';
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

  var heading = document.createElement("h3");
  heading.className = "table-alter-review-title";
  heading.tabIndex = -1;
  heading.textContent = "Review changes";
  state.review.appendChild(heading);

  var m2m = result.m2m || { additions: [], removals: [] };
  var hasM2M = m2m.additions.length + m2m.removals.length > 0;
  var intro = document.createElement("p");
  intro.className = "table-alter-review-intro";
  intro.textContent = hasM2M
    ? "These changes will be applied together. If one of them fails, none of them are."
    : "These changes will be applied to the table.";
  state.review.appendChild(intro);

  var warnings = [];
  if (tableAlterReviewHasDamagingItems(items)) {
    warnings.push("Warning: data in dropped columns will be permanently lost.");
  }
  if (m2m.removals.length) {
    warnings.push(
      (warnings.length ? "" : "Warning: ") +
        "Removing a relationship drops its junction table and deletes its links, which cannot be undone. Tick the box under each one to confirm it.",
    );
  }
  if (warnings.length) {
    var warning = document.createElement("p");
    warning.className = "table-alter-review-warning";
    warning.setAttribute("role", "alert");
    warning.textContent = warnings.join(" ");
    state.review.appendChild(warning);
  }

  var list = document.createElement("ol");
  list.className = "table-alter-review-list";
  items.forEach(function (item) {
    var listItem = document.createElement("li");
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
    showTableAlterDialogError(state, "Could not find the reviewed changes.");
    return;
  }
  var data = tableAlterData();
  if (!data || !data.path) {
    showTableAlterDialogError(state, "Could not find the alter table URL.");
    return;
  }
  clearTableAlterDialogError(state);
  if (result.error) {
    showTableAlterDialogError(state, result.error);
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
    await assignTableAlterColumnTypes(
      result.columnTypeAssignments || [],
      tableUrl,
    );
    state.modal.close({ restoreFocus: false });
    if (tableAlterResultRenamesTable(result) && tableUrl) {
      window.location.href = tableUrl;
    } else {
      location.reload();
    }
  } catch (error) {
    setTableAlterDialogSaving(state, false);
    showTableAlterDialogError(state, error.message || "Could not alter table");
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
  clearTableAlterDialogError(state);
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
    showTableAlterDialogError(state, error.message || "Could not drop table");
  }
}

async function saveTableAlterDialog(state) {
  if (state.isSaving || state.mode === "drop") {
    return;
  }
  if (state.mode === "review") {
    if (!state.reviewResult) {
      showTableAlterDialogError(state, "Could not find the reviewed changes.");
      return;
    }
    await applyTableAlterChanges(state, state.reviewResult);
    return;
  }
  clearTableAlterDialogError(state);
  if (m2mSchemaInlineFormHasChoice(state)) {
    // A relationship that was chosen but not added yet
    if (!stageM2MSchemaInlineForm(state)) {
      return;
    }
  }
  var result = collectTableAlterPayload(state);
  if (result.error) {
    showTableAlterDialogError(state, result.error);
    return;
  }
  showTableAlterReview(state, result);
}

function confirmDiscardTableAlterChanges(state) {
  if (!tableAlterDialogHasChanges(state)) {
    return true;
  }
  return confirmDiscardInDialog("Discard table changes?");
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
            <span>Column</span>
            <span>Type</span>
            <span>Move</span>
            <span></span>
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

  tableAlterDialogState = {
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

  alterM2MSection.addButton.addEventListener("click", function () {
    var state = tableAlterDialogState;
    if (!state.m2mData || state.m2mCannotAdd) {
      return;
    }
    showM2MSchemaInlineForm(state, ensureTableAlterM2MForm(state));
  });

  tableAlterDialogState.form.addEventListener("submit", function (ev) {
    ev.preventDefault();
    saveTableAlterDialog(tableAlterDialogState);
  });

  tableAlterDialogState.tableNameInput.addEventListener("input", function () {
    clearTableAlterDialogError(tableAlterDialogState);
    // Junction table names for new relationships follow the table name
    renderTableAlterM2M(tableAlterDialogState);
    if (tableAlterDialogState.m2mForm) {
      tableAlterDialogState.m2mForm.populate();
    }
    updateTableAlterSaveButtonState(tableAlterDialogState);
  });

  tableAlterDialogState.addColumnButton.addEventListener("click", function () {
    if (tableAlterDialogState.isSaving) {
      return;
    }
    var row = addTableAlterColumn(tableAlterDialogState, {
      type: "text",
      existing: false,
      expanded: true,
    });
    clearTableAlterDialogError(tableAlterDialogState);
    updateTableAlterMoveButtons(tableAlterDialogState);
    updateTableAlterSaveButtonState(tableAlterDialogState);
    row.querySelector(".table-alter-column-name").focus();
  });

  tableAlterDialogState.cancelButton.addEventListener("click", function () {
    modal.requestClose("cancel");
  });

  tableAlterDialogState.dropButton.addEventListener("click", function () {
    showTableAlterDropConfirmation(tableAlterDialogState);
  });

  tableAlterDialogState.dropConfirmButton.addEventListener(
    "click",
    function () {
      dropTableFromAlterDialog(tableAlterDialogState);
    },
  );

  tableAlterDialogState.backButton.addEventListener("click", function () {
    if (tableAlterDialogState.isSaving) {
      return;
    }
    clearTableAlterDialogError(tableAlterDialogState);
    showTableAlterEditor(tableAlterDialogState);
    var firstName = tableAlterDialogState.columnList.querySelector(
      ".table-alter-column-name",
    );
    if (firstName) {
      firstName.focus();
    }
  });

  modal.beforeClose = function (source) {
    return (
      source === "cancel" ||
      confirmDiscardTableAlterChanges(tableAlterDialogState)
    );
  };

  dialog.addEventListener("close", function () {
    var state = tableAlterDialogState;
    clearTableAlterDialogError(state);
    setTableAlterDialogSaving(state, false);
  });

  return tableAlterDialogState;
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
  clearTableAlterDialogError(state);
  // Nothing is staged until the dialog is opened again
  resetTableAlterM2M(state);
  resetTableAlterDialog(state, data);
  loadSchemaDialogForeignKeyTargets(
    state,
    "table-alter",
    tableAlterForeignKeyTargetsUrl(),
    { filterByType: false },
  ).then(function () {
    if (state.m2mForm) {
      state.m2mForm.populate();
    }
  });
  loadTableAlterM2M(state);
  state.modal.show({ returnFocusTo: button });
  var firstName = state.columnList.querySelector(".table-alter-column-name");
  if (firstName) {
    firstName.focus();
  }
}

function tableForeignKeys() {
  return tablePageData().foreignKeys || {};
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
  var pk = autocompleteRowPk(row);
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
  var pk = autocompleteRowPk(row);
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

async function resolveForeignKeyMetaLink(control, autocompleteUrl, meta) {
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
    if (control.value.trim() !== value) {
      return;
    }
    var rows = (data && data.rows) || [];
    var row = rows.find(function (candidate) {
      var pk = autocompleteRowPk(candidate);
      return pk !== null && typeof pk !== "undefined" && String(pk) === value;
    });
    setForeignKeyMetaLink(meta, autocompleteUrl, row || null);
  } catch (_error) {
    if (control.value.trim() === value) {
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

function rowResourceUrl(row) {
  var rowId = row.getAttribute("data-row");
  if (!rowId) {
    return null;
  }
  var url = tableBaseUrl();
  url.pathname = url.pathname.replace(/\/$/, "") + "/" + rowId;
  return url;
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
  url.searchParams.set("_m2m_full", "1");
  return url.toString();
}

function rowDeleteUrl(row) {
  var url = rowResourceUrl(row);
  if (!url) {
    return "";
  }
  url.pathname = url.pathname.replace(/\/$/, "") + "/-/delete";
  if (isRowPage()) {
    url.searchParams.set("_redirect_to_table", "1");
  }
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

function nextRowDeleteFocusTarget(row, manager) {
  return (
    nextRowActionFocusTarget(row, "delete") || ensureRowMutationStatus(manager)
  );
}

function ensureRowDeleteDialog(manager) {
  if (rowDeleteDialogState) {
    return rowDeleteDialogState;
  }
  if (!window.HTMLDialogElement) {
    return null;
  }

  var modal = DatasetteModal.create();
  var dialog = modal.dialog;
  dialog.id = ROW_DELETE_DIALOG_ID;
  dialog.className = "row-delete-dialog";
  dialog.setAttribute("aria-labelledby", "row-delete-title");
  dialog.setAttribute("aria-describedby", "row-delete-message");
  dialog.innerHTML = `
    <div class="modal-header">
      <span class="modal-title" id="row-delete-title">Delete row</span>
    </div>
    <div class="row-delete-body">
      <div class="row-delete-message" id="row-delete-message">
        <p class="row-delete-label" hidden></p>
        <div class="row-delete-references" aria-live="polite" hidden></div>
        <p>This can't be undone.</p>
      </div>
      <div class="row-delete-options">
        <p class="row-delete-options-intro" id="row-delete-options-intro" hidden></p>
        <div class="row-delete-links-option" hidden>
          <label class="row-delete-links-choice">
            <input type="checkbox" class="row-delete-links-checkbox" checked aria-describedby="row-delete-options-intro row-delete-links-note">
            <span class="row-delete-links-checkbox-label"></span>
          </label>
          <p class="row-delete-links-note" id="row-delete-links-note"></p>
        </div>
        <div class="row-delete-data-options" hidden></div>
        <div class="row-delete-clear-options" hidden></div>
        <p class="row-delete-error" role="alert" hidden></p>
      </div>
    </div>
    <div class="modal-footer">
      <button type="button" class="modal-btn modal-btn-ghost row-delete-cancel">Cancel</button>
      <button type="button" class="modal-btn modal-btn-danger row-delete-confirm">Delete</button>
      <span class="row-delete-outcome m2m-visually-hidden" aria-live="polite"></span>
    </div>
  `;
  document.body.appendChild(modal);

  rowDeleteDialogState = {
    modal: modal,
    dialog: dialog,
    title: dialog.querySelector(".modal-title"),
    message: dialog.querySelector(".row-delete-message"),
    label: dialog.querySelector(".row-delete-label"),
    referencesBox: dialog.querySelector(".row-delete-references"),
    // "Anything left unticked stays behind, ...", once, above the options
    optionsIntro: dialog.querySelector(".row-delete-options-intro"),
    linksOption: dialog.querySelector(
      ".row-delete-links-option:not(.row-delete-data-option)",
    ),
    linksCheckbox: dialog.querySelector(".row-delete-links-checkbox"),
    linksCheckboxLabel: dialog.querySelector(
      ".row-delete-links-checkbox-label",
    ),
    linksNote: dialog.querySelector("#row-delete-links-note"),
    // Links through junction tables that are not simple, such as reviews:
    // those rows hold data of their own, so each relationship gets a choice
    // of keeping them (clearing their foreign key), deleting them or
    // leaving them as they are. Filled by renderRowDeleteReferences().
    dataOptions: dialog.querySelector(".row-delete-data-options"),
    dataGroups: [],
    // Rows in other tables that reference the row through a foreign key
    // that can be set to null: a checkbox each, ticked by default
    clearOptions: dialog.querySelector(".row-delete-clear-options"),
    clearGroups: [],
    // Repeats the Delete button's label when a checkbox changes it, for
    // screen readers
    outcome: dialog.querySelector(".row-delete-outcome"),
    error: dialog.querySelector(".row-delete-error"),
    cancelButton: dialog.querySelector(".row-delete-cancel"),
    confirmButton: dialog.querySelector(".row-delete-confirm"),
    currentRow: null,
    currentDeleteUrl: null,
    currentPkPath: null,
    manager: manager,
    isBusy: false,
    // What links to the row, from rowDeleteReferencesUrl(): null until it
    // has loaded, and the lookup that is current, to ignore stale ones
    references: null,
    referencesLookup: 0,
  };

  // The notes never change: the Delete button says what will be deleted
  dialog
    .querySelector(".row-delete-options")
    .addEventListener("change", function () {
      var state = rowDeleteDialogState;
      updateRowDeleteConfirmLabel(state);
      state.outcome.textContent = state.confirmButton.textContent + ".";
    });

  rowDeleteDialogState.cancelButton.addEventListener("click", function () {
    modal.requestClose("cancel");
  });

  dialog.addEventListener("keydown", function (ev) {
    if (
      ev.key === "Enter" &&
      document.activeElement === rowDeleteDialogState.confirmButton
    ) {
      ev.preventDefault();
      if (
        !rowDeleteDialogState.isBusy &&
        !rowDeleteWaitingForReferences(rowDeleteDialogState)
      ) {
        rowDeleteDialogState.confirmButton.click();
      }
    }
  });

  dialog.addEventListener("close", function () {
    var state = rowDeleteDialogState;
    clearRowDeleteDialogError(state);
    setRowDeleteDialogBusy(state, false);
  });

  rowDeleteDialogState.confirmButton.addEventListener(
    "click",
    async function () {
      var state = rowDeleteDialogState;
      // Until the lookup has finished or failed, the dialog does not know
      // what deleting the row would leave behind
      if (state.isBusy || rowDeleteWaitingForReferences(state)) {
        return;
      }
      clearRowDeleteDialogError(state);
      setRowDeleteDialogBusy(state, true);

      try {
        var body = rowDeleteBodyToSend(state);
        var request = {
          method: "POST",
          headers: {
            Accept: "application/json",
          },
        };
        if (body) {
          request.headers["Content-Type"] = "application/json";
          request.body = JSON.stringify(body);
        }
        var response = await fetch(state.currentDeleteUrl, request);
        var data = null;
        try {
          data = await response.json();
        } catch (_error) {
          data = null;
        }
        if (!response.ok || (data && data.ok === false)) {
          throw rowMutationRequestError(response, data);
        }
        if (data && data.redirect) {
          state.modal.close({ restoreFocus: false });
          location.href = data.redirect;
          return;
        }

        var focusTarget = nextRowDeleteFocusTarget(
          state.currentRow,
          state.manager,
        );
        var statusMessage =
          (state.currentPkPath
            ? "Deleted row " + state.currentPkPath
            : "Deleted row") +
          rowDeleteLinksDeletedText(data && data.links_deleted) +
          rowDeleteReferencesClearedText(data && data.references_cleared) +
          ".";
        state.modal.close({ restoreFocus: false });
        state.currentRow.remove();
        showRowMutationStatus(state.manager, statusMessage, false);
        if (focusTarget && document.contains(focusTarget)) {
          focusTarget.focus();
        } else {
          ensureRowMutationStatus(state.manager).focus();
        }
      } catch (error) {
        setRowDeleteDialogBusy(state, false);
        showRowDeleteDialogError(state, error.message || "Delete failed");
      }
    },
  );

  return rowDeleteDialogState;
}

// The title is the question: "Delete row 44171283 from releases?" The
// row's label, if it has one, goes in the body above the warning.
function setRowDeleteDialogTitle(title, rowId, tableName) {
  title.textContent = "";
  if (rowId) {
    title.appendChild(document.createTextNode("Delete row "));
    var code = document.createElement("code");
    code.textContent = rowId;
    title.appendChild(code);
  } else {
    title.appendChild(document.createTextNode("Delete this row"));
  }
  if (tableName) {
    title.appendChild(document.createTextNode(" from " + tableName));
  }
  title.appendChild(document.createTextNode("?"));
}

function openRowDeleteDialog(button, manager) {
  var row = rowElementForActionButton(button);
  if (!row || !row.getAttribute("data-row")) {
    return;
  }
  var state = ensureRowDeleteDialog(manager);
  if (!state) {
    return;
  }

  state.manager = manager;
  state.currentRow = row;
  state.currentDeleteUrl = rowDeleteUrl(row);
  state.currentPkPath = rowDisplayLabel(row);

  clearRowDeleteDialogError(state);
  setRowDeleteDialogBusy(state, false);
  setRowDeleteDialogTitle(
    state.title,
    state.currentPkPath,
    tablePageData().table,
  );
  var rowLabel = rowTitleLabel(row);
  state.label.textContent = rowLabel;
  state.label.hidden = !rowLabel || rowLabel === state.currentPkPath;

  state.modal.show({ returnFocusTo: button });
  state.confirmButton.focus();
  loadRowDeleteReferences(state, row);
}

// True while the references lookup is running. The Delete button keeps
// focus but is aria-disabled and does nothing: confirming before the
// lookup returns would send no delete_links or clear_references, deleting
// the row and leaving its links behind.
function rowDeleteWaitingForReferences(state) {
  return state.references === null;
}

function setRowDeleteConfirmWaiting(state, waiting) {
  if (waiting) {
    state.confirmButton.setAttribute("aria-disabled", "true");
  } else {
    state.confirmButton.removeAttribute("aria-disabled");
  }
}

// What points at a row: its many-to-many links, and rows in other tables
// with a foreign key to it. Counts stop at 10,000 and are time limited.
function rowDeleteReferencesUrl(row) {
  var url = rowResourceUrl(row);
  if (!url) {
    return "";
  }
  url.pathname = url.pathname + ".json";
  url.searchParams.set("_extra", "m2m,referenced_by");
  url.searchParams.set("_m2m_size", "0");
  return url.toString();
}

// Longest the dialog waits before saying the references could not be checked
var ROW_DELETE_REFERENCES_TIMEOUT_MS = 15000;

async function loadRowDeleteReferences(state, row) {
  var lookup = ++state.referencesLookup;
  state.references = null;
  setRowDeleteConfirmWaiting(state, true);
  renderRowDeleteReferences(state, { loading: true });
  updateRowDeleteConfirmLabel(state);
  var url = rowDeleteReferencesUrl(row);
  var references = null;
  try {
    if (!url) {
      throw new Error("No row URL");
    }
    var controller = window.AbortController ? new AbortController() : null;
    var timer = setTimeout(function () {
      if (controller) {
        controller.abort();
      }
    }, ROW_DELETE_REFERENCES_TIMEOUT_MS);
    var response;
    try {
      response = await fetch(url, {
        headers: { Accept: "application/json" },
        signal: controller ? controller.signal : undefined,
      });
    } finally {
      clearTimeout(timer);
    }
    if (!response.ok) {
      throw new Error("HTTP " + response.status);
    }
    references = rowDeleteReferencesFromJson(await response.json());
    references.selfLinks = await rowDeleteSelfLinkCounts(references.links);
  } catch (_error) {
    references = { failed: true };
  }
  if (lookup !== state.referencesLookup || !state.modal.dialog.open) {
    return;
  }
  state.references = references;
  renderRowDeleteReferences(state, references);
  updateRowDeleteConfirmLabel(state);
  setRowDeleteConfirmWaiting(state, false);
  // Focus is normally still on the Delete button: say that it can now be
  // used, and what it will do
  state.outcome.textContent = state.confirmButton.textContent + ".";
}

// A junction row that links a row to itself, such as related_movies
// (40, 40), is counted in both directions of a self-referential
// relationship. For each junction with links in both directions, count
// those rows with one more request, so the total counts them once.
// Returns {junction: count}, with null for a count that failed.
async function rowDeleteSelfLinkCounts(links) {
  var byJunction = {};
  links.forEach(function (link) {
    if (link.referenceUrl && link.rows) {
      (byJunction[link.junction] = byJunction[link.junction] || []).push(link);
    }
  });
  var counts = {};
  var junctions = Object.keys(byJunction).filter(function (junction) {
    return byJunction[junction].length > 1;
  });
  await Promise.all(
    junctions.map(async function (junction) {
      counts[junction] = null;
      var controller = window.AbortController ? new AbortController() : null;
      var timer = setTimeout(function () {
        if (controller) {
          controller.abort();
        }
      }, ROW_DELETE_REFERENCES_TIMEOUT_MS);
      try {
        // /db/related_movies?movie_id=40 and ?related_id=40 combined
        var url = new URL(byJunction[junction][0].referenceUrl, location.href);
        byJunction[junction].slice(1).forEach(function (link) {
          new URL(link.referenceUrl, location.href).searchParams.forEach(
            function (value, key) {
              url.searchParams.append(key, value);
            },
          );
        });
        url.pathname = url.pathname + ".json";
        url.searchParams.set("_size", "0");
        url.searchParams.set("_extra", "count");
        var response = await fetch(url.toString(), {
          headers: { Accept: "application/json" },
          signal: controller ? controller.signal : undefined,
        });
        if (response.ok) {
          var data = await response.json();
          if (typeof data.count === "number" && !data.count_truncated) {
            counts[junction] = data.count;
          }
        }
      } catch (_error) {
        counts[junction] = null;
      } finally {
        clearTimeout(timer);
      }
    }),
  );
  return counts;
}

// {links, removable, removableData, leftBehind, clearable, warnings, table}
// from the row JSON with ?_extra=m2m,referenced_by
function rowDeleteReferencesFromJson(data) {
  var m2m = (data && data.m2m) || {};
  var referencedBy = (data && data.referenced_by) || [];
  var junctionColumns = {};
  var links = [];
  Object.keys(m2m).forEach(function (name) {
    var relation = m2m[name];
    var simple = relation.simple_junction !== false;
    if (!simple && !relation.can_remove) {
      // A read-only relationship through a table that is not a simple
      // junction table: its rows are listed with the other references
      return;
    }
    var key = relation.junction + "\u0000" + relation.near_column;
    junctionColumns[key] = true;
    var reference = referencedBy.find(function (item) {
      return (
        item.other_table === relation.junction &&
        item.other_column === relation.near_column
      );
    });
    var entry = relation.rows ? Object.values(relation.rows)[0] : null;
    var counted = !!entry && !relation.timed_out && !relation.error;
    var link = {
      name: name,
      label: relation.label,
      table: relation.table,
      column: relation.column,
      junction: relation.junction,
      canRemove: !!relation.can_remove,
      simple: simple,
      extraColumns: (relation.extra_columns || []).map(function (column) {
        return column.name;
      }),
      counted: counted,
      total: counted ? entry.total : null,
      totalCapped: counted && !!entry.total_capped,
      // Junction rows, which is what deleting the links deletes
      rows: reference && reference.count !== null ? reference.count : null,
      rowsCapped: !!(reference && reference.count_capped),
      // /db/junction?near_column=value, the rows that point at this row
      referenceUrl: reference ? reference.link : null,
      nearColumn: relation.near_column,
      // "reviews.movie_id": the clear_references name, to keep the junction
      // rows and set their foreign key to null instead
      reference: reference && reference.reference ? reference.reference : null,
      canClear: !!(reference && reference.can_clear && reference.reference),
      onDelete: reference ? reference.on_delete || null : null,
    };
    var hasLinks = counted ? link.total > 0 || link.rows > 0 : link.rows !== 0;
    if (hasLinks) {
      links.push(link);
    }
  });
  var others = referencedBy
    .filter(function (item) {
      return (
        !junctionColumns[item.other_table + "\u0000" + item.other_column] &&
        item.count !== 0
      );
    })
    .map(function (item) {
      return {
        table: item.other_table,
        column: item.other_column,
        reference: item.reference || null,
        canClear: !!(item.can_clear && item.reference),
        cannotClearReason: item.cannot_clear_reason || null,
        count: item.count,
        countCapped: !!item.count_capped,
        url: item.link,
      };
    });
  return {
    links: links,
    // Through simple junction tables: deleted with the row by default
    removable: links.filter(function (link) {
      return link.canRemove && link.simple;
    }),
    // Through configured junction tables whose rows hold their own data:
    // only deleted if asked
    removableData: links.filter(function (link) {
      return link.canRemove && !link.simple;
    }),
    leftBehind: links.filter(function (link) {
      return !link.canRemove;
    }),
    // Ordinary references whose column can be set to null: a checkbox each
    clearable: others.filter(function (item) {
      return item.canClear;
    }),
    // The rest are left pointing at the row's old ID: a warning each
    warnings: others.filter(function (item) {
      return !item.canClear;
    }),
    // The row's own table, "users" in "which users row they belonged to"
    table: (data && data.table) || "",
  };
}

function rowDeleteCountText(count, capped) {
  return m2mNumberText(count) + (capped ? "+" : "");
}

function rowDeleteExtraColumnsText(columns) {
  if (columns.length <= 1) {
    return columns.join("");
  }
  return (
    columns.slice(0, -1).join(", ") + " and " + columns[columns.length - 1]
  );
}

// "3 reviews rows", "1 movies row": the count, then the table name, which
// is never inflected, then "row" or "rows"
function rowDeleteRowsText(count, capped, table) {
  return (
    rowDeleteCountText(count, capped) +
    " " +
    table +
    (count === 1 && !capped ? " row" : " rows")
  );
}

// "9 people rows via movie_actors, including role". The far column is
// added when another listed relationship has the same table and junction,
// as the two directions of a self-referential junction do.
function rowDeleteLinkText(link, links) {
  var via = link.junction;
  if (
    (links || []).some(function (other) {
      return (
        other !== link &&
        other.junction === link.junction &&
        other.table === link.table
      );
    })
  ) {
    via += " (" + link.column + ")";
  }
  var text;
  if (link.counted) {
    text =
      rowDeleteRowsText(link.total, link.totalCapped, link.table) +
      " via " +
      via;
    // Junction tables that can link a pair more than once
    if (
      link.rows !== null &&
      !link.totalCapped &&
      link.rows !== link.total &&
      link.rows > 0
    ) {
      text +=
        " (" +
        rowDeleteRowsText(link.rows, link.rowsCapped, link.junction) +
        ")";
    }
  } else {
    text = link.table + " rows via " + via + " (could not be counted)";
  }
  if (link.extraColumns.length) {
    text += ", including " + rowDeleteExtraColumnsText(link.extraColumns);
  }
  return text;
}

// [{junction, count}] for the junction rows that deleting these links
// would delete, one per junction table in order, with count null when it
// is not known exactly (a capped or failed count). A row linked to itself
// through a self-referential junction is counted once, using selfLinks
// from rowDeleteSelfLinkCounts().
function rowDeleteJunctionCounts(links, selfLinks) {
  var counts = [];
  var byJunction = {};
  links.forEach(function (link) {
    var entry = byJunction[link.junction];
    if (!entry) {
      entry = byJunction[link.junction] = {
        junction: link.junction,
        count: 0,
        links: 0,
      };
      counts.push(entry);
    }
    entry.links += 1;
    if (entry.count === null) {
      return;
    }
    if (link.rows !== null) {
      entry.count = link.rowsCapped ? null : entry.count + link.rows;
    } else if (link.counted && !link.totalCapped) {
      entry.count += link.total;
    } else {
      entry.count = null;
    }
  });
  counts.forEach(function (entry) {
    if (entry.links > 1 && entry.count !== null) {
      var self = (selfLinks || {})[entry.junction];
      entry.count = typeof self === "number" ? entry.count - self : null;
    }
  });
  return counts;
}

// The number of links that deleting them would delete, or null when that
// is not known exactly
function rowDeleteLinksCount(links, selfLinks) {
  var total = 0;
  var counts = rowDeleteJunctionCounts(links, selfLinks);
  for (var i = 0; i < counts.length; i++) {
    if (counts[i].count === null) {
      return null;
    }
    total += counts[i].count;
  }
  return total;
}

function rowDeleteLinksPhrase(links, selfLinks) {
  var count = rowDeleteLinksCount(links, selfLinks);
  if (count === null) {
    return "all linked rows";
  }
  return count === 1 ? "1 linked row" : m2mNumberText(count) + " linked rows";
}

// "9 movie_actors rows, 2 movie_crew rows and 1 related_movies row", with
// "all its movie_actors rows" for a count that is not known exactly
function rowDeleteJunctionRowsText(links, selfLinks) {
  return rowDeleteExtraColumnsText(
    rowDeleteJunctionCounts(links, selfLinks).map(function (entry) {
      return entry.count === null
        ? "all its " + entry.junction + " rows"
        : rowDeleteRowsText(entry.count, false, entry.junction);
    }),
  );
}

function appendRowDeleteList(container, className, items) {
  var list = document.createElement("ul");
  list.className = "row-delete-list " + className;
  items.forEach(function (item) {
    var li = document.createElement("li");
    if (typeof item === "string") {
      li.textContent = item;
    } else {
      li.appendChild(item);
    }
    list.appendChild(li);
  });
  container.appendChild(list);
  return list;
}

function appendRowDeleteParagraph(container, className, text) {
  var p = document.createElement("p");
  p.className = className;
  p.textContent = text;
  container.appendChild(p);
  return p;
}

// The phrase for a reference left dangling, used everywhere in the dialog
var ROW_DELETE_OLD_ID = "this deleted row's old ID";

// Text with column names in <code>: ["Clear ", {code: "user_id"}, " in 4
// reviews rows"]
function rowDeleteAppendParts(element, parts) {
  parts.forEach(function (part) {
    if (typeof part === "string") {
      element.appendChild(document.createTextNode(part));
    } else if (part.code !== undefined) {
      var code = document.createElement("code");
      code.textContent = part.code;
      element.appendChild(code);
    } else if (part.strong !== undefined) {
      var strong = document.createElement("strong");
      strong.textContent = part.strong;
      element.appendChild(strong);
    }
  });
  return element;
}

function renderRowDeleteReferences(state, references) {
  var box = state.referencesBox;
  box.textContent = "";
  state.linksOption.hidden = true;
  state.linksCheckbox.checked = true;
  state.dataOptions.textContent = "";
  state.dataOptions.hidden = true;
  state.dataGroups = [];
  state.clearOptions.textContent = "";
  state.clearOptions.hidden = true;
  state.clearGroups = [];
  state.outcome.textContent = "";
  state.optionsIntro.textContent = "";
  state.optionsIntro.hidden = true;
  box.classList.remove("row-delete-references-loading");
  if (references.loading) {
    box.hidden = false;
    box.classList.add("row-delete-references-loading");
    appendRowDeleteParagraph(
      box,
      "row-delete-checking",
      "Checking what links to this row…",
    );
    return;
  }
  if (references.failed) {
    box.hidden = false;
    appendRowDeleteParagraph(
      box,
      "row-delete-warning",
      "Links and references to this row could not be checked. Deleting it " +
        "may leave rows in other tables pointing at " +
        ROW_DELETE_OLD_ID +
        ".",
    );
    return;
  }
  var removable = references.removable.concat(references.removableData);
  box.hidden = !(
    removable.length ||
    references.leftBehind.length ||
    references.warnings.length
  );
  if (removable.length) {
    // One line, "Linked to 19 rows via 6 tables", that opens to a line per
    // relationship. What can be deleted is in the options below it.
    var details = document.createElement("details");
    details.className = "row-delete-linked";
    var summary = document.createElement("summary");
    summary.className = "row-delete-linked-summary";
    summary.textContent = rowDeleteLinkedSummaryText(removable);
    details.appendChild(summary);
    appendRowDeleteList(
      details,
      "row-delete-links",
      removable.map(function (link) {
        return rowDeleteLinkText(link, removable);
      }),
    );
    box.appendChild(details);
  }
  if (references.leftBehind.length) {
    appendRowDeleteParagraph(
      box,
      "row-delete-intro row-delete-warning",
      removable.length
        ? "You cannot delete these links, so they will be left behind, " +
            "pointing at " +
            ROW_DELETE_OLD_ID +
            ":"
        : "These links will be left behind, pointing at " +
            ROW_DELETE_OLD_ID +
            ", because you cannot delete them:",
    );
    appendRowDeleteList(
      box,
      "row-delete-links row-delete-links-left",
      references.leftBehind.map(function (link) {
        return rowDeleteLinkText(link, references.leftBehind);
      }),
    );
  }
  if (references.warnings.length) {
    appendRowDeleteList(
      box,
      "row-delete-warnings",
      references.warnings.map(rowDeleteWarningFragment),
    );
  }
  if (references.removable.length) {
    state.linksOption.hidden = false;
    state.linksCheckboxLabel.textContent =
      "Also delete " +
      rowDeleteLinksPhrase(references.removable, references.selfLinks);
    state.linksNote.textContent = rowDeleteLinksNoteText(references);
  }
  references.removableData.forEach(function (link, index) {
    state.dataGroups.push(
      appendRowDeleteDataGroup(state, link, index, references.selfLinks),
    );
  });
  state.dataOptions.hidden = !state.dataGroups.length;
  references.clearable.forEach(function (item, index) {
    state.clearGroups.push(
      appendRowDeleteClearOption(state, item, index, references.table),
    );
  });
  state.clearOptions.hidden = !state.clearGroups.length;
  var intro = rowDeleteOptionsIntroText(state, references);
  state.optionsIntro.textContent = intro;
  state.optionsIntro.hidden = !intro;
}

// "Linked to 19 rows via 6 tables": the related rows of every listed
// relationship, and the junction tables they are linked through. "10,000+
// rows" when a count stopped at its limit, and no number when one could
// not be counted.
function rowDeleteLinkedSummaryText(links) {
  var junctions = {};
  var total = 0;
  var capped = false;
  var uncounted = false;
  links.forEach(function (link) {
    junctions[link.junction] = true;
    if (!link.counted) {
      uncounted = true;
    } else {
      total += link.total;
      capped = capped || link.totalCapped;
    }
  });
  var tables = Object.keys(junctions).length;
  var rows = uncounted
    ? "rows"
    : rowDeleteCountText(total, capped) +
      (total === 1 && !capped ? " row" : " rows");
  return (
    "Linked to " +
    rows +
    " via " +
    m2mNumberText(tables) +
    (tables === 1 ? " table" : " tables") +
    (uncounted ? " (some could not be counted)" : "")
  );
}

// Said once, above the options, what happens to rows whose checkbox is
// left unticked: "Anything left unticked stays behind, pointing at this
// deleted row's old ID." A radio group says it in its own last choice, so
// with no checkboxes there is nothing to say.
function rowDeleteOptionsIntroText(state, references) {
  var checkboxes = [];
  if (!state.linksOption.hidden) {
    checkboxes.push(
      rowDeleteLinksCount(references.removable, references.selfLinks),
    );
  }
  state.clearGroups.forEach(function (group) {
    checkboxes.push(group.count);
  });
  if (!checkboxes.length) {
    return "";
  }
  if (checkboxes.length > 1) {
    return (
      "Anything left unticked stays behind, pointing at " +
      ROW_DELETE_OLD_ID +
      "."
    );
  }
  return (
    "If the box below is left unticked, " +
    (checkboxes[0] === 1 ? "that row keeps" : "those rows keep") +
    " pointing at " +
    ROW_DELETE_OLD_ID +
    "."
  );
}

// "4 reviews rows reference this row through user_id, which can't be
// blank, and will be left pointing at this deleted row's old ID."
function rowDeleteWarningFragment(warning) {
  var fragment = document.createDocumentFragment();
  var a = document.createElement("a");
  a.href = warning.url;
  var uncounted = warning.count === null;
  var one = !uncounted && warning.count === 1 && !warning.countCapped;
  a.textContent = uncounted
    ? warning.table + " rows"
    : rowDeleteRowsText(warning.count, warning.countCapped, warning.table);
  fragment.appendChild(a);
  var reason = {
    "not nullable": ", which can't be blank,",
    "part of primary key":
      ", which is part of " + (one ? "its" : "their") + " primary key,",
    permission: ", which you don't have permission to change,",
  }[warning.cannotClearReason];
  rowDeleteAppendParts(fragment, [
    uncounted ? " may reference" : one ? " references" : " reference",
    " this row through ",
    { code: warning.column },
    (reason || "") +
      (uncounted ? " and would be left" : " and will be left") +
      " pointing at " +
      ROW_DELETE_OLD_ID +
      "." +
      (uncounted ? " They could not be counted." : ""),
  ]);
  return fragment;
}

// A ticked checkbox for rows that reference the row through a column that
// can be set to null: "Clear user_id in 4 reviews rows"
function appendRowDeleteClearOption(state, item, index, tableName) {
  var option = document.createElement("div");
  option.className = "row-delete-links-option row-delete-clear-option";
  var noteId = "row-delete-clear-note-" + index;
  var label = document.createElement("label");
  label.className = "row-delete-links-choice";
  var checkbox = document.createElement("input");
  checkbox.type = "checkbox";
  checkbox.className = "row-delete-clear-checkbox";
  checkbox.checked = true;
  checkbox.value = item.reference;
  checkbox.setAttribute(
    "aria-describedby",
    "row-delete-options-intro " + noteId,
  );
  label.appendChild(checkbox);
  var known = item.count !== null && !item.countCapped;
  var one = known && item.count === 1;
  label.appendChild(
    rowDeleteAppendParts(document.createElement("span"), [
      "Clear ",
      { code: item.column },
      known
        ? " in " + rowDeleteRowsText(item.count, false, item.table)
        : " in all " + item.table + " rows that reference it",
    ]),
  );
  option.appendChild(label);
  var note = document.createElement("p");
  note.className = "row-delete-links-note";
  note.id = noteId;
  note.textContent = one
    ? "The row is kept, but will no longer say which " +
      tableName +
      " row it belonged to."
    : "The rows are kept, but will no longer say which " +
      tableName +
      " row they belonged to.";
  option.appendChild(note);
  state.clearOptions.appendChild(option);
  return {
    item: item,
    checkbox: checkbox,
    count: known ? item.count : null,
  };
}

// A choice for the rows of a junction table that hold data of their own,
// such as reviews: keep them and clear their foreign key, delete them, or
// leave them pointing at the old ID. The clear option is only there when
// the column can be set to null.
function appendRowDeleteDataGroup(state, link, index, selfLinks) {
  var count = rowDeleteLinksCount([link], selfLinks);
  var one = count === 1;
  var fieldset = document.createElement("fieldset");
  fieldset.className = "row-delete-links-option row-delete-data-option";
  var legend = document.createElement("legend");
  legend.className = "row-delete-data-legend";
  var rowsText = rowDeleteJunctionRowsText([link], selfLinks);
  var detail = link.extraColumns.length
    ? (one ? "it has its own " : "each has its own ") +
      rowDeleteExtraColumnsText(link.extraColumns)
    : one
      ? "it holds data of its own"
      : "each holds data of its own";
  rowDeleteAppendParts(legend, [
    { strong: rowsText.charAt(0).toUpperCase() + rowsText.slice(1) },
    " (" + detail + ")",
  ]);
  fieldset.appendChild(legend);
  var name = "row-delete-data-" + index;
  var choices = [];
  if (link.canClear) {
    choices.push([
      "clear",
      one
        ? ["Keep it, and clear its ", { code: link.nearColumn }]
        : ["Keep them, and clear their ", { code: link.nearColumn }],
    ]);
  }
  choices.push(["delete", [one ? "Delete it" : "Delete them"]]);
  choices.push([
    "leave",
    [(one ? "Leave it" : "Leave them") + " pointing at " + ROW_DELETE_OLD_ID],
  ]);
  // A foreign key declared ON DELETE CASCADE says the rows go with the row
  var selected =
    link.onDelete === "CASCADE" ? "delete" : link.canClear ? "clear" : "leave";
  var inputs = {};
  choices.forEach(function (choice) {
    var label = document.createElement("label");
    label.className = "row-delete-links-choice row-delete-radio-choice";
    var input = document.createElement("input");
    input.type = "radio";
    input.name = name;
    input.value = choice[0];
    input.checked = choice[0] === selected;
    label.appendChild(input);
    label.appendChild(
      rowDeleteAppendParts(document.createElement("span"), choice[1]),
    );
    fieldset.appendChild(label);
    inputs[choice[0]] = input;
  });
  state.dataOptions.appendChild(fieldset);
  return { link: link, inputs: inputs, count: count };
}

function rowDeleteDataChoice(group) {
  var values = Object.keys(group.inputs);
  for (var i = 0; i < values.length; i++) {
    if (group.inputs[values[i]].checked) {
      return values[i];
    }
  }
  return "leave";
}

// "9 movie_actors rows and 1 movie_crew row." The same whether or not the
// checkbox is ticked: what leaving it unticked does is said once, above
// the options, by rowDeleteOptionsIntroText().
function rowDeleteLinksNoteText(references) {
  var text = rowDeleteJunctionRowsText(
    references.removable,
    references.selfLinks,
  );
  return text.charAt(0).toUpperCase() + text.slice(1) + ".";
}

// What the ticked options would do with the row: {deleted, cleared}, the
// rows deleted with it and the references set to null, each a count, null
// when that is not known exactly, or 0 for none
function rowDeleteTickedCounts(state) {
  var references = state.references;
  var deleted = 0;
  var cleared = 0;
  function add(total, count) {
    return total === null || count === null ? null : total + count;
  }
  if (!state.linksOption.hidden && state.linksCheckbox.checked) {
    deleted = add(
      deleted,
      rowDeleteLinksCount(references.removable, references.selfLinks),
    );
  }
  state.dataGroups.forEach(function (group) {
    var choice = rowDeleteDataChoice(group);
    if (choice === "delete") {
      deleted = add(deleted, group.count);
    } else if (choice === "clear") {
      cleared = add(cleared, group.count);
    }
  });
  state.clearGroups.forEach(function (group) {
    if (group.checkbox.checked) {
      cleared = add(cleared, group.count);
    }
  });
  return { deleted: deleted, cleared: cleared };
}

// "Delete" until the references have loaded, or if they could not be
// checked, then "Delete row", "Delete row and 17 linked rows", "Delete row,
// clear 4 references" or "Delete row and 17 linked rows, clear 4
// references"
function updateRowDeleteConfirmLabel(state) {
  if (state.isBusy) {
    return;
  }
  var label = "Delete";
  if (state.references && state.references.removable) {
    var counts = rowDeleteTickedCounts(state);
    label = "Delete row";
    if (counts.deleted === null) {
      label += " and all linked rows";
    } else if (counts.deleted) {
      label +=
        " and " +
        (counts.deleted === 1
          ? "1 linked row"
          : m2mNumberText(counts.deleted) + " linked rows");
    }
    if (counts.cleared === null) {
      label += ", clear all references";
    } else if (counts.cleared) {
      label +=
        ", clear " +
        (counts.cleared === 1
          ? "1 reference"
          : m2mNumberText(counts.cleared) + " references");
    }
  }
  state.confirmButton.textContent = label;
}

// The JSON body to send, {delete_links, clear_references}, or null to send
// no body: always null until the references have loaded
function rowDeleteBodyToSend(state) {
  var references = state.references;
  if (!references || !references.removable) {
    return null;
  }
  var deleteLinks = [];
  var clearReferences = [];
  if (!state.linksOption.hidden && state.linksCheckbox.checked) {
    references.removable.forEach(function (link) {
      deleteLinks.push(link.name);
    });
  }
  state.dataGroups.forEach(function (group) {
    var choice = rowDeleteDataChoice(group);
    if (choice === "delete") {
      deleteLinks.push(group.link.name);
    } else if (choice === "clear") {
      clearReferences.push(group.link.reference);
    }
  });
  state.clearGroups.forEach(function (group) {
    if (group.checkbox.checked) {
      clearReferences.push(group.item.reference);
    }
  });
  var body = null;
  if (deleteLinks.length) {
    body = { delete_links: deleteLinks };
  }
  if (clearReferences.length) {
    body = body || {};
    body.clear_references = clearReferences;
  }
  return body;
}

// " and 20 links", from the delete response's links_deleted
function rowDeleteLinksDeletedText(linksDeleted) {
  if (!linksDeleted) {
    return "";
  }
  var total = Object.values(linksDeleted).reduce(function (sum, count) {
    return sum + (count || 0);
  }, 0);
  if (!total) {
    return "";
  }
  return " and " + m2mNumberText(total) + (total === 1 ? " link" : " links");
}

// ", cleared 4 references", from the delete response's references_cleared
function rowDeleteReferencesClearedText(referencesCleared) {
  if (!referencesCleared) {
    return "";
  }
  var total = Object.values(referencesCleared).reduce(function (sum, count) {
    return sum + (count || 0);
  }, 0);
  if (!total) {
    return "";
  }
  return (
    ", cleared " +
    m2mNumberText(total) +
    (total === 1 ? " reference" : " references")
  );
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
  if (typeof value === "number") {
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
  var autocomplete = document.createElement("datasette-autocomplete");
  autocomplete.setAttribute("src", autocompleteUrl);
  autocomplete.setAttribute("suggest-on-focus", "");
  autocomplete.appendChild(control);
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

  var image = document.createElement("img");
  image.alt = "";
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

function rowEditBinaryFirstClipboardFile(clipboardData) {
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
  var wrapper = document.createElement("div");
  wrapper.className = "row-edit-binary-control";
  wrapper.dataset.column = control.name;
  wrapper.setAttribute("role", "group");
  wrapper.setAttribute("tabindex", "0");
  wrapper.setAttribute("aria-labelledby", labelId);

  var preview = document.createElement("div");
  preview.className = "row-edit-binary-preview";
  preview.hidden = true;

  var status = document.createElement("div");
  status.className = "row-edit-binary-status";
  var size = document.createElement("span");
  size.className = "row-edit-binary-size";
  var name = document.createElement("span");
  name.className = "row-edit-binary-name";
  name.hidden = true;
  status.appendChild(size);
  status.appendChild(name);

  var actions = document.createElement("div");
  actions.className = "row-edit-binary-actions";
  var fileLabel = document.createElement("label");
  fileLabel.className = "row-edit-binary-file-button";
  fileLabel.textContent = "Attach file";
  var fileInput = document.createElement("input");
  fileInput.type = "file";
  fileInput.setAttribute("aria-label", "Attach file for " + control.name);
  fileInput.addEventListener("change", function () {
    if (fileInput.files && fileInput.files.length) {
      handleRowEditBinaryFile(control, fileInput.files[0]);
    }
  });
  fileLabel.appendChild(fileInput);
  actions.appendChild(fileLabel);

  var clearButton = document.createElement("button");
  clearButton.type = "button";
  clearButton.className = "row-edit-binary-clear";
  clearButton.textContent = "Set NULL";
  clearButton.addEventListener("click", function () {
    clearRowEditBinaryControlValue(control);
    wrapper.focus();
  });
  actions.appendChild(clearButton);

  var dropTarget = document.createElement("div");
  dropTarget.className = "row-edit-binary-drop-target";
  dropTarget.textContent = "Drop or paste file contents";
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
    var file = rowEditBinaryFirstClipboardFile(ev.clipboardData);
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
  var pageData = tablePageData();
  var defaultExpression = defaultExpressionForContext(
    options.defaultExpression,
  );
  return {
    mode: options.mode || "edit",
    database: pageData.database || null,
    table:
      pageData.table ||
      (tableInsertData() && tableInsertData().tableName) ||
      null,
    tableUrl: pageData.tableUrl || null,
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
    },
    stopUsingSqliteDefault: function () {
      if (control.dataset.useSqliteDefault !== "1") {
        return;
      }
      control.dataset.useSqliteDefault = "0";
      control.disabled = false;
      field.syncSqliteDefaultUi();
    },
    syncSqliteDefaultUi: function () {},
    markClean: function () {
      markRowEditControlClean(control);
    },
    setValidity: function (message) {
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
    },
    clearValidity: function () {
      field.setValidity("");
    },
  };
  field.markClean();
  return field;
}

function ensureColumnFieldValidationMessage(field) {
  if (field.validationMessageElement) {
    return field.validationMessageElement;
  }
  if (!field.meta) {
    return null;
  }
  var validationMessage = document.createElement("span");
  validationMessage.id = field.id + "-validation-error";
  validationMessage.className = "row-edit-field-validation-error";
  validationMessage.hidden = true;
  validationMessage.setAttribute("role", "alert");
  field.meta.appendChild(validationMessage);
  field.validationMessageElement = validationMessage;
  return validationMessage;
}

function renderColumnField(pluginControl, fieldApi) {
  if (!pluginControl || !pluginControl.render) {
    return null;
  }
  var pluginWrap = document.createElement("div");
  pluginWrap.className = "row-edit-plugin-control";
  pluginWrap.dataset.pluginName = pluginControl.pluginName || "";
  pluginWrap.dataset.column = fieldApi.context.column;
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
  var field = document.createElement("div");
  field.className = "row-edit-field";
  var defaultExpression = defaultExpressionForContext(
    options.defaultExpression,
  );
  var hasDefaultExpression = defaultExpression !== null;
  var useSqliteDefault = hasDefaultExpression && options.useSqliteDefault;

  var fieldId = "row-edit-field-" + index;
  var metaId = "row-edit-field-meta-" + index;
  var labelId = "row-edit-field-label-" + index;
  var label = document.createElement("label");
  label.className = "row-edit-label";
  label.id = labelId;
  label.setAttribute("for", fieldId);
  label.textContent = column;

  var controlWrap = document.createElement("div");
  controlWrap.className = "row-edit-control-wrap";

  var context = columnFormControlContext(column, isPk, columnType, options);
  var isBinaryField = shouldUseBinaryControl(value, options);
  var pluginControl = isBinaryField
    ? null
    : makeColumnField(options.manager, context);
  var useTextarea =
    !isBinaryField &&
    ((pluginControl && pluginControl.useTextarea === true) ||
      shouldUseTextarea(value, columnType));
  var control = useTextarea
    ? document.createElement("textarea")
    : document.createElement("input");
  var initialValue = isBinaryField
    ? binaryEncodedValue(value)
    : valueToEditText(value);
  var initialValueKind = options.valueKind || rowEditValueKind(value);
  if (isBinaryField) {
    initialValueKind = isBase64JsonValue(value) ? "binary" : "null";
  }
  control.className = "row-edit-input";
  control.id = fieldId;
  control.name = column;
  control.value = initialValue;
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
  if (options.omitIfBlank || (isBinaryField && options.mode === "insert")) {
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

  var meta = document.createElement("span");
  meta.id = metaId;
  meta.className = "row-edit-field-meta";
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
  var baseMeta = document.createElement("span");
  baseMeta.className = "row-edit-base-meta";
  baseMeta.textContent = meta.dataset.baseMeta;
  meta.appendChild(baseMeta);
  if (options.autocompleteUrl) {
    var foreignKeyLinkWrap = document.createElement("span");
    foreignKeyLinkWrap.className = "row-edit-fk-link-wrap";
    foreignKeyLinkWrap.hidden = true;
    var foreignKeySeparator = document.createElement("span");
    foreignKeySeparator.className = "row-edit-fk-separator";
    foreignKeySeparator.textContent = meta.dataset.baseMeta ? " · " : "";
    foreignKeySeparator.hidden = !meta.dataset.baseMeta;
    foreignKeyLinkWrap.appendChild(foreignKeySeparator);
    var foreignKeyPk = document.createElement("span");
    foreignKeyPk.className = "row-edit-fk-pk";
    foreignKeyLinkWrap.appendChild(foreignKeyPk);
    foreignKeyLinkWrap.appendChild(document.createTextNode(" "));
    var foreignKeyLink = document.createElement("a");
    foreignKeyLink.className = "row-edit-fk-link";
    foreignKeyLink.target = "_blank";
    foreignKeyLink.rel = "noopener noreferrer";
    foreignKeyLinkWrap.appendChild(foreignKeyLink);
    meta.appendChild(foreignKeyLinkWrap);
    updateRowEditFieldMetaHidden(meta);
  }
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
    control.addEventListener("input", function () {
      setForeignKeyMetaLink(meta, options.autocompleteUrl, null);
    });
    control.addEventListener("change", function () {
      resolveForeignKeyMetaLink(control, options.autocompleteUrl, meta);
    });
    controlElement.addEventListener(
      "datasette-autocomplete-select",
      function (ev) {
        setForeignKeyMetaLink(
          meta,
          options.autocompleteUrl,
          ev.detail && ev.detail.row,
        );
      },
    );
    resolveForeignKeyMetaLink(control, options.autocompleteUrl, meta);
  }

  if (hasDefaultExpression) {
    var defaultBlock = document.createElement("div");
    defaultBlock.className = "row-edit-default";
    defaultBlock.setAttribute("aria-describedby", metaId);

    var defaultText = document.createElement("span");
    defaultText.className = "row-edit-default-text";
    defaultText.appendChild(document.createTextNode("default "));
    var defaultCode = document.createElement("code");
    defaultCode.className = "row-edit-default-code";
    defaultCode.textContent = defaultExpression;
    defaultText.appendChild(defaultCode);

    var setValueButton = document.createElement("button");
    setValueButton.type = "button";
    setValueButton.className =
      "row-edit-default-button row-edit-default-set-value";
    setValueButton.textContent = "Set value";
    setValueButton.setAttribute("aria-label", "Set value for " + column);

    var customWrap = document.createElement("div");
    customWrap.className = "row-edit-custom-value";
    customWrap.hidden = true;

    var useSqliteDefaultButton = document.createElement("button");
    useSqliteDefaultButton.type = "button";
    useSqliteDefaultButton.className = "row-edit-default-button";
    useSqliteDefaultButton.textContent = "Use default";
    useSqliteDefaultButton.setAttribute(
      "aria-label",
      "Use SQLite default for " + column,
    );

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
  } else {
    controlWrap.appendChild(controlElement);
  }
  if (meta.textContent || options.autocompleteUrl) {
    controlWrap.appendChild(meta);
  }
  field.appendChild(label);
  field.appendChild(controlWrap);
  return field;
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
  state.bulkInsertLink.hidden = !isInsert || isMultiple;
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
  state.cancelButton.disabled = state.isSaving;
  syncRowEditInsertModeUi(state);
  state.cancelButton.textContent =
    rowEditIsMultipleInsert(state) &&
    state.bulkInsertPreviewReady &&
    !state.bulkInsertInserted
      ? "Back"
      : state.bulkInsertInserted
        ? "Close and view table"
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
  state.saveButton.textContent = state.isSaving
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

function valueFromRowEditControl(control) {
  var value = control.value;
  if (rowEditControlValueKind(control) === "binary") {
    return rowEditBinaryValue(value);
  }
  return valueFromRowEditText(
    control.name,
    value,
    rowEditControlValueKind(control),
  );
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
  var values = {};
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
    var value = valueFromRowEditControl(control);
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
  if (
    state.mode === "insert" &&
    state.bulkInsertTextarea &&
    state.bulkInsertTextarea.value.trim()
  ) {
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
  var insertData = tableInsertData() || {};
  var title = rowEditIsMultipleInsert(state)
    ? "Insert multiple rows"
    : "Insert row";
  setRowDialogTitle(
    state.title,
    insertData.tableName ? title + " into " + insertData.tableName : title,
  );
}

function showMultipleRowInsert(state) {
  if (!state || state.mode !== "insert" || state.isSaving) {
    return;
  }
  state.insertMode = "multiple";
  if (state.bulkInsertPreviewReady || state.bulkInsertInserted) {
    resetBulkInsertPreview(state);
  }
  clearRowEditDialogError(state);
  setRowInsertDialogTitle(state);
  syncBulkInsertConflictUi(state);
  syncBulkInsertTextareaValidation(state);
  updateRowEditDialogButtons(state);
  state.bulkInsertTextarea.focus();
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
  var insertData = tableInsertData() || {};
  var primaryKeys = insertData.primaryKeys || [];
  var hasPrimaryKeys = primaryKeys.length > 0;
  var hasPrimaryKeyColumns =
    hasPrimaryKeys &&
    bulkInsertTextIncludesPrimaryKeyColumns(
      state.bulkInsertTextarea.value,
      state.bulkInsertColumnDetails,
      primaryKeys,
    );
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

async function loadBulkInsertTextFile(state, file) {
  if (!file) {
    return;
  }
  try {
    state.bulkInsertTextarea.value = await readTextFile(file);
    state.bulkInsertTextarea.dispatchEvent(
      new Event("input", { bubbles: true }),
    );
    state.bulkInsertTextarea.focus();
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
  var textarea = document.createElement("textarea");
  textarea.value = text;
  textarea.setAttribute("readonly", "");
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
  var wideLabel = document.createElement("span");
  wideLabel.className = "row-edit-copy-template-label-wide";
  wideLabel.textContent = "Copy spreadsheet template";
  state.copyTemplateButton.appendChild(wideLabel);
  var narrowLabel = document.createElement("span");
  narrowLabel.className = "row-edit-copy-template-label-narrow";
  narrowLabel.textContent = "Copy template";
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
  state.bulkInsertPreviewRows = null;
  state.bulkInsertPreviewReady = false;
  state.bulkInsertInserted = false;
  state.bulkInsertInsertedCount = 0;
  state.bulkInsertPreview.hidden = true;
  state.bulkInsertPreview.textContent = "";
  state.bulkInsertProgress.hidden = true;
  state.bulkInsertProgressBar.value = 0;
  state.bulkInsertProgressBar.max = 1;
  state.bulkInsertProgressStatus.textContent = "";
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
    return valueFromRowEditText(column.name, value, "number");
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

function bulkInsertTextIncludesPrimaryKeyColumns(text, columns, primaryKeys) {
  if (!primaryKeys.length || !text.trim()) {
    return false;
  }
  var trimmed = text.trim();
  try {
    if (trimmed[0] === "[" || trimmed[0] === "{") {
      return jsonBulkInsertTextIncludesPrimaryKeyColumns(trimmed, primaryKeys);
    }
    return delimitedBulkInsertTextIncludesPrimaryKeyColumns(
      trimmed,
      columns,
      primaryKeys,
    );
  } catch (_error) {
    return false;
  }
}

function jsonBulkInsertTextIncludesPrimaryKeyColumns(text, primaryKeys) {
  var rows = parseJsonObjectRows(text);
  var seenKeys = {};
  rows.forEach(function (row) {
    Object.keys(row).forEach(function (key) {
      seenKeys[key] = true;
    });
  });
  return primaryKeys.every(function (key) {
    return !!seenKeys[key];
  });
}

function delimitedBulkInsertTextIncludesPrimaryKeyColumns(
  text,
  columns,
  primaryKeys,
) {
  var delimiter = detectBulkInsertDelimiter(text, columns);
  var rows = (
    delimiter === null
      ? splitSingleColumnRows(text)
      : splitDelimitedRows(text, delimiter)
  ).filter(function (row) {
    return !bulkInsertDelimitedRowIsBlank(row);
  });
  if (!rows.length) {
    return false;
  }

  var columnMap = bulkInsertColumnMap(columns);
  var header = rows[0].map(function (value) {
    return value.trim();
  });
  var headerMatches = header.filter(function (name) {
    return !!columnMap[name];
  }).length;
  if (headerMatches > 0) {
    return primaryKeys.every(function (key) {
      return header.indexOf(key) !== -1;
    });
  }

  var headers = columns.map(function (column) {
    return column.name;
  });
  var suppliedColumnCount = rows.reduce(function (count, row) {
    return Math.max(count, row.length);
  }, 0);
  return primaryKeys.every(function (key) {
    var index = headers.indexOf(key);
    return index !== -1 && index < suppliedColumnCount;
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
  var text = state.bulkInsertTextarea.value;
  if (!text.trim()) {
    return null;
  }
  try {
    parseBulkInsertRows(text, state.bulkInsertColumnDetails);
  } catch (error) {
    var message = error.message || "Could not preview rows.";
    return bulkInsertLiveValidationShouldWait(message) ? null : message;
  }
  return null;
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

function parseDelimitedBulkInsertRows(text, columns) {
  var delimiter = detectBulkInsertDelimiter(text, columns);
  var rows = (
    delimiter === null
      ? splitSingleColumnRows(text)
      : splitDelimitedRows(text, delimiter)
  ).filter(function (row) {
    return !bulkInsertDelimitedRowIsBlank(row);
  });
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

  return dataRows.map(function (row, rowIndex) {
    if (row.length > headers.length) {
      throw new Error(
        "Row " +
          (rowIndex + 1) +
          " has " +
          row.length +
          " values, but only " +
          headers.length +
          " columns were provided.",
      );
    }
    var valuesByColumn = {};
    row.forEach(function (value, index) {
      var columnName = headers[index];
      if (columnMap[columnName]) {
        valuesByColumn[columnName] = value;
      }
    });
    return rowObjectForBulkInsert(valuesByColumn, columns);
  });
}

function parseBulkInsertRows(text, columns) {
  var trimmed = text.trim();
  if (!trimmed) {
    throw new Error("Paste rows before previewing.");
  }
  if (trimmed[0] === "[" || trimmed[0] === "{") {
    return parseJsonBulkInsertRows(trimmed, columns);
  }
  return parseDelimitedBulkInsertRows(trimmed, columns);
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

function renderBulkInsertPreview(state, rows) {
  state.bulkInsertPreview.textContent = "";
  var summary = document.createElement("p");
  summary.className = "row-edit-bulk-preview-summary";
  summary.textContent =
    "Previewing " + rows.length + " row" + (rows.length === 1 ? "." : "s.");
  state.bulkInsertPreview.appendChild(summary);

  var tableWrap = document.createElement("div");
  tableWrap.className = "row-edit-bulk-preview-table-wrap";
  var table = document.createElement("table");
  table.className = "row-edit-bulk-preview-table";
  var thead = document.createElement("thead");
  var headerRow = document.createElement("tr");
  state.bulkInsertColumnDetails.forEach(function (column) {
    var th = document.createElement("th");
    th.scope = "col";
    th.textContent = column.name;
    headerRow.appendChild(th);
  });
  thead.appendChild(headerRow);
  table.appendChild(thead);

  var tbody = document.createElement("tbody");
  rows.forEach(function (row) {
    var tr = document.createElement("tr");
    state.bulkInsertColumnDetails.forEach(function (column) {
      var td = document.createElement("td");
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

function previewBulkInsertRows(state) {
  clearRowEditDialogError(state);
  resetBulkInsertPreview(state);
  syncBulkInsertConflictUi(state);
  try {
    var rows = parseBulkInsertRows(
      state.bulkInsertTextarea.value,
      state.bulkInsertColumnDetails,
    );
    state.bulkInsertPreviewRows = rows;
    state.bulkInsertPreviewReady = true;
    renderBulkInsertPreview(state, rows);
    updateRowEditDialogButtons(state);
  } catch (error) {
    showRowEditDialogError(state, error.message || "Could not preview rows.");
    updateRowEditDialogButtons(state);
  }
}

function updateBulkInsertProgress(state, inserted, total) {
  var words = bulkInsertProgressWords(state);
  state.bulkInsertProgress.hidden = false;
  state.bulkInsertProgressBar.max = total || 1;
  state.bulkInsertProgressBar.value = inserted;
  state.bulkInsertProgressStatus.textContent =
    inserted >= total
      ? total + " row" + (total === 1 ? " " : "s ") + words.complete + "."
      : words.active + " " + inserted + " of " + total + " rows...";
}

function bulkInsertBatches(rows, batchSize) {
  var batches = [];
  var size = Math.max(1, batchSize || 1);
  for (var index = 0; index < rows.length; index += size) {
    batches.push(rows.slice(index, index + size));
  }
  return batches;
}

function animateBulkInsertProgress(state, from, to, total, duration) {
  state.bulkInsertProgress.hidden = false;
  state.bulkInsertProgressBar.max = total || 1;
  if (duration <= 0 || !window.requestAnimationFrame) {
    updateBulkInsertProgress(state, to, total);
    return Promise.resolve();
  }

  return new Promise(function (resolve) {
    var startTime = null;
    var step = function (timestamp) {
      if (startTime === null) {
        startTime = timestamp;
      }
      var progress = Math.min((timestamp - startTime) / duration, 1);
      var easedProgress = 1 - Math.pow(1 - progress, 3);
      var value = from + (to - from) * easedProgress;
      var displayValue = progress === 1 ? to : Math.floor(value);
      var words = bulkInsertProgressWords(state);
      state.bulkInsertProgressBar.value = value;
      state.bulkInsertProgressStatus.textContent =
        displayValue >= total
          ? total + " row" + (total === 1 ? " " : "s ") + words.complete + "."
          : words.active + " " + displayValue + " of " + total + " rows...";
      if (progress < 1) {
        window.requestAnimationFrame(step);
      } else {
        updateBulkInsertProgress(state, to, total);
        resolve();
      }
    };
    window.requestAnimationFrame(step);
  });
}

function bulkInsertProgressWords(state) {
  var mode = bulkInsertConflictMode(state);
  if (mode === "upsert") {
    return {
      active: "Upserting",
      complete: "upserted",
    };
  }
  if (mode === "ignore") {
    return {
      active: "Processing",
      complete: "processed",
    };
  }
  return {
    active: "Inserting",
    complete: "inserted",
  };
}

function validateBulkInsertConflictRows(state, rows) {
  if (bulkInsertConflictMode(state) !== "upsert") {
    return null;
  }
  var insertData = tableInsertData() || {};
  var primaryKeys = insertData.primaryKeys || [];
  for (var index = 0; index < rows.length; index += 1) {
    var row = rows[index];
    var missing = primaryKeys.filter(function (key) {
      return (
        !Object.prototype.hasOwnProperty.call(row, key) ||
        row[key] === null ||
        typeof row[key] === "undefined"
      );
    });
    if (missing.length) {
      return (
        "Row " +
        (index + 1) +
        " is missing primary key " +
        missing.join(", ") +
        ". Upsert requires primary key values for every row."
      );
    }
  }
  return null;
}

async function insertBulkPreviewRows(state) {
  if (!state.bulkInsertPreviewRows || state.bulkInsertInserted) {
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

  var rows = state.bulkInsertPreviewRows;
  var validationError = validateBulkInsertConflictRows(state, rows);
  if (validationError) {
    showRowEditDialogError(state, validationError);
    return;
  }
  var total = rows.length;
  var inserted = state.bulkInsertInsertedCount || 0;
  var batches = bulkInsertBatches(
    rows.slice(inserted),
    state.bulkInsertMaxRows,
  );
  var progressAnimationDuration = 500 / Math.max(batches.length, 1);

  clearRowEditDialogError(state);
  updateBulkInsertProgress(state, inserted, total);
  setRowEditDialogSaving(state, true);
  try {
    for (var batchIndex = 0; batchIndex < batches.length; batchIndex += 1) {
      var batch = batches[batchIndex];
      var payload = { rows: batch };
      if (conflictMode === "ignore") {
        payload.ignore = true;
      }
      var response = await fetch(url, {
        method: "POST",
        headers: {
          "Content-Type": "application/json",
          Accept: "application/json",
        },
        body: JSON.stringify(payload),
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
      var previousInserted = inserted;
      inserted += batch.length;
      state.bulkInsertInsertedCount = inserted;
      await animateBulkInsertProgress(
        state,
        previousInserted,
        inserted,
        total,
        progressAnimationDuration,
      );
    }
    state.bulkInsertInserted = true;
    state.shouldReloadOnClose = true;
    state.redirectOnCloseUrl = tableBaseUrl().toString();
    updateBulkInsertProgress(state, inserted, total);
  } catch (error) {
    showRowEditDialogError(state, error.message || "Could not insert rows.");
  } finally {
    setRowEditDialogSaving(state, false);
  }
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

function rowPathFromRowData(row, primaryKeys, columns) {
  if (!row) {
    return null;
  }
  var keys = primaryKeys && primaryKeys.length ? primaryKeys : ["rowid"];
  // SQLite will not convert a text value for a column with no declared type,
  // so numbers in those columns have to be encoded with their type
  var untyped = {};
  (columns || []).forEach(function (column) {
    untyped[column.name] = column.sqlite_type === "BLOB";
  });
  var bits = [];
  for (var i = 0; i < keys.length; i += 1) {
    var key = keys[i];
    // A row with a null primary key has no row path
    var bit =
      typeof row[key] === "undefined"
        ? null
        : encodeKeyValue(row[key], untyped[key]);
    if (bit === null) {
      return null;
    }
    bits.push(bit);
  }
  return bits.join(",");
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

async function saveRowEditDialog(state) {
  if (state.isLoading || state.isSaving || !state.hasLoaded) {
    return;
  }
  if (rowEditIsMultipleInsert(state)) {
    if (!state.bulkInsertPreviewReady) {
      previewBulkInsertRows(state);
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
  setRowEditDialogSaving(state, true);

  try {
    var url =
      state.mode === "insert" ? state.currentInsertUrl : state.currentUpdateUrl;
    if (!url) {
      throw new Error(
        state.mode === "insert"
          ? "Could not find the row insert URL"
          : "Could not find the row update URL",
      );
    }
    var formValues = collectRowFormValues(state);
    var m2mChanges = rowEditM2MChanges(state);
    var hasRowChanges = Object.keys(formValues).length > 0;
    if (state.mode === "edit" && !hasRowChanges && !m2mChanges.length) {
      hideRowMutationStatus();
      state.modal.close();
      return;
    }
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
      var linksOnlyUrl = new URL(url, location.href);
      linksOnlyUrl.searchParams.delete("_message");
      url = linksOnlyUrl.toString();
    }
    clearRowEditM2MErrors(m2mChanges);
    var response = await fetch(url, {
      method: "POST",
      headers: {
        "Content-Type": "application/json",
        Accept: "application/json",
      },
      body: JSON.stringify(payload),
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
    var linkResults = rowEditM2MResults(m2mChanges, data);

    if (state.mode === "insert") {
      var insertData = tableInsertData() || {};
      var insertedRowData =
        data && data.rows && data.rows.length ? data.rows[0] : null;
      var insertedRowId = rowPathFromRowData(
        insertedRowData,
        insertData.primaryKeys || [],
        insertData.columns || [],
      );
      if (!insertedRowId) {
        state.modal.close({ restoreFocus: false });
        var missingIdStatus = showRowMutationStatus(
          state.manager,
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
        var refreshFailedStatus = showRowMutationStatus(
          state.manager,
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
        showRowMutationStatus(state.manager, insertedStatusMessage, false);
        if (addedRow) {
          var insertedFocusTarget =
            addedRow.querySelector('button[data-row-action="edit"]') ||
            addedRow;
          insertedFocusTarget.focus();
        }
      } else {
        state.modal.close({ restoreFocus: false });
        var filteredStatus = showRowMutationStatus(
          state.manager,
          "Inserted row. It does not match the current filters.",
          false,
        );
        filteredStatus.focus();
      }
      return;
    }

    markRowEditFieldsSaved(state);
    var linkSummary = linkResults.length
      ? " " + linkResults.join(". ") + "."
      : "";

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
      showRowMutationStatus(
        state.manager,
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
        ensureRowMutationStatus(state.manager);
      state.currentRow.remove();
      showRowMutationStatus(
        state.manager,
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
  } catch (error) {
    setRowEditDialogSaving(state, false);
    showRowEditDialogError(state, error.message || "Could not save row");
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
          autocompleteUrl: foreignKeyAutocompleteUrl(column),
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

  state.insertMode = "single";
  state.bulkInsertColumnDetails = bulkColumns.slice();
  state.bulkInsertMaxRows = data.maxInsertRows || 100;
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
    state.fields.appendChild(
      createRowEditField(
        column.name,
        "",
        !!column.is_pk,
        column.column_type,
        index,
        {
          autocompleteUrl: foreignKeyAutocompleteUrl(column.name),
          dialog: state.dialog,
          form: state.form,
          defaultExpression: column.default,
          manager: state.manager,
          mode: state.mode,
          notnull: column.notnull,
          primaryKeyReadonly: false,
          sqliteType: column.sqlite_type,
          useSqliteDefault: column.default !== null,
          valueKind: column.value_kind,
        },
      ),
    );
  });

  if (!columns.length) {
    var emptyMessage = document.createElement("p");
    emptyMessage.className = "row-edit-empty";
    emptyMessage.textContent = "This row will use the table defaults.";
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
  var action = document.createElement("span");
  action.className = "row-dialog-action";
  action.textContent = text;
  title.appendChild(action);
  if (!codeText) {
    return;
  }
  title.appendChild(document.createTextNode(" "));
  var code = document.createElement("code");
  code.textContent = codeText;
  title.appendChild(code);
  if (labelText && labelText !== codeText) {
    title.appendChild(document.createTextNode(" "));
    var label = document.createElement("span");
    label.className = "row-dialog-label";
    label.textContent = labelText;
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
  dialog.innerHTML = `
    <div class="modal-header">
      <span class="modal-title" id="row-edit-title">Edit row</span>
    </div>
    <form class="row-edit-form" method="post">
      <p class="row-edit-summary" id="row-edit-summary" hidden></p>
      <p class="row-edit-loading" role="status" aria-live="polite">Loading row...</p>
      <p class="row-edit-error" role="alert" tabindex="-1" hidden></p>
      <div class="modal-body row-edit-fields"></div>
      <div class="modal-body row-edit-bulk" hidden>
        <div class="row-edit-bulk-editor">
          <p class="row-edit-bulk-note"><label for="row-edit-bulk-textarea">Paste TSV, CSV, or JSON</label>. You can also <button type="button" class="button-as-link row-edit-bulk-open-file">open a file</button> or drop it onto this textarea</p>
          <input class="row-edit-bulk-file-input" type="file" accept=".csv,.tsv,.json,.txt,text/csv,text/tab-separated-values,application/json,text/plain" hidden>
          <textarea class="row-edit-input row-edit-bulk-textarea" id="row-edit-bulk-textarea" name="_bulk_rows" rows="12" spellcheck="false"></textarea>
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
          <progress class="row-edit-bulk-progress-bar" value="0" max="1"></progress>
          <p class="row-edit-bulk-progress-status" role="status" aria-live="polite"></p>
        </div>
      </div>
      <div class="modal-footer">
        <a href="#" class="row-edit-mode-link row-edit-bulk-insert" hidden>Insert multiple rows</a>
        <a href="#" class="row-edit-mode-link row-edit-single-insert" hidden>Insert single row</a>
        <button type="button" class="modal-btn modal-btn-ghost row-edit-cancel">Cancel</button>
        <button type="submit" class="modal-btn modal-btn-primary row-edit-save" disabled>Save</button>
      </div>
    </form>
  `;
  document.body.appendChild(modal);

  rowEditDialogState = {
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
    bulkInsertTextarea: dialog.querySelector(".row-edit-bulk-textarea"),
    bulkInsertPreview: dialog.querySelector(".row-edit-bulk-preview"),
    bulkInsertProgress: dialog.querySelector(".row-edit-bulk-progress"),
    bulkInsertProgressBar: dialog.querySelector(".row-edit-bulk-progress-bar"),
    bulkInsertProgressStatus: dialog.querySelector(
      ".row-edit-bulk-progress-status",
    ),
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
    bulkInsertPreviewRows: null,
    bulkInsertPreviewReady: false,
    bulkInsertInserted: false,
    bulkInsertInsertedCount: 0,
    bulkInsertMaxRows: 100,
    shouldReloadOnClose: false,
    redirectOnCloseUrl: null,
    copyTemplateResetTimer: null,
    m2mEditors: [],
    loadId: 0,
    manager: manager,
    isLoading: false,
    isSaving: false,
    hasLoaded: false,
  };

  rowEditDialogState.form.addEventListener("submit", function (ev) {
    ev.preventDefault();
    saveRowEditDialog(rowEditDialogState);
  });

  rowEditDialogState.cancelButton.addEventListener("click", function () {
    if (
      rowEditIsMultipleInsert(rowEditDialogState) &&
      rowEditDialogState.bulkInsertPreviewReady &&
      !rowEditDialogState.bulkInsertInserted &&
      !rowEditDialogState.isSaving
    ) {
      resetBulkInsertPreview(rowEditDialogState);
      updateRowEditDialogButtons(rowEditDialogState);
      rowEditDialogState.bulkInsertTextarea.focus();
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

  rowEditDialogState.bulkInsertTextarea.addEventListener(
    "dragenter",
    function (ev) {
      ev.preventDefault();
      rowEditDialogState.bulkInsertTextarea.classList.add(
        "row-edit-bulk-drop-target",
      );
    },
  );

  rowEditDialogState.bulkInsertTextarea.addEventListener(
    "dragover",
    function (ev) {
      ev.preventDefault();
      rowEditDialogState.bulkInsertTextarea.classList.add(
        "row-edit-bulk-drop-target",
      );
    },
  );

  rowEditDialogState.bulkInsertTextarea.addEventListener(
    "dragleave",
    function () {
      rowEditDialogState.bulkInsertTextarea.classList.remove(
        "row-edit-bulk-drop-target",
      );
    },
  );

  rowEditDialogState.bulkInsertTextarea.addEventListener(
    "drop",
    async function (ev) {
      ev.preventDefault();
      rowEditDialogState.bulkInsertTextarea.classList.remove(
        "row-edit-bulk-drop-target",
      );
      var files = ev.dataTransfer && ev.dataTransfer.files;
      if (!files || !files.length) {
        return;
      }
      await loadBulkInsertTextFile(rowEditDialogState, files[0]);
    },
  );

  rowEditDialogState.bulkInsertTextarea.addEventListener(
    "dragend",
    function () {
      rowEditDialogState.bulkInsertTextarea.classList.remove(
        "row-edit-bulk-drop-target",
      );
    },
  );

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

  modal.beforeClose = function (source) {
    return (
      source === "cancel" || confirmDiscardRowEditChanges(rowEditDialogState)
    );
  };

  dialog.addEventListener("close", function () {
    var state = rowEditDialogState;
    var shouldReloadOnClose = state.shouldReloadOnClose;
    var redirectOnCloseUrl = state.redirectOnCloseUrl;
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
    if (shouldReloadOnClose) {
      if (redirectOnCloseUrl) {
        location.href = redirectOnCloseUrl;
      } else {
        location.reload();
      }
    }
  });

  return rowEditDialogState;
}

async function openRowEditDialog(button, manager) {
  var row = rowElementForActionButton(button);
  if (!row || !row.getAttribute("data-row")) {
    return;
  }
  var state = ensureRowEditDialog(manager);
  if (!state) {
    return;
  }

  state.manager = manager;
  state.mode = "edit";
  state.currentRow = row;
  state.currentRowId = row.getAttribute("data-row") || "";
  state.currentPkPath = rowDisplayLabel(row);
  state.currentInsertUrl = null;
  state.currentUpsertUrl = null;
  state.currentUpdateUrl = rowUpdateUrl(row);
  state.currentFragmentUrl = rowFragmentUrl(row);
  state.insertMode = "single";
  if (state.currentUpdateUrl) {
    state.form.action = new URL(
      state.currentUpdateUrl,
      location.href,
    ).toString();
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
    rowTitleLabel(row),
  );
  state.summary.hidden = true;
  state.summary.textContent = "";
  syncRowEditInsertModeUi(state);

  state.modal.show({ returnFocusTo: button });
  state.cancelButton.focus();

  try {
    var response = await fetch(rowJsonUrl(row), {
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

function openRowInsertDialog(button, manager) {
  var insertData = tableInsertData();
  if (!insertData) {
    return;
  }
  var state = ensureRowEditDialog(manager);
  if (!state) {
    return;
  }

  state.manager = manager;
  state.mode = "insert";
  state.currentRow = null;
  state.currentRowId = null;
  state.currentPkPath = null;
  state.currentInsertUrl = tableInsertUrl();
  state.currentUpsertUrl = tableUpsertUrl();
  state.currentUpdateUrl = null;
  state.currentFragmentUrl = null;
  state.insertMode = "single";
  state.bulkInsertConflictMode = "ignore";
  state.bulkInsertLiveValidationError = null;
  state.bulkInsertTextarea.value = "";
  state.shouldReloadOnClose = false;
  state.redirectOnCloseUrl = null;
  resetBulkInsertPreview(state);

  state.hasLoaded = false;
  state.loadId += 1;

  if (state.currentInsertUrl) {
    state.form.action = new URL(
      state.currentInsertUrl,
      location.href,
    ).toString();
  } else {
    state.form.removeAttribute("action");
  }

  clearRowEditDialogError(state);
  setRowEditDialogLoading(state, false);
  destroyRowEditFields(state);
  state.dialog.removeAttribute("aria-describedby");
  setRowInsertDialogTitle(state);
  state.summary.hidden = true;
  state.summary.textContent = "";
  syncRowEditInsertModeUi(state);

  state.modal.show({ returnFocusTo: button });
  renderRowInsertFields(state, insertData);
}

// Many-to-many link editor
//
// Used for each editable many-to-many relationship in the row edit and
// insert dialogs. It only ever works in deltas: the
// current links are shown a page at a time, and Save sends the staged
// changes with the row, as the m2m key of the row update or insert request,
// {"<name>": {"add", "update", "remove"}}, so they are saved together.

var M2M_EDITOR_PAGE_SIZE = 50;
// The row update and insert APIs accept at most this many add, update and
// remove items in all, across every relationship, in one request
var M2M_MAX_REQUEST_ITEMS = 1000;
var m2mEditorCount = 0;

function m2mValueKey(value) {
  return JSON.stringify(value);
}

// The key of a chip: its value, or {"create": label} for a new row of the
// other table, which has no value yet
function m2mItemKey(item) {
  return item.create !== undefined
    ? m2mValueKey({ create: item.create })
    : m2mValueKey(item.value);
}

function m2mDisplayLabel(label, value) {
  if (label === null || typeof label === "undefined" || label === "") {
    return String(value);
  }
  return String(label);
}

function m2mOtherTableUrl(relation, entry) {
  if (relation.autocomplete_url) {
    return relation.autocomplete_url.replace(/\/-\/autocomplete\/?$/, "");
  }
  if (entry && entry.url) {
    return entry.url.split("?")[0];
  }
  return null;
}

function m2mOtherRowUrl(editor, value) {
  if (!editor.relation.other_column_is_pk || !editor.otherTableUrl) {
    return null;
  }
  var bit = encodeKeyValue(value, false);
  return bit === null ? null : editor.otherTableUrl + "/" + bit;
}

function m2mNumberText(count) {
  return Number(count).toLocaleString("en-US");
}

function m2mPluralize(count, singular, plural) {
  return count === 1 ? singular : plural;
}

// Extra columns: the junction table's columns other than its two foreign
// keys, such as a role. Each item carries their values as throughRows, a
// list with one object per junction row (normally exactly one), and
// junctionRows, the number of junction rows the link stands for, with
// junctionRowsMore if there are more than that.

// Longest value shown in a chip, and in the message about a removal
var M2M_CHIP_VALUE_LENGTH = 28;
var M2M_MESSAGE_VALUE_LENGTH = 80;

function m2mTruncate(text, max) {
  text = String(text).replace(/\s+/g, " ").trim();
  return text.length > max ? text.slice(0, max - 1).trimEnd() + "…" : text;
}

function m2mNormalizeThrough(through, junctionRows) {
  var rows = [];
  if (Array.isArray(through)) {
    rows = through.filter(function (row) {
      return row && typeof row === "object";
    });
  } else if (through && typeof through === "object") {
    rows = [through];
  }
  return {
    throughRows: rows,
    junctionRows:
      typeof junctionRows === "number" ? junctionRows : rows.length || 1,
  };
}

// [{name, value}] for the non-null extra column values of one junction row
function m2mExtraValues(editor, row) {
  var values = [];
  (editor.extraColumns || []).forEach(function (column) {
    if (!row || !Object.prototype.hasOwnProperty.call(row, column.name)) {
      return;
    }
    var value = row[column.name];
    if (value === null || typeof value === "undefined" || value === "") {
      return;
    }
    values.push({
      name: column.name,
      value: String(value),
      // Numbers mean little without their column name: "stars: 4"
      named: typeof value === "number",
    });
  });
  return values;
}

function m2mItemHasExtraData(editor, item) {
  return (item.throughRows || []).some(function (row) {
    return m2mExtraValues(editor, row).length > 0;
  });
}

function m2mExtraValuesText(values, max) {
  return values
    .map(function (bit) {
      return bit.name + ": " + (max ? m2mTruncate(bit.value, max) : bit.value);
    })
    .join(", ");
}

// The extra column values a chip shows: what is in the database, with any
// staged edit applied, or the values set for a new link
function m2mItemShownValues(editor, item, kind) {
  if (kind === "new") {
    return item.through || {};
  }
  var values = Object.assign({}, (item.throughRows || [])[0] || {});
  var edit =
    kind === "edited" ? editor.edited.get(m2mValueKey(item.value)) : null;
  return edit ? Object.assign(values, edit) : values;
}

// "2", or "10+" when there are more junction rows than were fetched
function m2mJunctionRowsText(item) {
  return m2mNumberText(item.junctionRows) + (item.junctionRowsMore ? "+" : "");
}

// Shown in the chip after the label: "Lead", "Editor · Editorial", or
// "2 rows" for a link that stands for more than one junction row
function m2mChipExtraText(editor, item, kind) {
  if (item.junctionRows > 1) {
    return m2mJunctionRowsText(item) + " rows";
  }
  return m2mExtraValues(editor, m2mItemShownValues(editor, item, kind))
    .map(function (bit) {
      var value = m2mTruncate(bit.value, M2M_CHIP_VALUE_LENGTH);
      return bit.named ? bit.name + ": " + value : value;
    })
    .join(" · ");
}

// Every extra column value, for the chip's tooltip and description
function m2mExtraDescription(editor, item, max, kind) {
  var rows = item.throughRows || [];
  if (kind === "new" || kind === "edited") {
    rows = [m2mItemShownValues(editor, item, kind)];
  }
  if (item.junctionRows > 1) {
    var lines = [
      m2mJunctionRowsText(item) + " " + editor.relation.junction + " rows:",
    ];
    rows.forEach(function (row, index) {
      var text = m2mExtraValuesText(m2mExtraValues(editor, row), max);
      lines.push(index + 1 + ". " + (text || "no values"));
    });
    if (item.junctionRowsMore) {
      lines.push("and more");
    } else if (rows.length < item.junctionRows) {
      lines.push(
        "and " + m2mNumberText(item.junctionRows - rows.length) + " more",
      );
    }
    return lines.join("\n");
  }
  return m2mExtraValuesText(m2mExtraValues(editor, rows[0]), max);
}

// ", deleting role: Lead" - what a removal deletes along with the link
function m2mRemovalDetail(editor, item) {
  var rows = item.throughRows || [];
  if (item.junctionRows > 1) {
    var text =
      ", deleting " +
      m2mJunctionRowsText(item) +
      " " +
      editor.relation.junction +
      " rows";
    var parts = rows.map(function (row, index) {
      return (
        "(" +
        (index + 1) +
        ") " +
        (m2mExtraValuesText(
          m2mExtraValues(editor, row),
          M2M_MESSAGE_VALUE_LENGTH,
        ) || "no values")
      );
    });
    if (m2mItemHasExtraData(editor, item)) {
      text +=
        (rows.length < item.junctionRows || item.junctionRowsMore
          ? ", including "
          : ": ") + parts.join(" ");
    }
    return text;
  }
  var values = m2mExtraValues(editor, rows[0]);
  if (!values.length) {
    return "";
  }
  return ", deleting " + m2mExtraValuesText(values, M2M_MESSAGE_VALUE_LENGTH);
}

// "New links are saved with role empty."
function m2mNewLinksNote(editor) {
  var empty = [];
  var defaults = [];
  (editor.extraColumns || []).forEach(function (column) {
    (column.has_default ? defaults : empty).push(column.name);
  });
  var bits = [];
  if (empty.length) {
    bits.push(m2mJoinNames(empty) + " empty");
  }
  if (defaults.length) {
    bits.push(
      m2mJoinNames(defaults) +
        " set to " +
        m2mPluralize(defaults.length, "its default", "their defaults"),
    );
  }
  return bits.length
    ? "New links are saved with " + bits.join(" and ") + "."
    : "";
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

// "the movie_crew table", linking to it
function m2mJunctionTableLink(editor) {
  var junctionUrl = m2mJunctionTableUrl(editor);
  var link = document.createElement(junctionUrl ? "a" : "span");
  if (junctionUrl) {
    link.href = junctionUrl;
    link.target = "_blank";
    link.rel = "noopener noreferrer";
  }
  link.textContent = "the " + editor.relation.junction + " table";
  return link;
}

function m2mJunctionTableUrl(editor) {
  if (!editor.otherTableUrl) {
    return null;
  }
  return editor.otherTableUrl.replace(
    /\/[^/]*$/,
    "/" + tildeEncode(editor.relation.junction),
  );
}

// /db/other.json?_m2m.junction=key&... for the rows linked to this row
function m2mLinkedRowsUrl(editor, options) {
  options = options || {};
  var url = new URL(editor.entryUrl, location.href);
  url.pathname = url.pathname.replace(/\/$/, "") + ".json";
  var relation = editor.relation;
  var otherColumn = relation.other_column;
  url.searchParams.set("_shape", "objects");
  url.searchParams.set("_size", String(options.size || M2M_EDITOR_PAGE_SIZE));
  url.searchParams.set("_sort_desc", otherColumn);
  url.searchParams.append("_col", otherColumn);
  if (relation.label_column && relation.label_column !== otherColumn) {
    url.searchParams.append("_col", relation.label_column);
  }
  ["_nom2m", "_nocount", "_nofacet", "_nosuggest"].forEach(function (key) {
    url.searchParams.set(key, "1");
  });
  if (editor.extraColumns.length && !options.values) {
    // Each row gets the junction row's extra columns as
    // "_m2m.NAME.through": an object, or a list if the pair is not unique
    url.searchParams.set("_extra", "m2m_through");
  }
  if (options.filter) {
    url.searchParams.set(
      (relation.label_column || otherColumn) + "__contains",
      options.filter,
    );
  }
  if (options.before !== undefined) {
    // Keyset paging that continues from the items the server rendered,
    // which are ordered by the far key, descending
    url.searchParams.set(otherColumn + "__lt", String(options.before));
  }
  if (options.values) {
    url.searchParams.set(otherColumn + "__in", JSON.stringify(options.values));
  }
  if (options.next) {
    url.searchParams.set("_next", options.next);
  }
  return url.toString();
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

// A page of linked rows. If the junction rows with their extra column
// values could not be read (m2m_through_error) the rows have no through
// values, so the page is an error rather than chips without them
async function m2mFetchLinkedRows(editor, options) {
  var data = await m2mFetchJson(m2mLinkedRowsUrl(editor, options));
  if (data && data.m2m_through_error) {
    throw new Error(data.m2m_through_error);
  }
  return data;
}

function m2mItemFromTableRow(editor, row) {
  var relation = editor.relation;
  var value = row[relation.other_column];
  var throughKey = Object.keys(row).find(function (key) {
    return /^_*_m2m\..+\.through$/.test(key);
  });
  var through = m2mNormalizeThrough(throughKey ? row[throughKey] : null);
  return {
    value: value,
    label: m2mDisplayLabel(
      relation.label_column ? row[relation.label_column] : null,
      value,
    ),
    url: m2mOtherRowUrl(editor, value),
    throughRows: through.throughRows,
    junctionRows: through.junctionRows,
    // Only the first 10 junction rows of a pair are read
    junctionRowsMore: !!(throughKey && row[throughKey + "_truncated"]),
  };
}

// An item of the m2m extra, with one entry in links for each junction row.
// Links have their extra column values as through, when there are any
function m2mItemFromEntry(item) {
  var through = m2mNormalizeThrough(
    (item.links || []).map(function (link) {
      return link.through;
    }),
  );
  return {
    value: item.value,
    label: m2mDisplayLabel(item.label, item.value),
    url: item.url || null,
    throughRows: through.throughRows,
    junctionRows: through.junctionRows,
    junctionRowsMore: !!item.links_truncated,
  };
}

function m2mEditorHasChanges(editor) {
  return (
    editor.added.size > 0 ||
    editor.removed.size > 0 ||
    m2mEditorUpdates(editor).length > 0
  );
}

// Staged edits of extra columns, apart from links that will be removed,
// as items for the write API's update list
function m2mEditorUpdates(editor) {
  var updates = [];
  editor.edited.forEach(function (through, key) {
    if (!editor.removed.has(key)) {
      updates.push({ value: JSON.parse(key), through: through });
    }
  });
  return updates;
}

function m2mEditorDelta(editor) {
  return {
    add: Array.from(editor.added.values()).map(function (item) {
      var hasThrough = item.through && Object.keys(item.through).length;
      if (item.create !== undefined) {
        // A new row of the other table, created from its label
        var create = {};
        create[editor.relation.create_label_column] = item.create;
        return hasThrough
          ? { create: create, through: item.through }
          : { create: create };
      }
      if (hasThrough) {
        return { value: item.value, through: item.through };
      }
      return item.value;
    }),
    remove: Array.from(editor.removed.values()).map(function (item) {
      return item.value;
    }),
    update: m2mEditorUpdates(editor),
  };
}

function m2mEditorSetMessage(editor, message, isError, isDeletion) {
  editor.message.textContent = message || "";
  editor.message.hidden = !message;
  editor.message.classList.toggle("m2m-editor-message-error", !!isError);
  // Saving will delete extra column values along with the link
  editor.message.classList.toggle("m2m-editor-message-deletes", !!isDeletion);
}

function m2mEditorSummaryText(editor) {
  var tableName = editor.relation.table;
  var bits = [];
  var total = editor.total;
  if (!total && !editor.added.size) {
    bits.push(editor.insertMode ? "No links yet" : "Nothing linked yet");
  } else if (total) {
    bits.push(
      m2mNumberText(total) + (editor.totalCapped ? "+" : "") + " linked",
    );
    if (editor.filterText) {
      bits.push(
        m2mNumberText(editor.filterItems ? editor.filterItems.length : 0) +
          (editor.filterHasMore ? "+" : "") +
          " " +
          m2mPluralize(
            editor.filterItems ? editor.filterItems.length : 0,
            "match",
            "matches",
          ),
      );
    } else if (editor.loaded.length < total) {
      bits.push("showing " + m2mNumberText(editor.loaded.length));
    }
  }
  var changes = [];
  if (editor.added.size) {
    changes.push(editor.added.size + " to add");
  }
  if (editor.removed.size) {
    changes.push(editor.removed.size + " to remove");
  }
  var updates = m2mEditorUpdates(editor).length;
  if (updates) {
    changes.push(updates + " to change");
  }
  if (changes.length) {
    bits.push(changes.join(", "));
  }
  if (!bits.length) {
    bits.push(tableName);
  }
  return bits.join(" · ");
}

// Text for an edit button: "Edit role for Ada", "Edit job, department and
// credited for Grace"
function m2mEditLabel(editor, label) {
  return (
    "Edit " +
    m2mJoinNames(
      editor.extraColumns.map(function (column) {
        return column.name;
      }),
    ) +
    " for " +
    label
  );
}

// kind is "linked", "edited" (linked, with staged changes to its extra
// columns), "new" or "removed"
function m2mCreateChip(editor, item, kind) {
  var key = m2mItemKey(item);
  var label = m2mDisplayLabel(item.label, item.value);
  var chip = document.createElement("li");
  chip.className = "m2m-chip";
  if (kind !== "linked") {
    chip.classList.add("m2m-chip-" + kind);
  }
  if (editor.form && editor.form.key === key) {
    chip.classList.add("m2m-chip-editing");
  }
  chip.dataset.key = key;

  // The name links to the related row; the values after it open the form
  var text = document.createElement(kind === "removed" ? "s" : "span");
  text.className = "m2m-chip-label";
  var name;
  if (item.url && kind !== "removed") {
    name = document.createElement("a");
    name.href = item.url;
    name.target = "_blank";
    name.rel = "noopener noreferrer";
  } else {
    name = document.createElement("span");
  }
  name.className = "m2m-chip-name";
  name.textContent = label;
  text.appendChild(name);
  var editable = m2mChipEditable(editor, kind);
  var title = label;
  var describedBy = null;
  if (editor.extraColumns.length) {
    var extraText = m2mChipExtraText(editor, item, kind);
    if (extraText) {
      var extra = document.createElement("span");
      extra.className = "m2m-chip-extra";
      extra.textContent = " · " + extraText;
      // The description below is read instead
      extra.setAttribute("aria-hidden", "true");
      if (editable) {
        extra.classList.add("m2m-chip-extra-editable");
        extra.dataset.chipAction = "edit";
      }
      text.appendChild(extra);
    }
    var description = m2mExtraDescription(editor, item, null, kind);
    if (description) {
      title += "\n" + description;
      var hidden = document.createElement("span");
      hidden.className = "m2m-visually-hidden";
      m2mEditorCount += 1;
      hidden.id = "m2m-chip-extra-" + m2mEditorCount;
      hidden.textContent = description.replace(/\n/g, "; ");
      chip.appendChild(hidden);
      describedBy = hidden.id;
    }
    if (kind === "removed") {
      var detail = m2mRemovalDetail(editor, item);
      if (detail) {
        title += "\n\n" + m2mSentence("Will be removed when you save" + detail);
      }
    } else if (kind === "new" && !m2mExtraEditable(editor)) {
      title += "\n" + m2mNewLinksNote(editor);
    } else if (kind === "edited") {
      title += "\n\nChanged, will be saved when you save.";
    }
  }
  if (item.create !== undefined) {
    title += "\n" + m2mCreateNote(editor);
  }
  text.title = title;
  if (describedBy) {
    name.setAttribute("aria-describedby", describedBy);
  }
  chip.appendChild(text);

  if (kind !== "linked") {
    var badge = document.createElement("span");
    badge.className = "m2m-chip-badge";
    badge.textContent = kind;
    chip.appendChild(badge);
  }

  var actions = [];
  if (editable) {
    actions.push({
      name: "edit",
      text: "✎",
      label: m2mEditLabel(editor, label),
    });
  }
  if (kind === "edited") {
    actions.push({
      name: "unedit",
      text: "↺",
      label: "Undo changes to " + label,
    });
  }
  if (kind === "new") {
    actions.push({
      name: "unadd",
      text: "×",
      label:
        (item.create !== undefined ? "Don't create " : "Don't add ") + label,
    });
  } else if (kind === "removed") {
    actions.push({ name: "undo", text: "↺", label: "Undo removing " + label });
  } else if (editor.canRemove) {
    actions.push({ name: "remove", text: "×", label: "Remove " + label });
  }
  actions.forEach(function (action) {
    var button = document.createElement("button");
    button.type = "button";
    button.className = "m2m-chip-button m2m-chip-" + action.name;
    button.dataset.chipAction = action.name;
    button.setAttribute("aria-label", action.label);
    button.title = action.label;
    if (describedBy) {
      button.setAttribute("aria-describedby", describedBy);
    }
    if (action.name === "edit") {
      button.setAttribute(
        "aria-expanded",
        editor.form && editor.form.key === key ? "true" : "false",
      );
    }
    var glyph = document.createElement("span");
    glyph.setAttribute("aria-hidden", "true");
    glyph.textContent = action.text;
    button.appendChild(glyph);
    chip.appendChild(button);
  });
  return chip;
}

function m2mEditorVisibleItems(editor) {
  return editor.filterText ? editor.filterItems || [] : editor.loaded;
}

function m2mEditorRender(editor, focus) {
  var list = editor.chips;
  list.textContent = "";
  // Every staged change is shown, whatever the filter
  editor.added.forEach(function (item) {
    list.appendChild(m2mCreateChip(editor, item, "new"));
  });
  var visible = m2mEditorVisibleItems(editor);
  m2mEditorStagedNotVisible(editor, visible)
    .concat(visible)
    .forEach(function (item) {
      var key = m2mValueKey(item.value);
      // A staged removal wins over a staged edit, which comes back on undo
      var kind = editor.removed.has(key)
        ? "removed"
        : editor.edited.has(key)
          ? "edited"
          : "linked";
      list.appendChild(m2mCreateChip(editor, item, kind));
    });
  if (editor.form) {
    // The form for one link goes directly after its chip
    var formChip = null;
    list.querySelectorAll(".m2m-chip").forEach(function (chip) {
      if (chip.dataset.key === editor.form.key) {
        formChip = chip;
      }
    });
    list.insertBefore(
      editor.form.element,
      formChip ? formChip.nextSibling : list.firstChild,
    );
  }
  list.hidden = !list.children.length;

  var hasMore = editor.filterText ? editor.filterHasMore : editor.hasMore;
  editor.moreButton.hidden = !hasMore;
  editor.moreButton.disabled = editor.isLoadingMore;
  editor.moreButton.textContent = editor.isLoadingMore
    ? "Loading..."
    : "Show " + M2M_EDITOR_PAGE_SIZE + " more";
  if (editor.filterWrap) {
    editor.filterWrap.hidden = !editor.showFilter;
  }
  editor.summary.textContent = m2mEditorSummaryText(editor);
  if (editor.newLinksNote) {
    editor.newLinksNote.hidden = !editor.added.size;
  }
  if (editor.busy) {
    // Chips rendered while saving, such as by a late response
    m2mEditorDisableControls(editor);
  }

  if (focus) {
    var target = null;
    if (focus.key) {
      list.querySelectorAll(".m2m-chip").forEach(function (chip) {
        if (!target && chip.dataset.key === focus.key) {
          target =
            (focus.action &&
              chip.querySelector(
                '.m2m-chip-button[data-chip-action="' + focus.action + '"]',
              )) ||
            chip.querySelector(".m2m-chip-button:not(.m2m-chip-edit)") ||
            chip.querySelector(".m2m-chip-button");
        }
      });
    }
    if (!target && typeof focus.index === "number") {
      var buttons = list.querySelectorAll(
        ".m2m-chip > .m2m-chip-button:not(.m2m-chip-edit)",
      );
      target =
        buttons[Math.min(focus.index, buttons.length - 1)] ||
        editor.input ||
        null;
    }
    if (target) {
      target.focus();
    }
  }
}

// Disables every control of the editor while the row is being saved, or
// enables them again
function m2mEditorSetBusy(editor, busy) {
  editor.busy = !!busy;
  editor.element.classList.toggle("m2m-editor-busy", editor.busy);
  editor.element.setAttribute("aria-busy", editor.busy ? "true" : "false");
  if (editor.busy) {
    m2mEditorDisableControls(editor);
  } else {
    editor.element
      .querySelectorAll("[data-m2m-busy-disabled]")
      .forEach(function (control) {
        control.disabled = false;
        control.removeAttribute("data-m2m-busy-disabled");
      });
    // Controls that are disabled for reasons of their own get them back
    m2mEditorRender(editor);
  }
}

function m2mEditorDisableControls(editor) {
  editor.element
    .querySelectorAll("button, input, select, textarea")
    .forEach(function (control) {
      if (!control.disabled) {
        control.disabled = true;
        control.setAttribute("data-m2m-busy-disabled", "");
      }
    });
}

function m2mEditorChanged(editor) {
  if (editor.onChange) {
    editor.onChange(editor);
  }
}

function m2mEditorChipIndex(editor, chip) {
  if (!chip) {
    return 0;
  }
  return Array.prototype.indexOf.call(
    editor.chips.querySelectorAll(".m2m-chip"),
    chip,
  );
}

function m2mEditorFindItem(editor, key) {
  var items = editor.loaded.concat(editor.filterItems || []);
  for (var i = 0; i < items.length; i += 1) {
    if (m2mValueKey(items[i].value) === key) {
      return items[i];
    }
  }
  return (editor.stagedItems && editor.stagedItems.get(key)) || null;
}

// Links with a staged removal or edit that the filter or paging would
// not show: they are shown anyway, after the links to add, so everything
// Save will send is in view and the summary matches the chips
function m2mEditorStagedNotVisible(editor, visible) {
  var shown = new Set(
    visible.map(function (item) {
      return m2mValueKey(item.value);
    }),
  );
  var items = [];
  editor.stagedItems.forEach(function (item, key) {
    if (
      !shown.has(key) &&
      (editor.removed.has(key) || editor.edited.has(key))
    ) {
      items.push(item);
    }
  });
  return items;
}

function m2mEditorHandleChipAction(editor, button) {
  var chip = button.closest(".m2m-chip");
  var key = chip.dataset.key;
  var action = button.dataset.chipAction;
  var index = m2mEditorChipIndex(editor, chip);
  if (action === "edit") {
    m2mEditorOpenForm(editor, key);
    return;
  }
  if (editor.form && editor.form.key === key) {
    m2mEditorCloseForm(editor);
  }
  if (action === "unedit") {
    var editedItem = m2mEditorFindItem(editor, key);
    editor.edited.delete(key);
    m2mEditorSetMessage(
      editor,
      "Changes to " + (editedItem ? editedItem.label : "it") + " undone.",
    );
    m2mEditorRender(editor, { key: key });
  } else if (action === "unadd") {
    var addedItem = editor.added.get(key);
    editor.added.delete(key);
    m2mEditorSetMessage(
      editor,
      (addedItem ? addedItem.label : "It") + " will not be added.",
    );
    m2mEditorRender(editor, { index: index });
  } else if (action === "remove") {
    var item = m2mEditorFindItem(editor, key);
    if (!item) {
      return;
    }
    editor.removed.set(key, item);
    editor.stagedItems.set(key, item);
    m2mEditorSetMessage(
      editor,
      m2mSentence(
        item.label +
          " will be removed when you save" +
          m2mRemovalDetail(editor, item),
      ),
      false,
      !!m2mRemovalDetail(editor, item),
    );
    m2mEditorRender(editor, { key: key });
  } else if (action === "undo") {
    var removedItem = editor.removed.get(key);
    editor.removed.delete(key);
    m2mEditorSetMessage(
      editor,
      (removedItem ? removedItem.label : "It") + " will stay linked.",
    );
    m2mEditorRender(editor, { key: key });
  }
  m2mEditorChanged(editor);
}

function m2mEditorFlashChip(editor, key) {
  editor.chips.querySelectorAll(".m2m-chip").forEach(function (chip) {
    if (chip.dataset.key === key) {
      chip.classList.remove("m2m-chip-flash");
      // Restart the animation
      void chip.offsetWidth;
      chip.classList.add("m2m-chip-flash");
      chip.scrollIntoView({ block: "nearest" });
    }
  });
}

// Before staging another link, the open extra columns form must be
// applied: only one form is open at a time, and a link staged while an
// invalid form stays open would never be shown or have its form opened.
// Returns false, leaving that form open with its errors, if it cannot be
// applied, so nothing is staged.
function m2mEditorFinishOpenForm(editor, label) {
  var form = editor.form;
  if (!form || m2mEditorApplyForm(editor)) {
    return true;
  }
  m2mEditorSetMessage(
    editor,
    editor.message.textContent +
      " Finish or cancel " +
      form.item.label +
      " before adding " +
      label +
      ".",
    true,
  );
  return false;
}

// Returns false if nothing was staged because another link's form must be
// finished first
function m2mEditorAddRow(editor, row) {
  var otherColumn = editor.relation.other_column;
  var pks = (row && row.pks) || {};
  if (!Object.prototype.hasOwnProperty.call(pks, otherColumn)) {
    m2mEditorSetMessage(editor, "That row cannot be linked from here.", true);
    return;
  }
  var value = pks[otherColumn];
  var key = m2mValueKey(value);
  var label = m2mDisplayLabel(row.label, value);
  if (editor.removed.has(key)) {
    editor.removed.delete(key);
    m2mEditorSetMessage(editor, label + " will stay linked.");
  } else if (editor.added.has(key)) {
    m2mEditorSetMessage(editor, label + " is already going to be added.");
    m2mEditorFlashChip(editor, key);
    return;
  } else if (editor.linkedKeys.has(key)) {
    m2mEditorSetMessage(editor, label + " is already linked.");
    m2mEditorFlashChip(editor, key);
    return;
  } else {
    if (!m2mEditorFinishOpenForm(editor, label)) {
      return false;
    }
    editor.added.set(key, {
      value: value,
      label: label,
      url: m2mOtherRowUrl(editor, value),
      throughRows: [],
      junctionRows: 1,
      through: {},
      // Until its form is first confirmed, cancelling it means "don't add"
      unconfirmed: m2mExtraEditable(editor),
    });
    m2mEditorSetMessage(
      editor,
      label +
        (editor.insertMode
          ? " will be linked to the new row."
          : " will be added when you save."),
    );
    if (m2mExtraEditable(editor)) {
      m2mEditorChanged(editor);
      m2mEditorOpenForm(editor, key);
      return;
    }
  }
  m2mEditorRender(editor);
  m2mEditorFlashChip(editor, key);
  m2mEditorChanged(editor);
}

// Text about a staged new row of the other table
function m2mCreateNote(editor) {
  return (
    "A new " +
    editor.relation.table +
    " row, created " +
    (editor.insertMode ? "along with the new row." : "when you save.")
  );
}

// The "+ Create tags row" suggestion: stages a new row of the other table,
// with this label, and a link to it. Nothing is written until the dialog is
// saved. The same text twice is one chip.
function m2mEditorAddCreate(editor, label) {
  label = String(label || "").trim();
  if (!label || !editor.canCreate) {
    return;
  }
  var key = m2mItemKey({ create: label });
  if (editor.added.has(key)) {
    m2mEditorSetMessage(editor, label + " is already going to be created.");
    m2mEditorFlashChip(editor, key);
    return;
  }
  if (!m2mEditorFinishOpenForm(editor, label)) {
    return false;
  }
  editor.added.set(key, {
    value: null,
    create: label,
    label: label,
    url: null,
    throughRows: [],
    junctionRows: 1,
    through: {},
    unconfirmed: m2mExtraEditable(editor),
  });
  m2mEditorSetMessage(
    editor,
    "A new " +
      editor.relation.table +
      " row " +
      JSON.stringify(label) +
      " will be created and linked " +
      (editor.insertMode ? "to the new row." : "when you save."),
  );
  if (m2mExtraEditable(editor)) {
    m2mEditorChanged(editor);
    m2mEditorOpenForm(editor, key);
    return;
  }
  m2mEditorRender(editor);
  m2mEditorFlashChip(editor, key);
  m2mEditorChanged(editor);
}

// The "+ Create tags row" action for the suggestions, unless a suggestion
// already has exactly this label, ignoring case
function m2mEditorCreateAction(editor, query, rows) {
  query = String(query || "").trim();
  if (!editor.canCreate || !query) {
    return null;
  }
  var lower = query.toLowerCase();
  var otherColumn = editor.relation.other_column;
  var exact = rows.some(function (row) {
    var pks = (row && row.pks) || {};
    return [row && row.label, pks[otherColumn]].some(function (text) {
      return (
        text !== null &&
        text !== undefined &&
        String(text).trim().toLowerCase() === lower
      );
    });
  });
  if (exact) {
    return null;
  }
  return {
    _action: "create",
    _actionLabel:
      "+ Create " + editor.relation.table + " row " + JSON.stringify(query),
    label: query,
  };
}

// Text left in the search box that was never turned into a chip. Returns
// the error to show under it, or null. Asks the other table whether
// anything matches, so the message does not claim nothing does.
async function m2mEditorLeftoverError(editor) {
  if (!editor.input) {
    return null;
  }
  var text = editor.input.value.trim();
  if (!text) {
    return null;
  }
  var matches = null;
  try {
    var url = new URL(editor.relation.autocomplete_url, location.href);
    url.searchParams.set("q", text);
    var data = await m2mFetchJson(url.toString());
    matches = ((data && data.rows) || []).length;
  } catch (_error) {
    matches = null;
  }
  if (matches === 0) {
    return (
      "No " +
      editor.relation.table +
      " row matches " +
      JSON.stringify(text) +
      (editor.canCreate
        ? ". Pick a suggestion, create it, or clear this box."
        : ". Pick a suggestion or clear this box.")
    );
  }
  return "Pick a suggestion or clear this box.";
}

function m2mEditorSetInputError(editor, message) {
  if (!editor.input || !editor.inputError) {
    return;
  }
  editor.inputError.textContent = message || "";
  editor.inputError.hidden = !message;
  if (message) {
    editor.input.setAttribute("aria-invalid", "true");
  } else {
    editor.input.removeAttribute("aria-invalid");
  }
}

// Extra columns can be set on new links, and edited on existing links
// with can_update, when each pair of rows can only be linked once
function m2mExtraEditable(editor) {
  return editor.extraColumns.length > 0 && editor.uniquePair;
}

function m2mChipEditable(editor, kind) {
  if (!m2mExtraEditable(editor)) {
    return false;
  }
  if (kind === "new") {
    return true;
  }
  return (kind === "linked" || kind === "edited") && editor.canUpdate;
}

// The inline form for a link's extra columns, using the same fields as
// the row edit dialog. Done and Cancel only stage the change.
function m2mEditorOpenForm(editor, key) {
  if (editor.form) {
    if (editor.form.key === key) {
      m2mFocusFormField(editor.form);
      return;
    }
    // Only one at a time: keep the open one if it cannot be applied
    if (!m2mEditorApplyForm(editor)) {
      return;
    }
  }
  var isNew = editor.added.has(key);
  var item = isNew ? editor.added.get(key) : m2mEditorFindItem(editor, key);
  if (!item) {
    return;
  }
  var original = isNew ? {} : (item.throughRows || [])[0] || {};
  var staged = isNew ? item.through || {} : editor.edited.get(key) || {};
  m2mEditorCount += 1;
  var idPrefix = "m2m-form-" + m2mEditorCount;
  var element = document.createElement("li");
  element.className = "m2m-chip-form";
  element.setAttribute("role", "group");
  var heading = document.createElement("p");
  heading.className = "m2m-chip-form-heading";
  heading.id = idPrefix + "-heading";
  heading.textContent =
    (item.create !== undefined
      ? "New " + editor.relation.table + " row "
      : isNew
        ? "New link to "
        : "") + m2mDisplayLabel(item.label, item.value);
  element.setAttribute("aria-labelledby", heading.id);
  element.appendChild(heading);
  var fields = [];
  editor.extraColumns.forEach(function (column, index) {
    var has = Object.prototype.hasOwnProperty.call(staged, column.name);
    // A new link has no current value, so its fields start blank
    var value = has ? staged[column.name] : isNew ? "" : original[column.name];
    if (typeof value === "undefined") {
      value = null;
    }
    var hasDefault = column.default !== null && column.default !== undefined;
    var field = createRowEditField(
      column.name,
      value,
      false,
      column.column_type || null,
      idPrefix + "-" + index,
      {
        autocompleteUrl: column.autocomplete_url || null,
        dialog: editor.dialog,
        form: null,
        manager: editor.manager,
        mode: isNew ? "insert" : "edit",
        notnull: column.notnull,
        sqliteType: column.sqlite_type,
        defaultExpression: isNew && hasDefault ? column.default : null,
        useSqliteDefault: isNew && hasDefault && !has,
        valueKind:
          value === "" && isNew
            ? /^(INTEGER|REAL|NUMERIC)$/.test(column.sqlite_type || "")
              ? "number"
              : "string"
            : undefined,
        omitIfBlank: isNew && !column.notnull,
      },
    );
    field.classList.add("m2m-chip-form-field");
    var control = field.querySelector(".row-edit-input");
    fields.push({
      column: column,
      field: field,
      control: control,
      api: field._datasetteColumnFormField,
    });
    element.appendChild(field);
  });
  var buttons = document.createElement("div");
  buttons.className = "m2m-chip-form-buttons";
  var done = document.createElement("button");
  done.type = "button";
  done.className = "m2m-chip-form-done";
  done.textContent = "Done";
  var cancel = document.createElement("button");
  cancel.type = "button";
  cancel.className = "m2m-chip-form-cancel";
  cancel.textContent = "Cancel";
  buttons.appendChild(done);
  buttons.appendChild(cancel);
  element.appendChild(buttons);
  var form = {
    key: key,
    isNew: isNew,
    item: item,
    original: original,
    element: element,
    fields: fields,
  };
  done.addEventListener("click", function () {
    m2mEditorApplyForm(editor, { focus: true });
  });
  cancel.addEventListener("click", function () {
    m2mEditorCancelForm(editor);
  });
  element.addEventListener("keydown", function (ev) {
    if (ev.key === "Escape") {
      // Close this form rather than the dialog, unless a suggestion list
      // inside it handled the key first
      if (ev.defaultPrevented) {
        return;
      }
      ev.preventDefault();
      ev.stopPropagation();
      m2mEditorCancelForm(editor);
    } else if (
      ev.key === "Enter" &&
      ev.target.nodeName === "INPUT" &&
      !ev.target.closest("datasette-autocomplete")
    ) {
      ev.preventDefault();
      m2mEditorApplyForm(editor, { focus: true });
    }
  });
  // Changes inside the form are not edits of the row's own columns
  element.addEventListener("change", function (ev) {
    ev.stopPropagation();
  });
  // Typing clears that field's error, so a stale one cannot block saving
  element.addEventListener("input", function (ev) {
    fields.forEach(function (entry) {
      if (entry.field.contains(ev.target)) {
        entry.api.clearValidity();
      }
    });
  });
  editor.form = form;
  m2mEditorRender(editor);
  m2mFocusFormField(form);
  if (form.isNew && editor.requiredExtraColumns.length) {
    m2mEditorSetMessage(
      editor,
      "Fill in " +
        m2mJoinNames(
          editor.requiredExtraColumns.map(function (column) {
            return column.name;
          }),
        ) +
        " for " +
        item.label +
        ", then choose Done.",
    );
  }
}

function m2mFocusFormField(form) {
  for (var i = 0; i < form.fields.length; i += 1) {
    var field = form.fields[i];
    var setValue = field.field.querySelector(".row-edit-default-set-value");
    if (field.control && field.control.disabled && setValue) {
      setValue.focus();
      return;
    }
    if (field.control && !field.control.disabled) {
      field.control.focus();
      return;
    }
  }
}

// Reads the form's values. Returns {values, errors}: values are the
// columns to send (columns using their default, and blank optional ones
// on a new link, are left out)
function m2mReadForm(editor, form) {
  var values = {};
  var errors = [];
  form.fields.forEach(function (entry) {
    var control = entry.control;
    var column = entry.column;
    var message = "";
    entry.api.clearValidity();
    if (!control || control.dataset.useSqliteDefault === "1") {
      return;
    }
    if (
      control.dataset.omitIfBlank === "1" &&
      control.value === "" &&
      rowEditControlValueKind(control) !== "binary"
    ) {
      return;
    }
    var value;
    try {
      value = valueFromRowEditControl(control);
    } catch (error) {
      message = error.message;
    }
    if (
      !message &&
      column.notnull &&
      (value === null || (value === "" && form.isNew && !column.has_default))
    ) {
      message = column.name + " is required";
    }
    if (message) {
      entry.api.setValidity(message);
      errors.push({ entry: entry, message: message });
      return;
    }
    if (
      !form.isNew &&
      rowEditValuesMatch(
        value,
        Object.prototype.hasOwnProperty.call(form.original, column.name)
          ? form.original[column.name]
          : null,
      )
    ) {
      return;
    }
    values[column.name] = value;
  });
  // A required column with no value at all (left blank on a new link)
  if (form.isNew) {
    editor.requiredExtraColumns.forEach(function (column) {
      if (Object.prototype.hasOwnProperty.call(values, column.name)) {
        return;
      }
      if (
        errors.some(function (error) {
          return error.entry.column === column;
        })
      ) {
        return;
      }
      var entry = form.fields.find(function (candidate) {
        return candidate.column === column;
      });
      var message = column.name + " is required";
      entry.api.setValidity(message);
      errors.push({ entry: entry, message: message });
    });
  }
  return { values: values, errors: errors };
}

// Stages the open form's values. Returns false, leaving the form open with
// its errors shown, if a value is missing or invalid.
function m2mEditorApplyForm(editor, options) {
  options = options || {};
  var form = editor.form;
  if (!form) {
    return true;
  }
  var result = m2mReadForm(editor, form);
  var label = form.item.label;
  if (result.errors.length) {
    form.element.classList.add("m2m-chip-form-invalid");
    m2mEditorSetMessage(
      editor,
      label +
        ": " +
        result.errors
          .map(function (error) {
            return error.message;
          })
          .join(", ") +
        ".",
      true,
    );
    if (result.errors[0].entry.control) {
      result.errors[0].entry.control.focus();
    }
    return false;
  }
  if (form.isNew) {
    form.item.through = result.values;
    form.item.unconfirmed = false;
    m2mEditorSetMessage(
      editor,
      label +
        (editor.insertMode
          ? " will be linked to the new row."
          : " will be added when you save."),
    );
  } else if (Object.keys(result.values).length) {
    editor.edited.set(form.key, result.values);
    var editedLink = m2mEditorFindItem(editor, form.key);
    if (editedLink) {
      editor.stagedItems.set(form.key, editedLink);
    }
    m2mEditorSetMessage(
      editor,
      m2mSentence(
        label +
          " will be changed when you save: " +
          m2mExtraValuesText(
            Object.keys(result.values).map(function (name) {
              return {
                name: name,
                value:
                  result.values[name] === null
                    ? "null"
                    : String(result.values[name]),
              };
            }),
            M2M_MESSAGE_VALUE_LENGTH,
          ),
      ),
    );
  } else {
    editor.edited.delete(form.key);
    m2mEditorSetMessage(editor, "No changes to " + label + ".");
  }
  editor.form = null;
  m2mEditorRender(
    editor,
    options.focus ? { key: form.key, action: "edit" } : null,
  );
  m2mEditorChanged(editor);
  return true;
}

function m2mEditorCloseForm(editor) {
  editor.form = null;
}

function m2mEditorCancelForm(editor) {
  var form = editor.form;
  if (!form) {
    return;
  }
  editor.form = null;
  if (form.isNew && form.item.unconfirmed) {
    // Cancelling the form of a link that was just chosen does not add it
    editor.added.delete(form.key);
    m2mEditorSetMessage(editor, form.item.label + " will not be added.");
    m2mEditorRender(editor);
    if (editor.input) {
      editor.input.focus();
    }
  } else {
    m2mEditorSetMessage(editor, "");
    m2mEditorRender(editor, { key: form.key, action: "edit" });
  }
  m2mEditorChanged(editor);
}

// Marks autocomplete suggestions that are already linked, so they are
// not offered again. Items that have not been loaded yet are checked with
// one query against the other table.
async function m2mEditorAnnotateSuggestions(editor, rows) {
  var otherColumn = editor.relation.other_column;
  var unknown = [];
  rows.forEach(function (row) {
    var pks = row.pks || {};
    if (!Object.prototype.hasOwnProperty.call(pks, otherColumn)) {
      row._disabled = true;
      row._note = "cannot be linked";
      return;
    }
    var key = m2mValueKey(pks[otherColumn]);
    if (editor.added.has(key)) {
      row._disabled = true;
      row._note = "added";
    } else if (editor.removed.has(key)) {
      row._note = "removed, choose to keep";
    } else if (editor.linkedKeys.has(key)) {
      row._disabled = true;
      row._note = "linked";
    } else if (!editor.allLinkedLoaded && editor.entryUrl) {
      unknown.push(pks[otherColumn]);
    }
  });
  if (!unknown.length) {
    return rows;
  }
  var data = await m2mFetchJson(
    m2mLinkedRowsUrl(editor, { values: unknown, size: unknown.length }),
  );
  var linked = new Set(
    (data.rows || []).map(function (row) {
      return m2mValueKey(row[otherColumn]);
    }),
  );
  rows.forEach(function (row) {
    var pks = row.pks || {};
    if (linked.has(m2mValueKey(pks[otherColumn]))) {
      editor.linkedKeys.add(m2mValueKey(pks[otherColumn]));
      row._disabled = true;
      row._note = "linked";
    }
  });
  return rows;
}

function m2mEditorRememberLinked(editor, items) {
  items.forEach(function (item) {
    editor.linkedKeys.add(m2mValueKey(item.value));
  });
}

async function m2mEditorLoadMore(editor) {
  if (editor.isLoadingMore || !editor.entryUrl) {
    return;
  }
  var filtering = !!editor.filterText;
  var options = filtering
    ? { filter: editor.filterText, next: editor.filterNext }
    : { next: editor.next };
  if (!filtering && !editor.next && editor.loaded.length) {
    options.before = editor.loaded[editor.loaded.length - 1].value;
  }
  var loadId = (editor.loadId += 1);
  var focusIndex = editor.chips.querySelectorAll(".m2m-chip").length;
  editor.isLoadingMore = true;
  m2mEditorRender(editor);
  try {
    var data = await m2mFetchLinkedRows(editor, options);
    if (loadId !== editor.loadId) {
      return;
    }
    var items = (data.rows || []).map(function (row) {
      return m2mItemFromTableRow(editor, row);
    });
    m2mEditorRememberLinked(editor, items);
    if (filtering) {
      editor.filterItems = (editor.filterItems || []).concat(items);
      editor.filterNext = data.next || null;
      editor.filterHasMore = !!data.next;
    } else {
      var seen = new Set(
        editor.loaded.map(function (item) {
          return m2mValueKey(item.value);
        }),
      );
      items.forEach(function (item) {
        if (!seen.has(m2mValueKey(item.value))) {
          editor.loaded.push(item);
        }
      });
      editor.next = data.next || null;
      editor.hasMore = !!data.next;
      editor.allLinkedLoaded = !editor.hasMore;
    }
    editor.isLoadingMore = false;
    m2mEditorSetMessage(
      editor,
      items.length
        ? "Showing " + items.length + " more."
        : "There are no more links to show.",
    );
    m2mEditorRender(editor, items.length ? { index: focusIndex } : null);
  } catch (error) {
    if (loadId !== editor.loadId) {
      return;
    }
    editor.isLoadingMore = false;
    m2mEditorRender(editor);
    m2mEditorSetMessage(
      editor,
      "Could not load more links: " + (error.message || "unknown error"),
      true,
    );
  }
}

async function m2mEditorApplyFilter(editor) {
  var text = editor.filterInput.value.trim();
  editor.filterText = text;
  editor.filterItems = null;
  editor.filterNext = null;
  editor.filterHasMore = false;
  var loadId = (editor.loadId += 1);
  editor.isLoadingMore = false;
  m2mEditorSetMessage(editor, "");
  if (!text) {
    m2mEditorRender(editor);
    return;
  }
  var lower = text.toLowerCase();
  if (editor.allLinkedLoaded || !editor.entryUrl) {
    editor.filterItems = editor.loaded.filter(function (item) {
      return item.label.toLowerCase().indexOf(lower) !== -1;
    });
    m2mEditorRender(editor);
    return;
  }
  editor.isLoadingMore = true;
  m2mEditorRender(editor);
  try {
    var data = await m2mFetchLinkedRows(editor, { filter: text });
    if (loadId !== editor.loadId) {
      return;
    }
    editor.filterItems = (data.rows || []).map(function (row) {
      return m2mItemFromTableRow(editor, row);
    });
    m2mEditorRememberLinked(editor, editor.filterItems);
    editor.filterNext = data.next || null;
    editor.filterHasMore = !!data.next;
    editor.isLoadingMore = false;
    m2mEditorRender(editor);
  } catch (error) {
    if (loadId !== editor.loadId) {
      return;
    }
    editor.isLoadingMore = false;
    editor.filterItems = [];
    m2mEditorRender(editor);
    m2mEditorSetMessage(
      editor,
      "Could not filter links: " + (error.message || "unknown error"),
      true,
    );
  }
}

function m2mEditorReset(editor, entry) {
  entry = entry || { total: 0, total_capped: false, items: [] };
  editor.entryUrl = entry.url || editor.entryUrl || null;
  editor.total = entry.total || 0;
  editor.totalCapped = !!entry.total_capped;
  editor.loaded = (entry.items || []).map(m2mItemFromEntry);
  editor.linkedKeys = new Set();
  m2mEditorRememberLinked(editor, editor.loaded);
  editor.hasMore = editor.loaded.length < editor.total || editor.totalCapped;
  editor.allLinkedLoaded = !editor.hasMore;
  editor.next = null;
  editor.added = new Map();
  editor.removed = new Map();
  // key -> {column: value} for links whose extra columns will be updated
  editor.edited = new Map();
  // key -> item for every link with a staged removal or edit, so it is
  // shown whatever the filter and paging show
  editor.stagedItems = new Map();
  editor.form = null;
  editor.filterText = "";
  editor.filterItems = null;
  editor.filterNext = null;
  editor.filterHasMore = false;
  editor.isLoadingMore = false;
  editor.loadId += 1;
  // A filter box is only worth showing for longer lists
  editor.showFilter = !editor.insertMode && editor.total > 10;
  if (editor.filterInput) {
    editor.filterInput.value = "";
  }
  m2mEditorRender(editor);
}

// relation: one relationship from the m2m extra (or the
// datasette-m2m-columns data), entry: its entry for this row, or null when
// inserting a new row.
function createM2MLinkEditor(relation, entry, options) {
  options = options || {};
  m2mEditorCount += 1;
  var idPrefix = "m2m-editor-" + m2mEditorCount;
  var editor = {
    relation: relation,
    entry: entry,
    insertMode: !!options.insertMode,
    extraColumns: relation.extra_columns || [],
    // Extra columns that must be set, which adding a link cannot do
    requiredExtraColumns: (relation.extra_columns || []).filter(
      function (column) {
        return column.notnull && !column.has_default;
      },
    ),
    uniquePair: relation.unique_pair !== false,
    canAdd: !!(relation.can_add && relation.autocomplete_url),
    // New rows of the other table can be created from a label
    canCreate: !!(
      relation.can_add &&
      relation.autocomplete_url &&
      relation.can_create &&
      relation.create_label_column
    ),
    canRemove: !!relation.can_remove,
    canUpdate: !!relation.can_update,
    manager: options.manager || null,
    dialog: options.dialog || null,
    otherTableUrl: m2mOtherTableUrl(relation, entry),
    onChange: options.onChange || null,
    loadId: 0,
    input: null,
    filterInput: null,
    filterWrap: null,
    newLinksNote: null,
    inputError: null,
  };
  // Required extra columns can only be filled in when the form is offered
  if (editor.requiredExtraColumns.length && !m2mExtraEditable(editor)) {
    editor.canAdd = false;
  }

  var element = document.createElement("div");
  element.className = "m2m-editor";
  editor.element = element;

  if (editor.canAdd) {
    var autocomplete = document.createElement("datasette-autocomplete");
    autocomplete.className = "m2m-editor-add";
    autocomplete.setAttribute("src", relation.autocomplete_url);
    autocomplete.setAttribute("suggest-on-focus", "");
    autocomplete.setAttribute(
      "empty-message",
      "No matching " + relation.table + " rows",
    );
    var input = document.createElement("input");
    input.type = "text";
    input.className = "m2m-editor-input";
    input.id = idPrefix + "-add";
    input.placeholder = "Add " + relation.table + "...";
    input.setAttribute(
      "aria-label",
      "Search " + relation.table + " to link" + (options.labelSuffix || ""),
    );
    autocomplete.appendChild(input);
    // Shown when the dialog is saved with text left in the box
    var inputError = document.createElement("p");
    inputError.className =
      "row-edit-field-validation-error m2m-editor-input-error";
    inputError.id = idPrefix + "-add-error";
    inputError.setAttribute("role", "alert");
    inputError.hidden = true;
    editor.inputError = inputError;
    input.setAttribute("aria-describedby", inputError.id);
    autocomplete.prepareResults = async function (rows) {
      var query = input.value;
      rows = await m2mEditorAnnotateSuggestions(editor, rows);
      var action = m2mEditorCreateAction(editor, query, rows);
      return action ? rows.concat([action]) : rows;
    };
    autocomplete.addEventListener(
      "datasette-autocomplete-select",
      function (ev) {
        ev.stopPropagation();
        // The component has replaced the text with the chosen key
        var typed = editor.typedText || "";
        input.value = "";
        m2mEditorSetInputError(editor, "");
        if (m2mEditorAddRow(editor, ev.detail && ev.detail.row) === false) {
          // Not staged: keep the text, to pick again once the form is done
          input.value = typed;
        }
      },
    );
    autocomplete.addEventListener(
      "datasette-autocomplete-action",
      function (ev) {
        ev.stopPropagation();
        var row = ev.detail && ev.detail.row;
        if (!row || row._action !== "create") {
          return;
        }
        // The component has replaced the text with the chosen key
        var typed = editor.typedText || "";
        input.value = "";
        m2mEditorSetInputError(editor, "");
        if (m2mEditorAddCreate(editor, row.label) === false) {
          input.value = typed;
        }
      },
    );
    input.addEventListener("input", function () {
      editor.typedText = input.value;
      if (!input.value.trim()) {
        m2mEditorSetInputError(editor, "");
      }
    });
    // A suggestion marked as already linked or added: say so
    autocomplete.addEventListener(
      "datasette-autocomplete-unavailable",
      function (ev) {
        ev.stopPropagation();
        // The component has replaced the text with the chosen key
        var typed = editor.typedText || "";
        input.value = "";
        m2mEditorSetInputError(editor, "");
        autocomplete.close();
        if (m2mEditorAddRow(editor, ev.detail && ev.detail.row) === false) {
          input.value = typed;
        }
      },
    );
    // Enter picks a suggestion, and never submits the surrounding form
    input.addEventListener("keydown", function (ev) {
      if (ev.key === "Enter") {
        ev.preventDefault();
      }
    });
    input.addEventListener("change", function (ev) {
      // The change event from choosing a suggestion is not a row edit
      ev.stopPropagation();
    });
    // Clicking the box shows suggestions even if it already had focus
    input.addEventListener("click", function () {
      if (
        autocomplete.listbox &&
        autocomplete.listbox.hidden &&
        autocomplete.scheduleSearch
      ) {
        autocomplete.scheduleSearch();
      }
    });
    element.appendChild(autocomplete);
    element.appendChild(inputError);
    editor.input = input;
    editor.autocomplete = autocomplete;
    var newLinksNote = m2mExtraEditable(editor) ? "" : m2mNewLinksNote(editor);
    if (newLinksNote) {
      var addNote = document.createElement("p");
      addNote.className = "m2m-editor-note m2m-editor-new-links-note";
      addNote.textContent = newLinksNote;
      addNote.hidden = true;
      editor.newLinksNote = addNote;
    }
  }
  if (editor.extraColumns.length && !editor.uniquePair) {
    // Values cannot be edited when a pair can be linked more than once
    var pairNote = document.createElement("p");
    pairNote.className = "m2m-editor-note m2m-editor-pair-note";
    pairNote.appendChild(
      document.createTextNode(
        m2mJoinNames(
          editor.extraColumns.map(function (column) {
            return column.name;
          }),
        ) +
          " cannot be edited here, because " +
          relation.junction +
          " can link the same rows more than once. Edit them in ",
      ),
    );
    pairNote.appendChild(m2mJunctionTableLink(editor));
    pairNote.appendChild(document.createTextNode("."));
    element.appendChild(pairNote);
  }
  if (editor.canAdd) {
    // (the add box is above)
  } else if (relation.can_add && editor.requiredExtraColumns.length) {
    // The write API cannot fill these in, so do not offer to add links
    var requiredNote = document.createElement("p");
    requiredNote.className = "m2m-editor-note m2m-editor-required-note";
    var names = editor.requiredExtraColumns.map(function (column) {
      return column.name;
    });
    requiredNote.appendChild(
      document.createTextNode(
        "Links cannot be added here, because each " +
          relation.junction +
          " row needs " +
          m2mJoinNames(names) +
          ". Add rows to ",
      ),
    );
    requiredNote.appendChild(m2mJunctionTableLink(editor));
    requiredNote.appendChild(document.createTextNode(" instead."));
    element.appendChild(requiredNote);
  } else if (relation.can_add && !relation.autocomplete_url) {
    var note = document.createElement("p");
    note.className = "m2m-editor-note";
    note.textContent =
      "Links can only be added here when they point at the primary key of " +
      relation.table +
      ".";
    element.appendChild(note);
  }

  var bar = document.createElement("div");
  bar.className = "m2m-editor-bar";
  var summary = document.createElement("span");
  summary.className = "m2m-editor-summary";
  bar.appendChild(summary);
  editor.summary = summary;
  if (!editor.insertMode) {
    var filterWrap = document.createElement("span");
    filterWrap.className = "m2m-editor-filter";
    var filterInput = document.createElement("input");
    filterInput.type = "search";
    filterInput.className = "m2m-editor-filter-input";
    filterInput.placeholder = "Filter linked";
    filterInput.setAttribute(
      "aria-label",
      "Filter linked " + relation.table + (options.labelSuffix || ""),
    );
    filterWrap.appendChild(filterInput);
    bar.appendChild(filterWrap);
    editor.filterWrap = filterWrap;
    editor.filterInput = filterInput;
    var filterTimer = null;
    filterInput.addEventListener("input", function () {
      clearTimeout(filterTimer);
      filterTimer = setTimeout(function () {
        m2mEditorApplyFilter(editor);
      }, 250);
    });
    filterInput.addEventListener("keydown", function (ev) {
      if (ev.key === "Enter") {
        ev.preventDefault();
        clearTimeout(filterTimer);
        m2mEditorApplyFilter(editor);
      } else if (ev.key === "Escape" && filterInput.value) {
        // Clear the filter rather than closing the dialog
        ev.preventDefault();
        filterInput.value = "";
        clearTimeout(filterTimer);
        m2mEditorApplyFilter(editor);
      }
    });
    filterInput.addEventListener("change", function (ev) {
      ev.stopPropagation();
    });
  }
  element.appendChild(bar);

  var chips = document.createElement("ul");
  chips.className = "m2m-editor-chips";
  chips.setAttribute(
    "aria-label",
    "Linked " + relation.table + (options.labelSuffix || ""),
  );
  chips.addEventListener("click", function (ev) {
    // The × and ✎ buttons, or the extra column values on an editable chip
    var button = ev.target.closest(
      ".m2m-chip-button, .m2m-chip-extra-editable",
    );
    if (button && !ev.target.closest(".m2m-chip-form")) {
      m2mEditorHandleChipAction(editor, button);
    }
  });
  element.appendChild(chips);
  editor.chips = chips;

  var more = document.createElement("button");
  more.type = "button";
  more.className = "m2m-editor-more button-as-link";
  more.addEventListener("click", function () {
    m2mEditorLoadMore(editor);
  });
  element.appendChild(more);
  editor.moreButton = more;

  if (editor.newLinksNote) {
    element.appendChild(editor.newLinksNote);
  }

  var message = document.createElement("p");
  message.className = "m2m-editor-message";
  message.setAttribute("role", "status");
  message.setAttribute("aria-live", "polite");
  message.hidden = true;
  element.appendChild(message);
  editor.message = message;

  m2mEditorReset(editor, entry);
  return editor;
}

function m2mSaveResultText(relation, result) {
  var bits = [];
  if (result.created) {
    bits.push("created " + result.created);
  }
  if (result.added) {
    bits.push("added " + result.added);
  }
  if (result.removed) {
    bits.push("removed " + result.removed);
  }
  if (result.updated) {
    bits.push("changed " + result.updated);
  }
  var text = bits.length
    ? relation.label + ": " + bits.join(", ")
    : relation.label + ": no changes";
  if (result.alreadyLinked > 0) {
    text += " (" + result.alreadyLinked + " already linked)";
  }
  return text;
}

// Many-to-many relationships for the row edit dialog

function createRowEditM2MField(state, relation, entry, options) {
  options = options || {};
  var field = document.createElement("div");
  field.className = "row-edit-field row-edit-m2m-field";
  field.setAttribute("role", "group");
  m2mEditorCount += 1;
  var labelId = "row-edit-m2m-label-" + m2mEditorCount;
  field.setAttribute("aria-labelledby", labelId);
  field.dataset.m2m = relation.name;

  var label = document.createElement("div");
  label.className = "row-edit-label row-edit-m2m-label";
  label.id = labelId;
  var labelName = document.createElement("span");
  labelName.className = "row-edit-m2m-name";
  labelName.textContent = relation.label;
  label.appendChild(labelName);
  var via = document.createElement("span");
  via.className = "row-edit-m2m-via";
  via.textContent = "via " + relation.junction;
  label.appendChild(via);

  var controlWrap = document.createElement("div");
  controlWrap.className = "row-edit-control-wrap";
  var editor = createM2MLinkEditor(relation, entry, {
    insertMode: options.insertMode,
    manager: state.manager,
    dialog: state.dialog,
    labelSuffix: " via " + relation.junction,
  });
  controlWrap.appendChild(editor.element);
  field.appendChild(label);
  field.appendChild(controlWrap);
  // rowEditDialogHasChanges() asks each field if it has changed
  field._datasetteColumnFormField = {
    hasChanged: function () {
      return m2mEditorHasChanges(editor);
    },
  };
  state.m2mEditors.push({ relation: relation, editor: editor, field: field });
  return field;
}

function appendRowEditM2MHeading(state) {
  var heading = document.createElement("h3");
  heading.className = "row-edit-m2m-heading";
  heading.textContent = "Related rows";
  state.fields.appendChild(heading);
}

function renderRowEditM2MFields(state, m2m, rowPath) {
  var names = Object.keys(m2m || {});
  var shown = 0;
  names.forEach(function (name) {
    var relation = m2m[name];
    if (!relation.can_add && !relation.can_remove) {
      return;
    }
    if (relation.timed_out || relation.error) {
      return;
    }
    var entry = relation.rows && relation.rows[rowPath];
    if (!entry) {
      return;
    }
    if (!shown) {
      appendRowEditM2MHeading(state);
    }
    shown += 1;
    state.fields.appendChild(createRowEditM2MField(state, relation, entry));
  });
}

// For the insert dialog: relationships come from the
// datasette-m2m-columns data on the table page
function tableM2MColumns() {
  var script = document.querySelector("script.datasette-m2m-columns");
  if (!script) {
    return [];
  }
  try {
    return JSON.parse(script.textContent) || [];
  } catch (_error) {
    return [];
  }
}

function renderRowInsertM2MFields(state) {
  var shown = 0;
  tableM2MColumns().forEach(function (relation) {
    if (!relation.can_add || !relation.autocomplete_url) {
      return;
    }
    if (!shown) {
      appendRowEditM2MHeading(state);
    }
    shown += 1;
    state.fields.appendChild(
      createRowEditM2MField(state, relation, null, { insertMode: true }),
    );
  });
}

// The key of the first staged new link whose extra column values were
// never confirmed in its form, or lack a value for a required column, or
// null. Only possible for relationships whose new links have a form.
function m2mEditorIncompleteAdd(editor) {
  if (!m2mExtraEditable(editor)) {
    return null;
  }
  var required = editor.requiredExtraColumns;
  var incomplete = null;
  editor.added.forEach(function (item, key) {
    if (incomplete !== null) {
      return;
    }
    var through = item.through || {};
    var missing = required.some(function (column) {
      var value = through[column.name];
      return value === null || value === undefined || value === "";
    });
    if (item.unconfirmed || missing) {
      incomplete = key;
    }
  });
  return incomplete;
}

// Applies every open extra columns form, and checks every staged new link,
// before saving. Returns an error for the dialog, opening the form that
// needs attention, or null.
function applyRowEditM2MForms(state) {
  var editors = state.m2mEditors || [];
  for (var i = 0; i < editors.length; i += 1) {
    var item = editors[i];
    var form = item.editor.form;
    var label = null;
    if (form && !m2mEditorApplyForm(item.editor)) {
      label = form.item.label;
    } else {
      var key = m2mEditorIncompleteAdd(item.editor);
      if (key !== null) {
        label = item.editor.added.get(key).label;
        m2mEditorOpenForm(item.editor, key);
        m2mEditorSetMessage(
          item.editor,
          "Fill in the values for " + label + ", then choose Done.",
          true,
        );
      }
    }
    if (label !== null) {
      return (
        "Fill in the missing values for " +
        label +
        " (" +
        item.relation.label +
        " via " +
        item.relation.junction +
        ") before saving."
      );
    }
  }
  return null;
}

// Text typed into a search box but never chosen would be lost on save, so
// it stops the save: each such box says why, and the first one is focused.
// Returns true if the save should stop.
async function blockRowEditM2MLeftoverText(state) {
  var editors = (state.m2mEditors || []).filter(function (item) {
    return item.editor.input && item.editor.input.value.trim();
  });
  if (!editors.length) {
    return false;
  }
  var messages = await Promise.all(
    editors.map(function (item) {
      return m2mEditorLeftoverError(item.editor);
    }),
  );
  var first = null;
  editors.forEach(function (item, index) {
    if (messages[index]) {
      m2mEditorSetInputError(item.editor, messages[index]);
      first = first || item.editor;
    }
  });
  if (!first) {
    return false;
  }
  first.input.focus();
  // Focusing the box would open the suggestions over the message
  if (first.autocomplete && first.autocomplete.searchTimer) {
    window.clearTimeout(first.autocomplete.searchTimer);
  }
  (first.inputError || first.input).scrollIntoView({ block: "nearest" });
  first.input.scrollIntoView({ block: "nearest" });
  return true;
}

function rowEditM2MChanges(state) {
  return (state.m2mEditors || []).filter(function (item) {
    return m2mEditorHasChanges(item.editor);
  });
}

// The m2m key of a row update or insert request: for each changed
// relationship, the add, update and remove lists that the link API takes.
// count is the number of items in all.
function rowEditM2MPayload(changes) {
  var m2m = {};
  var count = 0;
  changes.forEach(function (item) {
    var delta = m2mEditorDelta(item.editor);
    // What was sent, for the status line after the response
    item.sentAddCount = delta.add.length;
    var body = {};
    ["remove", "update", "add"].forEach(function (key) {
      if (delta[key].length) {
        body[key] = delta[key];
        count += delta[key].length;
      }
    });
    m2m[item.relation.name] = body;
  });
  return { m2m: m2m, count: count };
}

function clearRowEditM2MErrors(changes) {
  changes.forEach(function (item) {
    if (item.editor.message.classList.contains("m2m-editor-message-error")) {
      m2mEditorSetMessage(item.editor, "");
    }
  });
}

// The error for a failed save. Errors about one relationship start with
// "m2m.<name>: ": they are also shown under that relationship's field, and
// named after it in the dialog's error.
function rowEditM2MRequestError(changes, response, data) {
  if (!data || !Array.isArray(data.errors)) {
    return rowMutationRequestError(response, data);
  }
  var messages = new Map();
  var texts = data.errors.map(function (error) {
    var item = changes.find(function (change) {
      return String(error).indexOf("m2m." + change.relation.name + ": ") === 0;
    });
    if (!item) {
      return error;
    }
    var message = error.slice(("m2m." + item.relation.name + ": ").length);
    messages.set(item, (messages.get(item) || []).concat([message]));
    return (
      "Could not save " +
      item.relation.label +
      " via " +
      item.relation.junction +
      ": " +
      message
    );
  });
  messages.forEach(function (itemMessages, item) {
    m2mEditorSetMessage(item.editor, itemMessages.join(" "), true);
  });
  return new Error(texts.join(" "));
}

// After a successful save: what changed for each relationship, for the
// status line. The edit dialog's fields show the saved links.
function rowEditM2MResults(changes, data) {
  var m2m = (data && data.m2m) || {};
  return changes.map(function (item) {
    var requested =
      typeof item.sentAddCount === "number"
        ? item.sentAddCount
        : m2mEditorDelta(item.editor).add.length;
    var entry = m2m[item.relation.name] || {};
    var result = {
      added: entry.added || 0,
      removed: entry.removed || 0,
      updated: entry.updated || 0,
      created: (entry.created || []).length,
    };
    result.alreadyLinked = requested - result.added;
    if (!item.editor.insertMode && m2m[item.relation.name]) {
      m2mEditorReset(item.editor, entry);
    }
    return m2mSaveResultText(item.relation, result);
  });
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

function m2mSchemaNamesSet(names) {
  var set = {};
  (names || []).forEach(function (name) {
    if (name) {
      set[String(name).toLowerCase()] = true;
    }
  });
  return set;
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
  var code = document.createElement("code");
  code.className = "m2m-schema-code";
  code.textContent = text;
  return code;
}

function m2mSchemaPill(text) {
  var pill = document.createElement("span");
  pill.className = "m2m-schema-pill";
  pill.textContent = text;
  pill.title = text;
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
// - thisTableName(): the name the table itself is listed under in
//   targets(), if that is different, or null
// - targets(): tables that can be linked, as from /-/foreign-key-targets
// - targetsLoading(): true while those are being fetched
// - takenNames(): lower-cased names already used, {name: true}
// - newTableOption: label for linking a table being created to itself,
//   or null
function createM2MSchemaForm(options) {
  var p = options.idPrefix;
  var root = document.createElement("div");
  root.className = "m2m-schema-form";
  root.innerHTML = `
    <div class="m2m-schema-field">
      <label class="m2m-schema-label" for="${p}-other">Link each row to rows in</label>
      <select class="m2m-schema-input m2m-schema-other" id="${p}-other" aria-describedby="${p}-other-hint"></select>
      <p class="m2m-schema-hint" id="${p}-other-hint">Only tables with a single-column primary key are listed.</p>
    </div>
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
  `;
  var form = {
    element: root,
    other: root.querySelector(".m2m-schema-other"),
    newPanel: root.querySelector(".m2m-schema-new"),
    newTable: root.querySelector(".m2m-schema-new-table"),
    labelColumn: root.querySelector(".m2m-schema-label-column"),
    newHint: root.querySelector(".m2m-schema-new-hint"),
    junction: root.querySelector(".m2m-schema-junction"),
    junctionHint: root.querySelector(".m2m-schema-junction-hint"),
    error: root.querySelector(".m2m-schema-field-error"),
    nameEdited: false,
    options: options,
  };

  function thisTableName() {
    return (options.thisTableName && options.thisTableName()) || null;
  }

  // True if the chosen table is the table itself, listed under its old name
  function isThisTable(value) {
    var name = thisTableName();
    return !!name && m2mSchemaSameName(value, name);
  }

  function otherTableName() {
    var value = form.other.value;
    if (value === M2M_SCHEMA_NEW_TABLE) {
      return form.newTable.value.trim();
    }
    if (value === M2M_SCHEMA_THIS_TABLE || isThisTable(value)) {
      return options.tableName();
    }
    return value;
  }
  form.otherTableName = otherTableName;

  form.isNewTable = function () {
    return form.other.value === M2M_SCHEMA_NEW_TABLE;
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
    var other = otherTableName();
    if (!table || !other) {
      return "";
    }
    return m2mSchemaSuggestName(table, other, form.taken());
  };

  form.clearError = function () {
    form.error.hidden = true;
    form.error.textContent = "";
    form.junction.removeAttribute("aria-invalid");
  };

  form.update = function () {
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
    var other = otherTableName();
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
  };

  form.populate = function () {
    var selected = form.other.value;
    var table = thisTableName() || options.tableName();
    form.other.textContent = "";
    var placeholder = document.createElement("option");
    placeholder.value = "";
    placeholder.textContent = options.targetsLoading()
      ? "Loading tables…"
      : "Choose a table";
    form.other.appendChild(placeholder);
    if (options.newTableOption) {
      var self = document.createElement("option");
      self.value = M2M_SCHEMA_THIS_TABLE;
      self.textContent = options.newTableOption();
      form.other.appendChild(self);
    }
    var seen = {};
    (options.targets() || [])
      .slice()
      .sort(function (a, b) {
        return a.fk_table.localeCompare(b.fk_table);
      })
      .forEach(function (target) {
        if (seen[target.fk_table.toLowerCase()]) {
          return;
        }
        seen[target.fk_table.toLowerCase()] = true;
        var option = document.createElement("option");
        option.value = target.fk_table;
        option.textContent = m2mSchemaSameName(target.fk_table, table)
          ? target.fk_table + " (this table)"
          : target.fk_table;
        form.other.appendChild(option);
      });
    var newOption = document.createElement("option");
    newOption.value = M2M_SCHEMA_NEW_TABLE;
    newOption.textContent = "A new table…";
    form.other.appendChild(newOption);
    if (
      selected &&
      Array.prototype.some.call(form.other.options, function (option) {
        return option.value === selected;
      })
    ) {
      form.other.value = selected;
    }
    form.update();
  };

  form.reset = function () {
    form.nameEdited = false;
    form.other.value = "";
    form.newTable.value = "";
    form.labelColumn.value = "name";
    form.populate();
    form.other.value = "";
    form.update();
  };

  form.setError = function (message, control) {
    form.error.hidden = false;
    form.error.textContent = message;
    if (control === form.junction) {
      form.junction.setAttribute("aria-invalid", "true");
    }
  };

  // Returns {request, otherTable, junction, isNew, isSelf, nameEdited} or
  // {error, control}
  form.read = function () {
    var table = options.tableName();
    var value = form.other.value;
    if (!value) {
      return { error: "Choose a table to link to.", control: form.other };
    }
    var other = otherTableName();
    if (!other && value === M2M_SCHEMA_THIS_TABLE) {
      return {
        error: "Enter a name for the new table first.",
        control: form.other,
      };
    }
    var request = {};
    var taken = options.takenNames();
    if (value === M2M_SCHEMA_NEW_TABLE) {
      if (!other) {
        return {
          error: "Enter a name for the new table.",
          control: form.newTable,
        };
      }
      if (taken[other.toLowerCase()] || m2mSchemaSameName(other, table)) {
        return {
          error:
            other +
            " already exists. Choose it from the list of tables instead.",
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
      isSelf: value === M2M_SCHEMA_THIS_TABLE || isThisTable(value),
      nameEdited: form.nameEdited,
    };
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
    root.querySelectorAll("input, select").forEach(function (control) {
      control.disabled = disabled;
    });
  };

  form.other.addEventListener("change", function () {
    form.update();
    if (options.onChange) {
      options.onChange();
    }
    if (form.isNewTable()) {
      form.newTable.focus();
    }
  });
  form.newTable.addEventListener("input", form.update);
  form.labelColumn.addEventListener("input", form.update);
  form.junction.addEventListener("input", function () {
    form.nameEdited = form.junction.value.trim() !== "";
    form.clearError();
  });
  form.populate();
  return form;
}

function createM2MSchemaSection(idPrefix, intro) {
  var section = document.createElement("section");
  section.className = "m2m-schema-section";
  section.setAttribute("aria-labelledby", idPrefix + "-title");
  section.innerHTML = `
    <h3 class="m2m-schema-title" id="${idPrefix}-title">Relationships</h3>
    <p class="m2m-schema-intro"></p>
    <p class="m2m-schema-status" role="status"></p>
    <ul class="m2m-schema-list" hidden></ul>
    <p class="m2m-schema-note" hidden></p>
    <div class="m2m-schema-inline" hidden></div>
    <button type="button" class="m2m-schema-add">${M2M_SCHEMA_PLUS_ICON}<span>Add relationship…</span></button>
  `;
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
  var item = document.createElement("li");
  item.className = "m2m-schema-item";
  item.dataset.junction = options.junction;
  if (options.kind) {
    item.classList.add("m2m-schema-item-" + options.kind);
    item.dataset.m2mChange = options.kind;
  }
  var main = document.createElement("div");
  main.className = "m2m-schema-item-main";
  var name = m2mSchemaCode(options.junction);
  if (options.junctionUrl) {
    var link = document.createElement("a");
    link.href = options.junctionUrl;
    link.className = "m2m-schema-junction-link";
    link.appendChild(name);
    name = link;
  }
  m2mSchemaAppendText(main, [m2mSchemaPill(options.otherLabel), " via ", name]);
  (options.tags || []).forEach(function (text) {
    var tag = document.createElement("span");
    tag.className = "m2m-schema-count";
    tag.textContent = text;
    main.appendChild(document.createTextNode(" "));
    main.appendChild(tag);
  });
  if (options.badge) {
    var badge = document.createElement("span");
    badge.className = "m2m-schema-badge";
    badge.textContent = options.badge;
    main.appendChild(document.createTextNode(" "));
    main.appendChild(badge);
  }
  item.appendChild(main);
  if (options.details && options.details.length) {
    var detail = document.createElement("p");
    detail.className = "m2m-schema-item-detail";
    detail.textContent = options.details.join(" ");
    item.appendChild(detail);
  }
  if (options.action) {
    var button = document.createElement("button");
    button.type = "button";
    button.className = options.action.className;
    button.textContent = options.action.text;
    button.setAttribute("aria-label", options.action.label);
    button.addEventListener("click", options.action.onClick);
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
// current table name, avoiding names in ``taken`` and each other's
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
    request.name = junction;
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
  var buttons = document.createElement("div");
  buttons.className = "m2m-schema-inline-buttons";
  buttons.innerHTML = `
    <button type="button" class="modal-btn modal-btn-ghost m2m-schema-inline-cancel">Cancel</button>
    <button type="button" class="modal-btn modal-btn-primary m2m-schema-inline-add">Add relationship</button>
  `;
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
  // Escape closes this form rather than the dialog
  form.element.addEventListener("keydown", function (ev) {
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
    state.m2mForm.other.value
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
    m2mSchemaNamesSet((state.m2mData || {}).names_in_use),
  );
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
    if (junction.read_only_reason) {
      details.push("Read-only. " + m2mSentence(junction.read_only_reason));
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
    section.list.appendChild(
      createM2MSchemaItem({
        otherLabel: otherLabel,
        junction: junction.junction,
        junctionUrl: junction.junction_url,
        tags: [m2mSchemaLinksText(junction)],
        badge: removed ? "Will be removed" : null,
        kind: removed ? "removed" : null,
        details: details,
        action: action,
      }),
    );
  });
  tableAlterM2MPlan(state).forEach(function (planned, index) {
    var otherLabel = tableAlterM2MOtherLabel(
      state,
      planned.otherTable,
      planned.item.isSelf,
    );
    var note = m2mSchemaNotShownNote(
      data.m2m_config,
      m2mSchemaPlannedNames(planned, table),
    );
    section.list.appendChild(
      createM2MSchemaItem({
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
      }),
    );
  });
  var hasItems = junctions.length + state.m2mStaged.length > 0;
  section.list.hidden = !hasItems;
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

function tableAlterM2MChanged(state, message) {
  m2mSchemaSetStatus(state.m2mSection, message);
  clearTableAlterDialogError(state);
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
      onChange: function () {
        tableAlterM2MFormChanged(state);
      },
      targets: function () {
        return state.foreignKeyTargets;
      },
      targetsLoading: function () {
        return state.foreignKeyTargetsLoading;
      },
      takenNames: function () {
        return m2mSchemaTakenNames(
          state.m2mStaged,
          tableAlterM2MTableName(state),
          m2mSchemaNamesSet((state.m2mData || {}).names_in_use),
        );
      },
      newTableOption: null,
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
    removals.push(tableAlterM2MJunction(state, name) || { junction: name });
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
    if (planned.item.isNew) {
      var create = document.createElement("li");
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
    var li = document.createElement("li");
    li.className = "table-alter-review-m2m";
    li.dataset.junction = planned.junction;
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
      var noteElement = document.createElement("p");
      noteElement.className = "table-alter-review-note";
      noteElement.textContent = note;
      li.appendChild(noteElement);
    }
    items.push({ element: li, damaging: false });
  });
  m2m.removals.forEach(function (junction) {
    var li = document.createElement("li");
    li.className = "table-alter-review-damaging table-alter-review-m2m";
    li.dataset.junction = junction.junction;
    var text = document.createElement("span");
    text.className = "table-alter-review-m2m-text";
    li.appendChild(text);
    var check = document.createElement("label");
    check.className = "m2m-schema-confirm";
    var checkbox = document.createElement("input");
    checkbox.type = "checkbox";
    checkbox.className = "m2m-schema-confirm-input";
    checkbox.disabled = true;
    checkbox.dataset.loading = "1";
    var checkText = document.createElement("span");
    check.appendChild(checkbox);
    check.appendChild(checkText);
    li.appendChild(check);
    checkbox.addEventListener("change", function () {
      updateTableAlterSaveButtonState(state);
    });
    var render = function (preview, error) {
      text.textContent = "";
      var count = preview ? preview.row_count : null;
      var extra = preview
        ? preview.extra_columns || []
        : junction.extra_columns || [];
      // Rows, not links: "deleting 21,466 rows and its role data"
      var rowsText =
        count === null
          ? "all its rows"
          : m2mNumberText(count) + (count === 1 ? " row" : " rows");
      var deletes;
      if (count === 0) {
        deletes = extra.length
          ? ", which has no rows, and its " +
            m2mJoinNames(extra) +
            " column" +
            (extra.length === 1 ? "" : "s")
          : ", which has no rows";
      } else {
        deletes =
          ", deleting " +
          rowsText +
          (extra.length ? " and its " + m2mJoinNames(extra) + " data" : "");
      }
      appendTableAlterReviewText(
        text,
        "Drop junction table " +
          tableAlterQuotedName(junction.junction) +
          deletes +
          ".",
      );
      if (!preview && !error) {
        checkText.textContent =
          "Counting the links in " + junction.junction + "…";
        return;
      }
      if (error) {
        text.appendChild(
          document.createTextNode(
            " Could not count its rows: " + error.message,
          ),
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
    };
    var cached = state.m2mRemovePreviews[junction.junction];
    if (cached) {
      render(cached);
    } else {
      render(null);
      fetchTableAlterM2MRemovePreview(state, junction.junction).then(
        function (preview) {
          render(preview);
        },
        function (error) {
          render(null, error);
        },
      );
    }
    items.push({ element: li, damaging: true, checkbox: checkbox });
  });
  return items;
}

// What dropping a junction table deletes, from the remove relationship API
// without "confirm"
async function fetchTableAlterM2MRemovePreview(state, junction) {
  var response = await fetch(state.m2mData.drop_path, {
    method: "POST",
    headers: {
      "Content-Type": "application/json",
      Accept: "application/json",
    },
    body: JSON.stringify({ junction: junction }),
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
  state.m2mRemovePreviews[junction] = preview;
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

function tableCreateNamesInUse() {
  var data = databaseCreateTableData() || {};
  return m2mSchemaNamesSet(data.namesInUse);
}

function tableCreateM2MPlan(state) {
  return m2mSchemaPlan(
    state.m2mStaged,
    state.tableName.value.trim(),
    tableCreateNamesInUse(),
  );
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
      targets: function () {
        return state.foreignKeyTargets;
      },
      targetsLoading: function () {
        return state.foreignKeyTargetsLoading;
      },
      takenNames: function () {
        return m2mSchemaTakenNames(
          state.m2mStaged,
          state.tableName.value.trim(),
          tableCreateNamesInUse(),
        );
      },
      newTableOption: function () {
        var name = state.tableName.value.trim();
        return name ? name + " (this new table)" : "This new table";
      },
    },
    function (result) {
      state.m2mStaged.push(m2mSchemaStagedItem(result));
      renderTableCreateM2M(state);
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

// Loaded on demand by edit-tools-loader.js, which calls these when the
// corresponding buttons are clicked.
window.datasetteEditTools = {
  openTableCreateDialog: openTableCreateDialog,
  openTableAlterDialog: openTableAlterDialog,
  openRowInsertDialog: openRowInsertDialog,
  openRowEditDialog: openRowEditDialog,
  openRowDeleteDialog: openRowDeleteDialog,
};
