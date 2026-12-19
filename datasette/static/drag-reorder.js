// Reorder the items of a list by dragging their handles, or by pressing the
// arrow keys while a handle has focus.
//
// DatasetteDragReorder.attach(list, options) makes the items of a list
// reorderable, and DatasetteDragReorder.createHandle() returns the button
// that an item is dragged by.
//
// This is not yet a documented API for plugins: it may change.
//
// The items are the children of list, or those matching itemSelector.
// Each needs a handle inside it, matched by handleSelector. An item with a
// disabled handle, or none, stays where it is, and other items cannot be
// moved past it. scrollContainer is the element to scroll while dragging
// near its top or bottom: by default the nearest scrolling ancestor of the
// list. onReorder({ item, from, to }) is called after an item has moved,
// with its old and new positions among the items.
(() => {
  // Dragging within this many pixels of the top or bottom of the scrolling
  // element scrolls it
  const SCROLL_ZONE = 72;
  // Pixels per millisecond, at the very edge
  const SCROLL_SPEED = 1;
  const KEY_TITLE = "Drag to reorder, or use the up and down arrow keys";
  const HANDLE_ICON = `<svg aria-hidden="true" width="12" height="18" viewBox="0 0 12 18" fill="currentColor">
      <circle cx="3.5" cy="3.5" r="1.8"/>
      <circle cx="8.5" cy="3.5" r="1.8"/>
      <circle cx="3.5" cy="9" r="1.8"/>
      <circle cx="8.5" cy="9" r="1.8"/>
      <circle cx="3.5" cy="14.5" r="1.8"/>
      <circle cx="8.5" cy="14.5" r="1.8"/>
    </svg>`;

  function createHandle({ label = "Reorder" } = {}) {
    const handle = document.createElement("button");
    handle.type = "button";
    handle.className = "drag-reorder-handle";
    handle.setAttribute("aria-label", label);
    handle.title = KEY_TITLE;
    handle.innerHTML = HANDLE_ICON;
    return handle;
  }

  function reducedMotion() {
    return window.matchMedia("(prefers-reduced-motion: reduce)").matches;
  }

  function scrollingAncestor(element) {
    for (let node = element; node; node = node.parentElement) {
      const overflowY = getComputedStyle(node).overflowY;
      if (overflowY === "auto" || overflowY === "scroll") {
        return node;
      }
    }
    return document.scrollingElement;
  }

  class DragReorder {
    constructor(
      list,
      {
        itemSelector = null,
        handleSelector = ".drag-reorder-handle",
        scrollContainer = null,
        onReorder = null,
      } = {},
    ) {
      this.list = list;
      this.itemSelector = itemSelector;
      this.handleSelector = handleSelector;
      this.scrollContainer = scrollContainer;
      this.onReorder = onReorder;
      this._drag = null;
      this._status = null;

      this._onPointerDown = this._onPointerDown.bind(this);
      this._onPointerMove = this._onPointerMove.bind(this);
      this._onPointerUp = this._onPointerUp.bind(this);
      this._onPointerCancel = this._onPointerCancel.bind(this);
      this._onDragKeyDown = this._onDragKeyDown.bind(this);
      this._onKeyDown = this._onKeyDown.bind(this);

      list.addEventListener("pointerdown", this._onPointerDown);
      list.addEventListener("keydown", this._onKeyDown);
    }

    destroy() {
      this._endDrag(false);
      this.list.removeEventListener("pointerdown", this._onPointerDown);
      this.list.removeEventListener("keydown", this._onKeyDown);
      this._status?.remove();
      this._status = null;
    }

    items() {
      return [...this.list.children].filter(
        (child) => !this.itemSelector || child.matches(this.itemSelector),
      );
    }

    // The handle the event was on and the item it belongs to, if that item
    // can be moved
    _handleAndItem(event) {
      const handle = event.target.closest?.(this.handleSelector);
      if (!handle || !this.list.contains(handle)) return null;
      let item = handle;
      while (item && item.parentElement !== this.list) {
        item = item.parentElement;
      }
      if (!item || !this.items().includes(item) || !this._movable(item)) {
        return null;
      }
      return { handle, item };
    }

    // An item with no handle, or a disabled one, stays where it is
    _movable(item) {
      const handle = item.matches(this.handleSelector)
        ? item
        : item.querySelector(this.handleSelector);
      return !!(
        handle &&
        !handle.disabled &&
        handle.getAttribute("aria-disabled") !== "true"
      );
    }

    // Where item can go: other items cannot be moved past one that has to
    // stay where it is, so this is the run of movable items around it.
    // first and last are the positions of the ends of that run in items.
    _range(item) {
      const items = this.items();
      const index = items.indexOf(item);
      let first = index;
      let last = index;
      while (first > 0 && this._movable(items[first - 1])) first -= 1;
      while (last < items.length - 1 && this._movable(items[last + 1])) {
        last += 1;
      }
      return { items, index, first, last };
    }

    // The dialog the list is in, so that the things shown during a drag are
    // above its backdrop
    _host() {
      return this.list.closest("dialog") || document.body;
    }

    _reordered(item, from, to) {
      if (from !== to && this.onReorder) {
        this.onReorder({ item, from, to });
      }
    }

    // ── Dragging ──

    _onPointerDown(event) {
      if (this._drag || event.button !== 0 || event.isPrimary === false) {
        return;
      }
      const found = this._handleAndItem(event);
      if (!found) return;
      // No text selection, and no scrolling by touch, while dragging
      event.preventDefault();

      const { item } = found;
      const { items, index, first, last } = this._range(item);
      const rect = item.getBoundingClientRect();
      const host = this._host();

      const indicator = document.createElement("div");
      indicator.className = "drag-reorder-indicator";
      indicator.hidden = true;
      const hints = ["up", "down"].map((direction) => {
        const hint = document.createElement("div");
        hint.className = `drag-reorder-scroll-hint drag-reorder-scroll-${direction}`;
        hint.hidden = true;
        return hint;
      });

      this._drag = {
        item,
        items,
        index,
        candidates: items
          .slice(first, last + 1)
          .filter((other) => other !== item),
        pointerId: event.pointerId,
        host,
        ghost: this._createGhost(item, rect),
        indicator,
        scrollUpHint: hints[0],
        scrollDownHint: hints[1],
        offsetX: event.clientX - rect.left,
        offsetY: event.clientY - rect.top,
        y: event.clientY,
        target: null,
        after: false,
        scroller: this.scrollContainer || scrollingAncestor(this.list),
        scrollFrame: null,
      };
      host.append(this._drag.ghost, indicator, ...hints);
      host.classList.add("drag-reorder-active");
      item.classList.add("drag-reorder-dragging");

      document.addEventListener("pointermove", this._onPointerMove);
      document.addEventListener("pointerup", this._onPointerUp);
      document.addEventListener("pointercancel", this._onPointerCancel);
      document.addEventListener("keydown", this._onDragKeyDown, true);
    }

    // A copy of the item which follows the pointer. It is in a wrapper so
    // that the item's own styles cannot change how it is positioned.
    _createGhost(item, rect) {
      const copy = item.cloneNode(true);
      // cloneNode() does not copy which option of a select is chosen
      const selects = item.querySelectorAll("select");
      copy.querySelectorAll("select").forEach((select, i) => {
        select.value = selects[i].value;
      });
      // No duplicate IDs, and no radio buttons joining the item's own group
      [copy, ...copy.querySelectorAll("[id], [name]")].forEach((element) => {
        element.removeAttribute("id");
        element.removeAttribute("name");
      });
      copy.style.margin = "0";

      const ghost = document.createElement("div");
      ghost.className = "drag-reorder-ghost";
      ghost.setAttribute("aria-hidden", "true");
      ghost.inert = true;
      ghost.style.left = `${rect.left}px`;
      ghost.style.top = `${rect.top}px`;
      ghost.style.width = `${rect.width}px`;
      ghost.style.height = `${rect.height}px`;
      ghost.appendChild(copy);
      return ghost;
    }

    _onPointerMove(event) {
      const drag = this._drag;
      if (!drag || event.pointerId !== drag.pointerId) return;
      drag.y = event.clientY;
      drag.ghost.style.left = `${event.clientX - drag.offsetX}px`;
      drag.ghost.style.top = `${event.clientY - drag.offsetY}px`;
      this._updateTarget();
      this._updateAutoScroll();
    }

    _onPointerUp(event) {
      if (this._drag && event.pointerId === this._drag.pointerId) {
        this._endDrag(true);
      }
    }

    _onPointerCancel(event) {
      if (this._drag && event.pointerId === this._drag.pointerId) {
        this._endDrag(false);
      }
    }

    // Escape puts the item back, without closing the dialog it is in
    _onDragKeyDown(event) {
      if (event.key !== "Escape") return;
      event.preventDefault();
      event.stopPropagation();
      this._endDrag(false);
    }

    // Finds the item the pointer is nearest to, and whether the dragged
    // item would go before or after it, and shows a line there
    _updateTarget() {
      const drag = this._drag;
      const { candidates, indicator } = drag;
      if (!candidates.length) return;
      drag.target = candidates.find((candidate) => {
        const rect = candidate.getBoundingClientRect();
        return drag.y < rect.top + rect.height / 2;
      });
      drag.after = !drag.target;
      if (!drag.target) {
        drag.target = candidates[candidates.length - 1];
      }

      // The line goes in the middle of the gap between the two items
      const rect = drag.target.getBoundingClientRect();
      const neighbor =
        drag.items[drag.items.indexOf(drag.target) + (drag.after ? 1 : -1)];
      const neighborRect = neighbor && neighbor.getBoundingClientRect();
      let y;
      if (drag.after) {
        y = neighborRect ? (rect.bottom + neighborRect.top) / 2 : rect.bottom;
      } else {
        y = neighborRect ? (neighborRect.bottom + rect.top) / 2 : rect.top;
      }
      const listRect = this.list.getBoundingClientRect();
      const visible = drag.scroller.getBoundingClientRect();
      indicator.hidden = y < visible.top - 1 || y > visible.bottom + 1;
      indicator.style.left = `${listRect.left}px`;
      indicator.style.width = `${listRect.width}px`;
      indicator.style.top = `${y - 1}px`;
    }

    // How fast to scroll for the pointer's position: negative is up, zero
    // is not at all
    _scrollVelocity() {
      const drag = this._drag;
      const scroller = drag.scroller;
      const rect = scroller.getBoundingClientRect();
      // The page itself scrolls within the window
      const top = scroller === document.scrollingElement ? 0 : rect.top;
      const bottom =
        scroller === document.scrollingElement
          ? window.innerHeight
          : rect.bottom;
      const fromTop = drag.y - top;
      const fromBottom = bottom - drag.y;
      const maxScroll = scroller.scrollHeight - scroller.clientHeight;
      if (fromTop < SCROLL_ZONE && scroller.scrollTop > 0) {
        return -SCROLL_SPEED * (1 - Math.max(fromTop, 0) / SCROLL_ZONE);
      }
      if (fromBottom < SCROLL_ZONE && scroller.scrollTop < maxScroll - 1) {
        return SCROLL_SPEED * (1 - Math.max(fromBottom, 0) / SCROLL_ZONE);
      }
      return 0;
    }

    _updateAutoScroll() {
      const drag = this._drag;
      const velocity = this._scrollVelocity();
      this._showScrollHints(velocity);
      if (!velocity || drag.scrollFrame !== null) return;
      let lastTime = null;
      const step = (time) => {
        if (this._drag !== drag) return;
        drag.scrollFrame = null;
        const velocity = this._scrollVelocity();
        this._showScrollHints(velocity);
        if (!velocity) return;
        if (lastTime !== null) {
          drag.scroller.scrollTop += velocity * (time - lastTime);
          this._updateTarget();
        }
        lastTime = time;
        drag.scrollFrame = requestAnimationFrame(step);
      };
      drag.scrollFrame = requestAnimationFrame(step);
    }

    // A pulsing dot at the edge the list is scrolling towards
    _showScrollHints(velocity) {
      const drag = this._drag;
      const rect = drag.scroller.getBoundingClientRect();
      const page = drag.scroller === document.scrollingElement;
      const top = page ? 0 : rect.top;
      const bottom = page ? window.innerHeight : rect.bottom;
      const center = page ? window.innerWidth / 2 : rect.left + rect.width / 2;
      drag.scrollUpHint.hidden = !(velocity < 0);
      drag.scrollDownHint.hidden = !(velocity > 0);
      drag.scrollUpHint.style.left = `${center}px`;
      drag.scrollUpHint.style.top = `${top + 8}px`;
      drag.scrollDownHint.style.left = `${center}px`;
      drag.scrollDownHint.style.top = `${bottom - 40}px`;
    }

    // Ends the drag, moving the item to where the line was if drop is true
    _endDrag(drop) {
      const drag = this._drag;
      if (!drag) return;
      this._drag = null;
      document.removeEventListener("pointermove", this._onPointerMove);
      document.removeEventListener("pointerup", this._onPointerUp);
      document.removeEventListener("pointercancel", this._onPointerCancel);
      document.removeEventListener("keydown", this._onDragKeyDown, true);
      if (drag.scrollFrame !== null) cancelAnimationFrame(drag.scrollFrame);
      drag.indicator.remove();
      drag.scrollUpHint.remove();
      drag.scrollDownHint.remove();
      drag.host.classList.remove("drag-reorder-active");

      const { item, ghost } = drag;
      let to = drag.index;
      if (drop && drag.target && item.isConnected) {
        if (drag.after) {
          drag.target.after(item);
        } else {
          drag.target.before(item);
        }
        to = this.items().indexOf(item);
      }
      const settled = () => {
        ghost.remove();
        item.classList.remove("drag-reorder-dragging");
      };
      if (to === drag.index || reducedMotion()) {
        settled();
      } else {
        // The copy flies to where the item landed
        const rect = item.getBoundingClientRect();
        ghost.classList.add("drag-reorder-settling");
        ghost.style.left = `${rect.left}px`;
        ghost.style.top = `${rect.top}px`;
        setTimeout(settled, 160);
      }
      this._reordered(item, drag.index, to);
    }

    // ── Keyboard ──

    // Up and down move the item of the focused handle by one place, Home
    // and End as far as it can go
    _onKeyDown(event) {
      if (
        this._drag ||
        event.altKey ||
        event.ctrlKey ||
        event.metaKey ||
        event.shiftKey ||
        !["ArrowUp", "ArrowDown", "Home", "End"].includes(event.key)
      ) {
        return;
      }
      const found = this._handleAndItem(event);
      if (!found) return;
      event.preventDefault();

      const { handle, item } = found;
      const { items, index, first, last } = this._range(item);
      const to = {
        ArrowUp: Math.max(index - 1, first),
        ArrowDown: Math.min(index + 1, last),
        Home: first,
        End: last,
      }[event.key];
      if (to === index) return;

      const others = items.filter((other) => other !== item);
      if (to < others.length) {
        others[to].before(item);
      } else {
        others[others.length - 1].after(item);
      }
      // Moving an element takes focus away from it
      handle.focus();
      item.scrollIntoView({ block: "nearest" });
      this._announce(`Moved to position ${to + 1} of ${items.length}`);
      this._reordered(item, index, to);
    }

    // Tells screen readers where the item went
    _announce(message) {
      if (!this._status || !this._status.isConnected) {
        this._status = document.createElement("div");
        this._status.className = "drag-reorder-status";
        this._status.setAttribute("role", "status");
        this._host().appendChild(this._status);
      }
      this._status.textContent = message;
    }
  }

  window.DatasetteDragReorder = {
    attach(list, options) {
      return new DragReorder(list, options);
    },
    createHandle,
  };
})();
