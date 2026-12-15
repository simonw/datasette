// The extract columns dialog: moves one or more columns of a table into
// another table, one row for each distinct combination of their values,
// and leaves a foreign key column behind in their place. The other table
// is a new one, or an existing table whose rows the values are matched to:
// the dialog suggests the existing tables that suit the selected columns.
//
// Loaded on demand by edit-tools-loader.js, after edit-tools.js. Uses
// /<database>/<table>/-/extract-columns: a GET lists the existing tables that can
// be extracted into, and a POST describes what extracting would do each
// time the form changes. Posting with "confirm": true makes the change.

var EXTRACT_DIALOG_ID = "extract-columns-dialog";
var EXTRACT_PREVIEW_DELAY_MS = 250;
var extractDialogState = null;

function extractColumnsData() {
  return tablePageData().extractColumns || null;
}

var EXTRACT_KEY_ICON =
  '<svg aria-hidden="true" xmlns="http://www.w3.org/2000/svg" width="12" height="12" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><circle cx="7.5" cy="15.5" r="4.5"></circle><path d="m10.7 12.3 9.3-9.3"></path><path d="m16 7 3 3"></path></svg>';
var EXTRACT_LINK_ICON =
  '<svg aria-hidden="true" xmlns="http://www.w3.org/2000/svg" width="12" height="12" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M5 12h14"></path><path d="m13 6 6 6-6 6"></path></svg>';
var EXTRACT_DONE_ICON =
  '<svg aria-hidden="true" xmlns="http://www.w3.org/2000/svg" width="28" height="28" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.25" stroke-linecap="round" stroke-linejoin="round"><path d="M20 6 9 17l-5-5"></path></svg>';

function extractIcon(svg, className) {
  var span = _E("span", { class: className });
  span.innerHTML = svg;
  return span;
}

function extractPlural(count, singular, plural) {
  return m2mNumberText(count) + " " + (count === 1 ? singular : plural);
}

