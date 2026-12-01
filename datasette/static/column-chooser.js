let columnChooserInstanceCounter = 0;

class ColumnChooser extends HTMLElement {
  constructor() {
    super();
    this.titleId = `column-chooser-title-${++columnChooserInstanceCounter}`;

    // State: one section per list. Items are dragged within their own
    // section: the table's columns, then its relationship columns
    this._sections = [];
    this._saved = null;
    this._onApply = null;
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
          </div>
          <div class="modal-body list-wrap">
            <ul class="drag-list"></ul>
            <div class="drag-section" hidden>
              <h3 class="drag-section-title">Related rows</h3>
              <p class="drag-section-hint">Columns for related tables, shown after the table's own columns</p>
              <ul class="drag-list drag-list-related"></ul>
            </div>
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
    this._columnsList = this.querySelector(".drag-list");
    this._relatedSection = this.querySelector(".drag-section");
    this._relatedList = this.querySelector(".drag-list-related");
    this._selectAllBtn = this.querySelector(".select-all");
    this._deselectAllBtn = this.querySelector(".deselect-all");
    this._cancelBtn = this.querySelector(".modal-btn-ghost");
    this._applyBtn = this.querySelector(".modal-btn-primary");
    this._countEl = this.querySelector(".modal-meta");
    this._footerEl = this.querySelector(".footer-info");

    // Event listeners
    this._selectAllBtn.addEventListener("click", () => this._selectAll());
    this._deselectAllBtn.addEventListener("click", () => this._deselectAll());
    this._cancelBtn.addEventListener("click", () =>
      this._modal.requestClose("cancel"),
    );
    this._applyBtn.addEventListener("click", () => this._apply());
    // Each list is reordered on its own
    [this._columnsList, this._relatedList].forEach((list, i) => {
      DatasetteDragReorder.attach(list, {
        itemSelector: ".drag-item",
        onReorder: ({ from, to }) => {
          const items = this._sections[i].items;
          items.splice(to, 0, items.splice(from, 1)[0]);
        },
      });
    });
    this._modal.beforeClose = () => {
      if (this._saved) {
        this._sections.forEach((section, i) => {
          section.items = [...this._saved[i].items];
          section.checked = new Set(this._saved[i].checked);
        });
      }
      return true;
    };
  }

  /**
   * Open the column chooser dialog.
   * @param {Object} opts
   * @param {string[]} opts.columns - All available column names, in display order.
   * @param {string[]} opts.selected - Column names that should be pre-checked.
   * @param {{value: string, label: string, via: string, checked: boolean}[]} [opts.related] -
   *   Relationship columns, in display order, listed in a section of their own.
   * @param {function(string[], string[]): void} opts.onApply - Called with the selected
   *   columns in order, then the values of the selected relationship columns in order,
   *   when Apply is clicked.
   */
  open({ columns, selected = [], related = [], onApply }) {
    const vias = new Map(related.map((r) => [r.value, r]));
    this._sections = [
      {
        list: this._columnsList,
        items: [...columns],
        checked: new Set(selected),
        label: (item) => [item, null],
      },
      {
        list: this._relatedList,
        items: related.map((r) => r.value),
        checked: new Set(related.filter((r) => r.checked).map((r) => r.value)),
        label: (item) => [vias.get(item).label, vias.get(item).via],
      },
    ];
    this._relatedSection.hidden = related.length === 0;
    this._onApply = onApply || null;

    // Save state for cancel/restore
    this._saved = this._sections.map((section) => ({
      items: [...section.items],
      checked: new Set(section.checked),
    }));

    this._render();
    this._modal.show();
  }

  // ── Internal methods ──

  _selectAll() {
    this._sections.forEach((section) => {
      section.items.forEach((item) => section.checked.add(item));
    });
    this.querySelectorAll('.drag-list input[type="checkbox"]').forEach((cb) => {
      cb.checked = true;
    });
    this._updateCounts();
  }

  _deselectAll() {
    this._sections.forEach((section) => section.checked.clear());
    this.querySelectorAll('.drag-list input[type="checkbox"]').forEach((cb) => {
      cb.checked = false;
    });
    this._updateCounts();
  }

  _apply() {
    const [columns, related] = this._sections.map((section) =>
      section.items.filter((item) => section.checked.has(item)),
    );
    this._modal.close();
    if (this._onApply) {
      this._onApply(columns, related);
    }
  }

  _render() {
    this._sections.forEach((section) => this._renderSection(section));
    this._updateCounts();
  }

  _renderSection(section) {
    section.list.innerHTML = "";
    section.items.forEach((col) => {
      const li = document.createElement("li");
      li.className = "drag-item";
      li.innerHTML = `
        <label class="drag-item-content">
          <span class="drag-item-check">
            <input type="checkbox" ${section.checked.has(col) ? "checked" : ""}>
          </span>
          <span class="drag-item-label"></span>
          <span class="drag-item-via"></span>
        </label>
      `;
      const [label, via] = section.label(col);
      const handle = DatasetteDragReorder.createHandle({
        label: `Reorder ${label}`,
      });
      handle.classList.add("drag-handle");
      li.prepend(handle);

      li.querySelector(".drag-item-label").textContent = label;
      const viaEl = li.querySelector(".drag-item-via");
      if (via) viaEl.textContent = via;
      else viaEl.remove();

      li.querySelector("input").addEventListener("change", (e) => {
        e.target.checked
          ? section.checked.add(col)
          : section.checked.delete(col);
        this._updateCounts();
      });

      section.list.appendChild(li);
    });
  }

  _updateCounts() {
    const total = this._sections.reduce((n, s) => n + s.items.length, 0);
    const checked = this._sections.reduce((n, s) => n + s.checked.size, 0);
    this._countEl.textContent = `${checked} of ${total} selected`;
    this._footerEl.textContent = `${total} columns`;
  }
}

customElements.define("column-chooser", ColumnChooser);
