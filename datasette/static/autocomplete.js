// <datasette-autocomplete src="/db/table/-/autocomplete"><input></datasette-autocomplete>
//
// Suggests rows from a table's /-/autocomplete endpoint as the input is
// typed in. Options, all optional:
//
// - suggest-on-focus attribute: suggest rows when the empty input is focused
// - multiple attribute: the input holds a comma-separated list of keys. The
//   last item is the one being completed, choosing a row replaces it and
//   adds a comma, and rows already in the list are not suggested again.
//   Nothing is suggested while the input holds a JSON array.
// - empty-message attribute: text for a line that is shown, and cannot be
//   chosen, when a search finds no rows, such as "No matching tags rows".
//   Without it the list stays closed when nothing matches.
// - element.prepareResults = async (rows) => rows: a hook that can change
//   the rows before they are shown. A row with _disabled: true is shown
//   greyed out and choosing it fires datasette-autocomplete-unavailable; a
//   _note is shown after its label. A row with _action set (any string) and
//   _actionLabel is an action, such as "+ Create tags row", shown after the
//   rows: choosing it fires datasette-autocomplete-action with the row in
//   event.detail.row and leaves the input as it is. Actions do not count as
//   matches, and are never highlighted until the arrow keys reach them.
// - element.rowsFromResponse = (data) => rows: reads the rows from a
//   response that is not shaped like /-/autocomplete's {"rows": [...]}, such
//   as /-/jump's {"matches": [...]}. Each row needs pks, and can have label.
//
// Choosing a row sets the input to its key and fires
// datasette-autocomplete-select.
(function () {
  function autocompleteValueFromRow(row) {
    // Related-row forms can supply the exact integer from the server's
    // row path when the JSON primary key exceeded JavaScript precision.
    if (row && typeof row._exactIntegerKey === "string") {
      return row._exactIntegerKey;
    }
    var pks = (row && row.pks) || {};
    var keys = Object.keys(pks);
    if (!keys.length) {
      return "";
    }
    if (keys.length === 1) {
      return String(pks[keys[0]]);
    }
    return keys
      .map(function (key) {
        return key + "=" + pks[key];
      })
      .join(", ");
  }

  function autocompleteLabelFromRow(row) {
    var value = autocompleteValueFromRow(row);
    if (row.label && String(row.label) !== value) {
      return row.label + " (" + value + ")";
    }
    return value;
  }

  if (!window.customElements || customElements.get("datasette-autocomplete")) {
    return;
  }

  class DatasetteAutocomplete extends HTMLElement {
    constructor() {
      super();
      this.input = null;
      this.listbox = null;
      this.status = null;
      this.results = [];
      this.activeIndex = -1;
      this.fetchId = 0;
      this.searchTimer = null;
      this.boundInput = this.handleInput.bind(this);
      this.boundKeydown = this.handleKeydown.bind(this);
      this.boundBlur = this.handleBlur.bind(this);
      this.boundFocus = this.handleFocus.bind(this);
      this.boundPositionListbox = this.positionListbox.bind(this);
    }

    connectedCallback() {
      if (this.input) {
        return;
      }
      this.input = this.querySelector("input");
      if (!this.input) {
        return;
      }

      var inputId =
        this.input.id ||
        "datasette-autocomplete-" + Math.random().toString(36).slice(2);
      this.input.id = inputId;
      var listboxId = inputId + "-listbox";
      var statusId = inputId + "-status";

      this.classList.add("datasette-autocomplete");
      this.input.setAttribute("role", "combobox");
      this.input.setAttribute("aria-autocomplete", "list");
      this.input.setAttribute("aria-expanded", "false");
      this.input.setAttribute("aria-controls", listboxId);
      this.input.setAttribute("autocomplete", "off");

      this.listbox = document.createElement("div");
      this.listbox.className = "datasette-autocomplete-list";
      this.listbox.id = listboxId;
      this.listbox.setAttribute("role", "listbox");
      this.listbox.hidden = true;

      this.status = document.createElement("span");
      this.status.className = "datasette-autocomplete-status";
      this.status.id = statusId;
      this.status.setAttribute("role", "status");
      this.status.setAttribute("aria-live", "polite");

      this.input.setAttribute(
        "aria-describedby",
        [this.input.getAttribute("aria-describedby"), statusId]
          .filter(Boolean)
          .join(" "),
      );

      this.appendChild(this.listbox);
      this.appendChild(this.status);

      this.input.addEventListener("input", this.boundInput);
      this.input.addEventListener("keydown", this.boundKeydown);
      this.input.addEventListener("blur", this.boundBlur);
      this.input.addEventListener("focus", this.boundFocus);
    }

    disconnectedCallback() {
      if (!this.input) {
        return;
      }
      this.cancelPending();
      this.close();
      this.input.removeEventListener("input", this.boundInput);
      this.input.removeEventListener("keydown", this.boundKeydown);
      this.input.removeEventListener("blur", this.boundBlur);
      this.input.removeEventListener("focus", this.boundFocus);
    }

    handleInput() {
      this.scheduleSearch();
    }

    // The text being completed, and for a multiple input the items that
    // come before it in the list
    listParts() {
      var value = this.input.value;
      if (!this.hasAttribute("multiple")) {
        return { before: [], query: value.trim() };
      }
      var parts = value.split(",").map((part) => part.trim());
      var query = parts.pop();
      return { before: parts.filter(Boolean), query: query };
    }

    handleFocus() {
      if (this.input.value.trim() || this.hasAttribute("suggest-on-focus")) {
        this.scheduleSearch();
      }
    }

    handleBlur() {
      window.setTimeout(() => {
        // Unless the box has been focused again, which starts a search of
        // its own
        if (document.activeElement !== this.input) {
          this.cancelPending();
        }
        this.close();
      }, 150);
    }

    handleKeydown(ev) {
      if (ev.key === "Escape") {
        // A search on its way would open the list again
        this.cancelPending();
        if (!this.listbox.hidden) {
          ev.preventDefault();
          this.close();
        }
        return;
      }
      if (ev.key === "ArrowDown") {
        ev.preventDefault();
        if (this.listbox.hidden) {
          this.scheduleSearch();
        } else {
          this.setActiveIndex(this.activeIndex + 1);
        }
        return;
      }
      if (ev.key === "ArrowUp") {
        ev.preventDefault();
        if (!this.listbox.hidden) {
          this.setActiveIndex(this.activeIndex - 1);
        }
        return;
      }
      if (ev.key === "Enter" && !this.listbox.hidden && this.activeIndex >= 0) {
        ev.preventDefault();
        this.chooseIndex(this.activeIndex);
      }
    }

    scheduleSearch() {
      window.clearTimeout(this.searchTimer);
      this.searchTimer = window.setTimeout(() => this.search(), 150);
    }

    // Forget any search that is waiting to start or for its response, so
    // that a late response cannot open the list again after a choice, a
    // close, an empty box or the element's removal
    cancelPending() {
      window.clearTimeout(this.searchTimer);
      this.searchTimer = null;
      this.fetchId += 1;
    }

    async search() {
      var parts = this.listParts();
      var query = parts.query;
      var initial = !query && this.hasAttribute("suggest-on-focus");
      var isJsonList =
        this.hasAttribute("multiple") &&
        this.input.value.trim().charAt(0) === "[";
      if ((!query && !initial) || isJsonList) {
        this.cancelPending();
        this.close();
        this.status.textContent = "";
        return;
      }
      var src = this.getAttribute("src");
      if (!src) {
        return;
      }

      var url = new URL(src, location.href);
      url.searchParams.set("q", query);
      if (initial) {
        url.searchParams.set("_initial", "1");
      } else {
        url.searchParams.delete("_initial");
      }
      var fetchId = this.fetchId + 1;
      this.fetchId = fetchId;
      this.query = query;
      this.status.textContent = "Searching...";

      try {
        var response = await fetch(url.toString(), {
          headers: {
            Accept: "application/json",
          },
        });
        if (!response.ok) {
          throw new Error("HTTP " + response.status);
        }
        var data = await response.json();
        if (fetchId !== this.fetchId) {
          return;
        }
        var rows =
          typeof this.rowsFromResponse === "function"
            ? this.rowsFromResponse(data) || []
            : (data && data.rows) || [];
        if (parts.before.length) {
          rows = rows.filter(
            (row) =>
              row._action ||
              parts.before.indexOf(autocompleteValueFromRow(row)) === -1,
          );
        }
        // Optional hook: an async function that can annotate rows with
        // disabled: true and note: "..." before they are shown
        if (typeof this.prepareResults === "function") {
          try {
            rows = (await this.prepareResults(rows)) || rows;
          } catch (_error) {
            // Show the rows without annotations
          }
          if (fetchId !== this.fetchId) {
            return;
          }
        }
        this.results = rows;
        this.render();
      } catch (_error) {
        if (fetchId !== this.fetchId) {
          return;
        }
        this.results = [];
        this.close();
        this.status.textContent = "Could not load suggestions";
      }
    }

    render() {
      this.listbox.textContent = "";
      this.activeIndex = -1;
      var matches = this.results.filter((row) => !row._action).length;
      var emptyMessage = this.query ? this.getAttribute("empty-message") : null;
      if (!this.results.length && !emptyMessage) {
        this.close();
        this.status.textContent = "No matches";
        return;
      }

      if (!matches && emptyMessage) {
        // Says so, rather than not opening at all; it cannot be chosen
        var empty = document.createElement("div");
        empty.className = "datasette-autocomplete-empty";
        empty.setAttribute("role", "presentation");
        empty.textContent = emptyMessage;
        empty.addEventListener("mousedown", (ev) => {
          // Keep focus in the input
          ev.preventDefault();
        });
        this.listbox.appendChild(empty);
      }

      this.results.forEach((row, index) => {
        var option = document.createElement("div");
        option.className = "datasette-autocomplete-option";
        option.id = this.input.id + "-option-" + index;
        option.setAttribute("role", "option");
        option.setAttribute("aria-selected", "false");
        option.dataset.index = String(index);
        if (row._action) {
          option.classList.add("datasette-autocomplete-action");
          option.dataset.action = String(row._action);
          option.textContent = row._actionLabel || String(row._action);
        } else {
          option.dataset.value = autocompleteValueFromRow(row);
          option.textContent = autocompleteLabelFromRow(row);
        }
        if (row._disabled) {
          option.setAttribute("aria-disabled", "true");
          option.classList.add("datasette-autocomplete-option-disabled");
        }
        if (row._note) {
          var note = document.createElement("span");
          note.className = "datasette-autocomplete-note";
          note.textContent = " " + row._note;
          option.appendChild(note);
        }
        option.addEventListener("mousedown", (ev) => {
          ev.preventDefault();
          this.chooseIndex(index);
        });
        this.listbox.appendChild(option);
      });

      this.listbox.hidden = false;
      this.input.setAttribute("aria-expanded", "true");
      this.status.textContent = matches
        ? matches + (matches === 1 ? " match" : " matches")
        : emptyMessage || "No matches";
      this.positionListbox();
      // Enter picks the first row, never an action
      var first = this.results.findIndex((row) => !row._action);
      if (first >= 0) {
        this.setActiveIndex(first);
      } else {
        this.input.removeAttribute("aria-activedescendant");
      }
    }

    // The list is absolutely positioned inside this element, so it stays
    // attached to the input however the page, a dialog body or the iOS
    // visual viewport scrolls. This only decides whether it opens below or
    // above the input, and how tall it can be. position: fixed with
    // coordinates from getBoundingClientRect() would detach it from the
    // input in iOS Safari with the on-screen keyboard open.
    positionListbox() {
      // Never start listening for resizes on an element that has gone
      if (!this.isConnected) {
        this.close();
        return;
      }
      if (!this.input || !this.listbox || this.listbox.hidden) {
        return;
      }

      var gap = 3;
      var margin = 8;
      var minHeight = 120;
      this.listbox.style.maxHeight = "";
      this.listbox.classList.remove("datasette-autocomplete-list-above");
      var defaultMaxHeight = parseFloat(
        window.getComputedStyle(this.listbox).maxHeight,
      );
      if (!Number.isFinite(defaultMaxHeight)) {
        defaultMaxHeight = 256;
      }
      var desiredHeight = Math.min(
        Math.ceil(this.listbox.scrollHeight),
        defaultMaxHeight,
      );

      // The visible area: the visual viewport (smaller than the window
      // while an on-screen keyboard is open), cut down to every scrolling
      // or clipping ancestor, such as a dialog body
      var viewport = window.visualViewport;
      var visibleTop = viewport ? viewport.offsetTop : 0;
      var visibleBottom = viewport
        ? viewport.offsetTop + viewport.height
        : window.innerHeight || document.documentElement.clientHeight;
      var ancestor = this.parentElement;
      while (ancestor && ancestor !== document.body) {
        var overflowY = window.getComputedStyle(ancestor).overflowY;
        if (overflowY !== "visible") {
          var rect = ancestor.getBoundingClientRect();
          visibleTop = Math.max(visibleTop, rect.top);
          visibleBottom = Math.min(visibleBottom, rect.bottom);
        }
        ancestor = ancestor.parentElement;
      }

      var inputRect = this.input.getBoundingClientRect();
      if (inputRect.bottom > visibleBottom || inputRect.top < visibleTop) {
        // Partly hidden, for example by an on-screen keyboard that just
        // opened: bring the whole input into view first
        this.input.scrollIntoView({ block: "nearest" });
        inputRect = this.input.getBoundingClientRect();
      }
      var below = visibleBottom - inputRect.bottom - gap - margin;
      var above = inputRect.top - visibleTop - gap - margin;
      var openAbove =
        below < Math.min(desiredHeight, minHeight) && above > below;
      var room = Math.max(openAbove ? above : below, 0);
      this.listbox.classList.toggle(
        "datasette-autocomplete-list-above",
        openAbove,
      );
      this.listbox.style.maxHeight =
        Math.max(
          Math.min(desiredHeight, room),
          Math.min(desiredHeight, minHeight),
        ) + "px";
      if (room < Math.min(desiredHeight, minHeight)) {
        // Not enough room either way: scroll the list into view, which
        // a scrolling dialog body allows
        this.listbox.scrollIntoView({ block: "nearest" });
      }
      if (!this.listening) {
        this.listening = true;
        window.addEventListener("resize", this.boundPositionListbox);
        if (viewport) {
          viewport.addEventListener("resize", this.boundPositionListbox);
        }
      }
    }

    setActiveIndex(index) {
      var options = this.listbox.querySelectorAll("[role='option']");
      if (!options.length) {
        this.activeIndex = -1;
        this.input.removeAttribute("aria-activedescendant");
        return;
      }
      if (index < 0) {
        index = options.length - 1;
      }
      if (index >= options.length) {
        index = 0;
      }
      options.forEach((option, optionIndex) => {
        option.setAttribute(
          "aria-selected",
          optionIndex === index ? "true" : "false",
        );
      });
      this.activeIndex = index;
      this.input.setAttribute("aria-activedescendant", options[index].id);
    }

    chooseIndex(index) {
      var row = this.results[index];
      if (!row) {
        return;
      }
      this.cancelPending();
      if (row._action && !row._disabled) {
        this.close();
        this.status.textContent = row._actionLabel || String(row._action);
        this.dispatchEvent(
          new CustomEvent("datasette-autocomplete-action", {
            bubbles: true,
            detail: { row: row, action: row._action },
          }),
        );
        return;
      }
      if (row._disabled) {
        this.status.textContent =
          autocompleteLabelFromRow(row) + (row._note ? ": " + row._note : "");
        this.dispatchEvent(
          new CustomEvent("datasette-autocomplete-unavailable", {
            bubbles: true,
            detail: { row: row },
          }),
        );
        return;
      }
      var value = autocompleteValueFromRow(row);
      var label = autocompleteLabelFromRow(row);
      if (this.hasAttribute("multiple")) {
        // Ready for the next item
        this.input.value =
          this.listParts().before.concat([value]).join(", ") + ", ";
      } else {
        this.input.value = value;
      }
      this.input.dispatchEvent(new Event("change", { bubbles: true }));
      this.close();
      this.status.textContent = "Selected " + label;
      this.dispatchEvent(
        new CustomEvent("datasette-autocomplete-select", {
          bubbles: true,
          detail: {
            row: row,
            value: value,
            label: label,
          },
        }),
      );
    }

    close() {
      if (this.listbox) {
        this.listbox.hidden = true;
        this.listbox.textContent = "";
        this.listbox.style.maxHeight = "";
        this.listbox.classList.remove("datasette-autocomplete-list-above");
      }
      if (this.input) {
        this.input.setAttribute("aria-expanded", "false");
        this.input.removeAttribute("aria-activedescendant");
      }
      if (this.listening) {
        this.listening = false;
        window.removeEventListener("resize", this.boundPositionListbox);
        if (window.visualViewport) {
          window.visualViewport.removeEventListener(
            "resize",
            this.boundPositionListbox,
          );
        }
      }
      this.activeIndex = -1;
    }
  }

  customElements.define("datasette-autocomplete", DatasetteAutocomplete);
})();