function ensureExtractDialog() {
  if (extractDialogState) {
    return extractDialogState;
  }
  var modal = DatasetteModal.create();
  var dialog = modal.dialog;
  dialog.id = EXTRACT_DIALOG_ID;
  dialog.className = "extract-dialog";
  dialog.setAttribute("aria-labelledby", "extract-title");
  dialog.innerHTML = `
    <div class="modal-header">
      <span class="modal-title" id="extract-title">Extract columns</span>
      <span class="modal-meta extract-source-name"></span>
    </div>
    <form class="extract-form" method="post" novalidate>
      <p class="extract-error" role="alert" tabindex="-1" hidden></p>
      <div class="extract-layout">
        <div class="extract-config">
          <p class="extract-intro"></p>
          <fieldset class="extract-columns">
            <legend>Columns to extract</legend>
            <ul class="extract-column-list"></ul>
            <p class="extract-problem extract-columns-problem" hidden></p>
          </fieldset>
          <fieldset class="extract-field extract-target">
            <legend class="extract-target-label">New table name</legend>
            <input class="extract-input extract-table-name" type="text" aria-label="Name of the new table" placeholder="new table name" autocomplete="off" autocapitalize="off" spellcheck="false">
            <div class="extract-existing" hidden>
              <span class="extract-existing-name"></span>
              <button type="button" class="extract-existing-clear">New table instead</button>
            </div>
            <p class="extract-problem extract-table-problem" hidden></p>
            <div class="extract-suggestions" hidden>
              <p class="extract-suggestions-label" id="extract-suggestions-label">Or use an existing table</p>
              <div class="extract-suggestion-list" role="group" aria-labelledby="extract-suggestions-label"></div>
            </div>
            <p class="extract-help extract-table-help"></p>
          </fieldset>
          <div class="extract-keys">
            <div class="extract-field extract-pk-field" hidden>
              <label for="extract-primary-key">Primary key</label>
              <select id="extract-primary-key" class="extract-input extract-primary-key" aria-describedby="extract-pk-help extract-pk-problem"></select>
              <p id="extract-pk-help" class="extract-help" hidden>Rows with the same key must agree on the other extracted values.</p>
              <p id="extract-pk-problem" class="extract-problem extract-pk-problem" hidden></p>
            </div>
            <div class="extract-field">
              <label for="extract-fk-column">Foreign key column</label>
              <input id="extract-fk-column" class="extract-input extract-fk-column" type="text" autocomplete="off" autocapitalize="off" spellcheck="false">
              <p class="extract-help extract-fk-help"></p>
              <p class="extract-problem extract-fk-problem" hidden></p>
            </div>
          </div>
          <div class="extract-field extract-label-field" hidden>
            <label for="extract-label-column">Label column</label>
            <select id="extract-label-column" class="extract-input extract-label-column" aria-describedby="extract-label-help"></select>
            <p id="extract-label-help" class="extract-help"></p>
          </div>
        </div>
        <div class="extract-preview" role="region" aria-label="Preview" aria-live="polite"></div>
      </div>
      <div class="modal-footer">
        <span class="footer-info extract-footer-info"></span>
        <button type="button" class="modal-btn modal-btn-ghost extract-cancel">Cancel</button>
        <button type="submit" class="modal-btn modal-btn-primary extract-save" disabled>Extract columns</button>
      </div>
    </form>
    <div class="extract-done" hidden>
      <div class="extract-done-body" tabindex="-1"></div>
      <div class="modal-footer">
        <a class="modal-btn modal-btn-ghost extract-done-view" href="#"></a>
        <button type="button" class="modal-btn modal-btn-primary extract-done-close">Done</button>
      </div>
    </div>
  `;
  document.body.appendChild(modal);

  var state = (extractDialogState = {
    modal: modal,
    dialog: dialog,
    form: dialog.querySelector(".extract-form"),
    error: dialog.querySelector(".extract-error"),
    sourceName: dialog.querySelector(".extract-source-name"),
    intro: dialog.querySelector(".extract-intro"),
    columnList: dialog.querySelector(".extract-column-list"),
    columnsProblem: dialog.querySelector(".extract-columns-problem"),
    tableInput: dialog.querySelector(".extract-table-name"),
    targetLabel: dialog.querySelector(".extract-target-label"),
    existingBox: dialog.querySelector(".extract-existing"),
    existingName: dialog.querySelector(".extract-existing-name"),
    existingClear: dialog.querySelector(".extract-existing-clear"),
    suggestions: dialog.querySelector(".extract-suggestions"),
    suggestionList: dialog.querySelector(".extract-suggestion-list"),
    tableHelp: dialog.querySelector(".extract-table-help"),
    tableProblem: dialog.querySelector(".extract-table-problem"),
    pkField: dialog.querySelector(".extract-pk-field"),
    pkSelect: dialog.querySelector(".extract-primary-key"),
    pkHelp: dialog.querySelector("#extract-pk-help"),
    pkProblem: dialog.querySelector(".extract-pk-problem"),
    fkInput: dialog.querySelector(".extract-fk-column"),
    fkHelp: dialog.querySelector(".extract-fk-help"),
    fkProblem: dialog.querySelector(".extract-fk-problem"),
    labelField: dialog.querySelector(".extract-label-field"),
    labelSelect: dialog.querySelector(".extract-label-column"),
    labelHelp: dialog.querySelector("#extract-label-help"),
    preview: dialog.querySelector(".extract-preview"),
    footerInfo: dialog.querySelector(".extract-footer-info"),
    cancelButton: dialog.querySelector(".extract-cancel"),
    saveButton: dialog.querySelector(".extract-save"),
    done: dialog.querySelector(".extract-done"),
    doneBody: dialog.querySelector(".extract-done-body"),
    doneView: dialog.querySelector(".extract-done-view"),
    doneClose: dialog.querySelector(".extract-done-close"),
    data: null,
    // "new" to create the table, "existing" to extract into state.existing
    mode: "new",
    // The suggestion that was picked: {table, key, mapping}, see
    // extractSuggestions()
    existing: null,
    // The existing tables that can be extracted into, and the kind of
    // value each column of this table holds: null until loaded
    targets: null,
    columnKinds: null,
    targetsRequest: null,
    // Groups of source columns offered before any have been selected
    suggestedGroups: [],
    sampledRows: 0,
    groupKey: null,
    // Until the user types a name of their own, both follow the selection
    tableEdited: false,
    fkEdited: false,
    // null follows the suggestion. An empty string is an explicit choice
    // of Automatic (or Leave unchanged for an existing table).
    labelChoice: null,
    previewTimer: null,
    previewRequest: null,
    previewResult: null,
    previewPending: false,
    isSaving: false,
    isDone: false,
  });

  // Typing in either name, including deleting all of it, stops it following
  // the selection. Leaving the field empty hands it back to the default
  state.tableInput.addEventListener("input", function () {
    state.tableEdited = true;
    extractSyncNames(state);
    extractSchedulePreview(state);
  });
  state.tableInput.addEventListener("blur", function () {
    if (state.tableEdited && state.tableInput.value.trim() === "") {
      state.tableEdited = false;
      extractSyncNames(state);
      extractSchedulePreview(state, true);
    }
  });
  state.existingClear.addEventListener("click", function () {
    extractSetMode(state, "new");
    extractSchedulePreview(state, true);
    state.tableInput.focus();
  });
  state.pkSelect.addEventListener("change", function () {
    extractSyncNames(state);
    extractSchedulePreview(state, true);
  });
  state.labelSelect.addEventListener("change", function () {
    var option = state.labelSelect.selectedOptions[0];
    state.labelChoice = option.dataset.source || option.value;
  });
  state.fkInput.addEventListener("input", function () {
    state.fkEdited = true;
    extractSchedulePreview(state);
  });
  state.fkInput.addEventListener("blur", function () {
    if (state.fkEdited && state.fkInput.value.trim() === "") {
      state.fkEdited = false;
      extractSyncNames(state);
      extractSchedulePreview(state, true);
    }
  });
  state.cancelButton.addEventListener("click", function () {
    modal.requestClose("cancel");
  });
  state.doneClose.addEventListener("click", function () {
    modal.close({ restoreFocus: false });
  });
  state.form.addEventListener("submit", function (ev) {
    ev.preventDefault();
    extractSubmit(state);
  });
  dialog.addEventListener("close", function () {
    extractCancelPreview(state);
    state.labelChoice = null;
    extractUpdateLabelColumn(state, null);
    if (state.targetsRequest) {
      state.targetsRequest.abort();
      state.targetsRequest = null;
    }
    // The table on the page behind the dialog is out of date
    if (state.isDone) {
      location.reload();
    }
  });
  return state;
}

function extractSelectedRows(state) {
  return Array.from(
    state.columnList.querySelectorAll(".extract-column-row"),
  ).filter(function (row) {
    return row.querySelector(".extract-column-checkbox").checked;
  });
}

function extractCheckColumn(row, checked) {
  row.querySelector(".extract-column-checkbox").checked = checked;
  row.classList.toggle("extract-column-selected", checked);
  row.querySelector(".extract-column-rename-wrap").hidden = !checked;
}

// Select all the columns together, so this only requests one preview.
function extractChooseGroup(state, group) {
  state.columnList
    .querySelectorAll(".extract-column-row")
    .forEach(function (row) {
      if (group.columns.includes(row.dataset.column)) {
        extractCheckColumn(row, true);
      }
    });
  state.groupKey = group.pk;
  extractSyncPrimaryKey(state);
  state.pkSelect.value = group.pk;
  extractSyncNames(state);
  extractRenderSuggestions(state);
  extractSchedulePreview(state, true);
  state.pkSelect.focus({ preventScroll: true });
}

// The existing tables that the selected columns could be extracted into.
// Values are matched to rows of the table using one of its unique keys, so
// a table suits the selection if it has a key with a column for each
// selected column, holding the same kind of value. Each suggestion is
// {table, key, mapping}: mapping is selected column -> column of the key
function extractSuggestions(state) {
  var selected = extractSelectedRows(state).map(function (row) {
    return row.dataset.column;
  });
  if (!selected.length || !state.targets) {
    return [];
  }
  var suggestions = [];
  state.targets.forEach(function (target) {
    target.unique_keys.forEach(function (key) {
      var mapping = extractMapToKey(state, selected, target, key);
      if (mapping) {
        suggestions.push({ table: target.name, key: key, mapping: mapping });
      }
    });
  });
  return suggestions;
}

