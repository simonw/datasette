// Importing rows from CSV, TSV and JSON, for the create table dialog
// (edit-tools-table.js) and the insert rows dialog (edit-tools-rows.js).
//
// A file is never read into memory whole. It is read a chunk at a time,
// each chunk is parsed into rows, and the rows are sent to the insert or
// upsert API in batches, using its compact "columns" and "rows" form. The
// next chunk is only read once the batch before it has been saved, so a
// file of any size uses the memory of one chunk and one batch.
//
// - createDelimitedParser() parses CSV or TSV that arrives in pieces
// - readImportSample() reads the start of a file, for previews
// - delimitedImportSource() and arrayImportSource() supply rows
// - runRowImport() sends them, and asks what to do when something fails
// - createImportProgressPanel() is the progress bar and those questions

// How much of a file is read at a time
import { _E, rowMutationRequestError } from "datasette/edit-tools.js";

var IMPORT_CHUNK_BYTES = 1024 * 1024;
// How much of the start of a file a preview reads, the most rows that
// column types are detected from and the most rows a preview shows
var IMPORT_SAMPLE_BYTES = 1024 * 1024;
var IMPORT_SAMPLE_ROWS = 1000;
var IMPORT_PREVIEW_ROWS = 100;
// A batch is sent once its JSON is about this many characters, or it has
// this many rows
var IMPORT_BATCH_CHARS = 1000000;
var IMPORT_BATCH_ROWS = 20000;

// For tests, to send several batches without needing megabytes of data
function setImportBatchRows(rows) {
  IMPORT_BATCH_ROWS = rows;
}
// A file up to this size is put in the dialog's textarea, where it can be
// edited. A larger one is kept as a file.
var IMPORT_TEXTAREA_MAX_BYTES = 1024 * 1024;
// JSON cannot be read a piece at a time, so it has a size limit
var IMPORT_JSON_MAX_BYTES = 50 * 1024 * 1024;
// Once this many rows have been rejected by the server and skipped, the
// import asks before skipping more: each one takes several requests to find
var IMPORT_REJECTED_ROWS_BEFORE_ASKING = 1000;

function importNumberText(count) {
  return Number(count).toLocaleString("en-US");
}

function importBytesText(bytes) {
  if (bytes < 1024) {
    return bytes + " bytes";
  }
  var units = ["KB", "MB", "GB", "TB"];
  var value = bytes / 1024;
  var unit = 0;
  while (value >= 1024 && unit < units.length - 1) {
    value /= 1024;
    unit += 1;
  }
  return (
    (value >= 100 ? Math.round(value) : value.toFixed(1)) + " " + units[unit]
  );
}

function importRowsText(count) {
  return importNumberText(count) + " row" + (count === 1 ? "" : "s");
}

// The largest row, in characters, that an import accepts. A row longer
// than this is almost always the rest of a file following a stray quote.
function importMaxRowChars(maxPostBodyBytes) {
  return maxPostBodyBytes ? Math.floor(maxPostBodyBytes / 4) : 16 * 1024 * 1024;
}

function importBatchChars(maxPostBodyBytes) {
  // A character can be several bytes of JSON, so stay well under the limit
  return maxPostBodyBytes
    ? Math.max(
        1,
        Math.min(IMPORT_BATCH_CHARS, Math.floor(maxPostBodyBytes / 8)),
      )
    : IMPORT_BATCH_CHARS;
}

