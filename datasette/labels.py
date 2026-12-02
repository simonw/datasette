"""
Table labels: the text that names each row of a table.

A table's label is usually one of its columns, its label column. It can also
be a template that combines several columns, such as ``{app_label}:
{model}``. The only syntax is ``{column}``, which is replaced by that
column's value, with ``{{`` and ``}}`` for literal braces.

See ``Database.table_label()`` for how a table's label is chosen.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from .utils import escape_sqlite, key_value_display


class LabelTemplateError(ValueError):
    "A label template or list of label columns that cannot be used"


def parse_label_spec(spec: str | list) -> tuple:
    """
    The parts of a ``label_column`` value, as a tuple of ``("column", name)``
    and ``("text", literal)`` pairs. ``spec`` is one of:

    - a column name, such as ``"title"``
    - a template, any string with a ``{`` or ``}`` in it, such as
      ``"{app_label}: {model}"``
    - a list of column names, shown separated by spaces

    Raises ``LabelTemplateError`` if it cannot be parsed. The column names
    are not checked against a table, see ``resolve_label()``.
    """
    if isinstance(spec, (list, tuple)):
        if not spec:
            raise LabelTemplateError("A list of label columns cannot be empty")
        parts = []
        for name in spec:
            if not isinstance(name, str) or not name:
                raise LabelTemplateError(
                    "A list of label columns must contain column names"
                )
            if parts:
                parts.append(("text", " "))
            parts.append(("column", name))
        return tuple(parts)
    if not isinstance(spec, str) or not spec.strip():
        raise LabelTemplateError("A label column must be a column name or template")
    if "{" not in spec and "}" not in spec:
        return (("column", spec),)
    parts = []
    text = []
    i = 0
    while i < len(spec):
        char = spec[i]
        if char == "{" and spec.startswith("{{", i):
            text.append("{")
            i += 2
        elif char == "}" and spec.startswith("}}", i):
            text.append("}")
            i += 2
        elif char == "{":
            end = spec.find("}", i + 1)
            if end == -1:
                raise LabelTemplateError(
                    "Label template has a { with no closing }, use {{ for a "
                    "literal {"
                )
            name = spec[i + 1 : end]
            if not name:
                raise LabelTemplateError("Label template has an empty {}")
            if "{" in name:
                raise LabelTemplateError(f"Label template has a {{ inside {{{name}}}")
            if text:
                parts.append(("text", "".join(text)))
                text = []
            parts.append(("column", name))
            i = end + 1
        elif char == "}":
            raise LabelTemplateError(
                "Label template has a } with no opening {, use }} for a literal }"
            )
        else:
            text.append(char)
            i += 1
    if text:
        parts.append(("text", "".join(text)))
    if not any(kind == "column" for kind, _ in parts):
        raise LabelTemplateError("Label template must use at least one {column}")
    return tuple(parts)


def resolve_label(spec: str | list, column_names, source: str) -> TableLabel:
    """
    The ``TableLabel`` for ``spec`` (see ``parse_label_spec()``) on a table
    with these columns. Column names are matched case-insensitively, as
    SQLite does, and the label uses each column's own spelling. Raises
    ``LabelTemplateError`` if the spec cannot be parsed or names a column the
    table does not have.
    """
    parts = parse_label_spec(spec)
    by_lower = {}
    for name in column_names:
        by_lower.setdefault(name.lower(), name)
    resolved = []
    for kind, value in parts:
        if kind == "column":
            actual = by_lower.get(value.lower())
            if actual is None:
                raise LabelTemplateError(f"Column not found: {value}")
            value = actual
        resolved.append((kind, value))
    return TableLabel(parts=tuple(resolved), source=source)


def _escape_template_text(text: str) -> str:
    return text.replace("{", "{{").replace("}", "}}")


@dataclass(frozen=True)
class TableLabel:
    """
    How a table's rows are labelled: either a single column, or a template
    that combines columns and text. ``source`` is ``"saved"`` for a label
    set with the set label column API, ``"configured"`` for one from the
    ``label_column`` table configuration and ``"detected"`` for one that
    Datasette detected.
    """

    parts: tuple
    source: str

    @classmethod
    def for_column(cls, column: str, source: str) -> TableLabel:
        return cls(parts=(("column", column),), source=source)

    @property
    def column(self) -> str | None:
        "The label column, or None if the label is a template"
        if len(self.parts) == 1:
            return self.parts[0][1]
        return None

    @property
    def columns(self) -> list[str]:
        "The columns that the label uses, in the order they first appear"
        return list(
            dict.fromkeys(value for kind, value in self.parts if kind == "column")
        )

    @property
    def template(self) -> str | None:
        "The label template, such as ``{app_label}: {model}``, or None"
        if self.column is not None:
            return None
        return "".join(
            "{" + value + "}" if kind == "column" else _escape_template_text(value)
            for kind, value in self.parts
        )

    @property
    def spec(self) -> str:
        """
        The label as a ``label_column`` value: the column name, or the
        template
        """
        return self.column if self.column is not None else self.template

    def sql(self, alias: str | None = None) -> str:
        """
        A SQL expression for the label. For a single column that is the
        column, with its own type. For a template it is text, or null if
        every column it uses is null or empty, so that the row's key is
        shown instead. ``alias`` is the table alias to qualify columns with.
        """
        prefix = f"{alias}." if alias else ""
        if self.column is not None:
            return prefix + escape_sqlite(self.column)

        def value(column):
            quoted = prefix + escape_sqlite(column)
            # Binary values as "binary 0102", as key_value_display() does
            return (
                f"coalesce(case when typeof({quoted}) = 'blob' then "
                f"'binary ' || lower(hex({quoted})) else cast({quoted} as text) "
                "end, '')"
            )

        pieces = [
            value(item) if kind == "column" else _sql_string(item)
            for kind, item in self.parts
        ]
        empty = " || ".join(value(column) for column in self.columns)
        return "(case when {} = '' then null else {} end)".format(
            empty, " || ".join(pieces)
        )

    def render(self, row: Any) -> str | None:
        """
        The label of a row, which can be a ``Row`` or a dictionary, as text,
        or None if it has none. For a single column label that is itself a
        foreign key, the label that column was expanded to is used. Returns
        None if the row does not have every column the label uses, such as
        a row from a page where ``?_col=`` left some out.
        """
        values = {}
        for column in self.columns:
            try:
                values[column] = row[column]
            except (KeyError, IndexError):
                return None
        if self.column is not None:
            value = values[self.column]
            # The row can be a plain dictionary, which has no labels
            value = getattr(row, "labels", {}).get(self.column, value)
            if value is None or value == "":
                return None
            return key_value_display(value)
        if all(values[c] is None or values[c] == "" for c in self.columns):
            return None
        return "".join(
            (
                ("" if values[item] is None else key_value_display(values[item]))
                if kind == "column"
                else item
            )
            for kind, item in self.parts
        )


def label_info(label: TableLabel | None) -> dict | None:
    """
    A table's label for the JSON API: ``label_column``, or ``label_template``
    for a label that combines several columns, the ``columns`` it uses and
    its ``source``. None if the table has no label.
    """
    if label is None:
        return None
    return {
        "label_column": label.column,
        "label_template": label.template,
        "columns": label.columns,
        "source": label.source,
    }


def _sql_string(text: str) -> str:
    return "'" + text.replace("'", "''") + "'"
