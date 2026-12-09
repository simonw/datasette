import datetime
import json
import logging
import secrets
import urllib
from collections.abc import Callable
from dataclasses import dataclass, field

from datasette.events import CreateTokenEvent, LoginEvent, LogoutEvent
from datasette.jump import JumpSQL, namespace_sql_params
from datasette.plugins import pm
from datasette.resources import DatabaseResource, QueryResource, TableResource
from datasette.tokens import create_token_forbidden_reason
from datasette.utils import (
    UNSTABLE_API_MESSAGE,
    actor_matches_allow,
    add_cors_headers,
    await_me_maybe,
    error_body,
    escape_sqlite,
    parse_size_limit,
    path_from_row_pks,
    tilde_decode,
    tilde_encode,
    untyped_columns,
)
from datasette.utils.asgi import Forbidden, Response

from . import Context, alternate_url_json_field, select_templates_field
from .base import BaseView, View

logger = logging.getLogger(__name__)


def _resource_path(parent, child):
    if parent is None:
        return "/"
    if child is None:
        return f"/{parent}"
    return f"/{parent}/{child}"


@dataclass
class JsonDataContext(Context):
    "The pages that display JSON describing the instance, such as ``/-/versions``, ``/-/plugins``, ``/-/settings``, ``/-/config``, ``/-/databases``, ``/-/threads`` and ``/-/actor``. ``/-/actions`` uses the same variables with the ``debug_actions.html`` template."

    documented_template = "show_json.html"
    documented_title = "JSON data pages"

    filename: str = field(
        metadata={
            "help": "Name of the JSON file for this page, such as ``versions.json``, used as the page title"
        }
    )
    data: dict | list = field(
        metadata={"help": "The data for this page, as returned by its JSON API"}
    )
    data_json: str = field(metadata={"help": "That data as a string of indented JSON"})
    has_debug_permission: bool = field(
        metadata={
            "help": "True if this page requires the ``permissions-debug`` permission, in which case links to the other permission debugging tools are shown"
        }
    )
    select_templates: list[str] = select_templates_field()
    alternate_url_json: str = alternate_url_json_field()


class JsonDataView(BaseView):
    name = "json_data"
    template = "show_json.html"  # Can be overridden in subclasses

    def __init__(
        self,
        datasette,
        filename,
        data_callback,
        needs_request=False,
        permission="view-instance",
        template=None,
    ):
        self.ds = datasette
        self.filename = filename
        self.data_callback = data_callback
        self.needs_request = needs_request
        self.permission = permission
        if template is not None:
            self.template = template

    async def get(self, request):
        if self.permission:
            await self.ds.ensure_permission(action=self.permission, actor=request.actor)
        if self.needs_request:
            data = await await_me_maybe(self.data_callback(request))
        else:
            data = await await_me_maybe(self.data_callback())

        # Return JSON or HTML depending on format parameter
        as_format = request.url_vars.get("format")
        if as_format:
            headers = {}
            if self.ds.cors:
                add_cors_headers(headers)
            if isinstance(data, dict):
                data = {"ok": True, **data}
            return Response.json(data, headers=headers)
        else:
            return await self.render(
                [self.template],
                request=request,
                context=JsonDataContext(
                    filename=self.filename,
                    data=data,
                    data_json=json.dumps(data, indent=2, default=repr),
                    has_debug_permission=self.permission == "permissions-debug",
                ),
            )


class PatternPortfolioView(View):
    async def get(self, request, datasette):
        await datasette.ensure_permission(action="view-instance", actor=request.actor)
        return Response.html(
            await datasette.render_template(
                (
                    "patterns_menus.html"
                    if request.url_vars.get("pattern") == "menus"
                    else "patterns.html"
                ),
                request=request,
                view_name="patterns",
            )
        )


@dataclass
class AutocompleteDebugContext(Context):
    "A tool for trying out the autocomplete for the rows of a table, at ``/-/debug/autocomplete``."

    documented_template = "debug_autocomplete.html"
    stable = False

    database_name: str | None = field(
        metadata={"help": "Name of the database from ``?database=``, or None"}
    )
    table_name: str | None = field(
        metadata={"help": "Name of the table from ``?table=``, or None"}
    )
    error: str | None = field(
        default=None,
        metadata={
            "help": "Error message if the database or table could not be found, otherwise None"
        },
    )
    autocomplete_url: str | None = field(
        default=None,
        metadata={
            "help": "URL of the autocomplete API for the table, or None if no table has been selected"
        },
    )
    label_column: str | None = field(
        default=None,
        metadata={
            "help": "The label column for the table, which autocomplete searches against, or None"
        },
    )
    suggestions: list[dict] = field(
        default_factory=list,
        metadata={
            "help": "Up to five tables with a label column to try, shown if no table has been selected. Each has ``database``, ``table``, ``label_column`` and ``url`` keys"
        },
    )
    scanned: int = field(
        default=0,
        metadata={"help": "Number of tables examined while looking for suggestions"},
    )
    reached_scan_limit: bool = field(
        default=False,
        metadata={
            "help": "True if the search for suggestions stopped because it reached its limit of 100 tables"
        },
    )
    select_templates: list[str] = select_templates_field()


class AutocompleteDebugView(BaseView):
    name = "autocomplete_debug"
    has_json_alternate = False

    async def _suggested_tables(self, request):
        scanned = 0
        reached_scan_limit = False
        suggestions = []
        for database_name, db in self.ds.databases.items():
            if scanned >= 100 or len(suggestions) >= 5:
                break
            remaining = 100 - scanned
            results = await db.execute(
                "select name from sqlite_master where type = 'table' order by name limit ?",
                [remaining],
            )
            for row in results.rows:
                table_name = row["name"]
                scanned += 1
                if scanned >= 100:
                    reached_scan_limit = True
                visible, _ = await self.ds.check_visibility(
                    request.actor,
                    action="view-table",
                    resource=TableResource(database=database_name, table=table_name),
                )
                if not visible:
                    if scanned >= 100:
                        break
                    continue
                label = await db.table_label(table_name)
                label_column = label.spec if label else None
                if label_column:
                    suggestions.append(
                        {
                            "database": database_name,
                            "table": table_name,
                            "label_column": label_column,
                            "url": self.ds.urls.path(
                                "-/debug/autocomplete?"
                                + urllib.parse.urlencode(
                                    {
                                        "database": database_name,
                                        "table": table_name,
                                    }
                                )
                            ),
                        }
                    )
                    if len(suggestions) >= 5:
                        break
                if scanned >= 100:
                    break
        return suggestions, scanned, reached_scan_limit

    async def get(self, request):
        await self.ds.ensure_permission(action="view-instance", actor=request.actor)
        database_name = request.args.get("database")
        table_name = request.args.get("table")
        context = {
            "database_name": database_name,
            "table_name": table_name,
        }

        if database_name or table_name:
            if not database_name or not table_name:
                context["error"] = "Both database and table are required."
            elif database_name not in self.ds.databases:
                context["error"] = "Database not found."
            else:
                db = self.ds.databases[database_name]
                if not await db.table_exists(table_name):
                    context["error"] = "Table not found."
                else:
                    await self.ds.ensure_permission(
                        action="view-table",
                        resource=TableResource(
                            database=database_name,
                            table=table_name,
                        ),
                        actor=request.actor,
                    )
                    label = await db.table_label(table_name)
                    context.update(
                        {
                            "autocomplete_url": f"{self.ds.urls.table(database_name, table_name)}/-/autocomplete",
                            "label_column": label.spec if label else None,
                        }
                    )
        else:
            suggestions, scanned, reached_scan_limit = await self._suggested_tables(
                request
            )
            context.update(
                {
                    "suggestions": suggestions,
                    "scanned": scanned,
                    "reached_scan_limit": reached_scan_limit,
                }
            )

        return await self.render(
            ["debug_autocomplete.html"], request, AutocompleteDebugContext(**context)
        )