// A parser for CSV or TSV that arrives in pieces. push(text) returns the
// rows completed by that text, and end() the last row, as {rows, lines}:
// each row is a list of strings and lines has the line number that each
// row started on. Quoting follows splitDelimitedRows() in edit-tools.js.
// A delimiter of null means one value per line, with no quoting.
function createDelimitedParser(delimiter, options) {
  var maxRowChars = (options && options.maxRowChars) || 16 * 1024 * 1024;
  var delimiterCode = delimiter === null ? -1 : delimiter.charCodeAt(0);
  var quoteCode = delimiter === null ? -1 : 34;
  // Text that has not been parsed yet: always the start of a row
  var buffer = "";
  // The line number that buffer starts on
  var line = 1;

  function countNewlines(text) {
    var count = 0;
    var index = text.indexOf("\n");
    while (index !== -1) {
      count += 1;
      index = text.indexOf("\n", index + 1);
    }
    return count;
  }

  function parse(final) {
    var rows = [];
    var lines = [];
    var length = buffer.length;
    // The start of the row being parsed, and the line it is on
    var rowStart = 0;
    var rowLine = line;

    parsing: while (rowStart < length) {
      var cells = [];
      var cell = "";
      var inQuotes = false;
      var newlines = 0;
      var i = rowStart;
      var rowEnded = false;

      while (!rowEnded) {
        if (inQuotes) {
          var quote = buffer.indexOf('"', i);
          if (quote === -1 || (quote + 1 === length && !final)) {
            // The closing quote, or the character that says whether this
            // quote is the closing one, has not arrived yet
            if (final) {
              throw new Error(
                "Unclosed quoted value, in the row starting on line " +
                  importNumberText(rowLine) +
                  ".",
              );
            }
            break parsing;
          }
          var quoted = buffer.slice(i, quote);
          newlines += countNewlines(quoted);
          cell += quoted;
          if (buffer.charCodeAt(quote + 1) === 34) {
            cell += '"';
            i = quote + 2;
          } else {
            inQuotes = false;
            i = quote + 1;
          }
          continue;
        }

        var k = i;
        var code = -1;
        while (k < length) {
          code = buffer.charCodeAt(k);
          if (
            code === delimiterCode ||
            code === 10 ||
            code === 13 ||
            code === quoteCode
          ) {
            break;
          }
          k += 1;
        }
        if (k > i) {
          cell += buffer.slice(i, k);
        }
        if (k === length) {
          if (!final) {
            break parsing;
          }
          cells.push(cell);
          i = k;
          rowEnded = true;
        } else if (code === quoteCode) {
          inQuotes = true;
          i = k + 1;
        } else if (code === delimiterCode) {
          cells.push(cell);
          cell = "";
          i = k + 1;
        } else {
          // A line ending. \r might be the first half of \r\n.
          if (code === 13) {
            if (k + 1 === length && !final) {
              break parsing;
            }
            if (buffer.charCodeAt(k + 1) === 10) {
              k += 1;
            }
          }
          cells.push(cell);
          i = k + 1;
          newlines += 1;
          rowEnded = true;
        }
      }

      rows.push(cells);
      lines.push(rowLine);
      rowStart = i;
      rowLine += newlines;
    }

    buffer = rowStart ? buffer.slice(rowStart) : buffer;
    line = rowLine;
    if (!final && buffer.length > maxRowChars) {
      throw new Error(
        "The row starting on line " +
          importNumberText(line) +
          " is too large. It may have a quote that is never closed.",
      );
    }
    return { rows: rows, lines: lines };
  }

  return {
    push: function (text) {
      buffer = buffer ? buffer + text : text;
      return parse(false);
    },
    end: function () {
      var result = parse(true);
      buffer = "";
      return result;
    },
  };
}

function importRowIsBlank(row) {
  for (var i = 0; i < row.length; i += 1) {
    if (row[i].trim() !== "") {
      return false;
    }
  }
  return true;
}

// Reads the start of a file or Blob. Resolves to {text, complete}:
// complete is true if text is all of it. Otherwise text may stop part of
// the way through a row.
async function readImportSample(blob) {
  var complete = blob.size <= IMPORT_SAMPLE_BYTES;
  var buffer = await blob.slice(0, IMPORT_SAMPLE_BYTES).arrayBuffer();
  // stream: true leaves out a character that is cut in half at the end
  var text = new TextDecoder("utf-8").decode(buffer, { stream: !complete });
  return { text: text, complete: complete };
}

// The first character of text that is not whitespace says if it is JSON
function importTextLooksLikeJson(text) {
  var match = /\S/.exec(text);
  return !!match && (match[0] === "[" || match[0] === "{");
}

// The rows at the start of sample, the result of readImportSample(), as
// {rows, lines, complete}. Blank rows are left out. complete is true if
// these are all of the rows.
function parseImportSample(sample, delimiter, options) {
  var parser = createDelimitedParser(delimiter, options);
  var parsed = parser.push(sample.text);
  if (sample.complete) {
    var last = parser.end();
    parsed.rows = parsed.rows.concat(last.rows);
    parsed.lines = parsed.lines.concat(last.lines);
  }
  var rows = [];
  var lines = [];
  var limit = (options && options.limit) || Infinity;
  var complete = sample.complete;
  for (var i = 0; i < parsed.rows.length; i += 1) {
    if (importRowIsBlank(parsed.rows[i])) {
      continue;
    }
    if (rows.length >= limit) {
      complete = false;
      break;
    }
    rows.push(parsed.rows[i]);
    lines.push(parsed.lines[i]);
  }
  return { rows: rows, lines: lines, complete: complete };
}

