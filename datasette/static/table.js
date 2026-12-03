var DROPDOWN_HTML = `<div class="datasette-menu-heading" role="presentation">
<strong class="datasette-menu-title"></strong>
<span class="dropdown-column-type"></span>
</div>
<ul class="dropdown-actions" role="none"></ul>
<p class="dropdown-column-description"></p>`;

var DROPDOWN_ICON_SVG = `<svg xmlns="http://www.w3.org/2000/svg" width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round">
  <circle cx="12" cy="12" r="3"></circle>
  <path d="M19.4 15a1.65 1.65 0 0 0 .33 1.82l.06.06a2 2 0 0 1 0 2.83 2 2 0 0 1-2.83 0l-.06-.06a1.65 1.65 0 0 0-1.82-.33 1.65 1.65 0 0 0-1 1.51V21a2 2 0 0 1-2 2 2 2 0 0 1-2-2v-.09A1.65 1.65 0 0 0 9 19.4a1.65 1.65 0 0 0-1.82.33l-.06.06a2 2 0 0 1-2.83 0 2 2 0 0 1 0-2.83l.06-.06a1.65 1.65 0 0 0 .33-1.82 1.65 1.65 0 0 0-1.51-1H3a2 2 0 0 1-2-2 2 2 0 0 1 2-2h.09A1.65 1.65 0 0 0 4.6 9a1.65 1.65 0 0 0-.33-1.82l-.06-.06a2 2 0 0 1 0-2.83 2 2 0 0 1 2.83 0l.06.06a1.65 1.65 0 0 0 1.82.33H9a1.65 1.65 0 0 0 1-1.51V3a2 2 0 0 1 2-2 2 2 0 0 1 2 2v.09a1.65 1.65 0 0 0 1 1.51 1.65 1.65 0 0 0 1.82-.33l.06-.06a2 2 0 0 1 2.83 0 2 2 0 0 1 0 2.83l-.06.06a1.65 1.65 0 0 0-.33 1.82V9a1.65 1.65 0 0 0 1.51 1H21a2 2 0 0 1 2 2 2 2 0 0 1-2 2h-.09a1.65 1.65 0 0 0-1.51 1z"></path>
</svg>`;

var SET_COLUMN_TYPE_DIALOG_ID = "set-column-type-dialog";
var setColumnTypeDialogState = null;
function getParams() {
  return new URLSearchParams(location.search);
}

function paramsToUrl(params) {
  var s = params.toString();
  return s ? "?" + s : location.pathname;
}

function sortDescUrl(column) {
  var params = getParams();
  params.set("_sort_desc", column);
  params.delete("_sort");
  params.delete("_next");
  return paramsToUrl(params);
}

function sortAscUrl(column) {
  var params = getParams();
  params.set("_sort", column);
  params.delete("_sort_desc");
  params.delete("_next");
  return paramsToUrl(params);
}

function facetUrl(column) {
  var params = getParams();
  params.append("_facet", column);
  return paramsToUrl(params);
}

function hideColumnUrl(column) {
  var params = getParams();
  params.append("_nocol", column);
  return paramsToUrl(params);
}

function showAllColumnsUrl() {
  var params = getParams();
  params.delete("_nocol");
  params.delete("_col");
  return paramsToUrl(params);
}

function notBlankUrl(column) {
  var params = getParams();
  params.set(`${column}__notblank`, "1");
  return paramsToUrl(params);
}

function getDisplayedFacets() {
  return Array.from(document.querySelectorAll(".facet-info")).map(
    (el) => el.dataset.column,
  );
}

function getColumnClassName(th) {
  return Array.from(th.classList).find((className) =>
    className.startsWith("col-"),
  );
}

function getColumnCells(th) {
  var table = th.closest("table");
  var columnClassName = getColumnClassName(th);
  if (!table || !columnClassName) {
    return [];
  }
  return Array.from(table.querySelectorAll("td." + columnClassName));
}

function getColumnMeta(th) {
  return {
    columnName: th.dataset.column,
    columnNotNull: th.dataset.columnNotNull === "1",
    columnType: th.dataset.columnType,
    isPk: th.dataset.isPk === "1",
  };
}

function getColumnTypeLabel(th) {
  var columnType = th.dataset.columnType;
  if (!columnType) {
    return null;
  }
  var notNull = th.dataset.columnNotNull === "1" ? " NOT NULL" : "";
  return `${columnType.toUpperCase()}${notNull}`;
}

function getColumnTypeText(th) {
  var label = getColumnTypeLabel(th);
  return label ? `Type: ${label}` : null;
}

function getSetColumnTypeData() {
  return window._setColumnTypeData || null;
}

function getSetColumnTypeConfig(column) {
  var data = getSetColumnTypeData();
  if (!data || !data.columns) {
    return null;
  }
  return data.columns[column] || null;
}

function canSetColumnType() {
  return !!(getSetColumnTypeData() && window.HTMLDialogElement && window.fetch);
}

function setColumnTypeActionLabel(column) {
  var columnConfig = getSetColumnTypeConfig(column);
  if (!columnConfig) {
    return null;
  }
  return columnConfig.current
    ? `Custom type: ${columnConfig.current.type}`
    : "Set custom type";
}

function createSetColumnTypeOption(value, name, description, checked) {
  var label = document.createElement("label");
  label.className = "set-column-type-option";

  var input = document.createElement("input");
  input.type = "radio";
  input.name = "set-column-type-choice";
  input.value = value;
  input.checked = checked;

  var content = document.createElement("span");
  content.className = "set-column-type-option-content";

  var title = document.createElement("span");
  title.className = "set-column-type-option-name";
  title.textContent = name;

  var detail = document.createElement("span");
  detail.className = "set-column-type-option-description";
  detail.textContent = description;

  content.appendChild(title);
  content.appendChild(detail);
  label.appendChild(input);
  label.appendChild(content);
  return label;
}

function setSetColumnTypeDialogBusy(state, isBusy) {
  state.isBusy = isBusy;
  state.modal.busy = isBusy;
  state.saveButton.disabled = isBusy;
  state.cancelButton.disabled = isBusy;
  Array.from(
    state.optionsWrap.querySelectorAll('input[name="set-column-type-choice"]'),
  ).forEach(function (input) {
    input.disabled = isBusy;
  });
  state.saveButton.textContent = isBusy ? "Saving..." : "Save";
}

function clearSetColumnTypeDialogError(state) {
  state.error.hidden = true;
  state.error.textContent = "";
}

function showSetColumnTypeDialogError(state, message) {
  state.error.hidden = false;
  state.error.textContent = message;
}

function ensureSetColumnTypeDialog() {
  if (setColumnTypeDialogState) {
    return setColumnTypeDialogState;
  }
  if (!window.HTMLDialogElement) {
    return null;
  }

  var modal = DatasetteModal.create();
  var dialog = modal.dialog;
  dialog.id = SET_COLUMN_TYPE_DIALOG_ID;
  dialog.className = "set-column-type-dialog";
  dialog.setAttribute("aria-labelledby", "set-column-type-title");
  dialog.innerHTML = `
    <div class="modal-header">
      <span class="modal-title" id="set-column-type-title">Set custom type</span>
      <span class="modal-meta"></span>
    </div>
    <p class="set-column-type-status"></p>
    <p class="set-column-type-error" hidden></p>
    <div class="modal-body set-column-type-options"></div>
    <div class="modal-footer">
      <span class="footer-info"></span>
      <button type="button" class="modal-btn modal-btn-ghost set-column-type-cancel">Cancel</button>
      <button type="button" class="modal-btn modal-btn-primary set-column-type-save">Save</button>
    </div>
  `;
  document.body.appendChild(modal);

  setColumnTypeDialogState = {
    modal: modal,
    dialog: dialog,
    meta: dialog.querySelector(".modal-meta"),
    status: dialog.querySelector(".set-column-type-status"),
    error: dialog.querySelector(".set-column-type-error"),
    optionsWrap: dialog.querySelector(".set-column-type-options"),
    footerInfo: dialog.querySelector(".footer-info"),
    cancelButton: dialog.querySelector(".set-column-type-cancel"),
    saveButton: dialog.querySelector(".set-column-type-save"),
    currentColumn: null,
    currentConfig: null,
    isBusy: false,
  };

  setColumnTypeDialogState.cancelButton.addEventListener("click", function () {
    modal.requestClose("cancel");
  });

  dialog.addEventListener("close", function () {
    clearSetColumnTypeDialogError(setColumnTypeDialogState);
    setSetColumnTypeDialogBusy(setColumnTypeDialogState, false);
  });

  setColumnTypeDialogState.saveButton.addEventListener(
    "click",
    async function () {
      var state = setColumnTypeDialogState;
      var selected = state.dialog.querySelector(
        'input[name="set-column-type-choice"]:checked',
      );
      var selectedType = selected ? selected.value : "";
      var currentType = state.currentConfig.current
        ? state.currentConfig.current.type
        : "";

      if (selectedType === currentType) {
        state.modal.close();
        return;
      }

      clearSetColumnTypeDialogError(state);
      setSetColumnTypeDialogBusy(state, true);

      var payload = {
        column: state.currentColumn,
        column_type: selectedType ? { type: selectedType } : null,
      };

      try {
        var response = await fetch(getSetColumnTypeData().path, {
          method: "POST",
          headers: {
            "Content-Type": "application/json",
            Accept: "application/json",
          },
          body: JSON.stringify(payload),
        });
        var data = await response.json();
        if (!response.ok || data.ok === false) {
          var message = (data.errors || ["Request failed"]).join(" ");
          throw new Error(message);
        }
        location.reload();
      } catch (error) {
        setSetColumnTypeDialogBusy(state, false);
        showSetColumnTypeDialogError(state, error.message || "Request failed");
      }
    },
  );

  return setColumnTypeDialogState;
}

