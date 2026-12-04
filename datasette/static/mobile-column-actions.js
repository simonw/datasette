// The "Column actions" dialog of the table page, which lists the actions
// for every column on screens too narrow for the table's headings. Its
// button loads this module with data-ds-module.

import {
  saveColumnLayout,
  shouldShowShowAllColumns,
  showAllColumnsUrl,
} from "datasette/table-state.js";
import { buildColumnActionState } from "datasette/column-menu.js";
import { DatasetteModal } from "datasette/modal.js";

var MOBILE_COLUMN_BREAKPOINT = 576;
var MOBILE_COLUMN_DIALOG_ID = "mobile-column-actions-dialog";
var MOBILE_COLUMN_DIALOG_TITLE_ID = "mobile-column-actions-title";

function mobileColumnHeaders(manager) {
  return Array.from(
    document.querySelectorAll(manager.selectors.tableHeaders),
  ).filter((th) => th.dataset.column && th.dataset.isLinkColumn !== "1");
}

function mobileColumnMetaText(th) {
  var parts = [];
  if (th.dataset.columnType) {
    parts.push(th.dataset.columnType);
  }
  if (th.dataset.isPk === "1") {
    parts.push("pk");
  }
  if (th.dataset.columnNotNull === "1") {
    parts.push("not null");
  }
  return parts.join(", ");
}

function createMobileColumnActionNode(itemConfig, closeDialog) {
  var actionNode;
  if (itemConfig.href) {
    actionNode = document.createElement("a");
    actionNode.href = itemConfig.href;
    // Built from the address bar, so table-columns.js leaves its columns alone
    actionNode.dataset.keepColumns = "1";
  } else {
    actionNode = document.createElement("button");
    actionNode.type = "button";
  }
  actionNode.textContent = itemConfig.label;

  if (itemConfig.onClick) {
    actionNode.addEventListener("click", function (ev) {
      try {
        itemConfig.onClick.call(actionNode, ev);
      } finally {
        closeDialog({ restoreFocus: false });
      }
    });
  }

  return actionNode;
}

