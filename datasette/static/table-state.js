// URLs and remembered columns for the table page, shared by the modules
// that table.js loads when they are needed.

import { columnValueForHeader } from "datasette/table.js";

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

function shouldShowShowAllColumns() {
  var params = getParams();
  return params.getAll("_nocol").length || params.getAll("_col").length;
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

export {
  facetUrl,
  getParams,
  hideColumnUrl,
  notBlankUrl,
  saveColumnLayout,
  savedColumnLayout,
  shouldShowShowAllColumns,
  showAllColumnsUrl,
  shownColumnValues,
  sortAscUrl,
  sortDescUrl,
};
