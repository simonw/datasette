// The many-to-many link editor shown in the insert row and edit row
// dialogs, and the code that connects it to them. Needs edit-tools.js and
// edit-tools-rows.js; see the notes in edit-tools.js.

// Many-to-many link editor
//
// Used for each editable many-to-many relationship in the row edit and
// insert dialogs. It only ever works in deltas: the
// current links are shown a page at a time, and Save sends the staged
// changes with the row, as the m2m key of the row update or insert request,
// {"<name>": {"add", "update", "remove"}}, so they are saved together.

// Defines the <datasette-autocomplete> element this uses
import "datasette/autocomplete.js";
import {
  _E,
  m2mFetchJson,
  m2mJoinNames,
  m2mNumberText,
  m2mSentence,
  rowMutationRequestError,
  tildeEncode,
} from "datasette/edit-tools.js";
import {
  createRowEditField,
  encodeKeyValue,
  rowDialogContextFromPage,
  rowEditControlValueKind,
  rowEditValuesMatch,
  valueFromRowEditControl,
} from "datasette/edit-tools-rows.js";

var M2M_EDITOR_PAGE_SIZE = 50;

// The row update and insert APIs accept at most this many add, update and
// remove items in all, across every relationship, in one request. The same
// as M2M_MAX_WRITE_ITEMS in datasette/views/m2m_write.py, which also limits
// the link API: change both together
var M2M_MAX_REQUEST_ITEMS = 1000;

var m2mEditorCount = 0;

function m2mValueKey(value) {
  return JSON.stringify(value);
}

// The key of a chip: its value, or {"create": label} for a new row of the
// other table, which has no value yet. Another link to a row that is linked
// already, where a pair of rows can be linked more than once, has a key of
// its own: {"another": n, "value": value}
function m2mItemKey(item) {
  if (item.create !== undefined) {
    return m2mValueKey({ create: item.create });
  }
  return item.another
    ? m2mValueKey({ another: item.another, value: item.value })
    : m2mValueKey(item.value);
}

