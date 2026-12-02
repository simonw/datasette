// The delete row dialog. Needs edit-tools.js; see the notes there.

import { DatasetteModal } from "datasette/modal.js";
import {
  _E,
  datasetteManager,
  ensureRowMutationStatus,
  isRowPage,
  m2mLinksEditableByDefault,
  m2mNumberText,
  nextRowActionFocusTarget,
  rowDisplayLabel,
  rowElementForActionButton,
  rowMutationRequestError,
  rowResourceUrl,
  rowTitleLabel,
  showRowMutationStatus,
  tablePageData,
} from "datasette/edit-tools.js";

var ROW_DELETE_DIALOG_ID = "row-delete-dialog";

var rowDeleteDialogState = null;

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

  var modal = createRowDeleteDialogModal();
  rowDeleteDialogState = rowDeleteDialogStateFor(modal, manager);
  bindRowDeleteDialog(modal);
  return rowDeleteDialogState;
}

// The dialog's markup, appended to the page
function createRowDeleteDialogModal() {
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
  return modal;
}

function rowDeleteDialogStateFor(modal, manager) {
  var dialog = modal.dialog;
  return {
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
    // Links through repeatable junction tables, such as reviews (configured):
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
}

// The listeners read rowDeleteDialogState when they run, as they always have
function bindRowDeleteDialog(modal) {
  var dialog = modal.dialog;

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
    submitRowDeleteDialog,
  );
}

// The Delete button's click listener
async function submitRowDeleteDialog() {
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

    var focusTarget = nextRowDeleteFocusTarget(state.currentRow, state.manager);
    var statusMessage =
      (state.currentPkPath
        ? "Deleted row " + state.currentPkPath
        : "Deleted row") +
      rowDeleteM2MDeletedText(data && data.m2m_deleted) +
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
}

