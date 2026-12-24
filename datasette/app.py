from __future__ import annotations

import asyncio
from collections.abc import Iterable, Sequence
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from datasette.permissions import Resource
    from datasette.tokens import TokenRestrictions
import collections
import dataclasses
import datetime
import functools
import glob
import importlib.metadata
import inspect
import json
import logging
import os
import re
import secrets
import sys
import threading
import time
import types
import urllib.parse
import warnings
from concurrent import futures
from pathlib import Path

import httpx2
from itsdangerous import BadSignature, URLSafeSerializer
from jinja2 import (
    ChoiceLoader,
    Environment,
    FileSystemLoader,
    PrefixLoader,
    pass_context,
)
from jinja2.environment import Template
from jinja2.exceptions import TemplateNotFound
from markupsafe import Markup, escape

from . import stored_queries, write_sql
from .background_tasks import BackgroundTask, BackgroundTaskSupervisor
from .column_types import SQLiteType
from .context_debug import build_context_debug, context_as_json
from .cors import parse_cors_config
from .csrf import CrossOriginProtectionMiddleware
from .database import Database, QueryInterrupted, _schema_checks
from .database_names import (
    BUSY_TIMEOUT,
    DatabaseNames,
    absolute_path,
    count_rows,
    find_moved_database,
    save_row_counts,
)
from .events import Event
from .labels import LabelTemplateError, resolve_label
from .permissions import (
    PermissionCheck,
    PermissionDecision,
    _permission_request,
    _PermissionRequest,
)
from .plugins import DEFAULT_PLUGINS, get_plugins, pm
from .renderer import json_renderer
from .resources import DatabaseResource, TableResource
from .rows import connection_row_factory
from .telemetry import (
    TelemetryMiddleware,
    _in_datasette_client,
    clamp_http_method,
    register_datasette,
    request_span,
    tracer,
    unregister_datasette,
)
from .telemetry_registry import HTTP_ROUTE, STARTUP
from .tokens import TokenInvalid
from .tracer import AsgiTracer
from .url_builder import Urls
from .utils import (
    SPATIALITE_FUNCTIONS,
    PaginatedResources,
    PrefixedUrlString,
    StartupError,
    add_cors_headers,
    async_call_with_supported_arguments,
    await_me_maybe,
    baseconv,
    call_with_supported_arguments,
    decode_key_path,
    detect_json1,
    display_actor,
    escape_css_string,
    escape_sqlite,
    find_spatialite,
    key_value_display,
    module_from_path,
    move_plugins_and_allow,
    move_table_config,
    parse_metadata,
    redact_keys,
    resolve_env_secrets,
    resolve_routes,
    row_sql_params_pks,
    sha256_file_cached,
    tilde_decode,
    tilde_encode,
    to_css_class,
    urlsafe_components,
)
from .utils.asgi import (
    AsgiLifespan,
    AsgiRunOnFirstRequest,
    BadRequest,
    DatabaseNotFound,
    Forbidden,
    NotFound,
    Request,
    Response,
    RowNotFound,
    TableNotFound,
    asgi_send,
    asgi_send_file,
    asgi_send_redirect,
    asgi_static,
)
from .utils.internal_db import init_internal_db, populate_schema_tables
from .utils.sqlite import (
    sqlite3,
    using_pysqlite3,
)
from .version import __version__
from .views import Context
from .views.database import (
    DatabaseView,
    QueryView,
    database_download,
)
from .views.execute_write import ExecuteWriteAnalyzeView, ExecuteWriteView
from .views.index import IndexView
from .views.m2m_schema import M2MRelationshipsView
from .views.m2m_write import M2MWriteView
from .views.row import RowDeleteView, RowUpdateView, RowView
from .views.special import (
    AllowDebugView,
    AllowedResourcesView,
    ApiExplorerView,
    AuthTokenView,
    AutocompleteDebugView,
    CreateTokenView,
    DatabaseSchemaView,
    InstanceSchemaView,
    JsonDataView,
    JumpView,
    LogoutView,
    MessagesDebugView,
    PatternPortfolioView,
    PermissionCheckView,
    PermissionRulesView,
    PermissionsDebugView,
    TableSchemaView,
)
from .views.stored_queries import (
    GlobalQueryListView,
    QueryCreateAnalyzeView,
    QueryDefinitionView,
    QueryDeleteView,
    QueryEditView,
    QueryListView,
    QueryParametersView,
    QueryStoreView,
    QueryUpdateView,
)
from .views.table import (
    TableAutocompleteView,
    TableColumnValuesView,
    TableCountView,
    TableDropView,
    TableFragmentView,
    TableInsertView,
    TableSetColumnTypeView,
    TableSetLabelColumnView,
    TableUpsertView,
    table_view,
)
from .views.table_create_alter import (
    DatabaseForeignKeyTargetsView,
    TableAlterView,
    TableCreateView,
    TableForeignKeySuggestionsView,
)
from .views.table_extract import TableExtractView

app_root = Path(__file__).parent.parent

logger = logging.getLogger(__name__)


# _in_datasette_client is defined in telemetry.py to avoid a circular import


class _DatasetteClientContext:
    """Context manager to mark code as executing within a datasette.client request."""

    def __enter__(self):
        self.token = _in_datasette_client.set(True)
        return self

    def __exit__(self, exc_type, exc_val, exc_tb):
        _in_datasette_client.reset(self.token)
        return False


# https://github.com/simonw/datasette/issues/283#issuecomment-781591015
SQLITE_LIMIT_ATTACHED = 10

INTERNAL_DB_NAME = "__INTERNAL__"

Setting = collections.namedtuple("Setting", ("name", "default", "help"))
SETTINGS = (
    Setting("default_page_size", 100, "Default page size for the table view"),
    Setting(
        "max_returned_rows",
        1000,
        "Maximum rows that can be returned from a table or custom query",
    ),
    Setting(
        "max_insert_rows",
        100,
        "Maximum rows that can be inserted at a time using the bulk insert API",
    ),
    Setting(
        "max_post_body_bytes",
        10 * 1024 * 1024,
        "Maximum size in bytes for a POST body read into memory, e.g. JSON API requests - set 0 to disable this limit",
    ),
    Setting(
        "num_sql_threads",
        3,
        "Number of threads in the thread pool for executing SQLite queries",
    ),
    Setting("sql_time_limit_ms", 1000, "Time limit for a SQL query in milliseconds"),
    Setting(
        "default_facet_size", 30, "Number of values to return for requested facets"
    ),
    Setting("facet_time_limit_ms", 200, "Time limit for calculating a requested facet"),
    Setting(
        "relationship_time_limit_ms",
        500,
        "Time limit for fetching the related rows shown on a table or row "
        "page, shared by all of its relationships",
    ),
    Setting(
        "facet_suggest_time_limit_ms",
        50,
        "Time limit for calculating a suggested facet",
    ),
    Setting(
        "default_allow_facet",
        True,
        "Allow users to specify columns to facet using ?_facet= parameter",
    ),
    Setting(
        "default_allow_download",
        True,
        "Allow users to download the original SQLite database files",
    ),
    Setting(
        "allow_signed_tokens",
        True,
        "Allow users to create and use signed API tokens",
    ),
    Setting(
        "default_allow_sql",
        True,
        "Allow anyone to run arbitrary SQL queries",
    ),
    Setting(
        "max_signed_tokens_ttl",
        0,
        "Maximum allowed expiry time for signed API tokens",
    ),
    Setting("suggest_facets", True, "Calculate and display suggested facets"),
    Setting(
        "default_cache_ttl",
        5,
        "Default HTTP cache TTL (used in Cache-Control: max-age= header)",
    ),
    Setting("cache_size_kb", 0, "SQLite cache size in KB (0 == use SQLite default)"),
    Setting(
        "default_allow_stream",
        True,
        "Allow ?_stream=1 to export all rows (ignoring max_returned_rows)",
    ),
    Setting(
        "max_stream_mb",
        100,
        "Maximum size allowed for a streamed export in MB - set 0 to disable this limit",
    ),
    Setting(
        "truncate_cells_html",
        2048,
        "Truncate cells longer than this in HTML table view - set 0 to disable",
    ),
    Setting(
        "force_https_urls",
        False,
        "Force URLs in API output to always use https:// protocol",
    ),
    Setting(
        "template_debug",
        False,
        "Allow display of template debug information with ?_context=1",
    ),
    Setting(
        "trace_debug",
        False,
        "Allow display of SQL trace debug information with ?_trace=1",
    ),
    Setting("base_url", "/", "Datasette URLs should use this base path"),
)
DEFAULT_SETTINGS = {option.name: option.default for option in SETTINGS}
# Previous names of settings that have been renamed, mapped to their new
# names. The old names are not documented but still work everywhere a
# setting can be set or read.
SETTING_ALIASES = {
    "allow_facet": "default_allow_facet",
    "allow_download": "default_allow_download",
    "allow_csv_stream": "default_allow_stream",
    "max_csv_mb": "max_stream_mb",
}


# Arguments that output renderer render functions should no longer accept,
# mapped to what to use instead
DEPRECATED_RENDER_ARGUMENTS = {
    "data": "Declare the extras it needs and use the page argument instead",
    "args": "Use request.args instead",
}


def _warn_deprecated_render_argument(render, extension, argument, replacement):
    message = (
        f"Output renderer '{extension}' accepts the {argument} argument, which is "
        f"deprecated and will be removed before Datasette 1.0. {replacement}: "
        "https://docs.datasette.io/en/latest/plugin_hooks.html"
        "#register-output-renderer-datasette"
    )
    code = getattr(render, "__code__", None)
    if code is None:
        warnings.warn(message, DeprecationWarning, stacklevel=2)
    else:
        # Report the warning against the render function itself, so the
        # plugin author can see which code needs to change
        warnings.warn_explicit(
            message,
            DeprecationWarning,
            filename=code.co_filename,
            lineno=code.co_firstlineno,
            # module must be a string or some warnings are silently dropped
            module=getattr(render, "__module__", None) or "datasette",
        )


def resolve_setting_aliases(settings, source):
    """
    Return a copy of the settings dictionary with any old setting names
    replaced by their new names. source says where the settings came from,
    for the error raised if a setting is given under both of its names.
    """
    for old_name, name in SETTING_ALIASES.items():
        if old_name in settings and name in settings:
            raise StartupError(
                f"Setting '{name}' and its previous name '{old_name}' "
                f"are both set in {source}"
            )
    return {SETTING_ALIASES.get(key, key): value for key, value in settings.items()}


FAVICON_PATH = app_root / "datasette" / "static" / "favicon.png"

DEFAULT_NOT_SET = object()


ResourcesSQL = collections.namedtuple("ResourcesSQL", ("sql", "params"))


def _permission_cache_key(actor, action, parent, child):
    # Key on the full serialized actor so actors differing in any field
    # (e.g. token restrictions) never share cache entries
    actor_key = (
        json.dumps(actor, sort_keys=True, default=repr) if actor is not None else None
    )
    return (actor_key, action.name, parent, action.normalize_child(child))


async def favicon(request, send):
    await asgi_send_file(
        send,
        str(FAVICON_PATH),
        content_type="image/png",
        headers={"Cache-Control": "max-age=3600, public"},
    )


ResolvedTable = collections.namedtuple("ResolvedTable", ("db", "table", "is_view"))


class ResolvedRow(
    collections.namedtuple(
        "ResolvedRow", ("db", "table", "sql", "params", "pks", "pk_values", "row")
    )
):
    __slots__ = ()

    @property
    def row_pk_values(self):
        """
        The primary key values read from the row, in their SQLite types,
        unlike pk_values which are decoded from the URL: [1] not ["1"].
        """
        return [self.row[pk] for pk in self.pks]


def _to_string(value):
    if isinstance(value, str):
        return value
    else:
        return json.dumps(value, default=str)


@pass_context
def _legacy_template_csrftoken(context):
    request = context.get("request")
    if request and "csrftoken" in request.scope:
        return request.scope["csrftoken"]()
    return ""


def _resolve_static_asset_path(root_path, path):
    root = Path(root_path).resolve()
    full_path = (root / path).resolve()
    try:
        full_path.relative_to(root)
    except ValueError:
        raise ValueError("Static asset path cannot escape static root") from None
    return full_path


# Documentation for the variables Datasette.render_template() adds to the
# context for every page. This is part of the documented template contract:
# keys added in render_template() must be documented here - the contract
# tests in tests/test_template_context.py enforce this, and the docs in
# docs/template_context.rst are generated from it.
TEMPLATE_BASE_CONTEXT = {
    "request": "The current :ref:`Request object <internals_request>`, or None. Common properties include ``request.path``, ``request.args``, ``request.actor``, ``request.url_vars`` and ``request.host``.",
    "crumb_items": 'Async function returning breadcrumb navigation items for the current page. Call it with ``request=request`` plus optional ``database=`` and ``table=`` arguments; it returns a list of ``{"href": url, "label": label}`` dictionaries.',
    "urls": "Object with methods for constructing URLs within Datasette. Common methods include ``urls.instance()``, ``urls.database(database)``, ``urls.table(database, table)``, ``urls.query(database, query)``, ``urls.row(database, table, row_path)``, ``urls.static(path)`` and ``urls.modify(request, ...)`` for links that change the current query string - see :ref:`internals_datasette_urls`.",
    "actor": "The currently authenticated actor dictionary, or None. Actors usually include an ``id`` key and may include any other keys supplied by authentication plugins.",
    "menu_links": "Async function returning links for the Datasette application menu, including links added by plugins. Each item is a link dictionary with ``href`` and ``label`` keys. See :ref:`plugin_hook_menu_links`; for page action menus that can also include JavaScript-backed buttons, see :ref:`plugin_actions`.",
    "display_actor": "Function that accepts an actor dictionary and returns the display string used in the navigation menu.",
    "show_logout": "True if the logout link should be shown in the navigation menu",
    "zip": "Python's ``zip()`` builtin, made available to template logic",
    "body_scripts": 'List of JavaScript snippets contributed by plugins using :ref:`plugin_hook_extra_body_script`. Each item is a dictionary with ``script`` containing JavaScript source and ``module`` indicating whether Datasette will wrap it in ``<script type="module">``; otherwise Datasette wraps it in a regular ``<script>`` block.',
    "show_messages": "Function returning any messages set for the current user, clearing them in the process. Returns a list of ``(message, type)`` pairs, where ``type`` is one of Datasette's ``INFO``, ``WARNING`` or ``ERROR`` constants.",
    "extra_css_urls": "List of extra CSS stylesheets to include on the page. Each item is a dictionary with ``url`` and optional ``sri`` keys, from plugins and configuration.",
    "extra_js_urls": "List of extra JavaScript URLs to include on the page. Each item is a dictionary with ``url`` plus optional ``sri`` and ``module`` keys, from plugins and configuration.",
    "base_url": "The configured :ref:`setting_base_url` setting",
    "datasette_version": "The version of Datasette that is running",
}