// A source of rows for runRowImport(): the rows of a CSV or TSV file or
// Blob, read a chunk at a time. Blank rows are left out, as are the first
// skipRows rows that are not blank - the header.
function delimitedImportSource(blob, delimiter, options) {
  var parser = createDelimitedParser(delimiter, options);
  var decoder = new TextDecoder("utf-8");
  var offset = 0;
  var finished = false;
  var toSkip = (options && options.skipRows) || 0;

  function withoutBlankRows(parsed) {
    var rows = [];
    var lines = [];
    for (var i = 0; i < parsed.rows.length; i += 1) {
      if (importRowIsBlank(parsed.rows[i])) {
        continue;
      }
      if (toSkip > 0) {
        toSkip -= 1;
        continue;
      }
      rows.push(parsed.rows[i]);
      lines.push(parsed.lines[i]);
    }
    return { rows: rows, lines: lines };
  }

  return {
    totalBytes: blob.size,
    bytesRead: function () {
      return offset;
    },
    // The next rows as {rows, lines}, or null after the last of them
    next: async function () {
      while (!finished) {
        var parsed;
        if (offset >= blob.size) {
          finished = true;
          var rest = decoder.decode();
          parsed = rest ? parser.push(rest) : { rows: [], lines: [] };
          var last = parser.end();
          parsed = {
            rows: parsed.rows.concat(last.rows),
            lines: parsed.lines.concat(last.lines),
          };
        } else {
          var buffer = await blob
            .slice(offset, offset + IMPORT_CHUNK_BYTES)
            .arrayBuffer();
          offset += buffer.byteLength;
          parsed = parser.push(decoder.decode(buffer, { stream: true }));
        }
        var result = withoutBlankRows(parsed);
        if (result.rows.length) {
          return result;
        }
      }
      return null;
    },
  };
}

// A source of rows for runRowImport() from rows that are already in memory
function arrayImportSource(rows) {
  var index = 0;
  var size = 1000;
  return {
    totalBytes: rows.length,
    bytesRead: function () {
      return index;
    },
    countsRows: true,
    next: async function () {
      if (index >= rows.length) {
        return null;
      }
      var slice = rows.slice(index, index + size);
      var lines = slice.map(function (_row, offset) {
        return index + offset + 1;
      });
      index += slice.length;
      return { rows: slice, lines: lines };
    },
  };
}

function importErrorMessage(response, data) {
  var message = rowMutationRequestError(response, data).message;
  // A batch can fail with an error for every one of its rows
  return message.length > 500 ? message.slice(0, 500) + "…" : message;
}

// Sends one batch. Resolves to the response if it was saved, which says
// how many rows were ignored if "ignore" was used. Otherwise it throws an Error
// with a saved property: false if the server said that nothing was saved,
// or null if there is no telling - the connection failed, or something
// between here and Datasette returned an error.
async function postImportBatch(url, columns, rows, extraBody) {
  var body = { columns: columns, rows: rows };
  Object.keys(extraBody || {}).forEach(function (key) {
    body[key] = extraBody[key];
  });
  var response;
  try {
    response = await fetch(url, {
      method: "POST",
      headers: {
        "Content-Type": "application/json",
        Accept: "application/json",
      },
      body: JSON.stringify(body),
    });
  } catch (_error) {
    var networkError = new Error("The connection failed.");
    networkError.saved = null;
    throw networkError;
  }
  var data = null;
  try {
    data = await response.json();
  } catch (_error) {
    data = null;
  }
  if (response.ok && !(data && data.ok === false)) {
    return data;
  }
  var error = new Error(importErrorMessage(response, data));
  error.status = response.status;
  // Datasette's own errors are JSON with "ok": false
  error.saved =
    data && data.ok === false && response.status < 500 ? false : null;
  throw error;
}

