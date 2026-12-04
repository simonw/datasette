// The table page. This module is loaded with the page, so it holds only
// what the page needs before anything is used: the buttons it adds to the
// column headings, and the code that loads the rest when it is needed.
//
// - column-menu.js: the menu behind each heading's cog button
// - column-drag.js: dragging a heading by its handle to move its column
// - table-columns.js: the Columns button and its dialog, changing columns
//   in place and remembering them. Loaded with the page only if the page
//   shows chosen columns, see initColumns()
// - table-filters.js: the filter form. Loaded with the page only if the
//   page has filters, see initFilterForm()
// - mobile-column-actions.js and table-count.js: loaded by the "Column
//   actions" and "count all" buttons, with data-ds-module
//
// table.html loads the modules that this page will need as it loads with
// their own <script> tags, so that they are ready when this module imports
// them.

var DROPDOWN_ICON_SVG = `<svg xmlns="http://www.w3.org/2000/svg" width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round">
  <circle cx="12" cy="12" r="3"></circle>
  <path d="M19.4 15a1.65 1.65 0 0 0 .33 1.82l.06.06a2 2 0 0 1 0 2.83 2 2 0 0 1-2.83 0l-.06-.06a1.65 1.65 0 0 0-1.82-.33 1.65 1.65 0 0 0-1 1.51V21a2 2 0 0 1-2 2 2 2 0 0 1-2-2v-.09A1.65 1.65 0 0 0 9 19.4a1.65 1.65 0 0 0-1.82.33l-.06.06a2 2 0 0 1-2.83 0 2 2 0 0 1 0-2.83l.06-.06a1.65 1.65 0 0 0 .33-1.82 1.65 1.65 0 0 0-1.51-1H3a2 2 0 0 1-2-2 2 2 0 0 1 2-2h.09A1.65 1.65 0 0 0 4.6 9a1.65 1.65 0 0 0-.33-1.82l-.06-.06a2 2 0 0 1 0-2.83 2 2 0 0 1 2.83 0l.06.06a1.65 1.65 0 0 0 1.82.33H9a1.65 1.65 0 0 0 1-1.51V3a2 2 0 0 1 2-2 2 2 0 0 1 2 2v.09a1.65 1.65 0 0 0 1 1.51 1.65 1.65 0 0 0 1.82-.33l.06-.06a2 2 0 0 1 2.83 0 2 2 0 0 1 0 2.83l-.06.06a1.65 1.65 0 0 0-.33 1.82V9a1.65 1.65 0 0 0 1.51 1H21a2 2 0 0 1 2 2 2 2 0 0 1-2 2h-.09a1.65 1.65 0 0 0-1.51 1z"></path>
</svg>`;

var GRIP =
  '<svg width="8" height="14" viewBox="0 0 8 14" fill="currentColor" aria-hidden="true">' +
  '<circle cx="2" cy="2" r="1.3"/><circle cx="6" cy="2" r="1.3"/>' +
  '<circle cx="2" cy="7" r="1.3"/><circle cx="6" cy="7" r="1.3"/>' +
  '<circle cx="2" cy="12" r="1.3"/><circle cx="6" cy="12" r="1.3"/></svg>';

/** The ?_col= value of a table heading, or null for a primary key or the
    Link column, which cannot be moved or hidden */
function columnValueForHeader(th) {
  if (th.dataset.isPk === "1") return null;
  return th.dataset.colValue || null;
}

/* A module that is imported when it is first needed. load() returns a
   promise of it. Once it has loaded, module is the module itself, for code
   that cannot wait: an import() of a module that has already loaded still
   only resolves after the event that asked for it. */
var lazyModules = {};

function lazyModule(name) {
  var lazy = {
    module: null,
    promise: null,
    load() {
      lazy.promise ??= import(name).then((module) => {
        lazy.module = module;
        return module;
      });
      // A failed import can be tried again
      lazy.promise.catch(() => {
        lazy.promise = null;
      });
      return lazy.promise;
    },
    preload() {
      lazy.load().catch(() => {});
    },
    // Calls callback with the module: now if it has loaded, so that a page
    // is not shown before what the module does to it
    use(callback) {
      if (lazy.module) {
        callback(lazy.module);
        return Promise.resolve();
      }
      return lazy.load().then(callback);
    },
  };
  lazyModules[name] = lazy;
  return lazy;
}

/* A module that table.html loads with the page, because the page needs it
   as it loads, calls this to say that it is there */
function loadedWithPage(name, module) {
  lazyModules[name].module = module;
  lazyModules[name].promise = Promise.resolve(module);
}

var columnMenu = lazyModule("datasette/column-menu.js");
var columnDrag = lazyModule("datasette/column-drag.js");
var tableColumns = lazyModule("datasette/table-columns.js");
var tableFilters = lazyModule("datasette/table-filters.js");

/* Each sortable column heading gets a cog button for its menu of actions.
   column-menu.js, which builds the menu, is imported when a button is first
   used: pointing at one or focusing it starts that early. */
function addColumnMenuButtons(manager) {
  async function open(ev, trigger) {
    ev.preventDefault();
    ev.stopPropagation();
    const menu = columnMenu.module || (await columnMenu.load());
    menu.openColumnMenu(ev, trigger);
  }
  document.querySelectorAll(manager.selectors.tableHeaders).forEach((th) => {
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
    trigger.setAttribute("aria-controls", "column-actions-menu");
    trigger.innerHTML = DROPDOWN_ICON_SVG;
    const icon = trigger.querySelector("svg");
    icon.setAttribute("aria-hidden", "true");
    trigger.addEventListener("pointerenter", columnMenu.preload);
    trigger.addEventListener("focus", columnMenu.preload);
    trigger.addEventListener("click", (ev) => open(ev, trigger));
    trigger.addEventListener("keydown", (ev) => {
      if (["ArrowDown", "ArrowUp"].includes(ev.key)) open(ev, trigger);
    });
    th.appendChild(trigger);
  });
}