class AuthTokenView(BaseView):
    name = "auth_token"
    has_json_alternate = False

    async def get(self, request):
        # If already signed in as root, redirect
        if request.actor and request.actor.get("id") == "root":
            return Response.redirect(self.ds.urls.instance())
        token = request.args.get("token") or ""
        if not self.ds._root_token:
            raise Forbidden("Root token has already been used")
        if secrets.compare_digest(token, self.ds._root_token):
            self.ds._root_token = None
            response = Response.redirect(self.ds.urls.instance())
            root_actor = {"id": "root"}
            self.ds.set_actor_cookie(response, root_actor)
            await self.ds.track_event(LoginEvent(actor=root_actor))
            return response
        else:
            raise Forbidden("Invalid token")


@dataclass
class LogoutContext(Context):
    "The page asking the actor to confirm that they want to log out, at ``/-/logout``. It has no variables of its own - the actor is the ``actor`` variable available on every page."

    documented_template = "logout.html"

    select_templates: list[str] = select_templates_field()


class LogoutView(BaseView):
    name = "logout"
    has_json_alternate = False

    async def get(self, request):
        if not request.actor:
            return Response.redirect(self.ds.urls.instance())
        return await self.render(["logout.html"], request, LogoutContext())

    async def post(self, request):
        response = Response.redirect(self.ds.urls.instance())
        self.ds.delete_actor_cookie(response)
        self.ds.add_message(request, "You are now logged out", self.ds.WARNING)
        await self.ds.track_event(LogoutEvent(actor=request.actor))
        return response


@dataclass
class PermissionsDebugContext(Context):
    "The permissions playground at ``/-/permissions``, which lists recent permission checks and has a form for testing a permission check against any actor."

    documented_template = "debug_permissions_playground.html"
    stable = False

    permission_checks: list = field(
        metadata={
            "help": "Recent permission checks, most recent first. Each has ``when``, ``actor``, ``action``, ``parent``, ``child`` and ``result`` attributes. ``result`` is None if no rule had an opinion"
        }
    )
    filter: str = field(
        metadata={
            "help": "Which checks are listed, from ``?filter=``: ``all``, ``exclude-yours`` or ``only-yours``"
        }
    )
    permissions: list[dict] = field(
        metadata={
            "help": "Every registered action, each with ``name``, ``abbr``, ``description``, ``takes_parent`` and ``takes_child`` keys"
        }
    )
    has_debug_permission: bool = field(
        metadata={
            "help": "True if the actor has the ``permissions-debug`` permission, in which case links to the other permission debugging tools are shown"
        }
    )
    select_templates: list[str] = select_templates_field()


class PermissionsDebugView(BaseView):
    name = "permissions_debug"
    has_json_alternate = False

    async def get(self, request):
        await self.ds.ensure_permission(action="view-instance", actor=request.actor)
        await self.ds.ensure_permission(action="permissions-debug", actor=request.actor)
        filter_ = request.args.get("filter") or "all"
        permission_checks = list(reversed(self.ds._permission_checks))
        if filter_ == "exclude-yours":
            permission_checks = [
                check
                for check in permission_checks
                if (check.actor or {}).get("id") != request.actor["id"]
            ]
        elif filter_ == "only-yours":
            permission_checks = [
                check
                for check in permission_checks
                if (check.actor or {}).get("id") == request.actor["id"]
            ]
        return await self.render(
            ["debug_permissions_playground.html"],
            request,
            PermissionsDebugContext(
                # A list, so checks performed while the template renders
                # do not change it
                permission_checks=permission_checks,
                filter=filter_,
                has_debug_permission=True,
                permissions=[
                    {
                        "name": p.name,
                        "abbr": p.abbr,
                        "description": p.description,
                        "takes_parent": p.takes_parent,
                        "takes_child": p.takes_child,
                    }
                    for p in self.ds.actions.values()
                ],
            ),
        )

    async def post(self, request):
        await self.ds.ensure_permission(action="view-instance", actor=request.actor)
        await self.ds.ensure_permission(action="permissions-debug", actor=request.actor)
        form = await request.form()
        actor = json.loads(form["actor"])
        permission = form["permission"]
        parent = form.get("resource_1") or None
        child = form.get("resource_2") or None

        response, status = await _check_permission_for_actor(
            self.ds, permission, parent, child, actor
        )
        if response.get("ok"):
            response = {
                "ok": True,
                "unstable": UNSTABLE_API_MESSAGE,
                **response,
            }
        return Response.json(response, status=status)


@dataclass
class AllowedResourcesContext(Context):
    "A tool for listing the resources the current actor can access for a given action, at ``/-/allowed``."

    documented_template = "debug_allowed.html"
    stable = False

    supported_actions: list[str] = field(
        metadata={
            "help": "Names of every registered action, with the most commonly used ones first"
        }
    )
    has_debug_permission: bool = field(
        metadata={
            "help": "True if the actor has the ``permissions-debug`` permission, in which case links to the other permission debugging tools are shown"
        }
    )
    select_templates: list[str] = select_templates_field()


