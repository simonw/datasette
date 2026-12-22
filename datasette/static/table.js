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

// Like the column layout, only remember choices made on this page. A link
// to a sorted table can override the saved order without changing it.
function sortOrderKey() {
  return "datasette:sort:" + location.pathname;
}

function sortNoticeKey() {
  return "datasette:sort-notice:" + location.pathname;
}

function saveSortOrder(column, descending) {
  try {
    if (column) {
      var saved = JSON.stringify({ column, descending });
      localStorage.setItem(sortOrderKey(), saved);
      // Only the tab that made the choice should announce it after navigation.
      sessionStorage.setItem(sortNoticeKey(), saved);
    } else {
      localStorage.removeItem(sortOrderKey());
      sessionStorage.removeItem(sortNoticeKey());
    }
  } catch (err) {
    // Sorting still works without storage.
  }
}

function rememberSortLink(ev) {
  var params = new URL(ev.currentTarget.href).searchParams;
  var column = params.get("_sort") || params.get("_sort_desc");
  if (column) saveSortOrder(column, params.has("_sort_desc"));
}

function initSortControls(form) {
  var sort = form.querySelector("select[name=_sort]");
  var desc = form.querySelector("input[name=_sort_by_desc]");
  if (!sort || !desc) return function () {};
  var initial = sort.value;
  var descending = desc.checked;
  function changed() {
    return sort.value !== initial || desc.checked !== descending;
  }

  sort.addEventListener("change", function () {
    if (!sort.value) desc.checked = false;
  });

  // Only save after any pending filter lookups have succeeded.
  return function () {
    if (changed()) saveSortOrder(sort.value, desc.checked);
  };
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
        : th.querySelector(".column-menu-trigger") ||
          document.querySelector(".columns-button");
  }
  window.DatasetteColumnStats.open({
    column: th.dataset.column,
    columnType: th.dataset.columnType || null,
    returnFocusTo: returnFocusTo,
  });
}

// Extracting a column moves it into a new table, leaving a foreign key
// behind: see edit-tools-extract.js
function canExtractColumn(column) {
  var data = (window._datasetteTableData || {}).extractColumns;
  return !!(
    data &&
    window.datasetteEditToolsLoader &&
    data.columns.some(function (candidate) {
      return candidate.name === column && !candidate.is_pk;
    })
  );
}

