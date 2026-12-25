// Query history, back navigation, and Cmd/Ctrl+Enter shortcut for SQL pages.
(function () {
  const MAX_HISTORY = 25;

  function storageKey(database) {
    return "datasette.queryHistory:" + (database || "default");
  }

  function loadHistory(database) {
    try {
      const raw = localStorage.getItem(storageKey(database));
      const parsed = JSON.parse(raw || "[]");
      if (!Array.isArray(parsed)) return [];
      return parsed.filter(
        (item) => item && typeof item.sql === "string" && item.sql.trim(),
      );
    } catch (e) {
      return [];
    }
  }

  function saveHistory(database, items) {
    try {
      localStorage.setItem(
        storageKey(database),
        JSON.stringify(items.slice(0, MAX_HISTORY)),
      );
    } catch (e) {
      // localStorage may be unavailable or full.
    }
  }

  function recordQuery(database, sql) {
    const trimmed = (sql || "").trim();
    if (!database || !trimmed) return loadHistory(database);
    const items = loadHistory(database).filter(
      (item) => item.sql.trim() !== trimmed,
    );
    items.unshift({ sql: trimmed, ts: Date.now() });
    saveHistory(database, items);
    return items;
  }

  function formatRelativeTime(ts) {
    if (!ts) return "";
    const diffSec = Math.max(0, Math.floor((Date.now() - ts) / 1000));
    if (diffSec < 60) return "just now";
    const diffMin = Math.floor(diffSec / 60);
    if (diffMin < 60) return diffMin + "m ago";
    const diffHr = Math.floor(diffMin / 60);
    if (diffHr < 24) return diffHr + "h ago";
    const diffDay = Math.floor(diffHr / 24);
    return diffDay + "d ago";
  }

  function getEditorSql(textarea) {
    if (window.editor && window.editor.state && window.editor.state.doc) {
      return window.editor.state.doc.toString();
    }
    return textarea ? textarea.value : "";
  }

  function setEditorSql(textarea, sql) {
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
  }

  // Safe back button handler for header and query nav bars
  function setupBackButtons() {
    document.querySelectorAll("[data-nav-back]").forEach((btn) => {
      btn.addEventListener("click", (ev) => {
        const fallback = btn.getAttribute("data-fallback-href") || "/";
        let sameOriginReferrer = false;
        try {
          if (document.referrer) {
            const refUrl = new URL(document.referrer);
            sameOriginReferrer =
              refUrl.origin === window.location.origin &&
              refUrl.href !== window.location.href;
          }
        } catch (e) {
          sameOriginReferrer = false;
        }
        if (sameOriginReferrer && window.history.length > 1) {
          ev.preventDefault();
          window.history.back();
        } else if (btn.tagName === "BUTTON") {
          window.location.href = fallback;
        }
      });
    });
  }

  function setupQueryPage() {
    const form = document.querySelector("form.sql.core");
    if (!form) return;

    const database = form.getAttribute("data-database");
    const textarea = form.querySelector("textarea#sql-editor");
    const readOnlyPre = form.querySelector("pre#sql-query");
    const currentSql = (
      (textarea && textarea.value) ||
      (readOnlyPre && readOnlyPre.textContent) ||
      ""
    ).trim();

    // Record the currently executed query on the query results page
    if (database && document.body.classList.contains("query") && currentSql) {
      recordQuery(database, currentSql);
    }

    // Also record when submitting a query
    form.addEventListener("submit", () => {
      if (!database) return;
      const sql = getEditorSql(textarea);
      if (sql && sql.trim()) {
        recordQuery(database, sql);
      }
    });

    // Cmd+Enter / Ctrl+Enter to submit SQL from anywhere inside the form
    form.addEventListener("keydown", (ev) => {
      if ((ev.metaKey || ev.ctrlKey) && ev.key === "Enter") {
        const submitBtn = form.querySelector(
          'input[type="submit"], button[type="submit"]',
        );
        if (submitBtn && !submitBtn.disabled) {
          ev.preventDefault();
          if (typeof form.requestSubmit === "function") {
            form.requestSubmit(submitBtn);
          } else {
            form.submit();
          }
        }
      }
    });

    const historyToggle = document.querySelector("[data-query-history-toggle]");
    const historyPanel = document.querySelector("[data-query-history-panel]");
    const historyBackdrop = document.querySelector(
      "[data-query-history-backdrop]",
    );
    const historyClose = document.querySelector("[data-query-history-close]");
    const historyList = document.querySelector("[data-query-history-list]");
    const historyCount = document.querySelector("[data-query-history-count]");
    const prevQueryBtn = document.querySelector("[data-query-previous]");
    const clearBtn = document.querySelector("[data-query-history-clear]");

    if (!database || !historyPanel || !historyList) return;

    function setHistoryOpen(open) {
      if (open) {
        renderHistory();
      }
      historyPanel.hidden = !open;
      if (historyBackdrop) {
        historyBackdrop.hidden = !open;
      }
      if (historyToggle) {
        historyToggle.setAttribute("aria-expanded", String(open));
      }
    }

    function renderHistory() {
      const items = loadHistory(database);
      if (historyCount) {
        historyCount.textContent = items.length ? String(items.length) : "";
        historyCount.hidden = items.length === 0;
      }

      // Find the most recent query different from the currently shown SQL
      const previousItem = items.find((item) => item.sql.trim() !== currentSql);
      if (prevQueryBtn) {
        if (previousItem && textarea) {
          prevQueryBtn.hidden = false;
          prevQueryBtn.title =
            "Load previous query: " + previousItem.sql.slice(0, 120);
          prevQueryBtn.onclick = () => {
            setEditorSql(textarea, previousItem.sql);
          };
        } else {
          prevQueryBtn.hidden = true;
        }
      }

      historyList.textContent = "";
      if (items.length === 0) {
        const empty = document.createElement("li");
        empty.className = "query-history-empty";
        empty.textContent = "No recent queries for this database yet.";
        historyList.appendChild(empty);
        if (clearBtn) clearBtn.hidden = true;
        return;
      }

      if (clearBtn) clearBtn.hidden = false;

      items.forEach((item) => {
        const li = document.createElement("li");
        li.className = "query-history-item";
        if (item.sql.trim() === currentSql) {
          li.classList.add("is-current");
        }

        const code = document.createElement("code");
        code.className = "query-history-sql";
        code.textContent = item.sql;

        const meta = document.createElement("div");
        meta.className = "query-history-meta";

        const time = document.createElement("span");
        time.className = "query-history-time";
        time.textContent =
          item.sql.trim() === currentSql
            ? "Current · " + formatRelativeTime(item.ts)
            : formatRelativeTime(item.ts);
        meta.appendChild(time);

        const actions = document.createElement("div");
        actions.className = "query-history-actions";

        if (textarea) {
          const loadBtn = document.createElement("button");
          loadBtn.type = "button";
          loadBtn.className = "query-history-btn";
          loadBtn.textContent = "Load";
          loadBtn.addEventListener("click", () => {
            setEditorSql(textarea, item.sql);
            setHistoryOpen(false);
          });
          actions.appendChild(loadBtn);

          const runBtn = document.createElement("button");
          runBtn.type = "button";
          runBtn.className = "query-history-btn query-history-btn-primary";
          runBtn.textContent = "Run";
          runBtn.addEventListener("click", () => {
            setEditorSql(textarea, item.sql);
            if (typeof form.requestSubmit === "function") {
              form.requestSubmit();
            } else {
              form.submit();
            }
          });
          actions.appendChild(runBtn);
        }

        meta.appendChild(actions);
        li.appendChild(code);
        li.appendChild(meta);
        historyList.appendChild(li);
      });
    }

    if (historyToggle) {
      historyToggle.addEventListener("click", () => {
        setHistoryOpen(historyPanel.hidden);
      });
    }

    if (historyClose) {
      historyClose.addEventListener("click", () => setHistoryOpen(false));
    }

    if (historyBackdrop) {
      historyBackdrop.addEventListener("click", () => setHistoryOpen(false));
    }

    document.addEventListener("keydown", (ev) => {
      if (ev.key === "Escape" && !historyPanel.hidden) {
        setHistoryOpen(false);
      }
    });

    if (clearBtn) {
      clearBtn.addEventListener("click", () => {
        saveHistory(database, []);
        renderHistory();
      });
    }

    renderHistory();
  }

  function setupResultsFilter() {
    const input = document.querySelector("[data-results-filter]");
    const status = document.querySelector("[data-results-filter-status]");
    const table = document.querySelector(
      ".results-card table.rows-and-columns",
    );
    if (!input || !table || !table.tBodies.length) return;

    const rows = Array.from(table.tBodies[0].rows);
    input.addEventListener("input", () => {
      const q = input.value.trim().toLowerCase();
      let shown = 0;
      rows.forEach((row) => {
        const match = !q || (row.textContent || "").toLowerCase().includes(q);
        row.hidden = !match;
        if (match) shown += 1;
      });
      if (status) {
        if (q) {
          status.textContent = "Showing " + shown + " of " + rows.length;
          status.hidden = false;
        } else {
          status.textContent = "";
          status.hidden = true;
        }
      }
    });
  }

  function setupThemeToggle() {
    const buttons = document.querySelectorAll("[data-theme-toggle]");
    if (!buttons.length) return;

    function currentTheme() {
      return document.documentElement.getAttribute("data-theme") === "dark"
        ? "dark"
        : "light";
    }

    function syncButtons() {
      const isDark = currentTheme() === "dark";
      buttons.forEach((btn) => {
        btn.setAttribute("aria-pressed", String(isDark));
        btn.title = isDark ? "Switch to light mode" : "Switch to dark mode";
      });
    }

    buttons.forEach((btn) => {
      btn.addEventListener("click", () => {
        const next = currentTheme() === "dark" ? "light" : "dark";
        document.documentElement.setAttribute("data-theme", next);
        try {
          localStorage.setItem("datasette.theme", next);
        } catch (e) {
          // Ignore storage errors
        }
        syncButtons();
      });
    });

    syncButtons();
  }

  window.addEventListener("DOMContentLoaded", () => {
    setupThemeToggle();
    setupBackButtons();
    setupQueryPage();
    setupResultsFilter();
  });
})();
