// Loads JavaScript the first time it is needed.
//
// An element with a data-ds-module attribute names a module, using its
// name from the import map:
//
//   <button type="button" data-ds-module="datasette/export-dialog.js">
//
// When the element is clicked, the module is imported, then its default
// export is called with the element and the click event. The module is
// imported once: later clicks call the same function again. Hovering over
// or focusing the element starts the import early, so the module has
// usually arrived by the time it is clicked. Modules loaded this way should
// do nothing when imported apart from defining things.
//
// An element that opens a menu, with aria-haspopup="menu", is used with the
// down and up arrow keys as well: those do the same as a click, and the
// function is called with that keydown event.
//
// If the module cannot be loaded, a link is followed, a button with a
// commandfor attribute runs its command and a <summary> opens its <details>,
// as they would without JavaScript. Otherwise the error is shown in a dialog.

const SELECTOR = "[data-ds-module]";
const failed = new WeakSet();

function moduleElement(event) {
  const element =
    event.target instanceof Element ? event.target.closest(SELECTOR) : null;
  return element && !failed.has(element) ? element : null;
}

function load(element) {
  return import(element.dataset.dsModule);
}

function preload(event) {
  const element = moduleElement(event);
  if (element) load(element).catch(() => {});
}

function hasFallback(element) {
  return element.matches("a[href], [commandfor], summary");
}

async function showError(element, error) {
  console.error(error);
  if (hasFallback(element)) {
    failed.add(element);
    element.click();
    return;
  }
  try {
    const { DatasetteModal } = await import("datasette/modal.js");
    await DatasetteModal.alert({
      // Safari keeps a module that failed to load for the life of the page,
      // so trying again only works there after a reload
      message:
        "Could not load this feature. Check your connection, then try again or reload the page.",
    });
  } catch {
    // Nothing more can be done: the error is in the console
  }
}

function isMenuKey(event, element) {
  return (
    ["ArrowDown", "ArrowUp"].includes(event.key) &&
    element.getAttribute("aria-haspopup") === "menu"
  );
}

async function run(event) {
  const element = moduleElement(event);
  if (!element || event.defaultPrevented) return;
  if (event.metaKey || event.ctrlKey || event.shiftKey || event.altKey) return;
  if (event.type === "keydown" ? !isMenuKey(event, element) : event.button) {
    return;
  }
  event.preventDefault();
  if (element.getAttribute("aria-busy") === "true") return;
  element.setAttribute("aria-busy", "true");
  let module;
  try {
    module = await load(element);
  } catch (error) {
    showError(element, error);
    return;
  } finally {
    element.removeAttribute("aria-busy");
  }
  module.default(element, event);
}

document.addEventListener("pointerover", preload);
document.addEventListener("focusin", preload);
document.addEventListener("click", run);
document.addEventListener("keydown", run);
