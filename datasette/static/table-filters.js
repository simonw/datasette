// The filter form of the table page: adding and removing filter rows, the
// control for each row's value, and the "Apply filters" button.
//
// table.js imports this as the page loads if the page has filters, and
// otherwise the first time the form is used, see initFilterForm() there.

// Defines the <datasette-autocomplete> element that suggests values
import "datasette/autocomplete.js";
import { loadedWithPage } from "datasette/table.js";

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

function initApplyFiltersState(manager, changedAlready) {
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
    // changedAlready: the form was changed before there was an applied
    // state to compare it with, so it differs from the page's filters
    var unchanged = !changedAlready && state === applied;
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

/** Set up the filter form. This reads the form as it is now, so it does not
    matter that it may have been used already - other than by the Apply
    filters button, which is told with changedAlready. */
function initFilterForm(changedAlready) {
  var manager = window.__DATASETTE__;
  initM2MFilterRows(manager);
  addButtonsToFilterRows(manager);
  initAutocompleteForFilterValues(manager);
  initFilterValues(manager);
  initApplyFiltersState(manager, changedAlready);
}

export { initFilterForm };

// table.html loads this module with a page that needs it as it loads
loadedWithPage("datasette/table-filters.js", { initFilterForm });