class Datasette:
    # Message constants:
    INFO = 1
    WARNING = 2
    ERROR = 3

    def __init__(
        self,
        files=None,
        *,
        immutables=None,
        cache_headers=True,
        cors=False,
        inspect_data=None,
        config=None,
        metadata=None,
        sqlite_extensions=None,
        template_dir=None,
        plugins_dir=None,
        static_mounts=None,
        memory=False,
        settings=None,
        secret=None,
        version_note=None,
        config_dir=None,
        pdb=False,
        crossdb=False,
        nolock=False,
        internal=None,
        default_deny=False,
    ):
        self._startup_invoked = False
        self._shutdown_invoked = False
        self._closed = False
        assert config_dir is None or isinstance(
            config_dir, Path
        ), "config_dir= should be a pathlib.Path"
        self.config_dir = config_dir
        self.pdb = pdb
        self._secret = secret or secrets.token_hex(32)
        if files is not None and isinstance(files, str):
            raise ValueError("files= must be a list of paths, not a string")
        self.files = tuple(files or []) + tuple(immutables or [])
        if config_dir:
            db_files = []
            for ext in ("db", "sqlite", "sqlite3"):
                db_files.extend(config_dir.glob(f"*.{ext}"))
            self.files += tuple(str(f) for f in db_files)
        if (
            config_dir
            and (config_dir / "inspect-data.json").exists()
            and not inspect_data
        ):
            inspect_data = json.loads((config_dir / "inspect-data.json").read_text())
            if not immutables:
                immutable_filenames = [i["file"] for i in inspect_data.values()]
                immutables = [
                    f for f in self.files if Path(f).name in immutable_filenames
                ]
        self.inspect_data = inspect_data
        self.immutables = set(immutables or [])
        self.databases = collections.OrderedDict()
        self.actions = {}  # .invoke_startup() will populate this
        self._column_types = {}  # .invoke_startup() will populate this
        # {(database, table): label_column} saved with set_label_column(),
        # read from the internal database the first time it is needed
        self._saved_label_columns = None
        self._setup_db_done = False
        self._suppress_background_tasks = False
        try:
            self._refresh_schemas_lock = asyncio.Lock()
            self._startup_lock = asyncio.Lock()
        except RuntimeError as rex:
            # Workaround for intermittent test failure, see:
            # https://github.com/simonw/datasette/issues/1802
            if "There is no current event loop in thread" in str(rex):
                loop = asyncio.new_event_loop()
                asyncio.set_event_loop(loop)
                self._refresh_schemas_lock = asyncio.Lock()
                self._startup_lock = asyncio.Lock()
            else:
                raise
        self._background_tasks = BackgroundTaskSupervisor(self)
        self.crossdb = crossdb
        self.nolock = nolock
        self.cache_headers = cache_headers
        self.cors = cors
        config_files = []
        metadata_files = []
        if config_dir:
            metadata_files = [
                config_dir / filename
                for filename in ("metadata.json", "metadata.yaml", "metadata.yml")
                if (config_dir / filename).exists()
            ]
            config_files = [
                config_dir / filename
                for filename in ("datasette.json", "datasette.yaml", "datasette.yml")
                if (config_dir / filename).exists()
            ]
        if config_dir and metadata_files and not metadata:
            with metadata_files[0].open() as fp:
                metadata = parse_metadata(fp.read())

        if config_dir and config_files and not config:
            with config_files[0].open() as fp:
                config = parse_metadata(fp.read())

        # Move any "plugins" and "allow" settings from metadata to config - updates them in place
        metadata = metadata or {}
        config = config or {}
        metadata, config = move_plugins_and_allow(metadata, config)
        # Now migrate any known table configuration settings over as well
        metadata, config = move_table_config(metadata, config)

        self._metadata_local = metadata or {}
        self.sqlite_extensions = []
        for extension in sqlite_extensions or []:
            # Resolve spatialite, if requested
            if extension == "spatialite":
                # Could raise SpatialiteNotFound
                self.sqlite_extensions.append(find_spatialite())
            else:
                self.sqlite_extensions.append(extension)
        if config_dir and (config_dir / "templates").is_dir() and not template_dir:
            template_dir = str((config_dir / "templates").resolve())
        self.template_dir = template_dir
        if config_dir and (config_dir / "plugins").is_dir() and not plugins_dir:
            plugins_dir = str((config_dir / "plugins").resolve())
        self.plugins_dir = plugins_dir
        if config_dir and (config_dir / "static").is_dir() and not static_mounts:
            static_mounts = [("static", str((config_dir / "static").resolve()))]
        self.static_mounts = static_mounts or []
        if config_dir and (config_dir / "datasette.json").exists() and not config:
            config = json.loads((config_dir / "datasette.json").read_text())

        config = config or {}
        config_settings = resolve_setting_aliases(
            config.get("settings") or {}, "config file"
        )

        # Validate settings from config file
        for key, value in config_settings.items():
            if key not in DEFAULT_SETTINGS:
                raise StartupError(f"Invalid setting '{key}' in config file")
            # Validate type matches expected type from DEFAULT_SETTINGS
            if value is not None:  # Allow None/null values
                expected_type = type(DEFAULT_SETTINGS[key])
                actual_type = type(value)
                if actual_type != expected_type:
                    raise StartupError(
                        f"Setting '{key}' in config file has incorrect type. "
                        f"Expected {expected_type.__name__}, got {actual_type.__name__}. "
                        f"Value: {value!r}. "
                        f"Hint: In YAML/JSON config files, remove quotes from boolean and integer values."
                    )

        # Validate settings from constructor parameter
        if settings:
            settings = resolve_setting_aliases(settings, "settings parameter")
            for key, value in settings.items():
                if key not in DEFAULT_SETTINGS:
                    raise StartupError(f"Invalid setting '{key}' in settings parameter")
                if value is not None:
                    expected_type = type(DEFAULT_SETTINGS[key])
                    actual_type = type(value)
                    if actual_type != expected_type:
                        raise StartupError(
                            f"Setting '{key}' in settings parameter has incorrect type. "
                            f"Expected {expected_type.__name__}, got {actual_type.__name__}. "
                            f"Value: {value!r}"
                        )

        self.config = config
        self.internal_db_created = False
        # Notices about files that may have been moved, see database_names.py
        self.database_name_notices = []
        self._database_names = None
        if internal is None:
            self._internal_database = Database(self, is_temp_disk=True)
        else:
            try:
                self._database_names = DatabaseNames(internal)
            except sqlite3.Error as ex:
                raise StartupError(
                    f"Could not open internal database {internal}: {ex}"
                ) from ex
            self._internal_database = Database(self, path=internal, mode="rwc")
            self._internal_database._busy_timeout = BUSY_TIMEOUT
        self._internal_database.name = INTERNAL_DB_NAME
        # Names in configuration, which files with those names always use
        self._configured_database_names = {
            *(self.config.get("databases") or {}),
            *(self._metadata_local.get("databases") or {}),
            *(self.inspect_data or {}),
        }
        if memory or crossdb or not self.files:
            self.add_database(
                Database(self, is_mutable=False, is_memory=True), name="_memory"
            )
        for file in self.files:
            self.add_database(
                Database(self, file, is_mutable=file not in self.immutables)
            )
        # A list of origins in the config file takes precedence over cors=True,
        # so that a deployment that always passes --cors cannot widen it
        self._cors_config = parse_cors_config(config.get("cors"))
        if self._cors_config is not None:
            self.cors = self._cors_config.allow_all
            if self._cors_config.allow_all:
                self._cors_config = None
        # CLI settings should overwrite datasette.json settings
        self._settings = {
            **DEFAULT_SETTINGS,
            **config_settings,
            **(settings or {}),
        }
        self.renderers = {}  # File extension -> (renderer, can_render) functions
        # File extension -> label, description, is_binary and is_webpage
        self._renderer_options = {}
        self._renderer_extras = {}  # File extension -> extras the renderer declared
        self._renderer_can_stream = {}  # File extension -> accepts row_stream
        self.version_note = version_note
        if self.setting("num_sql_threads") == 0:
            self.executor = None
        else:
            self.executor = futures.ThreadPoolExecutor(
                max_workers=self.setting("num_sql_threads")
            )
        self.max_returned_rows = self.setting("max_returned_rows")
        self.sql_time_limit_ms = self.setting("sql_time_limit_ms")
        self.page_size = self.setting("default_page_size")
        # Execute plugins in constructor, to ensure they are available
        # when the rest of `datasette inspect` executes
        if self.plugins_dir:
            for filepath in glob.glob(os.path.join(self.plugins_dir, "*.py")):
                if not os.path.isfile(filepath):
                    continue
                mod = module_from_path(filepath, name=os.path.basename(filepath))
                try:
                    pm.register(mod)
                except ValueError:
                    # Plugin already registered
                    pass

        # Configure Jinja
        default_templates = str(app_root / "datasette" / "templates")
        template_paths = []
        if self.template_dir:
            template_paths.append(self.template_dir)
        plugin_template_paths = [
            plugin["templates_path"]
            for plugin in get_plugins()
            if plugin["templates_path"]
        ]
        template_paths.extend(plugin_template_paths)
        template_paths.append(default_templates)
        template_loader = ChoiceLoader(
            [
                FileSystemLoader(template_paths),
                # Support {% extends "default:table.html" %}:
                PrefixLoader(
                    {"default": FileSystemLoader(default_templates)}, delimiter=":"
                ),
            ]
        )
        environment = Environment(
            loader=template_loader,
            autoescape=True,
            enable_async=True,
            # undefined=StrictUndefined,
        )
        environment.filters["escape_css_string"] = escape_css_string
        environment.filters["quote_plus"] = urllib.parse.quote_plus
        environment.globals["csrftoken"] = _legacy_template_csrftoken
        environment.globals["static"] = self.static
        self._jinja_env = environment
        environment.filters["escape_sqlite"] = escape_sqlite
        environment.filters["to_css_class"] = to_css_class
        environment.filters["key_value_display"] = key_value_display
        self._register_renderers()
        # The flat log and request groups share the same mutable check objects.
        self._permission_checks = collections.deque(maxlen=200)
        self._permission_requests = collections.deque(maxlen=50)
        self._permission_checks_outside_requests = collections.deque(maxlen=200)
        self._root_token = secrets.token_hex(32)
        self.root_enabled = False
        self.default_deny = default_deny
        self.client = DatasetteClient(self)
        # Last, so metric callbacks never see a partially initialized instance
        register_datasette(self)

    async def apply_metadata_json(self):
        # Apply any metadata entries from metadata.json to the internal tables
        # step 1: top-level metadata
        for key in self._metadata_local or {}:
            if key == "databases":
                continue
            value = self._metadata_local[key]
            await self.set_instance_metadata(key, _to_string(value))

        # step 2: database-level metadata
        for dbname, db in self._metadata_local.get("databases", {}).items():
            for key, value in db.items():
                if key in ("tables", "queries"):
                    continue
                await self.set_database_metadata(dbname, key, _to_string(value))

            # step 3: table-level metadata
            for tablename, table in db.get("tables", {}).items():
                for key, value in table.items():
                    if key == "columns":
                        continue
                    await self.set_resource_metadata(
                        dbname, tablename, key, _to_string(value)
                    )

                # step 4: column-level metadata (only descriptions in metadata.json)
                for columnname, column_description in table.get("columns", {}).items():
                    await self.set_column_metadata(
                        dbname, tablename, columnname, "description", column_description
                    )

            # TODO(alex) is metadata.json was loaded in, and --internal is not memory, then log
            # a warning to user that they should delete their metadata.json file

    async def _save_queries_from_config(self):
        await stored_queries.save_queries_from_config(self)

    def get_jinja_environment(self, request: Request = None) -> Environment:
        environment = self._jinja_env
        if request:
            for hook_environment in pm.hook.jinja2_environment_from_request(
                datasette=self, request=request, env=environment
            ):
                environment = hook_environment
        return environment

    def get_action(self, name_or_abbr: str):
        """
        Returns an Action object for the given name or abbreviation. Returns None if not found.
        """
        if name_or_abbr in self.actions:
            return self.actions[name_or_abbr]
        # Try abbreviation
        for action in self.actions.values():
            if action.abbr == name_or_abbr:
                return action
        return None

    async def refresh_schemas(self, *, force=False):
        # Throttle schema refreshes to at most once per second
        if (
            not force
            and time.monotonic() - getattr(self, "_last_schema_refresh", 0) < 1.0
        ):
            return
        self._last_schema_refresh = time.monotonic()
        # A refresh that is already running may have read the schema before
        # the change that a forced refresh is for, so that one waits its
        # turn instead of leaving it to the refresh in progress
        if self._refresh_schemas_lock.locked() and not force:
            return
        async with self._refresh_schemas_lock:
            await self._refresh_schemas()

    async def _refresh_schemas(self):
        internal_db = self.get_internal_database()
        first_refresh = not self.internal_db_created
        shared = self._database_names is not None
        if first_refresh:
            if not shared:
                # DatabaseNames has already created them for a shared database
                await init_internal_db(internal_db)
            await self.apply_metadata_json()
            self.internal_db_created = True
        if shared:
            # Another process may have changed these
            self._saved_label_columns = None
        current_schema_versions = {
            row["database_name"]: row["schema_version"]
            for row in await internal_db.execute(
                "select database_name, schema_version from catalog_databases"
            )
        }
        if not shared:
            await self._delete_stale_catalog(set(current_schema_versions))
        for db in self.databases.values():
            schema_version = (await db.execute("PRAGMA schema_version")).first()[0]
            # Compare schema versions to see if we should skip it. Always
            # repopulate on the first refresh, since a persistent internal
            # database may hold catalog rows calculated using older config.
            if first_refresh or schema_version != current_schema_versions.get(db.name):
                await populate_schema_tables(
                    internal_db,
                    db,
                    schema_version,
                    schema=(
                        self._database_names.catalog_schema(db) if shared else "main"
                    ),
                )
            if db._check_if_moved:
                db._check_if_moved = False
                await self._save_row_counts(db)
                await self._find_moved_database(db)

    async def _save_row_counts(self, db):
        # Used to recognize this file if it is moved
        counts = await db.execute_fn(count_rows)
        await self.get_internal_database().execute_write_fn(
            lambda conn: save_row_counts(conn, db.name, counts)
        )

    async def _find_moved_database(self, db):
        path = absolute_path(db.path)
        existing = [n for n in self.database_name_notices if n.name == db.name]
        notice = await self.get_internal_database().execute_fn(
            lambda conn: find_moved_database(conn, db.name, path)
        )
        if notice is not None:
            for replaced in existing:
                self.database_name_notices.remove(replaced)
            self.database_name_notices.append(notice)

    async def _delete_stale_catalog(self, catalog_database_names):
        # Delete entries for databases that are no longer attached. A shared
        # internal database keeps them: another process may be using them.
        internal_db = self.get_internal_database()
        catalog_table_names = (
            "catalog_columns",
            "catalog_foreign_keys",
            "catalog_indexes",
            "catalog_views",
            "catalog_tables",
            "catalog_databases",
        )
        for table in catalog_table_names[:-1]:
            catalog_database_names.update(
                row["database_name"]
                for row in await internal_db.execute(
                    f"select distinct database_name from {table}"
                )
                if row["database_name"] is not None
            )
        stale_databases = catalog_database_names - set(self.databases.keys())
        if stale_databases:

            def delete_stale_database_catalog(conn):
                for stale_db_name in stale_databases:
                    for table in catalog_table_names:
                        conn.execute(
                            f"DELETE FROM {table} WHERE database_name = ?",
                            [stale_db_name],
                        )

            await internal_db.execute_write_fn(delete_stale_database_catalog)

    @property
    def urls(self):
        return Urls(self)

    @property
    def pm(self):
        """
        Return the global plugin manager instance.

        This provides access to the pluggy PluginManager that manages all
        Datasette plugins and hooks. Use datasette.pm.hook.hook_name() to
        call plugin hooks.
        """
        return pm

    async def invoke_startup(self):
        # This must be called for Datasette to be in a usable state
        if self._startup_invoked:
            return
        # Group spans created during startup under a single parent span
        with tracer.start_as_current_span(STARTUP):
            # Register event classes
            event_classes = []
            for hook in pm.hook.register_events(datasette=self):
                extra_classes = await await_me_maybe(hook)
                if extra_classes:
                    event_classes.extend(extra_classes)
            self.event_classes = tuple(event_classes)

            # Register actions, but watch out for duplicate name/abbr
            action_names = {}
            action_abbrs = {}
            for hook in pm.hook.register_actions(datasette=self):
                if hook:
                    for action in hook:
                        if (
                            action.name in action_names
                            and action != action_names[action.name]
                        ):
                            raise StartupError(f"Duplicate action name: {action.name}")
                        if (
                            action.abbr
                            and action.abbr in action_abbrs
                            and action != action_abbrs[action.abbr]
                        ):
                            raise StartupError(f"Duplicate action abbr: {action.abbr}")
                        action_names[action.name] = action
                        if action.abbr:
                            action_abbrs[action.abbr] = action
                        self.actions[action.name] = action

            # Register column types (classes, not instances)
            self._column_types = {}
            for hook in pm.hook.register_column_types(datasette=self):
                if hook:
                    for ct_cls in hook:
                        if ct_cls.name in self._column_types:
                            raise StartupError(
                                f"Duplicate column type name: {ct_cls.name}"
                            )
                        self._column_types[ct_cls.name] = ct_cls

            for hook in pm.hook.prepare_jinja2_environment(
                env=self._jinja_env, datasette=self
            ):
                await await_me_maybe(hook)
            # Ensure internal tables and metadata are populated before startup hooks
            await self._refresh_schemas()
            await self._save_queries_from_config()
            # Load column_types from config into internal DB
            await self._apply_column_types_config()
            for hook in pm.hook.startup(datasette=self):
                await await_me_maybe(hook)
            self._startup_invoked = True

    def sign(self, value, namespace="default"):
        return URLSafeSerializer(self._secret, namespace).dumps(value)

    def unsign(self, signed, namespace="default"):
        return URLSafeSerializer(self._secret, namespace).loads(signed)

    def in_client(self) -> bool:
        """Check if the current code is executing within a datasette.client request.

        Returns:
            bool: True if currently executing within a datasette.client request, False otherwise.
        """
        return _in_datasette_client.get()

    def _token_handlers(self):
        """Collect all registered token handlers from plugins."""
        from datasette.tokens import TokenHandler

        handlers = []
        for result in pm.hook.register_token_handler(datasette=self):
            if isinstance(result, TokenHandler):
                handlers.append(result)
            elif isinstance(result, list):
                handlers.extend(h for h in result if isinstance(h, TokenHandler))
        return handlers

    async def create_token(
        self,
        actor_id: str,
        *,
        expires_after: int | None = None,
        restrictions: TokenRestrictions | None = None,
        handler: str | None = None,
    ) -> str:
        """
        Create an API token for the given actor.

        Uses the first registered token handler by default, or a specific
        handler if ``handler`` is provided (matched by handler name).

        Pass a :class:`TokenRestrictions` to limit which actions the token
        can perform.
        """
        handlers = self._token_handlers()
        if not handlers:
            raise RuntimeError("No token handlers are registered")

        if handler is not None:
            matched = [h for h in handlers if h.name == handler]
            if not matched:
                available = [h.name for h in handlers]
                raise ValueError(
                    f"Token handler {handler!r} not found. "
                    f"Available handlers: {available}"
                )
            chosen = matched[0]
        else:
            chosen = handlers[0]

        return await chosen.create_token(
            self,
            actor_id,
            expires_after=expires_after,
            restrictions=restrictions,
        )

    async def verify_token(self, token: str) -> dict | None:
        """
        Verify an API token by trying all registered token handlers.

        Returns an actor dict from the first handler that recognizes the
        token, or None if no handler accepts it. A handler may raise
        TokenInvalid for a token it recognizes but rejects (bad signature,
        expired) - Datasette turns that into a 401 response.
        """
        for token_handler in self._token_handlers():
            result = await token_handler.verify_token(self, token)
            if result is not None:
                return result
        return None

    def get_database(self, name=None, *, route=None):
        if route is not None:
            matches = [db for db in self.databases.values() if db.route == route]
            if not matches:
                raise KeyError
            return matches[0]
        if name is None:
            name = next(iter(self.databases.keys()))
        return self.databases[name]

    def _name_database(self, db, name):
        """Choose the name for a database that is being attached"""
        suggestion = name or db.suggest_name()
        names = self._database_names
        if (
            names is not None
            and db.path
            and not db.is_memory
            and not db.is_temp_disk
            and not names.is_internal(db.path)
        ):
            if name is None and self._uses_configured_name(suggestion):
                name = suggestion
            if name not in self.databases:
                name, status, notice = names.claim(
                    db.path, suggestion, self.databases, name
                )
                if notice is not None:
                    self.database_name_notices.append(notice)
                db._owns_name = status != "borrowed"
                db._check_if_moved = status == "new"
                return name
        name = suggestion
        i = 2
        while name in self.databases:
            name = f"{suggestion}_{i}"
            i += 1
        return name

    def _uses_configured_name(self, name):
        # Configuration can restrict access to a database, so it has to apply
        # to a file with that name even if another file owns the name. Files
        # being served together keep the names that they own.
        if name not in self._configured_database_names or name in self.databases:
            return False
        owner = self._database_names.owners().get(name)
        return owner not in {absolute_path(file) for file in self.files}

    def add_database(self, db, name=None, *, route=None):
        new_databases = self.databases.copy()
        name = self._name_database(db, name)
        db.name = name
        db.route = route or name
        new_databases[name] = db
        # don't mutate! that causes race conditions with live import
        self.databases = new_databases
        return db

    def add_memory_database(self, memory_name, name=None, *, route=None):
        return self.add_database(
            Database(self, memory_name=memory_name), name=name, route=route
        )

    def remove_database(self, name):
        self.get_database(name).close()
        new_databases = self.databases.copy()
        new_databases.pop(name)
        self.databases = new_databases

    def close(self):
        """Release all resources held by this Datasette instance.

        Closes every attached Database (including the internal database),
        shuts down the executor, and unlinks the temporary file used for
        the internal database if one was created. Idempotent and one-way.
        """
        if self._closed:
            return
        self._closed = True
        # Stop reporting metrics before closing databases
        unregister_datasette(self)
        first_exception = None
        dbs = list(self.databases.values()) + [self._internal_database]
        for db in dbs:
            try:
                db.close()
            except Exception as e:  # noqa: BLE001
                # Collect the first failure and re-raise after every close() has run
                if first_exception is None:
                    first_exception = e
        if self.executor is not None:
            try:
                self.executor.shutdown(wait=True, cancel_futures=True)
            except Exception as e:  # noqa: BLE001
                if first_exception is None:
                    first_exception = e
        if self._database_names is not None:
            self._database_names.close()
        if first_exception is not None:
            raise first_exception

    def setting(self, key):
        return self._settings.get(SETTING_ALIASES.get(key, key), None)

    def add_cors_headers(self, request, headers):
        """
        Add CORS headers to the ``headers`` dictionary, modifying it in place,
        if Datasette is configured to send them in response to ``request``.

        With ``--cors`` these are the headers that ``add_cors_headers()`` adds.
        With a list of origins in the ``cors:`` block of the configuration,
        they are only added if the request's ``Origin`` header matches one of
        them, and ``Access-Control-Allow-Origin`` is set to that origin.
        """
        if self.cors:
            add_cors_headers(headers)
            return
        if self._cors_config is None:
            return
        origin = request.headers.get("origin")
        if self._cors_config.origin_allowed(origin):
            add_cors_headers(headers)
            headers["Access-Control-Allow-Origin"] = origin

    def settings_dict(self):
        # Returns a fully resolved settings dictionary, useful for templates
        settings = {option.name: self.setting(option.name) for option in SETTINGS}
        # Custom templates may still use the previous name of a setting
        for old_name, name in SETTING_ALIASES.items():
            settings[old_name] = settings[name]
        return settings

    def _metadata_recursive_update(self, orig, updated):
        if not isinstance(orig, dict) or not isinstance(updated, dict):
            return orig

        for key, upd_value in updated.items():
            if isinstance(upd_value, dict) and isinstance(orig.get(key), dict):
                orig[key] = self._metadata_recursive_update(orig[key], upd_value)
            else:
                orig[key] = upd_value
        return orig

    async def get_instance_metadata(self):
        rows = await self.get_internal_database().execute("""
              SELECT
                key,
                value
              FROM metadata_instance
            """)
        return dict(rows)

    async def get_database_metadata(self, database_name: str):
        rows = await self.get_internal_database().execute(
            """
              SELECT
                key,
                value
              FROM metadata_databases
              WHERE database_name = ?
            """,
            [database_name],
        )
        return dict(rows)

    async def get_resource_metadata(self, database_name: str, resource_name: str):
        rows = await self.get_internal_database().execute(
            """
              SELECT
                key,
                value
              FROM metadata_resources
              WHERE database_name = ?
                AND resource_name = ?
            """,
            [database_name, resource_name],
        )
        return dict(rows)

    async def get_column_metadata(
        self, database_name: str, resource_name: str, column_name: str
    ):
        rows = await self.get_internal_database().execute(
            """
              SELECT
                key,
                value
              FROM metadata_columns
              WHERE database_name = ?
                AND resource_name = ?
                AND column_name = ?
            """,
            [database_name, resource_name, column_name],
        )
        return dict(rows)

    async def set_instance_metadata(self, key: str, value: str):
        # TODO upsert only supported on SQLite 3.24.0 (2018-06-04)
        await self.get_internal_database().execute_write(
            """
              INSERT INTO metadata_instance(key, value)
                VALUES(?, ?)
                ON CONFLICT(key) DO UPDATE SET value = excluded.value;
            """,
            [key, value],
        )

    async def set_database_metadata(self, database_name: str, key: str, value: str):
        # TODO upsert only supported on SQLite 3.24.0 (2018-06-04)
        await self.get_internal_database().execute_write(
            """
              INSERT INTO metadata_databases(database_name, key, value)
                VALUES(?, ?, ?)
                ON CONFLICT(database_name, key) DO UPDATE SET value = excluded.value;
            """,
            [database_name, key, value],
        )

    async def set_resource_metadata(
        self, database_name: str, resource_name: str, key: str, value: str
    ):
        # TODO upsert only supported on SQLite 3.24.0 (2018-06-04)
        await self.get_internal_database().execute_write(
            """
              INSERT INTO metadata_resources(database_name, resource_name, key, value)
                VALUES(?, ?, ?, ?)
                ON CONFLICT(database_name, resource_name, key) DO UPDATE SET value = excluded.value;
            """,
            [database_name, resource_name, key, value],
        )

    async def set_column_metadata(
        self,
        database_name: str,
        resource_name: str,
        column_name: str,
        key: str,
        value: str,
    ):
        # TODO upsert only supported on SQLite 3.24.0 (2018-06-04)
        await self.get_internal_database().execute_write(
            """
              INSERT INTO metadata_columns(database_name, resource_name, column_name, key, value)
                VALUES(?, ?, ?, ?, ?)
                ON CONFLICT(database_name, resource_name, column_name, key) DO UPDATE SET value = excluded.value;
            """,
            [database_name, resource_name, column_name, key, value],
        )

    async def delete_instance_metadata(self, key: str | None = None):
        await self.get_internal_database().execute_write(
            "DELETE FROM metadata_instance WHERE (? IS NULL OR key = ?)",
            [key, key],
        )

    async def delete_database_metadata(
        self, database_name: str, key: str | None = None
    ):
        await self.get_internal_database().execute_write(
            """
              DELETE FROM metadata_databases
              WHERE database_name = ? AND (? IS NULL OR key = ?)
            """,
            [database_name, key, key],
        )

    async def delete_resource_metadata(
        self, database_name: str, resource_name: str, key: str | None = None
    ):
        await self.get_internal_database().execute_write(
            """
              DELETE FROM metadata_resources
              WHERE database_name = ? AND resource_name = ? AND (? IS NULL OR key = ?)
            """,
            [database_name, resource_name, key, key],
        )

    async def delete_column_metadata(
        self,
        database_name: str,
        resource_name: str,
        column_name: str,
        key: str | None = None,
    ):
        await self.get_internal_database().execute_write(
            """
              DELETE FROM metadata_columns
              WHERE database_name = ? AND resource_name = ? AND column_name = ?
                AND (? IS NULL OR key = ?)
            """,
            [database_name, resource_name, column_name, key, key],
        )

    @staticmethod
    def _query_row_to_stored_query(row) -> stored_queries.StoredQuery | None:
        return stored_queries.query_row_to_stored_query(row)

    @staticmethod
    def _query_options_json(options):
        return stored_queries.query_options_json(options)

    async def add_query(
        self,
        database: str,
        name: str,
        sql: str,
        *,
        title: str | None = None,
        description: str | None = None,
        description_html: str | None = None,
        hide_sql: bool = False,
        fragment: str | None = None,
        parameters: Iterable[str] | None = None,
        is_write: bool = False,
        is_private: bool = False,
        is_trusted: bool = False,
        source: str = "plugin",
        owner_id: str | None = None,
        on_success_message: str | None = None,
        on_success_message_sql: str | None = None,
        on_success_redirect: str | None = None,
        on_error_message: str | None = None,
        on_error_redirect: str | None = None,
        replace: bool = True,
    ) -> None:
        return await stored_queries.add_query(
            self,
            database,
            name,
            sql,
            title=title,
            description=description,
            description_html=description_html,
            hide_sql=hide_sql,
            fragment=fragment,
            parameters=parameters,
            is_write=is_write,
            is_private=is_private,
            is_trusted=is_trusted,
            source=source,
            owner_id=owner_id,
            on_success_message=on_success_message,
            on_success_message_sql=on_success_message_sql,
            on_success_redirect=on_success_redirect,
            on_error_message=on_error_message,
            on_error_redirect=on_error_redirect,
            replace=replace,
        )

    async def update_query(
        self,
        database: str,
        name: str,
        *,
        sql=stored_queries.UNCHANGED,
        title=stored_queries.UNCHANGED,
        description=stored_queries.UNCHANGED,
        description_html=stored_queries.UNCHANGED,
        hide_sql=stored_queries.UNCHANGED,
        fragment=stored_queries.UNCHANGED,
        parameters=stored_queries.UNCHANGED,
        is_write=stored_queries.UNCHANGED,
        is_private=stored_queries.UNCHANGED,
        is_trusted=stored_queries.UNCHANGED,
        source=stored_queries.UNCHANGED,
        owner_id=stored_queries.UNCHANGED,
        on_success_message=stored_queries.UNCHANGED,
        on_success_message_sql=stored_queries.UNCHANGED,
        on_success_redirect=stored_queries.UNCHANGED,
        on_error_message=stored_queries.UNCHANGED,
        on_error_redirect=stored_queries.UNCHANGED,
    ) -> None:
        return await stored_queries.update_query(
            self,
            database,
            name,
            sql=sql,
            title=title,
            description=description,
            description_html=description_html,
            hide_sql=hide_sql,
            fragment=fragment,
            parameters=parameters,
            is_write=is_write,
            is_private=is_private,
            is_trusted=is_trusted,
            source=source,
            owner_id=owner_id,
            on_success_message=on_success_message,
            on_success_message_sql=on_success_message_sql,
            on_success_redirect=on_success_redirect,
            on_error_message=on_error_message,
            on_error_redirect=on_error_redirect,
        )

    async def remove_query(
        self, database: str, name: str, source: str | None = None
    ) -> None:
        return await stored_queries.remove_query(self, database, name, source=source)

    async def get_query(
        self, database: str, name: str
    ) -> stored_queries.StoredQuery | None:
        return await stored_queries.get_query(self, database, name)

    async def count_queries(
        self,
        database: str | None = None,
        *,
        actor: dict[str, Any] | None = None,
        q: str | None = None,
        is_write: bool | None = None,
        is_private: bool | None = None,
        is_trusted: bool | None = None,
        source: str | None = None,
        owner_id: str | None = None,
    ) -> int:
        return await stored_queries.count_queries(
            self,
            database,
            actor=actor,
            q=q,
            is_write=is_write,
            is_private=is_private,
            is_trusted=is_trusted,
            source=source,
            owner_id=owner_id,
        )

    async def list_queries(
        self,
        database: str | None = None,
        *,
        actor: dict[str, Any] | None = None,
        limit: int = 50,
        cursor: str | None = None,
        q: str | None = None,
        is_write: bool | None = None,
        is_private: bool | None = None,
        is_trusted: bool | None = None,
        source: str | None = None,
        owner_id: str | None = None,
        include_private: bool = False,
    ) -> stored_queries.StoredQueryPage:
        return await stored_queries.list_queries(
            self,
            database,
            actor=actor,
            limit=limit,
            cursor=cursor,
            q=q,
            is_write=is_write,
            is_private=is_private,
            is_trusted=is_trusted,
            source=source,
            owner_id=owner_id,
            include_private=include_private,
        )

    async def ensure_query_write_permissions(
        self, database, sql, *, actor=None, params=None, analysis=None
    ):
        # Raise Forbidden or QueryWriteRejected if SQL should not run
        return await write_sql.ensure_query_write_permissions(
            self, database, sql, actor=actor, params=params, analysis=analysis
        )

    # Column types API

    async def _get_resource_column_details(self, database: str, resource: str):
        db = self.databases.get(database)
        if db is None:
            return {}
        try:
            return {
                column.name: column
                for column in await db.table_column_details(resource)
            }
        except sqlite3.OperationalError:
            return {}

    @staticmethod
    def _column_type_is_applicable(ct_cls, column_detail) -> bool:
        sqlite_types = getattr(ct_cls, "sqlite_types", None)
        if sqlite_types is None:
            return True
        if column_detail is None:
            return False
        actual_sqlite_type = SQLiteType.from_declared_type(column_detail.type)
        return actual_sqlite_type in sqlite_types

    async def _validate_column_type_assignment(
        self, database: str, resource: str, column: str, ct_cls
    ) -> None:
        sqlite_types = getattr(ct_cls, "sqlite_types", None)
        if sqlite_types is None:
            return

        column_detail = (
            await self._get_resource_column_details(database, resource)
        ).get(column)
        if column_detail is None:
            return

        actual_sqlite_type = SQLiteType.from_declared_type(column_detail.type)
        if actual_sqlite_type in sqlite_types:
            return

        allowed = ", ".join(sqlite_type.value for sqlite_type in sqlite_types)
        actual = (
            actual_sqlite_type.value
            if actual_sqlite_type is not None
            else f"unrecognized {column_detail.type!r}"
        )
        raise ValueError(
            f"Column type {ct_cls.name!r} is only applicable to SQLite types {allowed} but {database}.{resource}.{column} "
            f"has SQLite type {actual}"
        )

    async def _apply_column_types_config(self):
        """Load column_types from datasette.json config into the internal DB."""
        for db_name, db_conf in (self.config or {}).get("databases", {}).items():
            for table_name, table_conf in db_conf.get("tables", {}).items():
                for col_name, ct in table_conf.get("column_types", {}).items():
                    if isinstance(ct, str):
                        col_type, config = ct, None
                    else:
                        col_type = ct["type"]
                        config = ct.get("config")
                    if col_type not in self._column_types:
                        logger.warning(
                            "column_types config references unknown type %r "
                            "for %s.%s.%s",
                            col_type,
                            db_name,
                            table_name,
                            col_name,
                        )
                    try:
                        await self.set_column_type(
                            db_name, table_name, col_name, col_type, config
                        )
                    except ValueError as ex:
                        logger.warning(str(ex))

    async def get_column_type(self, database: str, resource: str, column: str):
        """
        Return a ColumnType instance (with config baked in) for a specific
        column, or None if no column type is assigned.
        """
        row = await self.get_internal_database().execute(
            "SELECT column_type, config FROM column_types "
            "WHERE database_name = ? AND resource_name = ? AND column_name = ?",
            [database, resource, column],
        )
        rows = row.rows
        if not rows:
            return None
        ct_name, config = rows[0]
        ct_cls = self._column_types.get(ct_name)
        if ct_cls is None:
            return None
        column_detail = (
            await self._get_resource_column_details(database, resource)
        ).get(column)
        if not self._column_type_is_applicable(ct_cls, column_detail):
            return None
        return ct_cls(config=json.loads(config) if config else None)

    async def get_column_types(self, database: str, resource: str) -> dict:
        """
        Return {column_name: ColumnType instance (with config)}
        for all columns with assigned types on the given resource.
        """
        rows = await self.get_internal_database().execute(
            "SELECT column_name, column_type, config FROM column_types "
            "WHERE database_name = ? AND resource_name = ?",
            [database, resource],
        )
        column_details = await self._get_resource_column_details(database, resource)
        result = {}
        for row in rows.rows:
            col_name, ct_name, config = row
            ct_cls = self._column_types.get(ct_name)
            if ct_cls is not None and self._column_type_is_applicable(
                ct_cls, column_details.get(col_name)
            ):
                result[col_name] = ct_cls(config=json.loads(config) if config else None)
        return result

    async def set_column_type(
        self,
        database: str,
        resource: str,
        column: str,
        column_type: str,
        config: dict | None = None,
    ) -> None:
        """Assign a column type. Overwrites any existing assignment."""
        ct_cls = self._column_types.get(column_type)
        if ct_cls is not None:
            await self._validate_column_type_assignment(
                database, resource, column, ct_cls
            )
        await self.get_internal_database().execute_write(
            """INSERT OR REPLACE INTO column_types
               (database_name, resource_name, column_name, column_type, config)
               VALUES (?, ?, ?, ?, ?)""",
            [
                database,
                resource,
                column,
                column_type,
                json.dumps(config) if config else None,
            ],
        )

    async def remove_column_type(
        self, database: str, resource: str, column: str
    ) -> None:
        """Remove a column type assignment."""
        await self.get_internal_database().execute_write(
            "DELETE FROM column_types "
            "WHERE database_name = ? AND resource_name = ? AND column_name = ?",
            [database, resource, column],
        )

    async def _label_columns(self) -> dict:
        if self._saved_label_columns is None:
            rows = await self.get_internal_database().execute(
                "SELECT database_name, resource_name, label_column FROM label_columns"
            )
            self._saved_label_columns = {
                (database, table): label_column
                for database, table, label_column in rows.rows
            }
        return self._saved_label_columns

    async def get_label_column(self, database: str, table: str) -> str | None:
        """
        The label column or label template saved for a table with
        ``set_label_column()``, or None. See ``Database.table_label()`` for
        the label a table actually uses.
        """
        if not self.internal_db_created:
            return None
        return (await self._label_columns()).get((database, table))

    async def set_label_column(
        self, database: str, table: str, label_column: str | None
    ) -> None:
        """
        Save the label for a table: a column name or a label template such
        as ``"{app_label}: {model}"``. This takes
        priority over the ``label_column`` table configuration. Pass None to
        remove it. Raises ``LabelTemplateError`` if it cannot be used for
        the table.
        """
        if not self.internal_db_created:
            await self.refresh_schemas(force=True)
        internal_db = self.get_internal_database()
        if label_column is None:
            await internal_db.execute_write(
                "DELETE FROM label_columns "
                "WHERE database_name = ? AND resource_name = ?",
                [database, table],
            )
            (await self._label_columns()).pop((database, table), None)
            return
        db = self.get_database(database)
        names = (await db.table_column_details(table)).names
        if not names:
            raise LabelTemplateError(f"Table not found: {table}")
        spec = resolve_label(label_column, names, "saved").spec
        await internal_db.execute_write(
            "INSERT OR REPLACE INTO label_columns "
            "(database_name, resource_name, label_column) VALUES (?, ?, ?)",
            [database, table, spec],
        )
        (await self._label_columns())[(database, table)] = spec

    def capped_time_limit_ms(self, time_limit_ms):
        """
        Cap a time limit at the sql_time_limit_ms setting.

        db.execute(custom_time_limit=) can extend the limit past that
        setting. Use this for limits that should only ever shorten it.
        """
        return min(time_limit_ms, self.sql_time_limit_ms)

    def get_internal_database(self):
        return self._internal_database

    def plugin_config(self, plugin_name, *, database=None, table=None, fallback=True):
        """Return config for plugin, falling back from specified database/table"""
        if database is None and table is None:
            config = self._plugin_config_top(plugin_name)
        else:
            config = self._plugin_config_nested(plugin_name, database, table, fallback)

        return resolve_env_secrets(config, os.environ)

    def _plugin_config_top(self, plugin_name):
        """Returns any top-level plugin configuration for the specified plugin."""
        return ((self.config or {}).get("plugins") or {}).get(plugin_name)

    def _plugin_config_nested(self, plugin_name, database, table=None, fallback=True):
        """Returns any database or table-level plugin configuration for the specified plugin."""
        db_config = ((self.config or {}).get("databases") or {}).get(database)

        # if there's no db-level configuration, then return early, falling back to top-level if needed
        if not db_config:
            return self._plugin_config_top(plugin_name) if fallback else None

        db_plugin_config = (db_config.get("plugins") or {}).get(plugin_name)

        if table:
            table_plugin_config = (
                ((db_config.get("tables") or {}).get(table) or {}).get("plugins") or {}
            ).get(plugin_name)

            # fallback to db_config or top-level config, in that order, if needed
            if table_plugin_config is None and fallback:
                return db_plugin_config or self._plugin_config_top(plugin_name)

            return table_plugin_config

        # fallback to top-level if needed
        if db_plugin_config is None and fallback:
            return self._plugin_config_top(plugin_name)

        return db_plugin_config

    def _static_asset_path(self, path):
        return _resolve_static_asset_path(app_root / "datasette" / "static", path)

    def _static_plugin_asset_path(self, plugin_name, path):
        for plugin in get_plugins():
            if not plugin["static_path"]:
                continue
            possible_names = {plugin["name"], plugin["name"].replace("-", "_")}
            if plugin_name in possible_names:
                return _resolve_static_asset_path(plugin["static_path"], path)
        raise FileNotFoundError(f"No static assets found for plugin {plugin_name}")

    def _static_mounted_asset(self, mount_name, path):
        mount_name = mount_name.strip("/")
        for mount, dirname in self.static_mounts:
            if mount.strip("/") == mount_name:
                return (
                    _resolve_static_asset_path(dirname, path),
                    self.urls.path("/{}/{}".format(mount_name, path.lstrip("/"))),
                )
        raise FileNotFoundError(f"No static mount found for {mount_name}")

    def _static_asset_hash(self, filepath):
        return sha256_file_cached(filepath)[:12]

    def static(self, path, plugin=None, mount=None):
        if plugin and mount:
            raise ValueError("Use either plugin= or mount=, not both")
        if plugin:
            filepath = self._static_plugin_asset_path(plugin, path)
            url = self.urls.static_plugins(plugin, path)
        elif mount:
            filepath, url = self._static_mounted_asset(mount, path)
        else:
            filepath = self._static_asset_path(path)
            url = self.urls.static(path)
        hash_value = self._static_asset_hash(filepath)
        separator = "&" if "?" in url else "?"
        return url + separator + urllib.parse.urlencode({"_hash": hash_value})

    def _prepare_connection(self, conn, database):
        conn.row_factory = connection_row_factory()
        conn.text_factory = lambda x: str(x, "utf-8", "replace")
        if self.sqlite_extensions and database != INTERNAL_DB_NAME:
            # Extension loading is only enabled for as long as it takes to
            # load the configured extensions. Leaving it enabled would let
            # anyone who can execute SQL call load_extension() themselves.
            conn.enable_load_extension(True)
            try:
                for extension in self.sqlite_extensions:
                    # "extension" is either a string path to the extension
                    # or a 2-item tuple that specifies which entrypoint to load.
                    if isinstance(extension, tuple):
                        path, entrypoint = extension
                        if sys.version_info >= (3, 12):
                            conn.load_extension(path, entrypoint=entrypoint)
                        else:
                            # Connection.load_extension() only gained the
                            # entrypoint argument in Python 3.12
                            conn.execute(
                                "SELECT load_extension(?, ?)", [path, entrypoint]
                            )
                    else:
                        conn.load_extension(extension)
            finally:
                conn.enable_load_extension(False)
        if self.setting("cache_size_kb"):
            conn.execute(f"PRAGMA cache_size=-{self.setting('cache_size_kb')}")
        # pylint: disable=no-member
        if database == INTERNAL_DB_NAME:
            if self._database_names is not None:
                self._database_names.prepare_connection(conn, self)
        else:
            pm.hook.prepare_connection(conn=conn, database=database, datasette=self)
        # If self.crossdb and this is _memory, connect the first SQLITE_LIMIT_ATTACHED databases
        if self.crossdb and database == "_memory":
            count = 0
            for db_name, db in self.databases.items():
                if count >= SQLITE_LIMIT_ATTACHED or db.is_memory:
                    continue
                sql = 'ATTACH DATABASE "file:{path}?{qs}" AS [{name}];'.format(
                    path=db.path,
                    qs="mode=ro" if db.is_mutable else "immutable=1",
                    name=db_name,
                )
                conn.execute(sql)
                count += 1

    def add_message(self, request, message, type=INFO):
        if not hasattr(request, "_messages"):
            request._messages = []
            request._messages_should_clear = False
        request._messages.append((message, type))

    def _write_messages_to_response(self, request, response):
        if getattr(request, "_messages", None):
            # Set those messages
            response.set_cookie("ds_messages", self.sign(request._messages, "messages"))
        elif getattr(request, "_messages_should_clear", False):
            response.set_cookie("ds_messages", "", expires=0, max_age=0)

    def _show_messages(self, request):
        if getattr(request, "_messages", None):
            request._messages_should_clear = True
            messages = request._messages
            request._messages = []
            return messages
        else:
            return []

    async def _crumb_items(self, request, table=None, database=None):
        crumbs = []
        actor = None
        if request:
            actor = request.actor
        # Top-level link
        if await self.allowed_check(action="view-instance", actor=actor):
            crumbs.append({"href": self.urls.instance(), "label": "home"})
        # Database link
        if database and await self.allowed_check(
            action="view-database",
            resource=DatabaseResource(database=database),
            actor=actor,
        ):
            crumbs.append(
                {
                    "href": self.urls.database(database),
                    "label": database,
                }
            )
        # Table link
        if table:
            assert database, "table= requires database="
            if await self.allowed_check(
                action="view-table",
                resource=TableResource(database=database, table=table),
                actor=actor,
            ):
                crumbs.append(
                    {
                        "href": self.urls.table(database, table),
                        "label": table,
                    }
                )
        return crumbs

    async def actors_from_ids(
        self, actor_ids: Iterable[str | int]
    ) -> dict[int | str, dict]:
        result = pm.hook.actors_from_ids(datasette=self, actor_ids=actor_ids)
        if result is None:
            # Do the default thing
            return {actor_id: {"id": actor_id} for actor_id in actor_ids}
        result = await await_me_maybe(result)
        return result

    async def track_event(self, event: Event):
        if not isinstance(event, self.event_classes):
            raise TypeError(f"Invalid event type: {type(event)}")
        for hook in pm.hook.track_event(datasette=self, event=event):
            await await_me_maybe(hook)

    def resource_for_action(self, action: str, parent: str | None, child: str | None):
        """
        Create a Resource instance for the given action with parent/child values.

        Looks up the action's resource_class and instantiates it with the
        provided parent and child identifiers.

        Args:
            action: The action name (e.g., "view-table", "view-query")
            parent: The parent resource identifier (e.g., database name)
            child: The child resource identifier (e.g., table/query name)

        Returns:
            A Resource instance of the appropriate subclass

        Raises:
            ValueError: If the action is unknown
        """
        from datasette.permissions import Resource

        action_obj = self.actions.get(action)
        if not action_obj:
            raise ValueError(f"Unknown action: {action}")

        resource_class = action_obj.resource_class
        instance = object.__new__(resource_class)
        Resource.__init__(instance, parent=parent, child=child)
        return instance

    async def check_visibility(
        self,
        actor: dict | None,
        action: str,
        resource: Resource | None = None,
    ):
        """
        Check if actor can see a resource and if it's private.

        Returns (visible, private) tuple:
        - visible: bool - can the actor see it?
        - private: bool - if visible, can anonymous users NOT see it?
        """
        from datasette.permissions import Resource

        # Validate that resource is a Resource object or None
        if resource is not None and not isinstance(resource, Resource):
            raise TypeError("resource must be a Resource subclass instance or None.")

        # Check if actor can see it
        if not await self.allowed(action=action, resource=resource, actor=actor):
            return False, False

        # For anonymous requests we just checked public access.
        if actor is not None and not await self.allowed_check(
            action=action, resource=resource, actor=None
        ):
            # Actor can see it but anonymous cannot - it's private
            return True, True

        # Both actor and anonymous can see it - it's public
        return True, False

    async def allowed_resources_sql(
        self,
        *,
        action: str,
        actor: dict | None = None,
        parent: str | None = None,
        include_is_private: bool = False,
    ) -> ResourcesSQL:
        """
        Build SQL query to get all resources the actor can access for the given action.

        Args:
            action: The action name (e.g., "view-table")
            actor: The actor dict (or None for unauthenticated)
            parent: Optional parent filter (e.g., database name) to limit results
            include_is_private: If True, include is_private column showing if anonymous cannot access

        Returns a namedtuple of (query: str, params: dict) that can be executed against the internal database.
        The query returns rows with (parent, child, reason) columns, plus is_private if requested.

        Example:
            query, params = await datasette.allowed_resources_sql(
                action="view-table",
                actor=actor,
                parent="mydb",
                include_is_private=True
            )
            result = await datasette.get_internal_database().execute(query, params)
        """
        from datasette.utils.actions_sql import build_allowed_resources_sql

        action_obj = self.actions.get(action)
        if not action_obj:
            raise ValueError(f"Unknown action: {action}")

        sql, params = await build_allowed_resources_sql(
            self, actor, action, parent=parent, include_is_private=include_is_private
        )
        if action == "view-table":
            sql, params = await self._apply_derived_table_permissions_to_sql(
                sql,
                params,
                actor=actor,
                parent=parent,
                include_is_private=include_is_private,
            )
        return ResourcesSQL(sql, params)

    async def _allowed_derived_table_source(
        self, database, source, *, actor, dependencies
    ):
        """Check an immediate source, denying sources that are themselves derived."""
        if any(
            TableResource.normalize_child(table)
            == TableResource.normalize_child(source)
            for table in dependencies
        ):
            return False
        # The source has no dependency in this map. Evaluate its own permission
        # and prerequisites without starting another dependency check.
        verdicts = await self._permission_decisions(
            actions=["view-table"],
            resource=TableResource(database, source),
            actor=actor,
            check_derived=False,
        )
        return verdicts["view-table"]

    async def _apply_derived_table_permissions_to_sql(
        self,
        sql,
        params,
        *,
        actor,
        parent,
        include_is_private,
    ):
        databases = (
            [(parent, self.databases[parent])]
            if parent in self.databases
            else ([] if parent is not None else list(self.databases.items()))
        )
        dependency_maps = dict(
            zip(
                (name for name, _ in databases),
                await asyncio.gather(
                    *(db.derived_table_dependencies() for _, db in databases)
                ),
            )
        )
        dependencies = [
            (database_name, child, source)
            for database_name, dependency_map in dependency_maps.items()
            for child, source in dependency_map.items()
        ]
        if not dependencies:
            return sql, params

        sources = sorted(
            {(database_name, source) for database_name, _, source in dependencies}
        )
        actor_verdicts = await asyncio.gather(
            *(
                self._allowed_derived_table_source(
                    database_name,
                    source,
                    actor=actor,
                    dependencies=dependency_maps[database_name],
                )
                for database_name, source in sources
            )
        )
        actor_allowed = dict(zip(sources, actor_verdicts))

        anonymous_allowed = actor_allowed
        if include_is_private and actor is not None:
            anonymous_verdicts = await asyncio.gather(
                *(
                    self._allowed_derived_table_source(
                        database_name,
                        source,
                        actor=None,
                        dependencies=dependency_maps[database_name],
                    )
                    for database_name, source in sources
                )
            )
            anonymous_allowed = dict(zip(sources, anonymous_verdicts))

        wrapped_params = dict(params)
        derived_rows = [
            [
                database_name,
                child,
                int(bool(actor_allowed[(database_name, source)])),
                *(
                    [int(bool(anonymous_allowed[(database_name, source)]))]
                    if include_is_private
                    else []
                ),
            ]
            for database_name, child, source in dependencies
        ]
        derived_param = "_datasette_derived_permissions"
        while derived_param in wrapped_params:
            derived_param += "_"
        wrapped_params[derived_param] = json.dumps(derived_rows)

        derived_columns = "parent, child, source_allowed"
        select_columns = "allowed.parent, allowed.child, allowed.reason"
        if include_is_private:
            derived_columns += ", source_anonymous_allowed"
            select_columns += (
                ", CASE WHEN derived.source_anonymous_allowed = 0 "
                "THEN 1 ELSE allowed.is_private END AS is_private"
            )
        wrapped_sql = f"""
WITH derived_permissions({derived_columns}) AS (
  SELECT
    json_extract(value, '$[0]'),
    json_extract(value, '$[1]'),
    json_extract(value, '$[2]')
    {", json_extract(value, '$[3]')" if include_is_private else ""}
  FROM json_each(:{derived_param})
),
allowed AS (
{sql}
)
SELECT {select_columns}
FROM allowed
LEFT JOIN derived_permissions AS derived
  ON allowed.parent = derived.parent AND allowed.child = derived.child COLLATE NOCASE
WHERE COALESCE(derived.source_allowed, 1) = 1
ORDER BY allowed.parent, allowed.child
""".strip()
        return wrapped_sql, wrapped_params

    async def allowed_resources(
        self,
        action: str,
        actor: dict | None = None,
        *,
        parent: str | None = None,
        include_is_private: bool = False,
        include_reasons: bool = False,
        limit: int = 100,
        next: str | None = None,
    ) -> PaginatedResources:
        """
        Return paginated resources the actor can access for the given action.

        Uses SQL with keyset pagination to efficiently filter resources.
        Returns PaginatedResources with list of Resource instances and pagination metadata.

        Args:
            action: The action name (e.g., "view-table")
            actor: The actor dict (or None for unauthenticated)
            parent: Optional parent filter (e.g., database name) to limit results
            include_is_private: If True, adds a .private attribute to each Resource
            include_reasons: If True, adds a .reasons attribute with List[str] of permission reasons
            limit: Maximum number of results to return (1-1000, default 100)
            next: Keyset token from previous page for pagination

        Returns:
            PaginatedResources with:
                - resources: List of Resource objects for this page
                - next: Token for next page (None if no more results)

        Example:
            # Get first page of tables
            page = await datasette.allowed_resources("view-table", actor, limit=50)
            for table in page.resources:
                print(f"{table.parent}/{table.child}")

            # Get next page
            if page.next:
                next_page = await datasette.allowed_resources(
                    "view-table", actor, limit=50, next=page.next
                )

            # With reasons for debugging
            page = await datasette.allowed_resources(
                "view-table", actor, include_reasons=True
            )
            for table in page.resources:
                print(f"{table.child}: {table.reasons}")

            # Iterate through all results with async generator
            page = await datasette.allowed_resources("view-table", actor)
            async for table in page.all():
                print(table.child)
        """

        action_obj = self.actions.get(action)
        if not action_obj:
            raise ValueError(f"Unknown action: {action}")

        # Validate and cap limit
        limit = min(max(1, limit), 1000)

        # Get base SQL query
        query, params = await self.allowed_resources_sql(
            action=action,
            actor=actor,
            parent=parent,
            include_is_private=include_is_private,
        )

        # Add keyset pagination WHERE clause if next token provided
        if next:
            try:
                components = urlsafe_components(next)
                if len(components) >= 2:
                    last_parent, last_child = components[0], components[1]
                    # Keyset condition: (parent > last) OR (parent = last AND child > last)
                    keyset_where = """
                        (parent > :keyset_parent OR
                         (parent = :keyset_parent AND child > :keyset_child))
                    """
                    # Wrap original query and add keyset filter
                    query = f"SELECT * FROM ({query}) WHERE {keyset_where}"
                    params["keyset_parent"] = last_parent
                    params["keyset_child"] = last_child
            except (ValueError, KeyError):
                # Invalid token - ignore and start from beginning
                pass

        # Add LIMIT (fetch limit+1 to detect if there are more results)
        # Note: query from allowed_resources_sql() already includes ORDER BY parent, child
        query = f"{query} LIMIT :limit"
        params["limit"] = limit + 1

        # Execute query
        result = await self.get_internal_database().execute(query, params)
        rows = list(result.rows)

        # Check if truncated (got more than limit rows)
        truncated = len(rows) > limit
        if truncated:
            rows = rows[:limit]  # Remove the extra row

        # Build Resource objects with optional attributes
        resources = []
        for row in rows:
            # row[0]=parent, row[1]=child, row[2]=reason, row[3]=is_private (if requested)
            resource = self.resource_for_action(action, parent=row[0], child=row[1])

            # Add reasons if requested
            if include_reasons:
                reason_json = row[2]
                try:
                    reasons_array = (
                        json.loads(reason_json) if isinstance(reason_json, str) else []
                    )
                    resource.reasons = [r for r in reasons_array if r is not None]
                except (json.JSONDecodeError, TypeError):
                    resource.reasons = [reason_json] if reason_json else []

            # Add private flag if requested
            if include_is_private:
                resource.private = bool(row[3])

            resources.append(resource)

        # Generate next token if there are more results
        next_token = None
        if truncated and resources:
            last_resource = resources[-1]
            # Use tilde-encoding like table pagination
            next_token = f"{tilde_encode(str(last_resource.parent))},{tilde_encode(str(last_resource.child))}"

        return PaginatedResources(
            resources=resources,
            next=next_token,
            _datasette=self,
            _action=action,
            _actor=actor,
            _parent=parent,
            _include_is_private=include_is_private,
            _include_reasons=include_reasons,
            _limit=limit,
        )

    async def allowed_check(
        self,
        *,
        action: str,
        resource: Resource = None,
        actor: dict | None = None,
    ) -> PermissionDecision:
        """Check a permission without recording usage until decision.used() is called."""
        decisions = await self.allowed_check_many(
            actions=[action], resource=resource, actor=actor
        )
        return decisions[action]

    async def allowed_check_many(
        self,
        *,
        actions: Sequence[str],
        resource: Resource = None,
        actor: dict | None = None,
    ) -> dict[str, PermissionDecision]:
        """Check several actions on one resource, keyed by action name.

        Call .used() on each decision you exercise. This also marks its
        successful prerequisites, leaving unrelated grants unmarked.
        """
        return await self._permission_decisions(
            actions=actions, resource=resource, actor=actor
        )

    async def allowed(
        self,
        *,
        action: str,
        resource: Resource = None,
        actor: dict | None = None,
    ) -> bool:
        """
        Check if actor can perform action on specific resource.

        Uses SQL to check permission for a single resource without fetching all resources.
        This is efficient - it does NOT call allowed_resources() and check membership.

        For global actions, resource should be None (or omitted).

        Example:
            from datasette.resources import TableResource
            can_view = await datasette.allowed(
                action="view-table",
                resource=TableResource(database="analytics", table="users"),
                actor=actor
            )

            # For global actions, resource can be omitted:
            can_debug = await datasette.allowed(action="permissions-debug", actor=actor)
        """
        decision = await self.allowed_check(
            action=action, resource=resource, actor=actor
        )
        decision.used()
        return decision.allowed

    async def allowed_many(
        self,
        *,
        actions: Sequence[str],
        resource: Resource = None,
        actor: dict | None = None,
    ) -> dict[str, bool]:
        """
        Check several actions against one resource for one actor.

        Resolves every action (plus any also_requires dependencies) with a
        single internal database query, instead of one or two queries per
        action. Results are stored in the request-scoped permission cache,
        so subsequent datasette.allowed() calls for the same checks within
        the same request are served from the cache.

        Example:
            from datasette.resources import TableResource
            results = await datasette.allowed_many(
                actions=["edit-schema", "drop-table", "insert-row"],
                resource=TableResource(database="data", table="exercise"),
                actor=actor,
            )
            # {"edit-schema": True, "drop-table": True, "insert-row": False}
        """
        decisions = await self.allowed_check_many(
            actions=actions, resource=resource, actor=actor
        )
        for decision in decisions.values():
            decision.used()
        return {name: decision.allowed for name, decision in decisions.items()}

    async def _permission_decisions(
        self, *, actions, resource=None, actor=None, check_derived=True
    ) -> dict[str, PermissionDecision]:
        """Evaluate permissions, optionally applying the one-hop source policy."""
        from datasette.permissions import (
            _permission_check_cache,
            _skip_permission_checks,
        )
        from datasette.utils.actions_sql import check_permissions_for_actions

        # For global actions, resource is None
        parent = resource.parent if resource else None
        child = resource.child if resource else None

        # Expand also_requires dependencies (transitively) so that each
        # dependency is resolved within the same batch
        expanded = []

        def add_action(name):
            if name in expanded:
                return
            action_obj = self.actions.get(name)
            if action_obj is None:
                raise ValueError(f"Unknown action: {name}")
            expanded.append(name)
            if action_obj.also_requires:
                add_action(action_obj.also_requires)

        requested = list(dict.fromkeys(actions))
        for name in requested:
            add_action(name)

        # Consult the request-scoped cache, unless permission checks are
        # being skipped (skip-mode verdicts must never be cached)
        skip = _skip_permission_checks.get()
        cache = None if skip else _permission_check_cache.get()

        final = {}
        source_decision = None
        to_check = []
        for name in expanded:
            if cache is not None:
                key = _permission_cache_key(actor, self.actions[name], parent, child)
                if key in cache:
                    final[name], cached_source = cache[key]
                    if name == "view-table":
                        source_decision = cached_source
                    continue
            to_check.append(name)

        raw = {}
        if to_check:
            raw = await check_permissions_for_actions(
                datasette=self,
                actor=actor,
                actions=to_check,
                parent=parent,
                child=child,
            )

        if (
            check_derived
            and "view-table" in to_check
            and raw.get("view-table")
            and isinstance(resource, TableResource)
            and parent in self.databases
        ):
            dependencies = await self.databases[parent].derived_table_dependencies()
            source = next(
                (
                    source
                    for table, source in dependencies.items()
                    if TableResource.normalize_child(table)
                    == TableResource.normalize_child(child)
                ),
                None,
            )
            if source is not None:
                source_decision = await self._allowed_derived_table_source(
                    parent, source, actor=actor, dependencies=dependencies
                )
                raw["view-table"] = bool(source_decision)

        def resolve(name):
            # final verdict = own rules AND verdict of also_requires chain
            if name in final:
                return final[name]
            result = raw[name]
            action_obj = self.actions.get(name)
            if result and action_obj.also_requires:
                result = resolve(action_obj.also_requires)
            final[name] = result
            return result

        for name in expanded:
            resolve(name)

        # Cache the freshly computed checks
        if cache is not None:
            for name in to_check:
                cache[
                    _permission_cache_key(actor, self.actions[name], parent, child)
                ] = (final[name], source_decision if name == "view-table" else None)

        # Log every check (including cache hits) for the debug page,
        # dependencies before the actions that required them
        when = datetime.datetime.now(datetime.UTC).isoformat()
        checks = {}
        recording = _permission_request.get()
        # A background task can inherit the context and outlive the response.
        if recording and (
            recording.datasette is not self or recording.debug.complete is not None
        ):
            recording = None
        for name in reversed(expanded):
            check = PermissionCheck(
                when=when,
                actor=actor,
                action=name,
                parent=parent,
                child=child,
                result=final[name],
            )
            self._permission_checks.append(check)
            if recording:
                recording.add(check, skip=skip)
            else:
                self._permission_checks_outside_requests.append(check)
            checks[name] = check

        # Only mark prerequisites of a decision that was actually used. One
        # batch can contain both speculative checks and required permissions.
        decisions = {}
        for name in requested:
            related = []
            dependency = name if final[name] and not skip else None
            while dependency:
                related.append(checks[dependency])
                if dependency == "view-table" and source_decision:
                    related.extend(source_decision._checks)
                dependency = self.actions[dependency].also_requires
            decisions[name] = PermissionDecision(
                final[name], name, resource, actor, tuple(related)
            )
        return decisions

    async def ensure_permission(
        self,
        *,
        action: str,
        resource: Resource = None,
        actor: dict | None = None,
    ):
        """
        Check if actor can perform action on resource, raising Forbidden if not.

        This is a convenience wrapper around allowed() that raises Forbidden
        instead of returning False. Use this when you want to enforce a permission
        check and halt execution if it fails.

        Example:
            from datasette.resources import TableResource

            # Will raise Forbidden if actor cannot view the table
            await datasette.ensure_permission(
                action="view-table",
                resource=TableResource(database="analytics", table="users"),
                actor=request.actor
            )

            # For instance-level actions, resource can be omitted:
            await datasette.ensure_permission(
                action="permissions-debug",
                actor=request.actor
            )
        """
        if not await self.allowed(action=action, resource=resource, actor=actor):
            raise Forbidden(action)

    async def execute(
        self,
        db_name,
        sql,
        params=None,
        *,
        truncate=False,
        custom_time_limit=None,
        page_size=None,
        log_sql_errors=True,
    ):
        return await self.databases[db_name].execute(
            sql,
            params=params,
            truncate=truncate,
            custom_time_limit=custom_time_limit,
            page_size=page_size,
            log_sql_errors=log_sql_errors,
        )

    async def _foreign_key_target(
        self, actor: dict | None, database: str, table: str, column: str
    ) -> tuple[str, str] | None:
        """
        Returns ``(other_table, other_column)`` for the row that the foreign
        key in ``column`` refers to, or ``None`` if there is no foreign key
        there that this actor can follow.
        """
        db = self.databases[database]
        foreign_keys = await db.foreign_keys_for_table(table)
        # Find the foreign_key for this column
        fk = next(
            (
                foreign_key
                for foreign_key in foreign_keys
                if foreign_key["column"] == column
            ),
            None,
        )
        if fk is None:
            return None
        # Ensure user has permission to view the referenced table
        from datasette.resources import TableResource

        other_table = fk["other_table"]
        # Foreign key declarations can spell the target with different casing.
        other_table = await db._table_name_nocase(other_table)
        if other_table is None:
            # SQLite accepts a foreign key to a table that does not exist, and
            # linking to it would only lead to a 404
            return None
        other_column = fk["other_column"]
        if other_column is None:
            other_pks = await db.primary_keys(other_table)
            if len(other_pks) != 1:
                return None
            other_column = other_pks[0]
        visible, _ = await self.check_visibility(
            actor,
            action="view-table",
            resource=TableResource(database=database, table=other_table),
        )
        if not visible:
            return None
        return other_table, other_column

    async def foreign_key_labels(
        self,
        actor: dict | None,
        database: str,
        table: str,
        column: str,
        values: Iterable[Any],
    ) -> tuple[str, dict[Any, Any] | None] | None:
        """
        Looks up labels for the rows that the foreign key in ``column`` refers to.

        Returns ``None`` if the column is not a foreign key this actor can
        follow. Otherwise returns ``(other_table, labels)``. ``labels`` is a
        ``{value: label}`` dictionary for each of the ``values`` that matched
        a row, or ``None`` if the other table has no label column.
        """
        target = await self._foreign_key_target(actor, database, table, column)
        if target is None:
            return None
        other_table, other_column = target
        db = self.databases[database]
        label_sql = await db.label_sql_for_table(other_table)
        if not label_sql:
            return other_table, None
        labels: dict[Any, Any] = {}
        distinct_values = list({value for value in values if value is not None})
        if not distinct_values:
            return other_table, labels
        sql = """
            select {other_column}, {label}
            from {other_table}
            where {other_column} in ({placeholders})
        """.format(
            other_column=escape_sqlite(other_column),
            label=label_sql,
            other_table=escape_sqlite(other_table),
            placeholders=", ".join(["?"] * len(distinct_values)),
        )
        try:
            results = await self.execute(database, sql, distinct_values)
        except QueryInterrupted:
            pass
        else:
            for id, label in results:
                labels[id] = label
        return other_table, labels

    async def expand_foreign_keys(
        self,
        actor: dict | None,
        database: str,
        table: str,
        column: str,
        values: Iterable[Any],
    ) -> dict[tuple[str, Any], Any]:
        """Returns dict mapping (column, value) -> label"""
        # values is used twice below, so it must not be a one-shot iterator
        values = list(values)
        expanded = await self.foreign_key_labels(actor, database, table, column, values)
        if expanded is None:
            return {}
        _, labels = expanded
        if labels is None:
            # No label column, so each value is its own label
            return {(column, value): str(value) for value in values}
        return {(column, value): label for value, label in labels.items()}

    def absolute_url(self, request, path):
        url = urllib.parse.urljoin(request.url, path)
        if url.startswith("http://") and self.setting("force_https_urls"):
            url = "https://" + url[len("http://") :]
        return url

    def _connected_databases(self):
        return [
            {
                "name": d.name,
                "route": d.route,
                "path": d.path,
                "size": d.size,
                "is_mutable": d.is_mutable,
                "is_memory": d.is_memory,
                "hash": d.hash,
            }
            for name, d in self.databases.items()
        ]

    async def _connected_databases_for_actor(self, actor):
        page = await self.allowed_resources("view-database", actor)
        allowed_names = {resource.parent async for resource in page.all()}
        return [
            database
            for database in self._connected_databases()
            if database["name"] in allowed_names
        ]

    async def _databases_data(self, request):
        return {"databases": await self._connected_databases_for_actor(request.actor)}

    def _versions(self):
        conn = sqlite3.connect(":memory:")
        self._prepare_connection(conn, "_memory")
        sqlite_version = conn.execute("select sqlite_version()").fetchone()[0]
        sqlite_extensions = {"json1": detect_json1(conn)}
        for extension, testsql, hasversion in (
            ("spatialite", "SELECT spatialite_version()", True),
        ):
            try:
                result = conn.execute(testsql)
                if hasversion:
                    sqlite_extensions[extension] = result.fetchone()[0]
                else:
                    sqlite_extensions[extension] = None
            except Exception:  # noqa: BLE001, S110
                # Probing for optional SQLite extensions - absence is the normal case
                pass
        # More details on SpatiaLite
        if "spatialite" in sqlite_extensions:
            spatialite_details = {}
            for fn in SPATIALITE_FUNCTIONS:
                try:
                    result = conn.execute(f"select {fn}()")
                    spatialite_details[fn] = result.fetchone()[0]
                except sqlite3.Error as e:
                    spatialite_details[fn] = {"error": str(e)}
            sqlite_extensions["spatialite"] = spatialite_details

        # Figure out supported FTS versions
        fts_versions = []
        for fts in ("FTS5", "FTS4", "FTS3"):
            try:
                conn.execute(f"CREATE VIRTUAL TABLE v{fts} USING {fts} (data)")
                fts_versions.append(fts)
            except sqlite3.OperationalError:
                continue
        datasette_version = {"version": __version__}
        if self.version_note:
            datasette_version["note"] = self.version_note

        try:
            # Optional import to avoid breaking Pyodide
            # https://github.com/simonw/datasette/issues/1733#issuecomment-1115268245
            import uvicorn

            uvicorn_version = uvicorn.__version__
        except ImportError:
            uvicorn_version = None
        info = {
            "python": {
                "version": ".".join(map(str, sys.version_info[:3])),
                "full": sys.version,
            },
            "datasette": datasette_version,
            "asgi": "3.0",
            "uvicorn": uvicorn_version,
            "sqlite": {
                "version": sqlite_version,
                "fts_versions": fts_versions,
                "extensions": sqlite_extensions,
                "compile_options": [
                    r[0] for r in conn.execute("pragma compile_options;").fetchall()
                ],
            },
        }
        if using_pysqlite3:
            for package in ("pysqlite3", "pysqlite3-binary"):
                try:
                    info["pysqlite3"] = importlib.metadata.version(package)
                    break
                except importlib.metadata.PackageNotFoundError:
                    pass
        conn.close()
        return info

    def _plugins(self, request=None, all=False):
        ps = list(get_plugins())
        should_show_all = False
        if request is not None:
            should_show_all = request.args.get("all")
        else:
            should_show_all = all
        if not should_show_all:
            ps = [p for p in ps if p["name"] not in DEFAULT_PLUGINS]
        ps.sort(key=lambda p: p["name"])
        return [
            {
                "name": p["name"],
                "static": p["static_path"] is not None,
                "templates": p["templates_path"] is not None,
                "version": p.get("version"),
                "hooks": sorted(set(p["hooks"])),
            }
            for p in ps
        ]

    def _threads(self):
        if self.setting("num_sql_threads") == 0:
            return {"num_threads": 0, "threads": []}
        threads = list(threading.enumerate())
        d = {
            "num_threads": len(threads),
            "threads": [
                {"name": t.name, "ident": t.ident, "daemon": t.daemon} for t in threads
            ],
        }
        tasks = asyncio.all_tasks()
        d.update(
            {
                "num_tasks": len(tasks),
                "tasks": [_cleaner_task_str(t) for t in tasks],
            }
        )
        return d

    def _tasks(self):
        return {
            "tasks": [
                {
                    "name": t.name,
                    "state": t.state,
                    "function": t.function,
                    "started_at": t.started_at,
                    "exception": repr(t.exception) if t.exception else None,
                }
                for t in self._background_tasks.tasks()
            ],
            "launched": self._background_tasks.launched,
        }

    def _actor(self, request):
        return {"actor": request.actor}

    def _actions(self):
        return [
            {
                "name": action.name,
                "abbr": action.abbr,
                "description": action.description,
                "takes_parent": action.takes_parent,
                "takes_child": action.takes_child,
                "resource_class": (
                    action.resource_class.__name__ if action.resource_class else None
                ),
                "also_requires": action.also_requires,
            }
            for action in sorted(self.actions.values(), key=lambda a: a.name)
        ]

    async def table_config(self, database: str, table: str) -> dict:
        """Return dictionary of configuration for specified table"""
        return (
            (self.config or {})
            .get("databases", {})
            .get(database, {})
            .get("tables", {})
            .get(table, {})
        )

    def _register_renderers(self):
        """Register output renderers which output data in custom formats."""
        # Built-in renderers
        self.renderers["json"] = (json_renderer, lambda: True)
        self._renderer_options["json"] = {
            "label": "JSON",
            "description": None,
            "is_binary": False,
            "is_webpage": False,
        }

        # Hooks
        hook_renderers = []
        # pylint: disable=no-member
        for hook in pm.hook.register_output_renderer(datasette=self):
            if type(hook) is list:
                hook_renderers += hook
            else:
                hook_renderers.append(hook)

        for renderer in hook_renderers:
            extension = renderer["extension"]
            if not renderer.get("render"):
                raise StartupError(
                    f"Output renderer '{extension}' must have a 'render' function"
                    + (
                        " - the 'callback' key has been renamed to 'render'"
                        if "callback" in renderer
                        else ""
                    )
                )
            self.renderers[extension] = (
                renderer["render"],
                renderer.get("can_render") or (lambda: True),
            )
            # Extras to resolve and pass to the render function as extras=
            declared_extras = renderer.get("extras") or []
            if isinstance(declared_extras, str) or not all(
                isinstance(name, str) for name in declared_extras
            ):
                raise StartupError(
                    f"Output renderer '{extension}' extras must be a list of strings"
                )
            self._renderer_extras[extension] = list(declared_extras)
            render = self.renderers[extension][0]
            render_parameters = inspect.signature(render).parameters
            # Renderers that accept row_stream can stream every row
            self._renderer_can_stream[extension] = "row_stream" in render_parameters
            for deprecated, replacement in DEPRECATED_RENDER_ARGUMENTS.items():
                if deprecated in render_parameters:
                    _warn_deprecated_render_argument(
                        render, extension, deprecated, replacement
                    )
            # How the export dialog presents this format
            is_binary = bool(renderer.get("is_binary"))
            is_webpage = bool(renderer.get("is_webpage"))
            if is_binary and is_webpage:
                raise StartupError(
                    f"Output renderer '{extension}' cannot set both is_binary "
                    "and is_webpage"
                )
            self._renderer_options[extension] = {
                "label": renderer.get("label") or extension,
                "description": renderer.get("description"),
                "is_binary": is_binary,
                "is_webpage": is_webpage,
                # Formats that can stream are grouped with "Include all rows"
                "can_stream": self._renderer_can_stream[extension],
            }

    async def render_template(
        self,
        templates: list[str] | str | Template,
        context: dict[str, Any] | Context | None = None,
        *,
        request: Request | None = None,
        view_name: str | None = None,
    ):
        if not self._startup_invoked:
            raise RuntimeError(
                "render_template() called before await ds.invoke_startup()"
            )
        context = context or {}
        if isinstance(templates, Template):
            template = templates
        else:
            if isinstance(templates, str):
                templates = [templates]
            template = self.get_jinja_environment(request).select_template(templates)
        # Kept for the ?_context=1 debug page, which shows its documentation
        context_class = type(context) if isinstance(context, Context) else None
        if dataclasses.is_dataclass(context):
            # Shallow conversion - asdict() would deep-copy values, which
            # is wasteful for values such as lists of rows
            context = {
                f.name: getattr(context, f.name) for f in dataclasses.fields(context)
            }
        body_scripts = []
        # pylint: disable=no-member
        for extra_script in pm.hook.extra_body_script(
            template=template.name,
            database=context.get("database"),
            table=context.get("table"),
            columns=context.get("columns"),
            view_name=view_name,
            request=request,
            datasette=self,
        ):
            extra_script = await await_me_maybe(extra_script)
            if isinstance(extra_script, dict):
                script = extra_script["script"]
                module = bool(extra_script.get("module"))
            else:
                script = extra_script
                module = False
            body_scripts.append({"script": Markup(script), "module": module})

        extra_template_vars = {}
        # pylint: disable=no-member
        for extra_vars in pm.hook.extra_template_vars(
            template=template.name,
            database=context.get("database"),
            table=context.get("table"),
            columns=context.get("columns"),
            view_name=view_name,
            request=request,
            datasette=self,
        ):
            extra_vars = await await_me_maybe(extra_vars)
            if extra_vars is None:
                continue
            assert isinstance(
                extra_vars, dict
            ), f"extra_vars is of type {type(extra_vars)}"
            extra_template_vars.update(extra_vars)

        async def menu_links():
            links = []
            for hook in pm.hook.menu_links(
                datasette=self,
                actor=request.actor if request else None,
                request=request or None,
            ):
                extra_links = await await_me_maybe(hook)
                if extra_links:
                    links.extend(extra_links)
            return links

        # Keys added here must be documented in TEMPLATE_BASE_CONTEXT -
        # the contract tests fail otherwise
        template_context = {
            **context,
            "request": request,
            "crumb_items": self._crumb_items,
            "urls": self.urls,
            "actor": request.actor if request else None,
            "menu_links": menu_links,
            "display_actor": display_actor,
            "show_logout": request is not None
            and "ds_actor" in request.cookies
            and request.actor,
            "zip": zip,
            "body_scripts": body_scripts,
            "show_messages": lambda: self._show_messages(request),
            "extra_css_urls": await self._asset_urls(
                "extra_css_urls", template, context, request, view_name
            ),
            "extra_js_urls": await self._asset_urls(
                "extra_js_urls", template, context, request, view_name
            ),
            "base_url": self.setting("base_url"),
            "datasette_version": __version__,
            **extra_template_vars,
        }
        if request and self.setting("template_debug"):
            if request.args.get("_context_json"):
                return f"<pre>{escape(context_as_json(template_context))}</pre>"
            if request.args.get("_context"):
                return await self._render_context_debug(
                    template,
                    template_context,
                    request=request,
                    context_class=context_class,
                    plugin_keys=set(extra_template_vars),
                )

        return await template.render_async(template_context)

    async def _render_context_debug(
        self,
        template,
        template_context,
        *,
        request,
        context_class,
        plugin_keys,
    ):
        "The ?_context=1 page, describing the context passed to a template"
        debug_template = self.get_jinja_environment(request).get_template(
            "debug_context.html"
        )
        # The debug page is rendered with the base context of the real page
        # but none of its assets, so plugin JavaScript written for that
        # page does not run here
        debug_context = {
            key: template_context[key]
            for key in TEMPLATE_BASE_CONTEXT
            if key not in plugin_keys
        }
        debug_context.update(
            {
                "request": request,
                "urls": self.urls,
                "actor": request.actor,
                "body_scripts": [],
                "extra_css_urls": [],
                "extra_js_urls": [],
                "debug_template_name": template.name,
                "debug_templates_considered": template_context.get("select_templates"),
                "debug_context_class": (
                    context_class.__name__ if context_class else None
                ),
                "debug_page_url": self.urls.modify(
                    request, remove=["_context", "_context_json"]
                ),
                "debug_json_url": self.urls.modify(
                    request, remove=["_context"], replace={"_context_json": "1"}
                ),
                "debug_sections": build_context_debug(
                    template_context,
                    context_class=context_class,
                    plugin_keys=plugin_keys,
                    base_docs=TEMPLATE_BASE_CONTEXT,
                ),
            }
        )
        return await debug_template.render_async(debug_context)

    def set_actor_cookie(
        self, response: Response, actor: dict, *, expire_after: int | None = None
    ):
        data = {"a": actor}
        if expire_after:
            expires_at = int(time.time()) + expire_after
            data["e"] = baseconv.base62.encode(expires_at)
        response.set_cookie("ds_actor", self.sign(data, "actor"))

    def delete_actor_cookie(self, response: Response):
        response.set_cookie("ds_actor", "", expires=0, max_age=0)

    async def _asset_urls(self, key, template, context, request, view_name):
        # Flatten list-of-lists from plugins:
        seen_urls = set()
        collected = []
        for hook in getattr(pm.hook, key)(
            template=template.name,
            database=context.get("database"),
            table=context.get("table"),
            columns=context.get("columns"),
            view_name=view_name,
            request=request,
            datasette=self,
        ):
            hook = await await_me_maybe(hook)
            collected.extend(hook)
        collected.extend((self.config or {}).get(key) or [])
        output = []
        for url_or_dict in collected:
            if isinstance(url_or_dict, dict):
                url = url_or_dict["url"]
                sri = url_or_dict.get("sri")
                module = bool(url_or_dict.get("module"))
            else:
                url = url_or_dict
                sri = None
                module = False
            if url in seen_urls:
                continue
            seen_urls.add(url)
            if url.startswith("/"):
                # Take base_url into account:
                url = self.urls.path(url)
            script = {"url": url}
            if sri:
                script["sri"] = sri
            if module:
                script["module"] = True
            output.append(script)
        return output

    def _config(self):
        return redact_keys(
            self.config, ("secret", "key", "password", "token", "hash", "dsn")
        )

    def _routes(self):
        routes = []

        for routes_to_add in pm.hook.register_routes(datasette=self):
            for regex, view_fn in routes_to_add:
                routes.append((regex, wrap_view(view_fn, self)))

        def add_route(view, regex):
            routes.append((regex, view))

        add_route(IndexView.as_view(self), r"/(\.(?P<format>json))?$")
        add_route(IndexView.as_view(self), r"/-/(\.(?P<format>json))?$")
        add_route(permanent_redirect("/-/"), r"/-$")
        add_route(favicon, "/favicon.ico")

        add_route(
            asgi_static(app_root / "datasette" / "static"), r"/-/static/(?P<path>.*)$"
        )
        for path, dirname in self.static_mounts:
            add_route(asgi_static(dirname), r"/" + path + "/(?P<path>.*)$")

        # Mount any plugin static/ directories
        for plugin in get_plugins():
            if plugin["static_path"]:
                add_route(
                    asgi_static(plugin["static_path"]),
                    f"/-/static-plugins/{plugin['name']}/(?P<path>.*)$",
                )
                # Support underscores in name in addition to hyphens, see https://github.com/simonw/datasette/issues/611
                add_route(
                    asgi_static(plugin["static_path"]),
                    "/-/static-plugins/{}/(?P<path>.*)$".format(
                        plugin["name"].replace("-", "_")
                    ),
                )
        add_route(
            permanent_redirect(
                "/_memory", forward_query_string=True, forward_rest=True
            ),
            r"/:memory:(?P<rest>.*)$",
        )
        add_route(
            JsonDataView.as_view(self, "versions.json", self._versions),
            r"/-/versions(\.(?P<format>json))?$",
        )
        add_route(
            JsonDataView.as_view(
                self,
                "plugins.json",
                self._plugins,
                needs_request=True,
            ),
            r"/-/plugins(\.(?P<format>json))?$",
        )
        add_route(
            JsonDataView.as_view(self, "settings.json", lambda: self._settings),
            r"/-/settings(\.(?P<format>json))?$",
        )
        add_route(
            JsonDataView.as_view(
                self,
                "config.json",
                lambda: self._config(),
                # Configuration includes allow blocks and stored query SQL
                permission="permissions-debug",
            ),
            r"/-/config(\.(?P<format>json))?$",
        )
        add_route(
            JsonDataView.as_view(
                self, "threads.json", self._threads, permission="permissions-debug"
            ),
            r"/-/threads(\.(?P<format>json))?$",
        )
        add_route(
            JsonDataView.as_view(
                self, "tasks.json", self._tasks, permission="permissions-debug"
            ),
            r"/-/tasks(\.(?P<format>json))?$",
        )
        add_route(
            JsonDataView.as_view(
                self,
                "databases.json",
                self._databases_data,
                needs_request=True,
            ),
            r"/-/databases(\.(?P<format>json))?$",
        )
        add_route(
            JsonDataView.as_view(
                self, "actor.json", self._actor, needs_request=True, permission=None
            ),
            r"/-/actor(\.(?P<format>json))?$",
        )
        add_route(
            JsonDataView.as_view(
                self,
                "actions.json",
                lambda: {"actions": self._actions()},
                template="debug_actions.html",
                permission="permissions-debug",
            ),
            r"/-/actions(\.(?P<format>json))?$",
        )
        add_route(
            AuthTokenView.as_view(self),
            r"/-/auth-token$",
        )
        add_route(
            CreateTokenView.as_view(self),
            r"/-/create-token$",
        )
        add_route(
            ApiExplorerView.as_view(self),
            r"/-/api(\.(?P<format>json))?$",
        )
        add_route(
            JumpView.as_view(self),
            r"/-/jump(\.(?P<format>json))?$",
        )
        add_route(
            GlobalQueryListView.as_view(self),
            r"/-/queries(\.(?P<format>json))?$",
        )
        add_route(
            InstanceSchemaView.as_view(self),
            r"/-/schema(\.(?P<format>json|md))?$",
        )
        add_route(
            LogoutView.as_view(self),
            r"/-/logout$",
        )
        add_route(
            PermissionsDebugView.as_view(self),
            r"/-/permissions$",
        )
        add_route(
            AllowedResourcesView.as_view(self),
            r"/-/allowed(\.(?P<format>json))?$",
        )
        add_route(
            PermissionRulesView.as_view(self),
            r"/-/rules(\.(?P<format>json))?$",
        )
        add_route(
            PermissionCheckView.as_view(self),
            r"/-/check(\.(?P<format>json))?$",
        )
        add_route(
            MessagesDebugView.as_view(self),
            r"/-/messages$",
        )
        add_route(
            AllowDebugView.as_view(self),
            r"/-/allow-debug$",
        )
        add_route(
            wrap_view(PatternPortfolioView, self),
            r"/-/patterns$",
        )
        add_route(
            wrap_view(PatternPortfolioView, self),
            r"/-/patterns/(?P<pattern>menus)$",
        )
        add_route(
            AutocompleteDebugView.as_view(self),
            r"/-/debug/autocomplete$",
        )
        add_route(
            wrap_view(database_download, self),
            r"/(?P<database>[^\/\.]+)\.db$",
        )
        add_route(
            wrap_view(DatabaseView, self),
            r"/(?P<database>[^\/\.]+)(\.(?P<format>\w+))?$",
        )
        add_route(TableCreateView.as_view(self), r"/(?P<database>[^\/\.]+)/-/create$")
        add_route(
            DatabaseForeignKeyTargetsView.as_view(self),
            r"/(?P<database>[^\/\.]+)/-/foreign-key-targets$",
        )
        add_route(
            QueryListView.as_view(self),
            r"/(?P<database>[^\/\.]+)/-/queries(\.(?P<format>json))?$",
        )
        add_route(
            QueryCreateAnalyzeView.as_view(self),
            r"/(?P<database>[^\/\.]+)/-/queries/analyze$",
        )
        add_route(
            QueryStoreView.as_view(self),
            r"/(?P<database>[^\/\.]+)/-/queries/store$",
        )
        add_route(
            ExecuteWriteAnalyzeView.as_view(self),
            r"/(?P<database>[^\/\.]+)/-/execute-write/analyze$",
        )
        add_route(
            ExecuteWriteView.as_view(self),
            r"/(?P<database>[^\/\.]+)/-/execute-write$",
        )
        add_route(
            DatabaseSchemaView.as_view(self),
            r"/(?P<database>[^\/\.]+)/-/schema(\.(?P<format>json|md))?$",
        )
        add_route(
            QueryParametersView.as_view(self),
            r"/(?P<database>[^\/\.]+)/-/query/parameters$",
        )
        add_route(
            wrap_view(QueryView, self),
            r"/(?P<database>[^\/\.]+)/-/query(\.(?P<format>\w+))?$",
        )
        add_route(
            QueryDefinitionView.as_view(self),
            r"/(?P<database>[^\/\.]+)/(?P<query>[^\/\.]+)/-/definition$",
        )
        add_route(
            QueryEditView.as_view(self),
            r"/(?P<database>[^\/\.]+)/(?P<query>[^\/\.]+)/-/edit$",
        )
        add_route(
            QueryUpdateView.as_view(self),
            r"/(?P<database>[^\/\.]+)/(?P<query>[^\/\.]+)/-/update$",
        )
        add_route(
            QueryDeleteView.as_view(self),
            r"/(?P<database>[^\/\.]+)/(?P<query>[^\/\.]+)/-/delete$",
        )
        add_route(
            wrap_view(table_view, self),
            r"/(?P<database>[^\/\.]+)/(?P<table>[^\/\.]+)(\.(?P<format>\w+))?$",
        )
        add_route(
            RowView.as_view(self),
            r"/(?P<database>[^\/\.]+)/(?P<table>[^/]+?)/(?P<pks>[^/]+?)(\.(?P<format>\w+))?$",
        )
        add_route(
            TableInsertView.as_view(self),
            r"/(?P<database>[^\/\.]+)/(?P<table>[^\/\.]+)/-/insert$",
        )
        add_route(
            TableUpsertView.as_view(self),
            r"/(?P<database>[^\/\.]+)/(?P<table>[^\/\.]+)/-/upsert$",
        )
        add_route(
            TableAlterView.as_view(self),
            r"/(?P<database>[^\/\.]+)/(?P<table>[^\/\.]+)/-/alter$",
        )
        add_route(
            TableExtractView.as_view(self),
            r"/(?P<database>[^\/\.]+)/(?P<table>[^\/\.]+)/-/extract-columns$",
        )
        add_route(
            TableForeignKeySuggestionsView.as_view(self),
            r"/(?P<database>[^\/\.]+)/(?P<table>[^\/\.]+)/-/foreign-key-suggestions$",
        )
        add_route(
            TableSetColumnTypeView.as_view(self),
            r"/(?P<database>[^\/\.]+)/(?P<table>[^\/\.]+)/-/set-column-type$",
        )
        add_route(
            TableSetLabelColumnView.as_view(self),
            r"/(?P<database>[^\/\.]+)/(?P<table>[^\/\.]+)/-/set-label-column$",
        )
        add_route(
            TableCountView.as_view(self),
            r"/(?P<database>[^\/\.]+)/(?P<table>[^\/\.]+)/-/count$",
        )
        add_route(
            TableFragmentView.as_view(self),
            r"/(?P<database>[^\/\.]+)/(?P<table>[^\/\.]+)/-/fragment$",
        )
        add_route(
            TableAutocompleteView.as_view(self),
            r"/(?P<database>[^\/\.]+)/(?P<table>[^\/\.]+)/-/autocomplete$",
        )
        add_route(
            TableColumnValuesView.as_view(self),
            r"/(?P<database>[^\/\.]+)/(?P<table>[^\/\.]+)/-/column-values$",
        )
        add_route(
            TableDropView.as_view(self),
            r"/(?P<database>[^\/\.]+)/(?P<table>[^\/\.]+)/-/drop$",
        )
        add_route(
            M2MRelationshipsView.as_view(self),
            r"/(?P<database>[^\/\.]+)/(?P<table>[^\/\.]+)/-/m2m$",
        )
        add_route(
            TableSchemaView.as_view(self),
            r"/(?P<database>[^\/\.]+)/(?P<table>[^\/\.]+)/-/schema(\.(?P<format>json|md))?$",
        )
        add_route(
            RowDeleteView.as_view(self),
            r"/(?P<database>[^\/\.]+)/(?P<table>[^/]+?)/(?P<pks>[^/]+?)/-/delete$",
        )
        add_route(
            RowUpdateView.as_view(self),
            r"/(?P<database>[^\/\.]+)/(?P<table>[^/]+?)/(?P<pks>[^/]+?)/-/update$",
        )
        add_route(
            M2MWriteView.as_view(self),
            r"/(?P<database>[^\/\.]+)/(?P<table>[^/]+?)/(?P<pks>[^/]+?)/-/m2m/(?P<m2m>[^/]+)$",
        )
        return [
            # Compile any strings to regular expressions
            ((re.compile(pattern) if isinstance(pattern, str) else pattern), view)
            for pattern, view in routes
        ]

    async def resolve_database(self, request):
        database_route = tilde_decode(request.url_vars["database"])
        try:
            return self.get_database(route=database_route)
        except KeyError:
            raise DatabaseNotFound(database_route)

    async def resolve_table(self, request):
        db = await self.resolve_database(request)
        table_name = tilde_decode(request.url_vars["table"])
        # Table must exist
        is_view = False
        table_exists = await db.table_exists(table_name)
        if not table_exists:
            is_view = await db.view_exists(table_name)
        if not (table_exists or is_view):
            raise TableNotFound(db.name, table_name)
        return ResolvedTable(db, table_name, is_view)

    async def resolve_row(self, request):
        db, table_name, _ = await self.resolve_table(request)
        try:
            pk_values = decode_key_path(request.url_vars["pks"])
        except ValueError:
            raise BadRequest("Invalid row identifier")
        sql, params, pks = await row_sql_params_pks(db, table_name, pk_values)
        if len(pk_values) != len(pks):
            raise BadRequest(
                "URL row identifier does not match the primary key for this table"
            )
        results = await db.execute(sql, params, truncate=True)
        row = results.first()
        if row is None:
            raise RowNotFound(db.name, table_name, pk_values)
        return ResolvedRow(db, table_name, sql, params, pks, pk_values, results.first())

    async def _startup_sequence(self):
        """Idempotently run the full startup sequence: table counts for
        immutable databases, then invoke_startup(). Safe to call more than
        once and safe to call concurrently - callers block until whichever
        call got there first has finished.

        This is the single entry point used by both AsgiLifespan (so
        real deployments finish startup before accepting requests) and
        AsgiRunOnFirstRequest (the fallback for hosts that never send
        lifespan events, e.g. DatasetteClient's httpx2.ASGITransport), and
        `datasette serve` (cli.py) calls it too. The fast path below checks
        both `_startup_invoked` and `_setup_db_done` - not just the former -
        so that a bare `await ds.invoke_startup()` made by a caller ahead of
        `_startup_sequence()` (which only sets `_startup_invoked`) can't
        make this method skip the immutable-database table-count precompute.
        """
        if self._startup_invoked and self._setup_db_done:
            return
        async with self._startup_lock:
            if self._startup_invoked and self._setup_db_done:
                return
            if not self._setup_db_done:
                # First time server starts up, calculate table counts for
                # immutable databases
                for database in self.databases.values():
                    if not database.is_mutable:
                        await database.table_counts(limit=60 * 60 * 1000)
                self._setup_db_done = True
            await self.invoke_startup()

    def add_background_task(self, func, name=None) -> BackgroundTask:
        """Register a piece of supervised background work, typically from
        a plugin's ``startup`` hook.

        ``func`` must be a coroutine function taking one positional
        argument, the ``Datasette`` instance - core calls ``func(self)``.
        Callable any time after ``__init__``: if background tasks haven't
        launched yet (the common case - most callers are ``startup`` hooks,
        which run before launch), this buffers the registration until they
        do; if they've already launched (e.g. called from a request
        handler after the server is up), the task starts immediately.

        Returns a :class:`~datasette.background_tasks.BackgroundTask`
        handle (``.name``, ``.state``, ``.task``, ``.exception``,
        ``.started_at``, ``.function``, ``.cancel()``).

        ``name`` defaults to ``func.__qualname__``; on a name collision a
        ``-2``, ``-3``, ... suffix is appended, since names are how
        ``/-/tasks`` and log messages identify work.
        """
        return self._background_tasks.add(func, name=name)

    async def start_background_tasks(self):
        """Run startup (if it hasn't run yet) and launch every registered
        background task.

        Public entry point for tests, embedders, and headless CLIs (the
        ``datasette-rss``-style ``fetch --due`` shape) that want supervised
        background tasks without running a server - equivalent to what
        happens automatically via ASGI lifespan / the first-request
        fallback in a served deployment.
        """
        await self.invoke_startup()
        await self._background_tasks.launch_all()

    async def _launch_background_tasks(self):
        """Idempotently launch every registered background task. Private:
        this is the entry point wired into the lifecycle trigger lists
        (the second entry in both ``AsgiLifespan`` and
        ``AsgiRunOnFirstRequest``'s ``on_startup``, after
        ``_startup_sequence``) - not something plugins or embedders should
        call directly; use ``add_background_task`` /
        ``start_background_tasks`` instead.

        Positioned after ``_startup_sequence`` in both trigger lists so
        launch always happens once every plugin's ``startup`` hook has had
        a chance to register work - the ordering guarantee that makes
        ``add_background_task`` useful. No-ops when
        ``_suppress_background_tasks`` is set (the ``--get`` CLI path: its
        one-shot request flows through the full ASGI stack,
        including the first-request fallback, but must never launch
        long-lived background work).
        """
        if self._suppress_background_tasks:
            return
        await self._background_tasks.launch_all()

    async def invoke_shutdown(self):
        """Run the graceful teardown sequence: plugin ``shutdown`` hooks,
        then cancel and drain supervised background tasks, then close
        every database.
        """
        if self._shutdown_invoked:
            return
        self._shutdown_invoked = True
        for hook in pm.hook.shutdown(datasette=self):
            try:
                await await_me_maybe(hook)
            except Exception:
                logging.getLogger("datasette").exception("shutdown hook failed")
        await self._background_tasks.cancel_all(grace=5.0)
        if self._startup_invoked and not self._closed:
            for db in self.databases.values():
                if db._owns_name:
                    try:
                        await self._save_row_counts(db)
                    except sqlite3.Error:
                        # The file may have been moved already
                        logging.getLogger("datasette").debug(
                            "Could not save row counts for %s", db.name, exc_info=True
                        )
        self.close()

    def app(self):
        """Returns an ASGI app function that serves the whole of Datasette"""
        routes = self._routes()

        asgi = CrossOriginProtectionMiddleware(DatasetteRouter(self, routes), self)
        if self.setting("trace_debug"):
            asgi = AsgiTracer(asgi)
        asgi = AsgiLifespan(
            asgi,
            on_startup=[self._startup_sequence, self._launch_background_tasks],
            on_shutdown=[self.invoke_shutdown],
        )
        for wrapper in pm.hook.asgi_wrapper(datasette=self):
            asgi = wrapper(asgi)
        asgi = AsgiRunOnFirstRequest(
            asgi,
            on_startup=[self._startup_sequence, self._launch_background_tasks],
        )
        # Outermost, so spans from plugin middleware and first-request
        # startup are children of the request span
        asgi = TelemetryMiddleware(asgi)
        return asgi