function openSetColumnTypeDialog(th) {
  var column = th.dataset.column;
  var columnConfig = getSetColumnTypeConfig(column);
  if (!columnConfig) {
    return;
  }

  var state = ensureSetColumnTypeDialog();
  if (!state) {
    return;
  }

  clearSetColumnTypeDialogError(state);
  setSetColumnTypeDialogBusy(state, false);
  state.currentColumn = column;
  state.currentConfig = columnConfig;
  state.status.textContent = `Column: ${column}`;
  state.meta.textContent = getColumnTypeText(th) || "Type unavailable";
  state.footerInfo.textContent = columnConfig.current
    ? `Current custom type: ${columnConfig.current.type}`
    : "No custom type set.";
  state.optionsWrap.innerHTML = "";

  var currentType = columnConfig.current ? columnConfig.current.type : "";
  state.optionsWrap.appendChild(
    createSetColumnTypeOption(
      "",
      "No custom type",
      "Use standard Datasette rendering without a custom type.",
      currentType === "",
    ),
  );

  columnConfig.options.forEach(function (option) {
    state.optionsWrap.appendChild(
      createSetColumnTypeOption(
        option.name,
        option.name,
        option.description,
        option.name === currentType,
      ),
    );
  });

  if (!columnConfig.options.length) {
    var emptyState = document.createElement("p");
    emptyState.className = "set-column-type-empty";
    emptyState.textContent =
      "No registered custom types are compatible with this SQLite type.";
    state.optionsWrap.appendChild(emptyState);
  }

  state.modal.show();
  var selectedOption = state.dialog.querySelector(
    'input[name="set-column-type-choice"]:checked',
  );
  if (selectedOption) {
    selectedOption.focus();
  } else {
    state.saveButton.focus();
  }
}

function canShowColumnStatistics(th) {
  return !!(
    window.DatasetteColumnStats &&
    window.DatasetteColumnStats.isAvailable() &&
    th.dataset.column &&
    th.dataset.isLinkColumn !== "1"
  );
}

function openColumnStatistics(th, returnFocusTo) {
  if (!returnFocusTo) {
    var active = document.activeElement;
    returnFocusTo =
      active && active !== document.body && active.isConnected
        ? active
        : document.querySelector(".column-actions-mobile") ||
          th.querySelector(".column-menu-trigger");
  }
  window.DatasetteColumnStats.open({
    column: th.dataset.column,
    columnType: th.dataset.columnType || null,
    returnFocusTo: returnFocusTo,
  });
}

function canChooseColumns() {
  return !!(
    document.querySelector("column-chooser") && window._columnChooserData
  );
}

function shouldShowShowAllColumns() {
  var params = getParams();
  return params.getAll("_nocol").length || params.getAll("_col").length;
}

function hasMultipleVisibleColumns(manager) {
  return (
    Array.from(
      document.querySelectorAll(manager.selectors.tableHeaders),
    ).filter((th) => th.dataset.column && th.dataset.isLinkColumn !== "1")
      .length > 1
  );
}

function buildColumnActionItems(manager, th, options) {
  options = options || {};
  var params = getParams();
  var column = th.dataset.column;
  var columnActions = [];
  var isSortable = !!th.querySelector("a");
  var isLinkColumn = th.dataset.isLinkColumn === "1";
  var isSinglePk =
    th.dataset.isPk === "1" &&
    document.querySelectorAll('th[data-is-pk="1"]').length === 1;
  var hasBlankValues = getColumnCells(th).some(
    (el) => el.innerText.trim() === "",
  );

  if (isSortable && params.get("_sort") !== column) {
    columnActions.push({
      label: "Sort ascending",
      href: sortAscUrl(column),
    });
  }

  if (isSortable && params.get("_sort_desc") !== column) {
    columnActions.push({
      label: "Sort descending",
      href: sortDescUrl(column),
    });
  }

  if (
    DATASETTE_ALLOW_FACET &&
    !isLinkColumn &&
    !getDisplayedFacets().includes(column) &&
    !isSinglePk
  ) {
    columnActions.push({
      label: "Facet by this",
      href: facetUrl(column),
    });
  }

  if (canShowColumnStatistics(th)) {
    columnActions.push({
      label: "Column statistics",
      href: "#",
      onClick:
        options.onColumnStatistics ||
        function (ev) {
          ev.preventDefault();
          window.setTimeout(function () {
            openColumnStatistics(th);
          }, 0);
        },
    });
  }

  if (canSetColumnType() && getSetColumnTypeConfig(column)) {
    columnActions.push({
      label: setColumnTypeActionLabel(column),
      href: "#",
      onClick:
        options.onSetColumnType ||
        function (ev) {
          ev.preventDefault();
          window.setTimeout(function () {
            openSetColumnTypeDialog(th);
          }, 0);
        },
    });
  }

  if (th.dataset.isPk !== "1" && hasMultipleVisibleColumns(manager)) {
    columnActions.push({
      label: "Hide this column",
      menuGroupStart: true,
      href: hideColumnUrl(column),
      // The same as unticking it in the "Choose columns" dialog, so that
      // the choice is remembered
      onClick: function (ev) {
        if (!window._columnChooserData) return;
        ev.preventDefault();
        // Not back to the heading, which is about to go
        if (window.DatasetteMenu) window.DatasetteMenu.close();
        var where = th.getBoundingClientRect();
        showColumns(
          shownColumnValues().filter(function (value) {
            return value !== column;
          }),
          {
            from: {
              left: where.left,
              top: where.top,
              width: where.width,
              height: where.height,
            },
          },
        );
      },
    });
  }

  if (options.includeShowAllColumns && shouldShowShowAllColumns()) {
    columnActions.push({
      label: "Show all columns",
      href: showAllColumnsUrl(),
      // Forget the remembered columns too, or they would come straight back
      onClick: function () {
        saveColumnLayout(null);
      },
    });
  }

  if (params.get(`${column}__notblank`) !== "1" && hasBlankValues) {
    columnActions.push({
      label: "Show not-blank rows",
      href: notBlankUrl(column),
    });
  }

  return columnActions.concat(manager.makeColumnActions(getColumnMeta(th)));
}

function buildColumnActionState(manager, th, options) {
  return {
    column: th.dataset.column,
    columnDescription: th.dataset.columnDescription || null,
    columnMeta: getColumnMeta(th),
    columnTypeText: getColumnTypeText(th),
    columnTypeLabel: getColumnTypeLabel(th),
    actionItems: buildColumnActionItems(manager, th, options),
  };
}

function initializeColumnActions(manager) {
  manager.columnActions = {
    buildColumnActionState: function (th, options) {
      return buildColumnActionState(manager, th, options);
    },
    buildColumnActionItems: function (th, options) {
      return buildColumnActionItems(manager, th, options);
    },
    canChooseColumns: canChooseColumns,
    facetUrl: facetUrl,
    getColumnMeta: getColumnMeta,
    getColumnTypeLabel: getColumnTypeLabel,
    getColumnTypeText: getColumnTypeText,
    hideColumnUrl: hideColumnUrl,
    notBlankUrl: notBlankUrl,
    shouldShowShowAllColumns: shouldShowShowAllColumns,
    showAllColumnsUrl: showAllColumnsUrl,
    sortAscUrl: sortAscUrl,
    sortDescUrl: sortDescUrl,
  };
}

function renderActionLink(itemConfig) {
  var newLink = document.createElement("a");
  newLink.textContent = itemConfig.label;
  newLink.href = itemConfig.href || "#";
  // Built from the address bar when the menu opens, so already right
  newLink.dataset.keepColumns = "1";
  if (itemConfig.onClick) {
    newLink.addEventListener("click", itemConfig.onClick);
  }
  return newLink;
}

/** Main initialization function for Datasette Table interactions */
const initDatasetteTable = function (manager) {
  // Feature detection
  if (!window.URLSearchParams) {
    return;
  }
  function closeMenu() {
    window.DatasetteMenu.close({ restoreFocus: true });
  }

  const tableWrapper = document.querySelector(manager.selectors.tableWrapper);
  if (tableWrapper) {
    tableWrapper.addEventListener("scroll", () => window.DatasetteMenu.close());
  }

  function onTableHeaderClick(ev) {
    ev.preventDefault();
    ev.stopPropagation();
    const trigger = ev.currentTarget;
    if (ev.type === "click" && window.DatasetteMenu.isOpenFor(trigger)) {
      closeMenu();
      return;
    }
    window.DatasetteMenu.close();
    const th = trigger.closest("th");
    menu.innerHTML = DROPDOWN_HTML;
    menu.setAttribute("role", "menu");
    const heading = menu.querySelector(".datasette-menu-title");
    heading.textContent = th.dataset.column;
    menu.setAttribute("aria-label", "Actions for column " + th.dataset.column);
    var actionState = manager.columnActions.buildColumnActionState(th, {
      includeShowAllColumns: true,
      onSetColumnType: function (ev) {
        ev.preventDefault();
        closeMenu();
        window.setTimeout(function () {
          openSetColumnTypeDialog(th);
        }, 0);
      },
      onColumnStatistics: function (ev) {
        ev.preventDefault();
        closeMenu();
        window.setTimeout(function () {
          openColumnStatistics(th, trigger);
        }, 0);
      },
    });
    var menuList = menu.querySelector("ul.dropdown-actions");
    menuList.innerHTML = "";
    actionState.actionItems.forEach((itemConfig) => {
      var menuItem = document.createElement("li");
      menuItem.setAttribute("role", "none");
      if (itemConfig.menuGroupStart) menuItem.classList.add("menu-separator");
      const link = renderActionLink(itemConfig);
      link.setAttribute("role", "menuitem");
      menuItem.appendChild(link);
      menuList.appendChild(menuItem);
    });

    var columnTypeSpan = menu.querySelector(".dropdown-column-type");
    if (actionState.columnTypeLabel) {
      columnTypeSpan.textContent = actionState.columnTypeLabel;
      columnTypeSpan.title = actionState.columnTypeText;
    } else {
      columnTypeSpan.remove();
    }

    var columnDescriptionP = menu.querySelector(".dropdown-column-description");
    if (actionState.columnDescription) {
      columnDescriptionP.innerText = actionState.columnDescription;
      columnDescriptionP.style.display = "block";
    } else {
      columnDescriptionP.style.display = "none";
    }
    window.DatasetteMenu.open({
      trigger,
      panel: menu,
      focusLast: ev.key === "ArrowUp",
      focusMenu: ev.type === "keydown" || ev.detail === 0,
    });
  }

  const menu = document.createElement("div");
  menu.id = "column-actions-menu";
  menu.className = "column-actions-menu datasette-menu";
  menu.hidden = true;
  document.body.appendChild(menu);

  const ths = Array.from(
    document.querySelectorAll(manager.selectors.tableHeaders),
  );
  ths.forEach((th) => {
    // Relationship headings are not columns of the table
    if (th.classList.contains("relationship-col") || !th.querySelector("a"))
      return;
    const trigger = document.createElement("button");
    trigger.type = "button";
    trigger.className = "column-menu-trigger";
    trigger.setAttribute(
      "aria-label",
      "Actions for column " + th.dataset.column,
    );
    trigger.setAttribute("aria-haspopup", "menu");
    trigger.setAttribute("aria-expanded", "false");
    trigger.setAttribute("aria-controls", menu.id);
    trigger.innerHTML = DROPDOWN_ICON_SVG;
    const icon = trigger.querySelector("svg");
    icon.setAttribute("aria-hidden", "true");
    trigger.addEventListener("click", onTableHeaderClick);
    trigger.addEventListener("keydown", (event) => {
      if (["ArrowDown", "ArrowUp"].includes(event.key))
        onTableHeaderClick(event);
    });
    th.appendChild(trigger);
  });
};

