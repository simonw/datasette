from __future__ import annotations

import datetime
import html
import json
import math
import re
import unicodedata
import urllib.parse
from decimal import Decimal, InvalidOperation
from html.parser import HTMLParser

from datasette import hookimpl
from datasette.value_converters import ConverterOption, ValueConverter

_DATE_DEFAULT_A = datetime.datetime(1900, 1, 1, 0, 0, 0)
_DATE_DEFAULT_B = datetime.datetime(1900, 1, 1, 12, 34, 56)
_TRACKING_PARAM_PREFIXES = ("utm_",)
_TRACKING_PARAM_NAMES = frozenset({"fbclid", "gclid", "mc_cid", "mc_eid", "ref"})
_TRUE_STRINGS = frozenset({"1", "true", "t", "yes", "y", "on"})
_FALSE_STRINGS = frozenset({"0", "false", "f", "no", "n", "off"})


class NormalizeDateConverter(ValueConverter):
    name = "normalize_date"
    label = "Normalize date / datetime"
    description = "Normalize dates and datetimes to YYYY-MM-DD or YYYY-MM-DD HH:MM:SS."
    category = "Dates & times"
    options = (
        ConverterOption(
            name="mode",
            label="Output format",
            type="select",
            default="auto",
            choices=(
                ("auto", "Auto (YYYY-MM-DD or YYYY-MM-DD HH:MM:SS)"),
                ("date", "Date only (YYYY-MM-DD)"),
                ("datetime", "Datetime (YYYY-MM-DD HH:MM:SS)"),
            ),
        ),
        ConverterOption(
            name="dayfirst",
            label="Day first (DD/MM/YYYY)",
            type="checkbox",
            default=False,
        ),
        ConverterOption(
            name="fuzzy",
            label="Fuzzy parse (extract date from surrounding text)",
            type="checkbox",
            default=False,
        ),
    )

    def make_converter(self, options: dict):
        from dateutil import parser as dateutil_parser

        mode = options["mode"]
        dayfirst = options["dayfirst"]
        fuzzy = options["fuzzy"]

        def _convert(value):
            if isinstance(value, bytes):
                raise ValueError("Cannot parse binary data as date")  # noqa: TRY004
            text = str(value).strip()
            if not text:
                return value
            parsed_a = dateutil_parser.parse(
                text, dayfirst=dayfirst, fuzzy=fuzzy, default=_DATE_DEFAULT_A
            )
            if mode == "date":
                return parsed_a.strftime("%Y-%m-%d")
            if mode == "datetime":
                return parsed_a.strftime("%Y-%m-%d %H:%M:%S")
            # Auto mode: parse with a second default whose time differs; if any
            # time component stays identical, the input explicitly included time
            # (e.g. "2024/03/15 14:30" matches hour/minute even without seconds).
            parsed_b = dateutil_parser.parse(
                text, dayfirst=dayfirst, fuzzy=fuzzy, default=_DATE_DEFAULT_B
            )
            has_time = (
                parsed_a.hour == parsed_b.hour
                or parsed_a.minute == parsed_b.minute
                or parsed_a.second == parsed_b.second
            )
            if has_time:
                return parsed_a.strftime("%Y-%m-%d %H:%M:%S")
            return parsed_a.strftime("%Y-%m-%d")

        return _convert


class UnixTimestampConverter(ValueConverter):
    name = "unix_timestamp"
    label = "Unix timestamp → ISO date/time"
    description = "Convert Unix epoch seconds (or milliseconds) to UTC ISO format."
    category = "Dates & times"
    options = (
        ConverterOption(
            name="mode",
            label="Output format",
            type="select",
            default="datetime",
            choices=(
                ("datetime", "Datetime (YYYY-MM-DD HH:MM:SS)"),
                ("date", "Date only (YYYY-MM-DD)"),
            ),
        ),
    )

    def make_converter(self, options: dict):
        fmt = "%Y-%m-%d" if options["mode"] == "date" else "%Y-%m-%d %H:%M:%S"

        def _convert(value):
            if isinstance(value, (bool, bytes)):
                raise ValueError("Not a timestamp")  # noqa: TRY004
            text = str(value).strip()
            if not text:
                return value
            ts = float(text)
            if not math.isfinite(ts):
                raise ValueError("Non-finite timestamp")
            # Auto-detect milliseconds
            if abs(ts) >= 1e11:
                ts /= 1000.0
            dt = datetime.datetime.fromtimestamp(ts, tz=datetime.UTC)
            return dt.strftime(fmt)

        return _convert