class AllowedResourcesView(BaseView):
    name = "allowed"
    has_json_alternate = False

    async def get(self, request):
        await self.ds.ensure_permission(action="view-instance", actor=request.actor)
        await self.ds.refresh_schemas()

        # Check if user has permissions-debug (to show sensitive fields)
        has_debug_permission = await self.ds.allowed(
            action="permissions-debug", actor=request.actor
        )

        # Check if this is a request for JSON (has .json extension)
        as_format = request.url_vars.get("format")

        if not as_format:
            # Render the HTML form (even if query parameters are present)
            # Put most common/interesting actions first
            priority_actions = [
                "view-instance",
                "view-database",
                "view-table",
                "view-query",
                "execute-sql",
                "insert-row",
                "update-row",
                "delete-row",
            ]
            actions = list(self.ds.actions.keys())
            # Priority actions first (in order), then remaining alphabetically
            sorted_actions = [a for a in priority_actions if a in actions]
            sorted_actions.extend(
                sorted(a for a in actions if a not in priority_actions)
            )

            return await self.render(
                ["debug_allowed.html"],
                request,
                AllowedResourcesContext(
                    supported_actions=sorted_actions,
                    has_debug_permission=has_debug_permission,
                ),
            )

        payload, status = await self._allowed_payload(request, has_debug_permission)
        headers = {}
        if self.ds.cors:
            add_cors_headers(headers)
        return Response.json(payload, status=status, headers=headers)

    async def _allowed_payload(self, request, has_debug_permission):
        action = request.args.get("action")
        if not action:
            return error_body("action parameter is required", 400), 400
        if action not in self.ds.actions:
            return error_body(f"Unknown action: {action}", 404), 404

        actor = request.actor if isinstance(request.actor, dict) else None
        actor_id = actor.get("id") if actor else None
        parent_filter = request.args.get("parent")
        child_filter = request.args.get("child")
        if child_filter and not parent_filter:
            return (
                error_body("parent must be provided when child is specified", 400),
                400,
            )

        try:
            page = int(request.args.get("_page", "1"))
            if page < 1:
                raise ValueError
        except ValueError:
            return error_body("_page must be a positive integer", 400), 400
        try:
            page_size = parse_size_limit(
                request.args.get("_size"), default=50, maximum=200
            )
        except ValueError as ex:
            return error_body(str(ex), 400), 400
        offset = (page - 1) * page_size

        # Use the simplified allowed_resources method
        # Collect all resources with optional reasons for debugging
        try:
            allowed_rows = []
            result = await self.ds.allowed_resources(
                action=action,
                actor=actor,
                parent=parent_filter,
                include_reasons=has_debug_permission,
            )
            async for resource in result.all():
                parent_val = resource.parent
                child_val = resource.child

                # Build resource path
                if parent_val is None:
                    resource_path = "/"
                elif child_val is None:
                    resource_path = f"/{parent_val}"
                else:
                    resource_path = f"/{parent_val}/{child_val}"

                row = {
                    "parent": parent_val,
                    "child": child_val,
                    "resource": resource_path,
                }

                # Add reason if we have it (from include_reasons=True)
                if has_debug_permission and hasattr(resource, "reasons"):
                    row["reason"] = resource.reasons

                allowed_rows.append(row)
        except Exception:  # noqa: BLE001
            # Returns empty results if the catalog tables don't exist yet, but
            # also swallows the AttributeError raised for instance-level actions
            # such as view-instance, which have no resource_class.
            # TODO: handle that case explicitly and narrow this to sqlite3.Error
            return (
                {
                    "ok": True,
                    "action": action,
                    "actor_id": actor_id,
                    "page": page,
                    "page_size": page_size,
                    "total": 0,
                    "items": [],
                },
                200,
            )

        # Apply child filter if specified
        if child_filter is not None:
            allowed_rows = [row for row in allowed_rows if row["child"] == child_filter]

        # Pagination
        total = len(allowed_rows)
        paged_rows = allowed_rows[offset : offset + page_size]

        # Items are already in the right format
        items = paged_rows

        def build_page_url(page_number):
            pairs = []
            for key in request.args:
                if key in {"_page", "_size"}:
                    continue
                for value in request.args.getlist(key):
                    pairs.append((key, value))
            pairs.append(("_page", str(page_number)))
            pairs.append(("_size", str(page_size)))
            query = urllib.parse.urlencode(pairs)
            return f"{request.path}?{query}"

        response = {
            "ok": True,
            "action": action,
            "actor_id": actor_id,
            "page": page,
            "page_size": page_size,
            "total": total,
            "items": items,
        }

        if total > offset + page_size:
            response["next_url"] = build_page_url(page + 1)
        if page > 1:
            response["previous_url"] = build_page_url(page - 1)

        return response, 200


@dataclass
class PermissionRulesContext(Context):
    "A tool for viewing the permission rules that apply to the current actor for a given action, at ``/-/rules``."

    documented_template = "debug_rules.html"
    stable = False

    sorted_actions: list[str] = field(
        metadata={"help": "Names of every registered action, in alphabetical order"}
    )
    has_debug_permission: bool = field(
        metadata={
            "help": "True if the actor has the ``permissions-debug`` permission, in which case links to the other permission debugging tools are shown"
        }
    )
    select_templates: list[str] = select_templates_field()


class PermissionRulesView(BaseView):
    name = "permission_rules"
    has_json_alternate = False

    async def get(self, request):
        await self.ds.ensure_permission(action="view-instance", actor=request.actor)
        await self.ds.ensure_permission(action="permissions-debug", actor=request.actor)

        # Check if this is a request for JSON (has .json extension)
        as_format = request.url_vars.get("format")

        if not as_format:
            # Render the HTML form (even if query parameters are present)
            return await self.render(
                ["debug_rules.html"],
                request,
                PermissionRulesContext(
                    sorted_actions=sorted(self.ds.actions.keys()),
                    has_debug_permission=True,
                ),
            )

        # JSON API - action parameter is required
        action = request.args.get("action")
        if not action:
            return Response.error("action parameter is required", 400)
        if action not in self.ds.actions:
            return Response.error(f"Unknown action: {action}", 404)

        actor = request.actor if isinstance(request.actor, dict) else None

        try:
            page = int(request.args.get("_page", "1"))
            if page < 1:
                raise ValueError
        except ValueError:
            return Response.error("_page must be a positive integer", 400)
        try:
            page_size = parse_size_limit(
                request.args.get("_size"), default=50, maximum=200
            )
        except ValueError as ex:
            return Response.error(str(ex), 400)
        offset = (page - 1) * page_size

        from datasette.utils.actions_sql import build_permission_rules_sql

        union_sql, union_params, _restriction_sqls = await build_permission_rules_sql(
            self.ds, actor, action
        )
        await self.ds.refresh_schemas()
        db = self.ds.get_internal_database()

        count_query = f"""
        WITH rules AS (
            {union_sql}
        )
        SELECT COUNT(*) AS count
        FROM rules
        """
        count_row = (await db.execute(count_query, union_params)).first()
        total = count_row["count"] if count_row else 0

        data_query = f"""
        WITH rules AS (
            {union_sql}
        )
        SELECT parent, child, allow, reason, source_plugin
        FROM rules
        ORDER BY allow DESC, (parent IS NOT NULL), parent, child
        LIMIT :limit OFFSET :offset
        """
        params = {**union_params, "limit": page_size, "offset": offset}
        rows = await db.execute(data_query, params)

        items = []
        for row in rows:
            parent = row["parent"]
            child = row["child"]
            items.append(
                {
                    "parent": parent,
                    "child": child,
                    "resource": _resource_path(parent, child),
                    "allow": row["allow"],
                    "reason": row["reason"],
                    "source_plugin": row["source_plugin"],
                }
            )

        def build_page_url(page_number):
            pairs = []
            for key in request.args:
                if key in {"_page", "_size"}:
                    continue
                for value in request.args.getlist(key):
                    pairs.append((key, value))
            pairs.append(("_page", str(page_number)))
            pairs.append(("_size", str(page_size)))
            query = urllib.parse.urlencode(pairs)
            return f"{request.path}?{query}"

        response = {
            "ok": True,
            "action": action,
            "actor_id": (actor or {}).get("id") if actor else None,
            "page": page,
            "page_size": page_size,
            "total": total,
            "items": items,
        }

        if total > offset + page_size:
            response["next_url"] = build_page_url(page + 1)
        if page > 1:
            response["previous_url"] = build_page_url(page - 1)

        headers = {}
        if self.ds.cors:
            add_cors_headers(headers)
        return Response.json(response, headers=headers)


async def _check_permission_for_actor(ds, action, parent, child, actor):
    """Shared logic for checking and explaining a permission decision."""
    if action not in ds.actions:
        return error_body(f"Unknown action: {action}", 404), 404

    if child and not parent:
        return error_body("parent is required when child is provided", 400), 400

    # Use the action's properties to create the appropriate resource object
    action_obj = ds.actions.get(action)
    if not action_obj:
        return error_body(f"Unknown action: {action}", 400), 400

    # Global actions (no resource_class) don't have a resource
    if action_obj.resource_class is None:
        resource_obj = None
    elif action_obj.takes_parent and action_obj.takes_child:
        # Child-level resource (e.g., TableResource, QueryResource). The child
        # argument is named differently per resource class (table, query, ...),
        # so pass positionally - https://github.com/simonw/datasette/issues/2756
        resource_obj = action_obj.resource_class(parent, child)
    elif action_obj.takes_parent:
        # Parent-level resource (e.g., DatabaseResource)
        resource_obj = action_obj.resource_class(parent)
    else:
        # This shouldn't happen given validation in Action.__post_init__
        return error_body(f"Invalid action configuration: {action}", 500), 500

    allowed = await ds.allowed(action=action, resource=resource_obj, actor=actor)

    from datasette.utils.actions_sql import explain_permission_for_resource

    explanation = await explain_permission_for_resource(
        datasette=ds,
        actor=actor,
        action=action,
        parent=parent,
        child=child,
    )

    response = {
        "ok": True,
        "unstable": UNSTABLE_API_MESSAGE,
        "action": action,
        "allowed": bool(allowed),
        "actor": actor,
        "resource": {
            "parent": parent,
            "child": child,
            "path": _resource_path(parent, child),
        },
        "explanation": explanation,
    }

    if actor and "id" in actor:
        response["actor_id"] = actor["id"]

    return response, 200