function filterRowSelector(manager) {
  return manager.selectors.filterRows || manager.selectors.filterRow;
}

function filterRowsWithControls(manager) {
  return Array.from(
    document.querySelectorAll(filterRowSelector(manager)),
  ).filter((el) => el.querySelector(".filter-op"));
}

function filterRowNumberFromName(name) {
  var match = name && name.match(/^_filter_column_(\d+)$/);
  return match ? parseInt(match[1], 10) : 0;
}

function nextFilterRowNumber(manager) {
  return (
    filterRowsWithControls(manager).reduce((max, row) => {
      var column = row.querySelector("select");
      return Math.max(max, filterRowNumberFromName(column && column.name));
    }, 0) + 1
  );
}

// The input submitted as the row's value: the hidden key input of a
// many-to-many row with autocomplete, otherwise the visible input
function filterValueInput(row) {
  return (
    row.querySelector("input.filter-value-key") ||
    row.querySelector("input.filter-value")
  );
}

function setFilterRowNumber(row, number) {
  row.querySelector("select").name = `_filter_column_${number}`;
  row.querySelector(".filter-op select").name = `_filter_op_${number}`;
  filterValueInput(row).name = `_filter_value_${number}`;
}

function resetFilterRow(row) {
  removeColumnValuesAutocomplete(row);
  downgradeM2MFilterValue(row, "");
  setFilterRowOperators(row, "column");
  row.dataset.m2mRelation = "";
  clearFilterRowError(row);
  row.querySelector("select").value = "";
  row.querySelector(".filter-op select").value = "exact";
  row.querySelector("input.filter-value").value = "";
  updateFilterValueInput(row);
}

// The value input suits the operator: the browser's date picker for
// "date", and nothing at all for an operator that takes no value, such as
// "is null" - those have the value they submit in their option, "isnull__1"
function updateFilterValueInput(row) {
  var op = row.querySelector(".filter-op select").value;
  var input = row.querySelector("input.filter-value");
  if (!input) {
    return;
  }
  row.classList.toggle("filter-row-no-value", op.indexOf("__") !== -1);
  var type = op === "date" ? "date" : "text";
  if (input.type !== type) {
    // Text that is not a date is cleared by the browser
    input.type = type;
  }
  if (type === "date") {
    input.removeAttribute("list");
  } else if (!input.closest("datasette-autocomplete")) {
    var column = row.querySelector("select").value;
    if (column && document.getElementById("datalist-" + column)) {
      input.setAttribute("list", "datalist-" + column);
    }
  }
}

function updateFilterRowButtons(manager) {
  var rows = filterRowsWithControls(manager);
  rows.forEach((row, index) => {
    var removeButton = row.querySelector(".filter-row-remove");
    var addButton = row.querySelector(".filter-row-add");
    var column = row.querySelector("select");
    if (removeButton) {
      // Every row can be removed, apart from a lone blank row
      removeButton.hidden = rows.length === 1 && !column.value;
    }
    if (addButton) {
      addButton.hidden = index !== rows.length - 1 || !column.value;
    }
    var visibleButtonCount = [removeButton, addButton].filter(
      function (button) {
        return button && !button.hidden;
      },
    ).length;
    row.classList.toggle(
      "filter-controls-row-has-buttons",
      visibleButtonCount > 0,
    );
    row.classList.toggle(
      "filter-controls-row-one-button",
      visibleButtonCount === 1,
    );
    row.classList.toggle(
      "filter-controls-row-two-buttons",
      visibleButtonCount === 2,
    );
  });
}

function cloneFilterRow(row) {
  var clone = row.cloneNode(true);
  // Turns a many-to-many row back into a plain column row first
  resetFilterRow(clone);
  clone.querySelector("select").name = "_filter_column";
  clone.querySelector(".filter-op select").name = "_filter_op";
  clone.querySelector("input.filter-value").name = "_filter_value";
  clone
    .querySelectorAll(".filter-row-icon")
    .forEach((button) => button.remove());
  return clone;
}

var FILTER_REMOVE_ICON_SVG = `<svg class="filter-row-remove-icon" aria-hidden="true" xmlns="http://www.w3.org/2000/svg" width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.1" stroke-linecap="round" stroke-linejoin="round">
  <path d="M3 6h18"></path>
  <path d="M8 6V4a2 2 0 0 1 2-2h4a2 2 0 0 1 2 2v2"></path>
  <path d="M19 6l-1 14a2 2 0 0 1-2 2H8a2 2 0 0 1-2-2L5 6"></path>
  <path d="M10 11v6"></path>
  <path d="M14 11v6"></path>
</svg>`;

var FILTER_ADD_ICON_SVG = `<svg class="filter-row-add-icon" aria-hidden="true" xmlns="http://www.w3.org/2000/svg" width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="3" stroke-linecap="round" stroke-linejoin="round">
  <path d="M5 12h14"></path>
  <path d="M12 5v14"></path>
</svg>`;

function addFilterRowButtons(row, manager) {
  var removeButton = document.createElement("button");
  removeButton.type = "button";
  removeButton.className = "filter-row-icon filter-row-remove";
  removeButton.setAttribute("aria-label", "Remove this filter");
  removeButton.title = "Remove this filter";
  removeButton.tabIndex = 0;
  removeButton.innerHTML = FILTER_REMOVE_ICON_SVG;
  removeButton.addEventListener("click", (ev) => {
    var row = ev.currentTarget.closest(filterRowSelector(manager));
    var rows = filterRowsWithControls(manager);
    var rowIndex = rows.indexOf(row);
    var focusRow = rows[rowIndex + 1] || rows[rowIndex - 1] || null;
    if (rows.length === 1) {
      // The form always keeps one row: blank it instead of removing it
      resetFilterRow(row);
      focusRow = row;
    } else {
      row.remove();
    }
    updateFilterRowButtons(manager);
    if (focusRow) {
      var focusTarget =
        focusRow.querySelector(".filter-row-add:not([hidden])") ||
        focusRow.querySelector("select");
      if (focusTarget) {
        focusTarget.focus();
      }
    }
  });
  row.appendChild(removeButton);

  var addButton = document.createElement("button");
  addButton.type = "button";
  addButton.className = "filter-row-icon filter-row-add";
  addButton.setAttribute("aria-label", "Add another filter");
  addButton.title = "Add another filter";
  addButton.tabIndex = 0;
  addButton.innerHTML = FILTER_ADD_ICON_SVG;
  addButton.addEventListener("click", (ev) => {
    var row = ev.currentTarget.closest(filterRowSelector(manager));
    if (row.querySelector("select").name === "_filter_column") {
      setFilterRowNumber(row, nextFilterRowNumber(manager));
    }
    var clone = cloneFilterRow(row);
    addFilterRowButtons(clone, manager);
    row.parentNode.insertBefore(clone, row.nextSibling);
    updateFilterRowButtons(manager);
    clone.querySelector("select").focus();
  });
  row.appendChild(addButton);

  row.querySelector("select").addEventListener("change", () => {
    updateFilterRowButtons(manager);
  });
}

/* Add buttons to the filter rows */
function addButtonsToFilterRows(manager) {
  var rows = filterRowsWithControls(manager);
  rows.forEach((row) => {
    addFilterRowButtons(row, manager);
  });
  updateFilterRowButtons(manager);
}

/* Set up datalist autocomplete for filter values */
function initAutocompleteForFilterValues(manager) {
  function createDataLists() {
    var facetResults = document.querySelectorAll(
      manager.selectors.facetResults,
    );
    Array.from(facetResults).forEach(function (facetResult) {
      // Use link text from all links in the facet result
      var links = Array.from(
        facetResult.querySelectorAll(
          "li:not(.facet-truncated) a[data-facet-value]",
        ),
      );
      // Create a datalist element
      var datalist = document.createElement("datalist");
      datalist.id = "datalist-" + facetResult.dataset.column;
      // Create an option element for each link text
      links.forEach(function (link) {
        var option = document.createElement("option");
        option.label = link.innerText;
        option.value = link.dataset.facetValue;
        datalist.appendChild(option);
      });
      // Add the datalist to the facet result
      facetResult.appendChild(datalist);
    });
  }
  createDataLists();
  // When any filter column select changes, update the datalist
  document.body.addEventListener("change", function (event) {
    if (event.target.name && event.target.name.startsWith("_filter_column")) {
      var valueInput = event.target
        .closest(filterRowSelector(manager))
        .querySelector(".filter-value");
      if (
        event.target.value.startsWith(M2M_FILTER_PREFIX) ||
        valueInput.closest("datasette-autocomplete")
      ) {
        // Related tables search the other table instead, see below, and
        // initColumnValuesForFilters() suggests the column's values
        valueInput.removeAttribute("list");
      } else {
        valueInput.setAttribute("list", "datalist-" + event.target.value);
      }
    }
  });
}