// Reads rows from a source and sends them in batches. Resolves to its
// stats once every row has been sent, or the import has been stopped:
//
//   {status, rowsSent, rowsIgnored, rowsSkipped, rowsRead, bytesRead,
//    totalBytes, error}
//
// rowsSent is the rows that were sent and saved. rowsIgnored is how many
// of those the server ignored because they exist already, which it only
// does with "ignore": true. rowsSkipped is the rows that were not sent,
// or were sent and rejected.
//
// status is "complete", "stopped" (by an answer to a question, or by
// isCancelled) or "failed" (the file could not be read or parsed, with
// the reason as error).
//
// options:
//   source      - delimitedImportSource() or arrayImportSource()
//   mapRow      - function (row, rowNumber, line) returning the list of
//                 values to send, in the order of columns. It throws an
//                 Error for a row that cannot be imported.
//   columns     - the column names to send
//   url         - the insert or upsert API
//   body        - other keys for the request body, such as {ignore: true}
//   safeToResend - true if sending a batch a second time cannot add its
//                 rows twice
//   ignoreWhenResending - true to resend a batch that may have been saved
//                 with "ignore": true, for a table that this import made
//   canIgnore   - true if "ignore": true can be used to skip duplicates
//   maxPostBodyBytes - the max_post_body_bytes setting
//   isCancelled - function returning true once the import should stop
//   onProgress  - function (stats), called as the import proceeds
//   ask         - function (question) resolving to the answer chosen, see
//                 createImportProgressPanel(). question is
//                 {message, detail, choices: [{value, label, primary}]}.
async function runRowImport(options) {
  var source = options.source;
  var columns = options.columns;
  var body = Object.assign({}, options.body || {});
  var maxBatchChars = importBatchChars(options.maxPostBodyBytes);
  var stats = {
    status: "running",
    rowsSent: 0,
    rowsIgnored: 0,
    rowsSkipped: 0,
    rowsRead: 0,
    bytesRead: 0,
    totalBytes: source.totalBytes,
    countsRows: !!source.countsRows,
    error: null,
  };
  var skipAllBadRows = false;
  var skipAllRejectedRows = false;
  var rejectedRows = 0;
  var batch = [];
  var batchRowNumbers = [];
  var batchChars = 0;

  function progress() {
    stats.bytesRead = source.bytesRead();
    if (options.onProgress) {
      options.onProgress(stats);
    }
  }

  function cancelled() {
    return !!(options.isCancelled && options.isCancelled());
  }

  function rowRangeText(rowNumbers) {
    var first = rowNumbers[0];
    var last = rowNumbers[rowNumbers.length - 1];
    return first === last
      ? "row " + importNumberText(first)
      : "rows " + importNumberText(first) + " to " + importNumberText(last);
  }

  // Asks what to do about a row that cannot be imported. Resolves to
  // false if the import should stop.
  async function skipBadRow(message, rejected) {
    var skipAll = rejected ? skipAllRejectedRows : skipAllBadRows;
    if (
      rejected &&
      skipAll &&
      rejectedRows > 0 &&
      rejectedRows % IMPORT_REJECTED_ROWS_BEFORE_ASKING === 0
    ) {
      skipAll = false;
      message =
        importRowsText(rejectedRows) +
        " have been rejected and skipped so far. The latest: " +
        message;
    }
    if (!skipAll) {
      var choices = [
        { value: "skip", label: "Skip this row", primary: true },
        {
          value: "skip-all",
          label: rejected
            ? "Skip all rejected rows"
            : "Skip all rows like this",
        },
      ];
      if (
        rejected &&
        options.canIgnore &&
        !body.ignore &&
        /UNIQUE constraint failed/.test(message)
      ) {
        choices.push({ value: "ignore", label: "Skip all duplicates" });
      }
      choices.push({ value: "stop", label: "Stop import" });
      var answer = await options.ask({ message: message, choices: choices });
      if (answer === "stop") {
        return false;
      }
      if (answer === "ignore") {
        body.ignore = true;
        // The row is sent again, and this time it is ignored
        return "resend";
      }
      if (answer === "skip-all") {
        if (rejected) {
          skipAllRejectedRows = true;
        } else {
          skipAllBadRows = true;
        }
      }
    }
    if (rejected) {
      rejectedRows += 1;
    }
    stats.rowsSkipped += 1;
    return true;
  }

  // Sends rows, which have the row numbers rowNumbers. Resolves to false
  // if the import should stop.
  async function send(rows, rowNumbers) {
    var resendBody = null;
    // True once an attempt to send these rows may have saved them
    var maybeSaved = false;
    while (true) {
      if (cancelled()) {
        return false;
      }
      try {
        var saved = await postImportBatch(
          options.url,
          columns,
          rows,
          resendBody || body,
        );
        stats.rowsSent += rows.length;
        // Rows ignored when sending them for a second time are most
        // likely the rows that the first attempt saved
        if (saved && typeof saved.ignored === "number" && !maybeSaved) {
          stats.rowsIgnored += saved.ignored;
        }
        progress();
        return true;
      } catch (error) {
        if (
          error.saved === false &&
          (error.status === 400 || error.status === 413)
        ) {
          // One of these rows is the problem, and none of them were
          // saved. Send each half on its own to find it.
          if (rows.length > 1) {
            var half = Math.ceil(rows.length / 2);
            return (
              (await send(rows.slice(0, half), rowNumbers.slice(0, half))) &&
              (await send(rows.slice(half), rowNumbers.slice(half)))
            );
          }
          var skipped = await skipBadRow(
            "Row " +
              importNumberText(rowNumbers[0]) +
              " was rejected: " +
              error.message,
            true,
          );
          if (skipped === "resend") {
            continue;
          }
          return skipped;
        }
        var range = rowRangeText(rowNumbers);
        var question;
        if (error.saved === false) {
          question = {
            message: "Could not save " + range + ": " + error.message,
            detail: "None of those rows were saved.",
            choices: [
              { value: "retry", label: "Try again", primary: true },
              { value: "stop", label: "Stop import" },
            ],
          };
        } else {
          var safe =
            options.safeToResend || body.ignore || options.ignoreWhenResending;
          question = {
            message: "Could not save " + range + ": " + error.message,
            detail: safe
              ? "They may or may not have been saved. Trying again will not add them twice."
              : "They may or may not have been saved. If they were, trying again will add them a second time.",
            choices: [
              { value: "retry", label: "Try again", primary: true },
              {
                value: "skip",
                label:
                  "Skip " + (rows.length === 1 ? "this row" : "these rows"),
              },
              { value: "stop", label: "Stop import" },
            ],
          };
        }
        var answer = await options.ask(question);
        if (answer === "stop") {
          return false;
        }
        if (answer === "skip") {
          stats.rowsSkipped += rows.length;
          return true;
        }
        if (error.saved === null) {
          maybeSaved = true;
          if (options.ignoreWhenResending) {
            resendBody = Object.assign({}, body, { ignore: true });
          }
        }
      }
    }
  }

  async function flush() {
    if (!batch.length) {
      return true;
    }
    var rows = batch;
    var rowNumbers = batchRowNumbers;
    batch = [];
    batchRowNumbers = [];
    batchChars = 0;
    return send(rows, rowNumbers);
  }

  function stopped() {
    stats.status = "stopped";
    progress();
    return stats;
  }

  while (true) {
    if (cancelled()) {
      return stopped();
    }
    var chunk;
    try {
      chunk = await source.next();
    } catch (error) {
      // Everything before the part that could not be read is still sent
      if (!(await flush())) {
        return stopped();
      }
      stats.status = "failed";
      stats.error = error.message || "Could not read the file.";
      progress();
      return stats;
    }
    if (!chunk) {
      break;
    }
    for (var i = 0; i < chunk.rows.length; i += 1) {
      stats.rowsRead += 1;
      var rowNumber = stats.rowsRead;
      var values;
      try {
        values = options.mapRow(chunk.rows[i], rowNumber, chunk.lines[i]);
      } catch (error) {
        // Send the rows before this one first, so that "stop" stops here
        if (!(await flush())) {
          return stopped();
        }
        var line = chunk.lines[i];
        var skipped = await skipBadRow(
          "Row " +
            importNumberText(rowNumber) +
            (source.countsRows
              ? ""
              : ", on line " + importNumberText(line) + ",") +
            " " +
            error.message,
          false,
        );
        if (!skipped) {
          return stopped();
        }
        continue;
      }
      batch.push(values);
      batchRowNumbers.push(rowNumber);
      batchChars += 2;
      for (var j = 0; j < values.length; j += 1) {
        var value = values[j];
        batchChars += typeof value === "string" ? value.length + 3 : 8;
      }
      if (batchChars >= maxBatchChars || batch.length >= IMPORT_BATCH_ROWS) {
        if (!(await flush())) {
          return stopped();
        }
      }
    }
    progress();
  }
  if (!(await flush())) {
    return stopped();
  }
  stats.status = "complete";
  progress();
  return stats;
}

