let columnChooserInstanceCounter = 0;
let columnChooserActionsCounter = 0;

const ACTIONS_ICON = `<svg aria-hidden="true" width="16" height="16" viewBox="0 0 24 24" fill="currentColor">
  <circle cx="5" cy="12" r="2"/>
  <circle cx="12" cy="12" r="2"/>
  <circle cx="19" cy="12" r="2"/>
</svg>`;

class ColumnChooser extends HTMLElement {
  constructor() {
    super();
    this.titleId = `column-chooser-title-${++columnChooserInstanceCounter}`;

    // State
    this._items = [];
    this._checked = new Set();
    this._savedItems = null;
    this._savedChecked = null;
    this._onApply = null;
    // Relationship columns: {value: {label, via}}
    this._labels = new Map();
    // Always shown, listed first, such as primary keys: {value, note}
    this._fixed = [];
    this._actions = null;
    this._expanded = null;
  }

  connectedCallback() {
    if (this._modal) return;
    this.innerHTML = `
      <datasette-modal><dialog aria-labelledby="${this.titleId}">
          <div class="modal-header">
            <span class="modal-title" id="${this.titleId}">Choose columns</span>
            <span class="modal-meta"></span>
          </div>
          <div class="list-toolbar">
            <button class="select-all">Select all</button>
            <button class="deselect-all">Deselect all</button>
            <button class="reset-columns" hidden>Reset to default</button>
          </div>
          <div class="modal-body list-wrap">
            <ul class="drag-list"></ul>
          </div>
          <div class="modal-footer">
            <span class="footer-info"></span>
            <button class="modal-btn modal-btn-ghost">Cancel</button>
            <button class="modal-btn modal-btn-primary">Apply</button>
          </div>
      </dialog></datasette-modal>
    `;

    // DOM refs
    this._modal = this.querySelector("datasette-modal");
    this._dragList = this.querySelector(".drag-list");
    this._selectAllBtn = this.querySelector(".select-all");
    this._deselectAllBtn = this.querySelector(".deselect-all");
    this._resetBtn = this.querySelector(".reset-columns");
    this._cancelBtn = this.querySelector(".modal-btn-ghost");
    this._applyBtn = this.querySelector(".modal-btn-primary");
    this._countEl = this.querySelector(".modal-meta");
    this._footerEl = this.querySelector(".footer-info");

    // Event listeners
    this._selectAllBtn.addEventListener("click", () => this._selectAll());
    this._deselectAllBtn.addEventListener("click", () => this._deselectAll());
    this._resetBtn.addEventListener("click", () => {
      this._modal.close();
      if (this._onReset) this._onReset();
    });
    this._cancelBtn.addEventListener("click", () =>
      this._modal.requestClose("cancel"),
    );
    this._applyBtn.addEventListener("click", () => this._apply());
    DatasetteDragReorder.attach(this._dragList, {
      // Not the fixed ones, so that positions are positions in this._items
      itemSelector: ".drag-item:not(.is-fixed)",
      onReorder: ({ from, to }) => {
        this._items.splice(to, 0, this._items.splice(from, 1)[0]);
      },
    });
    this._modal.beforeClose = () => {
      this._items = this._savedItems ? [...this._savedItems] : this._items;
      this._checked = this._savedChecked
        ? new Set(this._savedChecked)
        : this._checked;
      return true;
    };
  }

  /**
   * Open the column chooser dialog.
   * @param {Object} opts
   * @param {string[]} opts.columns - All available column names, in display order.
   * @param {string[]} opts.selected - Column names that should be pre-checked.
   * @param {{value: string, label: string, via: string}[]} [opts.relationships] -
   *   Relationship columns among opts.columns, by value, such as m2m:movie_actors,
   *   shown with their label and a muted "via" note.
   * @param {{value: string, note: string}[]} [opts.fixed] - Columns that are
   *   always shown, such as primary keys, listed first and ticked, with a
   *   muted note such as "primary key". They cannot be unticked or moved.
   * @param {function(string): ?{type: ?string, description: ?string, items: Object[]}} [opts.actions] -
   *   Returns the actions for a column, or null for none. Columns with
   *   actions get a button that lists them under the column. Each item has a
   *   label and an href or an onClick(event), and keepOpen: true if this
   *   dialog should stay open behind whatever it does.
   * @param {function(string[]): void} opts.onApply - Called with the selected columns in order when Apply is clicked.
   * @param {function(): void} [opts.onReset] - If given, a "Reset to default" button is shown, and this is called when it is clicked.
   */
  async open({
    columns,
    selected = [],
    relationships = [],
    fixed = [],
    actions = null,
    onApply,
    onReset,
  }) {
    if (!(await DatasetteModal.loadStyles("drag-reorder", "column-chooser")))
      return;
    this._items = [...columns];
    this._checked = new Set(selected);
    this._labels = new Map(relationships.map((r) => [r.value, r]));
    this._fixed = [...fixed];
    this._actions = actions;
    this._expanded = null;
    this._onApply = onApply || null;
    this._onReset = onReset || null;
    this._resetBtn.hidden = !this._onReset;

    // Save state for cancel/restore
    this._savedItems = [...this._items];
    this._savedChecked = new Set(this._checked);

    this._render();
    this._modal.show();
  }

  /**
   * The columns that Apply would show, in order, if they are not the ones
   * the dialog opened with, otherwise null.
   * @returns {?string[]}
   */
  pendingColumns() {
    const selected = this._items.filter((col) => this._checked.has(col));
    const saved = (this._savedItems || []).filter((col) =>
      this._savedChecked.has(col),
    );
    const same =
      selected.length === saved.length &&
      selected.every((col, i) => col === saved[i]);
    return same ? null : selected;
  }