class DatasetteRouter:
    def __init__(self, datasette, routes):
        self.ds = datasette
        self.routes = routes or []

    async def __call__(self, scope, receive, send):
        # Because we care about "foo/bar" v.s. "foo%2Fbar" we decode raw_path ourselves
        path = scope["path"]
        raw_path = scope.get("raw_path")
        if raw_path:
            path = raw_path.decode("ascii")
        path = path.partition("?")[0]
        # Give each request a fresh permission check cache, so repeated
        # datasette.allowed() checks within the request are memoized but
        # results never persist beyond it
        from datasette.permissions import _permission_check_cache

        cache_token = _permission_check_cache.set({})
        # Each database is asked whether its schema has changed at most
        # once per request - see Database._get_schema_cache()
        schema_checks_token = _schema_checks.set({})
        recording = _PermissionRequest(self.ds, scope["method"], path)
        recording_token = _permission_request.set(recording)
        try:
            return await self.route_path(scope, receive, send, recording)
        finally:
            _permission_request.reset(recording_token)
            _schema_checks.reset(schema_checks_token)
            _permission_check_cache.reset(cache_token)
            if recording.debug.complete is None:
                self._finish_permission_request(recording.debug, complete=False)

    def _finish_permission_request(self, activity, *, complete):
        activity.complete = complete
        # Refreshing the debugger should not evict the history being inspected.
        if activity.checks and not (
            complete
            and activity.method == "GET"
            and activity.status_code == 200
            and activity.path == self.ds.urls.path("-/permissions")
        ):
            self.ds._permission_requests.append(activity)

    async def route_path(self, scope, receive, send, recording):
        activity = recording.debug
        # Strip off base_url if present before routing
        path = activity.path
        base_url = self.ds.setting("base_url")
        if base_url != "/" and path.startswith(base_url):
            path = "/" + path[len(base_url) :]
            scope = dict(scope, route_path=path)
        request = Request(
            scope,
            receive,
            max_post_body_bytes=self.ds.setting("max_post_body_bytes"),
        )
        match, view = resolve_routes(self.routes, path)
        is_static = view is favicon or getattr(view, "_datasette_static", False)
        original_send = send

        async def send(message):
            if message["type"] == "http.response.start":
                activity.status_code = message["status"]
            if message["type"] == "http.response.start" and not (
                is_static and message["status"] in (200, 304)
            ):
                # Decide privacy after rendering, including for streaming responses
                # and error handlers. A public primary resource can still include
                # private labels, actor navigation, or cookie-dependent content.
                headers = list(message.get("headers", []))
                personalized = (
                    request.actor is not None
                    or "cookie" in request.headers
                    or "authorization" in request.headers
                    or any(key.lower() == b"set-cookie" for key, _ in headers)
                )
                if personalized:
                    headers = [
                        (key, value)
                        for key, value in headers
                        if key.lower() != b"cache-control"
                    ]
                    headers.append((b"cache-control", b"private, no-store"))

                # Anonymous responses must not be reused for credentialed requests.
                # Preserve any additional variation specified by views or plugins.
                vary = [
                    part.strip()
                    for key, value in headers
                    if key.lower() == b"vary"
                    for part in value.split(b",")
                    if part.strip()
                ]
                if b"*" not in vary:
                    vary_names = [b"Cookie", b"Authorization"]
                    if self.ds._cors_config is not None:
                        # Access-Control-Allow-Origin depends on the Origin
                        vary_names.append(b"Origin")
                    for name in vary_names:
                        if name.lower() not in {part.lower() for part in vary}:
                            vary.append(name)
                headers = [(k, v) for k, v in headers if k.lower() != b"vary"]
                headers.append((b"vary", b", ".join(vary)))
                message = dict(message, headers=headers)
            await original_send(message)
            if message["type"] == "http.response.body" and not message.get("more_body"):
                self._finish_permission_request(activity, complete=True)

        # Populate request_messages if ds_messages cookie is present
        try:
            request._messages = self.ds.unsign(
                request.cookies.get("ds_messages", ""), "messages"
            )
        except BadSignature:
            pass

        scope_modifications = {}
        # Apply force_https_urls, if set
        if (
            self.ds.setting("force_https_urls")
            and scope["type"] == "http"
            and scope.get("scheme") != "https"
        ):
            scope_modifications["scheme"] = "https"
        # Handle authentication
        default_actor = scope.get("actor") or None
        actor = None
        token_error = None
        results = pm.hook.actor_from_request(datasette=self.ds, request=request)
        for result in results:
            try:
                result = await await_me_maybe(result)
            except TokenInvalid as ex:
                # A presented token was recognized but rejected - fail the
                # request with a 401 even if another credential is valid,
                # but keep awaiting the remaining coroutines first
                if token_error is None:
                    token_error = ex
                continue
            if result and actor is None:
                actor = result
                # Don't break — we must await all coroutines to avoid
                # "coroutine was never awaited" warnings
        if token_error is not None:
            return await self.handle_401(request, send, token_error)
        scope_modifications["actor"] = actor or default_actor
        scope = dict(scope, **scope_modifications)
        request.scope = scope
        # The request actor can differ from the actors checked by the view.
        if request.actor:
            activity.actor_id = request.actor.get("id")
            if request.actor.get("token"):
                activity.token_actor = request.actor

        if pm.hook.request_permission_checks.get_hookimpls():
            recording.hook_actor = request.actor
            recording.hook_checks = []
        try:
            if match is None:
                return await self.handle_404(request, send)

            # Now the route is known, add it to the request span
            span = request_span(scope)
            if span is not None:
                route = match.re.pattern
                span.set_attribute(HTTP_ROUTE, route)
                span.update_name(f"{clamp_http_method(request.method)} {route}")

            request.scope = dict(scope, url_route={"kwargs": match.groupdict()})
            try:
                response = await view(request, send)
                if response:
                    self.ds._write_messages_to_response(request, response)
                    await response.asgi_send(send)
            except Exception as exception:
                # Once a response has started, let the server drop the
                # connection rather than sending a second response.
                if activity.status_code is not None:
                    raise
                if isinstance(exception, NotFound):
                    return await self.handle_404(request, send, exception)
                if isinstance(exception, Forbidden):
                    for custom_response in pm.hook.forbidden(
                        datasette=self.ds, request=request, message=exception.args[0]
                    ):
                        custom_response = await await_me_maybe(custom_response)
                        assert (
                            custom_response
                        ), "Default forbidden() hook should have been called"
                        return await custom_response.asgi_send(send)
                return await self.handle_exception(request, send, exception)
        finally:
            checks = recording.hook_checks
            # Background tasks may still hold the context after the response.
            recording.hook_checks = None
            recording.hook_actor = None
            # Error handlers can send their own responses. A failed stream
            # can have a status code without ever sending the final chunk.
            if checks and activity.complete and activity.status_code is not None:
                await self._notify_permission_checks(
                    request, checks, activity.status_code
                )

    async def _notify_permission_checks(self, request, checks, status_code):
        # The response has already been sent. Log observer failures and
        # continue awaiting the other observers.
        try:
            results = pm.hook.request_permission_checks(
                datasette=self.ds,
                request=request,
                checks=tuple(checks),
                status_code=status_code,
            )
        except Exception:
            logger.exception("Error in request_permission_checks hook")
            return
        for result in results:
            try:
                await await_me_maybe(result)
            except Exception:
                logger.exception("Error in request_permission_checks hook")

    async def handle_401(self, request, send, exception):
        # A presented bearer token was recognized by a handler but rejected.
        # Bearer tokens are API credentials, so this is always JSON.
        headers = {"www-authenticate": 'Bearer error="invalid_token"'}
        self.ds.add_cors_headers(request, headers)
        response = Response.error([str(exception)], 401, headers=headers)
        await response.asgi_send(send)

    async def handle_404(self, request, send, exception=None):
        # If path contains % encoding, redirect to tilde encoding
        if "%" in request.path:
            # Try the same path but with "%" replaced by "~"
            # and "~" replaced with "~7E"
            # and "." replaced with "~2E"
            new_path = (
                request.path.replace("~", "~7E").replace("%", "~").replace(".", "~2E")
            )
            # Some clients percent-encode the ":" and "$" that mark a typed
            # value in a row path, such as i:345 or $empty. Those must stay as
            # markers and not turn into the tilde-encoded text ~3A and ~24.
            new_path = re.sub("~3A", ":", new_path, flags=re.IGNORECASE).replace(
                "~24", "$"
            )
            if request.query_string:
                new_path += f"?{request.query_string}"
            await asgi_send_redirect(send, new_path)
            return
        # If URL has a trailing slash, redirect to URL without it
        path = request.scope.get(
            "raw_path", request.scope["path"].encode("utf8")
        ).partition(b"?")[0]
        context = {}
        if path.endswith(b"/"):
            path = path.rstrip(b"/")
            if request.scope["query_string"]:
                path += b"?" + request.scope["query_string"]
            await asgi_send_redirect(send, path.decode("latin1"))
        else:
            # Is there a pages/* template matching this path?
            route_path = request.scope.get("route_path", request.scope["path"])
            # Jinja requires template names to use "/" even on Windows
            template_name = "pages" + route_path + ".html"
            # Build a list of pages/blah/{name}.html matching expressions
            environment = self.ds.get_jinja_environment(request)
            pattern_templates = [
                filepath
                for filepath in environment.list_templates()
                if "{" in filepath and filepath.startswith("pages/")
            ]
            page_routes = [
                (route_pattern_from_filepath(filepath[len("pages/") :]), filepath)
                for filepath in pattern_templates
            ]
            try:
                template = environment.select_template([template_name])
            except TemplateNotFound:
                template = None
            if template is None:
                # Try for a pages/blah/{name}.html template match
                for regex, wildcard_template in page_routes:
                    match = regex.match(route_path)
                    if match is not None:
                        context.update(match.groupdict())
                        template = wildcard_template
                        break

            if template:
                headers = {}
                status = [200]

                def custom_header(name, value):
                    headers[name] = value
                    return ""

                def custom_status(code):
                    status[0] = code
                    return ""

                def custom_redirect(location, code=302):
                    status[0] = code
                    headers["Location"] = location
                    return ""

                def raise_404(message=""):
                    raise NotFoundExplicit(message)

                context.update(
                    {
                        "custom_header": custom_header,
                        "custom_status": custom_status,
                        "custom_redirect": custom_redirect,
                        "raise_404": raise_404,
                    }
                )
                try:
                    body = await self.ds.render_template(
                        template,
                        context,
                        request=request,
                        view_name="page",
                    )
                except NotFoundExplicit as e:
                    await self.handle_exception(request, send, e)
                    return
                # Pull content-type out into separate parameter
                content_type = "text/html; charset=utf-8"
                matches = [k for k in headers if k.lower() == "content-type"]
                if matches:
                    content_type = headers[matches[0]]
                await asgi_send(
                    send,
                    body,
                    status=status[0],
                    headers=headers,
                    content_type=content_type,
                )
            else:
                await self.handle_exception(request, send, exception or NotFound("404"))

    async def handle_exception(self, request, send, exception):
        responses = []
        for hook in pm.hook.handle_exception(
            datasette=self.ds,
            request=request,
            exception=exception,
        ):
            response = await await_me_maybe(hook)
            if response is not None:
                responses.append(response)

        assert responses, "Default exception handler should have returned something"
        # Even if there are multiple responses use just the first one
        response = responses[0]
        await response.asgi_send(send)