@dataclass
class PermissionCheckContext(Context):
    "A tool for testing whether an actor can perform an action against a resource, with an explanation of the result, at ``/-/check``."

    documented_template = "debug_check.html"
    stable = False

    actions: list[dict] = field(
        metadata={
            "help": "Every registered action in alphabetical order, each with ``name``, ``description``, ``takes_parent``, ``takes_child`` and ``also_requires`` keys"
        }
    )
    actor_json: str = field(
        metadata={
            "help": "JSON for the actor to test, from ``?actor=`` or otherwise the current actor"
        }
    )
    has_debug_permission: bool = field(
        metadata={
            "help": "True if the actor has the ``permissions-debug`` permission, in which case links to the other permission debugging tools are shown"
        }
    )
    select_templates: list[str] = select_templates_field()


class PermissionCheckView(BaseView):
    name = "permission_check"
    has_json_alternate = False

    async def get(self, request):
        await self.ds.ensure_permission(action="permissions-debug", actor=request.actor)
        as_format = request.url_vars.get("format")

        if not as_format:
            actions = [
                {
                    "name": action.name,
                    "description": action.description,
                    "takes_parent": action.takes_parent,
                    "takes_child": action.takes_child,
                    "also_requires": action.also_requires,
                }
                for action in sorted(
                    self.ds.actions.values(), key=lambda action: action.name
                )
            ]
            return await self.render(
                ["debug_check.html"],
                request,
                PermissionCheckContext(
                    actions=actions,
                    actor_json=request.args.get("actor")
                    or json.dumps(request.actor, indent=2),
                    has_debug_permission=True,
                ),
            )

        # JSON API - action parameter is required
        action = request.args.get("action")
        if not action:
            return Response.error("action parameter is required", 400)

        parent = request.args.get("parent")
        child = request.args.get("child")
        actor = request.actor
        actor_json = request.args.get("actor")
        if actor_json is not None:
            try:
                actor = json.loads(actor_json)
            except json.JSONDecodeError as ex:
                return Response.error(f"Invalid actor JSON: {ex}", 400)
            if actor is not None and not isinstance(actor, dict):
                return Response.error("actor must be a JSON object or null", 400)

        response, status = await _check_permission_for_actor(
            self.ds, action, parent, child, actor
        )
        return Response.json(response, status=status)


@dataclass
class AllowDebugContext(Context):
    "A tool for testing an actor against an ``allow`` block, at ``/-/allow-debug``."

    documented_template = "allow_debug.html"
    stable = False

    actor_input: str = field(
        metadata={"help": "JSON for the actor to test, from ``?actor=``"}
    )
    allow_input: str = field(
        metadata={"help": "JSON for the allow block to test, from ``?allow=``"}
    )
    result: str | None = field(
        metadata={
            "help": '``"True"`` if the actor matches the allow block, ``"False"`` if it does not, or None if either input was not valid JSON'
        }
    )
    error: str = field(
        metadata={
            "help": "Error messages for input that was not valid JSON, or an empty string"
        }
    )
    has_debug_permission: bool = field(
        metadata={
            "help": "True if the actor has the ``permissions-debug`` permission, in which case links to the other permission debugging tools are shown"
        }
    )
    select_templates: list[str] = select_templates_field()


class AllowDebugView(BaseView):
    name = "allow_debug"
    has_json_alternate = False

    async def get(self, request):
        errors = []
        actor_input = request.args.get("actor") or '{"id": "root"}'
        try:
            actor = json.loads(actor_input)
            actor_input = json.dumps(actor, indent=4)
        except json.decoder.JSONDecodeError as ex:
            errors.append(f"Actor JSON error: {ex}")
        allow_input = request.args.get("allow") or '{"id": "*"}'
        try:
            allow = json.loads(allow_input)
            allow_input = json.dumps(allow, indent=4)
        except json.decoder.JSONDecodeError as ex:
            errors.append(f"Allow JSON error: {ex}")

        result = None
        if not errors:
            result = str(actor_matches_allow(actor, allow))

        return await self.render(
            ["allow_debug.html"],
            request,
            AllowDebugContext(
                result=result,
                error="\n\n".join(errors) if errors else "",
                actor_input=actor_input,
                allow_input=allow_input,
                has_debug_permission=await self.ds.allowed(
                    action="permissions-debug", actor=request.actor
                ),
            ),
        )


@dataclass
class MessagesDebugContext(Context):
    "A tool for setting a message to be shown on the next page, at ``/-/messages``. It has no variables of its own."

    documented_template = "messages_debug.html"
    stable = False

    select_templates: list[str] = select_templates_field()


class MessagesDebugView(BaseView):
    name = "messages_debug"
    has_json_alternate = False

    async def get(self, request):
        await self.ds.ensure_permission(action="view-instance", actor=request.actor)
        return await self.render(
            ["messages_debug.html"], request, MessagesDebugContext()
        )

    async def post(self, request):
        await self.ds.ensure_permission(action="view-instance", actor=request.actor)
        form = await request.form()
        message = form.get("message", "")
        message_type = form.get("message_type") or "INFO"
        assert message_type in ("INFO", "WARNING", "ERROR", "all")
        datasette = self.ds
        if message_type == "all":
            datasette.add_message(request, message, datasette.INFO)
            datasette.add_message(request, message, datasette.WARNING)
            datasette.add_message(request, message, datasette.ERROR)
        else:
            datasette.add_message(request, message, getattr(datasette, message_type))
        return Response.redirect(self.ds.urls.instance())