/* Many-to-many filter rows.

   A column select value of "_m2m.NAME" filters by a related table, and the
   redirect in filters_should_redirect() turns it into ?_m2m.NAME=value.
   Choosing one switches the operator select to the many-to-many operators
   (from the <template class="filter-op-options"> elements in the form).
   For "has" and "does not have" the value becomes a search of the other
   table: the visible input inside <datasette-autocomplete> shows the label
   of the chosen row and has no name, and a hidden input.filter-value-key
   submits its key. Without JavaScript the visible input holds the key.

   Text typed without choosing a suggestion is looked up when the form is
   submitted: an exact match for a label (ignoring case) or a key is used,
   otherwise the form is not submitted and the row says nothing matched. */
var M2M_FILTER_PREFIX = "_m2m.";
// A column select value of "_ref.TABLE.COLUMN" filters by whether TABLE has
// rows that point at each row: the operators are "has any" and "has none"
// and the value input is hidden, as the operator says it all
var REF_FILTER_PREFIX = "_ref.";
var M2M_AUTOCOMPLETE_LOOKUPS = ["exact", "not"];

function filterOpTemplate(kind) {
  return document.querySelector(
    'form.filters template.filter-op-options[data-kind="' + kind + '"]',
  );
}

function filterRowColumnOption(row) {
  var select = row.querySelector("select");
  return select.options[select.selectedIndex] || null;
}

function isM2MFilterOption(option) {
  return !!option && option.value.indexOf(M2M_FILTER_PREFIX) === 0;
}

function isRefFilterOption(option) {
  return !!option && option.value.indexOf(REF_FILTER_PREFIX) === 0;
}

// Switch the operator select between column and many-to-many operators,
// keeping the selected one if it exists in both (=/has, !=/does not have,
// in/has any of, not in/has none of)
function setFilterRowOperators(row, kind) {
  if ((row.dataset.filterKind || "column") === kind) {
    return;
  }
  var template = filterOpTemplate(kind);
  if (!template) {
    return;
  }
  var opSelect = row.querySelector(".filter-op select");
  var previous = opSelect.value;
  opSelect.textContent = "";
  opSelect.appendChild(template.content.cloneNode(true));
  opSelect.value = previous;
  if (opSelect.selectedIndex < 0 || opSelect.value !== previous) {
    // = for a column, has for a related table, has any for a table that
    // links here
    opSelect.selectedIndex = 0;
  }
  row.dataset.filterKind = kind;
  row.classList.toggle("filter-row-m2m", kind === "m2m");
  row.classList.toggle("filter-row-ref", kind === "ref");
}

function clearFilterRowError(row) {
  var error = row.querySelector(".filter-value-error");
  if (error) {
    error.remove();
  }
  var input = row.querySelector("input.filter-value");
  if (input) {
    input.removeAttribute("aria-invalid");
  }
}

function showFilterRowError(row, message) {
  clearFilterRowError(row);
  var input = row.querySelector("input.filter-value");
  var error = document.createElement("p");
  error.className = "filter-value-error";
  error.id = (input.id || "filter-value") + "-error";
  error.setAttribute("role", "alert");
  error.textContent = message;
  row.appendChild(error);
  input.setAttribute("aria-invalid", "true");
}

// Wrap the row's value input in <datasette-autocomplete>, moving its name
// to a hidden input that holds the key
function upgradeM2MFilterValue(row, option, keyValue, label) {
  var input = row.querySelector("input.filter-value");
  var key = document.createElement("input");
  key.type = "hidden";
  key.className = "filter-value-key";
  key.name = input.name;
  key.value = keyValue;
  input.removeAttribute("name");
  input.removeAttribute("title");
  input.removeAttribute("list");
  input.value = label || keyValue;
  input.setAttribute(
    "aria-label",
    "Filter value: search " + option.dataset.m2mTable,
  );
  // The text that stands for the current key, see the submit handler
  key.dataset.text = input.value;

  var wrapper = document.createElement("datasette-autocomplete");
  wrapper.className = "filter-value-autocomplete";
  wrapper.setAttribute("src", option.dataset.m2mAutocomplete);
  var parent = input.parentNode;
  var next = input.nextSibling;
  // Put the input inside before the element is connected, so its
  // connectedCallback finds it
  wrapper.appendChild(input);
  parent.insertBefore(wrapper, next);
  parent.insertBefore(key, wrapper.nextSibling);
}

// Undo what <datasette-autocomplete> did to the input it wrapped
function stripAutocompleteAttributes(input) {
  [
    "role",
    "aria-autocomplete",
    "aria-expanded",
    "aria-controls",
    "aria-activedescendant",
    "aria-describedby",
    "autocomplete",
  ].forEach((attribute) => input.removeAttribute(attribute));
  if (input.id && input.id.indexOf("datasette-autocomplete-") === 0) {
    input.removeAttribute("id");
  }
}

// Back to a plain named input holding value
function downgradeM2MFilterValue(row, value) {
  var wrapper = row.querySelector(
    "datasette-autocomplete.filter-value-autocomplete",
  );
  var key = row.querySelector("input.filter-value-key");
  if (!wrapper || !key) {
    return;
  }
  var input = wrapper.querySelector("input.filter-value");
  stripAutocompleteAttributes(input);
  input.name = key.name;
  input.value = value;
  input.setAttribute("aria-label", "Filter value");
  wrapper.parentNode.insertBefore(input, wrapper);
  wrapper.remove();
  key.remove();
}

// The label to show for key, remembered on the input. It is only used for
// the key it was recorded for, so a row can never show one row's label
// while submitting another row's key.
function m2mFilterLabel(input, key) {
  if (input.dataset.m2mLabelFor !== String(key)) {
    return "";
  }
  return input.dataset.m2mLabel || "";
}

function setM2MFilterLabel(input, key, label) {
  if (label && label !== String(key)) {
    input.dataset.m2mLabel = label;
    input.dataset.m2mLabelFor = String(key);
  } else {
    delete input.dataset.m2mLabel;
    delete input.dataset.m2mLabelFor;
  }
}

// Bring the operator and value controls in line with the column select.
// columnChanged is true when the user picked a different column or
// relationship, which clears the value if it moved to, from or between
// related tables: a key from one table means nothing in another.
function updateFilterRowForColumn(row, columnChanged) {
  var option = filterRowColumnOption(row);
  var isM2M = isM2MFilterOption(option);
  var isRef = isRefFilterOption(option);
  var relation = isM2M || isRef ? option.value : "";
  var previousRelation = row.dataset.m2mRelation || "";
  var valueInput = row.querySelector("input.filter-value");
  setFilterRowOperators(row, isM2M ? "m2m" : isRef ? "ref" : "column");
  var keyValue = filterValueInput(row).value;
  var label = m2mFilterLabel(valueInput, keyValue);
  if (columnChanged && relation !== previousRelation) {
    clearFilterRowError(row);
    if (relation || previousRelation) {
      keyValue = "";
      label = "";
      setM2MFilterLabel(valueInput, "", "");
    }
  }
  row.dataset.m2mRelation = relation;

  var op = row.querySelector(".filter-op select").value;
  var useAutocomplete =
    isM2M &&
    !!option.dataset.m2mAutocomplete &&
    !!window.customElements &&
    M2M_AUTOCOMPLETE_LOOKUPS.indexOf(op) !== -1;
  var wrapper = row.querySelector(
    "datasette-autocomplete.filter-value-autocomplete",
  );
  if (useAutocomplete && wrapper && relation === previousRelation) {
    return;
  }
  if (wrapper) {
    // The key, which is also what the in/not in operators expect
    downgradeM2MFilterValue(row, keyValue);
    label = "";
  } else {
    filterValueInput(row).value = keyValue;
  }
  if (useAutocomplete) {
    upgradeM2MFilterValue(row, option, keyValue, label);
  }
}

function m2mAutocompleteKey(result) {
  var pks = (result && result.pks) || {};
  var keys = Object.keys(pks);
  return keys.length === 1 ? String(pks[keys[0]]) : null;
}

// Look up typed text that was not chosen from the suggestions
async function findM2MFilterMatch(src, text) {
  var url = new URL(src, location.href);
  url.searchParams.set("q", text);
  var response = await fetch(url.toString(), {
    headers: { Accept: "application/json" },
  });
  if (!response.ok) {
    throw new Error("HTTP " + response.status);
  }
  var data = await response.json();
  var results = (data && data.rows) || [];
  var wanted = text.trim().toLowerCase();
  var match =
    results.find(
      (result) =>
        result.label !== null &&
        result.label !== undefined &&
        String(result.label).trim().toLowerCase() === wanted,
    ) || results.find((result) => m2mAutocompleteKey(result) === text.trim());
  if (!match || m2mAutocompleteKey(match) === null) {
    return null;
  }
  var key = m2mAutocompleteKey(match);
  return {
    value: key,
    label:
      match.label !== null && match.label !== undefined && match.label !== ""
        ? String(match.label)
        : key,
  };
}

