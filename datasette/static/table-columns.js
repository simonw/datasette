// Choosing, moving and hiding the columns of the table page: the "Columns"
// button and its dialog, changing the columns without loading the page
// again, and remembering them in this browser.
//
// table.js does not import this until it is needed. The Columns button
// loads it with data-ds-module, column-menu.js and column-drag.js import
// it to hide or move a column, and table.js imports it as the page loads
// only if the page shows chosen columns or has a message about them to show.

/** Forget the saved columns and go to this page with its default ones */
import { columnValueForHeader, loadedWithPage } from "datasette/table.js";
import {
  saveColumnLayout,
  savedColumnLayout,
  shouldShowShowAllColumns,
  showAllColumnsUrl,
  shownColumnValues,
} from "datasette/table-state.js";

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

/** Open the column-chooser web component, which is defined by
    column-chooser.js the first time it is used */
async function openColumnChooser() {
  var chooser = document.querySelector("column-chooser");
  var data = window._columnChooserData;
  if (!chooser || !data) return;
  await import("datasette/column-chooser.js");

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

// Called by table.js as a page with chosen columns, or a message about
// them, loads
function onPageLoad() {
  updateColumnsButton();
  announceAfterLoad();
}

// Called by ds-module.js when the Columns button is clicked
export default function (button) {
  // Safari does not focus a clicked button, and the dialog returns focus
  // to the element that had it
  button.focus();
  openColumnChooser();
}

export { showColumns };

export { onPageLoad };

// For tests
export { openColumnChooser };

// table.html loads this module with a page that needs it as it loads
loadedWithPage("datasette/table-columns.js", { onPageLoad });
