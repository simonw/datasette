import pytest

from .helpers import (
    project_row,
)


@pytest.mark.playwright
def test_modal_lifecycle(page, datasette_server):
    from playwright.sync_api import expect

    page.goto(datasette_server)
    page.evaluate(
        """() => {
            const trigger = document.createElement('button');
            trigger.id = 'modal-trigger';
            trigger.textContent = 'Open test modal';
            document.body.append(trigger);
            window.testModal = DatasetteModal.create();
            const dialog = testModal.dialog;
            dialog.id = 'test-modal';
            dialog.setAttribute('aria-labelledby', 'test-modal-title');
            dialog.innerHTML = `
                <h2 id="test-modal-title">Test modal</h2>
                <input aria-label="First field">
                <input aria-label="Second field">
                <button id="test-modal-cancel">Cancel</button>`;
            // Padding is part of the dialog, never a backdrop dismissal.
            dialog.style.padding = '30px';
            document.body.append(testModal);
            window.closeSources = [];
            testModal.beforeClose = source => {
                closeSources.push(source);
                return window.allowClose;
            };
            window.allowClose = false;
            trigger.onclick = () => testModal.show({
                returnFocusTo: trigger, initialFocus: dialog.querySelector('input')
            });
            dialog.querySelector('button').onclick = () => testModal.requestClose('cancel');
        }""",
    )
    trigger = page.locator("#modal-trigger")
    trigger.click()
    dialog = page.get_by_role("dialog", name="Test modal", exact=True)
    expect(dialog.get_by_role("textbox", name="First field")).to_be_focused()
    assert dialog.evaluate("node => node instanceof HTMLDialogElement")
    expect(dialog).to_have_css("display", "flex")
    # Native modality keeps background content inert and keyboard focus inside.
    page.keyboard.press("Tab")
    expect(dialog.get_by_role("textbox", name="Second field")).to_be_focused()
    page.keyboard.press("Shift+Tab")
    expect(dialog.get_by_role("textbox", name="First field")).to_be_focused()
    trigger.evaluate("node => node.focus()")
    expect(dialog.get_by_role("textbox", name="First field")).to_be_focused()

    page.keyboard.down("Escape")
    assert page.evaluate("closeSources") == []
    page.keyboard.up("Escape")
    page.wait_for_function("closeSources.length === 1")
    assert page.evaluate("closeSources") == ["escape"]
    expect(dialog).to_be_visible()

    dialog.click(position={"x": 3, "y": 3})
    assert page.evaluate("closeSources") == ["escape"]
    # A drag which starts inside and ends on the backdrop must not dismiss.
    box = dialog.bounding_box()
    page.mouse.move(box["x"] + 3, box["y"] + 3)
    page.mouse.down()
    page.mouse.move(2, 2)
    page.mouse.up()
    assert page.evaluate("closeSources") == ["escape"]
    page.mouse.click(2, 2)
    assert page.evaluate("closeSources") == ["escape", "backdrop"]

    page.evaluate("testModal.busy = true; allowClose = true")
    expect(dialog).to_have_attribute("aria-busy", "true")
    page.keyboard.press("Escape")
    page.mouse.click(2, 2)
    dialog.get_by_role("button", name="Cancel").click()
    expect(dialog).to_be_visible()
    assert page.evaluate("closeSources") == ["escape", "backdrop"]
    page.evaluate("testModal.busy = false")
    dialog.get_by_role("button", name="Cancel").click()
    expect(dialog).not_to_be_visible()
    expect(trigger).to_be_focused()
    assert page.evaluate("closeSources") == ["escape", "backdrop", "cancel"]

    # Reopening, including an extra show() call, preserves the original return-focus target.
    trigger.click()
    page.evaluate("testModal.show()")
    page.keyboard.press("Escape")
    expect(dialog).not_to_be_visible()
    expect(trigger).to_be_focused()

    # Completion bypasses busy/confirmation and must not steal a caller's focus.
    trigger.click()
    page.evaluate("""() => new Promise(resolve => {
        const next = document.createElement('button');
        next.id = 'after-save';
        next.textContent = 'Next action';
        document.body.append(next);
        testModal.dialog.addEventListener('close', resolve, {once: true});
        testModal.busy = true;
        testModal.close({restoreFocus: false});
        next.focus();
    })""")
    expect(dialog).not_to_be_visible()
    expect(page.locator("#after-save")).to_be_focused()


