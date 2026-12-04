// The table page's row count, see countTableRows(). The "count all" button
// loads this module with data-ds-module, and the export dialog imports it.

var tableCount = null;

/* Count the rows matching this page's filters. The "count all" button and the
   export dialog (export-dialog.js) share this one request, and the count is
   shown in the page header whichever of them asked for it. Failed counts are
   forgotten so that they can be retried. */
export function countTableRows(countUrl) {
  if (!tableCount) {
    tableCount = fetch(countUrl + location.search, {
      method: "POST",
      headers: {
        Accept: "application/json",
      },
    }).then(async function (response) {
      var data = await response.json();
      if (!response.ok || !data.ok) {
        throw new Error((data.errors || ["Count failed"]).join(" "));
      }
      return data.count;
    });
    tableCount.then(showTableCount, function () {
      tableCount = null;
    });
  }
  return tableCount;
}

function showTableCount(count) {
  var countEl = document.querySelector(".table-summary .table-count");
  if (countEl) {
    countEl.textContent =
      count.toLocaleString("en-US") + (count === 1 ? " row" : " rows");
  }
  var button = document.querySelector(".count-all");
  if (button) {
    button.remove();
  }
}

// Called by ds-module.js when the "count all" button is clicked
export default async function (button) {
  var error = document.querySelector(".count-error");
  button.disabled = true;
  button.textContent = "Counting…";
  error.textContent = "";
  try {
    // showTableCount() updates the header and removes this button
    await countTableRows(button.dataset.countUrl);
  } catch (ex) {
    error.textContent = ex.message || "Count failed";
    button.disabled = false;
    button.textContent = "count all";
  }
}