/* Each column that can be moved gets a handle to drag it by. column-drag.js
   is imported when a handle is first pressed, or pointed at. A drag that
   starts before it has arrived begins once it has, if the handle is still
   held down. */
function addColumnDragHandles() {
  var table = document.querySelector("table.rows-and-columns");
  if (!table || !window._columnChooserData) return;
  table.querySelectorAll("thead th").forEach(function (th) {
    if (columnValueForHeader(th) === null) return;
    var label = th.querySelector(".m2m-header-label");
    var handle = document.createElement("button");
    handle.type = "button";
    handle.className = "column-drag-handle";
    handle.innerHTML = GRIP;
    handle.setAttribute(
      "aria-label",
      "Drag to move column " + (label ? label.textContent : th.dataset.column),
    );
    handle.title = "Drag to move or hide this column";
    handle.addEventListener("pointerenter", columnDrag.preload);
    handle.addEventListener("pointerdown", async function (e) {
      if (e.button !== undefined && e.button !== 0) return;
      // Not a text selection, or focus on the handle
      e.preventDefault();
      if (columnDrag.module) {
        columnDrag.module.start(e, table, th, handle);
        return;
      }
      var held = true;
      var moved = null;
      function released() {
        held = false;
      }
      function move(moveEvent) {
        moved = moveEvent;
      }
      document.addEventListener("pointerup", released, true);
      document.addEventListener("pointercancel", released, true);
      document.addEventListener("pointermove", move, true);
      try {
        var drag = await columnDrag.load();
        if (held) {
          drag.start(e, table, th, handle);
          // Catch up with where the pointer has got to since
          if (moved) drag.move(moved);
        }
      } finally {
        document.removeEventListener("pointerup", released, true);
        document.removeEventListener("pointercancel", released, true);
        document.removeEventListener("pointermove", move, true);
      }
    });
    // A click on the handle is not a click on the heading's sort link
    handle.addEventListener("click", function (e) {
      e.preventDefault();
      e.stopPropagation();
    });
    th.insertBefore(handle, th.firstChild);
  });
}

/* The "Columns" button loads table-columns.js when it is clicked. A page
   that shows chosen columns needs it straight away, to say on the button
   where they came from, as does a page with a message to show about
   columns that were saved by the page before it. */
function initColumns() {
  var params = new URLSearchParams(location.search);
  var message = false;
  try {
    message = sessionStorage.getItem("datasette:columns-announce") === "1";
  } catch (err) {
    // No message then
  }
  if (params.has("_col") || params.has("_nocol") || message) {
    tableColumns.use((columns) => columns.onPageLoad());
  }
}

/* Whether a form has been changed since the page loaded, by its user or by
   the browser restoring what they had typed */
function formHasChanged(form) {
  return Array.from(form.elements).some(function (control) {
    if (control.tagName === "SELECT") {
      var options = Array.from(control.options);
      var initial = options.findIndex((option) => option.defaultSelected);
      return control.selectedIndex !== Math.max(initial, 0);
    }
    if (control.type === "checkbox" || control.type === "radio") {
      return control.checked !== control.defaultChecked;
    }
    return "defaultValue" in control && control.value !== control.defaultValue;
  });
}

/* table-filters.js runs the filter form. A page with filters needs it as
   it loads: their rows get buttons, and their values get the controls that
   suit them. A page without filters has nothing to show until its form is
   used, so the module is imported when the form first gets a press, the
   focus or a change. Changes made before it has arrived are then sent again,
   for the module to handle. */
function initFilterForm() {
  var form = document.querySelector("form.filters");
  if (!form) return;
  var loading = null;
  function load() {
    if (!loading) {
      var changed = formHasChanged(form);
      loading = tableFilters.use((filters) => filters.initFilterForm(changed));
    }
    return loading;
  }
  var hasFilters = Array.from(
    form.querySelectorAll(".filter-controls-row"),
  ).some((row) => row.querySelector("select").value);
  if (hasFilters || formHasChanged(form)) {
    load();
    return;
  }
  // Until the form changes, "Apply filters" has nothing to apply
  form.classList.add("filters-unchanged");
  var firstUse = ["pointerdown", "focusin", "keydown", "input", "change"];
  var changes = [];
  function onFirstUse(ev) {
    if (ev.type === "input" || ev.type === "change") changes.push(ev);
    if (loading) return;
    load().then(() => {
      firstUse.forEach((type) =>
        form.removeEventListener(type, onFirstUse, true),
      );
      changes.forEach((change) => {
        change.target.dispatchEvent(new Event(change.type, { bubbles: true }));
      });
    });
  }
  firstUse.forEach((type) => form.addEventListener(type, onFirstUse, true));
  // A page restored from the back/forward cache keeps what was typed
  window.addEventListener("pageshow", () => {
    if (!loading && formHasChanged(form)) load();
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

// Ensures Table UI is initialized only after the Manager is ready.
document.addEventListener("datasette_init", function (evt) {
  const { detail: manager } = evt;
  initPagePosition();
  addColumnMenuButtons(manager);
  addColumnDragHandles();
  initColumns();
  initFilterForm();
  // The "Column actions" button of narrow screens lists the same columns
  // as have menus: no columns, no button
  var mobileButton = document.querySelector(".column-actions-mobile");
  if (
    mobileButton &&
    !Array.from(document.querySelectorAll(manager.selectors.tableHeaders)).some(
      (th) => th.dataset.column && th.dataset.isLinkColumn !== "1",
    )
  ) {
    mobileButton.style.display = "none";
  }
});

export { columnValueForHeader, loadedWithPage };