@pytest.mark.playwright
def test_modal_nested_escape_and_cleanup(page, datasette_server):
    from playwright.sync_api import expect

    page.goto(datasette_server + "data/projects")
    trigger = page.locator('tr[data-row="1"] button[data-row-action="edit"]')
    trigger.click()
    dialog = page.locator("#row-edit-dialog")
    field = dialog.locator('input[name="title"]')
    expect(field).to_be_visible()
    field.fill("Unsaved title")
    page.evaluate("""() => {
        window.confirmations = [];
        DatasetteModal.confirm = options => {
            confirmations.push(options.message);
            return Promise.resolve(false);
        };
    }""")
    # Plugin controls can consume Escape without closing their containing form.
    field.evaluate("""node => node.addEventListener('keydown', event => {
        if (event.key === 'Escape') event.preventDefault();
    }, {once: true})""")
    field.press("Escape")
    assert page.evaluate("confirmations") == []
    expect(dialog).to_be_visible()
    field.press("Escape")
    page.wait_for_function("confirmations.length === 1")
    assert page.evaluate("confirmations") == ["Discard unsaved changes to this row?"]

    # A nested native modal closes independently, then returns focus to its field.
    field.evaluate("""node => {
        node.focus();
        window.nestedModal = DatasetteModal.create();
        nestedModal.dialog.setAttribute('aria-label', 'Nested picker');
        nestedModal.dialog.innerHTML = '<button>Choose</button>';
        node.closest('dialog').append(nestedModal);
        nestedModal.show();
    }""")
    nested = page.get_by_role("dialog", name="Nested picker")
    page.keyboard.press("Escape")
    expect(nested).not_to_be_visible()
    expect(dialog).to_be_visible()
    expect(field).to_be_focused()
    assert page.evaluate("confirmations.length") == 1

    # Closing before keyup cancels the pending confirmation, including on reopen.
    page.keyboard.down("Escape")
    dialog.locator(".row-edit-cancel").click()
    expect(dialog).not_to_be_visible()
    trigger.click()
    page.keyboard.up("Escape")
    expect(field).to_be_visible()
    assert page.evaluate("confirmations.length") == 1
    expect(dialog).to_be_visible()
    # Native cancel (e.g. an accessibility action) does not wait for keyboard input.
    field.fill("Another edit")
    dialog.evaluate(
        "node => node.dispatchEvent(new Event('cancel', {cancelable: true}))"
    )
    assert page.evaluate("confirmations.length") == 2
    dialog.locator(".row-edit-cancel").click()
    expect(trigger).to_be_focused()


@pytest.mark.playwright
@pytest.mark.parametrize("name", ["jump", "columns", "type", "mobile"])
def test_modal_consumers_dismiss_and_restore_focus(page, datasette_server, name):
    from playwright.sync_api import expect

    page_errors = []
    page.on("pageerror", lambda error: page_errors.append(str(error)))
    if name == "mobile":
        page.set_viewport_size({"width": 390, "height": 844})
    page.emulate_media(reduced_motion="reduce")
    page.goto(datasette_server + "data/projects")
    if name == "jump":
        trigger = page.locator("details.nav-menu summary")
        trigger.click()
        page.locator("[data-navigation-search-open]").click()
        dialog = page.locator("navigation-search dialog")
    elif name == "columns":
        # Open through its public API with a real, focused page control.
        trigger = page.locator("details.actions-menu-links summary")
        trigger.focus()
        page.evaluate(
            "document.querySelector('column-chooser').open({columns: ['id', 'title'], selected: ['id']})"
        )
        dialog = page.locator("column-chooser dialog")
    elif name == "type":
        trigger = page.locator("details.actions-menu-links summary")
        trigger.focus()
        page.evaluate(
            "openSetColumnTypeDialog(document.querySelector('th[data-column=title]'))"
        )
        dialog = page.locator("#set-column-type-dialog")
    else:
        trigger = page.locator(".column-actions-mobile")
        trigger.click()
        dialog = page.locator("#mobile-column-actions-dialog")
    expect(dialog).to_be_visible()
    expect(dialog).to_have_css("border-radius", "8px" if name == "mobile" else "12px")
    expect(dialog).to_have_css("animation-name", "none")
    assert dialog.evaluate("node => node.parentElement.localName") == "datasette-modal"
    assert dialog.evaluate("node => node.getRootNode() === document")
    page.keyboard.press("Escape")
    expect(dialog).not_to_be_visible()
    expect(trigger).to_be_focused()
    assert page_errors == []