// Pairs each selected column with a column of key: the one of the same
// name where there is one, otherwise the first that holds the same kind
// of value. Returns null if they do not all pair up
function extractMapToKey(state, selected, target, key) {
  if (key.length !== selected.length) {
    return null;
  }
  var kinds = {};
  target.columns.forEach(function (column) {
    kinds[column.name] = column.kind;
  });
  function suits(column, keyColumn) {
    return (state.columnKinds || {})[column] === kinds[keyColumn];
  }
  var mapping = {};
  var free = key.slice();
  selected.forEach(function (column) {
    if (free.indexOf(column) !== -1 && suits(column, column)) {
      mapping[column] = column;
      free.splice(free.indexOf(column), 1);
    }
  });
  for (var i = 0; i < selected.length; i += 1) {
    var column = selected[i];
    if (mapping[column]) {
      continue;
    }
    var match = free.find(function (keyColumn) {
      return suits(column, keyColumn);
    });
    if (!match) {
      return null;
    }
    mapping[column] = match;
    free.splice(free.indexOf(match), 1);
  }
  return mapping;
}

function extractSameSuggestion(a, b) {
  return (
    !!a && !!b && a.table === b.table && a.key.join("\n") === b.key.join("\n")
  );
}

function extractTableName(state) {
  return state.mode === "existing"
    ? state.existing.table
    : state.tableInput.value.trim();
}

// The name a selected column has in the other table: typed for a new
// table, picked from the columns of an existing one
function extractRowNewName(state, row) {
  return state.mode === "existing"
    ? row.querySelector(".extract-column-map").value
    : row.querySelector(".extract-column-rename").value.trim();
}

// The body of the request for the current state of the form
function extractPayload(state) {
  var rename = {};
  var columns = extractSelectedRows(state).map(function (row) {
    var name = row.dataset.column;
    var newName = extractRowNewName(state, row);
    if (newName && newName !== name) {
      rename[name] = newName;
    }
    return name;
  });
  var payload = {
    columns: columns,
    table: extractTableName(state),
    expected_table_exists: state.mode === "existing",
    fk_column: state.fkInput.value.trim(),
    rename: rename,
  };
  if (state.mode === "new" && state.pkSelect.value) {
    payload.pk = state.pkSelect.value;
  }
  return payload;
}

// Show each column's name in the new table, but keep the source name
// as its value so that renaming a column doesn't change the selection.
function extractSyncPrimaryKey(state) {
  var select = state.pkSelect;
  var previous = select.value;
  var rows = state.mode === "new" ? extractSelectedRows(state) : [];
  state.pkField.hidden = !rows.length;
  select.replaceChildren(_E("option", { value: "", text: "Generate id" }));
  rows.forEach(function (row) {
    var name = row.dataset.column;
    select.appendChild(
      _E("option", {
        value: name,
        text: extractRowNewName(state, row) || name,
        selected: name === previous,
      }),
    );
  });
}

// A chosen primary key keeps its original name as the foreign key.
// Otherwise name the foreign key for the new table or, for an existing
// table, the column it replaces.
function extractSyncNames(state) {
  var selected = extractSelectedRows(state).map(function (row) {
    return row.dataset.column;
  });
  if (!selected.includes(state.groupKey)) {
    state.groupKey = null;
  }
  if (state.mode === "new" && !state.tableEdited) {
    state.tableInput.value = state.groupKey
      ? state.groupKey.replace(/_id$/i, "") || state.groupKey
      : selected.join("_");
  }
  if (!state.fkEdited) {
    var table = extractTableName(state);
    if (state.pkSelect.value) {
      state.fkInput.value = state.pkSelect.value;
    } else if (state.mode === "existing" && selected.length === 1) {
      state.fkInput.value = selected[0] + "_id";
    } else {
      state.fkInput.value = table ? table + "_id" : "";
    }
  }
}

// In "existing" mode each selected column goes into a column of the
// chosen table's key. Fills in those menus, keeping a choice that still
// applies and otherwise using the suggestion's own pairing
function extractSyncMappings(state) {
  var key = state.mode === "existing" ? state.existing.key : [];
  Array.from(state.columnList.querySelectorAll(".extract-column-row")).forEach(
    function (row) {
      var select = row.querySelector(".extract-column-map");
      var checked = row.querySelector(".extract-column-checkbox").checked;
      var value = select.value;
      select.replaceChildren.apply(
        select,
        key.map(function (name) {
          return _E("option", { value: name, text: name });
        }),
      );
      if (!checked || key.indexOf(value) === -1) {
        value =
          (checked &&
            state.existing &&
            state.existing.mapping[row.dataset.column]) ||
          "";
      }
      select.value = value;
    },
  );
}

// Shows the controls for the mode: a name to type or the table that was
// picked, and for each selected column a name to type or a column to pick.
// suggestion is the existing table to use, for "existing"
function extractSetMode(state, mode, suggestion) {
  state.mode = mode;
  state.labelChoice = null;
  var existing = mode === "existing";
  state.existing = existing ? suggestion : null;
  state.tableInput.hidden = existing;
  state.existingBox.hidden = !existing;
  state.existingName.textContent = existing ? suggestion.table : "";
  // The label says what the control under it holds, since the name of a
  // new table is filled in and so hides any placeholder
  state.targetLabel.textContent = existing
    ? "Existing table"
    : "New table name";
  Array.from(state.columnList.querySelectorAll(".extract-column-row")).forEach(
    function (row) {
      row.querySelector(".extract-column-rename").hidden = existing;
      row.querySelector(".extract-column-map").hidden = !existing;
      row.querySelector(".extract-column-rename-label").textContent = existing
        ? "into"
        : "as";
      if (existing) {
        // Start from the suggestion's pairing, not an earlier table's
        row.querySelector(".extract-column-map").replaceChildren();
      }
    },
  );
  extractSyncMappings(state);
  extractSyncPrimaryKey(state);
  extractSyncNames(state);
  extractRenderSuggestions(state);
}

