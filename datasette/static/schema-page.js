// Progressive enhancement for /-/schema: splits raw SQLite DDL into
// searchable, copyable object cards (Tables, Views, Indexes, Triggers)
// with a toggle back to the full raw SQL view.
(function () {
  function splitStatements(sql) {
    if (!sql) return [];
    const statements = [];
    let current = "";
    let inSingle = false;
    let inDouble = false;
    let inBracket = false;
    let inLineComment = false;
    let inBlockComment = false;

    for (let i = 0; i < sql.length; i++) {
      const ch = sql[i];
      const next = sql[i + 1] || "";

      if (inLineComment) {
        current += ch;
        if (ch === "\n") inLineComment = false;
        continue;
      }
      if (inBlockComment) {
        current += ch;
        if (ch === "*" && next === "/") {
          current += next;
          i++;
          inBlockComment = false;
        }
        continue;
      }
      if (!inSingle && !inDouble && !inBracket) {
        if (ch === "-" && next === "-") {
          inLineComment = true;
          current += ch + next;
          i++;
          continue;
        }
        if (ch === "/" && next === "*") {
          inBlockComment = true;
          current += ch + next;
          i++;
          continue;
        }
      }

      if (ch === "'" && !inDouble && !inBracket) {
        inSingle = !inSingle;
        current += ch;
        continue;
      }
      if (ch === '"' && !inSingle && !inBracket) {
        inDouble = !inDouble;
        current += ch;
        continue;
      }
      if (ch === "[" && !inSingle && !inDouble) {
        inBracket = true;
        current += ch;
        continue;
      }
      if (ch === "]" && inBracket) {
        inBracket = false;
        current += ch;
        continue;
      }

      current += ch;
      if (ch === ";" && !inSingle && !inDouble && !inBracket) {
        const trimmed = current.trim();
        if (trimmed) statements.push(trimmed);
        current = "";
      }
    }
    const rest = current.trim();
    if (rest) statements.push(rest);
    return statements;
  }

  function parseObjectHeader(stmt) {
    const match = stmt.match(
      /^\s*CREATE\s+(?:TEMP(?:ORARY)?\s+)?(?:UNIQUE\s+)?(?:VIRTUAL\s+)?(TABLE|VIEW|INDEX|TRIGGER)\s+(?:IF\s+NOT\s+EXISTS\s+)?(?:\[([^\]]+)\]|"([^"]+)"|`([^`]+)`|([A-Za-z_][A-Za-z0-9_]*))/i,
    );
    if (!match) {
      return { type: "SQL", name: "Statement" };
    }
    const type = match[1].toUpperCase();
    const name = match[2] || match[3] || match[4] || match[5] || "Object";
    return { type, name };
  }

  function escapeSqliteIdent(name) {
    return '"' + String(name || "").replace(/"/g, '""') + '"';
  }

  function isSafeRelativePath(path) {
    return (
      typeof path === "string" && path.startsWith("/") && !path.startsWith("//")
    );
  }

  function initSchemaPage() {
    const sections = document.querySelectorAll("[data-schema-section]");
    if (!sections.length) return;

    const filterInput = document.querySelector("[data-schema-page-filter]");
    const viewButtons = document.querySelectorAll("[data-schema-view-mode]");
    const countEl = document.querySelector("[data-schema-object-summary]");

    const allCards = [];
    const counts = { TABLE: 0, VIEW: 0, INDEX: 0, TRIGGER: 0 };

    sections.forEach((section) => {
      const pre = section.querySelector("pre code");
      const cardsWrap = section.querySelector("[data-schema-cards]");
      const rawWrap = section.querySelector("[data-schema-raw]");
      const dbUrl = section.getAttribute("data-database-url") || "";
      if (!pre || !cardsWrap || !rawWrap) return;

      const rawSql = pre.textContent || "";
      const statements = splitStatements(rawSql);
      if (!statements.length) return;

      cardsWrap.textContent = "";
      statements.forEach((stmt) => {
        const info = parseObjectHeader(stmt);
        if (counts[info.type] !== undefined) counts[info.type] += 1;

        const card = document.createElement("article");
        card.className = "schema-object-card";
        card.dataset.searchText = (
          info.type +
          " " +
          info.name +
          " " +
          stmt
        ).toLowerCase();

        const header = document.createElement("div");
        header.className = "schema-object-header";

        const titleWrap = document.createElement("div");
        titleWrap.className = "schema-object-title";

        const badge = document.createElement("span");
        badge.className =
          "schema-type-badge schema-type-" + info.type.toLowerCase();
        badge.textContent = info.type;
        titleWrap.appendChild(badge);

        const nameEl = document.createElement("h3");
        nameEl.className = "schema-object-name";
        nameEl.textContent = info.name;
        titleWrap.appendChild(nameEl);

        header.appendChild(titleWrap);

        const actions = document.createElement("div");
        actions.className = "schema-object-actions";

        if (
          (info.type === "TABLE" || info.type === "VIEW") &&
          isSafeRelativePath(dbUrl)
        ) {
          const queryLink = document.createElement("a");
          queryLink.className = "schema-card-btn";
          queryLink.href =
            dbUrl.replace(/\/$/, "") +
            "/-/query?sql=" +
            encodeURIComponent(
              "select * from " + escapeSqliteIdent(info.name) + " limit 50",
            );
          queryLink.textContent = "Query →";
          actions.appendChild(queryLink);
        }

        const copyBtn = document.createElement("button");
        copyBtn.type = "button";
        copyBtn.className = "schema-card-btn";
        copyBtn.textContent = "Copy SQL";
        copyBtn.addEventListener("click", () => {
          if (navigator.clipboard && navigator.clipboard.writeText) {
            navigator.clipboard.writeText(stmt).then(() => {
              copyBtn.textContent = "Copied!";
              setTimeout(() => {
                copyBtn.textContent = "Copy SQL";
              }, 1400);
            });
          }
        });
        actions.appendChild(copyBtn);

        header.appendChild(actions);
        card.appendChild(header);

        const preEl = document.createElement("pre");
        preEl.className = "schema-object-sql";
        const codeEl = document.createElement("code");
        codeEl.textContent = stmt;
        preEl.appendChild(codeEl);
        card.appendChild(preEl);

        cardsWrap.appendChild(card);
        allCards.push(card);
      });

      // Default to structured cards view when JS is active
      cardsWrap.hidden = false;
      rawWrap.hidden = true;
    });

    if (countEl) {
      const parts = [];
      if (counts.TABLE)
        parts.push(counts.TABLE + " table" + (counts.TABLE === 1 ? "" : "s"));
      if (counts.VIEW)
        parts.push(counts.VIEW + " view" + (counts.VIEW === 1 ? "" : "s"));
      if (counts.INDEX)
        parts.push(counts.INDEX + " index" + (counts.INDEX === 1 ? "" : "es"));
      if (counts.TRIGGER)
        parts.push(
          counts.TRIGGER + " trigger" + (counts.TRIGGER === 1 ? "" : "s"),
        );
      if (parts.length) {
        countEl.textContent = parts.join(" · ");
        countEl.hidden = false;
      }
    }

    // View mode toggle (Cards vs Raw SQL)
    viewButtons.forEach((btn) => {
      btn.addEventListener("click", () => {
        const mode = btn.getAttribute("data-schema-view-mode");
        viewButtons.forEach((b) =>
          b.setAttribute("aria-pressed", String(b === btn)),
        );
        sections.forEach((section) => {
          const cardsWrap = section.querySelector("[data-schema-cards]");
          const rawWrap = section.querySelector("[data-schema-raw]");
          if (!cardsWrap || !rawWrap) return;
          cardsWrap.hidden = mode !== "cards";
          rawWrap.hidden = mode === "cards";
        });
      });
    });

    // Live filter
    if (filterInput) {
      filterInput.addEventListener("input", () => {
        const q = filterInput.value.trim().toLowerCase();
        allCards.forEach((card) => {
          const text = card.dataset.searchText || "";
          card.hidden = Boolean(q && !text.includes(q));
        });
      });
    }
  }

  window.addEventListener("DOMContentLoaded", initSchemaPage);
})();
