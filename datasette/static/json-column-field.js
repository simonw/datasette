// Datasette's own makeColumnField() plugin, which gives JSON columns a
// textarea that checks the JSON is valid in the row insert and edit
// dialogs.
//
// It is registered when the page loads, rather than by edit-tools-rows.js
// when a dialog first opens, so that it keeps its place in plugin
// registration order - the first makeColumnField() to return a control
// wins.

function validateJsonColumnField(field) {
  const value = field.input.value;
  if (value.trim() === "") {
    field.clearValidity();
    return true;
  }
  try {
    JSON.parse(value);
    field.clearValidity();
    return true;
  } catch (error) {
    field.setValidity(
      "Invalid JSON" + (error && error.message ? ": " + error.message : ""),
    );
    return false;
  }
}

document.addEventListener("datasette_init", (event) => {
  event.detail.registerPlugin("datasette-json-column", {
    version: "1.0",
    makeColumnField(context) {
      if (!context.columnType || context.columnType.type !== "json") {
        return;
      }
      return {
        useTextarea: true,
        render(field) {
          field.input.addEventListener("input", () =>
            validateJsonColumnField(field),
          );
          field.input.addEventListener("change", () =>
            validateJsonColumnField(field),
          );
          validateJsonColumnField(field);
          return field.input;
        },
        focus(field) {
          field.input.focus();
        },
      };
    },
  });
});
