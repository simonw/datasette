// The "Set label column" dialog on the table page, for actors with the
// set-label-column permission. window._setLabelColumnData is the
// set_label_column_ui extra, see SetLabelColumnUiExtra.
//
// A table's label is either one of its columns or a template that combines
// them, such as "{app_label}: {model}". The dialog saves it with
// POST /db/table/-/set-label-column, see TableSetLabelColumnView.
(function () {
  var state = null;

  function data() {
    return window._setLabelColumnData || null;
  }

  // The parts of a label template, as {column: name} and {text: literal}
  // objects, or throws an Error describing the problem. This follows
  // parse_label_spec() in datasette/labels.py, which checks it again.
  function templateParts(template) {
    var parts = [];
    var text = "";
    var i = 0;
    while (i < template.length) {
      var pair = template.slice(i, i + 2);
      if (pair === "{{" || pair === "}}") {
        text += pair[0];
        i += 2;
      } else if (template[i] === "{") {
        var end = template.indexOf("}", i + 1);
        if (end === -1) {
          throw new Error(
            "Label template has a { with no closing }, use {{ for a literal {",
          );
        }
        var name = template.slice(i + 1, end);
        if (!name) {
          throw new Error("Label template has an empty {}");
        }
        if (text) {
          parts.push({ text: text });
          text = "";
        }
        parts.push({ column: name });
        i = end + 1;
      } else if (template[i] === "}") {
        throw new Error(
          "Label template has a } with no opening {, use }} for a literal }",
        );
      } else {
        text += template[i];
        i += 1;
      }
    }
    if (text) {
      parts.push({ text: text });
    }
    return parts;
  }

  // The column a name refers to, matched case-insensitively as SQLite does,
  // or null
  function findColumn(name) {
    var lower = name.toLowerCase();
    var columns = data().columns;
    for (var i = 0; i < columns.length; i++) {
      if (columns[i].toLowerCase() === lower) {
        return columns[i];
      }
    }
    return null;
  }

  function valueText(value) {
    if (value === null || typeof value === "undefined") {
      return "";
    }
    if (typeof value === "object" && value.$base64) {
      var bytes = atob(value.encoded);
      var hex = "";
      for (var i = 0; i < bytes.length; i++) {
        hex += bytes.charCodeAt(i).toString(16).padStart(2, "0");
      }
      return "binary " + hex;
    }
    if (typeof value === "object" && "value" in value) {
      // A foreign key expanded with ?_labels=on
      return valueText(value.label !== null ? value.label : value.value);
    }
    return String(value);
  }

  // The label of a row for the preview, or null if it has none
  function labelFor(parts, row) {
    var columnParts = parts.filter(function (part) {
      return part.column !== undefined;
    });
    var empty = columnParts.every(function (part) {
      return valueText(row[findColumn(part.column)]) === "";
    });
    if (empty) {
      return null;
    }
    return parts
      .map(function (part) {
        return part.column === undefined
          ? part.text
          : valueText(row[findColumn(part.column)]);
      })
      .join("");
  }

  // The label_column the dialog would save: null for the default, a
  // column name, or a template
  function chosenValue() {
    var choice = state.dialog.querySelector(
      'input[name="set-label-column-choice"]:checked',
    ).value;
    if (choice === "default") {
      return null;
    }
    if (choice === "column") {
      return state.columnSelect.value;
    }
    return state.templateInput.value;
  }

  // The parts of the chosen label, or throws an Error if it cannot be used
  function chosenParts() {
    var value = chosenValue();
    if (value === null) {
      var defaultSpec = defaultLabelSpec();
      return defaultSpec ? partsForSpec(defaultSpec) : null;
    }
    return partsForSpec(value);
  }

  function partsForSpec(spec) {
    if (spec.indexOf("{") === -1 && spec.indexOf("}") === -1) {
      if (!spec.trim()) {
        throw new Error("Enter a label template");
      }
      return [{ column: spec }];
    }
    var parts = templateParts(spec);
    var columns = parts.filter(function (part) {
      return part.column !== undefined;
    });
    if (!columns.length) {
      throw new Error("Label template must use at least one {column}");
    }
    columns.forEach(function (part) {
      if (!findColumn(part.column)) {
        throw new Error("Column not found: " + part.column);
      }
    });
    return parts;
  }

  // The label the table uses without a saved one: its configuration, if
  // that can be used, otherwise the detected label column. A column name or
  // template, or null.
  function defaultLabelSpec() {
    var label = data()["default"];
    return label ? label.label_column || label.label_template : null;
  }

  function describeDefault() {
    var label = data()["default"];
    if (!label) {
      return "No label column could be detected, so rows are shown by their primary key.";
    }
    if (label.source === "configured") {
      return "From the table configuration: " + defaultLabelSpec();
    }
    return "Detected by Datasette: " + defaultLabelSpec();
  }

  function updatePreview() {
    var parts;
    state.error.hidden = true;
    state.templateError.hidden = true;
    state.templateError.textContent = "";
    try {
      parts = chosenParts();
    } catch (error) {
      state.templateError.textContent = error.message;
      state.templateError.hidden = false;
      state.preview.innerHTML = "";
      return;
    }
    state.preview.innerHTML = "";
    if (!state.rows) {
      return;
    }
    if (!state.rows.length) {
      state.preview.textContent = "This table has no rows to preview.";
      return;
    }
    state.rows.forEach(function (row) {
      var item = document.createElement("li");
      var label = parts ? labelFor(parts, row) : null;
      if (label === null) {
        var none = document.createElement("em");
        none.textContent = "no label";
        item.appendChild(none);
      } else {
        item.textContent = label;
      }
      state.preview.appendChild(item);
    });
  }

  function setBusy(isBusy) {
    state.modal.busy = isBusy;
    state.saveButton.disabled = isBusy;
    state.cancelButton.disabled = isBusy;
    state.saveButton.textContent = isBusy ? "Saving..." : "Save";
  }

  function showError(message) {
    state.error.textContent = message;
    state.error.hidden = false;
  }

  async function save(value) {
    var response = await fetch(data().path, {
      method: "POST",
      headers: {
        "Content-Type": "application/json",
        Accept: "application/json",
      },
      body: JSON.stringify({ label_column: value }),
    });
    var result = await response.json();
    if (!response.ok || result.ok === false) {
      throw new Error((result.errors || ["Request failed"]).join(" "));
    }
    return result;
  }

  // True if text ends with a {column}, rather than text or an escaped }}
  function endsWithColumn(text) {
    if (text.slice(-1) !== "}") {
      return false;
    }
    try {
      var parts = templateParts(text);
      return parts[parts.length - 1].column !== undefined;
    } catch (error) {
      return false;
    }
  }

  // True if text starts with a {column}, rather than an escaped {{
  function startsWithColumn(text) {
    return text[0] === "{" && text[1] !== "{";
  }

  // Inserts {column} into the template input at the cursor
  function insertColumn(column) {
    var input = state.templateInput;
    var start = input.selectionStart;
    var end = input.selectionEnd;
    if (start === null || typeof start === "undefined") {
      start = end = input.value.length;
    }
    var before = input.value.slice(0, start);
    var after = input.value.slice(end);
    var placeholder = "{" + column + "}";
    // Columns inserted next to each other are separated by a space, so
    // clicking first_name then last_name gives "{first_name} {last_name}"
    var prefix = endsWithColumn(before) ? " " : "";
    var suffix = startsWithColumn(after) ? " " : "";
    input.value = before + prefix + placeholder + suffix + after;
    input.focus();
    var cursor = start + prefix.length + placeholder.length;
    input.setSelectionRange(cursor, cursor);
    state.dialog.querySelector(
      'input[name="set-label-column-choice"][value="template"]',
    ).checked = true;
    updatePreview();
  }

  function option(value, title, description) {
    var label = document.createElement("label");
    label.className = "set-label-column-option";
    var input = document.createElement("input");
    input.type = "radio";
    input.name = "set-label-column-choice";
    input.value = value;
    var content = document.createElement("span");
    content.className = "set-label-column-option-content";
    var name = document.createElement("span");
    name.className = "set-label-column-option-name";
    name.textContent = title;
    var detail = document.createElement("span");
    detail.className = "set-label-column-option-description";
    detail.textContent = description;
    detail.hidden = !description;
    content.appendChild(name);
    content.appendChild(detail);
    label.appendChild(input);
    label.appendChild(content);
    return { label: label, input: input, content: content, detail: detail };
  }

  function ensureDialog() {
    if (state) {
      return state;
    }
    var modal = DatasetteModal.create();
    var dialog = modal.dialog;
    dialog.id = "set-label-column-dialog";
    dialog.className = "set-label-column-dialog";
    dialog.setAttribute("aria-labelledby", "set-label-column-title");
    dialog.innerHTML = `
      <div class="modal-header">
        <span class="modal-title" id="set-label-column-title">Set label column</span>
      </div>
      <p class="set-label-column-intro">The label is the text that names each row of this
      table: in links to it from other tables, in autocomplete and in related row pills.</p>
      <p class="set-label-column-error" role="alert" hidden></p>
      <div class="modal-body">
        <fieldset class="set-label-column-options" aria-label="Label"></fieldset>
        <h3 class="set-label-column-preview-heading">Preview</h3>
        <ul class="set-label-column-preview" aria-live="polite"></ul>
      </div>
      <div class="modal-footer">
        <span class="footer-info"></span>
        <button type="button" class="modal-btn modal-btn-ghost set-label-column-cancel">Cancel</button>
        <button type="button" class="modal-btn modal-btn-primary set-label-column-save">Save</button>
      </div>
    `;
    document.body.appendChild(modal);
    var fieldset = dialog.querySelector(".set-label-column-options");

    var defaultOption = option("default", "Default", "");
    fieldset.appendChild(defaultOption.label);

    var columnOption = option("column", "A column", "");
    var columnSelect = document.createElement("select");
    columnSelect.className = "set-label-column-select";
    columnSelect.setAttribute("aria-label", "Label column");
    data().columns.forEach(function (column) {
      var item = document.createElement("option");
      item.value = column;
      item.textContent = column;
      columnSelect.appendChild(item);
    });
    columnOption.content.appendChild(columnSelect);
    fieldset.appendChild(columnOption.label);

    var templateOption = option(
      "template",
      "A template",
      "Combine columns and text. {column} is replaced by that column's value, use {{ and }} for literal braces.",
    );
    var templateInput = document.createElement("input");
    templateInput.type = "text";
    templateInput.className = "set-label-column-template";
    templateInput.setAttribute("aria-label", "Label template");
    templateInput.placeholder = "{first_name} {last_name}";
    templateInput.spellcheck = false;
    templateInput.autocomplete = "off";
    // Not a login field, so 1Password should not offer to fill it
    templateInput.setAttribute("data-1p-ignore", "");
    var templateError = document.createElement("p");
    templateError.className = "set-label-column-template-error";
    templateError.hidden = true;
    var columnButtons = document.createElement("div");
    columnButtons.className = "set-label-column-insert";
    columnButtons.setAttribute("role", "group");
    columnButtons.setAttribute("aria-label", "Insert a column");
    data().columns.forEach(function (column) {
      var button = document.createElement("button");
      button.type = "button";
      button.className = "set-label-column-insert-button";
      button.textContent = column;
      button.setAttribute("aria-label", "Insert {" + column + "}");
      button.addEventListener("click", function () {
        insertColumn(column);
      });
      columnButtons.appendChild(button);
    });
    templateOption.content.appendChild(templateInput);
    templateOption.content.appendChild(templateError);
    templateOption.content.appendChild(columnButtons);
    fieldset.appendChild(templateOption.label);

    state = {
      modal: modal,
      dialog: dialog,
      error: dialog.querySelector(".set-label-column-error"),
      preview: dialog.querySelector(".set-label-column-preview"),
      footerInfo: dialog.querySelector(".footer-info"),
      cancelButton: dialog.querySelector(".set-label-column-cancel"),
      saveButton: dialog.querySelector(".set-label-column-save"),
      defaultOption: defaultOption,
      columnSelect: columnSelect,
      templateInput: templateInput,
      templateError: templateError,
      rows: null,
    };

    fieldset.addEventListener("change", updatePreview);
    columnSelect.addEventListener("change", function () {
      columnOption.input.checked = true;
      updatePreview();
    });
    templateInput.addEventListener("input", function () {
      templateOption.input.checked = true;
      updatePreview();
    });
    templateInput.addEventListener("focus", function () {
      if (!templateOption.input.checked) {
        templateOption.input.checked = true;
        updatePreview();
      }
    });
    state.cancelButton.addEventListener("click", function () {
      modal.requestClose("cancel");
    });
    state.saveButton.addEventListener("click", async function () {
      var value;
      try {
        chosenParts();
        value = chosenValue();
      } catch (error) {
        templateInput.focus();
        return;
      }
      if (value === (data().saved || null)) {
        modal.close();
        return;
      }
      setBusy(true);
      try {
        await save(value);
        location.reload();
      } catch (error) {
        setBusy(false);
        showError(error.message || "Request failed");
      }
    });
    return state;
  }

  // The first few rows of the table, for the preview
  async function loadPreviewRows() {
    var url = new URL(
      data().path.replace(/\/-\/set-label-column$/, ".json"),
      location.href,
    );
    url.searchParams.set("_shape", "objects");
    url.searchParams.set("_size", "5");
    ["_nocount", "_nofacet", "_nosuggest"].forEach(function (key) {
      url.searchParams.set(key, "1");
    });
    try {
      var response = await fetch(url, {
        headers: { Accept: "application/json" },
      });
      var result = await response.json();
      state.rows = result.rows || [];
    } catch (error) {
      state.rows = null;
      state.preview.textContent = "Rows could not be loaded for a preview.";
      return;
    }
    updatePreview();
  }

  // Fetch on the first open, before plugin or custom styles in the cascade.
  var stylesReady = null;
  function loadStyles() {
    var template = document.getElementById("set-label-column-styles");
    if (template && !stylesReady) {
      stylesReady = new Promise(function (resolve) {
        var link = template.content.firstElementChild.cloneNode(true);
        link.onload = resolve;
        link.onerror = function () {
          // The shared modal styles keep the dialog usable. Retry next time.
          link.remove();
          stylesReady = null;
          resolve();
        };
        var appUrl = new URL(template.dataset.appCss, document.baseURI).href;
        var appStyles = Array.from(document.head.querySelectorAll("link")).find(
          function (element) {
            return (
              element.relList.contains("stylesheet") && element.href === appUrl
            );
          },
        );
        if (appStyles) {
          appStyles.after(link);
        } else {
          document.head.prepend(link);
        }
      });
    }
    return stylesReady;
  }

  async function open() {
    var info = data();
    if (!info || !window.HTMLDialogElement) {
      return;
    }
    await loadStyles();
    if (state && state.dialog.open) {
      return;
    }
    ensureDialog();
    state.error.hidden = true;
    state.defaultOption.detail.textContent = describeDefault();
    state.defaultOption.detail.hidden = false;
    var saved = info.saved;
    var choice = "default";
    if (saved !== null && saved !== undefined) {
      if (saved.indexOf("{") === -1 && saved.indexOf("}") === -1) {
        choice = "column";
        state.columnSelect.value = findColumn(saved) || saved;
      } else {
        choice = "template";
        state.templateInput.value = saved;
      }
    }
    if (choice !== "column") {
      var defaultSpec = defaultLabelSpec();
      if (defaultSpec && findColumn(defaultSpec)) {
        state.columnSelect.value = findColumn(defaultSpec);
      }
    }
    state.dialog.querySelector(
      'input[name="set-label-column-choice"][value="' + choice + '"]',
    ).checked = true;
    state.footerInfo.textContent =
      saved !== null && saved !== undefined
        ? "Saved label: " + saved
        : "No label saved for this table.";
    setBusy(false);
    state.modal.show({
      initialFocus: state.dialog.querySelector(
        'input[name="set-label-column-choice"]:checked',
      ),
    });
    updatePreview();
    if (state.rows === null) {
      loadPreviewRows();
    }
  }

  document.addEventListener("click", function (ev) {
    var button = ev.target.closest(
      'button[data-table-action="set-label-column"]',
    );
    if (!button) {
      return;
    }
    ev.preventDefault();
    var menu = button.closest("details");
    if (menu) {
      menu.open = false;
    }
    open();
  });

  window.DatasetteSetLabelColumn = {
    open: open,
  };
})();