@dataclass
class CreateTokenContext(Context):
    "The form for creating an API token, at ``/-/create-token``."

    documented_template = "create_token.html"

    all_actions: list[str] = field(
        metadata={
            "help": "Names of every action, which the token can be restricted to across the whole instance"
        }
    )
    database_actions: list[str] = field(
        metadata={
            "help": "Names of the actions that can be restricted to a specific database"
        }
    )
    child_actions: list[str] = field(
        metadata={
            "help": "Names of the actions that can be restricted to a specific table or other resource in a database"
        }
    )
    database_with_tables: list[dict] = field(
        metadata={
            "help": "The databases the actor can see. Each has ``name``, ``encoded`` (the name encoded for use in a form field), ``tables`` and ``queries``, lists of dictionaries with ``name`` and ``encoded`` keys for the tables and stored queries the actor can see"
        }
    )
    actions: list[dict] = field(
        default_factory=list,
        metadata={
            "help": "Every action, as dictionaries with ``name``, ``description``, ``scope`` (the most specific thing the action can be restricted to: ``instance``, ``database``, ``table``, ``query``, or ``child`` for some other kind of resource inside a database) and ``also_requires`` (the name of another action this one needs, or None) keys"
        },
    )
    form: dict = field(
        default_factory=dict,
        metadata={
            "help": "The submitted form values, used to fill the form in again after an error"
        },
    )
    errors: list[str] = field(
        default_factory=list,
        metadata={"help": "Error messages from validating the submitted form"},
    )
    token: str | None = field(
        default=None,
        metadata={
            "help": "The token that was created, or None if the form has not been successfully submitted"
        },
    )
    token_bits: dict | None = field(
        default=None,
        metadata={
            "help": "The decoded contents of the token that was created, or None"
        },
    )
    token_expires: str | None = field(
        default=None,
        metadata={
            "help": "When the token that was created expires, as an ISO 8601 UTC timestamp, or None if it never expires"
        },
    )
    token_access: list[dict] | None = field(
        default=None,
        metadata={
            "help": "What the token that was created is restricted to, or None if it has every permission of the actor that created it. Each item has ``actions``, a list of action descriptions, and a ``label`` naming the database or ``database / table`` they apply to, or None if they apply everywhere"
        },
    )
    example_url: str | None = field(
        default=None,
        metadata={
            "help": "Absolute URL of the ``/-/actor.json`` page, for an example of using the token"
        },
    )
    select_templates: list[str] = select_templates_field()


def _action_scope(action):
    resource_class = action.resource_class
    if resource_class is None:
        return "instance"
    if resource_class is DatabaseResource:
        return "database"
    if resource_class is TableResource:
        return "table"
    if resource_class is QueryResource:
        return "query"
    # A plugin's own resource type: offer it where the matching core one is
    return (
        "database" if getattr(resource_class, "parent_class", None) is None else "child"
    )


class CreateTokenView(BaseView):
    name = "create_token"
    has_json_alternate = False

    def check_permission(self, request):
        reason = create_token_forbidden_reason(self.ds, request.actor)
        if reason:
            raise Forbidden(reason)

    async def shared(self, request):
        self.check_permission(request)
        # Databases, tables and stored queries the actor has permission to view
        db_page = await self.ds.allowed_resources("view-database", request.actor)
        allowed_databases = [r async for r in db_page.all()]

        table_page = await self.ds.allowed_resources("view-table", request.actor)
        allowed_tables = [r async for r in table_page.all()]

        query_page = await self.ds.allowed_resources("view-query", request.actor)
        allowed_queries = [r async for r in query_page.all()]

        def named(resources, database_name):
            return [
                {"name": r.child, "encoded": tilde_encode(r.child)}
                for r in resources
                if r.parent == database_name
            ]

        database_with_tables = []
        for db_resource in allowed_databases:
            database_name = db_resource.parent
            if database_name == "_memory":
                continue
            database_with_tables.append(
                {
                    "name": database_name,
                    "encoded": tilde_encode(database_name),
                    "tables": named(allowed_tables, database_name),
                    "queries": named(allowed_queries, database_name),
                }
            )
        return {
            "all_actions": list(self.ds.actions.keys()),
            "database_actions": [
                key for key, value in self.ds.actions.items() if value.takes_parent
            ],
            "child_actions": [
                key for key, value in self.ds.actions.items() if value.takes_child
            ],
            "database_with_tables": database_with_tables,
            "actions": [
                {
                    "name": action.name,
                    "description": action.description,
                    "scope": _action_scope(action),
                    "also_requires": action.also_requires,
                }
                for action in self.ds.actions.values()
            ],
        }

    async def get(self, request):
        self.check_permission(request)
        return await self.render(
            ["create_token.html"],
            request,
            CreateTokenContext(**await self.shared(request)),
        )

    def _describe_access(self, restrictions):
        def describe(names):
            descriptions = []
            for name in names:
                action = self.ds.actions.get(name)
                descriptions.append(
                    action.description if action and action.description else name
                )
            return descriptions

        access = []
        if restrictions.all:
            access.append({"label": None, "actions": describe(restrictions.all)})
        for database, names in restrictions.database.items():
            access.append({"label": database, "actions": describe(names)})
        for database, resources in restrictions.resource.items():
            for resource, names in resources.items():
                access.append(
                    {"label": f"{database} / {resource}", "actions": describe(names)}
                )
        return access

    async def post(self, request):
        self.check_permission(request)
        form = await request.form()
        errors = []
        expires_after = None
        # "expires" is "never" or "after". Forms without it set expire_type
        # only when the token should expire.
        if form.get("expires") != "never" and form.get("expire_type"):
            duration_string = (form.get("expire_duration") or "").strip()
            if (
                not duration_string
                or not duration_string.isdigit()
                or not int(duration_string) > 0
            ):
                errors.append("Invalid expire duration")
            else:
                unit = form["expire_type"]
                if unit == "minutes":
                    expires_after = int(duration_string) * 60
                elif unit == "hours":
                    expires_after = int(duration_string) * 60 * 60
                elif unit == "days":
                    expires_after = int(duration_string) * 60 * 60 * 24
                else:
                    errors.append("Invalid expire duration unit")

        # Are there any restrictions? "access" is "all" or "only". Forms
        # without it restrict the token if any actions are checked.
        from datasette.tokens import TokenRestrictions

        restrictions = TokenRestrictions()

        if form.get("access") != "all":
            for key in form:
                if key.startswith("all:") and key.count(":") == 1:
                    restrictions.allow_all(key.split(":")[1])
                elif key.startswith("database:") and key.count(":") == 2:
                    bits = key.split(":")
                    restrictions.allow_database(tilde_decode(bits[1]), bits[2])
                elif key.startswith("resource:") and key.count(":") == 3:
                    bits = key.split(":")
                    restrictions.allow_resource(
                        tilde_decode(bits[1]), tilde_decode(bits[2]), bits[3]
                    )
        has_restrictions = bool(
            restrictions.all or restrictions.database or restrictions.resource
        )
        if form.get("access") == "only" and not has_restrictions:
            # Without this the token would be able to do everything
            errors.append(
                "Choose at least one thing this token can do, or choose "
                '"Everything you can do"'
            )

        if errors:
            return await self.render(
                ["create_token.html"],
                request,
                CreateTokenContext(
                    **await self.shared(request),
                    errors=errors,
                    form={key: form.get(key) for key in form},
                ),
            )

        token = await self.ds.create_token(
            request.actor["id"],
            expires_after=expires_after,
            restrictions=restrictions,
            handler="signed",
        )
        token_bits = self.ds.unsign(token[len("dstok_") :], namespace="token")
        await self.ds.track_event(
            CreateTokenEvent(
                actor=request.actor,
                expires_after=expires_after,
                restrict_all=restrictions.all,
                restrict_database=restrictions.database,
                restrict_resource=restrictions.resource,
            )
        )
        token_expires = None
        if token_bits.get("d"):
            token_expires = (
                datetime.datetime.fromtimestamp(
                    token_bits["t"] + token_bits["d"], datetime.UTC
                )
                .replace(microsecond=0)
                .isoformat()
                .replace("+00:00", "Z")
            )
        return await self.render(
            ["create_token.html"],
            request,
            CreateTokenContext(
                **await self.shared(request),
                errors=errors,
                token=token,
                token_bits=token_bits,
                token_expires=token_expires,
                token_access=(
                    self._describe_access(restrictions) if has_restrictions else None
                ),
                example_url=self.ds.absolute_url(
                    request, self.ds.urls.path("/-/actor.json")
                ),
            ),
        )