// The parts of a label template such as "{app_label}: {model}", as
// {column: name} and {text: literal} objects. {{ and }} are literal braces.
// The server has already checked the template, see datasette/labels.py
function m2mLabelTemplateParts(template) {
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
      if (text) {
        parts.push({ text: text });
        text = "";
      }
      parts.push({ column: template.slice(i + 1, end) });
      i = end + 1;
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

// The columns of the other table that its label uses
function m2mLabelColumns(relation) {
  if (relation.label_template) {
    return m2mLabelTemplateParts(relation.label_template)
      .filter(function (part) {
        return part.column !== undefined;
      })
      .map(function (part) {
        return part.column;
      });
  }
  return relation.label_column ? [relation.label_column] : [];
}

function m2mLabelValueText(value) {
  if (value === null || typeof value === "undefined") {
    return "";
  }
  if (typeof value === "object" && value.$base64) {
    // Binary, as "binary 0102" like the server's labels
    var bytes = atob(value.encoded);
    var hex = "";
    for (var i = 0; i < bytes.length; i++) {
      hex += bytes.charCodeAt(i).toString(16).padStart(2, "0");
    }
    return "binary " + hex;
  }
  return String(value);
}

// The label of a row of the other table, from its label column or label
// template, or null if it has none
function m2mRowLabel(relation, row) {
  if (relation.label_template) {
    var parts = m2mLabelTemplateParts(relation.label_template);
    var empty = parts.every(function (part) {
      return (
        part.column === undefined || m2mLabelValueText(row[part.column]) === ""
      );
    });
    if (empty) {
      return null;
    }
    return parts
      .map(function (part) {
        return part.column === undefined
          ? part.text
          : m2mLabelValueText(row[part.column]);
      })
      .join("");
  }
  return relation.label_column ? row[relation.label_column] : null;
}

function m2mDisplayLabel(label, value) {
  if (label === null || typeof label === "undefined" || label === "") {
    return String(value);
  }
  return String(label);
}

function m2mOtherTableUrl(relation, entry) {
  if (relation.autocomplete_url) {
    return relation.autocomplete_url.replace(/\/-\/autocomplete\/?$/, "");
  }
  if (entry && entry.url) {
    return entry.url.split("?")[0];
  }
  return null;
}

function m2mOtherRowUrl(editor, value) {
  if (!editor.relation.other_column_is_pk || !editor.otherTableUrl) {
    return null;
  }
  var bit = encodeKeyValue(value, false);
  return bit === null ? null : editor.otherTableUrl + "/" + bit;
}

function m2mPluralize(count, singular, plural) {
  return count === 1 ? singular : plural;
}

// Extra columns: the junction table's columns other than its two foreign
// keys, such as a role. Each item carries their values as throughRows, a
// list with one object per junction row (normally exactly one), and
// junctionRows, the number of junction rows the link stands for, with
// junctionRowsMore if there are more than that.

// Longest value shown in a chip, and in the message about a removal
var M2M_CHIP_VALUE_LENGTH = 28;

var M2M_MESSAGE_VALUE_LENGTH = 80;

function m2mTruncate(text, max) {
  text = String(text).replace(/\s+/g, " ").trim();
  return text.length > max ? text.slice(0, max - 1).trimEnd() + "…" : text;
}

function m2mNormalizeThrough(through, junctionRows) {
  var rows = [];
  if (Array.isArray(through)) {
    rows = through.filter(function (row) {
      return row && typeof row === "object";
    });
  } else if (through && typeof through === "object") {
    rows = [through];
  }
  return {
    throughRows: rows,
    junctionRows:
      typeof junctionRows === "number" ? junctionRows : rows.length || 1,
  };
}

// [{name, value}] for the non-null extra column values of one junction row
function m2mExtraValues(editor, row) {
  var values = [];
  (editor.extraColumns || []).forEach(function (column) {
    if (!row || !Object.prototype.hasOwnProperty.call(row, column.name)) {
      return;
    }
    var value = row[column.name];
    if (value === null || typeof value === "undefined" || value === "") {
      return;
    }
    values.push({
      name: column.name,
      value: String(value),
      // Numbers mean little without their column name: "stars: 4"
      named: typeof value === "number",
    });
  });
  return values;
}

function m2mItemHasExtraData(editor, item) {
  return (item.throughRows || []).some(function (row) {
    return m2mExtraValues(editor, row).length > 0;
  });
}

function m2mExtraValuesText(values, max) {
  return values
    .map(function (bit) {
      return bit.name + ": " + (max ? m2mTruncate(bit.value, max) : bit.value);
    })
    .join(", ");
}

// The extra column values a chip shows: what is in the database, with any
// staged edit applied, or the values set for a new link
function m2mItemShownValues(editor, item, kind) {
  if (kind === "new") {
    var add = m2mStagedGet(editor, "add", m2mItemKey(item));
    return (add && add.through) || {};
  }
  var values = Object.assign({}, (item.throughRows || [])[0] || {});
  var edit =
    kind === "edited"
      ? m2mStagedGet(editor, "update", m2mValueKey(item.value))
      : null;
  return edit ? Object.assign(values, edit.through) : values;
}

// "2", or "10+" when there are more junction rows than were fetched
function m2mJunctionRowsText(item) {
  return m2mNumberText(item.junctionRows) + (item.junctionRowsMore ? "+" : "");
}

// Shown in the chip after the label: "Lead", "Editor · Editorial", or
// "2 rows" for a link that stands for more than one junction row
function m2mChipExtraText(editor, item, kind) {
  if (item.junctionRows > 1) {
    return m2mJunctionRowsText(item) + " rows";
  }
  return m2mExtraValues(editor, m2mItemShownValues(editor, item, kind))
    .map(function (bit) {
      var value = m2mTruncate(bit.value, M2M_CHIP_VALUE_LENGTH);
      return bit.named ? bit.name + ": " + value : value;
    })
    .join(" · ");
}

// Every extra column value, for the chip's tooltip and description
function m2mExtraDescription(editor, item, max, kind) {
  var rows = item.throughRows || [];
  if (kind === "new" || kind === "edited") {
    rows = [m2mItemShownValues(editor, item, kind)];
  }
  if (item.junctionRows > 1) {
    var lines = [
      m2mJunctionRowsText(item) + " " + editor.relation.junction + " rows:",
    ];
    rows.forEach(function (row, index) {
      var text = m2mExtraValuesText(m2mExtraValues(editor, row), max);
      lines.push(index + 1 + ". " + (text || "no values"));
    });
    if (item.junctionRowsMore) {
      lines.push("and more");
    } else if (rows.length < item.junctionRows) {
      lines.push(
        "and " + m2mNumberText(item.junctionRows - rows.length) + " more",
      );
    }
    return lines.join("\n");
  }
  return m2mExtraValuesText(m2mExtraValues(editor, rows[0]), max);
}

// ", deleting role: Lead" - what a removal deletes along with the link
function m2mRemovalDetail(editor, item) {
  var rows = item.throughRows || [];
  if (item.junctionRows > 1) {
    var text =
      ", deleting " +
      m2mJunctionRowsText(item) +
      " " +
      editor.relation.junction +
      " rows";
    var parts = rows.map(function (row, index) {
      return (
        "(" +
        (index + 1) +
        ") " +
        (m2mExtraValuesText(
          m2mExtraValues(editor, row),
          M2M_MESSAGE_VALUE_LENGTH,
        ) || "no values")
      );
    });
    if (m2mItemHasExtraData(editor, item)) {
      text +=
        (rows.length < item.junctionRows || item.junctionRowsMore
          ? ", including "
          : ": ") + parts.join(" ");
    }
    return text;
  }
  var values = m2mExtraValues(editor, rows[0]);
  if (!values.length) {
    return "";
  }
  return ", deleting " + m2mExtraValuesText(values, M2M_MESSAGE_VALUE_LENGTH);
}

// "New links are saved with role empty."
function m2mNewLinksNote(editor) {
  var empty = [];
  var defaults = [];
  (editor.extraColumns || []).forEach(function (column) {
    (column.has_default ? defaults : empty).push(column.name);
  });
  var bits = [];
  if (empty.length) {
    bits.push(m2mJoinNames(empty) + " empty");
  }
  if (defaults.length) {
    bits.push(
      m2mJoinNames(defaults) +
        " set to " +
        m2mPluralize(defaults.length, "its default", "their defaults"),
    );
  }
  return bits.length
    ? "New links are saved with " + bits.join(" and ") + "."
    : "";
}

// "the movie_crew table", linking to it
function m2mJunctionTableLink(editor) {
  var junctionUrl = m2mJunctionTableUrl(editor);
  var link = _E(junctionUrl ? "a" : "span");
  if (junctionUrl) {
    link.href = junctionUrl;
    link.target = "_blank";
    link.rel = "noopener noreferrer";
  }
  link.textContent = "the " + editor.relation.junction + " table";
  return link;
}

function m2mJunctionTableUrl(editor) {
  if (!editor.otherTableUrl) {
    return null;
  }
  return editor.otherTableUrl.replace(
    /\/[^/]*$/,
    "/" + tildeEncode(editor.relation.junction),
  );
}

// /db/other.json?_m2m.junction=key&... for the rows linked to this row
function m2mLinkedRowsUrl(editor, options) {
  options = options || {};
  var url = m2mEditorContext(editor).resolveUrl(editor.entryUrl);
  url.pathname = url.pathname.replace(/\/$/, "") + ".json";
  var relation = editor.relation;
  var otherColumn = relation.other_column;
  url.searchParams.set("_shape", "objects");
  url.searchParams.set("_size", String(options.size || M2M_EDITOR_PAGE_SIZE));
  url.searchParams.set("_sort_desc", otherColumn);
  url.searchParams.append("_col", otherColumn);
  m2mLabelColumns(relation).forEach(function (column) {
    if (column !== otherColumn) {
      url.searchParams.append("_col", column);
    }
  });
  ["_nocount", "_nofacet", "_nosuggest"].forEach(function (key) {
    url.searchParams.set(key, "1");
  });
  if (editor.extraColumns.length && !options.values) {
    // The junction rows with their extra column values, keyed by row path,
    // and the path of each row
    url.searchParams.set("_extra", "m2m_through,row_paths");
  }
  if (options.filter) {
    // A label template combines several columns, which one filter cannot
    // search, so the key is searched instead
    url.searchParams.set(
      (relation.label_column || otherColumn) + "__contains",
      options.filter,
    );
  }
  if (options.before !== undefined) {
    // Keyset paging that continues from the items the server rendered,
    // which are ordered by the far key, descending
    url.searchParams.set(otherColumn + "__lt", String(options.before));
  }
  if (options.values) {
    url.searchParams.set(otherColumn + "__in", JSON.stringify(options.values));
  }
  if (options.next) {
    url.searchParams.set("_next", options.next);
  }
  return url.toString();
}

// A page of linked rows, as items. If the junction rows with their extra
// column values could not be read (m2m_through_error) there are no through
// values, so the page is an error rather than chips without them
async function m2mFetchLinkedRows(editor, options) {
  var data = await m2mFetchJson(m2mLinkedRowsUrl(editor, options));
  if (data && data.m2m_through_error) {
    throw new Error(data.m2m_through_error);
  }
  var through = (data.m2m_through && data.m2m_through.rows) || {};
  var paths = data.row_paths || [];
  return {
    next: data.next || null,
    items: (data.rows || []).map(function (row, index) {
      return m2mItemFromTableRow(editor, row, through[paths[index]] || null);
    }),
  };
}

// A row of the other table, with its entry in the m2m_through extra: the
// links to the junction rows, each with its extra column values as through
function m2mItemFromTableRow(editor, row, entry) {
  var relation = editor.relation;
  var value = row[relation.other_column];
  var through = m2mNormalizeThrough(
    ((entry && entry.links) || []).map(function (link) {
      return link.through;
    }),
  );
  return {
    value: value,
    label: m2mDisplayLabel(m2mRowLabel(relation, row), value),
    url: m2mOtherRowUrl(editor, value),
    throughRows: through.throughRows,
    junctionRows: through.junctionRows,
    // Only the first 10 junction rows of a pair are read
    junctionRowsMore: !!(entry && entry.links_truncated),
  };
}

// An item of the m2m extra, with one entry in links for each junction row.
// Links have their extra column values as through, when there are any
function m2mItemFromEntry(item) {
  var through = m2mNormalizeThrough(
    (item.links || []).map(function (link) {
      return link.through;
    }),
  );
  return {
    value: item.value,
    label: m2mDisplayLabel(item.label, item.value),
    url: item.url || null,
    throughRows: through.throughRows,
    junctionRows: through.junctionRows,
    junctionRowsMore: !!item.links_truncated,
  };
}

// Staged changes
//
// Everything Save will send is one ordered map, editor.staged, of entries
// {kind, key, item, through, unconfirmed}:
//
// - kind "add": a link to an existing row of the other table, "create": a
//   link to a new row of it, made from a label, "update": new values for a
//   linked row's extra columns, "remove": a link to delete
// - key: the chip's key, see m2mItemKey()
// - item: the chip's item (for "update" and "remove", the linked item;
//   for "update", null if the link was no longer loaded when its form was
//   applied)
// - through: the extra column values to set, for "add", "create" and
//   "update"
// - unconfirmed: for "add" and "create", true until the link's extra
//   columns form is first confirmed
//
// A link can have both an "update" and a "remove": the removal wins, and
// undoing it brings the edit back. The map's order is the order things were
// staged in, which is the order of the chips and of the request's lists.

// The request list an entry of this kind goes in: "add", "update" or
// "remove". "add" and "create" share it, and an id, as a chip can only be
// one of them.
function m2mStagedList(kind) {
  return kind === "create" ? "add" : kind;
}

function m2mStagedId(kind, key) {
  return m2mStagedList(kind) + " " + key;
}

// The entry of this kind for key, or null. "add" also finds "create".
function m2mStagedGet(editor, kind, key) {
  return editor.staged.get(m2mStagedId(kind, key)) || null;
}

// Stages entry. One replacing an entry keeps its place, like Map.set().
function m2mStagedPut(editor, entry) {
  editor.staged.set(m2mStagedId(entry.kind, entry.key), entry);
  if ((entry.kind === "remove" || entry.kind === "update") && entry.item) {
    // Links the filter or paging would not show are shown anyway while
    // staged, in the order they were first staged. Like the staged map,
    // setting an existing key keeps its place.
    editor.stagedLinks.set(entry.key, entry.item);
  }
  return entry;
}

function m2mStagedDelete(editor, kind, key) {
  editor.staged.delete(m2mStagedId(kind, key));
}

// The staged entries, in order, that Save will send: an "update" of a link
// that will be removed is left out
function m2mStagedEntries(editor) {
  var entries = [];
  editor.staged.forEach(function (entry) {
    if (entry.kind !== "update" || !m2mStagedGet(editor, "remove", entry.key)) {
      entries.push(entry);
    }
  });
  return entries;
}

// Stages a new link to item: an existing row of the other table, or a new
// one when item.create is its label
function m2mStageAdd(editor, item, unconfirmed) {
  return m2mStagedPut(editor, {
    kind: item.create !== undefined ? "create" : "add",
    key: m2mItemKey(item),
    item: item,
    through: {},
    unconfirmed: !!unconfirmed,
  });
}

// The staged new links, in order
function m2mStagedAdds(editor) {
  return m2mStagedEntries(editor).filter(function (entry) {
    return entry.kind === "add" || entry.kind === "create";
  });
}

// {add, remove, update}: how many items of each list Save will send
function m2mStagedCounts(editor) {
  var counts = { add: 0, remove: 0, update: 0 };
  m2mStagedEntries(editor).forEach(function (entry) {
    counts[m2mStagedList(entry.kind)] += 1;
  });
  return counts;
}

function m2mEditorHasChanges(editor) {
  return m2mStagedEntries(editor).length > 0;
}

// One staged entry as an item of the write API's add, update or remove list
function m2mStagedRequestItem(editor, entry) {
  var through = entry.through || {};
  var hasThrough = Object.keys(through).length > 0;
  if (entry.kind === "remove") {
    return entry.item.value;
  }
  if (entry.kind === "update") {
    return { value: JSON.parse(entry.key), through: through };
  }
  if (entry.kind === "create") {
    // A new row of the other table, created from its label
    var create = {};
    create[editor.relation.create_label_column] = entry.item.create;
    return hasThrough
      ? { create: create, through: through }
      : { create: create };
  }
  return hasThrough
    ? { value: entry.item.value, through: through }
    : entry.item.value;
}

// The staged changes as the write API's lists, each in the order staged
function m2mEditorDelta(editor) {
  var delta = { add: [], remove: [], update: [] };
  m2mStagedEntries(editor).forEach(function (entry) {
    delta[m2mStagedList(entry.kind)].push(m2mStagedRequestItem(editor, entry));
  });
  return delta;
}

function m2mEditorSetMessage(editor, message, isError, isDeletion) {
  editor.message.textContent = message || "";
  editor.message.hidden = !message;
  editor.message.classList.toggle("m2m-editor-message-error", !!isError);
  // Saving will delete extra column values along with the link
  editor.message.classList.toggle("m2m-editor-message-deletes", !!isDeletion);
}

function m2mEditorSummaryText(editor) {
  var tableName = editor.relation.table;
  var bits = [];
  var total = editor.total;
  var counts = m2mStagedCounts(editor);
  if (!total && !counts.add) {
    bits.push(editor.insertMode ? "No links yet" : "Nothing linked yet");
  } else if (total) {
    bits.push(
      m2mNumberText(total) + (editor.totalCapped ? "+" : "") + " linked",
    );
    if (editor.filterText) {
      bits.push(
        m2mNumberText(editor.filterItems ? editor.filterItems.length : 0) +
          (editor.filterHasMore ? "+" : "") +
          " " +
          m2mPluralize(
            editor.filterItems ? editor.filterItems.length : 0,
            "match",
            "matches",
          ),
      );
    } else if (editor.loaded.length < total) {
      bits.push("showing " + m2mNumberText(editor.loaded.length));
    }
  }
  var changes = [];
  if (counts.add) {
    changes.push(counts.add + " to add");
  }
  if (counts.remove) {
    changes.push(counts.remove + " to remove");
  }
  if (counts.update) {
    changes.push(counts.update + " to change");
  }
  if (changes.length) {
    bits.push(changes.join(", "));
  }
  if (!bits.length) {
    bits.push(tableName);
  }
  return bits.join(" · ");
}

// Text for an edit button: "Edit role for Ada", "Edit job, department and
// credited for Grace"
function m2mEditLabel(editor, label) {
  return (
    "Edit " +
    m2mJoinNames(
      editor.extraColumns.map(function (column) {
        return column.name;
      }),
    ) +
    " for " +
    label
  );
}

// kind is "linked", "edited" (linked, with staged changes to its extra
// columns), "new" or "removed"
function m2mCreateChip(editor, item, kind) {
  var key = m2mItemKey(item);
  var label = m2mDisplayLabel(item.label, item.value);
  var chip = _E("li", { class: "m2m-chip" });
  if (kind !== "linked") {
    chip.classList.add("m2m-chip-" + kind);
  }
  if (editor.form && editor.form.key === key) {
    chip.classList.add("m2m-chip-editing");
  }
  chip.dataset.key = key;

  var editable = m2mChipEditable(editor, kind);
  var describedBy = m2mChipBuildLabel(
    editor,
    chip,
    item,
    kind,
    label,
    editable,
  );

  if (kind !== "linked") {
    var badge = _E("span", { class: "m2m-chip-badge", text: kind });
    chip.appendChild(badge);
  }

  m2mChipActions(editor, item, kind, label, editable).forEach(
    function (action) {
      chip.appendChild(m2mChipBuildButton(editor, action, key, describedBy));
    },
  );
  return chip;
}

// Appends the chip's label (and the hidden description of its extra
// columns) to chip, and returns the id of that description or null
function m2mChipBuildLabel(editor, chip, item, kind, label, editable) {
  // The name links to the related row; the values after it open the form
  var text = _E(kind === "removed" ? "s" : "span", { class: "m2m-chip-label" });
  var name;
  if (item.url && kind !== "removed") {
    name = _E("a", {
      href: item.url,
      target: "_blank",
      rel: "noopener noreferrer",
    });
  } else {
    name = _E("span");
  }
  name.className = "m2m-chip-name";
  name.textContent = label;
  text.appendChild(name);
  var title = label;
  var describedBy = null;
  if (editor.extraColumns.length) {
    var extraText = m2mChipExtraText(editor, item, kind);
    if (extraText) {
      var extra = _E("span", {
        class: "m2m-chip-extra",
        text: " · " + extraText,
      });
      // The description below is read instead
      extra.setAttribute("aria-hidden", "true");
      if (editable) {
        extra.classList.add("m2m-chip-extra-editable");
        extra.dataset.chipAction = "edit";
      }
      text.appendChild(extra);
    }
    var description = m2mExtraDescription(editor, item, null, kind);
    if (description) {
      title += "\n" + description;
      var hidden = _E("span", { class: "m2m-visually-hidden" });
      m2mEditorCount += 1;
      hidden.id = "m2m-chip-extra-" + m2mEditorCount;
      hidden.textContent = description.replace(/\n/g, "; ");
      chip.appendChild(hidden);
      describedBy = hidden.id;
    }
    title += m2mChipStateNote(editor, item, kind);
  }
  if (item.create !== undefined) {
    title += "\n" + m2mCreateNote(editor);
  }
  text.title = title;
  if (describedBy) {
    name.setAttribute("aria-describedby", describedBy);
  }
  chip.appendChild(text);
  return describedBy;
}

// What will happen to a removed, new or edited chip, for its title
function m2mChipStateNote(editor, item, kind) {
  if (kind === "removed") {
    var detail = m2mRemovalDetail(editor, item);
    if (detail) {
      return "\n\n" + m2mSentence("Will be removed when you save" + detail);
    }
  } else if (kind === "new" && !m2mNewLinkEditable(editor)) {
    return "\n" + m2mNewLinksNote(editor);
  } else if (kind === "edited") {
    return "\n\nChanged, will be saved when you save.";
  }
  return "";
}

// The buttons a chip offers, in order
function m2mChipActions(editor, item, kind, label, editable) {
  var actions = [];
  if (editable) {
    actions.push({
      name: "edit",
      text: "✎",
      label: m2mEditLabel(editor, label),
    });
  }
  if (kind === "edited") {
    actions.push({
      name: "unedit",
      text: "↺",
      label: "Undo changes to " + label,
    });
  }
  if (kind === "new") {
    actions.push({
      name: "unadd",
      text: "×",
      label:
        (item.create !== undefined ? "Don't create " : "Don't add ") + label,
    });
  } else if (kind === "removed") {
    actions.push({ name: "undo", text: "↺", label: "Undo removing " + label });
  } else if (editor.canRemove) {
    actions.push({ name: "remove", text: "×", label: "Remove " + label });
  }
  return actions;
}

function m2mChipBuildButton(editor, action, key, describedBy) {
  var button = _E("button", {
    type: "button",
    class: "m2m-chip-button m2m-chip-" + action.name,
    dataset: { chipAction: action.name },
    attrs: { "aria-label": action.label },
    title: action.label,
  });
  if (describedBy) {
    button.setAttribute("aria-describedby", describedBy);
  }
  if (action.name === "edit") {
    button.setAttribute(
      "aria-expanded",
      editor.form && editor.form.key === key ? "true" : "false",
    );
  }
  var glyph = _E("span", {
    attrs: { "aria-hidden": "true" },
    text: action.text,
  });
  button.appendChild(glyph);
  return button;
}

function m2mEditorVisibleItems(editor) {
  return editor.filterText ? editor.filterItems || [] : editor.loaded;
}

function m2mEditorRender(editor, focus) {
  var list = editor.chips;
  m2mEditorRenderChips(editor, list);
  m2mEditorRenderControls(editor);
  if (editor.busy) {
    // Chips rendered while saving, such as by a late response
    m2mEditorDisableControls(editor);
  }

  if (focus) {
    m2mEditorRenderFocus(editor, list, focus);
  }
}

// The chips to show, in order, as {item, kind}: the new links, then the
// links with a staged removal or edit that the filter or paging would not
// show, then the visible links. Every staged change is shown, whatever the
// filter, so everything Save will send is in view and the summary matches
// the chips.
function m2mEditorChipRows(editor) {
  var rows = m2mStagedAdds(editor).map(function (entry) {
    return { item: entry.item, kind: "new" };
  });
  var visible = m2mEditorVisibleItems(editor);
  var shown = new Set(
    visible.map(function (item) {
      return m2mValueKey(item.value);
    }),
  );
  var links = [];
  editor.stagedLinks.forEach(function (item, key) {
    if (
      !shown.has(key) &&
      (m2mStagedGet(editor, "remove", key) ||
        m2mStagedGet(editor, "update", key))
    ) {
      links.push(item);
    }
  });
  links.concat(visible).forEach(function (item) {
    rows.push({ item: item, kind: m2mLinkKind(editor, item) });
  });
  return rows;
}

// "removed", "edited" or "linked". A staged removal wins over a staged
// edit, which comes back on undo.
function m2mLinkKind(editor, item) {
  var key = m2mValueKey(item.value);
  if (m2mStagedGet(editor, "remove", key)) {
    return "removed";
  }
  return m2mStagedGet(editor, "update", key) ? "edited" : "linked";
}

// Fills the list with a chip for every staged and visible link, and the
// open form, if any
function m2mEditorRenderChips(editor, list) {
  list.textContent = "";
  m2mEditorChipRows(editor).forEach(function (row) {
    list.appendChild(m2mCreateChip(editor, row.item, row.kind));
  });
  if (editor.form) {
    // The form for one link goes directly after its chip
    var formChip = null;
    list.querySelectorAll(".m2m-chip").forEach(function (chip) {
      if (chip.dataset.key === editor.form.key) {
        formChip = chip;
      }
    });
    list.insertBefore(
      editor.form.element,
      formChip ? formChip.nextSibling : list.firstChild,
    );
  }
  list.hidden = !list.children.length;
}

// The more button, filter box, summary and note below the chips
function m2mEditorRenderControls(editor) {
  var hasMore = editor.filterText ? editor.filterHasMore : editor.hasMore;
  editor.moreButton.hidden = !hasMore;
  editor.moreButton.disabled = editor.isLoadingMore;
  editor.moreButton.textContent = editor.isLoadingMore
    ? "Loading..."
    : "Show " + M2M_EDITOR_PAGE_SIZE + " more";
  if (editor.filterWrap) {
    editor.filterWrap.hidden = !editor.showFilter;
  }
  editor.summary.textContent = m2mEditorSummaryText(editor);
  if (editor.newLinksNote) {
    editor.newLinksNote.hidden = !m2mStagedCounts(editor).add;
  }
}

// focus: {key, action} for a chip's button, or {index} for the nth chip
function m2mEditorRenderFocus(editor, list, focus) {
  var target = null;
  if (focus.key) {
    list.querySelectorAll(".m2m-chip").forEach(function (chip) {
      if (!target && chip.dataset.key === focus.key) {
        target =
          (focus.action &&
            chip.querySelector(
              '.m2m-chip-button[data-chip-action="' + focus.action + '"]',
            )) ||
          chip.querySelector(".m2m-chip-button:not(.m2m-chip-edit)") ||
          chip.querySelector(".m2m-chip-button");
      }
    });
  }
  if (!target && typeof focus.index === "number") {
    var buttons = list.querySelectorAll(
      ".m2m-chip > .m2m-chip-button:not(.m2m-chip-edit)",
    );
    target =
      buttons[Math.min(focus.index, buttons.length - 1)] ||
      editor.input ||
      null;
  }
  if (target) {
    target.focus();
  }
}

// Disables every control of the editor while the row is being saved, or
// enables them again
function m2mEditorSetBusy(editor, busy) {
  editor.busy = !!busy;
  editor.element.classList.toggle("m2m-editor-busy", editor.busy);
  editor.element.setAttribute("aria-busy", editor.busy ? "true" : "false");
  if (editor.busy) {
    m2mEditorDisableControls(editor);
  } else {
    editor.element
      .querySelectorAll("[data-m2m-busy-disabled]")
      .forEach(function (control) {
        control.disabled = false;
        control.removeAttribute("data-m2m-busy-disabled");
      });
    // Controls that are disabled for reasons of their own get them back
    m2mEditorRender(editor);
  }
}

function m2mEditorDisableControls(editor) {
  editor.element
    .querySelectorAll("button, input, select, textarea")
    .forEach(function (control) {
      if (!control.disabled) {
        control.disabled = true;
        control.setAttribute("data-m2m-busy-disabled", "");
      }
    });
}

function m2mEditorChanged(editor) {
  if (editor.onChange) {
    editor.onChange(editor);
  }
}

function m2mEditorChipIndex(editor, chip) {
  if (!chip) {
    return 0;
  }
  return Array.prototype.indexOf.call(
    editor.chips.querySelectorAll(".m2m-chip"),
    chip,
  );
}

function m2mEditorFindItem(editor, key) {
  var items = editor.loaded.concat(editor.filterItems || []);
  for (var i = 0; i < items.length; i += 1) {
    if (m2mValueKey(items[i].value) === key) {
      return items[i];
    }
  }
  // A link that the filter or paging no longer shows, staged to be
  // removed or changed at some point
  return editor.stagedLinks.get(key) || null;
}

function m2mEditorHandleChipAction(editor, button) {
  var chip = button.closest(".m2m-chip");
  var key = chip.dataset.key;
  var action = button.dataset.chipAction;
  var index = m2mEditorChipIndex(editor, chip);
  if (action === "edit") {
    m2mEditorOpenForm(editor, key);
    return;
  }
  if (editor.form && editor.form.key === key) {
    m2mEditorCloseForm(editor);
  }
  if (action === "unedit") {
    var editedItem = m2mEditorFindItem(editor, key);
    m2mStagedDelete(editor, "update", key);
    m2mEditorSetMessage(
      editor,
      "Changes to " + (editedItem ? editedItem.label : "it") + " undone.",
    );
    m2mEditorRender(editor, { key: key });
  } else if (action === "unadd") {
    var added = m2mStagedGet(editor, "add", key);
    m2mStagedDelete(editor, "add", key);
    m2mEditorSetMessage(
      editor,
      (added ? added.item.label : "It") + " will not be added.",
    );
    m2mEditorRender(editor, { index: index });
  } else if (action === "remove") {
    var item = m2mEditorFindItem(editor, key);
    if (!item) {
      return;
    }
    m2mStagedPut(editor, { kind: "remove", key: key, item: item });
    m2mEditorSetMessage(
      editor,
      m2mSentence(
        item.label +
          " will be removed when you save" +
          m2mRemovalDetail(editor, item),
      ),
      false,
      !!m2mRemovalDetail(editor, item),
    );
    m2mEditorRender(editor, { key: key });
  } else if (action === "undo") {
    var removed = m2mStagedGet(editor, "remove", key);
    m2mStagedDelete(editor, "remove", key);
    m2mEditorSetMessage(
      editor,
      (removed ? removed.item.label : "It") + " will stay linked.",
    );
    m2mEditorRender(editor, { key: key });
  }
  m2mEditorChanged(editor);
}

function m2mEditorFlashChip(editor, key) {
  editor.chips.querySelectorAll(".m2m-chip").forEach(function (chip) {
    if (chip.dataset.key === key) {
      chip.classList.remove("m2m-chip-flash");
      // Restart the animation
      void chip.offsetWidth;
      chip.classList.add("m2m-chip-flash");
      chip.scrollIntoView({ block: "nearest" });
    }
  });
}

// Before staging another link, the open extra columns form must be
// applied: only one form is open at a time, and a link staged while an
// invalid form stays open would never be shown or have its form opened.
// Returns false, leaving that form open with its errors, if it cannot be
// applied, so nothing is staged.
function m2mEditorFinishOpenForm(editor, label) {
  var form = editor.form;
  if (!form || m2mEditorApplyForm(editor)) {
    return true;
  }
  m2mEditorSetMessage(
    editor,
    editor.message.textContent +
      " Finish or cancel " +
      form.item.label +
      " before adding " +
      label +
      ".",
    true,
  );
  return false;
}

// Returns false if nothing was staged because another link's form must be
// finished first
function m2mEditorAddRow(editor, row) {
  var otherColumn = editor.relation.other_column;
  var pks = (row && row.pks) || {};
  if (!Object.prototype.hasOwnProperty.call(pks, otherColumn)) {
    m2mEditorSetMessage(editor, "That row cannot be linked from here.", true);
    return;
  }
  var value = pks[otherColumn];
  var key = m2mValueKey(value);
  var label = m2mDisplayLabel(row.label, value);
  var taken = !!m2mStagedGet(editor, "add", key) || editor.linkedKeys.has(key);
  if (m2mStagedGet(editor, "remove", key)) {
    m2mStagedDelete(editor, "remove", key);
    m2mEditorSetMessage(editor, label + " will stay linked.");
  } else if (taken && !m2mCanLinkAgain(editor)) {
    m2mEditorSetMessage(
      editor,
      label +
        (m2mStagedGet(editor, "add", key)
          ? " is already going to be added."
          : " is already linked."),
    );
    m2mEditorFlashChip(editor, key);
    return;
  } else {
    if (!m2mEditorFinishOpenForm(editor, label)) {
      return false;
    }
    var item = {
      value: value,
      label: label,
      url: m2mOtherRowUrl(editor, value),
      throughRows: [],
      junctionRows: 1,
    };
    if (taken) {
      // Another link to a row that is linked already, with its own chip
      editor.anotherCount = (editor.anotherCount || 0) + 1;
      item.another = editor.anotherCount;
    }
    key = m2mItemKey(item);
    m2mStageAdd(
      editor,
      item,
      // Until its form is first confirmed, cancelling it means "don't add"
      m2mNewLinkEditable(editor),
    );
    m2mEditorSetMessage(
      editor,
      taken
        ? "Another link to " +
            label +
            (editor.insertMode
              ? " will be added to the new row."
              : " will be added when you save.")
        : label +
            (editor.insertMode
              ? " will be linked to the new row."
              : " will be added when you save."),
    );
    if (m2mNewLinkEditable(editor)) {
      m2mEditorChanged(editor);
      m2mEditorOpenForm(editor, key);
      return;
    }
  }
  m2mEditorRender(editor);
  m2mEditorFlashChip(editor, key);
  m2mEditorChanged(editor);
}

// Text about a staged new row of the other table
function m2mCreateNote(editor) {
  return (
    "A new " +
    editor.relation.table +
    " row, created " +
    (editor.insertMode ? "along with the new row." : "when you save.")
  );
}

// The "+ Create tags row" suggestion: stages a new row of the other table,
// with this label, and a link to it. Nothing is written until the dialog is
// saved. The same text twice is one chip.
function m2mEditorAddCreate(editor, label) {
  label = String(label || "").trim();
  if (!label || !editor.canCreate) {
    return;
  }
  var key = m2mItemKey({ create: label });
  if (m2mStagedGet(editor, "create", key)) {
    m2mEditorSetMessage(editor, label + " is already going to be created.");
    m2mEditorFlashChip(editor, key);
    return;
  }
  if (!m2mEditorFinishOpenForm(editor, label)) {
    return false;
  }
  m2mStageAdd(
    editor,
    {
      value: null,
      create: label,
      label: label,
      url: null,
      throughRows: [],
      junctionRows: 1,
    },
    m2mNewLinkEditable(editor),
  );
  m2mEditorSetMessage(
    editor,
    "A new " +
      editor.relation.table +
      " row " +
      JSON.stringify(label) +
      " will be created and linked " +
      (editor.insertMode ? "to the new row." : "when you save."),
  );
  if (m2mNewLinkEditable(editor)) {
    m2mEditorChanged(editor);
    m2mEditorOpenForm(editor, key);
    return;
  }
  m2mEditorRender(editor);
  m2mEditorFlashChip(editor, key);
  m2mEditorChanged(editor);
}

// The "+ Create tags row" action for the suggestions, unless a suggestion
// already has exactly this label, ignoring case
function m2mEditorCreateAction(editor, query, rows) {
  query = String(query || "").trim();
  if (!editor.canCreate || !query) {
    return null;
  }
  var lower = query.toLowerCase();
  var otherColumn = editor.relation.other_column;
  var exact = rows.some(function (row) {
    var pks = (row && row.pks) || {};
    return [row && row.label, pks[otherColumn]].some(function (text) {
      return (
        text !== null &&
        text !== undefined &&
        String(text).trim().toLowerCase() === lower
      );
    });
  });
  if (exact) {
    return null;
  }
  return {
    _action: "create",
    _actionLabel:
      "+ Create " + editor.relation.table + " row " + JSON.stringify(query),
    label: query,
  };
}

// Text left in the search box that was never turned into a chip. Returns
// the error to show under it, or null. Asks the other table whether
// anything matches, so the message does not claim nothing does.
async function m2mEditorLeftoverError(editor) {
  if (!editor.input) {
    return null;
  }
  var text = editor.input.value.trim();
  if (!text) {
    return null;
  }
  var matches = null;
  try {
    var url = m2mEditorContext(editor).resolveUrl(
      editor.relation.autocomplete_url,
    );
    url.searchParams.set("q", text);
    var data = await m2mFetchJson(url.toString());
    matches = ((data && data.rows) || []).length;
  } catch (_error) {
    matches = null;
  }
  if (matches === 0) {
    return (
      "No " +
      editor.relation.table +
      " row matches " +
      JSON.stringify(text) +
      (editor.canCreate
        ? ". Pick a suggestion, create it, or clear this box."
        : ". Pick a suggestion or clear this box.")
    );
  }
  return "Pick a suggestion or clear this box.";
}

function m2mEditorSetInputError(editor, message) {
  if (!editor.input || !editor.inputError) {
    return;
  }
  editor.inputError.textContent = message || "";
  editor.inputError.hidden = !message;
  if (message) {
    editor.input.setAttribute("aria-invalid", "true");
  } else {
    editor.input.removeAttribute("aria-invalid");
  }
}

// Extra columns can be set on new links, and edited on existing links
// with can_update, when each pair of rows can only be linked once
// The extra columns of an existing link can be changed: not when a pair of
// rows can be linked more than once, as a row does not identify one link
function m2mExtraEditable(editor) {
  return editor.extraColumns.length > 0 && editor.uniquePair;
}

// The extra columns of a new link can always be filled in
function m2mNewLinkEditable(editor) {
  return editor.extraColumns.length > 0;
}

// A row that is linked already can be linked again, with other values
function m2mCanLinkAgain(editor) {
  return !editor.uniquePair && m2mNewLinkEditable(editor);
}

function m2mChipEditable(editor, kind) {
  if (kind === "new") {
    return m2mNewLinkEditable(editor);
  }
  if (!m2mExtraEditable(editor)) {
    return false;
  }
  return (kind === "linked" || kind === "edited") && editor.canUpdate;
}

// The inline form for a link's extra columns, using the same fields as
// the row edit dialog. Done and Cancel only stage the change.
function m2mEditorOpenForm(editor, key) {
  if (editor.form) {
    if (editor.form.key === key) {
      m2mFocusFormField(editor.form);
      return;
    }
    // Only one at a time: keep the open one if it cannot be applied
    if (!m2mEditorApplyForm(editor)) {
      return;
    }
  }
  var added = m2mStagedGet(editor, "add", key);
  var isNew = !!added;
  var item = isNew ? added.item : m2mEditorFindItem(editor, key);
  if (!item) {
    return;
  }
  var original = isNew ? {} : (item.throughRows || [])[0] || {};
  var stagedEntry = added || m2mStagedGet(editor, "update", key);
  var staged = (stagedEntry && stagedEntry.through) || {};
  m2mEditorCount += 1;
  var idPrefix = "m2m-form-" + m2mEditorCount;
  var form = m2mEditorBuildForm(
    editor,
    key,
    isNew,
    item,
    original,
    staged,
    idPrefix,
  );
  editor.form = form;
  m2mEditorRender(editor);
  m2mFocusFormField(form);
  if (form.isNew && editor.requiredExtraColumns.length) {
    m2mEditorSetMessage(
      editor,
      "Fill in " +
        m2mJoinNames(
          editor.requiredExtraColumns.map(function (column) {
            return column.name;
          }),
        ) +
        " for " +
        item.label +
        ", then choose Done.",
    );
  }
}

// Creates the form element with a field per extra column and its
// listeners, and returns the form object
function m2mEditorBuildForm(
  editor,
  key,
  isNew,
  item,
  original,
  staged,
  idPrefix,
) {
  var element = _E("li", { class: "m2m-chip-form", attrs: { role: "group" } });
  var heading = _E("p", {
    class: "m2m-chip-form-heading",
    id: idPrefix + "-heading",
    text:
      (item.create !== undefined
        ? "New " + editor.relation.table + " row "
        : isNew
          ? "New link to "
          : "") + m2mDisplayLabel(item.label, item.value),
  });
  element.setAttribute("aria-labelledby", heading.id);
  element.appendChild(heading);
  var fields = [];
  editor.extraColumns.forEach(function (column, index) {
    var entry = m2mEditorCreateFormField(
      editor,
      column,
      isNew,
      original,
      staged,
      idPrefix + "-" + index,
    );
    fields.push(entry);
    element.appendChild(entry.field);
  });
  var buttons = _E("div", { class: "m2m-chip-form-buttons" });
  var done = _E("button", {
    type: "button",
    class: "m2m-chip-form-done",
    text: "Done",
  });
  var cancel = _E("button", {
    type: "button",
    class: "m2m-chip-form-cancel",
    text: "Cancel",
  });
  buttons.appendChild(done);
  buttons.appendChild(cancel);
  element.appendChild(buttons);
  var form = {
    key: key,
    isNew: isNew,
    item: item,
    original: original,
    element: element,
    fields: fields,
  };
  m2mEditorBindForm(editor, form, done, cancel);
  return form;
}

// One extra column's field in the form, as {column, field, control, api}
function m2mEditorCreateFormField(editor, column, isNew, original, staged, id) {
  var has = Object.prototype.hasOwnProperty.call(staged, column.name);
  // A new link has no current value, so its fields start blank
  var value = has ? staged[column.name] : isNew ? "" : original[column.name];
  if (typeof value === "undefined") {
    value = null;
  }
  var hasDefault = column.default !== null && column.default !== undefined;
  var field = createRowEditField(
    column.name,
    value,
    false,
    column.column_type || null,
    id,
    {
      autocompleteUrl: column.autocomplete_url || null,
      context: editor.context,
      dialog: editor.dialog,
      form: null,
      manager: editor.manager,
      mode: isNew ? "insert" : "edit",
      notnull: column.notnull,
      sqliteType: column.sqlite_type,
      defaultExpression: isNew && hasDefault ? column.default : null,
      useSqliteDefault: isNew && hasDefault && !has,
      valueKind:
        value === "" && isNew
          ? /^(INTEGER|REAL|NUMERIC)$/.test(column.sqlite_type || "")
            ? "number"
            : "string"
          : undefined,
      omitIfBlank: isNew && !column.notnull,
    },
  );
  field.classList.add("m2m-chip-form-field");
  var control = field.querySelector(".row-edit-input");
  return {
    column: column,
    field: field,
    control: control,
    api: field._datasetteColumnFormField,
  };
}

function m2mEditorBindForm(editor, form, done, cancel) {
  var element = form.element;
  var fields = form.fields;
  done.addEventListener("click", function () {
    m2mEditorApplyForm(editor, { focus: true });
  });
  cancel.addEventListener("click", function () {
    m2mEditorCancelForm(editor);
  });
  element.addEventListener("keydown", function (ev) {
    if (ev.key === "Escape") {
      // Close this form rather than the dialog, unless a suggestion list
      // inside it handled the key first
      if (ev.defaultPrevented) {
        return;
      }
      ev.preventDefault();
      ev.stopPropagation();
      m2mEditorCancelForm(editor);
    } else if (
      ev.key === "Enter" &&
      ev.target.nodeName === "INPUT" &&
      !ev.target.closest("datasette-autocomplete")
    ) {
      ev.preventDefault();
      m2mEditorApplyForm(editor, { focus: true });
    }
  });
  // Changes inside the form are not edits of the row's own columns
  element.addEventListener("change", function (ev) {
    ev.stopPropagation();
  });
  // Typing clears that field's error, so a stale one cannot block saving
  element.addEventListener("input", function (ev) {
    fields.forEach(function (entry) {
      if (entry.field.contains(ev.target)) {
        entry.api.clearValidity();
      }
    });
  });
}

function m2mFocusFormField(form) {
  for (var i = 0; i < form.fields.length; i += 1) {
    var field = form.fields[i];
    var setValue = field.field.querySelector(".row-edit-default-set-value");
    if (field.control && field.control.disabled && setValue) {
      setValue.focus();
      return;
    }
    if (field.control && !field.control.disabled) {
      field.control.focus();
      return;
    }
  }
}

// Reads the form's values. Returns {values, errors}: values are the
// columns to send (columns using their default, and blank optional ones
// on a new link, are left out)
function m2mReadForm(editor, form) {
  var values = {};
  var errors = [];
  form.fields.forEach(function (entry) {
    var control = entry.control;
    var column = entry.column;
    var message = "";
    entry.api.clearValidity();
    if (!control || control.dataset.useSqliteDefault === "1") {
      return;
    }
    if (
      control.dataset.omitIfBlank === "1" &&
      control.value === "" &&
      rowEditControlValueKind(control) !== "binary"
    ) {
      return;
    }
    var value;
    try {
      value = valueFromRowEditControl(control);
    } catch (error) {
      message = error.message;
    }
    if (
      !message &&
      column.notnull &&
      (value === null || (value === "" && form.isNew && !column.has_default))
    ) {
      message = column.name + " is required";
    }
    if (message) {
      entry.api.setValidity(message);
      errors.push({ entry: entry, message: message });
      return;
    }
    if (
      !form.isNew &&
      rowEditValuesMatch(
        value,
        Object.prototype.hasOwnProperty.call(form.original, column.name)
          ? form.original[column.name]
          : null,
      )
    ) {
      return;
    }
    values[column.name] = value;
  });
  // A required column with no value at all (left blank on a new link)
  if (form.isNew) {
    editor.requiredExtraColumns.forEach(function (column) {
      if (Object.prototype.hasOwnProperty.call(values, column.name)) {
        return;
      }
      if (
        errors.some(function (error) {
          return error.entry.column === column;
        })
      ) {
        return;
      }
      var entry = form.fields.find(function (candidate) {
        return candidate.column === column;
      });
      var message = column.name + " is required";
      entry.api.setValidity(message);
      errors.push({ entry: entry, message: message });
    });
  }
  return { values: values, errors: errors };
}

// Stages the open form's values. Returns false, leaving the form open with
// its errors shown, if a value is missing or invalid.
function m2mEditorApplyForm(editor, options) {
  options = options || {};
  var form = editor.form;
  if (!form) {
    return true;
  }
  var result = m2mReadForm(editor, form);
  var label = form.item.label;
  if (result.errors.length) {
    form.element.classList.add("m2m-chip-form-invalid");
    m2mEditorSetMessage(
      editor,
      label +
        ": " +
        result.errors
          .map(function (error) {
            return error.message;
          })
          .join(", ") +
        ".",
      true,
    );
    if (result.errors[0].entry.control) {
      result.errors[0].entry.control.focus();
    }
    return false;
  }
  if (form.isNew) {
    var added = m2mStagedGet(editor, "add", form.key);
    if (added) {
      added.through = result.values;
      added.unconfirmed = false;
    }
    m2mEditorSetMessage(
      editor,
      label +
        (editor.insertMode
          ? " will be linked to the new row."
          : " will be added when you save."),
    );
  } else if (Object.keys(result.values).length) {
    m2mStagedPut(editor, {
      kind: "update",
      key: form.key,
      item: m2mEditorFindItem(editor, form.key),
      through: result.values,
    });
    m2mEditorSetMessage(
      editor,
      m2mSentence(
        label +
          " will be changed when you save: " +
          m2mExtraValuesText(
            Object.keys(result.values).map(function (name) {
              return {
                name: name,
                value:
                  result.values[name] === null
                    ? "null"
                    : String(result.values[name]),
              };
            }),
            M2M_MESSAGE_VALUE_LENGTH,
          ),
      ),
    );
  } else {
    m2mStagedDelete(editor, "update", form.key);
    m2mEditorSetMessage(editor, "No changes to " + label + ".");
  }
  editor.form = null;
  m2mEditorRender(
    editor,
    options.focus ? { key: form.key, action: "edit" } : null,
  );
  m2mEditorChanged(editor);
  return true;
}

function m2mEditorCloseForm(editor) {
  editor.form = null;
}

function m2mEditorCancelForm(editor) {
  var form = editor.form;
  if (!form) {
    return;
  }
  editor.form = null;
  var added = form.isNew ? m2mStagedGet(editor, "add", form.key) : null;
  if (added && added.unconfirmed) {
    // Cancelling the form of a link that was just chosen does not add it
    m2mStagedDelete(editor, "add", form.key);
    m2mEditorSetMessage(editor, form.item.label + " will not be added.");
    m2mEditorRender(editor);
    if (editor.input) {
      editor.input.focus();
    }
  } else {
    m2mEditorSetMessage(editor, "");
    m2mEditorRender(editor, { key: form.key, action: "edit" });
  }
  m2mEditorChanged(editor);
}

// Marks autocomplete suggestions that are already linked, so they are
// not offered again. Items that have not been loaded yet are checked with
// one query against the other table.
async function m2mEditorAnnotateSuggestions(editor, rows) {
  var otherColumn = editor.relation.other_column;
  var unknown = [];
  rows.forEach(function (row) {
    var pks = row.pks || {};
    if (!Object.prototype.hasOwnProperty.call(pks, otherColumn)) {
      row._disabled = true;
      row._note = "cannot be linked";
      return;
    }
    var key = m2mValueKey(pks[otherColumn]);
    // Where a pair of rows can be linked more than once, a row that is
    // linked or added already can be chosen again
    var again = m2mCanLinkAgain(editor);
    if (m2mStagedGet(editor, "add", key)) {
      row._disabled = !again;
      row._note = again ? "added, choose to add another link" : "added";
    } else if (m2mStagedGet(editor, "remove", key)) {
      row._note = "removed, choose to keep";
    } else if (editor.linkedKeys.has(key)) {
      row._disabled = !again;
      row._note = again ? "linked, choose to add another link" : "linked";
    } else if (!editor.allLinkedLoaded && editor.entryUrl) {
      unknown.push(pks[otherColumn]);
    }
  });
  if (!unknown.length) {
    return rows;
  }
  var data = await m2mFetchJson(
    m2mLinkedRowsUrl(editor, { values: unknown, size: unknown.length }),
  );
  var linked = new Set(
    (data.rows || []).map(function (row) {
      return m2mValueKey(row[otherColumn]);
    }),
  );
  rows.forEach(function (row) {
    var pks = row.pks || {};
    if (linked.has(m2mValueKey(pks[otherColumn]))) {
      editor.linkedKeys.add(m2mValueKey(pks[otherColumn]));
      row._disabled = !m2mCanLinkAgain(editor);
      row._note = m2mCanLinkAgain(editor)
        ? "linked, choose to add another link"
        : "linked";
    }
  });
  return rows;
}

function m2mEditorRememberLinked(editor, items) {
  items.forEach(function (item) {
    editor.linkedKeys.add(m2mValueKey(item.value));
  });
}

async function m2mEditorLoadMore(editor) {
  if (editor.isLoadingMore || !editor.entryUrl) {
    return;
  }
  var filtering = !!editor.filterText;
  var options = filtering
    ? { filter: editor.filterText, next: editor.filterNext }
    : { next: editor.next };
  if (!filtering && !editor.next && editor.loaded.length) {
    options.before = editor.loaded[editor.loaded.length - 1].value;
  }
  var loadId = (editor.loadId += 1);
  var focusIndex = editor.chips.querySelectorAll(".m2m-chip").length;
  editor.isLoadingMore = true;
  m2mEditorRender(editor);
  try {
    var data = await m2mFetchLinkedRows(editor, options);
    if (loadId !== editor.loadId) {
      return;
    }
    var items = data.items;
    m2mEditorRememberLinked(editor, items);
    if (filtering) {
      editor.filterItems = (editor.filterItems || []).concat(items);
      editor.filterNext = data.next || null;
      editor.filterHasMore = !!data.next;
    } else {
      var seen = new Set(
        editor.loaded.map(function (item) {
          return m2mValueKey(item.value);
        }),
      );
      items.forEach(function (item) {
        if (!seen.has(m2mValueKey(item.value))) {
          editor.loaded.push(item);
        }
      });
      editor.next = data.next || null;
      editor.hasMore = !!data.next;
      editor.allLinkedLoaded = !editor.hasMore;
    }
    editor.isLoadingMore = false;
    m2mEditorSetMessage(
      editor,
      items.length
        ? "Showing " + items.length + " more."
        : "There are no more links to show.",
    );
    m2mEditorRender(editor, items.length ? { index: focusIndex } : null);
  } catch (error) {
    if (loadId !== editor.loadId) {
      return;
    }
    editor.isLoadingMore = false;
    m2mEditorRender(editor);
    m2mEditorSetMessage(
      editor,
      "Could not load more links: " + (error.message || "unknown error"),
      true,
    );
  }
}

async function m2mEditorApplyFilter(editor) {
  var text = editor.filterInput.value.trim();
  editor.filterText = text;
  editor.filterItems = null;
  editor.filterNext = null;
  editor.filterHasMore = false;
  var loadId = (editor.loadId += 1);
  editor.isLoadingMore = false;
  m2mEditorSetMessage(editor, "");
  if (!text) {
    m2mEditorRender(editor);
    return;
  }
  var lower = text.toLowerCase();
  if (editor.allLinkedLoaded || !editor.entryUrl) {
    editor.filterItems = editor.loaded.filter(function (item) {
      return item.label.toLowerCase().indexOf(lower) !== -1;
    });
    m2mEditorRender(editor);
    return;
  }
  editor.isLoadingMore = true;
  m2mEditorRender(editor);
  try {
    var data = await m2mFetchLinkedRows(editor, { filter: text });
    if (loadId !== editor.loadId) {
      return;
    }
    editor.filterItems = data.items;
    m2mEditorRememberLinked(editor, editor.filterItems);
    editor.filterNext = data.next || null;
    editor.filterHasMore = !!data.next;
    editor.isLoadingMore = false;
    m2mEditorRender(editor);
  } catch (error) {
    if (loadId !== editor.loadId) {
      return;
    }
    editor.isLoadingMore = false;
    editor.filterItems = [];
    m2mEditorRender(editor);
    m2mEditorSetMessage(
      editor,
      "Could not filter links: " + (error.message || "unknown error"),
      true,
    );
  }
}

function m2mEditorReset(editor, entry) {
  entry = entry || { total: 0, total_capped: false, items: [] };
  editor.entryUrl = entry.url || editor.entryUrl || null;
  editor.total = entry.total || 0;
  editor.totalCapped = !!entry.total_capped;
  editor.loaded = (entry.items || []).map(m2mItemFromEntry);
  editor.linkedKeys = new Set();
  m2mEditorRememberLinked(editor, editor.loaded);
  editor.hasMore = editor.loaded.length < editor.total || editor.totalCapped;
  editor.allLinkedLoaded = !editor.hasMore;
  editor.next = null;
  // Every staged change, see m2mStagedPut()
  editor.staged = new Map();
  // key -> item for every link that has had a removal or edit staged,
  // never pruned, see m2mStagedPut()
  editor.stagedLinks = new Map();
  editor.form = null;
  editor.filterText = "";
  editor.filterItems = null;
  editor.filterNext = null;
  editor.filterHasMore = false;
  editor.isLoadingMore = false;
  editor.loadId += 1;
  // A filter box is only worth showing for longer lists
  editor.showFilter = !editor.insertMode && editor.total > 10;
  if (editor.filterInput) {
    editor.filterInput.value = "";
  }
  m2mEditorRender(editor);
}

// relation: one relationship from the m2m extra (or the
// datasette-m2m-columns data), entry: its entry for this row, or null when
// inserting a new row.
function createM2MLinkEditor(relation, entry, options) {
  options = options || {};
  m2mEditorCount += 1;
  var idPrefix = "m2m-editor-" + m2mEditorCount;
  var editor = m2mEditorCreateState(relation, entry, options);
  // Required extra columns can only be filled in when the form is offered
  if (editor.requiredExtraColumns.length && !m2mNewLinkEditable(editor)) {
    editor.canAdd = false;
  }

  var element = _E("div", { class: "m2m-editor" });
  editor.element = element;

  if (editor.canAdd) {
    m2mEditorBuildAddBox(editor, idPrefix, options);
  }
  m2mEditorBuildNotes(editor);
  m2mEditorBuildBar(editor, options);
  m2mEditorBuildChipList(editor, options);

  if (editor.newLinksNote) {
    element.appendChild(editor.newLinksNote);
  }

  var message = _E("p", {
    class: "m2m-editor-message",
    attrs: { role: "status", "aria-live": "polite" },
    hidden: true,
  });
  element.appendChild(message);
  editor.message = message;

  m2mEditorReset(editor, entry);
  return editor;
}

// The context of the dialog the editor is in, see
// rowDialogContextFromPage() in edit-tools-rows.js
function m2mEditorContext(editor) {
  return editor.context || rowDialogContextFromPage(null, editor.manager);
}

// The editor object before its elements are created
function m2mEditorCreateState(relation, entry, options) {
  return {
    relation: relation,
    entry: entry,
    insertMode: !!options.insertMode,
    extraColumns: relation.extra_columns || [],
    // Extra columns that must be set, which adding a link cannot do
    requiredExtraColumns: (relation.extra_columns || []).filter(
      function (column) {
        return column.notnull && !column.has_default;
      },
    ),
    uniquePair: relation.unique_pair !== false,
    canAdd: !!(relation.can_add && relation.autocomplete_url),
    // New rows of the other table can be created from a label
    canCreate: !!(
      relation.can_add &&
      relation.autocomplete_url &&
      relation.can_create &&
      relation.create_label_column
    ),
    canRemove: !!relation.can_remove,
    canUpdate: !!relation.can_update,
    manager: options.manager || null,
    // The row dialog's context, see rowDialogContextFromPage()
    context: options.context || null,
    dialog: options.dialog || null,
    otherTableUrl: m2mOtherTableUrl(relation, entry),
    onChange: options.onChange || null,
    loadId: 0,
    input: null,
    filterInput: null,
    filterWrap: null,
    newLinksNote: null,
    inputError: null,
  };
}

// The box for adding links, with its error message, appended to the
// editor's element. Also creates the (not yet appended) new links note.
function m2mEditorBuildAddBox(editor, idPrefix, options) {
  var relation = editor.relation;
  var element = editor.element;
  var autocomplete = _E("datasette-autocomplete", {
    class: "m2m-editor-add",
    attrs: {
      src: relation.autocomplete_url,
      "suggest-on-focus": "",
      "empty-message": "No matching " + relation.table + " rows",
    },
  });
  var input = _E("input", {
    type: "text",
    class: "m2m-editor-input",
    id: idPrefix + "-add",
    placeholder: "Add " + relation.table + "...",
    attrs: {
      "aria-label":
        "Search " + relation.table + " to link" + (options.labelSuffix || ""),
    },
  });
  autocomplete.appendChild(input);
  // Shown when the dialog is saved with text left in the box
  var inputError = _E("p", {
    class: "row-edit-field-validation-error m2m-editor-input-error",
    id: idPrefix + "-add-error",
    attrs: { role: "alert" },
    hidden: true,
  });
  editor.inputError = inputError;
  input.setAttribute("aria-describedby", inputError.id);
  m2mEditorBindAddBox(editor, autocomplete, input);
  element.appendChild(autocomplete);
  element.appendChild(inputError);
  editor.input = input;
  editor.autocomplete = autocomplete;
  var newLinksNote = m2mNewLinkEditable(editor) ? "" : m2mNewLinksNote(editor);
  if (newLinksNote) {
    var addNote = _E("p", {
      class: "m2m-editor-note m2m-editor-new-links-note",
      text: newLinksNote,
      hidden: true,
    });
    editor.newLinksNote = addNote;
  }
}

function m2mEditorBindAddBox(editor, autocomplete, input) {
  autocomplete.prepareResults = async function (rows) {
    var query = input.value;
    rows = await m2mEditorAnnotateSuggestions(editor, rows);
    var action = m2mEditorCreateAction(editor, query, rows);
    return action ? rows.concat([action]) : rows;
  };
  autocomplete.addEventListener("datasette-autocomplete-select", function (ev) {
    ev.stopPropagation();
    // The component has replaced the text with the chosen key
    var typed = editor.typedText || "";
    input.value = "";
    m2mEditorSetInputError(editor, "");
    if (m2mEditorAddRow(editor, ev.detail && ev.detail.row) === false) {
      // Not staged: keep the text, to pick again once the form is done
      input.value = typed;
    }
  });
  autocomplete.addEventListener("datasette-autocomplete-action", function (ev) {
    ev.stopPropagation();
    var row = ev.detail && ev.detail.row;
    if (!row || row._action !== "create") {
      return;
    }
    // The component has replaced the text with the chosen key
    var typed = editor.typedText || "";
    input.value = "";
    m2mEditorSetInputError(editor, "");
    if (m2mEditorAddCreate(editor, row.label) === false) {
      input.value = typed;
    }
  });
  input.addEventListener("input", function () {
    editor.typedText = input.value;
    if (!input.value.trim()) {
      m2mEditorSetInputError(editor, "");
    }
  });
  // A suggestion marked as already linked or added: say so
  autocomplete.addEventListener(
    "datasette-autocomplete-unavailable",
    function (ev) {
      ev.stopPropagation();
      // The component has replaced the text with the chosen key
      var typed = editor.typedText || "";
      input.value = "";
      m2mEditorSetInputError(editor, "");
      autocomplete.close();
      if (m2mEditorAddRow(editor, ev.detail && ev.detail.row) === false) {
        input.value = typed;
      }
    },
  );
  // Enter picks a suggestion, and never submits the surrounding form
  input.addEventListener("keydown", function (ev) {
    if (ev.key === "Enter") {
      ev.preventDefault();
    }
  });
  input.addEventListener("change", function (ev) {
    // The change event from choosing a suggestion is not a row edit
    ev.stopPropagation();
  });
  // Clicking the box shows suggestions even if it already had focus
  input.addEventListener("click", function () {
    if (
      autocomplete.listbox &&
      autocomplete.listbox.hidden &&
      autocomplete.scheduleSearch
    ) {
      autocomplete.scheduleSearch();
    }
  });
}

// Notes saying why values cannot be edited or links cannot be added
function m2mEditorBuildNotes(editor) {
  var relation = editor.relation;
  var element = editor.element;
  if (editor.extraColumns.length && !editor.uniquePair) {
    // The values of existing links cannot be edited when a pair can be
    // linked more than once. A linked row can be chosen again to add
    // another link to it, with values of its own.
    var pairNote = _E(
      "p",
      { class: "m2m-editor-note m2m-editor-pair-note" },
      document.createTextNode(
        relation.junction +
          " can link the same rows more than once. Choose a linked row again " +
          "to add another link. To change the " +
          m2mJoinNames(
            editor.extraColumns.map(function (column) {
              return column.name;
            }),
          ) +
          " of a link, edit it in ",
      ),
      m2mJunctionTableLink(editor),
      document.createTextNode("."),
    );
    element.appendChild(pairNote);
  }
  if (editor.canAdd) {
    // (the add box is above)
  } else if (relation.can_add && editor.requiredExtraColumns.length) {
    // The write API cannot fill these in, so do not offer to add links
    var requiredNote = _E("p", {
      class: "m2m-editor-note m2m-editor-required-note",
    });
    var names = editor.requiredExtraColumns.map(function (column) {
      return column.name;
    });
    requiredNote.appendChild(
      document.createTextNode(
        "Links cannot be added here, because each " +
          relation.junction +
          " row needs " +
          m2mJoinNames(names) +
          ". Add rows to ",
      ),
    );
    requiredNote.appendChild(m2mJunctionTableLink(editor));
    requiredNote.appendChild(document.createTextNode(" instead."));
    element.appendChild(requiredNote);
  } else if (relation.can_add && !relation.autocomplete_url) {
    var note = _E("p", {
      class: "m2m-editor-note",
      text:
        "Links can only be added here when they point at the primary key of " +
        relation.table +
        ".",
    });
    element.appendChild(note);
  }
}

// The summary, and the filter box when editing an existing row
function m2mEditorBuildBar(editor, options) {
  var bar = _E("div", { class: "m2m-editor-bar" });
  var summary = _E("span", { class: "m2m-editor-summary" });
  bar.appendChild(summary);
  editor.summary = summary;
  if (!editor.insertMode) {
    var filterWrap = _E("span", { class: "m2m-editor-filter" });
    var filterInput = _E("input", {
      type: "search",
      class: "m2m-editor-filter-input",
      placeholder: "Filter linked",
      attrs: {
        "aria-label":
          "Filter linked " +
          editor.relation.table +
          (options.labelSuffix || ""),
      },
    });
    filterWrap.appendChild(filterInput);
    bar.appendChild(filterWrap);
    editor.filterWrap = filterWrap;
    editor.filterInput = filterInput;
    m2mEditorBindFilter(editor, filterInput);
  }
  editor.element.appendChild(bar);
}

function m2mEditorBindFilter(editor, filterInput) {
  // Shared by the listeners below
  var filterTimer = null;
  filterInput.addEventListener("input", function () {
    clearTimeout(filterTimer);
    filterTimer = setTimeout(function () {
      m2mEditorApplyFilter(editor);
    }, 250);
  });
  filterInput.addEventListener("keydown", function (ev) {
    if (ev.key === "Enter") {
      ev.preventDefault();
      clearTimeout(filterTimer);
      m2mEditorApplyFilter(editor);
    } else if (ev.key === "Escape" && filterInput.value) {
      // Clear the filter rather than closing the dialog
      ev.preventDefault();
      filterInput.value = "";
      clearTimeout(filterTimer);
      m2mEditorApplyFilter(editor);
    }
  });
  filterInput.addEventListener("change", function (ev) {
    ev.stopPropagation();
  });
}

// The list of chips and the button that loads more of them
function m2mEditorBuildChipList(editor, options) {
  var element = editor.element;
  var chips = _E("ul", {
    class: "m2m-editor-chips",
    attrs: {
      "aria-label":
        "Linked " + editor.relation.table + (options.labelSuffix || ""),
    },
    on: {
      click: function (ev) {
        // The × and ✎ buttons, or the extra column values on an editable chip
        var button = ev.target.closest(
          ".m2m-chip-button, .m2m-chip-extra-editable",
        );
        if (button && !ev.target.closest(".m2m-chip-form")) {
          m2mEditorHandleChipAction(editor, button);
        }
      },
    },
  });
  element.appendChild(chips);
  editor.chips = chips;

  var more = _E("button", {
    type: "button",
    class: "m2m-editor-more button-as-link",
    on: {
      click: function () {
        m2mEditorLoadMore(editor);
      },
    },
  });
  element.appendChild(more);
  editor.moreButton = more;
}

function m2mSaveResultText(relation, result) {
  var bits = [];
  if (result.created) {
    bits.push("created " + result.created);
  }
  if (result.added) {
    bits.push("added " + result.added);
  }
  if (result.removed) {
    bits.push("removed " + result.removed);
  }
  if (result.updated) {
    bits.push("changed " + result.updated);
  }
  var text = bits.length
    ? relation.label + ": " + bits.join(", ")
    : relation.label + ": no changes";
  if (result.alreadyLinked > 0) {
    text += " (" + result.alreadyLinked + " already linked)";
  }
  return text;
}

// Many-to-many relationships for the row edit dialog

function createRowEditM2MField(state, relation, entry, options) {
  options = options || {};
  var field = _E("div", {
    class: "row-edit-field row-edit-m2m-field",
    attrs: { role: "group" },
  });
  m2mEditorCount += 1;
  var labelId = "row-edit-m2m-label-" + m2mEditorCount;
  field.setAttribute("aria-labelledby", labelId);
  field.dataset.m2m = relation.name;

  var label = _E("div", {
    class: "row-edit-label row-edit-m2m-label",
    id: labelId,
  });
  var labelName = _E("span", {
    class: "row-edit-m2m-name",
    text: relation.label,
  });
  label.appendChild(labelName);
  var via = _E("span", {
    class: "row-edit-m2m-via",
    text: "via " + relation.junction,
  });
  label.appendChild(via);

  var controlWrap = _E("div", { class: "row-edit-control-wrap" });
  var editor = createM2MLinkEditor(relation, entry, {
    insertMode: options.insertMode,
    manager: state.manager,
    context: state.context,
    dialog: state.dialog,
    labelSuffix: " via " + relation.junction,
  });
  controlWrap.appendChild(editor.element);
  field.appendChild(label);
  field.appendChild(controlWrap);
  // rowEditDialogHasChanges() asks each field if it has changed
  field._datasetteColumnFormField = {
    hasChanged: function () {
      return m2mEditorHasChanges(editor);
    },
  };
  state.m2mEditors.push({ relation: relation, editor: editor, field: field });
  return field;
}

function appendRowEditM2MHeading(state) {
  var heading = _E("h3", {
    class: "row-edit-m2m-heading",
    text: "Related rows",
  });
  state.fields.appendChild(heading);
}

function renderRowEditM2MFields(state, m2m, rowPath) {
  var names = Object.keys(m2m || {});
  var shown = 0;
  names.forEach(function (name) {
    var relation = m2m[name];
    if (!relation.can_add && !relation.can_remove) {
      return;
    }
    if (relation.timed_out || relation.error) {
      return;
    }
    var entry = relation.rows && relation.rows[rowPath];
    if (!entry) {
      return;
    }
    if (!shown) {
      appendRowEditM2MHeading(state);
    }
    shown += 1;
    state.fields.appendChild(createRowEditM2MField(state, relation, entry));
  });
}

// For the insert dialog: relationships come from the
// datasette-m2m-columns data on the table page, which the dialog's context
// reads with this
function tableM2MColumns() {
  var script = document.querySelector("script.datasette-m2m-columns");
  if (!script) {
    return [];
  }
  try {
    return JSON.parse(script.textContent) || [];
  } catch (_error) {
    return [];
  }
}

function renderRowInsertM2MFields(state) {
  var shown = 0;
  state.context.m2mColumns().forEach(function (relation) {
    if (!relation.can_add || !relation.autocomplete_url) {
      return;
    }
    if (!shown) {
      appendRowEditM2MHeading(state);
    }
    shown += 1;
    state.fields.appendChild(
      createRowEditM2MField(state, relation, null, { insertMode: true }),
    );
  });
}

// The key of the first staged new link whose extra column values were
// never confirmed in its form, or lack a value for a required column, or
// null. Only possible for relationships whose new links have a form.
function m2mEditorIncompleteAdd(editor) {
  if (!m2mNewLinkEditable(editor)) {
    return null;
  }
  var required = editor.requiredExtraColumns;
  var incomplete = m2mStagedAdds(editor).find(function (entry) {
    var through = entry.through || {};
    var missing = required.some(function (column) {
      var value = through[column.name];
      return value === null || value === undefined || value === "";
    });
    return entry.unconfirmed || missing;
  });
  return incomplete ? incomplete.key : null;
}

// Applies every open extra columns form, and checks every staged new link,
// before saving. Returns an error for the dialog, opening the form that
// needs attention, or null.
function applyRowEditM2MForms(state) {
  var editors = state.m2mEditors || [];
  for (var i = 0; i < editors.length; i += 1) {
    var item = editors[i];
    var form = item.editor.form;
    var label = null;
    if (form && !m2mEditorApplyForm(item.editor)) {
      label = form.item.label;
    } else {
      var key = m2mEditorIncompleteAdd(item.editor);
      if (key !== null) {
        label = m2mStagedGet(item.editor, "add", key).item.label;
        m2mEditorOpenForm(item.editor, key);
        m2mEditorSetMessage(
          item.editor,
          "Fill in the values for " + label + ", then choose Done.",
          true,
        );
      }
    }
    if (label !== null) {
      return (
        "Fill in the missing values for " +
        label +
        " (" +
        item.relation.label +
        " via " +
        item.relation.junction +
        ") before saving."
      );
    }
  }
  return null;
}

// Text typed into a search box but never chosen would be lost on save, so
// it stops the save: each such box says why, and the first one is focused.
// Returns true if the save should stop.
async function blockRowEditM2MLeftoverText(state) {
  var editors = (state.m2mEditors || []).filter(function (item) {
    return item.editor.input && item.editor.input.value.trim();
  });
  if (!editors.length) {
    return false;
  }
  var messages = await Promise.all(
    editors.map(function (item) {
      return m2mEditorLeftoverError(item.editor);
    }),
  );
  var first = null;
  editors.forEach(function (item, index) {
    if (messages[index]) {
      m2mEditorSetInputError(item.editor, messages[index]);
      first = first || item.editor;
    }
  });
  if (!first) {
    return false;
  }
  first.input.focus();
  // Focusing the box would open the suggestions over the message
  if (first.autocomplete && first.autocomplete.searchTimer) {
    window.clearTimeout(first.autocomplete.searchTimer);
  }
  (first.inputError || first.input).scrollIntoView({ block: "nearest" });
  first.input.scrollIntoView({ block: "nearest" });
  return true;
}

function rowEditM2MChanges(state) {
  return (state.m2mEditors || []).filter(function (item) {
    return m2mEditorHasChanges(item.editor);
  });
}

// The m2m key of a row update or insert request: for each changed
// relationship, the add, update and remove lists that the link API takes.
// count is the number of items in all.
function rowEditM2MPayload(changes) {
  var m2m = {};
  var count = 0;
  changes.forEach(function (item) {
    var delta = m2mEditorDelta(item.editor);
    // What was sent, for the status line after the response
    item.sentAddCount = delta.add.length;
    var body = {};
    ["remove", "update", "add"].forEach(function (key) {
      if (delta[key].length) {
        body[key] = delta[key];
        count += delta[key].length;
      }
    });
    m2m[item.relation.name] = body;
  });
  return { m2m: m2m, count: count };
}

function clearRowEditM2MErrors(changes) {
  changes.forEach(function (item) {
    if (item.editor.message.classList.contains("m2m-editor-message-error")) {
      m2mEditorSetMessage(item.editor, "");
    }
  });
}

// The error for a failed save. Errors about one relationship start with
// "m2m.<name>: ": they are also shown under that relationship's field, and
// named after it in the dialog's error.
function rowEditM2MRequestError(changes, response, data) {
  if (!data || !Array.isArray(data.errors)) {
    return rowMutationRequestError(response, data);
  }
  var messages = new Map();
  var texts = data.errors.map(function (error) {
    var item = changes.find(function (change) {
      return String(error).indexOf("m2m." + change.relation.name + ": ") === 0;
    });
    if (!item) {
      return error;
    }
    var message = error.slice(("m2m." + item.relation.name + ": ").length);
    messages.set(item, (messages.get(item) || []).concat([message]));
    return (
      "Could not save " +
      item.relation.label +
      " via " +
      item.relation.junction +
      ": " +
      message
    );
  });
  messages.forEach(function (itemMessages, item) {
    m2mEditorSetMessage(item.editor, itemMessages.join(" "), true);
  });
  return new Error(texts.join(" "));
}

// After a successful save: what changed for each relationship, for the
// status line. The edit dialog's fields show the saved links.
function rowEditM2MResults(changes, data) {
  var m2m = (data && data.m2m) || {};
  return changes.map(function (item) {
    var requested =
      typeof item.sentAddCount === "number"
        ? item.sentAddCount
        : m2mEditorDelta(item.editor).add.length;
    var entry = m2m[item.relation.name] || {};
    var result = {
      added: entry.added || 0,
      removed: entry.removed || 0,
      updated: entry.updated || 0,
      created: (entry.created || []).length,
    };
    result.alreadyLinked = requested - result.added;
    if (!item.editor.insertMode && m2m[item.relation.name]) {
      m2mEditorReset(item.editor, entry);
    }
    return m2mSaveResultText(item.relation, result);
  });
}

export {
  applyRowEditM2MForms,
  blockRowEditM2MLeftoverText,
  clearRowEditM2MErrors,
  M2M_MAX_REQUEST_ITEMS,
  m2mEditorSetBusy,
  m2mStageAdd,
  renderRowEditM2MFields,
  renderRowInsertM2MFields,
  rowEditM2MChanges,
  rowEditM2MPayload,
  rowEditM2MRequestError,
  rowEditM2MResults,
  tableM2MColumns,
};