// The existing tables the selection could go into, as buttons. Called
// whenever the selection changes: a table that was picked but no longer
// suits the selection is dropped in favour of a new table
function extractRenderSuggestions(state) {
  var suggestions = extractSuggestions(state);
  if (state.mode === "existing") {
    var current = suggestions.find(function (suggestion) {
      return extractSameSuggestion(suggestion, state.existing);
    });
    if (!current) {
      extractSetMode(state, "new");
      return;
    }
    // The selection may have grown or shrunk within the same key
    state.existing.mapping = current.mapping;
  }
  // A table with several keys is listed once for each, naming the key
  var tableCounts = {};
  suggestions.forEach(function (suggestion) {
    tableCounts[suggestion.table] = (tableCounts[suggestion.table] || 0) + 1;
  });
  state.suggestions.hidden = !suggestions.length;
  state.suggestionList.replaceChildren.apply(
    state.suggestionList,
    suggestions.map(function (suggestion) {
      var pressed = extractSameSuggestion(suggestion, state.existing);
      var button = _E(
        "button",
        {
          type: "button",
          class: "extract-suggestion",
          attrs: { "aria-pressed": pressed ? "true" : "false" },
        },
        _E("span", {
          class: "extract-suggestion-table",
          text: suggestion.table,
        }),
        _E("span", {
          class: "extract-suggestion-key",
          text:
            (tableCounts[suggestion.table] > 1 ? "by " : "") +
            suggestion.key.join(", "),
        }),
      );
      button.addEventListener("click", function () {
        if (extractSameSuggestion(suggestion, state.existing)) {
          extractSetMode(state, "new");
        } else {
          extractSetMode(state, "existing", suggestion);
        }
        extractSchedulePreview(state, true);
      });
      return button;
    }),
  );
  extractUpdateTargetHelp(state);
}

function extractUpdateTargetHelp(state) {
  var help = "";
  if (state.mode === "existing") {
    help =
      "Values already in " +
      state.existing.table +
      " are matched to its rows. Any others are added to it.";
  }
  state.tableHelp.textContent = help;
}

// Asks which existing tables can be extracted into, each time the dialog
// opens. Until the answer arrives only a new table can be chosen
async function extractLoadTargets(state) {
  var controller = new AbortController();
  state.targetsRequest = controller;
  state.targets = null;
  state.columnKinds = null;
  var data = null;
  var url = state.data.path;
  if (!extractSelectedRows(state).length) {
    url += "?suggest=1";
  }
  try {
    data = await extractFetchJson(url, controller.signal);
  } catch (error) {
    if (error && error.name === "AbortError") {
      return;
    }
    console.error(error);
  }
  if (state.targetsRequest !== controller) {
    return;
  }
  state.targetsRequest = null;
  state.targets = (data && data.tables) || [];
  state.columnKinds = (data && data.column_kinds) || {};
  extractRenderSuggestions(state);
  if (data && data.suggested_groups && data.suggested_groups.length) {
    state.suggestedGroups = data.suggested_groups;
    state.sampledRows = data.sampled_rows;
    // The user may already be previewing a selection.
    if (!extractSelectedRows(state).length) {
      extractRenderEmpty(state);
    }
  }
}

