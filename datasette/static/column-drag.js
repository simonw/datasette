/* Drag a table heading by its handle to move the whole column. The
   other columns slide aside as it passes them, and a red strip on the left
   of the screen hides the column. Dropping moves or removes the column's
   cells without loading the page again, see showColumns() in table.js. */
(function () {
  var REMOVE_ZONE_WIDTH = 96;
  var SCROLL_EDGE = 60;
  var SCROLL_SPEED = 14;

  var GRIP =
    '<svg width="8" height="14" viewBox="0 0 8 14" fill="currentColor" aria-hidden="true">' +
    '<circle cx="2" cy="2" r="1.3"/><circle cx="6" cy="2" r="1.3"/>' +
    '<circle cx="2" cy="7" r="1.3"/><circle cx="6" cy="7" r="1.3"/>' +
    '<circle cx="2" cy="12" r="1.3"/><circle cx="6" cy="12" r="1.3"/></svg>';

  var drag = null;

  function init() {
    var table = document.querySelector("table.rows-and-columns");
    if (!table || !window._columnChooserData) return;
    if (typeof columnValueForHeader !== "function") return;
    table.querySelectorAll("thead th").forEach(function (th) {
      var value = columnValueForHeader(th);
      if (value === null) return;
      var handle = document.createElement("button");
      handle.type = "button";
      handle.className = "column-drag-handle";
      handle.innerHTML = GRIP;
      handle.setAttribute(
        "aria-label",
        "Drag to move column " + headerName(th),
      );
      handle.title = "Drag to move or hide this column";
      handle.addEventListener("pointerdown", function (e) {
        start(e, table, th, handle);
      });
      // A click on the handle is not a click on the heading's sort link
      handle.addEventListener("click", function (e) {
        e.preventDefault();
        e.stopPropagation();
      });
      th.insertBefore(handle, th.firstChild);
    });
  }

  function headerName(th) {
    var label = th.querySelector(".m2m-header-label");
    return label ? label.textContent : th.dataset.column;
  }

  function start(e, table, th, handle) {
    if (e.button !== undefined && e.button !== 0) return;
    // One drag at a time: not a second pointer, nor a press while the last
    // drop is still settling into place
    if (drag || table.classList.contains("is-column-settling")) return;
    if (window.matchMedia("(max-width: 576px)").matches) return;
    e.preventDefault();
    var ths = Array.from(th.parentNode.children);
    var index = ths.indexOf(th);
    var wrapper = table.closest(".table-wrapper") || table.parentNode;
    var rects = ths.map(function (cell) {
      var r = cell.getBoundingClientRect();
      return { left: r.left, width: r.width };
    });
    var movable = ths.map(function (cell) {
      return columnValueForHeader(cell) !== null;
    });

    // One rule per column: moving sets a custom property on the table, not
    // a style on every cell
    var css = "";
    ths.forEach(function (_, i) {
      var sel =
        "table.rows-and-columns.is-column-dragging > * > tr > :nth-child(" +
        (i + 1) +
        ")";
      if (i === index) {
        css += sel + "{transform:translateX(var(--column-drag-dx,0px));}";
      } else if (movable[i]) {
        css +=
          sel + "{transform:translateX(var(--column-shift-" + i + ",0px));}";
      }
    });
    var style = document.createElement("style");
    style.textContent = css;
    document.head.appendChild(style);

    var zone = document.createElement("div");
    zone.className = "column-remove-zone";
    zone.innerHTML =
      '<svg width="22" height="22" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">' +
      '<path d="M3 3l18 18M10.6 5.1A10.9 10.9 0 0 1 12 5c6.5 0 10 7 10 7a17.6 17.6 0 0 1-3.2 4.2M6.6 6.6A17.3 17.3 0 0 0 2 12s3.500 7 10 7a10.7 10.7 0 0 0 5.400-1.500M9.900 9.900a3 3 0 0 0 4.200 4.200"/></svg>' +
      '<span class="column-remove-zone-label">Hide column</span>' +
      '<span class="column-remove-zone-name"></span>' +
      '<span class="column-remove-zone-hint"><kbd>Delete</kbd> or <kbd>D</kbd></span>';
    zone.querySelector(".column-remove-zone-name").textContent = headerName(th);
    document.body.appendChild(zone);
    // Next frame, so that it slides in
    requestAnimationFrame(function () {
      zone.classList.add("is-shown");
    });

    table.classList.add("is-column-dragging");
    document.body.classList.add("column-drag-active");
    Array.from(table.rows).forEach(function (row) {
      var cell = row.children[index];
      if (cell) cell.classList.add("column-drag-cell");
    });

    drag = {
      table: table,
      wrapper: wrapper,
      ths: ths,
      index: index,
      rects: rects,
      movable: movable,
      style: style,
      zone: zone,
      handle: handle,
      startX: e.clientX,
      startScroll: wrapper.scrollLeft,
      clientX: e.clientX,
      target: index,
      removing: false,
      moved: false,
      raf: null,
    };
    try {
      handle.setPointerCapture(e.pointerId);
    } catch (err) {
      // Synthetic events have no active pointer to capture
    }
    document.addEventListener("pointermove", onMove);
    document.addEventListener("pointerup", onUp);
    document.addEventListener("pointercancel", onCancel);
    document.addEventListener("keydown", onKey);
    window.addEventListener("blur", onCancel);
    update();
  }

  function onMove(e) {
    if (!drag) return;
    drag.clientX = e.clientX;
    update();
    autoScroll();
  }

  /* Position the column under the pointer and slide the others */
  function update() {
    var d = drag;
    var dx = d.clientX - d.startX + (d.wrapper.scrollLeft - d.startScroll);
    d.table.style.setProperty("--column-drag-dx", dx + "px");
    var own = d.rects[d.index];
    var centre = own.left + own.width / 2 + dx;
    var target = d.index;
    // A press on a handle that is already over the strip is not a drop on
    // it: the pointer has to move first
    d.moved = d.moved || Math.abs(d.clientX - d.startX) > 4;
    d.removing = d.moved && d.clientX < REMOVE_ZONE_WIDTH;
    d.rects.forEach(function (rect, i) {
      if (i === d.index || !d.movable[i]) return;
      var middle = rect.left + rect.width / 2;
      var shift = 0;
      if (d.removing) {
        // Over the remove strip: the columns after it close the gap
        if (i > d.index) shift = -own.width;
      } else if (i > d.index && centre > middle) {
        shift = -own.width;
        target = Math.max(target, i);
      } else if (i < d.index && centre < middle) {
        shift = own.width;
        target = Math.min(target, i);
      }
      d.table.style.setProperty("--column-shift-" + i, shift + "px");
    });
    d.target = target;
    d.zone.classList.toggle("is-active", d.removing);
    d.table.classList.toggle("is-column-removing", d.removing);
  }

  /* Scroll the table sideways while the pointer is near its edges. The
     remove strip covers the left edge, so that side starts beyond it */
  function autoScroll() {
    var d = drag;
    if (d.raf) return;
    var step = function () {
      if (!drag) return;
      var box = d.wrapper.getBoundingClientRect();
      var leftEdge = Math.max(box.left, REMOVE_ZONE_WIDTH);
      var by = 0;
      if (d.clientX > box.right - SCROLL_EDGE) by = SCROLL_SPEED;
      else if (
        d.clientX >= REMOVE_ZONE_WIDTH &&
        d.clientX < leftEdge + SCROLL_EDGE
      )
        by = -SCROLL_SPEED;
      var before = d.wrapper.scrollLeft;
      if (by) d.wrapper.scrollLeft += by;
      if (!by || d.wrapper.scrollLeft === before) {
        d.raf = null;
        return;
      }
      update();
      d.raf = requestAnimationFrame(step);
    };
    d.raf = requestAnimationFrame(step);
  }

  function onKey(e) {
    if (e.key === "Escape") {
      finish(false);
    } else if (
      e.key === "Delete" ||
      e.key === "Backspace" ||
      ((e.key === "d" || e.key === "D") &&
        !e.metaKey &&
        !e.ctrlKey &&
        !e.altKey)
    ) {
      // The same as dropping it on the "Hide column" strip. Backspace is the
      // key labelled "delete" on a Mac keyboard
      e.preventDefault();
      var d = drag;
      d.removing = true;
      d.zone.classList.add("is-active");
      d.table.classList.add("is-column-removing");
      // The columns after it close the gap
      d.rects.forEach(function (_, i) {
        if (i === d.index || !d.movable[i]) return;
        var shift = i > d.index ? -d.rects[d.index].width : 0;
        d.table.style.setProperty("--column-shift-" + i, shift + "px");
      });
      finish(true);
    }
  }

  function onCancel() {
    finish(false);
  }

  function onUp() {
    finish(true);
  }

  function finish(commit) {
    var d = drag;
    if (!d) return;
    drag = null;
    document.removeEventListener("pointermove", onMove);
    document.removeEventListener("pointerup", onUp);
    document.removeEventListener("pointercancel", onCancel);
    document.removeEventListener("keydown", onKey);
    window.removeEventListener("blur", onCancel);
    if (d.raf) cancelAnimationFrame(d.raf);

    var order = [];
    d.ths.forEach(function (th, i) {
      if (d.movable[i]) order.push(i);
    });
    var from = order.indexOf(d.index);
    var changed = false;
    var settle = 0;
    if (commit && d.removing) {
      order.splice(from, 1);
      changed = true;
    } else if (commit && d.target !== d.index) {
      order.splice(from, 1);
      order.splice(
        order.indexOf(d.target) + (d.target > d.index ? 1 : 0),
        0,
        d.index,
      );
      changed = true;
      // Where the column comes to rest: past the columns it moved over
      var lo = Math.min(d.index, d.target);
      var hi = Math.max(d.index, d.target);
      for (var i = lo; i <= hi; i++) {
        if (i !== d.index && d.movable[i]) settle += d.rects[i].width;
      }
      if (d.target < d.index) settle = -settle;
    }

    // Slide into place (or back), then tidy up or go to the new page
    d.table.classList.add("is-column-settling");
    if (!(commit && d.removing)) {
      d.table.style.setProperty("--column-drag-dx", settle + "px");
    }
    if (!changed) {
      d.ths.forEach(function (_, i) {
        d.table.style.removeProperty("--column-shift-" + i);
      });
    }
    d.zone.classList.remove("is-shown");
    var hidden = commit && d.removing;
    var stripRect = d.zone.getBoundingClientRect();
    setTimeout(function () {
      cleanUp(d);
      // Synchronously after cleanUp(), so the columns never flash back
      if (changed) {
        showColumns(
          order.map(function (i) {
            return columnValueForHeader(d.ths[i]);
          }),
          {
            // Over the strip it went into, or over the column where it is now
            from: hidden
              ? {
                  left: 0,
                  top: innerHeight / 2,
                  width: stripRect.width || REMOVE_ZONE_WIDTH,
                  height: 1,
                }
              : d.ths[d.index],
          },
        );
      }
    }, 170);
  }

  function cleanUp(d) {
    d.table.classList.remove(
      "is-column-dragging",
      "is-column-settling",
      "is-column-removing",
    );
    document.body.classList.remove("column-drag-active");
    d.table.style.removeProperty("--column-drag-dx");
    d.ths.forEach(function (_, i) {
      d.table.style.removeProperty("--column-shift-" + i);
    });
    d.table.querySelectorAll(".column-drag-cell").forEach(function (cell) {
      cell.classList.remove("column-drag-cell");
    });
    d.style.remove();
    d.zone.remove();
  }

  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", init);
  } else {
    init();
  }
})();