function initM2MFilterRows(manager) {
  var form = document.querySelector("form.filters");
  if (!form || !filterOpTemplate("m2m")) {
    return;
  }
  filterRowsWithControls(manager).forEach((row) => {
    row.dataset.filterKind = row.classList.contains("filter-row-m2m")
      ? "m2m"
      : row.classList.contains("filter-row-ref")
        ? "ref"
        : "column";
    var option = filterRowColumnOption(row);
    row.dataset.m2mRelation =
      isM2MFilterOption(option) || isRefFilterOption(option)
        ? option.value
        : "";
    updateFilterRowForColumn(row, false);
  });

  form.addEventListener("change", (ev) => {
    var name = ev.target.name || "";
    var row = ev.target.closest(filterRowSelector(manager));
    if (!row) {
      return;
    }
    if (name.indexOf("_filter_column") === 0) {
      updateFilterRowForColumn(row, true);
    } else if (name.indexOf("_filter_op") === 0) {
      updateFilterRowForColumn(row, false);
    }
  });

  form.addEventListener("datasette-autocomplete-select", (ev) => {
    var wrapper = ev.target.closest(
      "datasette-autocomplete.filter-value-autocomplete",
    );
    if (!wrapper) {
      return;
    }
    var row = wrapper.closest(filterRowSelector(manager));
    var key = row.querySelector("input.filter-value-key");
    var input = wrapper.querySelector("input.filter-value");
    var result = ev.detail.row || {};
    key.value = ev.detail.value;
    input.value =
      result.label !== null && result.label !== undefined && result.label !== ""
        ? String(result.label)
        : ev.detail.value;
    key.dataset.text = input.value;
    setM2MFilterLabel(input, key.value, input.value);
    clearFilterRowError(row);
  });

  form.addEventListener("input", (ev) => {
    if (ev.target.closest("datasette-autocomplete.filter-value-autocomplete")) {
      clearFilterRowError(ev.target.closest(filterRowSelector(manager)));
    }
  });
}

// Rows with a hidden input.filter-value-key show a label and submit a key:
// many-to-many rows and foreign key rows. Text typed without choosing a
// suggestion is looked up here before the form is submitted.
function initFilterValueKeySubmit(manager) {
  var form = document.querySelector("form.filters");
  if (!form) {
    return;
  }
  form.addEventListener("submit", async (ev) => {
    var pending = Array.from(
      form.querySelectorAll("input.filter-value-key"),
    ).filter((key) => {
      var row = key.closest(filterRowSelector(manager));
      var input = row && row.querySelector("input.filter-value");
      return input && input.value.trim() !== (key.dataset.text || "").trim();
    });
    if (!pending.length) {
      return;
    }
    ev.preventDefault();
    var firstProblem = null;
    for (var key of pending) {
      var row = key.closest(filterRowSelector(manager));
      var input = row.querySelector("input.filter-value");
      var wrapper = input.closest("datasette-autocomplete");
      var option = filterRowColumnOption(row);
      var table = (option && option.dataset.m2mTable) || "row";
      var text = input.value.trim();
      if (!text) {
        key.value = "";
        key.dataset.text = "";
        continue;
      }
      var match = null;
      var message = null;
      try {
        match = await findM2MFilterMatch(wrapper.getAttribute("src"), text);
      } catch (_error) {
        message = "Could not search " + table + ", try again.";
      }
      if (match) {
        key.value = match.value;
        input.value = match.label;
        key.dataset.text = match.label;
        setM2MFilterLabel(input, key.value, match.label);
        clearFilterRowError(row);
      } else {
        showFilterRowError(
          row,
          message ||
            "No " +
              table +
              " matches “" +
              text +
              "”. Choose one of the suggestions.",
        );
        firstProblem = firstProblem || input;
      }
    }
    if (firstProblem) {
      firstProblem.focus();
    } else {
      form.submit();
    }
  });
}

/** The ?_col= value of a table heading, or null for a primary key or the
    Link column, which cannot be moved or hidden */
function columnValueForHeader(th) {
  if (th.dataset.isPk === "1") return null;
  return th.dataset.colValue || null;
}

/** The columns the table shows, in order, as ?_col= values: its own columns
    and its relationship columns, without primary keys */
function shownColumnValues() {
  var shown = [];
  document
    .querySelectorAll("table.rows-and-columns thead th")
    .forEach(function (th) {
      var value = columnValueForHeader(th);
      if (value !== null) shown.push(value);
    });
  return shown;
}

/* The columns chosen for a table are remembered in this browser, so that a
   link to the table that says nothing about columns, such as the one in a
   row page's breadcrumbs, shows them again: see the script at the top of
   table.html. Only choices made on this page are saved, never the columns
   of a link that was followed. */
function columnLayoutKey() {
  return "datasette:columns:" + location.pathname;
}

function savedColumnLayout() {
  try {
    var saved = JSON.parse(localStorage.getItem(columnLayoutKey()));
    return Array.isArray(saved) ? saved : null;
  } catch (err) {
    return null;
  }
}

/* Every column that could be chosen when the columns were saved, so that a
   column added to the table later can be told from one that was hidden */
function columnsKnownKey() {
  return "datasette:columns-known:" + location.pathname;
}

function saveColumnLayout(cols) {
  try {
    if (cols) {
      var data = window._columnChooserData || {};
      var known = (data.allColumns || []).concat(
        ((data.relationships || {}).choices || []).map(function (choice) {
          return choice.value;
        }),
      );
      localStorage.setItem(columnLayoutKey(), JSON.stringify(cols));
      localStorage.setItem(columnsKnownKey(), JSON.stringify(known));
    } else {
      localStorage.removeItem(columnLayoutKey());
      localStorage.removeItem(columnsKnownKey());
    }
  } catch (err) {
    // Storage is unavailable or full: the columns are still in the URL
  }
}

/** Forget the saved columns and go to this page with its default ones */
function resetColumnLayout() {
  saveColumnLayout(null);
  location.href = showAllColumnsUrl();
}

/** The query string that shows exactly cols, in order: ?_col= values for
    the table's own columns and its relationship columns. ?_col= is the
    complete list of columns to show, so there is none for the default
    columns in their default order, and a single empty one for no columns.
    Without ?_next= unless keepPage is true. Returns {query, isDefault} */
function columnOrderQuery(cols, keepPage) {
  var data = window._columnChooserData;
  var relationships = data.relationships || { choices: [], default: [] };
  var defaultOrder = data.allColumns
    .filter(function (col) {
      return data.primaryKeys.indexOf(col) === -1;
    })
    .concat(relationships.default);
  var params = new URLSearchParams(location.search);
  ["_col", "_nocol"].concat(keepPage ? [] : ["_next"]).forEach(function (key) {
    params.delete(key);
  });
  var isDefault =
    cols.length === defaultOrder.length &&
    cols.every(function (col, i) {
      return col === defaultOrder[i];
    });
  if (!isDefault) {
    (cols.length ? cols : [""]).forEach(function (col) {
      params.append("_col", col);
    });
  }
  var qs = params.toString();
  return { query: qs ? "?" + qs : "", isDefault: isDefault };
}

/** Go to this page showing exactly cols, in order, and remember them */
function applyColumnOrder(cols) {
  if (!window._columnChooserData) return;
  var result = columnOrderQuery(cols);
  saveColumnLayout(result.isDefault ? null : cols);
  location.href = result.query || location.pathname;
}

/* Changing columns without loading the page again

   When the new columns are all already on the page, in any order, their
   cells are moved or removed where they are and the address bar gets the
   URL for them. The links and forms on the page were written by the server
   with the columns it showed, so the same-table ones are given the new
   columns as well: those whose ?_col= and ?_nocol= are a set of columns this
   page has shown, which leaves the ones that ask for something else alone,
   such as "Show all columns". */
var shownColumnParamSets = null;
var columnsChangedInPlace = false;

function columnParamsKey(params) {
  return JSON.stringify([params.getAll("_col"), params.getAll("_nocol")]);
}

function rememberShownColumnParams() {
  if (!shownColumnParamSets) shownColumnParamSets = new Set();
  shownColumnParamSets.add(
    columnParamsKey(new URLSearchParams(location.search)),
  );
}

function isThisTablePath(pathname) {
  return (
    pathname === location.pathname ||
    pathname.indexOf(location.pathname + ".") === 0
  );
}

/** Give a URL for this table the columns in the address bar, if it was
    written for columns this page has shown. Returns the new URL or null */
function withCurrentColumns(href) {
  if (!shownColumnParamSets) return null;
  var url;
  try {
    url = new URL(href, location.href);
  } catch (err) {
    return null;
  }
  if (url.origin !== location.origin || !isThisTablePath(url.pathname)) {
    return null;
  }
  if (!shownColumnParamSets.has(columnParamsKey(url.searchParams))) {
    return null;
  }
  var current = new URLSearchParams(location.search);
  if (columnParamsKey(url.searchParams) === columnParamsKey(current)) {
    return null;
  }
  url.searchParams.delete("_col");
  url.searchParams.delete("_nocol");
  current.getAll("_col").forEach(function (value) {
    url.searchParams.append("_col", value);
  });
  current.getAll("_nocol").forEach(function (value) {
    url.searchParams.append("_nocol", value);
  });
  return url.pathname + url.search + url.hash;
}

function updateLinkColumns(a) {
  // Links that ask for particular columns on purpose, such as "Show all
  // columns", even ones that match a set of columns this page has shown
  if (a.dataset.keepColumns) return;
  var href = withCurrentColumns(a.href);
  if (href) a.setAttribute("href", href);
}

function updateFormColumns(form) {
  var action = form.getAttribute("action") || location.pathname;
  var url;
  try {
    url = new URL(action, location.href);
  } catch (err) {
    return;
  }
  if (!isThisTablePath(url.pathname)) return;
  if ((form.getAttribute("method") || "get").toLowerCase() !== "get") return;
  var inputs = Array.from(
    form.querySelectorAll(
      'input[type="hidden"][name="_col"], input[type="hidden"][name="_nocol"]',
    ),
  );
  var fields = new URLSearchParams();
  inputs.forEach(function (input) {
    fields.append(input.name, input.value);
  });
  if (!shownColumnParamSets.has(columnParamsKey(fields))) return;
  var current = new URLSearchParams(location.search);
  if (columnParamsKey(fields) === columnParamsKey(current)) return;
  inputs.forEach(function (input) {
    input.remove();
  });
  ["_col", "_nocol"].forEach(function (name) {
    current.getAll(name).forEach(function (value) {
      var input = document.createElement("input");
      input.type = "hidden";
      input.name = name;
      input.value = value;
      form.appendChild(input);
    });
  });
}