// The progress of an import, and the questions that it asks. Returns
// {element, verb, update(stats), ask(question), reset()}. verb is the
// past tense for what happens to rows, such as "imported", and can be
// changed. classes can have more class names for the element, bar and
// status.
function createImportProgressPanel(verb, classes) {
  function className(name, key) {
    return name + (classes && classes[key] ? " " + classes[key] : "");
  }
  var bar = _E("progress", {
    class: className("import-progress-bar", "bar"),
    max: 1,
    value: 0,
  });
  var status = _E("p", {
    class: className("import-progress-status", "status"),
  });
  var message = _E("p", { class: "import-progress-message" });
  var detail = _E("p", { class: "import-progress-detail" });
  var choices = _E("div", { class: "import-progress-choices" });
  var question = _E(
    "div",
    {
      class: "import-progress-question",
      hidden: true,
      attrs: { role: "alertdialog", "aria-label": "Import problem" },
    },
    message,
    detail,
    choices,
  );
  var element = _E(
    "div",
    { class: className("import-progress", "element"), hidden: true },
    bar,
    status,
    question,
  );
  var lastUpdate = 0;

  function statusText(stats) {
    var ignored = stats.rowsIgnored || 0;
    var parts = [importRowsText(stats.rowsSent - ignored) + " " + panel.verb];
    if (ignored) {
      parts.push(importNumberText(ignored) + " already existed");
    }
    if (stats.rowsSkipped) {
      parts.push(importNumberText(stats.rowsSkipped) + " skipped");
    }
    if (stats.status === "running" && stats.totalBytes) {
      parts.push(
        stats.countsRows
          ? "of " + importNumberText(stats.totalBytes)
          : Math.floor((stats.bytesRead / stats.totalBytes) * 100) +
              "% of " +
              importBytesText(stats.totalBytes),
      );
    }
    var text = parts.join(", ") + (stats.status === "running" ? "…" : ".");
    if (stats.status === "stopped") {
      return "Import stopped. " + text;
    }
    if (stats.status === "failed") {
      return stats.error + " " + text;
    }
    return text;
  }

  var panel = {
    element: element,
    verb: verb,
    update: function (stats) {
      element.hidden = false;
      bar.max = stats.totalBytes || 1;
      bar.value =
        stats.status === "complete"
          ? bar.max
          : Math.min(stats.bytesRead, bar.max);
      // The text is not changed more than a few times a second
      var now = Date.now();
      if (stats.status !== "running" || now - lastUpdate > 150) {
        lastUpdate = now;
        status.textContent = statusText(stats);
      }
    },
    // Shows a question with a button for each choice, and resolves to the
    // value of the one that is chosen
    ask: function (asked) {
      return new Promise(function (resolve) {
        message.textContent = asked.message;
        detail.textContent = asked.detail || "";
        detail.hidden = !asked.detail;
        choices.textContent = "";
        asked.choices.forEach(function (choice) {
          var button = _E("button", {
            type: "button",
            class:
              "modal-btn " +
              (choice.primary ? "modal-btn-primary" : "modal-btn-ghost") +
              " import-progress-choice",
            text: choice.label,
            dataset: { importChoice: choice.value },
            on: {
              click: function () {
                question.hidden = true;
                choices.textContent = "";
                resolve(choice.value);
              },
            },
          });
          choices.appendChild(button);
        });
        element.hidden = false;
        question.hidden = false;
        var first = choices.querySelector("button");
        if (first) {
          first.focus();
        }
      });
    },
    reset: function () {
      element.hidden = true;
      question.hidden = true;
      choices.textContent = "";
      status.textContent = "";
      bar.max = 1;
      bar.value = 0;
      lastUpdate = 0;
    },
  };
  return panel;
}

// Asks before the page is left while an import is running. Returns a
// function that stops asking.
function warnBeforeLeavingDuringImport() {
  function handler(ev) {
    ev.preventDefault();
    ev.returnValue = "";
  }
  window.addEventListener("beforeunload", handler);
  return function () {
    window.removeEventListener("beforeunload", handler);
  };
}

export {
  arrayImportSource,
  createDelimitedParser,
  createImportProgressPanel,
  delimitedImportSource,
  IMPORT_JSON_MAX_BYTES,
  IMPORT_PREVIEW_ROWS,
  IMPORT_SAMPLE_BYTES,
  IMPORT_SAMPLE_ROWS,
  IMPORT_TEXTAREA_MAX_BYTES,
  importBytesText,
  importMaxRowChars,
  importNumberText,
  importRowsText,
  importTextLooksLikeJson,
  parseImportSample,
  readImportSample,
  runRowImport,
  setImportBatchRows,
  warnBeforeLeavingDuringImport,
};