_cleaner_task_str_re = re.compile(r"\S*site-packages/")


def _cleaner_task_str(task):
    s = str(task)
    # This has something like the following in it:
    # running at /Users/simonw/Dropbox/Development/datasette/venv-3.7.5/lib/python3.7/site-packages/uvicorn/main.py:361>
    # Clean up everything up to and including site-packages
    return _cleaner_task_str_re.sub("", s)


def wrap_view(view_fn_or_class, datasette):
    is_function = isinstance(view_fn_or_class, types.FunctionType)
    if is_function:
        return wrap_view_function(view_fn_or_class, datasette)
    else:
        if not isinstance(view_fn_or_class, type):
            raise ValueError("view_fn_or_class must be a function or a class")
        return wrap_view_class(view_fn_or_class, datasette)


def wrap_view_class(view_class, datasette):
    async def async_view_for_class(request, send):
        instance = view_class()
        if inspect.iscoroutinefunction(instance.__call__):
            return await async_call_with_supported_arguments(
                instance.__call__,
                scope=request.scope,
                receive=request.receive,
                send=send,
                request=request,
                datasette=datasette,
            )
        else:
            return call_with_supported_arguments(
                instance.__call__,
                scope=request.scope,
                receive=request.receive,
                send=send,
                request=request,
                datasette=datasette,
            )

    async_view_for_class.view_class = view_class
    return async_view_for_class