// Creates the dialog, and returns the function that opens or closes it
function setUp(triggerButton) {
  var manager = window.__DATASETTE__;
  var modal = DatasetteModal.create();
  var dialog = modal.dialog;
  dialog.className = "mobile-column-actions-dialog";
  dialog.id = MOBILE_COLUMN_DIALOG_ID;
  dialog.setAttribute("aria-labelledby", MOBILE_COLUMN_DIALOG_TITLE_ID);
  dialog.innerHTML = `
    <div class="modal-header">
      <span class="modal-title" id="${MOBILE_COLUMN_DIALOG_TITLE_ID}">Column actions</span>
      <span class="modal-meta"></span>
    </div>
    <div class="modal-body list-wrap mobile-column-list"></div>
    <div class="modal-footer">
      <span class="footer-info">Tap a column to reveal actions.</span>
      <button type="button" class="modal-btn modal-btn-ghost mobile-column-actions-done">Done</button>
    </div>
  `;
  document.body.appendChild(modal);

  triggerButton.setAttribute("aria-haspopup", "dialog");
  triggerButton.setAttribute("aria-controls", MOBILE_COLUMN_DIALOG_ID);
  triggerButton.setAttribute("aria-expanded", "false");

  var countEl = dialog.querySelector(".modal-meta");
  var listWrap = dialog.querySelector(".mobile-column-list");
  var doneButton = dialog.querySelector(".mobile-column-actions-done");
  var expandedSectionId = null;

  function updateExpandedSection() {
    Array.from(dialog.querySelectorAll(".col-header")).forEach((button) => {
      var controlsId = button.getAttribute("aria-controls");
      var actionList = dialog.querySelector("#" + controlsId);
      var isExpanded = controlsId === expandedSectionId;
      button.setAttribute("aria-expanded", isExpanded ? "true" : "false");
      actionList.hidden = !isExpanded;
      actionList.classList.toggle("expanded", isExpanded);
    });
  }

  function scrollExpandedSectionIntoView(section) {
    var sectionTop = section.offsetTop;
    var sectionBottom = sectionTop + section.offsetHeight;
    var visibleTop = listWrap.scrollTop;
    var visibleBottom = visibleTop + listWrap.clientHeight;
    var sectionHeight = section.offsetHeight;

    if (sectionTop < visibleTop) {
      listWrap.scrollTop = sectionTop;
      return;
    }

    if (sectionBottom <= visibleBottom) {
      return;
    }

    if (sectionHeight <= listWrap.clientHeight) {
      listWrap.scrollTop = sectionBottom - listWrap.clientHeight;
    } else {
      listWrap.scrollTop = sectionTop;
    }
  }

  function closeDialog(options) {
    modal.close(options);
  }

  function renderDialog() {
    var headers = mobileColumnHeaders(manager);
    if (!headers.length) {
      closeDialog({ restoreFocus: false });
      triggerButton.style.display = "none";
      return false;
    }

    if (
      !headers.some(
        (_th, index) => `mobile-column-actions-${index}` === expandedSectionId,
      )
    ) {
      expandedSectionId = null;
    }

    countEl.textContent = `${headers.length} column${
      headers.length === 1 ? "" : "s"
    }`;
    listWrap.innerHTML = "";

    if (shouldShowShowAllColumns()) {
      var topActions = document.createElement("div");
      topActions.className = "mobile-column-top-actions";

      var showAllColumns = document.createElement("a");
      showAllColumns.className =
        "modal-btn modal-btn-ghost mobile-column-top-action";
      showAllColumns.href = showAllColumnsUrl();
      showAllColumns.dataset.keepColumns = "1";
      showAllColumns.textContent = "Show all columns";
      // Forget the remembered columns too, or they would come straight back
      showAllColumns.addEventListener("click", function () {
        saveColumnLayout(null);
      });

      topActions.appendChild(showAllColumns);
      listWrap.appendChild(topActions);
    }

    headers.forEach((th, index) => {
      var sectionId = `mobile-column-actions-${index}`;
      var actionState = buildColumnActionState(manager, th, {
        includeShowAllColumns: false,
      });
      var section = document.createElement("section");
      section.className = "mobile-column-section";

      var headerButton = document.createElement("button");
      headerButton.type = "button";
      headerButton.className = "col-header";
      headerButton.setAttribute("aria-controls", sectionId);
      headerButton.setAttribute("aria-expanded", "false");

      var headerText = document.createElement("span");
      headerText.className = "mobile-column-header-text";

      var name = document.createElement("span");
      name.className = "mobile-column-name";
      name.textContent = th.dataset.column;
      headerText.appendChild(name);

      var metaText = mobileColumnMetaText(th);
      if (metaText) {
        var meta = document.createElement("span");
        meta.className = "mobile-column-meta";
        meta.textContent = metaText;
        headerText.appendChild(meta);
      }

      var chevron = document.createElement("span");
      chevron.className = "mobile-column-chevron";
      chevron.setAttribute("aria-hidden", "true");
      chevron.textContent = "▾";

      headerButton.appendChild(headerText);
      headerButton.appendChild(chevron);
      headerButton.addEventListener("click", function () {
        expandedSectionId = expandedSectionId === sectionId ? null : sectionId;
        updateExpandedSection();
        if (expandedSectionId === sectionId) {
          scrollExpandedSectionIntoView(section);
        }
      });

      var actionContainer = document.createElement("div");
      actionContainer.id = sectionId;
      actionContainer.className = "col-actions";
      actionContainer.hidden = true;

      if (actionState.columnDescription) {
        var description = document.createElement("p");
        description.className = "mobile-column-description";
        description.textContent = actionState.columnDescription;
        actionContainer.appendChild(description);
      }

      if (actionState.actionItems.length) {
        var actionList = document.createElement("ul");
        actionState.actionItems.forEach((itemConfig) => {
          var actionItem = document.createElement("li");
          actionItem.appendChild(
            createMobileColumnActionNode(itemConfig, closeDialog),
          );
          actionList.appendChild(actionItem);
        });
        actionContainer.appendChild(actionList);
      } else {
        var noActions = document.createElement("p");
        noActions.className = "mobile-column-no-actions";
        noActions.textContent = "No actions available";
        actionContainer.appendChild(noActions);
      }

      section.appendChild(headerButton);
      section.appendChild(actionContainer);
      listWrap.appendChild(section);
    });

    updateExpandedSection();
    return true;
  }

  function openDialog() {
    if (window.innerWidth > MOBILE_COLUMN_BREAKPOINT) {
      return;
    }
    if (!renderDialog()) {
      return;
    }
    modal.show({ returnFocusTo: triggerButton });
    triggerButton.setAttribute("aria-expanded", "true");
    var focusTarget =
      dialog.querySelector(".mobile-column-top-action") ||
      dialog.querySelector(".col-header") ||
      doneButton;
    focusTarget.focus();
  }

  doneButton.addEventListener("click", function () {
    closeDialog();
  });

  dialog.addEventListener("close", function () {
    triggerButton.setAttribute("aria-expanded", "false");
  });

  window.addEventListener("resize", function () {
    if (window.innerWidth > MOBILE_COLUMN_BREAKPOINT && dialog.open) {
      closeDialog({ restoreFocus: false });
    }
  });

  return function toggle() {
    if (dialog.open) {
      closeDialog();
    } else {
      openDialog();
    }
  };
}

var toggleDialog = null;

// Called by ds-module.js when the Column actions button is clicked
export default function (button) {
  toggleDialog ??= setUp(button);
  toggleDialog();
}