@pytest.mark.playwright
def test_modal_disconnect_cleans_up_pending_escape(page, datasette_server):
    from playwright.sync_api import expect

    page.goto(datasette_server)
    page.evaluate("""() => {
        window.detachable = DatasetteModal.create();
        detachable.dialog.setAttribute('aria-label', 'Detachable');
        detachable.dialog.innerHTML = '<button>Focus</button>';
        window.closeAttempts = 0;
        detachable.beforeClose = () => { closeAttempts++; return false; };
        document.body.append(detachable);
        detachable.show();
    }""")
    dialog = page.get_by_role("dialog", name="Detachable")
    page.keyboard.down("Escape")
    page.evaluate("detachable.remove()")
    page.keyboard.up("Escape")
    assert page.evaluate("closeAttempts") == 0
    assert page.evaluate("detachable.dialog.open") is False
    page.evaluate("document.body.append(detachable); detachable.show()")
    expect(dialog).to_be_visible()
    page.keyboard.press("Escape")
    page.wait_for_function("closeAttempts === 1")
    expect(dialog).to_be_visible()


@pytest.mark.playwright
def test_modal_before_close_can_return_a_promise(page, datasette_server):
    page.goto(datasette_server)
    result = page.evaluate("""async () => {
        const modal = DatasetteModal.create();
        modal.dialog.innerHTML = "<button>Close</button>";
        document.body.append(modal);
        const tick = () => new Promise((resolve) => setTimeout(resolve, 0));
        const calls = [];
        let answer;
        const pendingGuard = (source) => {
            calls.push(source);
            return new Promise((resolve) => { answer = resolve; });
        };
        const out = {};

        // The dialog stays open while the promise is pending
        modal.beforeClose = pendingGuard;
        modal.show();
        out.returnedWhilePending = modal.requestClose("escape");
        out.openWhilePending = modal.dialog.open;
        // ... and further requests do not call the guard again
        out.returnedForSecondRequest = modal.requestClose("backdrop");
        out.callsWhilePending = calls.slice();

        answer(false);
        await tick();
        out.openAfterFalse = modal.dialog.open;

        modal.requestClose("backdrop");
        out.callsAfterAnswer = calls.slice();
        answer(true);
        await tick();
        out.openAfterTrue = modal.dialog.open;

        // Like a synchronous guard, only false keeps the dialog open
        modal.beforeClose = async () => {};
        modal.show();
        modal.requestClose();
        await tick();
        out.openAfterUndefined = modal.dialog.open;

        // A rejected promise keeps the dialog open and is still reported
        const rejection = new Promise((resolve) => {
            window.addEventListener("unhandledrejection", (event) => {
                event.preventDefault();
                resolve(event.reason.message);
            }, { once: true });
        });
        modal.beforeClose = () => Promise.reject(new Error("guard failed"));
        modal.show();
        modal.requestClose();
        out.rejection = await rejection;
        out.openAfterRejection = modal.dialog.open;

        // Synchronous guards still close straight away
        modal.beforeClose = () => true;
        out.returnedForSyncGuard = modal.requestClose();
        out.openAfterSyncGuard = modal.dialog.open;

        // An answer that arrives after the dialog was closed and reopened is stale
        modal.beforeClose = pendingGuard;
        modal.show();
        modal.requestClose();
        modal.close();
        modal.show();
        answer(true);
        await tick();
        out.openAfterStaleAnswer = modal.dialog.open;

        // Busy dialogs stay open even if the guard then allows closing
        modal.requestClose();
        modal.busy = true;
        answer(true);
        await tick();
        out.openWhileBusy = modal.dialog.open;

        modal.close();
        modal.remove();
        return out;
    }""")
    assert result == {
        "returnedWhilePending": False,
        "openWhilePending": True,
        "returnedForSecondRequest": False,
        "callsWhilePending": ["escape"],
        "openAfterFalse": True,
        "callsAfterAnswer": ["escape", "backdrop"],
        "openAfterTrue": False,
        "openAfterUndefined": False,
        "rejection": "guard failed",
        "openAfterRejection": True,
        "returnedForSyncGuard": True,
        "openAfterSyncGuard": False,
        "openAfterStaleAnswer": True,
        "openWhileBusy": True,
    }


