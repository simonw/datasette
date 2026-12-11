"""
Default permission settings for Datasette.

Provides default allow rules for standard view/execute actions.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from datasette.app import Datasette

from datasette import hookimpl
from datasette.permissions import PermissionSQL

# Actions that are allowed by default (unless --default-deny is used)
DEFAULT_ALLOW_ACTIONS = frozenset(
    {
        "view-instance",
        "view-database",
        "view-database-download",
        "view-table",
        "view-query",
        "execute-sql",
    }
)


@hookimpl(specname="permission_resources_sql")
async def default_allow_sql_check(
    datasette: Datasette,
    actor: dict | None,
    action: str,
) -> PermissionSQL | None:
    """
    Enforce the default_allow_sql setting.

    When default_allow_sql is false (the default), execute-sql is denied
    unless explicitly allowed by config or other rules.
    """
    if action == "execute-sql" and not datasette.setting("default_allow_sql"):
        return PermissionSQL.deny(reason="default_allow_sql is false")

    return None


@hookimpl(specname="permission_resources_sql")
async def default_action_permissions_sql(
    datasette: Datasette,
    actor: dict | None,
    action: str,
) -> PermissionSQL | None:
    """
    Provide default allow rules for standard view/execute actions.

    These defaults are skipped when datasette is started with --default-deny.
    The restriction_sql mechanism (from actor_restrictions_sql) will still
    filter these results if the actor has restrictions.
    """
    if datasette.default_deny:
        return None

    if action in DEFAULT_ALLOW_ACTIONS:
        reason = f"default allow for {action}".replace("'", "''")
        return PermissionSQL.allow(reason=reason)

    return None


@hookimpl(specname="permission_resources_sql")
async def owner_permissions_sql(
    datasette: Datasette,
    actor: dict | None,
    action: str,
) -> PermissionSQL | None:
    """
    Allow the owner of a resource to perform actions with owner_allowed=True.

    This is a child-level allow (parent-level for resource types that have no
    children), so it wins over parent-level and global denies. Whether anyone
    else can reach a private resource is decided by the privacy gate in
    datasette.utils.actions_sql, not here.
    """
    actor_id = actor.get("id") if isinstance(actor, dict) else None
    if actor_id is None:
        return None
    action_obj = datasette.actions.get(action)
    if (
        action_obj is None
        or not action_obj.owner_allowed
        or action_obj.resource_class is None
    ):
        return None
    ownership_sql = await action_obj.resource_class.ownership_sql(datasette)
    if not ownership_sql:
        return None
    return PermissionSQL(sql=f"""
        SELECT parent, child, 1 AS allow, 'owner' AS reason
        FROM (
            {ownership_sql}
        )
        WHERE owner_id = :actor_id
        """)