class TrimWhitespaceConverter(ValueConverter):
    name = "trim"
    label = "Trim whitespace"
    description = ""
    category = "Text"
    uses_python = False
    options = (
        ConverterOption(
            name="side",
            label="Trim",
            type="select",
            default="both",
            choices=(
                ("both", "Both ends"),
                ("left", "Leading only"),
                ("right", "Trailing only"),
            ),
        ),
    )

    def sql_expression(self, column_sql: str, options: dict, alloc_param) -> str:
        fn = {"both": "trim", "left": "ltrim", "right": "rtrim"}[options["side"]]
        return f"{fn}({column_sql})"


class LowercaseConverter(ValueConverter):
    name = "lower"
    label = "Convert to lowercase"
    description = ""
    category = "Text"
    uses_python = False

    def sql_expression(self, column_sql: str, options: dict, alloc_param) -> str:
        return f"lower({column_sql})"


class UppercaseConverter(ValueConverter):
    name = "upper"
    label = "Convert to UPPERCASE"
    description = ""
    category = "Text"
    uses_python = False

    def sql_expression(self, column_sql: str, options: dict, alloc_param) -> str:
        return f"upper({column_sql})"


class CollapseWhitespaceConverter(ValueConverter):
    name = "collapse_whitespace"
    label = "Collapse whitespace"
    description = "Trim edges and collapse internal newlines, tabs, and runs of spaces into single spaces."
    category = "Text"

    def convert(self, value, options: dict):
        if isinstance(value, bytes):
            raise TypeError("Cannot collapse whitespace on binary data")
        return re.sub(r"\s+", " ", str(value)).strip()


class TitleCaseConverter(ValueConverter):
    name = "title_case"
    label = "Title Case"
    description = ""
    category = "Text"

    def convert(self, value, options: dict):
        if isinstance(value, bytes):
            raise TypeError("Cannot title-case binary data")
        return str(value).title()


class SlugifyConverter(ValueConverter):
    name = "slugify"
    label = "Slugify (URL-friendly)"
    description = "Normalize text into lowercase hyphen-separated ASCII slugs."
    category = "Text"

    def convert(self, value, options: dict):
        if isinstance(value, bytes):
            raise TypeError("Cannot slugify binary data")
        text = unicodedata.normalize("NFKD", str(value))
        text = text.encode("ascii", "ignore").decode("ascii").lower()
        return re.sub(r"[^a-z0-9]+", "-", text).strip("-")


class RegexReplaceConverter(ValueConverter):
    name = "regex_replace"
    label = "Regex find & replace"
    description = (
        "Replace text matching a regular expression (supports \\1 backreferences)."
    )
    category = "Text"
    options = (
        ConverterOption(
            name="pattern",
            label="Regex pattern",
            type="text",
            default="",
            placeholder=r"e.g. \s*\(.*?\)",
        ),
        ConverterOption(
            name="replacement",
            label="Replacement",
            type="text",
            default="",
            placeholder=r"Replacement (blank to remove)",
        ),
        ConverterOption(
            name="ignore_case",
            label="Case-insensitive",
            type="checkbox",
            default=False,
        ),
    )

    def validate_options(self, raw_options: dict | None) -> dict:
        opts = super().validate_options(raw_options)
        if not opts["pattern"]:
            raise ValueError("Regex pattern cannot be empty")
        flags = re.IGNORECASE if opts["ignore_case"] else 0
        try:
            re.compile(opts["pattern"], flags)
        except re.error as e:
            raise ValueError(f"Invalid regular expression: {e}")
        return opts

    def make_converter(self, options: dict):
        flags = re.IGNORECASE if options["ignore_case"] else 0
        compiled = re.compile(options["pattern"], flags)
        replacement = options["replacement"]

        def _convert(value):
            if isinstance(value, bytes):
                raise TypeError("Cannot run regex on binary data")
            return compiled.sub(replacement, str(value))

        return _convert