@pytest.mark.playwright
@pytest.mark.parametrize("kind", ["create", "alter"])
def test_schema_modal_escape_confirmation_and_focus(page, datasette_server, kind):
    from playwright.sync_api import expect

    path = "data" if kind == "create" else "data/projects"
    page.goto(datasette_server + path)
    menu = page.locator("details.actions-menu-links")
    menu.locator("summary").click()
    selector = "data-database-action" if kind == "create" else "data-table-action"
    menu.locator(f'button[{selector}="{kind}-table"]').click()
    dialog = page.locator(f"#table-{kind}-dialog")
    if kind == "create":
        dialog.locator('input[name="table"]').fill("unsaved_table")
    else:
        dialog.locator(".table-alter-add-column").click()
    # Embedded browsers can silently dismiss native prompts, so discarding is
    # confirmed with an in-page dialog and never with window.confirm()
    native_prompts = []

    def dismiss(prompt):
        native_prompts.append(prompt.message)
        prompt.dismiss()

    page.on("dialog", dismiss)
    confirmation = page.locator("dialog.modal-confirm-dialog[open]")
    page.keyboard.press("Escape")
    expect(confirmation).to_be_visible()
    expect(confirmation.locator(".modal-confirm-message")).to_have_text(
        "Discard this new table?" if kind == "create" else "Discard table changes?"
    )
    expect(confirmation.locator(".modal-confirm-cancel")).to_have_text("Keep editing")
    expect(confirmation.locator(".modal-confirm-ok")).to_have_text("Discard")
    expect(confirmation.locator(".modal-confirm-ok")).to_be_focused()

    # Escape answers the confirmation without closing the dialog behind it
    page.keyboard.press("Escape")
    expect(confirmation).to_have_count(0)
    expect(dialog).to_be_visible()

    page.keyboard.press("Escape")
    confirmation.locator(".modal-confirm-cancel").click()
    expect(confirmation).to_have_count(0)
    expect(dialog).to_be_visible()

    page.keyboard.press("Escape")
    confirmation.locator(".modal-confirm-ok").click()
    expect(confirmation).to_have_count(0)
    expect(dialog).not_to_be_visible()
    expect(menu.locator("summary")).to_be_focused()
    assert native_prompts == []