function updatePageColumns() {
  document.querySelectorAll("a[href]").forEach(updateLinkColumns);
  document.querySelectorAll("form").forEach(updateFormColumns);
}

/** Show exactly cols, in order, without loading the page again, and
    remember them. Returns false, changing nothing, if any of them is not on
    the page: the server has to send its cells */
function showColumnsInPlace(cols) {
  var table = document.querySelector("table.rows-and-columns");
  if (!table || !table.tHead || !window._columnChooserData) return false;
  // Stacked cards are labelled by position, so they need the server
  if (stackedLayout.matches) return false;
  var ths = Array.from(table.tHead.rows[0].cells);
  var fixed = [];
  var byValue = {};
  ths.forEach(function (th, i) {
    var value = columnValueForHeader(th);
    if (value === null) fixed.push(i);
    else byValue[value] = i;
  });
  var missing = cols.some(function (col) {
    return !Object.prototype.hasOwnProperty.call(byValue, col);
  });
  if (missing) return false;
  var order = fixed.concat(
    cols.map(function (col) {
      return byValue[col];
    }),
  );
  Array.from(table.rows).forEach(function (row) {
    var cells = Array.from(row.children);
    if (cells.length !== ths.length) return;
    order.forEach(function (i) {
      row.appendChild(cells[i]);
    });
    cells.forEach(function (cell, i) {
      if (order.indexOf(i) === -1) cell.remove();
    });
  });
  rememberShownColumnParams();
  var result = columnOrderQuery(cols, true);
  saveColumnLayout(result.isDefault ? null : cols);
  history.replaceState(
    history.state,
    "",
    (result.query || location.pathname) + location.hash,
  );
  rememberShownColumnParams();
  columnsChangedInPlace = true;
  updatePageColumns();
  updateColumnsButton();
  table.dispatchEvent(
    new CustomEvent("datasette-columns-changed", {
      bubbles: true,
      detail: { columns: cols },
    }),
  );
  return true;
}

/** The "Columns" button above the table says how many columns are shown
    when they are not the default ones, and where that choice came from:
    "personalized", the columns remembered in this browser, or "from link", the
    columns of the link that was followed */
function updateColumnsButton() {
  var button = document.querySelector(".columns-button");
  if (!button) return;
  var params = new URLSearchParams(location.search);
  var custom = params.has("_col") || params.has("_nocol");
  var shown = shownColumnValues();
  var total = button.dataset.columnsTotal;
  var count = button.querySelector(".columns-button-count");
  var source = button.querySelector(".columns-button-source");
  count.textContent = shown.length + " of " + total;
  count.hidden = !custom;
  var saved = savedColumnLayout();
  var isSaved =
    custom &&
    saved &&
    saved.length === shown.length &&
    saved.every(function (value, i) {
      return value === shown[i];
    });
  source.textContent = isSaved ? "personalized" : "from link";
  source.hidden = !custom;
  button.classList.toggle("is-custom", custom);
  button.title = custom
    ? "Showing " +
      shown.length +
      " of " +
      total +
      " columns, " +
      (isSaved
        ? "as saved in this browser for this table"
        : "chosen by the link you followed") +
      ". Click to change them or reset to the default."
    : "Choose which columns to show, and in what order";
}

/** Show exactly cols, in order, in place if possible, otherwise by going to
    the URL for them */
function showColumns(cols, options) {
  options = options || {};
  var wasCustom = columnsAreCustom();
  if (showColumnsInPlace(cols)) {
    if (shouldAnnounce(wasCustom, columnsAreCustom())) {
      announceColumnsSaved(options.from);
    } else {
      pulseColumnsButton();
    }
  } else {
    // Shown on the page that loads next
    if (shouldAnnounce(wasCustom, !columnOrderQuery(cols).isDefault)) {
      try {
        sessionStorage.setItem(ANNOUNCE_KEY, "1");
      } catch (err) {
        // Nothing to show then
      }
    }
    applyColumnOrder(cols);
  }
}

function columnsAreCustom() {
  var params = new URLSearchParams(location.search);
  return params.has("_col") || params.has("_nocol");
}

/* The message is for a change of state, the columns becoming the saved
   ones or the default ones again, and only once on each page. Adjusting
   columns that are already saved just pulses the button */
var announcedOnThisPage = false;

function shouldAnnounce(wasCustom, isCustom) {
  if (announcedOnThisPage) return false;
  return isCustom !== wasCustom;
}

function pulseColumnsButton() {
  var button = document.querySelector(".columns-button");
  if (!button) return;
  button.classList.remove("is-just-saved");
  // Restart the pulse if it is already running
  void button.offsetWidth;
  button.classList.add("is-just-saved");
  setTimeout(function () {
    button.classList.remove("is-just-saved");
  }, 900);
}

/* A message that the columns were remembered, which then flies into the
   "Columns" button, where the same thing is shown for as long as they are.
   from is the element or rectangle it starts over, or the top of the table */
var ANNOUNCE_KEY = "datasette:columns-announce";

function announceColumnsSaved(from) {
  announcedOnThisPage = true;
  var button = document.querySelector(".columns-button");
  var params = new URLSearchParams(location.search);
  var isDefault = !params.has("_col") && !params.has("_nocol");
  var note = document.createElement("div");
  note.className = "columns-saved-note";
  note.setAttribute("role", "status");
  var title = document.createElement("strong");
  title.textContent = isDefault
    ? "Back to the default columns"
    : "Saved for this table";
  note.appendChild(title);
  if (!isDefault) {
    var detail = document.createElement("span");
    detail.textContent = "Only in this browser";
    note.appendChild(detail);
  }
  document.body.appendChild(note);

  var rect = null;
  if (from && from.getBoundingClientRect) rect = from.getBoundingClientRect();
  else if (from && typeof from.left === "number") rect = from;
  if (!rect || (!rect.width && !rect.height)) {
    var table = document.querySelector("table.rows-and-columns");
    rect = table
      ? table.getBoundingClientRect()
      : { left: 0, top: 80, width: innerWidth, height: 0 };
    rect = {
      left: rect.left,
      top: rect.top,
      width: Math.min(rect.width, innerWidth),
      height: 0,
    };
  }
  var noteRect = note.getBoundingClientRect();
  var left = rect.left + rect.width / 2 - noteRect.width / 2;
  left = Math.max(12, Math.min(left, innerWidth - noteRect.width - 12));
  var top = Math.max(12, rect.top - noteRect.height - 10);
  note.style.left = left + "px";
  note.style.top = top + "px";

  var reduced = window.matchMedia("(prefers-reduced-motion: reduce)").matches;
  requestAnimationFrame(function () {
    note.classList.add("is-shown");
  });
  setTimeout(function () {
    var target = button && button.getBoundingClientRect();
    var visible =
      target && target.bottom > 0 && target.top < innerHeight && target.width;
    if (visible && !reduced) {
      // Fly into the button, shrinking to its size
      var dx = target.left + target.width / 2 - (left + noteRect.width / 2);
      var dy = target.top + target.height / 2 - (top + noteRect.height / 2);
      var scale = Math.max(0.2, target.height / noteRect.height);
      note.classList.add("is-flying");
      note.style.transform =
        "translate(" + dx + "px," + dy + "px) scale(" + scale + ")";
    }
    note.classList.add("is-leaving");
    setTimeout(
      function () {
        note.remove();
        pulseColumnsButton();
      },
      visible && !reduced ? 420 : 250,
    );
  }, 1300);
}

function announceAfterLoad() {
  var pending = false;
  try {
    pending = sessionStorage.getItem(ANNOUNCE_KEY) === "1";
    sessionStorage.removeItem(ANNOUNCE_KEY);
  } catch (err) {
    return;
  }
  if (pending) announceColumnsSaved(null);
}

// Links and forms added to the page after a change, such as by a plugin,
// get the new columns when they are used
document.addEventListener(
  "pointerdown",
  function (ev) {
    if (!columnsChangedInPlace) return;
    var a = ev.target.closest && ev.target.closest("a[href]");
    if (a) updateLinkColumns(a);
  },
  true,
);
document.addEventListener(
  "click",
  function (ev) {
    if (!columnsChangedInPlace) return;
    var a = ev.target.closest && ev.target.closest("a[href]");
    if (a) updateLinkColumns(a);
  },
  true,
);
document.addEventListener(
  "submit",
  function (ev) {
    if (columnsChangedInPlace) updateFormColumns(ev.target);
  },
  true,
);
// The stacked layout of narrow screens labels each column by its position,
// in rules the server wrote for the columns it showed
var stackedLayout = window.matchMedia("(max-width: 576px)");
function onStackedLayoutChange() {
  if (columnsChangedInPlace && stackedLayout.matches) location.reload();
}
if (stackedLayout.addEventListener) {
  stackedLayout.addEventListener("change", onStackedLayoutChange);
} else if (stackedLayout.addListener) {
  stackedLayout.addListener(onStackedLayoutChange);
}
// Not every browser reports the change, so check on resize as well
window.addEventListener("resize", onStackedLayoutChange);

/** Open the column-chooser web component */
function openColumnChooser() {
  var chooser = document.querySelector("column-chooser");
  var data = window._columnChooserData;
  if (!chooser || !data) return;

  var nonPkColumns = data.allColumns.filter(function (col) {
    return data.primaryKeys.indexOf(col) === -1;
  });
  var relationships = data.relationships || { choices: [], default: [] };

  // One list, the table's own columns and its relationship columns mixed,
  // in the order the table shows them, then the hidden ones
  var shown = shownColumnValues();
  var items = shown.slice();
  nonPkColumns.forEach(function (col) {
    if (items.indexOf(col) === -1) items.push(col);
  });
  relationships.choices.forEach(function (choice) {
    if (items.indexOf(choice.value) === -1) items.push(choice.value);
  });

  chooser.open({
    columns: items,
    selected: shown,
    relationships: relationships.choices,
    onApply: showColumns,
    // Only when there is something to go back from
    onReset:
      shouldShowShowAllColumns() || savedColumnLayout()
        ? resetColumnLayout
        : null,
  });
}

