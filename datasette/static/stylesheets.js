// Loads a stylesheet that is only needed once something is used, such as a
// dialog that a module loaded by data-ds-module creates:
//
//   import { loadStylesheet } from "datasette/stylesheets.js";
//   await loadStylesheet("datasette/column-stats.css");
//
// name is the stylesheet's name in the import map, so it gets the
// cache-busted URL. Each stylesheet is added once, and the promise resolves
// once it has loaded, so that what it styles is not shown unstyled first.
//
// Stylesheets are added after Datasette's other stylesheets but before any
// added with extra_css_urls, so that custom CSS can still override them.

const loading = new Map();

export function loadStylesheet(name) {
  const href = import.meta.resolve(name);
  if (!loading.has(href)) {
    loading.set(href, addStylesheet(href));
  }
  return loading.get(href);
}

function addStylesheet(href) {
  return new Promise((resolve, reject) => {
    const link = document.createElement("link");
    link.rel = "stylesheet";
    link.href = href;
    link.dataset.dsStylesheet = "";
    link.addEventListener("load", () => resolve());
    link.addEventListener("error", () => {
      link.remove();
      // Allow a later call to try again
      loading.delete(href);
      reject(new Error(`Could not load ${href}`));
    });
    const previous = [
      ...document.querySelectorAll("link[data-ds-stylesheet]"),
    ].pop();
    if (previous) {
      previous.after(link);
    } else {
      document.head.append(link);
    }
  });
}