@dataclass
class ApiExplorerContext(Context):
    "The API explorer, a tool for trying out the JSON API, at ``/-/api``."

    documented_template = "api_explorer.html"
    documented_title = "API explorer page"

    example_links: list[dict] = field(
        metadata={
            "help": "Example API calls for the databases and tables the actor can see. The write APIs are included whether or not the actor has permission to use them, but not for immutable databases. Each database has ``name``, ``links``, ``tables``, ``table_count`` and ``more_tables`` keys, and each table has ``name`` and ``links``. A link has ``label``, ``action`` (a shorter label that leaves out the name of the table, such as ``Insert``), ``method`` and ``path`` keys, plus ``json`` holding an example request body for write APIs. ``tables`` holds no more than the first ten tables of a database, and no more than fifty across the page: ``table_count`` is how many tables the actor can see in the database and ``more_tables`` is how many of them were left out. ``/-/api.json?database=...&table=...`` returns the links for any one table"
        }
    )
    api_path: Callable = field(
        metadata={
            "help": "Function that takes one of those links and returns the URL of the API explorer with the form filled in for it"
        }
    )
    actions: list[dict] = field(
        metadata={
            "help": "Every registered action, each with ``name``, ``abbr`` and ``description`` keys. Used to describe the restrictions of an API token that is pasted into the page"
        }
    )
    private: bool = field(
        metadata={"help": "True if anonymous users cannot view this instance"}
    )
    select_templates: list[str] = select_templates_field()


class ApiExplorerView(BaseView):
    name = "api_explorer"
    has_json_alternate = False

    # How many tables get example links in the page: for each database, and
    # in total. The rest are found with the search box, which fetches their
    # links from /-/api.json
    tables_per_database = 10
    tables_per_page = 50

    async def table_links(self, request, db, table):
        """
        Example API calls for one table, which the actor must be able to see.
        Every call is listed, whether or not the actor is allowed to make it:
        the page is documentation as well as a tool.
        """
        name = db.name
        links = [
            {
                "label": f"Get rows for {table}",
                "action": "Rows",
                "method": "GET",
                "path": self.ds.urls.table(name, table, format="json"),
            }
        ]
        # The write APIs can never work for an immutable database
        if not db.is_mutable:
            return links
        pks = await db.primary_keys(table)
        columns = await db.table_columns(table)
        links.extend(
            [
                {
                    "path": self.ds.urls.table(name, table) + "/-/insert",
                    "method": "POST",
                    "label": f"Insert rows into {table}",
                    "action": "Insert",
                    "json": {
                        "rows": [
                            {column: None for column in columns if column not in pks}
                        ]
                    },
                },
                {
                    "path": self.ds.urls.table(name, table) + "/-/upsert",
                    "method": "POST",
                    "label": f"Upsert rows into {table}",
                    "action": "Upsert",
                    "json": {
                        "rows": [
                            {
                                column: "<{}{}>".format(
                                    column,
                                    (
                                        " (primary key)"
                                        if column in (pks or ["rowid"])
                                        else ""
                                    ),
                                )
                                for column in ((["rowid"] if not pks else []) + columns)
                            }
                        ]
                    },
                },
            ]
        )
        links.append(await self.update_link(db, table))
        links.append(
            {
                "path": self.ds.urls.table(name, table) + "/-/drop",
                "label": f"Drop table {table}",
                "action": "Drop",
                "json": {"confirm": False},
                "method": "POST",
            }
        )
        return links

    async def update_link(self, db, table):
        """
        Example call that updates the first row of the table. The JSON holds
        the values the row already has, so sending it unchanged alters nothing.
        """
        pks = await db.primary_keys(table)
        use_rowid = not pks
        order_by = ", ".join(escape_sqlite(pk) for pk in pks) or "rowid"
        result = await db.execute(
            "select {}* from {} order by {} limit 1".format(
                "rowid, " if use_rowid else "",
                escape_sqlite(table),
                order_by,
            )
        )
        row = result.first()
        if row is None or any(row[pk] is None for pk in pks):
            # No row to use, so the path has a placeholder to replace
            row_path = "<row-id>"
            values = {
                column: None
                for column in await db.table_columns(table)
                if column not in pks
            }
            row_url = f"{self.ds.urls.table(db.name, table)}/{row_path}"
        else:
            typed_columns = untyped_columns(await db.table_column_details(table))
            row_path = path_from_row_pks(
                row, pks, use_rowid, typed_columns=typed_columns
            )
            values = {
                column: row[column]
                for column in list(row.keys())
                if column not in (pks or ["rowid"])
                and not isinstance(row[column], bytes)
            }
            row_url = self.ds.urls.row(db.name, table, row_path)
        return {
            "path": row_url + "/-/update",
            "method": "POST",
            "label": f"Update a row in {table}",
            "action": "Update",
            "json": {"update": values},
        }

    async def database_links(self, request, db):
        "Example API calls for a database, not counting those for its tables"
        name = db.name
        links = []
        if db.is_mutable:
            links.append(
                {
                    "path": self.ds.urls.database(name) + "/-/create",
                    "label": f"Create table in {name}",
                    "action": "Create table",
                    "json": {
                        "table": "new_table",
                        "columns": [
                            {"name": "id", "type": "integer"},
                            {"name": "name", "type": "text"},
                        ],
                        "pk": "id",
                    },
                    "method": "POST",
                }
            )
        return links

    async def visible_tables(self, request, db):
        "Names of the tables in this database that the actor can see"
        page = await self.ds.allowed_resources(
            "view-table", request.actor, parent=db.name
        )
        allowed = {resource.child async for resource in page.all()}
        return [table for table in await db.table_names() if table in allowed]

    async def database_visible(self, request, name):
        visible, _ = await self.ds.check_visibility(
            request.actor,
            action="view-database",
            resource=DatabaseResource(database=name),
        )
        return visible

    async def example_links(self, request):
        databases = []
        # Mutable databases first
        for name, db in sorted(
            self.ds.databases.items(), key=lambda item: not item[1].is_mutable
        ):
            if not await self.database_visible(request, name):
                continue
            table_names = await self.visible_tables(request, db)
            database_links = await self.database_links(request, db)
            if database_links or table_names:
                databases.append(
                    {
                        "name": name,
                        "links": database_links,
                        "table_names": table_names,
                        "table_count": len(table_names),
                    }
                )
        # Only the first few tables get their links worked out here
        remaining = self.tables_per_page
        for database in databases:
            db = self.ds.databases[database["name"]]
            shown = database.pop("table_names")[
                : min(self.tables_per_database, remaining)
            ]
            remaining -= len(shown)
            database["tables"] = [
                {"name": table, "links": await self.table_links(request, db, table)}
                for table in shown
            ]
            database["more_tables"] = database["table_count"] - len(shown)
        return databases

    async def examples_json(self, request):
        "Example links for one database or one of its tables, for the search box"
        name = request.args.get("database")
        table = request.args.get("table")

        def not_found(message):
            return Response.json({"ok": False, "error": message}, status=404)

        if not name:
            return Response.json(
                {"ok": True, "databases": await self.example_links(request)}
            )
        db = self.ds.databases.get(name)
        # A database the actor cannot see is reported the same way as one
        # that does not exist
        if db is None or not await self.database_visible(request, name):
            return not_found("Database not found")
        if table is None:
            return Response.json(
                {
                    "ok": True,
                    "database": name,
                    "links": await self.database_links(request, db),
                    "table_count": len(await self.visible_tables(request, db)),
                }
            )
        visible = await db.table_exists(table)
        if visible:
            visible, _ = await self.ds.check_visibility(
                request.actor,
                action="view-table",
                resource=TableResource(database=name, table=table),
            )
        if not visible:
            return not_found("Table not found")
        return Response.json(
            {
                "ok": True,
                "database": name,
                "table": table,
                "links": await self.table_links(request, db, table),
            }
        )

    async def get(self, request):
        visible, private = await self.ds.check_visibility(
            request.actor,
            action="view-instance",
        )
        if not visible:
            raise Forbidden("You do not have permission to view this instance")

        if request.url_vars.get("format") == "json":
            return await self.examples_json(request)

        def api_path(link):
            "URL of the API explorer with the form filled in for the given link"
            return "{}#{}".format(
                self.ds.urls.path("/-/api"),
                urllib.parse.urlencode(
                    {
                        key: json.dumps(value, indent=2) if key == "json" else value
                        for key, value in link.items()
                        if key in ("path", "method", "json")
                    }
                ),
            )

        return await self.render(
            ["api_explorer.html"],
            request,
            ApiExplorerContext(
                example_links=await self.example_links(request),
                api_path=api_path,
                actions=[
                    {
                        "name": action.name,
                        "abbr": action.abbr,
                        "description": action.description,
                    }
                    for action in self.ds.actions.values()
                ],
                private=private,
            ),
        )