@pytest.mark.playwright
def test_row_edit_discard_is_confirmed_in_page(page, datasette_server):
    from playwright.sync_api import expect

    native_prompts = []

    def dismiss(prompt):
        native_prompts.append(prompt.message)
        prompt.dismiss()

    page.on("dialog", dismiss)
    page.goto(datasette_server + "data/projects")
    page.locator('tr[data-row="1"] button[data-row-action="edit"]').click()
    dialog = page.locator("#row-edit-dialog")
    field = dialog.locator('input[name="title"]')
    expect(field).to_be_visible()
    original_title = field.input_value()
    field.fill("Unsaved title")

    confirmation = page.locator("dialog.modal-confirm-dialog[open]")
    page.keyboard.press("Escape")
    expect(confirmation.locator(".modal-confirm-message")).to_have_text(
        "Discard unsaved changes to this row?"
    )
    confirmation.locator(".modal-confirm-cancel").click()
    expect(dialog).to_be_visible()
    expect(field).to_have_value("Unsaved title")
    expect(field).to_be_focused()

    # Clicking outside the dialog asks too, and Discard closes it unsaved
    page.mouse.click(2, 2)
    confirmation.locator(".modal-confirm-ok").click()
    expect(dialog).not_to_be_visible()
    assert native_prompts == []
    assert project_row(datasette_server, 1)["title"] == original_title


def record_native_prompts(page):
    native_prompts = []

    def dismiss(prompt):
        native_prompts.append(prompt.message)
        prompt.dismiss()

    page.on("dialog", dismiss)
    return native_prompts


@pytest.mark.playwright
def test_modal_alert(page, datasette_server):
    from playwright.sync_api import expect

    native_prompts = record_native_prompts(page)
    page.goto(datasette_server)
    page.evaluate("""() => {
        const trigger = document.createElement('button');
        trigger.id = 'alert-trigger';
        trigger.textContent = 'Show alert';
        document.body.append(trigger);
        window.dismissed = 0;
        trigger.onclick = async () => {
            const result = await DatasetteModal.alert(window.alertOptions);
            window.alertResult = result;
            window.dismissed += 1;
        };
        window.alertOptions = {message: 'Could not save.\\nPlease try again.'};
    }""")
    trigger = page.locator("#alert-trigger")
    alert = page.locator("dialog.modal-alert-dialog[open]")
    ok = alert.locator(".modal-alert-ok")

    trigger.click()
    # A modal alertdialog named by its message, as a screen reader announces it
    expect(
        page.get_by_role("alertdialog", name="Could not save. Please try again.")
    ).to_be_visible()
    assert alert.evaluate("node => node.matches(':modal')")
    assert alert.evaluate("node => node.parentElement.localName") == "datasette-modal"
    # Line breaks in the message are kept, as they are by window.alert()
    message = alert.locator(".modal-confirm-message")
    assert message.evaluate("node => node.textContent") == (
        "Could not save.\nPlease try again."
    )
    assert message.evaluate("node => getComputedStyle(node).whiteSpace") == "pre-wrap"
    # OK is the only button and has focus, so Enter dismisses the alert
    expect(alert.locator("button")).to_have_count(1)
    expect(ok).to_have_text("OK")
    expect(ok).to_be_focused()
    assert page.evaluate("dismissed") == 0
    page.keyboard.press("Enter")
    expect(alert).to_have_count(0)
    page.wait_for_function("dismissed === 1")
    assert page.evaluate("alertResult") is None
    # ... and focus goes back to where it was
    expect(trigger).to_be_focused()
    # The dialog is removed from the page, not just closed
    expect(page.locator("dialog.modal-alert-dialog")).to_have_count(0)

    # Escape and a click outside the dialog dismiss it too
    trigger.click()
    expect(ok).to_be_focused()
    page.keyboard.press("Escape")
    expect(alert).to_have_count(0)
    page.wait_for_function("dismissed === 2")
    expect(trigger).to_be_focused()
    trigger.click()
    expect(alert).to_be_visible()
    page.mouse.click(2, 2)
    expect(alert).to_have_count(0)
    page.wait_for_function("dismissed === 3")

    # The button can be relabelled, and an Error is shown as its string
    page.evaluate("""() => {
        window.alertOptions = {message: new TypeError('Failed to fetch'), okLabel: 'Close'};
    }""")
    trigger.click()
    expect(message).to_have_text("TypeError: Failed to fetch")
    expect(ok).to_have_text("Close")
    ok.click()
    expect(alert).to_have_count(0)

    # A long message scrolls, leaving the button on screen
    page.evaluate("""() => {
        window.alertOptions = {message: 'A long line of text. '.repeat(2000)};
    }""")
    trigger.click()
    expect(ok).to_be_in_viewport(ratio=1)
    assert message.evaluate("node => node.scrollHeight > node.clientHeight")
    ok.click()
    expect(alert).to_have_count(0)
    assert native_prompts == []


