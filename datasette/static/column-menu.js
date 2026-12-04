// The menu of actions for a column of the table page, which table.js
// imports when a column's cog button is first used. The actions for each
// column are also listed by the dialog that replaces these menus on narrow
// screens, see mobile-column-actions.js.

// For its selectors and the makeColumnActions() plugin hook
import * as menus from "datasette/menus.js";
import {
  facetUrl,
  getParams,
  hideColumnUrl,
  notBlankUrl,
  saveColumnLayout,
  shouldShowShowAllColumns,
  showAllColumnsUrl,
  shownColumnValues,
  sortAscUrl,
  sortDescUrl,
} from "datasette/table-state.js";

function datasetteManager() {
  return window.__DATASETTE__;
}

// set-column-type.js is only needed once its menu item is chosen
async function openSetColumnType(th) {
  var dialog = await import("datasette/set-column-type.js");
  dialog.openSetColumnTypeDialog(th);
}

var DROPDOWN_HTML = `<div class="datasette-menu-heading" role="presentation">
<strong class="datasette-menu-title"></strong>
<span class="dropdown-column-type"></span>
</div>
<ul class="dropdown-actions" role="none"></ul>
<p class="dropdown-column-description"></p>`;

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

// The dialog builds SQL, so it needs permission to execute SQL
function canShowColumnStatistics(th) {
  var tableData = window._datasetteTableData;
  return !!(
    tableData &&
    tableData.executeSql &&
    th.dataset.column &&
    th.dataset.isLinkColumn !== "1"
  );
}

async function openColumnStatistics(th, returnFocusTo) {
  if (!returnFocusTo) {
    var active = document.activeElement;
    returnFocusTo =
      active && active !== document.body && active.isConnected
        ? active
        : document.querySelector(".column-actions-mobile") ||
          th.querySelector(".column-menu-trigger");
  }
  var stats = await import("datasette/column-stats.js");
  stats.open({
    column: th.dataset.column,
    columnType: th.dataset.columnType || null,
    returnFocusTo: returnFocusTo,
  });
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
    // Start loading the dialog while the menu is open
    import("datasette/column-stats.js").catch(function () {});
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
    import("datasette/set-column-type.js").catch(function () {});
    columnActions.push({
      label: setColumnTypeActionLabel(column),
      href: "#",
      onClick:
        options.onSetColumnType ||
        function (ev) {
          ev.preventDefault();
          window.setTimeout(function () {
            openSetColumnType(th);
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
        menus.close();
        var where = th.getBoundingClientRect();
        var cols = shownColumnValues().filter(function (value) {
          return value !== column;
        });
        import("datasette/table-columns.js").then(function (columns) {
          columns.showColumns(cols, {
            from: {
              left: where.left,
              top: where.top,
              width: where.width,
              height: where.height,
            },
          });
        });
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

var menu = null;

function columnMenu() {
  if (!menu) {
    menu = document.createElement("div");
    menu.id = "column-actions-menu";
    menu.className = "column-actions-menu datasette-menu";
    menu.hidden = true;
    document.body.appendChild(menu);
    var tableWrapper = document.querySelector(
      datasetteManager().selectors.tableWrapper,
    );
    if (tableWrapper) {
      tableWrapper.addEventListener("scroll", () => menus.close());
    }
  }
  return menu;
}

/** Open the menu for the column whose cog button, trigger, got the click
    or key press ev - or close it, if it is that column's menu already */
function openColumnMenu(ev, trigger) {
  function closeMenu() {
    menus.close({ restoreFocus: true });
  }
  if (ev.type === "click" && menus.isOpenFor(trigger)) {
    closeMenu();
    return;
  }
  menus.close();
  const menu = columnMenu();
  const th = trigger.closest("th");
  menu.innerHTML = DROPDOWN_HTML;
  menu.setAttribute("role", "menu");
  const heading = menu.querySelector(".datasette-menu-title");
  heading.textContent = th.dataset.column;
  menu.setAttribute("aria-label", "Actions for column " + th.dataset.column);
  var actionState = buildColumnActionState(datasetteManager(), th, {
    includeShowAllColumns: true,
    onSetColumnType: function (ev) {
      ev.preventDefault();
      closeMenu();
      window.setTimeout(function () {
        openSetColumnType(th);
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
  menus.open({
    trigger,
    panel: menu,
    focusLast: ev.key === "ArrowUp",
    focusMenu: ev.type === "keydown" || ev.detail === 0,
  });
}

export {
  buildColumnActionState,
  getColumnTypeText,
  getSetColumnTypeConfig,
  getSetColumnTypeData,
};

// table.js opens the menu
export { openColumnMenu };

// For tests
export { openColumnStatistics };