class JumpView(BaseView):
    """
    Endpoint for the jump menu. Returns JSON navigation items the actor can use.
    """

    name = "jump"
    has_json_alternate = False

    async def _fragments(self, request):
        fragments = []
        for hook in pm.hook.jump_items_sql(
            datasette=self.ds,
            actor=request.actor,
            request=request,
        ):
            value = await await_me_maybe(hook)
            if value is None:
                continue
            if isinstance(value, JumpSQL):
                fragments.append(value)
            elif isinstance(value, (list, tuple)):
                for fragment in value:
                    if fragment is not None:
                        assert isinstance(
                            fragment, JumpSQL
                        ), "jump_items_sql must return JumpSQL instances"
                        fragments.append(fragment)
            else:
                raise TypeError("jump_items_sql must return JumpSQL instances")
        return fragments

    def _resolve_url(self, url):
        """Returns (url, kwargs) - kwargs are the datasette.urls arguments, if any"""
        if not url or url.startswith("/"):
            return url, {}

        descriptor = json.loads(url)
        if not isinstance(descriptor, dict):
            raise TypeError("jump item url JSON must be an object")
        method_name = descriptor.get("method")
        if not isinstance(method_name, str) or not method_name:
            raise TypeError("jump item url JSON must include a method")
        if method_name.startswith("_"):
            raise AttributeError(f"datasette.urls has no method named {method_name!r}")
        try:
            method = getattr(self.ds.urls, method_name)
        except AttributeError as ex:
            raise AttributeError(
                f"datasette.urls has no method named {method_name!r}"
            ) from ex
        if not callable(method):
            raise TypeError(f"datasette.urls.{method_name} is not callable")
        kwargs = {key: value for key, value in descriptor.items() if key != "method"}
        try:
            return method(**kwargs), kwargs
        except TypeError as ex:
            raise TypeError(
                f"Invalid arguments for datasette.urls.{method_name}(): {ex}"
            ) from ex

    def _sort_key(self, row, q):
        # The display name or label, without the database name it starts
        # with if ?database= was used
        display_label = row["rank_label"]
        display_label_lower = display_label.lower()
        q_lower = q.lower()
        if display_label_lower == q_lower:
            relevance = 0
        elif display_label_lower.startswith(q_lower):
            relevance = 1
        else:
            relevance = 2
        type_sort = {
            "database": 10,
            "table": 20,
            "view": 25,
            "query": 30,
        }.get(row["type"], 50)
        return (relevance, type_sort, len(display_label), row["label"])

    async def _rows_for_database(
        self,
        database_name,
        indexed_fragments,
        q,
        pattern,
        types=None,
        exclude_types=None,
        databases=None,
    ):
        params = {"q": q, "pattern": pattern}
        union_parts = []
        for index, fragment in indexed_fragments:
            fragment_sql, fragment_params = namespace_sql_params(
                fragment.sql,
                fragment.params or {},
                f"jump_{index}",
            )
            union_parts.append(f"""
                SELECT
                    type,
                    label,
                    description,
                    url,
                    search_text,
                    display_name
                FROM (
                    {fragment_sql}
                )
            """)
            params.update(fragment_params)
        types_clause = ""
        if types:
            types_clause = "\n        AND type IN (SELECT value FROM json_each(:types))"
            params["types"] = json.dumps(types)
        if exclude_types:
            types_clause += "\n        AND type NOT IN (SELECT value FROM json_each(:exclude_types))"
            params["exclude_types"] = json.dumps(exclude_types)
        if databases:
            # The database an item belongs to is the database argument of its
            # datasette.urls descriptor - items with a plain URL have none
            item_database = (
                "CASE WHEN json_valid(url) THEN json_extract(url, '$.database') END"
            )
            types_clause += "\n        AND item_database IN (SELECT value FROM json_each(:databases))"
            params["databases"] = json.dumps(databases)
        else:
            item_database = "NULL"
        # With ?database= every item would match the database's name, so an
        # item's text and label are searched and ranked without the database
        # name they start with, such as "fixtures facetable" and
        # "fixtures: facetable"
        sql = f"""
        WITH jump_items AS (
            {" UNION ALL ".join(union_parts)}
        ),
        items AS (
            SELECT
                type,
                label,
                description,
                url,
                search_text,
                display_name,
                {item_database} AS item_database
            FROM jump_items
        ),
        named_items AS (
            SELECT
                *,
                CASE
                    WHEN item_database IS NOT NULL
                     AND substr(search_text, 1, length(item_database) + 1)
                         = item_database || ' '
                    THEN substr(search_text, length(item_database) + 2)
                    ELSE search_text
                END AS match_text,
                COALESCE(
                    display_name,
                    CASE
                        WHEN item_database IS NOT NULL
                         AND substr(label, 1, length(item_database) + 2)
                             = item_database || ': '
                        THEN substr(label, length(item_database) + 3)
                        ELSE label
                    END
                ) AS rank_label
            FROM items
        )
        SELECT
            type,
            label,
            description,
            url,
            search_text,
            display_name,
            rank_label
        FROM named_items
        WHERE (
            :q = ''
            OR match_text LIKE :pattern COLLATE NOCASE
        ){types_clause}
        ORDER BY
            CASE
                WHEN lower(rank_label) = lower(:q) THEN 0
                WHEN lower(rank_label) LIKE lower(:q || '%') THEN 1
                ELSE 2
            END,
            CASE type
                WHEN 'database' THEN 10
                WHEN 'table' THEN 20
                WHEN 'view' THEN 25
                WHEN 'query' THEN 30
                ELSE 50
            END,
            length(rank_label),
            label
        LIMIT 101
        """
        db = (
            self.ds.get_internal_database()
            if database_name is None
            else self.ds.get_database(database_name)
        )
        result = await db.execute(sql, params)
        return list(result.rows)

    async def matches(
        self,
        request,
        q,
        *,
        types=None,
        exclude_types=None,
        databases=None,
        limit=100,
    ):
        """
        Jump items matching q that request.actor can see, best first.

        Returns (matches, truncated). Also used by the homepage search to
        include items that plugins add with jump_items_sql.
        """
        q = (q or "").strip()
        terms = q.split()
        pattern = "%" + "%".join(terms) + "%" if terms else "%"
        fragments = await self._fragments(request)

        fragments_by_database = {}
        for index, fragment in enumerate(fragments):
            fragments_by_database.setdefault(fragment.database, []).append(
                (index, fragment)
            )

        rows = []
        truncated = False
        for database_name, indexed_fragments in fragments_by_database.items():
            database_rows = await self._rows_for_database(
                database_name,
                indexed_fragments,
                q,
                pattern,
                types,
                exclude_types,
                databases,
            )
            if len(database_rows) > 100:
                truncated = True
                database_rows = database_rows[:100]
            rows.extend(database_rows)
        rows.sort(key=lambda row: self._sort_key(row, q))

        if len(rows) > limit:
            truncated = True
            rows = rows[:limit]

        matches = []
        for row in rows:
            url, url_kwargs = self._resolve_url(row["url"])
            match = {
                "name": row["label"],
                "url": url,
                "type": row["type"],
                "description": row["description"],
            }
            if row["display_name"]:
                match["display_name"] = row["display_name"]
            # Expose datasette.urls arguments such as database and table as fields
            for key, value in url_kwargs.items():
                if key not in match and key != "format":
                    match[key] = value
            matches.append(match)
        return matches, truncated

    async def get(self, request):
        types = [t.strip() for t in request.args.getlist("type") if t.strip()]
        databases = [d for d in request.args.getlist("database") if d]
        matches, truncated = await self.matches(
            request, request.args.get("q", ""), types=types, databases=databases
        )
        return Response.json({"ok": True, "matches": matches, "truncated": truncated})