@pytest.mark.playwright
def test_modal_alert_on_top_of_another_dialog(page, datasette_server):
    from playwright.sync_api import expect

    page.goto(datasette_server)
    page.evaluate("""() => {
        window.outerModal = DatasetteModal.create();
        outerModal.dialog.id = 'outer-modal';
        outerModal.dialog.innerHTML = '<button id="outer-button">Save</button>';
        document.body.append(outerModal);
        outerModal.show();
        DatasetteModal.alert({message: 'Could not save'});
    }""")
    alert = page.locator("dialog.modal-alert-dialog[open]")
    expect(alert.locator(".modal-alert-ok")).to_be_focused()
    # Escape dismisses the alert and leaves the dialog behind it open
    page.keyboard.press("Escape")
    expect(alert).to_have_count(0)
    expect(page.locator("#outer-modal")).to_be_visible()
    expect(page.locator("#outer-button")).to_be_focused()


@pytest.mark.playwright
def test_edit_tools_load_failure_is_shown_in_page(page, datasette_server):
    from playwright.sync_api import expect

    native_prompts = record_native_prompts(page)
    page.route("**/edit-tools.js*", lambda route: route.abort())
    page.goto(datasette_server + "data/projects")
    edit_button = page.locator('tr[data-row="1"] button[data-row-action="edit"]')
    edit_button.click()
    alert = page.locator("dialog.modal-alert-dialog[open]")
    expect(alert.locator(".modal-confirm-message")).to_have_text(
        "Could not load the editing tools. Please try again."
    )
    expect(page.locator("#row-edit-dialog")).to_have_count(0)
    alert.locator(".modal-alert-ok").click()
    expect(alert).to_have_count(0)
    expect(edit_button).not_to_have_attribute("aria-busy", "true")

    # Trying again works once the script can be loaded
    page.unroute("**/edit-tools.js*")
    edit_button.click()
    expect(page.locator("#row-edit-dialog")).to_be_visible()
    assert native_prompts == []


@pytest.mark.playwright
def test_api_explorer_errors_are_shown_in_page(page, datasette_server):
    from playwright.sync_api import expect

    native_prompts = record_native_prompts(page)
    page.goto(datasette_server + "-/api")
    alert = page.locator("dialog.modal-alert-dialog")
    json_input = page.locator("#apiJson")
    json_problem = page.locator("#json-problem")
    path_input = page.locator("#path")
    send = page.locator('#api-explorer-form input[type="submit"]')
    output = page.locator("#output")

    # The JSON box is only shown for POST
    expect(page.locator("#request-body")).to_be_hidden()
    page.locator(".method-toggle label", has_text="POST").click()
    json_input.fill("{not json")
    page.locator("#json-format").click()
    expect(json_problem).to_contain_text("This is not valid JSON")
    expect(json_input).to_be_focused()

    # Sending invalid JSON shows the same problem and sends nothing
    json_problem.evaluate("el => { el.hidden = true; }")
    path_input.fill("/data/projects/-/insert")
    send.click()
    expect(json_problem).to_contain_text("This is not valid JSON")
    expect(output).to_be_hidden()

    # A response that is not JSON is shown, and labelled as such
    page.locator(".method-toggle label", has_text="GET").click()
    path_input.fill("/data/projects")
    send.click()
    expect(page.locator("#response-status")).to_contain_text("HTTP 200")
    expect(page.locator("#response-meta")).to_contain_text("Not JSON: text/html")
    expect(page.locator("#response-body")).to_contain_text("<html")

    expect(alert).to_have_count(0)
    assert native_prompts == []