var tableCount = null;

/* Count the rows matching this page's filters. The "count all" button and the
   export dialog (export-dialog.js) share this one request, and the count is
   shown in the page header whichever of them asked for it. Failed counts are
   forgotten so that they can be retried. */
function countTableRows(countUrl) {
  if (!tableCount) {
    tableCount = fetch(countUrl + location.search, {
      method: "POST",
      headers: {
        Accept: "application/json",
      },
    }).then(async function (response) {
      var data = await response.json();
      if (!response.ok || !data.ok) {
        throw new Error((data.errors || ["Count failed"]).join(" "));
      }
      return data.count;
    });
    tableCount.then(showTableCount, function () {
      tableCount = null;
    });
  }
  return tableCount;
}

function showTableCount(count) {
  var countEl = document.querySelector(".table-summary .table-count");
  if (countEl) {
    countEl.textContent =
      count.toLocaleString("en-US") + (count === 1 ? " row" : " rows");
  }
  var button = document.querySelector(".count-all");
  if (button) {
    button.remove();
  }
}

function initCountAll() {
  var button = document.querySelector(".count-all");
  if (!button) {
    return;
  }
  button.addEventListener("click", async function () {
    var error = document.querySelector(".count-error");
    button.disabled = true;
    button.textContent = "Counting…";
    error.textContent = "";
    try {
      // showTableCount() updates the header and removes this button
      await countTableRows(button.dataset.countUrl);
    } catch (ex) {
      error.textContent = ex.message || "Count failed";
      button.disabled = false;
      button.textContent = "count all";
    }
  });
}

/* On pages after the first (?_next=), ask how many rows come before this
   page so the position strip can say "Rows 51–100 of 1,761". This runs after
   page load so it never slows the page down; if it fails or times out the
   strip keeps its server-rendered "Continuing after ..." text. */
async function initPagePosition() {
  var strip = document.querySelector(".page-position");
  // No count-before URL on the first page: it already knows it starts at row 1
  if (!strip || !strip.dataset.countBeforeUrl) {
    return;
  }
  var pageRows = parseInt(strip.dataset.pageRows, 10);
  if (!pageRows) {
    return;
  }
  try {
    var response = await fetch(strip.dataset.countBeforeUrl, {
      method: "POST",
      headers: { Accept: "application/json" },
    });
    var data = await response.json();
    if (!response.ok || !data.ok) {
      return;
    }
    var fmt = function (n) {
      return n.toLocaleString("en-US");
    };
    var html =
      "Rows <strong>" +
      fmt(data.count + 1) +
      "–" +
      fmt(data.count + pageRows) +
      "</strong>";
    if (strip.dataset.total) {
      html +=
        " of <strong>" + fmt(parseInt(strip.dataset.total, 10)) + "</strong>";
    }
    strip.querySelector(".page-position-text").innerHTML = html;
  } catch (ex) {
    // Leave the fallback text in place
  }
}

/* Column value suggestions for filter rows.

   When a filter row's operator is =, !=, in or not in the value input is
   wrapped in <datasette-autocomplete>, which asks /-/column-values for the column's
   values. Focusing the empty input lists every value if the column only
   has a few; typing searches the values of any column. The input keeps its
   name, as the suggestion is the value itself.

   A foreign key column searches the rows of the table it references
   instead, using that table's /-/autocomplete as the row edit dialog does.
   Like a many-to-many row, the visible input shows "Label (key)" and has
   no name, and a hidden input.filter-value-key submits the key alone.

   "in" and "not in" take a comma-separated list, so their autocomplete is
   a multiple one that completes the last item in the list. A value that
   cannot be written in that list, as it has a comma in it, is not
   suggested. A foreign key column lists "Label (key)" suggestions but its
   input holds the keys themselves, as does a related table's "has any of"
   and "has none of". */
var COLUMN_VALUES_LOOKUPS = ["exact", "not", "in", "notin"];
var COLUMN_VALUES_LIST_LOOKUPS = ["in", "notin"];
var COLUMN_VALUES_SELECTOR =
  "datasette-autocomplete.filter-value-column-values";
var FOREIGN_KEY_VALUES_SELECTOR =
  COLUMN_VALUES_SELECTOR + ".filter-value-foreign-key";

function columnValuesSrc(row) {
  var data = window._datasetteTableData || {};
  var option = filterRowColumnOption(row);
  if (!data.tableUrl || !option || !option.value || isRefFilterOption(option)) {
    return null;
  }
  var op = row.querySelector(".filter-op select").value;
  if (isM2MFilterOption(option)) {
    // "has" and "does not have" are set up by initM2MFilterRows(); "has
    // any of" and "has none of" take a list of the related table's keys
    return COLUMN_VALUES_LIST_LOOKUPS.indexOf(op) !== -1
      ? option.dataset.m2mAutocomplete || null
      : null;
  }
  if (COLUMN_VALUES_LOOKUPS.indexOf(op) === -1) {
    return null;
  }
  var foreignKeySrc = (data.foreignKeys || {})[option.value];
  if (foreignKeySrc) {
    return foreignKeySrc;
  }
  return (
    data.tableUrl +
    "/-/column-values?column=" +
    encodeURIComponent(option.value)
  );
}

function filterRowTakesList(row) {
  return (
    COLUMN_VALUES_LIST_LOOKUPS.indexOf(
      row.querySelector(".filter-op select").value,
    ) !== -1
  );
}

// "a, b, " is submitted as "a,b": an empty item would match empty strings
function tidyFilterValueList(value) {
  if (value.trim().charAt(0) === "[") {
    return value;
  }
  return value
    .split(",")
    .map((item) => item.trim())
    .filter(Boolean)
    .join(",");
}

function columnValuesListRowsFromResponse(data) {
  return columnValuesRowsFromResponse(data).filter((row) => {
    var value = String(row.pks.value);
    return (
      value.indexOf(",") === -1 &&
      value.charAt(0) !== "[" &&
      value === value.trim()
    );
  });
}

function columnValuesRowsFromResponse(data) {
  return ((data && data.values) || []).map((item) => {
    var row = { pks: { value: item.value } };
    if (item.count !== null && item.count !== undefined) {
      row._note = Number(item.count).toLocaleString();
    }
    return row;
  });
}

// How many rows of this table point at each suggested row of the table a
// foreign key column references, shown after its label
function foreignKeyRowCounter(column) {
  var data = window._datasetteTableData || {};
  return async function (rows) {
    var keys = rows
      .filter((row) => !row._action)
      .map(m2mAutocompleteKey)
      .filter((key) => key !== null);
    if (!keys.length) {
      return rows;
    }
    var params = new URLSearchParams({ column: column });
    keys.forEach((key) => params.append("value", key));
    var response = await fetch(
      data.tableUrl + "/-/column-values?" + params.toString(),
      { headers: { Accept: "application/json" } },
    );
    var result = await response.json();
    var counts = {};
    ((result && result.values) || []).forEach((item) => {
      if (item.count !== null && item.count !== undefined) {
        counts[item.value] = item.count;
      }
    });
    rows.forEach((row) => {
      var key = m2mAutocompleteKey(row);
      if (!row._action && key !== null && key in counts) {
        row._note = Number(counts[key]).toLocaleString();
      }
    });
    return rows;
  };
}

// Show "Label (key)" for the key a foreign key row started with
async function showForeignKeyFilterLabel(src, key, input) {
  var value = key.value;
  try {
    var url = new URL(src, location.href);
    url.searchParams.set("q", value);
    var response = await fetch(url.toString(), {
      headers: { Accept: "application/json" },
    });
    var data = await response.json();
    var match = ((data && data.rows) || []).find(
      (result) => m2mAutocompleteKey(result) === value,
    );
    if (
      match &&
      match.label !== null &&
      match.label !== undefined &&
      String(match.label) !== "" &&
      String(match.label) !== value &&
      // Unless the row has been changed or removed in the meantime
      key.isConnected &&
      key.value === value &&
      input.value === value
    ) {
      input.value = match.label + " (" + value + ")";
      key.dataset.text = input.value;
    }
  } catch (_error) {
    // The key stays on show
  }
}

function addColumnValuesAutocomplete(row, src) {
  if (row.querySelector(COLUMN_VALUES_SELECTOR)) {
    return;
  }
  var input = row.querySelector("input.filter-value");
  if (!input || input.closest("datasette-autocomplete")) {
    return;
  }
  var takesList = filterRowTakesList(row);
  var searchesTable = src.indexOf("/-/column-values?") === -1;
  // A list of keys is edited as it is, without a hidden input
  var isForeignKey = searchesTable && !takesList;
  var hadFocus = document.activeElement === input;
  input.removeAttribute("list");
  var wrapper = document.createElement("datasette-autocomplete");
  wrapper.className = "filter-value-column-values";
  wrapper.setAttribute("src", src);
  wrapper.setAttribute("suggest-on-focus", "");
  if (takesList) {
    wrapper.setAttribute("multiple", "");
  }
  var key = null;
  if (isForeignKey) {
    wrapper.classList.add("filter-value-foreign-key");
    key = document.createElement("input");
    key.type = "hidden";
    key.className = "filter-value-key";
    key.name = input.name;
    key.value = input.value;
    // The text that stands for the current key, see the submit handler
    key.dataset.text = input.value;
    input.removeAttribute("name");
  }
  var option = filterRowColumnOption(row);
  if (searchesTable && !isM2MFilterOption(option)) {
    wrapper.prepareResults = foreignKeyRowCounter(option.value);
  }
  if (!searchesTable) {
    wrapper.rowsFromResponse = takesList
      ? columnValuesListRowsFromResponse
      : columnValuesRowsFromResponse;
  }
  var parent = input.parentNode;
  var next = input.nextSibling;
  // Inside before the element is connected, so connectedCallback finds it
  wrapper.appendChild(input);
  parent.insertBefore(wrapper, next);
  if (key) {
    parent.insertBefore(key, wrapper.nextSibling);
    if (key.value) {
      showForeignKeyFilterLabel(src, key, input);
    }
  }
  if (hadFocus) {
    input.focus();
  }
}