class _HTMLStripper(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.parts: list[str] = []

    def handle_data(self, data: str) -> None:
        self.parts.append(data)

    def get_text(self) -> str:
        return "".join(self.parts)


class StripHtmlConverter(ValueConverter):
    name = "strip_html"
    label = "Strip HTML tags & entities"
    description = "Remove HTML markup and decode HTML entities into plain text."
    category = "Text"

    def convert(self, value, options: dict):
        if isinstance(value, bytes):
            raise TypeError("Cannot strip HTML from binary data")
        stripper = _HTMLStripper()
        stripper.feed(str(value))
        stripper.close()
        return html.unescape(stripper.get_text()).strip()


class EmptyToNullConverter(ValueConverter):
    name = "empty_to_null"
    label = "Empty / whitespace → NULL"
    description = ""
    category = "Numbers & nulls"
    uses_python = False

    def sql_expression(self, column_sql: str, options: dict, alloc_param) -> str:
        return (
            f"CASE WHEN typeof({column_sql}) = 'text' AND trim({column_sql}) = '' "
            f"THEN NULL ELSE {column_sql} END"
        )


class ParseNumberConverter(ValueConverter):
    name = "parse_number"
    label = "Parse number / currency"
    description = (
        "Strip currency symbols, commas, and percent signs into an integer or float."
    )
    category = "Numbers & nulls"

    def convert(self, value, options: dict):
        if isinstance(value, (int, float)) and not isinstance(value, bool):
            return value
        if isinstance(value, (bool, bytes)):
            raise TypeError("Not a number")
        text = str(value).strip()
        if not text:
            return value
        # Support accounting negatives like ($123.45)
        negative = False
        if text.startswith("(") and text.endswith(")"):
            negative = True
            text = text[1:-1].strip()
        cleaned = re.sub(r"[\s,$£€¥%]+", "", text)
        if not cleaned:
            raise ValueError(f"Could not parse number from {value!r}")
        # Going through float first would round integers above 2**53.
        try:
            num = Decimal(cleaned)
        except InvalidOperation as ex:
            raise ValueError(f"Could not parse number from {value!r}") from ex
        if not num.is_finite():
            raise ValueError(f"Non-finite number {value!r}")
        if negative:
            num = num.copy_negate()
        if num == num.to_integral_value():
            # Raise here so the converter's on_error policy applies before
            # Python tries to return an out-of-range integer to SQLite.
            if not -(2**63) <= num < 2**63:
                raise ValueError(f"Integer outside SQLite range: {value!r}")
            return int(num)
        result = float(num)
        if not math.isfinite(result):
            raise ValueError(f"Non-finite number {value!r}")
        return result


class ParseBooleanConverter(ValueConverter):
    name = "parse_boolean"
    label = "Normalize boolean (0 / 1)"
    description = "Convert yes/no, true/false, y/n, on/off strings into 1 or 0."
    category = "Numbers & nulls"

    def convert(self, value, options: dict):
        if isinstance(value, bytes):
            raise TypeError("Cannot parse binary data as boolean")
        text = str(value).strip().lower()
        if not text:
            return value
        if text in _TRUE_STRINGS:
            return 1
        if text in _FALSE_STRINGS:
            return 0
        raise ValueError(f"Unrecognized boolean value: {value!r}")


class SplitToJsonArrayConverter(ValueConverter):
    name = "split_to_json_array"
    label = "Split text → JSON array"
    description = "Split delimited text into a JSON array."
    category = "JSON & web"
    options = (
        ConverterOption(
            name="delimiter",
            label="Delimiter",
            type="text",
            default=",",
            placeholder=",",
        ),
        ConverterOption(
            name="trim_items",
            label="Trim whitespace around each item",
            type="checkbox",
            default=True,
        ),
        ConverterOption(
            name="drop_empty",
            label="Drop empty items",
            type="checkbox",
            default=True,
        ),
    )

    def validate_options(self, raw_options: dict | None) -> dict:
        opts = super().validate_options(raw_options)
        if not opts["delimiter"]:
            raise ValueError("Delimiter cannot be empty")
        return opts

    def make_converter(self, options: dict):
        delim = options["delimiter"]
        trim_items = options["trim_items"]
        drop_empty = options["drop_empty"]

        def _convert(value):
            if isinstance(value, bytes):
                raise TypeError("Cannot split binary data")
            text = str(value)
            # If already a valid JSON array, keep it normalized
            stripped = text.strip()
            if stripped.startswith("[") and stripped.endswith("]"):
                try:
                    existing = json.loads(stripped)
                    if isinstance(existing, list):
                        return json.dumps(existing, ensure_ascii=False)
                except json.JSONDecodeError:
                    pass
            parts = text.split(delim)
            if trim_items:
                parts = [p.strip() for p in parts]
            if drop_empty:
                parts = [p for p in parts if p != ""]
            return json.dumps(parts, ensure_ascii=False)

        return _convert


class FormatJsonConverter(ValueConverter):
    name = "format_json"
    label = "Format / minify JSON"
    description = "Validate and format JSON text as compact or pretty-printed."
    category = "JSON & web"
    options = (
        ConverterOption(
            name="style",
            label="Style",
            type="select",
            default="pretty",
            choices=(
                ("pretty", "Pretty-printed (2 spaces)"),
                ("compact", "Compact (minified)"),
            ),
        ),
    )

    def make_converter(self, options: dict):
        pretty = options["style"] == "pretty"

        def _convert(value):
            if isinstance(value, bytes):
                raise TypeError("Cannot parse binary data as JSON")
            text = str(value).strip()
            if not text:
                return value
            parsed = json.loads(text)
            if pretty:
                return json.dumps(parsed, indent=2, ensure_ascii=False)
            return json.dumps(parsed, separators=(",", ":"), ensure_ascii=False)

        return _convert


class ExtractDomainConverter(ValueConverter):
    name = "extract_domain"
    label = "Extract domain from URL"
    description = ""
    category = "JSON & web"
    options = (
        ConverterOption(
            name="strip_www",
            label="Strip leading www.",
            type="checkbox",
            default=True,
        ),
    )

    def make_converter(self, options: dict):
        strip_www = options["strip_www"]

        def _convert(value):
            if isinstance(value, bytes):
                raise TypeError("Cannot parse binary data as URL")
            text = str(value).strip()
            if not text:
                return value
            candidate = text if "://" in text else f"https://{text}"
            parsed = urllib.parse.urlsplit(candidate)
            host = (parsed.hostname or "").lower()
            if not host:
                raise ValueError(f"Could not extract domain from {value!r}")
            if strip_www and host.startswith("www."):
                host = host[4:]
            return host

        return _convert


class CleanUrlConverter(ValueConverter):
    name = "clean_url"
    label = "Clean URL (https + strip tracking)"
    description = "Ensure https:// scheme and optionally remove utm_* / tracking query parameters."
    category = "JSON & web"
    options = (
        ConverterOption(
            name="strip_tracking",
            label="Remove tracking params (utm_*, fbclid, gclid, ref)",
            type="checkbox",
            default=True,
        ),
    )

    def make_converter(self, options: dict):
        strip_tracking = options["strip_tracking"]

        def _convert(value):
            if isinstance(value, bytes):
                raise TypeError("Cannot clean binary data as URL")
            text = str(value).strip()
            if not text:
                return value
            if text.startswith("http://"):
                text = "https://" + text[len("http://") :]
            elif "://" not in text:
                text = "https://" + text
            parsed = urllib.parse.urlsplit(text)
            if not parsed.netloc:
                raise ValueError(f"Invalid URL: {value!r}")
            query = parsed.query
            if strip_tracking and query:
                pairs = urllib.parse.parse_qsl(query, keep_blank_values=True)
                kept = [
                    (k, v)
                    for k, v in pairs
                    if not k.lower().startswith(_TRACKING_PARAM_PREFIXES)
                    and k.lower() not in _TRACKING_PARAM_NAMES
                ]
                query = urllib.parse.urlencode(kept)
            return urllib.parse.urlunsplit(
                (
                    parsed.scheme,
                    parsed.netloc.lower(),
                    parsed.path,
                    query,
                    parsed.fragment,
                )
            )

        return _convert


@hookimpl
def register_value_converters(datasette):
    return [
        NormalizeDateConverter,
        UnixTimestampConverter,
        TrimWhitespaceConverter,
        LowercaseConverter,
        UppercaseConverter,
        CollapseWhitespaceConverter,
        TitleCaseConverter,
        SlugifyConverter,
        RegexReplaceConverter,
        StripHtmlConverter,
        EmptyToNullConverter,
        ParseNumberConverter,
        ParseBooleanConverter,
        SplitToJsonArrayConverter,
        FormatJsonConverter,
        ExtractDomainConverter,
        CleanUrlConverter,
    ]
