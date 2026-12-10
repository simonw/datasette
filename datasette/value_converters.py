from __future__ import annotations

from dataclasses import dataclass
from typing import Any


@dataclass(frozen=True)
class ConverterOption:
    """Declarative option for a :class:`ValueConverter`, rendered automatically
    by the Bulk Update UI."""

    name: str
    label: str
    type: str = "text"  # "text" | "checkbox" | "select"
    default: Any = ""
    placeholder: str = ""
    choices: tuple[tuple[str, str], ...] = ()
    help: str = ""

    def to_dict(self) -> dict:
        data = {
            "name": self.name,
            "label": self.label,
            "type": self.type,
            "default": self.default,
            "placeholder": self.placeholder,
            "help": self.help,
        }
        if self.choices:
            data["choices"] = [[v, lbl] for v, lbl in self.choices]
        return data


class ValueConverter:
    """Base class for value conversion functions used in bulk updates.

    Subclasses can be registered by plugins via the
    ``register_value_converters(datasette)`` hook.

    Implement either:

    - ``convert(self, value, options)`` (or ``make_converter(self, options)``)
      for Python transformations, executed via a temporary SQLite function; or
    - ``sql_expression(self, column_sql, options, alloc_param)`` returning a
      SQLite SQL expression string for pure-SQL transformations (with
      ``uses_python = False``).
    """

    name: str
    label: str
    description: str = ""
    category: str = "Convert"
    options: tuple[ConverterOption, ...] = ()
    uses_python: bool = True
    handle_null: bool = False

    def validate_options(self, raw_options: dict | None) -> dict:
        if raw_options is None:
            raw_options = {}
        if not isinstance(raw_options, dict):
            raise ValueError("Converter options must be an object")
        validated = {}
        for opt in self.options:
            val = raw_options.get(opt.name, opt.default)
            if opt.type == "checkbox":
                validated[opt.name] = bool(val)
            elif opt.type == "select":
                valid_values = {choice[0] for choice in opt.choices}
                if val not in valid_values:
                    raise ValueError(
                        f"Invalid value {val!r} for option {opt.name!r}"
                    )
                validated[opt.name] = val
            else:
                if val is None:
                    val = ""
                if not isinstance(val, str):
                    val = str(val)
                validated[opt.name] = val
        return validated

    def sql_expression(
        self, column_sql: str, options: dict, alloc_param
    ) -> str | None:
        return None

    def make_converter(self, options: dict):
        return lambda value: self.convert(value, options)

    def convert(self, value, options: dict):
        raise NotImplementedError

    def to_metadata(self) -> dict:
        return {
            "name": self.name,
            "label": self.label,
            "description": self.description,
            "category": self.category,
            "uses_python": bool(self.uses_python),
            "options": [opt.to_dict() for opt in self.options],
        }