// Back to a plain named input, holding the key if it was a foreign key
function removeColumnValuesAutocomplete(row) {
  var wrapper = row.querySelector(COLUMN_VALUES_SELECTOR);
  if (!wrapper) {
    return;
  }
  var input = wrapper.querySelector("input.filter-value");
  var hadFocus = document.activeElement === input;
  wrapper.parentNode.insertBefore(input, wrapper);
  wrapper.remove();
  stripAutocompleteAttributes(input);
  var key = row.querySelector("input.filter-value-key");
  if (key) {
    input.name = key.name;
    // Text that was typed but never looked up is kept as it is
    if (input.value.trim() === (key.dataset.text || "").trim()) {
      input.value = key.value;
    }
    key.remove();
  }
  // Back to the values of the column's facet, if it is on the page
  var column = row.querySelector("select").value;
  if (column && document.getElementById("datalist-" + column)) {
    input.setAttribute("list", "datalist-" + column);
  }
  if (hadFocus) {
    input.focus();
  }
}

function initColumnValuesForFilters(manager) {
  var form = document.querySelector("form.filters");
  if (
    !form ||
    !window.customElements ||
    !customElements.get("datasette-autocomplete")
  ) {
    return;
  }
  function changed(ev) {
    var name = ev.target.name || "";
    var column = name.indexOf("_filter_column") === 0;
    if (!column && name.indexOf("_filter_op") !== 0) {
      return null;
    }
    var row = ev.target.closest(filterRowSelector(manager));
    return row ? { row: row, column: column } : null;
  }
  filterRowsWithControls(manager).forEach((row) => {
    updateFilterValueInput(row);
    var src = columnValuesSrc(row);
    if (src) {
      addColumnValuesAutocomplete(row, src);
    }
  });
  // Unwrapped before initM2MFilterRows() sees the change, so that a row
  // switching to a related table starts from a plain input...
  form.addEventListener(
    "change",
    (ev) => {
      var change = changed(ev);
      if (!change) {
        return;
      }
      var row = change.row;
      if (change.column) {
        // A key from one table means nothing in another column
        var wasForeignKey = !!row.querySelector(FOREIGN_KEY_VALUES_SELECTOR);
        var data = window._datasetteTableData || {};
        var isForeignKey = !!(data.foreignKeys || {})[
          row.querySelector("select").value
        ];
        removeColumnValuesAutocomplete(row);
        if (wasForeignKey || isForeignKey) {
          row.querySelector("input.filter-value").value = "";
          clearFilterRowError(row);
        }
      } else {
        // Also when switching between one value and a list of them, which
        // the handler below sets up again
        var wrapper = row.querySelector(COLUMN_VALUES_SELECTOR);
        if (
          !columnValuesSrc(row) ||
          (wrapper &&
            wrapper.hasAttribute("multiple") !== filterRowTakesList(row))
        ) {
          removeColumnValuesAutocomplete(row);
        }
      }
    },
    true,
  );
  // ...and wrapped after it, once a row switching back has one again
  form.addEventListener("change", (ev) => {
    var change = changed(ev);
    if (!change) {
      return;
    }
    updateFilterValueInput(change.row);
    var src = columnValuesSrc(change.row);
    if (src) {
      addColumnValuesAutocomplete(change.row, src);
    }
  });

  form.addEventListener("datasette-autocomplete-select", (ev) => {
    var wrapper = ev.target.closest(FOREIGN_KEY_VALUES_SELECTOR);
    if (!wrapper) {
      return;
    }
    var row = wrapper.closest(filterRowSelector(manager));
    var key = row.querySelector("input.filter-value-key");
    var input = wrapper.querySelector("input.filter-value");
    key.value = ev.detail.value;
    // "Label (key)", or the key alone for a row without a label
    input.value = ev.detail.label;
    key.dataset.text = input.value;
    clearFilterRowError(row);
  });

  form.addEventListener("submit", () => {
    form
      .querySelectorAll(
        COLUMN_VALUES_SELECTOR + "[multiple] input.filter-value",
      )
      .forEach((input) => {
        input.value = tidyFilterValueList(input.value);
      });
  });

  form.addEventListener("input", (ev) => {
    if (ev.target.closest(FOREIGN_KEY_VALUES_SELECTOR)) {
      clearFilterRowError(ev.target.closest(filterRowSelector(manager)));
    }
  });
}

/* The "Apply filters" button is quiet until the form differs from the
   filters and sort order the page was loaded with. A row with no value
   yet does not count, unless its operator takes none or the page was
   loaded with it.

   Once it differs the button also says how many rows the form would
   return, "Apply filters · 78 rows", using /-/count. A count that fails or
   times out leaves the button without one. */
function filterFormState(manager, form, applied) {
  var appliedRows = applied ? JSON.parse(applied)[0] : null;
  var rows = filterRowsWithControls(manager)
    .map((row) => {
      var column = row.querySelector("select").value;
      if (!column) {
        return null;
      }
      var op = row.querySelector(".filter-op select").value;
      var input = row.querySelector("input.filter-value");
      var key = row.querySelector("input.filter-value-key");
      var value = input ? input.value : "";
      if (op.indexOf("__") !== -1) {
        // The operator has its value in it
        value = "";
      } else if (key && value.trim() === (key.dataset.text || "").trim()) {
        // The label on show stands for this key
        value = key.value;
      } else if (input && input.closest("datasette-autocomplete[multiple]")) {
        value = tidyFilterValueList(value);
      }
      // Text still to be looked up for its key when the form is submitted
      var pending = !!key && value !== key.value && op.indexOf("__") === -1;
      var state = JSON.stringify(
        pending ? [column, op, value, true] : [column, op, value],
      );
      if (
        value === "" &&
        op.indexOf("__") === -1 &&
        appliedRows &&
        appliedRows.indexOf(state) === -1
      ) {
        return null;
      }
      return state;
    })
    .filter(Boolean)
    .sort();
  var sort = form.querySelector("select[name=_sort]");
  var desc = form.querySelector("input[name=_sort_by_desc]");
  var search = form.querySelector("input[name=_search]");
  return JSON.stringify([
    rows,
    sort ? sort.value : "",
    !!(desc && desc.checked),
    search ? search.value.trim() : "",
  ]);
}

// The query string the table page would have for this state of the form,
// without its sort order, or null if that cannot be known yet
function filterFormCountQuery(form, state) {
  var params = new URLSearchParams();
  new FormData(form).forEach((value, name) => {
    if (
      typeof value === "string" &&
      value !== "" &&
      name.indexOf("_filter_") !== 0 &&
      name !== "_sort" &&
      name !== "_sort_by_desc"
    ) {
      params.append(name, value);
    }
  });
  var rows = JSON.parse(state)[0].map((row) => JSON.parse(row));
  for (var row of rows) {
    var column = row[0];
    var op = row[1];
    var value = row[2];
    if (row[3]) {
      return null;
    }
    if (op.indexOf("__") !== -1) {
      // "isnull__1" is the isnull operator and the value 1
      value = op.slice(op.indexOf("__") + 2);
      op = op.slice(0, op.indexOf("__"));
    }
    var bare =
      op === "exact" &&
      (column.indexOf(M2M_FILTER_PREFIX) === 0 ||
        column.indexOf(REF_FILTER_PREFIX) === 0);
    params.append(bare ? column : column + "__" + op, value);
  }
  return params.toString();
}

function initApplyFiltersState(manager) {
  var form = document.querySelector("form.filters");
  if (!form) {
    return;
  }
  var applied = filterFormState(manager, form);
  var submit = form.querySelector("input[type=submit]");
  var label = submit ? submit.value : "";
  var data = window._datasetteTableData || {};
  var counted = null;
  var countTimer = null;
  var countId = 0;

  function showCount(count) {
    if (!submit) {
      return;
    }
    submit.value =
      count === null
        ? label
        : label +
          " · " +
          count.toLocaleString("en-US") +
          (count === 1 ? " row" : " rows");
  }

  async function count(query, id) {
    try {
      var response = await fetch(data.tableUrl + "/-/count?" + query, {
        method: "POST",
        headers: { Accept: "application/json" },
      });
      var result = await response.json();
      if (id === countId && response.ok && result.ok) {
        showCount(result.count);
      }
    } catch (_error) {
      // No count on the button
    }
  }

  function update() {
    var state = filterFormState(manager, form, applied);
    var unchanged = state === applied;
    form.classList.toggle("filters-unchanged", unchanged);
    var query =
      unchanged || !data.tableUrl ? null : filterFormCountQuery(form, state);
    if (query === counted) {
      return;
    }
    counted = query;
    countId += 1;
    window.clearTimeout(countTimer);
    showCount(null);
    if (query !== null) {
      var id = countId;
      countTimer = window.setTimeout(() => count(query, id), 300);
    }
  }
  update();
  // After the handlers that add, remove and rewrite rows
  function later() {
    window.setTimeout(update, 0);
  }
  ["input", "change", "click", "datasette-autocomplete-select"].forEach(
    (type) => {
      form.addEventListener(type, later);
    },
  );
  // A page restored from the back/forward cache keeps what was typed
  window.addEventListener("pageshow", later);
}

// Ensures Table UI is initialized only after the Manager is ready.
document.addEventListener("datasette_init", function (evt) {
  const { detail: manager } = evt;

  initCountAll();
  initPagePosition();
  initializeColumnActions(manager);

  // Main table
  initDatasetteTable(manager);

  // Other UI functions with interactive JS needs
  initM2MFilterRows(manager);
  initFilterValueKeySubmit(manager);
  addButtonsToFilterRows(manager);
  initAutocompleteForFilterValues(manager);
  initColumnValuesForFilters(manager);
  initApplyFiltersState(manager);
});

function onTableColumnsReady() {
  updateColumnsButton();
  announceAfterLoad();
}
if (document.readyState === "loading") {
  document.addEventListener("DOMContentLoaded", onTableColumnsReady);
} else {
  onTableColumnsReady();
}
