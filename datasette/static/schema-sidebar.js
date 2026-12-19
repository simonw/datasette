// Collapsible Schema Explorer sidebar for SQL workbench pages (Superset-style).
// Renders immediately from server-provided table_columns, then enriches with
// row counts, primary/foreign keys, views, and database switcher via Datasette JSON APIs.
(function () {
  const STORAGE_COLLAPSED = "datasette.schemaSidebar.collapsed";

  const SQLITE_KEYWORDS = new Set([
    "abort",
    "action",
    "add",
    "after",
    "all",
    "alter",
    "always",
    "analyze",
    "and",
    "as",
    "asc",
    "attach",
    "autoincrement",
    "before",
    "begin",
    "between",
    "by",
    "cascade",
    "case",
    "cast",
    "check",
    "collate",
    "column",
    "commit",
    "conflict",
    "constraint",
    "create",
    "cross",
    "current",
    "current_date",
    "current_time",
    "current_timestamp",
    "database",
    "default",
    "deferrable",
    "deferred",
    "delete",
    "desc",
    "detach",
    "distinct",
    "do",
    "drop",
    "each",
    "else",
    "end",
    "escape",
    "except",
    "exclude",
    "exclusive",
    "exists",
    "explain",
    "fail",
    "filter",
    "first",
    "following",
    "for",
    "foreign",
    "from",
    "full",
    "generated",
    "glob",
    "group",
    "groups",
    "having",
    "if",
    "ignore",
    "immediate",
    "in",
    "index",
    "indexed",
    "initially",
    "inner",
    "insert",
    "instead",
    "intersect",
    "into",
    "is",
    "isnull",
    "join",
    "key",
    "last",
    "left",
    "like",
    "limit",
    "match",
    "materialized",
    "natural",
    "no",
    "not",
    "nothing",
    "notnull",
    "null",
    "nulls",
    "of",
    "offset",
    "on",
    "or",
    "order",
    "others",
    "outer",
    "over",
    "partition",
    "plan",
    "pragma",
    "preceding",
    "primary",
    "query",
    "raise",
    "range",
    "recursive",
    "references",
    "regexp",
    "reindex",
    "release",
    "rename",
    "replace",
    "restrict",
    "returning",
    "right",
    "rollback",
    "row",
    "rows",
    "savepoint",
    "select",
    "set",
    "table",
    "temp",
    "temporary",
    "then",
    "ties",
    "to",
    "transaction",
    "trigger",
    "unbounded",
    "union",
    "unique",
    "update",
    "using",
    "vacuum",
    "values",
    "view",
    "virtual",
    "when",
    "where",
    "window",
    "with",
    "without",
  ]);

  function escapeSqliteIdent(name) {
    const str = String(name || "");
    if (
      /^[A-Za-z_][A-Za-z0-9_]*$/.test(str) &&
      !SQLITE_KEYWORDS.has(str.toLowerCase())
    ) {
      return str;
    }
    return '"' + str.replace(/"/g, '""') + '"';
  }

  function tildeEncode(str) {
    const bytes = new TextEncoder().encode(String(str || ""));
    let out = "";
    for (let i = 0; i < bytes.length; i++) {
      const b = bytes[i];
      if (
        (b >= 65 && b <= 90) ||
        (b >= 97 && b <= 122) ||
        (b >= 48 && b <= 57) ||
        b === 45 ||
        b === 95
      ) {
        out += String.fromCharCode(b);
      } else if (b === 32) {
        out += "+";
      } else {
        out += "~" + b.toString(16).toUpperCase().padStart(2, "0");
      }
    }
    return out;
  }

  function isSafeRouteSegment(seg) {
    return (
      typeof seg === "string" &&
      seg.length > 0 &&
      !seg.includes("/") &&
      !seg.includes("\\") &&
      seg !== "." &&
      seg !== ".."
    );
  }

  function formatCount(count, truncated) {
    if (count == null) return "";
    const prefix = truncated ? ">" : "";
    if (count >= 1000000) {
      return prefix + (count / 1000000).toFixed(1).replace(/\.0$/, "") + "M";
    }
    if (count >= 1000) {
      return prefix + (count / 1000).toFixed(1).replace(/\.0$/, "") + "k";
    }
    return prefix + String(count);
  }

  function isSafeRelativePath(path) {
    return (
      typeof path === "string" && path.startsWith("/") && !path.startsWith("//")
    );
  }

  function insertIntoSqlEditor(text) {
    if (window.editor && window.editor.state) {
      const state = window.editor.state;
      const sel = state.selection.main;
      const before =
        sel.from > 0 ? state.doc.sliceString(sel.from - 1, sel.from) : "";
      const needsSpace = before && !/[\s(,=.]/.test(before);
      const insertText = (needsSpace ? " " : "") + text;
      window.editor.dispatch({
        changes: { from: sel.from, to: sel.to, insert: insertText },
        selection: { anchor: sel.from + insertText.length },
      });
      window.editor.focus();
      return true;
    }
    const textarea = document.querySelector("textarea#sql-editor");
    if (textarea) {
      const start = textarea.selectionStart ?? textarea.value.length;
      const end = textarea.selectionEnd ?? textarea.value.length;
      const before = start > 0 ? textarea.value.slice(start - 1, start) : "";
      const needsSpace = before && !/[\s(,=.]/.test(before);
      const insertText = (needsSpace ? " " : "") + text;
      textarea.value =
        textarea.value.slice(0, start) + insertText + textarea.value.slice(end);
      const pos = start + insertText.length;
      textarea.setSelectionRange(pos, pos);
      textarea.focus();
      textarea.dispatchEvent(new Event("input", { bubbles: true }));
      return true;
    }
    return false;
  }

  function replaceAndRunSql(sql) {
    const form = document.querySelector("form.sql.core");
    if (!form) return;
    const textarea = form.querySelector("textarea#sql-editor");
    if (window.editor && window.editor.state && window.editor.state.doc) {
      window.editor.dispatch({
        changes: {
          from: 0,
          to: window.editor.state.doc.length,
          insert: sql,
        },
      });
    } else if (textarea) {
      textarea.value = sql;
    }
    if (typeof form.requestSubmit === "function") {
      form.requestSubmit();
    } else {
      form.submit();
    }
  }

  function createIconSvg(pathD, size) {
    const ns = "http://www.w3.org/2000/svg";
    const svg = document.createElementNS(ns, "svg");
    svg.setAttribute("aria-hidden", "true");
    svg.setAttribute("width", String(size || 14));
    svg.setAttribute("height", String(size || 14));
    svg.setAttribute("viewBox", "0 0 24 24");
    svg.setAttribute("fill", "none");
    svg.setAttribute("stroke", "currentColor");
    svg.setAttribute("stroke-width", "2");
    svg.setAttribute("stroke-linecap", "round");
    svg.setAttribute("stroke-linejoin", "round");
    const paths = Array.isArray(pathD) ? pathD : [pathD];
    paths.forEach((d) => {
      const p = document.createElementNS(ns, "path");
      p.setAttribute("d", d);
      svg.appendChild(p);
    });
    return svg;
  }

  function initSchemaSidebar() {
    const workbench = document.querySelector("[data-sql-workbench]");
    const sidebar = document.querySelector("[data-schema-sidebar]");
    if (!workbench || !sidebar) return;

    const database = sidebar.getAttribute("data-database") || "";
    const dbUrl = sidebar.getAttribute("data-database-url") || "";
    const baseUrl = sidebar.getAttribute("data-base-url") || "/";
    const pageMode = sidebar.getAttribute("data-page-mode") || "query";

    const dbTrigger = sidebar.querySelector("[data-schema-db-trigger]");
    const dbLabel = sidebar.querySelector("[data-schema-db-label]");
    const dbMenu = sidebar.querySelector("[data-schema-db-menu]");
    const tableTrigger = sidebar.querySelector("[data-schema-table-trigger]");
    const tableLabel = sidebar.querySelector("[data-schema-table-label]");
    const tableMenu = sidebar.querySelector("[data-schema-table-menu]");
    const filterInput = sidebar.querySelector("[data-schema-filter]");
    const treeContainer = sidebar.querySelector("[data-schema-tree]");
    const countBadge = sidebar.querySelector("[data-schema-count]");
    const statusToast = sidebar.querySelector("[data-schema-toast]");
    const toggleButtons = document.querySelectorAll("[data-schema-toggle]");

    let toastTimer = null;
    function showToast(message) {
      if (!statusToast) return;
      statusToast.textContent = message;
      statusToast.hidden = false;
      clearTimeout(toastTimer);
      toastTimer = setTimeout(() => {
        statusToast.hidden = true;
      }, 1500);
    }

    // Collapse / expand state
    function setCollapsed(collapsed, persist) {
      workbench.classList.toggle("is-sidebar-collapsed", collapsed);
      sidebar.setAttribute("aria-hidden", String(collapsed));
      toggleButtons.forEach((btn) => {
        btn.setAttribute("aria-expanded", String(!collapsed));
      });
      if (persist) {
        try {
          localStorage.setItem(STORAGE_COLLAPSED, collapsed ? "1" : "0");
        } catch (e) {
          // Ignore storage errors
        }
      }
    }

    let initialCollapsed = false;
    try {
      const saved = localStorage.getItem(STORAGE_COLLAPSED);
      if (saved === "1") {
        initialCollapsed = true;
      } else if (saved === null && window.innerWidth < 768) {
        initialCollapsed = true;
      }
    } catch (e) {
      initialCollapsed = window.innerWidth < 768;
    }
    setCollapsed(initialCollapsed, false);

    toggleButtons.forEach((btn) => {
      btn.addEventListener("click", () => {
        const isCollapsed = workbench.classList.contains(
          "is-sidebar-collapsed",
        );
        setCollapsed(!isCollapsed, true);
      });
    });

    // Build initial schema state from inline JSON (instant render)
    const initialDataEl = sidebar.querySelector("script[data-schema-initial]");
    let initialTableColumns = {};
    if (initialDataEl) {
      try {
        initialTableColumns =
          JSON.parse(initialDataEl.textContent || "{}") || {};
      } catch (e) {
        initialTableColumns = {};
      }
    }

    const state = {
      tables: Object.keys(initialTableColumns).map((name) => ({
        name,
        columns: Array.isArray(initialTableColumns[name])
          ? initialTableColumns[name]
          : [],
        primaryKeys: new Set(),
        foreignKeys: new Map(),
        count: null,
        countTruncated: false,
        hidden: false,
        isView: false,
      })),
      expanded: new Set(),
      showHidden: false,
      filter: "",
    };

    // All tables start collapsed by default and open only on click.

    function renderTree() {
      if (!treeContainer) return;
      treeContainer.textContent = "";

      const q = state.filter.trim().toLowerCase();
      const visibleTables = state.tables.filter((t) => {
        if (t.hidden && !state.showHidden && !q) return false;
        if (!q) return true;
        if (t.name.toLowerCase().includes(q)) return true;
        return t.columns.some((c) => c.toLowerCase().includes(q));
      });

      const hiddenCount = state.tables.filter((t) => t.hidden).length;
      if (countBadge) {
        const nonHidden = state.tables.filter((t) => !t.hidden).length;
        countBadge.textContent = String(nonHidden);
      }

      if (visibleTables.length === 0) {
        const empty = document.createElement("div");
        empty.className = "schema-empty";
        if (q) {
          empty.textContent =
            'No tables or columns match "' + state.filter.trim() + '".';
        } else {
          const msg = document.createElement("p");
          msg.className = "schema-empty-text";
          msg.textContent = "No tables in this database yet.";
          empty.appendChild(msg);
          if (pageMode !== "write") {
            const sampleBtn = document.createElement("button");
            sampleBtn.type = "button";
            sampleBtn.className = "schema-sample-btn";
            sampleBtn.textContent = "Run sample query";
            sampleBtn.addEventListener("click", () => {
              replaceAndRunSql(
                "select sqlite_version() as sqlite_version, datetime('now') as utc_now",
              );
            });
            empty.appendChild(sampleBtn);
          }
        }
        treeContainer.appendChild(empty);
        return;
      }

      const regularTables = visibleTables.filter((t) => !t.isView);
      const views = visibleTables.filter((t) => t.isView);

      function appendGroup(title, items) {
        if (!items.length) return;
        const groupLabel = document.createElement("div");
        groupLabel.className = "schema-group-label";
        groupLabel.textContent = title + " (" + items.length + ")";
        treeContainer.appendChild(groupLabel);

        const ul = document.createElement("ul");
        ul.className = "schema-table-list";

        items.forEach((table) => {
          const matchingCols = q
            ? table.columns.filter((c) => c.toLowerCase().includes(q))
            : [];
          const isExpanded =
            state.expanded.has(table.name) ||
            (q.length > 0 && matchingCols.length > 0);

          const li = document.createElement("li");
          li.className =
            "schema-table-item" + (isExpanded ? " is-expanded" : "");

          const row = document.createElement("div");
          row.className = "schema-table-row";

          // Expand button + table name
          const toggleBtn = document.createElement("button");
          toggleBtn.type = "button";
          toggleBtn.className = "schema-table-toggle";
          toggleBtn.setAttribute("aria-expanded", String(isExpanded));
          toggleBtn.title = "Toggle columns for " + table.name;

          const chevron = createIconSvg("m9 18 6-6-6-6", 13);
          chevron.classList.add("schema-chevron");
          toggleBtn.appendChild(chevron);

          const nameSpan = document.createElement("span");
          nameSpan.className = "schema-table-name";
          nameSpan.textContent = table.name;
          toggleBtn.appendChild(nameSpan);

          if (table.count != null) {
            const countSpan = document.createElement("span");
            countSpan.className = "schema-row-count";
            countSpan.textContent = formatCount(
              table.count,
              table.countTruncated,
            );
            countSpan.title =
              (table.countTruncated ? "More than " : "") +
              table.count.toLocaleString() +
              " rows";
            toggleBtn.appendChild(countSpan);
          }

          toggleBtn.addEventListener("click", () => {
            if (state.expanded.has(table.name)) {
              state.expanded.delete(table.name);
            } else {
              state.expanded.add(table.name);
            }
            renderTree();
          });
          row.appendChild(toggleBtn);

          // Hover quick actions: Insert, Preview, Open Table
          const actions = document.createElement("div");
          actions.className = "schema-row-actions";

          const insertBtn = document.createElement("button");
          insertBtn.type = "button";
          insertBtn.className = "schema-icon-btn";
          insertBtn.title = "Insert table name into SQL";
          insertBtn.setAttribute("aria-label", "Insert " + table.name);
          insertBtn.appendChild(createIconSvg(["M12 5v14", "M5 12h14"], 13));
          insertBtn.addEventListener("click", (ev) => {
            ev.stopPropagation();
            const ident = escapeSqliteIdent(table.name);
            if (insertIntoSqlEditor(ident)) {
              showToast("Inserted " + ident);
            }
          });
          actions.appendChild(insertBtn);

          if (pageMode !== "write") {
            const previewBtn = document.createElement("button");
            previewBtn.type = "button";
            previewBtn.className = "schema-icon-btn";
            previewBtn.title = "Preview top 50 rows";
            previewBtn.setAttribute("aria-label", "Preview " + table.name);
            previewBtn.appendChild(createIconSvg("M6 4l14 8-14 8V4z", 12));
            previewBtn.addEventListener("click", (ev) => {
              ev.stopPropagation();
              const sql =
                "select * from " + escapeSqliteIdent(table.name) + " limit 50";
              replaceAndRunSql(sql);
            });
            actions.appendChild(previewBtn);
          }

          if (isSafeRelativePath(dbUrl)) {
            const openLink = document.createElement("a");
            openLink.className = "schema-icon-btn";
            openLink.href =
              dbUrl.replace(/\/$/, "") + "/" + tildeEncode(table.name);
            openLink.title = "Open table view";
            openLink.setAttribute("aria-label", "Open " + table.name);
            openLink.appendChild(
              createIconSvg(["M7 17 17 7", "M7 7h10v10"], 12),
            );
            actions.appendChild(openLink);
          }

          row.appendChild(actions);
          li.appendChild(row);

          // Columns list
          if (isExpanded) {
            const colUl = document.createElement("ul");
            colUl.className = "schema-col-list";

            const colsToShow =
              q && !table.name.toLowerCase().includes(q)
                ? matchingCols
                : table.columns;

            if (colsToShow.length === 0) {
              const noCol = document.createElement("li");
              noCol.className = "schema-col-empty";
              noCol.textContent = table.isView
                ? "Click ▶ to inspect view columns"
                : "No columns";
              colUl.appendChild(noCol);
            } else {
              colsToShow.forEach((colName) => {
                const colLi = document.createElement("li");
                colLi.className = "schema-col-item";

                const colBtn = document.createElement("button");
                colBtn.type = "button";
                colBtn.className = "schema-col-btn";
                colBtn.title = "Click to insert " + colName + " into SQL";

                const colNameSpan = document.createElement("span");
                colNameSpan.className = "schema-col-name";
                colNameSpan.textContent = colName;
                colBtn.appendChild(colNameSpan);

                if (table.primaryKeys.has(colName)) {
                  const pk = document.createElement("span");
                  pk.className = "schema-col-badge schema-col-pk";
                  pk.textContent = "PK";
                  pk.title = "Primary key";
                  colBtn.appendChild(pk);
                } else if (table.foreignKeys.has(colName)) {
                  const fk = document.createElement("span");
                  fk.className = "schema-col-badge schema-col-fk";
                  fk.textContent = "FK";
                  fk.title = "References " + table.foreignKeys.get(colName);
                  colBtn.appendChild(fk);
                }

                const plusHint = document.createElement("span");
                plusHint.className = "schema-col-insert";
                plusHint.textContent = "+";
                plusHint.setAttribute("aria-hidden", "true");
                colBtn.appendChild(plusHint);

                colBtn.addEventListener("click", () => {
                  const ident = escapeSqliteIdent(colName);
                  if (insertIntoSqlEditor(ident)) {
                    showToast("Inserted " + ident);
                  }
                });

                colLi.appendChild(colBtn);
                colUl.appendChild(colLi);
              });
            }
            li.appendChild(colUl);
          }

          ul.appendChild(li);
        });

        treeContainer.appendChild(ul);
      }

      appendGroup("Tables", regularTables);
      appendGroup("Views", views);

      if (hiddenCount > 0 && !q) {
        const hiddenToggle = document.createElement("button");
        hiddenToggle.type = "button";
        hiddenToggle.className = "schema-hidden-toggle";
        hiddenToggle.textContent = state.showHidden
          ? "Hide " +
            hiddenCount +
            " internal table" +
            (hiddenCount === 1 ? "" : "s")
          : "Show " +
            hiddenCount +
            " hidden table" +
            (hiddenCount === 1 ? "" : "s");
        hiddenToggle.addEventListener("click", () => {
          state.showHidden = !state.showHidden;
          renderTree();
        });
        treeContainer.appendChild(hiddenToggle);
      }
    }

    if (filterInput) {
      filterInput.addEventListener("input", () => {
        state.filter = filterInput.value;
        renderTree();
      });
    }

    function detectCurrentTableFromSql() {
      const textarea = document.querySelector("textarea#sql-editor");
      const pre = document.querySelector("pre#sql-query");
      const sql =
        (window.editor && window.editor.state && window.editor.state.doc
          ? window.editor.state.doc.toString()
          : "") ||
        (textarea && textarea.value) ||
        (pre && pre.textContent) ||
        "";
      const match = sql.match(
        /\bfrom\s+(?:\[([^\]]+)\]|"([^"]+)"|`([^`]+)`|([A-Za-z_][A-Za-z0-9_]*))/i,
      );
      if (!match) return "";
      return match[1] || match[2] || match[3] || match[4] || "";
    }

    // Anchored dropdown helpers (always opens directly below the clicked button
    // and caps height so it never overflows above or outside the viewport).
    const allDropdowns = [
      { trigger: dbTrigger, menu: dbMenu },
      { trigger: tableTrigger, menu: tableMenu },
    ].filter((d) => d.trigger && d.menu);

    function closeAllDropdowns() {
      allDropdowns.forEach(({ trigger, menu }) => {
        menu.hidden = true;
        trigger.setAttribute("aria-expanded", "false");
      });
    }

    function toggleDropdown(trigger, menu) {
      const willOpen = menu.hidden;
      closeAllDropdowns();
      if (!willOpen) return;
      const rect = trigger.getBoundingClientRect();
      const availableBelow = Math.max(
        120,
        Math.floor(window.innerHeight - rect.bottom - 16),
      );
      menu.style.maxHeight = Math.min(280, availableBelow) + "px";
      menu.hidden = false;
      trigger.setAttribute("aria-expanded", "true");
    }

    allDropdowns.forEach(({ trigger, menu }) => {
      trigger.addEventListener("click", (ev) => {
        ev.stopPropagation();
        toggleDropdown(trigger, menu);
      });
    });

    document.addEventListener("click", (ev) => {
      if (!ev.target.closest || !ev.target.closest("[data-schema-dropdown]")) {
        closeAllDropdowns();
      }
    });

    document.addEventListener("keydown", (ev) => {
      if (ev.key === "Escape") {
        closeAllDropdowns();
      }
    });

    function selectTable(chosen) {
      if (!chosen) return;
      if (tableLabel) tableLabel.textContent = chosen;
      closeAllDropdowns();
      state.expanded.clear();
      state.expanded.add(chosen);
      renderTree();
      const sql = "select * from " + escapeSqliteIdent(chosen) + " limit 50";
      if (pageMode === "write") {
        const textarea = document.querySelector("textarea#sql-editor");
        if (window.editor && window.editor.state && window.editor.state.doc) {
          window.editor.dispatch({
            changes: {
              from: 0,
              to: window.editor.state.doc.length,
              insert: sql,
            },
          });
          window.editor.focus();
        } else if (textarea) {
          textarea.value = sql;
          textarea.focus();
        }
      } else {
        replaceAndRunSql(sql);
      }
    }

    function attachDropdownFilter(menu, totalItems) {
      if (totalItems <= 8) return;
      const searchWrap = document.createElement("div");
      searchWrap.className = "schema-dropdown-search-wrap";
      const searchInput = document.createElement("input");
      searchInput.type = "search";
      searchInput.className = "schema-dropdown-search";
      searchInput.placeholder = "Filter...";
      searchInput.setAttribute("aria-label", "Filter options");
      searchInput.addEventListener("click", (ev) => ev.stopPropagation());
      searchInput.addEventListener("input", () => {
        const q = searchInput.value.trim().toLowerCase();
        menu.querySelectorAll(".schema-dropdown-option").forEach((opt) => {
          const text = (opt.textContent || "").toLowerCase();
          opt.hidden = Boolean(q && !text.includes(q));
        });
      });
      searchWrap.appendChild(searchInput);
      menu.insertBefore(searchWrap, menu.firstChild);
    }

    function populateTableSelect() {
      if (!tableMenu) return;
      const activeTable = detectCurrentTableFromSql();
      const nonHiddenTables = state.tables.filter(
        (t) => !t.hidden && !t.isView,
      );
      const views = state.tables.filter((t) => !t.hidden && t.isView);

      tableMenu.textContent = "";
      let matchedName = "";
      const frag = document.createDocumentFragment();

      function addGroup(label, items) {
        if (!items.length) return;
        const groupEl = document.createElement("div");
        groupEl.className = "schema-dropdown-group";
        groupEl.textContent = label;
        frag.appendChild(groupEl);

        items.forEach((t) => {
          const isSelected =
            activeTable && t.name.toLowerCase() === activeTable.toLowerCase();
          if (isSelected) matchedName = t.name;

          const itemBtn = document.createElement("button");
          itemBtn.type = "button";
          itemBtn.className =
            "schema-dropdown-option" + (isSelected ? " is-selected" : "");
          itemBtn.setAttribute("role", "option");
          itemBtn.setAttribute("aria-selected", String(Boolean(isSelected)));
          itemBtn.title = t.name;

          const nameSpan = document.createElement("span");
          nameSpan.className = "schema-dropdown-option-name";
          nameSpan.textContent = t.name;
          itemBtn.appendChild(nameSpan);

          if (t.count != null) {
            const countSpan = document.createElement("span");
            countSpan.className = "schema-dropdown-option-meta";
            countSpan.textContent = formatCount(t.count, t.countTruncated);
            itemBtn.appendChild(countSpan);
          }

          itemBtn.addEventListener("click", () => selectTable(t.name));
          frag.appendChild(itemBtn);
        });
      }

      const totalVisible = nonHiddenTables.length + views.length;
      if (totalVisible === 0) {
        const empty = document.createElement("div");
        empty.className = "schema-dropdown-empty";
        empty.textContent = "No tables available";
        frag.appendChild(empty);
      } else {
        addGroup("Tables", nonHiddenTables);
        addGroup("Views", views);
      }

      tableMenu.appendChild(frag);
      attachDropdownFilter(tableMenu, totalVisible);

      if (tableLabel) {
        tableLabel.textContent = matchedName || "Choose a table...";
      }
    }

    // Initial render immediately with server-provided schema
    populateTableSelect();
    renderTree();

    // Enrich with row counts, PKs, FKs, and views from /{database}.json
    if (isSafeRelativePath(dbUrl)) {
      fetch(dbUrl.replace(/\/$/, "") + ".json", {
        headers: { Accept: "application/json" },
      })
        .then((res) => (res.ok ? res.json() : null))
        .then((data) => {
          if (!data || !Array.isArray(data.tables)) return;
          const enriched = [];
          data.tables.forEach((t) => {
            const fks = new Map();
            if (t.foreign_keys && Array.isArray(t.foreign_keys.outgoing)) {
              t.foreign_keys.outgoing.forEach((fk) => {
                if (fk.column && fk.other_table) {
                  fks.set(
                    fk.column,
                    fk.other_table +
                      (fk.other_column ? "." + fk.other_column : ""),
                  );
                }
              });
            }
            enriched.push({
              name: t.name,
              columns: Array.isArray(t.columns) ? t.columns : [],
              primaryKeys: new Set(
                Array.isArray(t.primary_keys) ? t.primary_keys : [],
              ),
              foreignKeys: fks,
              count: t.count,
              countTruncated: Boolean(t.count_truncated),
              hidden: Boolean(t.hidden),
              isView: false,
            });
          });
          if (Array.isArray(data.views)) {
            data.views.forEach((v) => {
              enriched.push({
                name: v.name,
                columns: [],
                primaryKeys: new Set(),
                foreignKeys: new Map(),
                count: null,
                countTruncated: false,
                hidden: false,
                isView: true,
              });
            });
          }
          state.tables = enriched;
          populateTableSelect();
          renderTree();
        })
        .catch(() => {
          // Keep initial server-provided schema on network error
        });
    }

    // Populate database switcher from /-/databases.json
    function renderDbMenu(list) {
      if (!dbMenu) return;
      dbMenu.textContent = "";
      let count = 0;
      const frag = document.createDocumentFragment();
      list.forEach((db) => {
        const name = db && db.name ? String(db.name) : "";
        let targetUrl = "";
        if (db && isSafeRouteSegment(db.route)) {
          targetUrl = baseUrl.replace(/\/$/, "") + "/" + db.route;
        } else if (db && isSafeRelativePath(db.path)) {
          targetUrl = db.path;
        }
        if (!name || !isSafeRelativePath(targetUrl)) return;
        count += 1;
        const isCurrent = name === database;
        const btn = document.createElement("button");
        btn.type = "button";
        btn.className =
          "schema-dropdown-option" + (isCurrent ? " is-selected" : "");
        btn.setAttribute("role", "option");
        btn.setAttribute("aria-selected", String(isCurrent));
        btn.title = name;

        const nameSpan = document.createElement("span");
        nameSpan.className = "schema-dropdown-option-name";
        nameSpan.textContent = name;
        btn.appendChild(nameSpan);

        btn.addEventListener("click", () => {
          closeAllDropdowns();
          if (isCurrent) return;
          const clean = targetUrl.replace(/\/$/, "");
          if (pageMode === "query") {
            window.location.href = clean + "/-/query";
          } else if (pageMode === "write") {
            window.location.href = clean + "/-/execute-write";
          } else {
            window.location.href = clean;
          }
        });
        frag.appendChild(btn);
      });
      dbMenu.appendChild(frag);
      attachDropdownFilter(dbMenu, count);
      if (dbTrigger) {
        dbTrigger.disabled = count <= 1;
      }
    }

    if (dbMenu && isSafeRelativePath(dbUrl)) {
      renderDbMenu([{ name: database, path: dbUrl }]);
    }

    if (dbMenu && isSafeRelativePath(baseUrl)) {
      const dbsUrl = baseUrl.replace(/\/$/, "") + "/-/databases.json";
      fetch(dbsUrl, { headers: { Accept: "application/json" } })
        .then((res) => (res.ok ? res.json() : null))
        .then((data) => {
          const list = Array.isArray(data)
            ? data
            : data && Array.isArray(data.databases)
              ? data.databases
              : [];
          if (!list.length) return;
          renderDbMenu(list);
          if (dbLabel) dbLabel.textContent = database;
        })
        .catch(() => {
          // Leave current database option in place
        });
    }
  }

  window.addEventListener("DOMContentLoaded", initSchemaSidebar);
})();
