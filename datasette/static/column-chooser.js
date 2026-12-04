// Defines the <datasette-modal> element this uses
import "datasette/modal.js";
import * as dragReorder from "datasette/drag-reorder.js";

let columnChooserInstanceCounter = 0;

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
    dragReorder.attach(this._dragList, {
      itemSelector: ".drag-item",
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
   * @param {function(string[]): void} opts.onApply - Called with the selected columns in order when Apply is clicked.
   * @param {function(): void} [opts.onReset] - If given, a "Reset to default" button is shown, and this is called when it is clicked.
   */
  open({ columns, selected = [], relationships = [], onApply, onReset }) {
    this._items = [...columns];
    this._checked = new Set(selected);
    this._labels = new Map(relationships.map((r) => [r.value, r]));
    this._onApply = onApply || null;
    this._onReset = onReset || null;
    this._resetBtn.hidden = !this._onReset;

    // Save state for cancel/restore
    this._savedItems = [...this._items];
    this._savedChecked = new Set(this._checked);

    this._render();
    this._modal.show();
  }

  // ── Internal methods ──

  _selectAll() {
    this._items.forEach((col) => this._checked.add(col));
    this._dragList.querySelectorAll('input[type="checkbox"]').forEach((cb) => {
      cb.checked = true;
    });
    this._updateCounts();
  }

  _deselectAll() {
    this._checked.clear();
    this._dragList.querySelectorAll('input[type="checkbox"]').forEach((cb) => {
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
    this._items.forEach((col) => {
      const li = document.createElement("li");
      li.className = "drag-item";
      li.innerHTML = `
        <label class="drag-item-content">
          <span class="drag-item-check">
            <input type="checkbox" ${this._checked.has(col) ? "checked" : ""}>
          </span>
          <span class="drag-item-label"></span>
          <span class="drag-item-via"></span>
        </label>
      `;
      const relationship = this._labels.get(col);
      const label = relationship ? relationship.label : col;
      const handle = dragReorder.createHandle({
        label: `Reorder ${label}`,
      });
      handle.classList.add("drag-handle");
      li.prepend(handle);

      li.querySelector(".drag-item-label").textContent = label;
      const via = li.querySelector(".drag-item-via");
      if (relationship) via.textContent = relationship.via;
      else via.remove();

      li.querySelector("input").addEventListener("change", (e) => {
        e.target.checked ? this._checked.add(col) : this._checked.delete(col);
        this._updateCounts();
      });

      this._dragList.appendChild(li);
    });

    this._updateCounts();
  }

  _updateCounts() {
    const n = this._checked.size;
    this._countEl.textContent = `${n} of ${this._items.length} selected`;
    this._footerEl.textContent = `${this._items.length} columns`;
  }
}

customElements.define("column-chooser", ColumnChooser);