def wrap_view_function(view_fn, datasette):
    @functools.wraps(view_fn)
    async def async_view_fn(request, send):
        if inspect.iscoroutinefunction(view_fn):
            response = await async_call_with_supported_arguments(
                view_fn,
                scope=request.scope,
                receive=request.receive,
                send=send,
                request=request,
                datasette=datasette,
            )
        else:
            response = call_with_supported_arguments(
                view_fn,
                scope=request.scope,
                receive=request.receive,
                send=send,
                request=request,
                datasette=datasette,
            )
        if response is not None:
            return response

    return async_view_fn


def permanent_redirect(path, forward_query_string=False, forward_rest=False):
    def view(request, send):
        redirect_path = (
            path
            + (request.url_vars["rest"] if forward_rest else "")
            + (
                ("?" + request.query_string)
                if forward_query_string and request.query_string
                else ""
            )
        )
        route_path = request.scope.get("route_path")
        if route_path and request.path.endswith(route_path):
            redirect_path = request.path[: -len(route_path)] + redirect_path
        return Response.redirect(redirect_path, status=301)

    return wrap_view(view, datasette=None)


_curly_re = re.compile(r"({.*?})")


def route_pattern_from_filepath(filepath):
    # Drop the ".html" suffix
    filepath = filepath.removesuffix(".html")
    re_bits = ["/"]
    for bit in _curly_re.split(filepath):
        if _curly_re.match(bit):
            re_bits.append(f"(?P<{bit[1:-1]}>[^/]*)")
        else:
            re_bits.append(re.escape(bit))
    return re.compile("^" + "".join(re_bits) + "$")