async function extractFetchJson(url, signal) {
  var response = await fetch(url, {
    headers: { Accept: "application/json" },
    signal: signal,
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

function extractBuildColumnRow(state, column, index) {
  var id = "extract-column-" + index;
  var checkbox = _E("input", {
    type: "checkbox",
    id: id,
    class: "extract-column-checkbox",
    disabled: !!column.is_pk,
  });
  var rename = _E("input", {
    type: "text",
    class: "extract-input extract-column-rename",
    placeholder: column.name,
    autocomplete: "off",
    spellcheck: false,
    attrs: {
      "aria-label": "Name for " + column.name + " in the new table",
      autocapitalize: "off",
    },
  });
  var map = _E("select", {
    class: "extract-input extract-column-map",
    hidden: true,
    attrs: { "aria-label": "Column of the existing table for " + column.name },
  });
  var renameWrap = _E(
    "div",
    { class: "extract-column-rename-wrap", hidden: true },
    _E("span", { class: "extract-column-rename-label", text: "as" }),
    rename,
    map,
  );
  var label = _E(
    "label",
    { class: "extract-column-label", htmlFor: id },
    checkbox,
    _E("span", { class: "extract-column-name", text: column.name }),
  );
  if (column.is_pk) {
    label.appendChild(
      _E("span", { class: "extract-column-note", text: "primary key" }),
    );
  } else if (column.is_fk) {
    label.appendChild(
      _E("span", { class: "extract-column-note", text: "foreign key" }),
    );
  }
  label.appendChild(
    _E("span", {
      class: "extract-column-type",
      text: (column.type || "").toLowerCase(),
    }),
  );
  var row = _E(
    "li",
    {
      class:
        "extract-column-row" + (column.is_pk ? " extract-column-disabled" : ""),
      dataset: { column: column.name },
    },
    label,
    renameWrap,
  );
  checkbox.addEventListener("change", function () {
    extractCheckColumn(row, checkbox.checked);
    extractRenderSuggestions(state);
    extractSyncMappings(state);
    extractSyncPrimaryKey(state);
    extractSyncNames(state);
    extractSchedulePreview(state, true);
  });
  map.addEventListener("change", function () {
    extractSchedulePreview(state, true);
  });
  rename.addEventListener("input", function () {
    extractSyncPrimaryKey(state);
    extractSchedulePreview(state);
  });
  return row;
}

function extractSetProblem(element, input, messages) {
  element.hidden = !messages.length;
  element.textContent = messages.join(" ");
  if (input) {
    input.classList.toggle("extract-input-invalid", !!messages.length);
    if (messages.length) {
      input.setAttribute("aria-invalid", "true");
    } else {
      input.removeAttribute("aria-invalid");
    }
  }
}

function extractShowProblems(state, problems) {
  function messagesFor(fields) {
    return problems
      .filter(function (problem) {
        return fields.indexOf(problem.field) !== -1;
      })
      .map(function (problem) {
        return problem.message;
      });
  }
  extractSetProblem(
    state.columnsProblem,
    null,
    messagesFor(["columns", "rename"]),
  );
  extractSetProblem(
    state.tableProblem,
    state.mode === "existing" ? null : state.tableInput,
    messagesFor(["table"]),
  );
  if (state.mode === "existing") {
    state.tableInput.classList.remove("extract-input-invalid");
  }
  extractSetProblem(state.pkProblem, state.pkSelect, messagesFor(["pk"]));
  extractSetProblem(state.fkProblem, state.fkInput, messagesFor(["fk_column"]));
}

function extractUpdateSaveButton(state) {
  var result = state.previewResult;
  var count = extractSelectedRows(state).length;
  state.saveButton.disabled =
    state.isSaving ||
    state.previewPending ||
    !count ||
    !result ||
    !result.can_extract;
  state.saveButton.textContent = state.isSaving
    ? "Extracting…"
    : count > 1
      ? "Extract " + count + " columns"
      : "Extract column";
  var table = extractTableName(state);
  var pk = state.pkSelect.value
    ? state.pkSelect.selectedOptions[0].textContent
    : "id";
  if (result && !state.previewPending && result.extracted_pk) {
    pk = result.extracted_pk;
  }
  state.pkHelp.hidden = !state.pkSelect.value || count < 2;
  state.fkHelp.textContent = table
    ? "Links " + state.data.tableName + " to " + table + "." + pk + "."
    : "";
}

function extractCancelPreview(state) {
  window.clearTimeout(state.previewTimer);
  state.previewTimer = null;
  if (state.previewRequest) {
    state.previewRequest.abort();
    state.previewRequest = null;
  }
}

// The preview supplies both the permission and the final column names.
// For a new table, follow a chosen column through any further renames.
function extractUpdateLabelColumn(state, result) {
  var select = state.labelSelect;
  select.replaceChildren();
  state.labelField.hidden = true;
  if (!result || !result.can_extract) {
    return;
  }
  if (!result.can_set_label_column) {
    state.labelChoice = null;
    return;
  }
  select.appendChild(
    _E("option", {
      value: "",
      text: result.table_exists ? "Leave unchanged" : "Automatic",
    }),
  );
  var columns = result.target_columns.filter(function (column) {
    return !column.is_pk && column.name.trim() && !/[{}]/.test(column.name);
  });
  var chosen = columns.find(function (column) {
    return (
      (result.table_exists ? column.name : column.source) === state.labelChoice
    );
  });
  if (!chosen && state.labelChoice !== "") {
    // The previous label might have been removed or become the primary key.
    state.labelChoice = null;
    if (!result.table_exists && result.columns.length > 1) {
      chosen = columns.find(function (column) {
        return (
          !/(^|_)id$/i.test(column.name) && !/[a-z0-9]I[dD]$/.test(column.name)
        );
      });
    }
  }
  columns.forEach(function (column) {
    var option = _E("option", { value: column.name, text: column.name });
    if (!result.table_exists) {
      option.dataset.source = column.source;
    }
    option.selected = column === chosen;
    select.appendChild(option);
  });
  state.labelHelp.textContent =
    "Choose how Datasette labels links to rows in " + result.table + ".";
  state.labelField.hidden = select.options.length < 2;
  select.disabled = false;
}

// immediate skips the pause that waits for typing to finish
function extractSchedulePreview(state, immediate) {
  extractCancelPreview(state);
  extractClearError(state);
  var hasSelection = extractSelectedRows(state).length > 0;
  var previous = state.previewResult;
  if (
    !hasSelection ||
    !previous ||
    previous.table !== extractTableName(state) ||
    previous.table_exists !== (state.mode === "existing")
  ) {
    extractUpdateLabelColumn(state, null);
  }
  if (!hasSelection) {
    state.labelChoice = null;
    state.previewPending = false;
    state.previewResult = null;
    extractShowProblems(state, []);
    extractRenderEmpty(state);
    extractUpdateSaveButton(state);
    return;
  }
  state.previewPending = true;
  state.labelSelect.disabled = true;
  if (state.preview.querySelector(".extract-groups")) {
    extractRenderMessage(state, "Loading preview…", "");
  }
  state.preview.classList.add("extract-preview-stale");
  extractUpdateSaveButton(state);
  state.previewTimer = window.setTimeout(
    function () {
      extractLoadPreview(state);
    },
    immediate ? 0 : EXTRACT_PREVIEW_DELAY_MS,
  );
}

async function extractLoadPreview(state) {
  var controller = new AbortController();
  state.previewRequest = controller;
  // Without "confirm" nothing changes
  var payload = extractPayload(state);
  var result = null;
  var failure = null;
  try {
    var response = await fetch(state.data.path, {
      method: "POST",
      headers: {
        "Content-Type": "application/json",
        Accept: "application/json",
      },
      body: JSON.stringify(payload),
      signal: controller.signal,
    });
    try {
      result = await response.json();
    } catch (_error) {
      result = null;
    }
    if (!response.ok || !result || result.ok === false) {
      failure = rowMutationRequestError(response, result);
      result = null;
    }
  } catch (error) {
    if (error && error.name === "AbortError") {
      return;
    }
    failure = error;
  }
  if (state.previewRequest !== controller) {
    return;
  }
  state.previewRequest = null;
  state.previewPending = false;
  if (result && state.mode === "new" && result.table_exists) {
    // A name typed for a new table that belongs to an existing one
    result.can_extract = false;
    result.problems = [
      {
        field: "table",
        message:
          result.table +
          " already exists: pick a different name" +
          (extractSuggestions(state).some(function (suggestion) {
            return suggestion.table === result.table;
          })
            ? ", or choose it from the existing tables below"
            : ""),
      },
    ];
  }
  var firstGroupPreview = state.groupKey && !state.previewResult;
  state.previewResult = result;
  extractUpdateLabelColumn(state, result);
  state.preview.classList.remove("extract-preview-stale");
  if (failure) {
    extractShowProblems(state, []);
    extractRenderMessage(
      state,
      "Could not preview this change",
      failure.message || String(failure),
    );
  } else {
    extractShowProblems(state, result.problems);
    extractRenderPreview(state, result);
  }
  extractUpdateSaveButton(state);
  // The key and label controls can shrink the column list. Scroll it only
  // after laying out the first preview, leaving the dialog itself in place.
  if (firstGroupPreview) {
    var first = state.columnList.querySelector(".extract-column-selected");
    if (first) {
      state.columnList.scrollTop =
        first.offsetTop - state.columnList.firstElementChild.offsetTop;
    }
  }
}

function extractRenderMessage(state, title, text) {
  state.preview.replaceChildren(
    _E(
      "div",
      { class: "extract-preview-empty" },
      _E("p", { class: "extract-preview-empty-title", text: title }),
      _E("p", { class: "extract-preview-empty-text", text: text }),
    ),
  );
}

function extractRenderEmpty(state) {
  state.preview.classList.remove("extract-preview-stale");
  if (state.suggestedGroups.length) {
    var groups = _E(
      "div",
      { class: "extract-groups" },
      _E("h3", {
        class: "extract-groups-title extract-preview-empty-title",
        text: "Suggested groups",
      }),
      _E("p", {
        class: "extract-groups-note extract-preview-empty-text",
        text:
          "Based on a sample of " +
          extractPlural(state.sampledRows, "row", "rows") +
          ".",
      }),
    );
    state.suggestedGroups.forEach(function (group) {
      var columns = group.columns.filter(function (name) {
        return name !== group.pk;
      });
      var button = _E(
        "button",
        {
          type: "button",
          class: "extract-group",
          dataset: { pk: group.pk },
          attrs: {
            "aria-label":
              "Preview " +
              group.columns.join(", ") +
              " with " +
              group.pk +
              " as the primary key",
          },
        },
        _E(
          "span",
          { class: "extract-group-key" },
          extractIcon(EXTRACT_KEY_ICON, "extract-group-icon"),
          group.pk,
        ),
        _E("span", { class: "extract-group-action", text: "Preview →" }),
        _E("span", {
          class: "extract-group-columns",
          text: columns.join(", "),
        }),
      );
      button.addEventListener("click", function () {
        extractChooseGroup(state, group);
      });
      groups.appendChild(button);
    });
    state.preview.replaceChildren(groups);
    return;
  }
  extractRenderMessage(
    state,
    "Pick the columns to extract",
    "A preview of the new table, and of " +
      state.data.tableName +
      " without those columns, will appear here.",
  );
}

// One table of the before and after diagram: rows is a list of
// {name, type, kind} where kind is "pk", "fk", "new", "gone" or ""
function extractTableCard(name, badge, rows) {
  var list = _E("ul", { class: "extract-card-columns" });
  rows.forEach(function (row) {
    var item = _E("li", {
      class:
        "extract-card-column" +
        (row.kind ? " extract-card-column-" + row.kind : ""),
    });
    if (row.kind === "pk") {
      item.appendChild(extractIcon(EXTRACT_KEY_ICON, "extract-card-icon"));
    } else if (row.kind === "fk") {
      item.appendChild(extractIcon(EXTRACT_LINK_ICON, "extract-card-icon"));
    } else {
      item.appendChild(_E("span", { class: "extract-card-icon" }));
    }
    item.appendChild(
      _E("span", { class: "extract-card-column-name", text: row.name }),
    );
    if (row.note) {
      item.appendChild(
        _E("span", { class: "extract-card-column-note", text: row.note }),
      );
    }
    list.appendChild(item);
  });
  var heading = _E(
    "div",
    { class: "extract-card-heading" },
    _E("span", { class: "extract-card-name", text: name }),
  );
  if (badge) {
    heading.appendChild(
      _E("span", {
        class: "extract-card-badge extract-card-badge-" + badge,
        text: badge,
      }),
    );
  }
  return _E("div", { class: "extract-card" }, heading, list);
}

// Columns of the source table to show: all of them for a small table,
// otherwise the ones around the change
var EXTRACT_CARD_MAX_ROWS = 9;

function extractSourceCardRows(result) {
  var rows = [];
  result.source_columns.forEach(function (column) {
    if (column.is_fk) {
      rows.push({
        name: column.name,
        kind: "fk",
        note: "→ " + result.table + "." + (result.extracted_pk || "id"),
      });
      result.columns.forEach(function (extracted) {
        if (extracted.name !== column.name) {
          rows.push({ name: extracted.name, kind: "gone" });
        }
      });
    } else {
      rows.push({ name: column.name, kind: column.is_pk ? "pk" : "" });
    }
  });
  if (rows.length <= EXTRACT_CARD_MAX_ROWS) {
    return rows;
  }
  // Keep primary keys and the change, then fill up with what is around it
  var keep = rows.map(function (row) {
    return row.kind !== "";
  });
  var kept = keep.filter(Boolean).length;
  for (var i = 0; i < rows.length && kept < EXTRACT_CARD_MAX_ROWS - 1; i += 1) {
    if (!keep[i]) {
      keep[i] = true;
      kept += 1;
    }
  }
  var shown = [];
  var hidden = 0;
  rows.forEach(function (row, index) {
    if (keep[index]) {
      shown.push(row);
    } else {
      hidden += 1;
    }
  });
  if (hidden) {
    shown.push({
      name: "+ " + extractPlural(hidden, "more column", "more columns"),
      kind: "more",
    });
  }
  return shown;
}

// The table the columns are extracted into. A new one has just its
// primary key and those columns. An existing one shows which of its
// columns take the values of which extracted column
function extractTargetCardRows(result) {
  var rows = result.target_columns.map(function (column) {
    if (column.is_pk) {
      return { name: column.name, kind: "pk" };
    }
    if (!column.source) {
      return { name: column.name, kind: "" };
    }
    return {
      name: column.name,
      kind: "new",
      note:
        result.table_exists && column.source !== column.name
          ? "← " + column.source
          : "",
    };
  });
  if (rows.length <= EXTRACT_CARD_MAX_ROWS) {
    return rows;
  }
  var shown = rows.filter(function (row) {
    return row.kind !== "";
  });
  var others = rows.filter(function (row) {
    return row.kind === "";
  });
  var room = Math.max(0, EXTRACT_CARD_MAX_ROWS - 1 - shown.length);
  shown = shown.concat(others.slice(0, room));
  if (others.length > room) {
    shown.push({
      name:
        "+ " +
        extractPlural(others.length - room, "more column", "more columns"),
      kind: "more",
    });
  }
  return shown;
}

function extractSampleCell(value) {
  if (value === null) {
    return _E("td", { class: "extract-sample-null", text: "null" });
  }
  if (value && typeof value === "object" && value.blob) {
    return _E("td", {
      class: "extract-sample-null",
      text: "<Binary: " + extractPlural(value.length, "byte", "bytes") + ">",
    });
  }
  if (value === "") {
    return _E("td", { class: "extract-sample-null", text: "empty string" });
  }
  return _E("td", { text: String(value) });
}

function extractRenderPreview(state, result) {
  var source = state.data.tableName;
  var nodes = [];
  var tableName = result.table || "new table";

  // Before and after
  var existing = !!result.table_exists;
  var targetRows = extractTargetCardRows(result);
  nodes.push(
    _E(
      "div",
      { class: "extract-diagram" },
      extractTableCard(source, "", extractSourceCardRows(result)),
      extractIcon(EXTRACT_LINK_ICON, "extract-diagram-arrow"),
      extractTableCard(tableName, existing ? "existing" : "new", targetRows),
    ),
  );

  // What it does to the data
  var stats = _E("div", { class: "extract-stats" });
  function stat(value, label) {
    stats.appendChild(
      _E(
        "div",
        { class: "extract-stat" },
        _E("span", {
          class: "extract-stat-value",
          text: value === null ? "–" : m2mNumberText(value),
        }),
        _E("span", { class: "extract-stat-label", text: label }),
      ),
    );
  }
  stat(result.row_count, "rows in " + source);
  if (existing) {
    stat(result.new_row_count, "rows added to " + tableName);
  } else {
    stat(result.distinct_count, "rows in " + tableName);
  }
  nodes.push(stats);

  var notes = [];
  if (
    existing &&
    result.distinct_count !== null &&
    result.new_row_count !== null
  ) {
    var matched = result.distinct_count - result.new_row_count;
    if (!result.distinct_count) {
      // Nothing to match: the notes below say why
    } else if (!result.new_row_count) {
      notes.push(
        (result.distinct_count === 1
          ? "The one value is"
          : "All " + m2mNumberText(result.distinct_count) + " values are") +
          " already in " +
          tableName +
          ", so no rows will be added to it.",
      );
    } else if (!matched) {
      notes.push(
        "None of these values are in " +
          tableName +
          " yet, so each one will be added to it.",
      );
    } else {
      notes.push(
        m2mNumberText(matched) +
          " of " +
          extractPlural(result.distinct_count, "value is", "values are") +
          " already in " +
          tableName +
          ".",
      );
    }
  }
  if (result.row_count === null || result.distinct_count === null) {
    notes.push(
      "This table is too large to count quickly, so some numbers are missing.",
    );
  }
  if (result.null_row_count) {
    notes.push(
      extractPlural(result.null_row_count, "row has", "rows have") +
        " no value in " +
        (result.columns.length > 1 ? "any of these columns" : "this column") +
        " and will get a null " +
        result.fk_column +
        ".",
    );
  }
  if (
    !existing &&
    result.distinct_count !== null &&
    result.row_count !== null &&
    result.distinct_count > 1 &&
    result.distinct_count + (result.null_row_count || 0) >= result.row_count
  ) {
    notes.push(
      "Every row has a different value, so the new table will be as long as this one.",
    );
  }
  notes.forEach(function (note) {
    nodes.push(_E("p", { class: "extract-note", text: note }));
  });

  // What ends up in the new table
  if (result.sample_rows && result.sample_rows.length) {
    var head = _E("tr", {});
    result.columns.forEach(function (column) {
      head.appendChild(
        _E("th", { scope: "col", text: column.new_name || column.name }),
      );
    });
    var showStatus = existing && result.can_extract;
    if (showStatus) {
      head.appendChild(
        _E("th", { scope: "col", class: "extract-sample-status", text: "" }),
      );
    }
    head.appendChild(
      _E("th", { scope: "col", class: "extract-sample-count", text: "rows" }),
    );
    var body = _E("tbody", {});
    result.sample_rows.forEach(function (row) {
      var tr = _E("tr", {});
      row.values.forEach(function (value) {
        tr.appendChild(extractSampleCell(value));
      });
      if (showStatus) {
        tr.appendChild(
          _E(
            "td",
            { class: "extract-sample-status" },
            _E("span", {
              class:
                "extract-sample-badge" +
                (row.exists ? "" : " extract-sample-badge-new"),
              text: row.exists ? "matched" : "new",
            }),
          ),
        );
      }
      tr.appendChild(
        _E("td", {
          class: "extract-sample-count",
          text: m2mNumberText(row.row_count),
        }),
      );
      body.appendChild(tr);
    });
    var more =
      result.distinct_count !== null &&
      result.distinct_count > result.sample_rows.length;
    nodes.push(
      _E(
        "div",
        { class: "extract-sample" },
        _E("p", {
          class: "extract-sample-title",
          text: more ? "Most common values" : "Values",
        }),
        _E(
          "div",
          { class: "extract-sample-scroll" },
          _E(
            "table",
            { class: "extract-sample-table" },
            _E("thead", {}, head),
            body,
          ),
        ),
        more
          ? _E("p", {
              class: "extract-sample-more",
              text:
                "and " +
                extractPlural(
                  result.distinct_count - result.sample_rows.length,
                  "other",
                  "others",
                ),
            })
          : _E("span", {}),
      ),
    );
  } else if (result.sample_rows && result.row_count !== 0) {
    nodes.push(
      _E("p", {
        class: "extract-note",
        text: "No rows have a value here, so the new table will be empty.",
      }),
    );
  } else if (result.row_count === 0) {
    nodes.push(
      _E("p", {
        class: "extract-note",
        text: source + " has no rows yet, so the new table will be empty.",
      }),
    );
  }
  state.preview.replaceChildren.apply(state.preview, nodes);
}

function extractClearError(state) {
  state.error.hidden = true;
  state.error.textContent = "";
}

function extractShowError(state, message) {
  state.error.hidden = false;
  state.error.textContent = message;
  state.error.focus();
}

function extractSetSaving(state, isSaving) {
  state.isSaving = isSaving;
  state.modal.busy = isSaving;
  Array.from(state.form.querySelectorAll("input")).forEach(function (input) {
    if (input.closest(".extract-column-disabled")) {
      return;
    }
    input.disabled = isSaving;
  });
  state.cancelButton.disabled = isSaving;
  state.pkSelect.disabled = isSaving;
  state.labelSelect.disabled = isSaving;
  extractUpdateSaveButton(state);
}

async function extractSubmit(state) {
  if (state.isSaving || state.saveButton.disabled) {
    return;
  }
  extractClearError(state);
  extractSetSaving(state, true);
  var payload = extractPayload(state);
  payload.confirm = true;
  if (state.previewResult.can_set_label_column && state.labelSelect.value) {
    payload.label_column = state.labelSelect.value;
  }
  var data = null;
  try {
    var response = await fetch(state.data.path, {
      method: "POST",
      headers: {
        "Content-Type": "application/json",
        Accept: "application/json",
      },
      body: JSON.stringify(payload),
    });
    try {
      data = await response.json();
    } catch (_error) {
      data = null;
    }
    if (!response.ok || !data || data.ok === false) {
      throw rowMutationRequestError(response, data);
    }
  } catch (error) {
    extractSetSaving(state, false);
    extractShowError(state, error.message || String(error));
    return;
  }
  extractSetSaving(state, false);
  extractShowDone(state, data);
}

function extractShowDone(state, data) {
  state.isDone = true;
  state.form.hidden = true;
  state.done.hidden = false;
  state.doneBody.replaceChildren(
    extractIcon(EXTRACT_DONE_ICON, "extract-done-icon"),
    _E("p", {
      class: "extract-done-title",
      text: data.extracted_table_created
        ? "Created " +
          data.extracted_table +
          " with " +
          extractPlural(data.extracted_rows, "row", "rows")
        : data.extracted_rows_added
          ? "Added " +
            extractPlural(data.extracted_rows_added, "row", "rows") +
            " to " +
            data.extracted_table
          : "Matched every value to a row of " + data.extracted_table,
    }),
    _E(
      "p",
      { class: "extract-done-text" },
      _E("code", { text: data.table + "." + data.fk_column }),
      " now points at ",
      _E("code", {
        text: data.extracted_table + "." + (data.extracted_pk || "id"),
      }),
      ".",
    ),
  );
  if (data.label_column_warning) {
    state.doneBody.appendChild(
      _E("p", {
        class: "extract-done-warning",
        attrs: { role: "alert" },
        text: data.label_column_warning,
      }),
    );
  }
  state.doneView.textContent = "View " + data.extracted_table;
  state.doneView.href = data.extracted_table_url;
  state.doneClose.focus();
}

// options.column is a column to start with selected: the dialog is opened
// by the "Extract columns" table action, and by "Extract this column" in
// each column's menu
function openExtractColumnsDialog(button, manager, options) {
  var data = extractColumnsData();
  if (!data || !window.HTMLDialogElement) {
    return;
  }
  var state = ensureExtractDialog();
  var menu = button && button.closest ? button.closest("details") : null;
  if (menu) {
    menu.open = false;
  }
  var preselect = (options && options.column) || null;

  state.data = data;
  state.isDone = false;
  state.tableEdited = false;
  state.fkEdited = false;
  state.previewResult = null;
  state.previewPending = false;
  state.form.hidden = false;
  state.done.hidden = true;
  state.sourceName.textContent = data.tableName;
  state.intro.replaceChildren(
    "Each distinct value becomes a row of another table, and ",
    _E("code", { text: data.tableName }),
    " keeps a foreign key pointing at it. Pick several columns to extract their combinations.",
  );
  state.columnList.replaceChildren.apply(
    state.columnList,
    data.columns.map(function (column, index) {
      return extractBuildColumnRow(state, column, index);
    }),
  );
  state.tableInput.value = "";
  state.pkSelect.value = "";
  state.mode = "new";
  state.existing = null;
  state.targets = null;
  state.columnKinds = null;
  state.suggestedGroups = [];
  state.groupKey = null;
  state.fkInput.value = "";
  extractClearError(state);
  extractShowProblems(state, []);
  extractSetSaving(state, false);

  var focusTarget = state.columnList.querySelector(
    ".extract-column-checkbox:not(:disabled)",
  );
  var selected = Array.from(
    state.columnList.querySelectorAll(".extract-column-row"),
  ).find(function (row) {
    return row.dataset.column === preselect;
  });
  if (selected && !selected.classList.contains("extract-column-disabled")) {
    extractCheckColumn(selected, true);
    focusTarget = state.tableInput;
  }
  extractSetMode(state, "new");
  extractSchedulePreview(state, true);
  extractLoadTargets(state);

  state.modal.show({
    returnFocusTo: button,
    initialFocus: function () {
      if (!focusTarget) {
        return;
      }
      focusTarget.focus();
      if (focusTarget === state.tableInput) {
        focusTarget.select();
        selected.scrollIntoView({ block: "nearest" });
      }
    },
  });
}

window.datasetteEditTools = Object.assign(window.datasetteEditTools || {}, {
  openExtractColumnsDialog: openExtractColumnsDialog,
});