function openExtractColumn(th, returnFocusTo) {
  window.datasetteEditToolsLoader.open(
    "openExtractColumnsDialog",
    returnFocusTo || th.querySelector(".column-menu-trigger"),
    { column: th.dataset.column },
  );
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
      onClick: rememberSortLink,
    });
  }

  if (isSortable && params.get("_sort_desc") !== column) {
    columnActions.push({
      label: "Sort descending",
      href: sortDescUrl(column),
      onClick: rememberSortLink,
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
      opensDialog: true,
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
      opensDialog: true,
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

  if (canExtractColumn(column)) {
    columnActions.push({
      label: "Extract this column",
      href: "#",
      opensDialog: true,
      onClick:
        options.onExtractColumn ||
        function (ev) {
          ev.preventDefault();
          window.setTimeout(function () {
            openExtractColumn(th);
          }, 0);
        },
    });
  }

  // The "Choose columns" dialog has a checkbox for that instead
  if (
    !options.forColumnChooser &&
    th.dataset.isPk !== "1" &&
    hasMultipleVisibleColumns(manager)
  ) {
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

// For the "Choose columns" dialog, which is opened from an onclick attribute
var columnActionsManager = null;

function initializeColumnActions(manager) {
  columnActionsManager = manager;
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
      onExtractColumn: function (ev) {
        ev.preventDefault();
        closeMenu();
        window.setTimeout(function () {
          openExtractColumn(th, trigger);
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
    const sortLink = th.querySelector("a");
    if (th.classList.contains("relationship-col") || !sortLink) return;
    sortLink.addEventListener("click", rememberSortLink);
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
  tearDownFilterValue(row);
  setFilterRowOperators(row, "column");
  row.dataset.m2mRelation = "";
  clearFilterRowError(row);
  row.querySelector("select").value = "";
  row.querySelector(".filter-op select").value = "exact";
  var input = row.querySelector("input.filter-value");
  input.value = "";
  delete input.dataset.wasList;
  setUpFilterValue(row);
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
  // setUpFilterValue() points a plain value input at its column's datalist
  createDataLists();
}

/* Many-to-many filter rows.

   A column select value of "_m2m.NAME" filters by a related table, and the
   redirect in filters_should_redirect() turns it into ?_m2m.NAME=value.
   Choosing one switches the operator select to the many-to-many operators
   (from the <template class="filter-op-options"> elements in the form).
   The value is a search of the other table, see setUpFilterValue().
   Without JavaScript the input holds the key. */
var M2M_FILTER_PREFIX = "_m2m.";
// A column select value of "_ref.TABLE.COLUMN" filters by whether TABLE has
// rows that point at each row: the operators are "has any" and "has none"
// and there is no value, as the operator says it all
var REF_FILTER_PREFIX = "_ref.";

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

// Bring the operator select in line with the column select
function updateFilterRowForColumn(row, columnChanged) {
  var option = filterRowColumnOption(row);
  var isM2M = isM2MFilterOption(option);
  var isRef = isRefFilterOption(option);
  var relation = isM2M || isRef ? option.value : "";
  setFilterRowOperators(row, isM2M ? "m2m" : isRef ? "ref" : "column");
  if (columnChanged && relation !== (row.dataset.m2mRelation || "")) {
    clearFilterRowError(row);
  }
  row.dataset.m2mRelation = relation;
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
    Without ?_next= unless keepPage is true. search is the query string to
    start from, by default the address bar's. Returns {query, isDefault} */
function columnOrderQuery(cols, keepPage, search) {
  var data = window._columnChooserData;
  var relationships = data.relationships || { choices: [], default: [] };
  var defaultOrder = data.allColumns
    .filter(function (col) {
      return data.primaryKeys.indexOf(col) === -1;
    })
    .concat(relationships.default);
  var params = new URLSearchParams(
    search === undefined ? location.search : search,
  );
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

function announceSortAfterLoad() {
  var controls = document.querySelector(".filters .filter-actions-row");
  if (!controls) return;
  try {
    var pending = sessionStorage.getItem(sortNoticeKey());
    if (!pending) return;
    sessionStorage.removeItem(sortNoticeKey());
    if (pending !== localStorage.getItem(sortOrderKey())) return;
    var saved = JSON.parse(pending);
    var name = saved.descending ? "_sort_desc" : "_sort";
    if (getParams().get(name) !== saved.column) return;
  } catch (err) {
    return;
  }

  var note = document.createElement("div");
  note.className = "sort-notice";
  note.setAttribute("role", "status");
  controls.appendChild(note);
  note.innerHTML = `
    <svg viewBox="0 0 16 16" width="15" height="15" aria-hidden="true">
      <path d="m2.5 8 3.5 3.5 7.5-7.5" fill="none" stroke="currentColor" stroke-width="1.75" stroke-linecap="round" stroke-linejoin="round"/>
    </svg>
    <span>Sort order saved in this browser</span>`;
  setTimeout(() => note.remove(), 6000);
  window.addEventListener("pagehide", () => note.remove(), { once: true });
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

  // The headings of the columns on the page, which have actions: primary
  // keys by name, the others by their ?_col= value
  var headings = {};
  var fixed = [];
  document
    .querySelectorAll("table.rows-and-columns thead th")
    .forEach(function (th) {
      if (!th.dataset.column || th.dataset.isLinkColumn === "1") return;
      if (th.dataset.isPk === "1") {
        headings[th.dataset.column] = th;
        fixed.push({ value: th.dataset.column, note: "primary key" });
      } else if (
        th.dataset.colValue &&
        !th.classList.contains("relationship-col")
      ) {
        headings[th.dataset.colValue] = th;
      }
    });

  chooser.open({
    columns: items,
    selected: shown,
    relationships: relationships.choices,
    fixed: fixed,
    actions: columnActionsManager
      ? function (value) {
          var th = headings[value];
          return th ? columnChooserActions(chooser, th) : null;
        }
      : null,
    onApply: showColumns,
    // Only when there is something to go back from
    onReset:
      shouldShowShowAllColumns() || savedColumnLayout()
        ? resetColumnLayout
        : null,
  });
}

/* The actions for a column in the "Choose columns" dialog: the same as its
   heading's menu, apart from hiding it, which is its checkbox. Links take
   any columns changed in the dialog but not yet applied with them, and the
   dialogs they open go on top of it */
function columnChooserActions(chooser, th) {
  var state = columnActionsManager.columnActions.buildColumnActionState(th, {
    forColumnChooser: true,
    onExtractColumn: function (ev) {
      ev.preventDefault();
      openExtractColumn(th, ev.currentTarget);
    },
    onColumnStatistics: function (ev) {
      ev.preventDefault();
      openColumnStatistics(th, ev.currentTarget);
    },
    onSetColumnType: function (ev) {
      ev.preventDefault();
      openSetColumnTypeDialog(th);
    },
  });
  var items = state.actionItems.map(function (item) {
    if (item.opensDialog) {
      return {
        label: item.label,
        onClick: item.onClick,
        keepOpen: true,
      };
    }
    if (!item.href || item.href === "#") return item;
    return {
      label: item.label,
      href: item.href,
      onClick: function (ev) {
        if (item.onClick) item.onClick.call(this, ev);
        if (ev.defaultPrevented) return;
        var pending = chooser.pendingColumns();
        if (!pending) return;
        ev.preventDefault();
        location.href = hrefWithColumns(this.getAttribute("href"), pending);
      },
    };
  });
  return {
    type: state.columnTypeText,
    description: state.columnDescription,
    items: items,
  };
}

/** href, showing exactly cols, which are then remembered as Apply would */
function hrefWithColumns(href, cols) {
  var url = new URL(href, location.href);
  var result = columnOrderQuery(cols, false, url.search);
  if (shouldAnnounce(columnsAreCustom(), !result.isDefault)) {
    try {
      sessionStorage.setItem(ANNOUNCE_KEY, "1");
    } catch (err) {
      // Nothing to show then
    }
  }
  saveColumnLayout(result.isDefault ? null : cols);
  return url.pathname + result.query + url.hash;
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

/* The value of a filter row.

   setUpFilterValue() gives a row the control that suits its column and
   operator, and tearDownFilterValue() takes it back to the plain, named
   input.filter-value that the server rendered:

   - "relation": a foreign key column or a related table, with =, !=, in or
     not in (has, does not have, has any of, has none of). Its values are
     rows of another table, shown as pills inside
     <datasette-autocomplete class="filter-value-relation">, which searches
     that table as the row edit dialog does. The visible input is only for
     typing and has no name: a hidden input.filter-value-key submits the
     key, or the list of keys. Text typed without choosing a suggestion is
     looked up when the form is submitted: an exact match for a label
     (ignoring case) or a key becomes a pill, otherwise the form is not
     submitted and the row says that nothing matched.
   - "values": any other column with =, !=, in or not in. The input is
     wrapped in <datasette-autocomplete class="filter-value-column-values">
     which asks /-/column-values for the column's values. Focusing the
     empty input lists every value if the column only has a few; typing
     searches the values of any column. in and not in complete the last
     item of the comma-separated list, and a value that cannot be written
     in that list, as it has a comma in it, is not suggested.
   - "date": the date operator. A yyyy-mm-dd text input with a button that
     opens the browser's date picker.
   - "note": an operator that takes no value, such as "is null" or "has
     any" - those have the value they submit in their option, "isnull__1".
     The input is hidden and a note takes its place.
   - "plain": everything else, with the values of the column's facet as a
     datalist if that facet is on the page. */
var RELATION_LOOKUPS = ["exact", "not", "in", "notin"];
var COLUMN_VALUES_LIST_LOOKUPS = ["in", "notin"];
var RELATION_SELECTOR = "datasette-autocomplete.filter-value-relation";
var COLUMN_VALUES_SELECTOR =
  "datasette-autocomplete.filter-value-column-values";

var FILTER_DATE_ICON_SVG = `<svg aria-hidden="true" xmlns="http://www.w3.org/2000/svg" width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round">
  <rect x="3" y="4" width="18" height="18" rx="2"></rect>
  <path d="M16 2v4"></path>
  <path d="M8 2v4"></path>
  <path d="M3 10h18"></path>
</svg>`;

function isRelationalFilterColumn(column) {
  var data = window._datasetteTableData || {};
  return (
    column.indexOf(M2M_FILTER_PREFIX) === 0 ||
    column.indexOf(REF_FILTER_PREFIX) === 0 ||
    !!(data.foreignKeys || {})[column]
  );
}

function filterValueKind(row) {
  var data = window._datasetteTableData || {};
  var option = filterRowColumnOption(row);
  var column = option ? option.value : "";
  var op = row.querySelector(".filter-op select").value;
  if (!column) {
    return { kind: "plain", column: "" };
  }
  if (op.indexOf("__") !== -1) {
    return { kind: "note", op: op };
  }
  var canComplete =
    !!window.customElements && !!customElements.get("datasette-autocomplete");
  var isLookup = RELATION_LOOKUPS.indexOf(op) !== -1;
  var multiple = COLUMN_VALUES_LIST_LOOKUPS.indexOf(op) !== -1;
  if (isM2MFilterOption(option)) {
    return canComplete && isLookup && option.dataset.m2mAutocomplete
      ? {
          kind: "relation",
          src: option.dataset.m2mAutocomplete,
          multiple: multiple,
          table: option.dataset.m2mTable || "row",
          countColumn: null,
        }
      : { kind: "plain", column: "" };
  }
  var foreignKeySrc = (data.foreignKeys || {})[column];
  if (canComplete && isLookup && foreignKeySrc) {
    return {
      kind: "relation",
      src: foreignKeySrc,
      multiple: multiple,
      table: "row",
      countColumn: data.tableUrl ? column : null,
    };
  }
  if (op === "date") {
    return { kind: "date" };
  }
  if (canComplete && isLookup && data.tableUrl) {
    return {
      kind: "values",
      src:
        data.tableUrl + "/-/column-values?column=" + encodeURIComponent(column),
      multiple: multiple,
    };
  }
  return { kind: "plain", column: column };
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

// The form's other filters as a query string, so that the counts beside a
// row's suggestions are of the rows those filters leave
var filterFormManager = null;

function otherFiltersQuery(row) {
  var form = row.closest("form.filters");
  if (!form || !filterFormManager) {
    return "";
  }
  return (
    filterFormCountQuery(
      form,
      filterFormState(filterFormManager, form, null, row),
      true,
    ) || ""
  );
}

// How many rows of this table point at each suggested row of the table a
// foreign key column references, shown after its label
function foreignKeyRowCounter(column, row) {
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
    var others = otherFiltersQuery(row);
    var response = await fetch(
      data.tableUrl +
        "/-/column-values?" +
        params.toString() +
        (others ? "&" + others : ""),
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

/* Pills. The labels of the rows that keys stand for are remembered for
   each table that is searched, so that a pill can be drawn again when its
   row's operator changes. */
var filterPillLabels = {};

function rememberFilterPillLabel(src, key, label) {
  if (label !== null && label !== undefined && String(label) !== "") {
    filterPillLabels[src + "\n" + key] = String(label);
  }
}

// The keys in a value: "1,2" or a JSON array, as in and not in accept
function filterValueKeys(value) {
  value = value.trim();
  if (value.charAt(0) === "[") {
    try {
      var parsed = JSON.parse(value);
      if (Array.isArray(parsed)) {
        return parsed.map(String);
      }
    } catch (_error) {
      // Not JSON after all
    }
  }
  return value
    .split(",")
    .map((item) => item.trim())
    .filter(Boolean);
}

function filterKeysValue(keys) {
  var needsJson =
    keys.some((key) => key.indexOf(",") !== -1 || key !== key.trim()) ||
    (keys.length && keys[0].charAt(0) === "[");
  return needsJson ? JSON.stringify(keys) : keys.join(",");
}

function filterPillKeys(wrapper) {
  return Array.from(wrapper.querySelectorAll(".filter-value-pill")).map(
    (pill) => pill.dataset.key,
  );
}

// A pill is split into its key and its label, "25 | West Portal", or is
// the key alone while the label is not known
function setFilterPillLabel(pill, label) {
  var key = pill.dataset.key;
  var split = !!label && label !== key;
  var keyText = pill.querySelector(".filter-value-pill-key");
  if (split && !keyText) {
    keyText = document.createElement("span");
    keyText.className = "filter-value-pill-key";
    pill.insertBefore(keyText, pill.firstChild);
  } else if (!split && keyText) {
    keyText.remove();
  }
  if (split) {
    keyText.textContent = key;
  }
  pill.querySelector(".filter-value-pill-label").textContent = label || key;
  pill
    .querySelector(".filter-value-pill-remove")
    .setAttribute("aria-label", "Remove " + (label || key));
}

// The label of a key that was typed, or came from a link
async function resolveFilterPillLabel(src, key, pill) {
  try {
    var url = new URL(src, location.href);
    url.searchParams.set("q", key);
    var response = await fetch(url.toString(), {
      headers: { Accept: "application/json" },
    });
    var data = await response.json();
    var match = ((data && data.rows) || []).find(
      (result) => m2mAutocompleteKey(result) === key,
    );
    if (match) {
      rememberFilterPillLabel(src, key, match.label);
      var label = filterPillLabels[src + "\n" + key];
      if (label && pill.isConnected) {
        setFilterPillLabel(pill, label);
      }
    }
  } catch (_error) {
    // The pill shows the key
  }
}

// Draw a pill for each key and put the keys in the hidden input
function setFilterPills(row, keys) {
  var wrapper = row.querySelector(RELATION_SELECTOR);
  var input = wrapper.querySelector("input.filter-value");
  var src = wrapper.getAttribute("src");
  var multiple = wrapper.classList.contains("filter-value-relation-multiple");
  if (!multiple) {
    keys = keys.slice(0, 1);
  }
  wrapper
    .querySelectorAll(".filter-value-pill")
    .forEach((pill) => pill.remove());
  keys.forEach((key) => {
    var label = filterPillLabels[src + "\n" + key];
    var pill = document.createElement("span");
    pill.className = "filter-value-pill";
    pill.dataset.key = key;
    var text = document.createElement("span");
    text.className = "filter-value-pill-label";
    var remove = document.createElement("button");
    remove.type = "button";
    remove.className = "filter-value-pill-remove";
    remove.textContent = "×";
    pill.appendChild(text);
    pill.appendChild(remove);
    setFilterPillLabel(pill, label);
    wrapper.insertBefore(pill, input);
    if (!label) {
      resolveFilterPillLabel(src, key, pill);
    }
  });
  row.querySelector("input.filter-value-key").value = multiple
    ? filterKeysValue(keys)
    : keys[0] || "";
}

function addFilterPill(row, key, label) {
  var wrapper = row.querySelector(RELATION_SELECTOR);
  rememberFilterPillLabel(wrapper.getAttribute("src"), key, label);
  var keys = filterPillKeys(wrapper);
  if (!wrapper.classList.contains("filter-value-relation-multiple")) {
    keys = [key];
  } else if (keys.indexOf(key) === -1) {
    keys.push(key);
  }
  setFilterPills(row, keys);
  clearFilterRowError(row);
}

function setUpRelationValue(row, input, kind) {
  var raw = input.value;
  try {
    // The labels the server found for the keys in the page's filters
    var labels = JSON.parse(input.dataset.labels || "{}");
    Object.keys(labels).forEach((key) => {
      rememberFilterPillLabel(kind.src, key, labels[key]);
    });
  } catch (_error) {
    // The pills look their labels up
  }
  var key = document.createElement("input");
  key.type = "hidden";
  key.className = "filter-value-key";
  key.name = input.name;
  input.removeAttribute("name");
  input.removeAttribute("title");
  input.value = "";
  input.setAttribute("aria-label", "Filter value: search " + kind.table);

  var wrapper = document.createElement("datasette-autocomplete");
  wrapper.className =
    "filter-value-relation" +
    (kind.multiple ? " filter-value-relation-multiple" : "");
  wrapper.setAttribute("src", kind.src);
  if (kind.countColumn) {
    // A foreign key column lists the rows it can point at when focused
    wrapper.setAttribute("suggest-on-focus", "");
  }
  var counter = kind.countColumn
    ? foreignKeyRowCounter(kind.countColumn, row)
    : null;
  wrapper.prepareResults = async function (rows) {
    if (kind.multiple) {
      // Not the rows that already have a pill
      var chosen = filterPillKeys(wrapper);
      rows = rows.filter(
        (result) =>
          result._action || chosen.indexOf(m2mAutocompleteKey(result)) === -1,
      );
    }
    if (counter) {
      try {
        rows = await counter(rows);
      } catch (_error) {
        // Suggestions without counts
      }
    }
    return rows;
  };
  var parent = input.parentNode;
  var next = input.nextSibling;
  // Inside before the element is connected, so connectedCallback finds it
  wrapper.appendChild(input);
  parent.insertBefore(wrapper, next);
  parent.insertBefore(key, wrapper.nextSibling);
  var keys =
    kind.multiple || input.dataset.wasList
      ? filterValueKeys(raw)
      : raw.trim()
        ? [raw.trim()]
        : [];
  setFilterPills(row, keys);
}

function setUpColumnValues(row, input, kind) {
  var wrapper = document.createElement("datasette-autocomplete");
  wrapper.className = "filter-value-column-values";
  wrapper.setAttribute("src", kind.src);
  // The form's other filters are added to this when it is focused
  wrapper.dataset.src = kind.src;
  wrapper.setAttribute("suggest-on-focus", "");
  if (kind.multiple) {
    wrapper.setAttribute("multiple", "");
  }
  wrapper.rowsFromResponse = kind.multiple
    ? columnValuesListRowsFromResponse
    : columnValuesRowsFromResponse;
  var parent = input.parentNode;
  var next = input.nextSibling;
  wrapper.appendChild(input);
  parent.insertBefore(wrapper, next);
}

// Dates are shown as they are stored and sent, yyyy-mm-dd, which
// <input type="date"> would show in the browser's own format
function setUpDateValue(row, input) {
  var wrapper = document.createElement("span");
  wrapper.className = "filter-value-date";
  input.placeholder = "yyyy-mm-dd";
  var button = document.createElement("button");
  button.type = "button";
  button.className = "filter-date-button";
  button.title = "Choose a date";
  button.setAttribute("aria-label", "Choose a date");
  button.innerHTML = FILTER_DATE_ICON_SVG;
  var picker = document.createElement("input");
  picker.type = "date";
  picker.className = "filter-date-picker";
  picker.tabIndex = -1;
  picker.setAttribute("aria-hidden", "true");
  button.addEventListener("click", () => {
    var value = input.value.trim();
    picker.value = /^\d{4}-\d{2}-\d{2}$/.test(value) ? value : "";
    try {
      picker.showPicker();
    } catch (_error) {
      picker.focus();
    }
  });
  picker.addEventListener("change", () => {
    if (picker.value) {
      input.value = picker.value;
      input.dispatchEvent(new Event("input", { bubbles: true }));
    }
  });
  var parent = input.parentNode;
  var next = input.nextSibling;
  wrapper.appendChild(input);
  wrapper.appendChild(button);
  wrapper.appendChild(picker);
  parent.insertBefore(wrapper, next);
}

// In the place of the value: what "has any" and "has none" mean for a
// table that links here, nothing for "is null" and the like
function setUpValueNote(row, input, kind) {
  row.classList.add("filter-row-no-value");
  var note = document.createElement("span");
  note.className = "filter-value-note";
  var option = filterRowColumnOption(row);
  var table = (window._datasetteTableData || {}).table;
  if (isRefFilterOption(option) && option.dataset.refTable && table) {
    note.textContent =
      table +
      (kind.op.slice(-1) === "0"
        ? " with no rows in "
        : " with at least one row in ") +
      option.dataset.refTable;
  }
  input.parentNode.insertBefore(note, input.nextSibling);
}

function tearDownFilterValue(row) {
  var input = row.querySelector("input.filter-value");
  if (!input) {
    return;
  }
  var wrapper = input.closest("datasette-autocomplete, .filter-value-date");
  var key = row.querySelector("input.filter-value-key");
  if (wrapper) {
    if (
      wrapper.hasAttribute("multiple") ||
      wrapper.classList.contains("filter-value-relation-multiple")
    ) {
      // If the next operator takes one value it is the first of these
      input.dataset.wasList = "1";
    }
    wrapper.parentNode.insertBefore(input, wrapper);
    wrapper.remove();
    stripAutocompleteAttributes(input);
  }
  if (key) {
    input.name = key.name;
    input.value = key.value;
    key.remove();
  }
  row.querySelectorAll(".filter-value-note").forEach((note) => note.remove());
  row.classList.remove("filter-row-no-value");
  input.setAttribute("aria-label", "Filter value");
  input.removeAttribute("placeholder");
  input.removeAttribute("list");
}

function setUpFilterValue(row) {
  tearDownFilterValue(row);
  var input = row.querySelector("input.filter-value");
  if (!input) {
    return;
  }
  var kind = filterValueKind(row);
  row.dataset.filterColumn = row.querySelector("select").value;
  if (kind.kind === "relation") {
    setUpRelationValue(row, input, kind);
  } else if (kind.kind === "values") {
    setUpColumnValues(row, input, kind);
  } else if (kind.kind === "date") {
    setUpDateValue(row, input);
  } else if (kind.kind === "note") {
    setUpValueNote(row, input, kind);
  } else if (
    kind.column &&
    document.getElementById("datalist-" + kind.column)
  ) {
    input.setAttribute("list", "datalist-" + kind.column);
  }
  // Only ever describe the filters the page was loaded with
  input.removeAttribute("data-labels");
  delete input.dataset.wasList;
}

function initFilterValues(manager) {
  var form = document.querySelector("form.filters");
  if (!form) {
    return;
  }
  function rowOf(element) {
    return element.closest(filterRowSelector(manager));
  }
  filterFormManager = manager;
  var rememberSort = initSortControls(form);
  filterRowsWithControls(manager).forEach(setUpFilterValue);

  // Suggested values are counted among the rows the other filters leave.
  // This runs before the search that focusing or typing starts.
  function countWithOtherFilters(ev) {
    var wrapper =
      ev.target.closest && ev.target.closest(COLUMN_VALUES_SELECTOR);
    if (wrapper && wrapper.dataset.src) {
      var others = otherFiltersQuery(rowOf(wrapper));
      wrapper.setAttribute(
        "src",
        wrapper.dataset.src + (others ? "&" + others : ""),
      );
    }
  }
  form.addEventListener("focusin", countWithOtherFilters);
  form.addEventListener("input", countWithOtherFilters, true);

  // After initM2MFilterRows() has switched the row's operators
  form.addEventListener("change", (ev) => {
    var name = ev.target.name || "";
    var isColumn = name.indexOf("_filter_column") === 0;
    if (!isColumn && name.indexOf("_filter_op") !== 0) {
      return;
    }
    var row = rowOf(ev.target);
    if (!row) {
      return;
    }
    var previous = row.dataset.filterColumn || "";
    // Text typed for a pill stays when only the operator changes
    var typing = row.querySelector(RELATION_SELECTOR + " input.filter-value");
    var typed = !isColumn && typing ? typing.value : "";
    if (
      isColumn &&
      previous !== ev.target.value &&
      (isRelationalFilterColumn(previous) ||
        isRelationalFilterColumn(ev.target.value))
    ) {
      // A key from one table means nothing in another column
      tearDownFilterValue(row);
      var input = row.querySelector("input.filter-value");
      input.value = "";
      delete input.dataset.wasList;
      clearFilterRowError(row);
    }
    setUpFilterValue(row);
    typing = row.querySelector(RELATION_SELECTOR + " input.filter-value");
    if (typed && typing) {
      typing.value = typed;
    }
  });

  form.addEventListener("datasette-autocomplete-select", (ev) => {
    var wrapper = ev.target.closest(RELATION_SELECTOR);
    if (!wrapper) {
      return;
    }
    var result = ev.detail.row || {};
    addFilterPill(rowOf(wrapper), ev.detail.value, result.label);
    wrapper.querySelector("input.filter-value").value = "";
  });

  // Backspace in the empty input removes the last pill
  form.addEventListener("keydown", (ev) => {
    var wrapper = ev.target.closest && ev.target.closest(RELATION_SELECTOR);
    if (!wrapper || ev.key !== "Backspace" || ev.target.value !== "") {
      return;
    }
    var keys = filterPillKeys(wrapper);
    if (keys.length) {
      keys.pop();
      setFilterPills(rowOf(wrapper), keys);
    }
  });

  form.addEventListener("click", (ev) => {
    var wrapper = ev.target.closest(RELATION_SELECTOR);
    if (!wrapper) {
      return;
    }
    var remove = ev.target.closest(".filter-value-pill-remove");
    if (remove) {
      var gone = remove.closest(".filter-value-pill").dataset.key;
      setFilterPills(
        rowOf(wrapper),
        filterPillKeys(wrapper).filter((key) => key !== gone),
      );
    }
    if (remove || ev.target === wrapper) {
      wrapper.querySelector("input.filter-value").focus();
    }
  });

  form.addEventListener("input", (ev) => {
    if (ev.target.closest(RELATION_SELECTOR)) {
      clearFilterRowError(rowOf(ev.target));
    }
  });

  form.addEventListener("submit", async (ev) => {
    form
      .querySelectorAll(
        COLUMN_VALUES_SELECTOR + "[multiple] input.filter-value",
      )
      .forEach((input) => {
        input.value = tidyFilterValueList(input.value);
      });
    // Text typed without choosing a suggestion is looked up first
    var pending = Array.from(form.querySelectorAll(RELATION_SELECTOR)).filter(
      (wrapper) => wrapper.querySelector("input.filter-value").value.trim(),
    );
    if (!pending.length) {
      if (!ev.defaultPrevented) rememberSort();
      return;
    }
    ev.preventDefault();
    var firstProblem = null;
    for (var wrapper of pending) {
      var row = rowOf(wrapper);
      var input = wrapper.querySelector("input.filter-value");
      var option = filterRowColumnOption(row);
      var table = (option && option.dataset.m2mTable) || "row";
      var text = input.value.trim();
      var match = null;
      var message = null;
      try {
        match = await findM2MFilterMatch(wrapper.getAttribute("src"), text);
      } catch (_error) {
        message = "Could not search " + table + ", try again.";
      }
      if (match) {
        addFilterPill(row, match.value, match.label);
        input.value = "";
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
      rememberSort();
      form.submit();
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
function filterFormState(manager, form, applied, withoutRow) {
  var appliedRows = applied ? JSON.parse(applied)[0] : null;
  var rows = filterRowsWithControls(manager)
    .map((row) => {
      var column = row.querySelector("select").value;
      if (!column || row === withoutRow) {
        return null;
      }
      var op = row.querySelector(".filter-op select").value;
      var input = row.querySelector("input.filter-value");
      var key = row.querySelector("input.filter-value-key");
      var value = input ? input.value : "";
      var pending = false;
      if (op.indexOf("__") !== -1) {
        // The operator has its value in it
        value = "";
      } else if (key) {
        // Pills, and any text still to be looked up for its key when the
        // form is submitted
        pending = value.trim() !== "";
        value = pending ? key.value + "\n" + value.trim() : key.value;
      } else if (input && input.closest("datasette-autocomplete[multiple]")) {
        value = tidyFilterValueList(value);
      }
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
// without its sort order, or null if that cannot be known yet. If lenient,
// rows that are not finished are left out instead.
function filterFormCountQuery(form, state, lenient) {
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
      if (!lenient) {
        return null;
      }
      // The pills, without the text that is still being typed
      value = value.split("\n")[0];
    }
    if (lenient && value === "" && op.indexOf("__") === -1) {
      continue;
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
  [
    "input",
    "change",
    "click",
    "keyup",
    "datasette-autocomplete-select",
  ].forEach((type) => {
    form.addEventListener(type, later);
  });
  // A page restored from the back/forward cache keeps what was typed
  window.addEventListener("pageshow", later);
}

/* Suggesting facets can run a query for every column, so it happens in a
   separate request after the page has loaded, unless they were cached and so
   sent with the page. The suggestions always take up
   one line, the same as the placeholder, so that the table does not move when
   they arrive - or when there are none, or the request fails. */
async function initSuggestedFacets() {
  var cached = document.querySelector(".suggested-facets-cached");
  if (cached) {
    var sent = cached.querySelector(".suggested-facets");
    cached.replaceWith(...cached.childNodes);
    if (sent) {
      collapseSuggestedFacets(sent);
    }
    return;
  }
  var placeholder = document.querySelector("[data-suggested-facets-url]");
  if (!placeholder) {
    return;
  }
  var fragment = document.createElement("template");
  var message = "None found";
  try {
    var response = await fetch(placeholder.dataset.suggestedFacetsUrl, {
      headers: { Accept: "text/html" },
    });
    if (!response.ok) {
      throw new Error("HTTP " + response.status);
    }
    fragment.innerHTML = await response.text();
  } catch (ex) {
    message = "Could not be loaded";
  }
  if (!fragment.content.firstElementChild) {
    placeholder.querySelector(".suggested-facets-status").textContent = message;
    return;
  }
  // The columns may have changed in place since the request was sent
  if (columnsChangedInPlace) {
    fragment.content.querySelectorAll("a[href]").forEach(updateLinkColumns);
  }
  var suggested = fragment.content.querySelector(".suggested-facets");
  placeholder.replaceWith(fragment.content);
  if (suggested) {
    collapseSuggestedFacets(suggested);
  }
}

/* Show the suggested facets that fit on one line, then a "+3 more" button
   that shows all of them, with further lines wrapping below the label */
function collapseSuggestedFacets(suggested) {
  var list = suggested.querySelector(".suggested-facets-list");
  if (!list) {
    // A custom template
    return;
  }
  var items = Array.from(list.children);
  var item = document.createElement("li");
  var button = document.createElement("button");
  button.type = "button";
  button.className = "suggested-facets-more";
  item.appendChild(button);
  list.appendChild(item);
  var expanded = false;

  function update() {
    suggested.classList.toggle("is-collapsed", !expanded);
    suggested.classList.toggle("is-expanded", expanded);
    button.setAttribute("aria-expanded", expanded ? "true" : "false");
    items.forEach(function (li) {
      li.hidden = false;
    });
    if (expanded) {
      button.textContent = "Show fewer";
      return;
    }
    item.hidden = true;
    var shown = items.length;
    // Always show one, which is cut short if it does not fit
    while (shown > 1 && list.scrollWidth > list.clientWidth) {
      shown -= 1;
      items[shown].hidden = true;
      item.hidden = false;
      button.textContent = "+" + (items.length - shown) + " more";
    }
  }

  button.addEventListener("click", function () {
    expanded = !expanded;
    update();
  });
  update();
  // A different number may fit when the window changes size
  var width = suggested.clientWidth;
  new ResizeObserver(function () {
    if (suggested.clientWidth !== width) {
      width = suggested.clientWidth;
      if (!expanded) {
        update();
      }
    }
  }).observe(suggested);
}

// Ensures Table UI is initialized only after the Manager is ready.
document.addEventListener("datasette_init", function (evt) {
  const { detail: manager } = evt;

  initCountAll();
  initPagePosition();
  initSuggestedFacets();
  initializeColumnActions(manager);

  // Main table
  initDatasetteTable(manager);

  // Other UI functions with interactive JS needs
  initM2MFilterRows(manager);
  addButtonsToFilterRows(manager);
  initAutocompleteForFilterValues(manager);
  initFilterValues(manager);
  initApplyFiltersState(manager);
});

function onTableColumnsReady() {
  updateColumnsButton();
  announceAfterLoad();
  announceSortAfterLoad();
}
if (document.readyState === "loading") {
  document.addEventListener("DOMContentLoaded", onTableColumnsReady);
} else {
  onTableColumnsReady();
}