  /** Close the dialog without applying anything */
  close(options) {
    this._modal.close(options);
  }

  // ── Internal methods ──

  _selectAll() {
    this._items.forEach((col) => this._checked.add(col));
    this._dragList
      .querySelectorAll('input[type="checkbox"]:not(:disabled)')
      .forEach((cb) => {
        cb.checked = true;
      });
    this._updateCounts();
  }

  _deselectAll() {
    this._checked.clear();
    this._dragList
      .querySelectorAll('input[type="checkbox"]:not(:disabled)')
      .forEach((cb) => {
        cb.checked = false;
      });
    this._updateCounts();
  }

  _apply() {
    const selected = this._items.filter((col) => this._checked.has(col));
    this._modal.close();
    if (this._onApply) {
      this._onApply(selected);
    }
  }

  _render() {
    this._dragList.innerHTML = "";
    this._fixed.forEach(({ value, note }) => {
      const li = this._renderItem(value, value, note);
      li.classList.add("is-fixed");
      const check = li.querySelector("input");
      check.checked = true;
      check.disabled = true;
      // Lines up with the rows that can be dragged
      const spacer = document.createElement("span");
      spacer.className = "drag-handle";
      li.prepend(spacer);
      this._dragList.appendChild(li);
    });
    this._items.forEach((col) => {
      const relationship = this._labels.get(col);
      const label = relationship ? relationship.label : col;
      const li = this._renderItem(
        col,
        label,
        relationship ? relationship.via : null,
      );
      const handle = DatasetteDragReorder.createHandle({
        label: `Reorder ${label}`,
      });
      handle.classList.add("drag-handle");
      li.prepend(handle);

      const check = li.querySelector("input");
      check.checked = this._checked.has(col);
      check.addEventListener("change", (e) => {
        e.target.checked ? this._checked.add(col) : this._checked.delete(col);
        this._updateCounts();
      });

      this._dragList.appendChild(li);
    });

    this._updateCounts();
  }

  _renderItem(value, label, note) {
    const li = document.createElement("li");
    li.className = "drag-item";
    li.innerHTML = `
      <label class="drag-item-content">
        <span class="drag-item-check">
          <input type="checkbox">
        </span>
        <span class="drag-item-label"></span>
        <span class="drag-item-via"></span>
      </label>
    `;
    li.querySelector(".drag-item-label").textContent = label;
    const via = li.querySelector(".drag-item-via");
    if (note) via.textContent = note;
    else via.remove();

    const actions = this._actions ? this._actions(value) : null;
    if (actions) {
      const panelId = `${this.titleId}-actions-${++columnChooserActionsCounter}`;
      const toggle = document.createElement("button");
      toggle.type = "button";
      toggle.className = "drag-item-actions-toggle";
      toggle.setAttribute("aria-label", `Actions for column ${label}`);
      toggle.setAttribute("aria-expanded", "false");
      toggle.setAttribute("aria-controls", panelId);
      toggle.innerHTML = ACTIONS_ICON;
      toggle.addEventListener("click", () => this._toggleActions(li, value));
      li.appendChild(toggle);

      const panel = document.createElement("div");
      panel.className = "drag-item-actions";
      panel.id = panelId;
      panel.hidden = true;
      li.appendChild(panel);
    }
    return li;
  }

  _toggleActions(li, value) {
    const opening = this._expanded !== li;
    if (this._expanded) this._collapse(this._expanded);
    if (!opening) return;
    this._expanded = li;
    const toggle = li.querySelector(".drag-item-actions-toggle");
    const panel = li.querySelector(".drag-item-actions");
    // Built now, so that they are right for the page as it is
    this._fillActions(panel, this._actions(value) || { items: [] });
    toggle.setAttribute("aria-expanded", "true");
    panel.hidden = false;
    li.classList.add("is-expanded");
    li.scrollIntoView({ block: "nearest" });
  }

  _collapse(li) {
    li.classList.remove("is-expanded");
    li.querySelector(".drag-item-actions-toggle").setAttribute(
      "aria-expanded",
      "false",
    );
    li.querySelector(".drag-item-actions").hidden = true;
    if (this._expanded === li) this._expanded = null;
  }

  _fillActions(panel, { type, description, items }) {
    panel.innerHTML = "";
    if (type) {
      const typeEl = document.createElement("p");
      typeEl.className = "drag-item-actions-type";
      typeEl.textContent = type;
      panel.appendChild(typeEl);
    }
    if (description) {
      const descriptionEl = document.createElement("p");
      descriptionEl.className = "drag-item-actions-description";
      descriptionEl.textContent = description;
      panel.appendChild(descriptionEl);
    }
    if (!items.length) {
      const none = document.createElement("p");
      none.className = "drag-item-actions-none";
      none.textContent = "No actions available";
      panel.appendChild(none);
      return;
    }
    const list = document.createElement("ul");
    items.forEach((item) => {
      const action = document.createElement(item.href ? "a" : "button");
      if (item.href) {
        action.href = item.href;
        // Built from the address bar, so table.js leaves its columns alone
        action.dataset.keepColumns = "1";
      } else {
        action.type = "button";
      }
      action.textContent = item.label;
      action.addEventListener("click", (ev) => {
        if (!item.onClick) return;
        try {
          item.onClick.call(action, ev);
        } finally {
          if (!item.keepOpen) this._modal.close({ restoreFocus: false });
        }
      });
      const li = document.createElement("li");
      li.appendChild(action);
      list.appendChild(li);
    });
    panel.appendChild(list);
  }
  _updateCounts() {
    const n = this._checked.size;
    this._countEl.textContent = `${n} of ${this._items.length} selected`;
    this._footerEl.textContent = `${this._items.length} columns`;
  }
}

customElements.define("column-chooser", ColumnChooser);