// The title is the question: "Delete row 44171283 from releases?" The
// row's label, if it has one, goes in the body above the warning.
function setRowDeleteDialogTitle(title, rowId, tableName) {
  title.textContent = "";
  if (rowId) {
    title.appendChild(document.createTextNode("Delete row "));
    var code = _E("code", { text: rowId });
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
// lookup returns would send no delete_m2m or clear_references, deleting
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
  url.searchParams.set("_extra", "m2m,foreign_key_tables,foreign_key_details");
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

// The row's incoming foreign keys: each foreign_key_details item with the
// count, count_capped and link of the foreign_key_tables item for the same
// foreign key. count is null if it could not be counted.
function rowDeleteForeignKeys(data) {
  var counts = {};
  ((data && data.foreign_key_tables) || []).forEach(function (item) {
    counts[item.other_table + "\u0000" + item.other_column] = item;
  });
  return ((data && data.foreign_key_details) || []).map(function (item) {
    var counted = counts[item.other_table + "\u0000" + item.other_column];
    return Object.assign({}, item, {
      count:
        counted && typeof counted.count === "number" ? counted.count : null,
      count_capped: !!(counted && counted.count_capped),
      link: counted ? counted.link : null,
    });
  });
}

// {links, removable, removableData, leftBehind, clearable, warnings, table}
// from the row JSON with
// ?_extra=m2m,foreign_key_tables,foreign_key_details
function rowDeleteReferencesFromJson(data) {
  var m2m = (data && data.m2m) || {};
  var foreignKeys = rowDeleteForeignKeys(data);
  var junctionColumns = {};
  var links = [];
  Object.keys(m2m).forEach(function (name) {
    var relation = m2m[name];
    var editableByDefault = m2mLinksEditableByDefault(relation.junction_kind);
    if (!editableByDefault && !relation.can_remove) {
      // A relationship through a repeatable junction table, such as reviews,
      // whose links can't be deleted through it: its rows are listed
      // with the other references
      return;
    }
    var key = relation.junction + "\u0000" + relation.near_column;
    junctionColumns[key] = true;
    var link = rowDeleteM2MLink(name, relation, editableByDefault, foreignKeys);
    var hasLinks = link.counted
      ? link.total > 0 || link.rows > 0
      : link.rows !== 0;
    if (hasLinks) {
      links.push(link);
    }
  });
  // Junction tables that the m2m extra does not list: relationships hidden
  // by the m2m configuration, or all of them when the m2m extra could not
  // be worked out (m2m_error). foreign_key_details says which they are.
  foreignKeys.forEach(function (item) {
    var key = item.other_table + "\u0000" + item.other_column;
    if (!item.junction || !item.m2m || junctionColumns[key]) {
      return;
    }
    if (!m2mLinksEditableByDefault(item.junction_kind) && !item.can_remove) {
      // As above: listed with the other references
      return;
    }
    junctionColumns[key] = true;
    if (item.count !== 0) {
      links.push(rowDeleteReferenceLink(item));
    }
  });
  var others = foreignKeys
    .filter(function (item) {
      return (
        !junctionColumns[item.other_table + "\u0000" + item.other_column] &&
        item.count !== 0
      );
    })
    .map(rowDeleteOtherReference);
  return {
    links: links,
    // Through plain junction tables and junction tables with extra columns:
    // deleted with the row by default
    removable: links.filter(function (link) {
      return link.canRemove && link.editableByDefault;
    }),
    // Through configured junction tables whose rows hold their own data:
    // only deleted if asked
    removableData: links.filter(function (link) {
      return link.canRemove && !link.editableByDefault;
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

// One relationship of rowDeleteReferencesFromJson(): the m2m entry, with
// the rowDeleteForeignKeys() item for its junction table's foreign key to
// the row
function rowDeleteM2MLink(name, relation, editableByDefault, foreignKeys) {
  var reference = foreignKeys.find(function (item) {
    return (
      item.other_table === relation.junction &&
      item.other_column === relation.near_column
    );
  });
  var entry = relation.rows ? Object.values(relation.rows)[0] : null;
  var counted = !!entry && !relation.timed_out && !relation.error;
  return {
    name: name,
    label: relation.label,
    table: relation.table,
    column: relation.column,
    junction: relation.junction,
    canRemove: !!relation.can_remove,
    editableByDefault: editableByDefault,
    extraColumns: (relation.extra_columns || []).map(function (column) {
      return column.name;
    }),
    counted: counted,
    total: counted ? entry.total : null,
    totalCapped: counted && !!entry.total_capped,
    // Junction rows, which is what deleting the links deletes
    rows: reference && reference.count !== null ? reference.count : null,
    rowsCapped: !!(reference && reference.count_capped),
    // False if a pair of rows can be linked more than once: there can then
    // be more junction rows than related rows
    uniquePair: !!relation.unique_pair,
    // /db/junction?near_column=value, the rows that point at this row
    referenceUrl: reference ? reference.link : null,
    nearColumn: relation.near_column,
    // "reviews.movie_id": the clear_references name, to keep the junction
    // rows and set their foreign key to null instead
    reference: reference && reference.reference ? reference.reference : null,
    canClear: !!(reference && reference.can_clear && reference.reference),
    onDelete: reference ? reference.on_delete || null : null,
  };
}

// A relationship of rowDeleteReferencesFromJson() known only from its
// rowDeleteForeignKeys() item, which counts its junction rows rather than the
// related rows
function rowDeleteReferenceLink(item) {
  var counted = item.count !== null && item.count !== undefined;
  return {
    name: item.m2m,
    label: item.m2m_table,
    table: item.m2m_table,
    column: item.m2m_column,
    junction: item.other_table,
    canRemove: !!item.can_remove,
    editableByDefault: m2mLinksEditableByDefault(item.junction_kind),
    extraColumns: [],
    counted: counted,
    total: counted ? item.count : null,
    totalCapped: counted && !!item.count_capped,
    rows: counted ? item.count : null,
    rowsCapped: !!item.count_capped,
    referenceUrl: item.link || null,
    nearColumn: item.other_column,
    reference: item.reference || null,
    canClear: !!(item.can_clear && item.reference),
    onDelete: item.on_delete || null,
  };
}

// A rowDeleteForeignKeys() item that is not one of the junction tables
function rowDeleteOtherReference(item) {
  return {
    table: item.other_table,
    column: item.other_column,
    reference: item.reference || null,
    canClear: !!(item.can_clear && item.reference),
    cannotClearReason: item.cannot_clear_reason || null,
    // The server could not work out which tables are junction tables, so
    // this could be one, whose rows would be left with a null key
    junctionUnknown: !!item.junction_unknown,
    count: item.count,
    countCapped: !!item.count_capped,
    url: item.link,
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
    } else if (link.counted && !link.totalCapped && link.uniquePair) {
      // The junction rows were not counted, but with one junction row for
      // each related row the count of related rows is the same number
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
  var list = _E("ul", { class: "row-delete-list " + className });
  items.forEach(function (item) {
    var li = _E("li");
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
  var p = _E("p", { class: className, text: text });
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
      var code = _E("code", { text: part.code });
      element.appendChild(code);
    } else if (part.strong !== undefined) {
      var strong = _E("strong", { text: part.strong });
      element.appendChild(strong);
    }
  });
  return element;
}

function renderRowDeleteReferences(state, references) {
  var box = state.referencesBox;
  resetRowDeleteReferences(state);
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
  renderRowDeleteReferenceLists(box, references, removable);
  renderRowDeleteReferenceOptions(state, references);
}

// Empties the references box and the options under it
function resetRowDeleteReferences(state) {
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
}

// What links to the row, in the references box: removable is
// references.removable followed by references.removableData
function renderRowDeleteReferenceLists(box, references, removable) {
  if (removable.length) {
    // One line, "Linked to 19 rows via 6 tables", that opens to a line per
    // relationship. What can be deleted is in the options below it.
    var details = _E("details", { class: "row-delete-linked" });
    var summary = _E("summary", {
      class: "row-delete-linked-summary",
      text: rowDeleteLinkedSummaryText(removable),
    });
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
}

// The checkboxes and choices under the references, and the intro above them
function renderRowDeleteReferenceOptions(state, references) {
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
  var a = _E("a", { href: warning.url });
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

// A checkbox for rows that reference the row through a column that can be
// set to null: "Clear user_id in 4 reviews rows". Ticked, unless the server
// could not tell whether the table is a junction table
function appendRowDeleteClearOption(state, item, index, tableName) {
  var option = _E("div", {
    class: "row-delete-links-option row-delete-clear-option",
  });
  var noteId = "row-delete-clear-note-" + index;
  var label = _E("label", { class: "row-delete-links-choice" });
  var checkbox = _E("input", {
    type: "checkbox",
    class: "row-delete-clear-checkbox",
    checked: !item.junctionUnknown,
    value: item.reference,
    attrs: { "aria-describedby": "row-delete-options-intro " + noteId },
  });
  label.appendChild(checkbox);
  var known = item.count !== null && !item.countCapped;
  var one = known && item.count === 1;
  label.appendChild(
    rowDeleteAppendParts(_E("span"), [
      "Clear ",
      { code: item.column },
      known
        ? " in " + rowDeleteRowsText(item.count, false, item.table)
        : " in all " + item.table + " rows that reference it",
    ]),
  );
  option.appendChild(label);
  var note = _E("p", {
    class: "row-delete-links-note",
    id: noteId,
    text: one
      ? "The row is kept, but will no longer say which " +
        tableName +
        " row it belonged to."
      : "The rows are kept, but will no longer say which " +
        tableName +
        " row they belonged to.",
  });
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
  var fieldset = _E("fieldset", {
    class: "row-delete-links-option row-delete-data-option",
  });
  var legend = _E("legend", { class: "row-delete-data-legend" });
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
    var label = _E("label", {
      class: "row-delete-links-choice row-delete-radio-choice",
    });
    var input = _E("input", {
      type: "radio",
      name: name,
      value: choice[0],
      checked: choice[0] === selected,
    });
    label.appendChild(input);
    label.appendChild(rowDeleteAppendParts(_E("span"), choice[1]));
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

// The JSON body to send, {delete_m2m, clear_references}, or null to send
// no body: always null until the references have loaded
function rowDeleteBodyToSend(state) {
  var references = state.references;
  if (!references || !references.removable) {
    return null;
  }
  var deleteM2M = [];
  var clearReferences = [];
  if (!state.linksOption.hidden && state.linksCheckbox.checked) {
    references.removable.forEach(function (link) {
      deleteM2M.push(link.name);
    });
  }
  state.dataGroups.forEach(function (group) {
    var choice = rowDeleteDataChoice(group);
    if (choice === "delete") {
      deleteM2M.push(group.link.name);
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
  if (deleteM2M.length) {
    body = { delete_m2m: deleteM2M };
  }
  if (clearReferences.length) {
    body = body || {};
    body.clear_references = clearReferences;
  }
  return body;
}

// " and 20 links", from the delete response's m2m_deleted
function rowDeleteM2MDeletedText(m2mDeleted) {
  if (!m2mDeleted) {
    return "";
  }
  var total = Object.values(m2mDeleted).reduce(function (sum, count) {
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

// Called by ds-module.js when a row's Delete button is clicked
export default function (button) {
  openRowDeleteDialog(button, datasetteManager());
}