class NotFoundExplicit(NotFound):
    pass


class DatasetteClient:
    """Internal HTTP client for making requests to a Datasette instance.

    Used for testing and for internal operations that need to make HTTP requests
    to the Datasette app without going through an actual HTTP server.
    """

    def __init__(self, ds):
        self.ds = ds

    @property
    def app(self):
        return self.ds.app()

    def actor_cookie(self, actor):
        # Utility method, mainly for tests
        return self.ds.sign({"a": actor}, "actor")

    def _fix(self, path, avoid_path_rewrites=False):
        if not isinstance(path, PrefixedUrlString) and not avoid_path_rewrites:
            path = self.ds.urls.path(path)
        if path.startswith("/"):
            path = f"http://localhost{path}"
        return path

    def _apply_actor(self, kwargs):
        """If ``actor=`` was supplied, convert it into a signed ds_actor cookie."""
        actor = kwargs.pop("actor", None)
        if actor is None:
            return
        cookies = dict(kwargs.get("cookies") or {})
        if "ds_actor" in cookies:
            raise TypeError("Cannot pass both actor= and a ds_actor cookie")
        cookies["ds_actor"] = self.actor_cookie(actor)
        kwargs["cookies"] = cookies

    async def _request(self, method, path, *, skip_permission_checks=False, **kwargs):
        from datasette.permissions import SkipPermissions

        self._apply_actor(kwargs)
        with _DatasetteClientContext():
            if skip_permission_checks:
                with SkipPermissions():
                    async with httpx2.AsyncClient(
                        transport=httpx2.ASGITransport(app=self.app),
                        cookies=kwargs.pop("cookies", None),
                    ) as client:
                        return await getattr(client, method)(self._fix(path), **kwargs)
            else:
                async with httpx2.AsyncClient(
                    transport=httpx2.ASGITransport(app=self.app),
                    cookies=kwargs.pop("cookies", None),
                ) as client:
                    return await getattr(client, method)(self._fix(path), **kwargs)

    async def get(self, path, *, skip_permission_checks=False, **kwargs):
        return await self._request(
            "get", path, skip_permission_checks=skip_permission_checks, **kwargs
        )

    async def options(self, path, *, skip_permission_checks=False, **kwargs):
        return await self._request(
            "options", path, skip_permission_checks=skip_permission_checks, **kwargs
        )

    async def head(self, path, *, skip_permission_checks=False, **kwargs):
        return await self._request(
            "head", path, skip_permission_checks=skip_permission_checks, **kwargs
        )

    async def post(self, path, *, skip_permission_checks=False, **kwargs):
        return await self._request(
            "post", path, skip_permission_checks=skip_permission_checks, **kwargs
        )

    async def put(self, path, *, skip_permission_checks=False, **kwargs):
        return await self._request(
            "put", path, skip_permission_checks=skip_permission_checks, **kwargs
        )

    async def patch(self, path, *, skip_permission_checks=False, **kwargs):
        return await self._request(
            "patch", path, skip_permission_checks=skip_permission_checks, **kwargs
        )

    async def delete(self, path, *, skip_permission_checks=False, **kwargs):
        return await self._request(
            "delete", path, skip_permission_checks=skip_permission_checks, **kwargs
        )

    async def request(self, method, path, *, skip_permission_checks=False, **kwargs):
        """Make an HTTP request with the specified method.

        Args:
            method: HTTP method (e.g., "GET", "POST", "PUT")
            path: The path to request
            skip_permission_checks: If True, bypass all permission checks for this request
            **kwargs: Additional arguments to pass to httpx2

        Returns:
            httpx2.Response: The response from the request
        """
        from datasette.permissions import SkipPermissions

        avoid_path_rewrites = kwargs.pop("avoid_path_rewrites", None)
        self._apply_actor(kwargs)
        with _DatasetteClientContext():
            if skip_permission_checks:
                with SkipPermissions():
                    async with httpx2.AsyncClient(
                        transport=httpx2.ASGITransport(app=self.app),
                        cookies=kwargs.pop("cookies", None),
                    ) as client:
                        return await client.request(
                            method, self._fix(path, avoid_path_rewrites), **kwargs
                        )
            else:
                async with httpx2.AsyncClient(
                    transport=httpx2.ASGITransport(app=self.app),
                    cookies=kwargs.pop("cookies", None),
                ) as client:
                    return await client.request(
                        method, self._fix(path, avoid_path_rewrites), **kwargs
                    )