@dataclass
class SchemaContext(Context):
    "The schema pages: ``/-/schema`` for every database, ``/<database>/-/schema`` for one database and ``/<database>/<table>/-/schema`` for one table."

    documented_template = "schema.html"

    schemas: list[dict] = field(
        metadata={
            "help": "One dictionary per database, with ``database`` (its name) and ``schema`` (the SQL that creates the tables and views the actor can see). The table page has a single item holding the SQL for just that table"
        }
    )
    is_instance: bool = field(
        metadata={"help": "True on the page showing the schema of every database"}
    )
    table_name: str | None = field(
        metadata={"help": "Name of the table on the page for a single table, or None"}
    )
    select_templates: list[str] = select_templates_field()


class SchemaBaseView(BaseView):
    """Base class for schema views with common response formatting."""

    has_json_alternate = False

    async def get_database_schema(self, database_name, actor):
        """Get schema SQL for a database."""
        db = self.ds.databases[database_name]
        allowed_tables_page = await self.ds.allowed_resources(
            "view-table", actor, parent=database_name
        )
        allowed_table_names = {
            resource.child async for resource in allowed_tables_page.all()
        }
        result = await db.execute(
            "select tbl_name, sql from sqlite_master where sql is not null"
        )
        return ";\n".join(
            row["sql"] for row in result.rows if row["tbl_name"] in allowed_table_names
        )

    def format_json_response(self, data):
        """Format data as JSON response with CORS headers if needed."""
        headers = {}
        if self.ds.cors:
            add_cors_headers(headers)
        return Response.json({"ok": True, **data}, headers=headers)

    def format_error_response(self, error_message, format_, status=404):
        """Format error response based on requested format."""
        if format_ == "json":
            headers = {}
            if self.ds.cors:
                add_cors_headers(headers)
            return Response.json(
                error_body(error_message, status), status=status, headers=headers
            )
        else:
            return Response.text(error_message, status=status)

    def format_markdown_response(self, heading, schema):
        """Format schema as Markdown response."""
        md_output = f"# {heading}\n\n```sql\n{schema}\n```\n"
        return Response.text(
            md_output, headers={"content-type": "text/markdown; charset=utf-8"}
        )

    async def format_html_response(
        self, request, schemas, is_instance=False, table_name=None
    ):
        """Format schema as HTML response."""
        return await self.render(
            ["schema.html"],
            request=request,
            context=SchemaContext(
                schemas=schemas,
                is_instance=is_instance,
                table_name=table_name or None,
            ),
        )


class InstanceSchemaView(SchemaBaseView):
    """
    Displays schema for all databases in the instance.
    Supports HTML, JSON, and Markdown formats.
    """

    name = "instance_schema"

    async def get(self, request):
        format_ = request.url_vars.get("format") or "html"

        # Get all databases the actor can view
        allowed_databases_page = await self.ds.allowed_resources(
            "view-database",
            request.actor,
        )
        allowed_databases = [r.parent async for r in allowed_databases_page.all()]

        # Get schema for each database
        schemas = []
        for database_name in allowed_databases:
            schema = await self.get_database_schema(database_name, request.actor)
            schemas.append({"database": database_name, "schema": schema})

        if format_ == "json":
            return self.format_json_response({"schemas": schemas})
        elif format_ == "md":
            md_parts = [
                f"# Schema for {item['database']}\n\n```sql\n{item['schema']}\n```"
                for item in schemas
            ]
            return Response.text(
                "\n\n".join(md_parts),
                headers={"content-type": "text/markdown; charset=utf-8"},
            )
        else:
            return await self.format_html_response(request, schemas, is_instance=True)


class DatabaseSchemaView(SchemaBaseView):
    """
    Displays schema for a specific database.
    Supports HTML, JSON, and Markdown formats.
    """

    name = "database_schema"

    async def get(self, request):
        # Database names are tilde-encoded in URLs, as on the database page
        database_name = tilde_decode(request.url_vars["database"])
        format_ = request.url_vars.get("format") or "html"

        # Permission check comes first, so actors without view-database
        # cannot distinguish existing databases from missing ones
        await self.ds.ensure_permission(
            action="view-database",
            resource=DatabaseResource(database=database_name),
            actor=request.actor,
        )

        if database_name not in self.ds.databases:
            return self.format_error_response("Database not found", format_)

        schema = await self.get_database_schema(database_name, request.actor)

        if format_ == "json":
            return self.format_json_response(
                {"database": database_name, "schema": schema}
            )
        elif format_ == "md":
            return self.format_markdown_response(f"Schema for {database_name}", schema)
        else:
            schemas = [{"database": database_name, "schema": schema}]
            return await self.format_html_response(request, schemas)


class TableSchemaView(SchemaBaseView):
    """
    Displays schema for a specific table.
    Supports HTML, JSON, and Markdown formats.
    """

    name = "table_schema"

    async def get(self, request):
        database_name = tilde_decode(request.url_vars["database"])
        # Table names are tilde-encoded in URLs, as on the table page
        table_name = tilde_decode(request.url_vars["table"])
        format_ = request.url_vars.get("format") or "html"

        # Check view-table permission
        await self.ds.ensure_permission(
            action="view-table",
            resource=TableResource(database=database_name, table=table_name),
            actor=request.actor,
        )

        if database_name not in self.ds.databases:
            return self.format_error_response("Database not found", format_)

        # Get schema for the table
        db = self.ds.databases[database_name]
        result = await db.execute(
            "select sql from sqlite_master where name = ? "
            "and type in ('table', 'view') and sql is not null",
            [table_name],
        )
        row = result.first()

        # Return 404 if table doesn't exist
        if not row or not row["sql"]:
            return self.format_error_response("Table not found", format_)

        schema = row["sql"]

        if format_ == "json":
            return self.format_json_response(
                {"database": database_name, "table": table_name, "schema": schema}
            )
        elif format_ == "md":
            return self.format_markdown_response(
                f"Schema for {database_name}.{table_name}", schema
            )
        else:
            schemas = [{"database": database_name, "schema": schema}]
            return await self.format_html_response(
                request, schemas, table_name=table_name
            )
