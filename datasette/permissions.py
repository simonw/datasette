import contextvars
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from typing import Any, NamedTuple

_SQLITE_IDENTIFIER_CASE = str.maketrans(
    "ABCDEFGHIJKLMNOPQRSTUVWXYZ", "abcdefghijklmnopqrstuvwxyz"
)

# Context variable to track when permission checks should be skipped
_skip_permission_checks = contextvars.ContextVar(
    "skip_permission_checks", default=False
)

# Request-scoped cache of permission check results. The ASGI router sets
# this to a fresh dict at the start of each request, so cached verdicts
# never outlive a request or leak between actors. Keys are
# (actor_json, action, parent, child) tuples. Cache the verdict and any
# derived table source decision, never whether the caller used the result.
_permission_check_cache: contextvars.ContextVar[dict | None] = contextvars.ContextVar(
    "permission_check_cache", default=None
)

# One request context holds two collections, debug.checks and hook_checks.
# They share PermissionCheck objects so both see the effects of .used().
_permission_request = contextvars.ContextVar("permission_request", default=None)


class SkipPermissions:
    """Context manager to temporarily skip permission checks.

    This is not a stable API and may change in future releases.

    Usage:
        with SkipPermissions():
            # Permission checks are skipped within this block
            response = await datasette.client.get("/protected")
    """

    def __enter__(self):
        self.token = _skip_permission_checks.set(True)
        return self

    def __exit__(self, exc_type, exc_val, exc_tb):
        _skip_permission_checks.reset(self.token)
        return False


class Resource(ABC):
    """
    Base class for all resource types.

    Each subclass represents a type of resource (e.g., TableResource, DatabaseResource).
    The class itself carries metadata about the resource type.
    Instances represent specific resources.
    """

    # Class-level metadata (subclasses must define these)
    name: str = None  # e.g., "table", "database", "model"
    parent_class: type["Resource"] | None = None  # e.g., DatabaseResource for tables
    case_insensitive_child: bool = False

    @classmethod
    def normalize_child(cls, child: str | None) -> str | None:
        """Return a comparison key without changing the resource's display name."""
        if cls.case_insensitive_child and child is not None:
            # Match SQLite NOCASE: fold ASCII only, not Unicode lower/casefold.
            return child.translate(_SQLITE_IDENTIFIER_CASE)
        return child

    # Instance-level optional extra attributes
    reasons: list[str] | None = None
    include_reasons: bool | None = None

    def __init__(self, parent: str | None = None, child: str | None = None):
        """
        Create a resource instance.

        Args:
            parent: The parent identifier (meaning depends on resource type)
            child: The child identifier (meaning depends on resource type)
        """
        self.parent = parent
        self.child = child
        self._private = None  # Sentinel to track if private was set

    def __str__(self) -> str:
        return "/".join(
            str(part) for part in (self.parent, self.child) if part is not None
        )

    def __repr__(self) -> str:
        return (
            f"{self.__class__.__name__}(parent={self.parent!r}, child={self.child!r})"
        )

    @property
    def private(self) -> bool:
        """
        Whether this resource is private (accessible to actor but not anonymous).

        This property is only available on Resource objects returned from
        allowed_resources() when include_is_private=True is used.

        Raises:
            AttributeError: If accessed without calling include_is_private=True
        """
        if self._private is None:
            raise AttributeError(
                "The 'private' attribute is only available when using "
                "allowed_resources(..., include_is_private=True)"
            )
        return self._private

    @private.setter
    def private(self, value: bool):
        self._private = value

    @classmethod
    def __init_subclass__(cls):
        """
        Validate resource hierarchy doesn't exceed 2 levels.

        Raises:
            ValueError: If this resource would create a 3-level hierarchy
        """
        super().__init_subclass__()

        if cls.parent_class is None:
            return  # Top of hierarchy, nothing to validate

        # Check if our parent has a parent - that would create 3 levels
        if cls.parent_class.parent_class is not None:
            # We have a parent, and that parent has a parent
            # This creates a 3-level hierarchy, which is not allowed
            raise ValueError(
                f"Resource {cls.__name__} creates a 3-level hierarchy: "
                f"{cls.parent_class.parent_class.__name__} -> {cls.parent_class.__name__} -> {cls.__name__}. "
                f"Maximum 2 levels allowed (parent -> child)."
            )

    @classmethod
    @abstractmethod
    async def resources_sql(cls, datasette, actor=None) -> str:
        """
        Return SQL query that returns all resources of this type.

        Must return two columns: parent, child
        """


@dataclass
class PermissionCheck:
    """One permission check in the debug history and request_permission_checks hook."""

    when: str
    actor: dict[str, Any] | None
    action: str
    parent: str | None
    child: str | None
    result: bool
    used: bool = False


@dataclass
class _PermissionHistoryEntry:
    """One entry in the process-local permission debugger, without the ASGI request."""

    method: str
    path: str
    actor_id: str | None = None
    token_actor: dict | None = None
    status_code: int | None = None
    # None while running, then True for a complete response or False on abort.
    complete: bool | None = None
    checks: list[PermissionCheck] = field(default_factory=list)
    truncated: int = 0


class _PermissionRequest:
    def __init__(self, datasette, method, path):
        self.datasette = datasette
        # The debugger keeps the first 200 checks across all actors, even
        # during authentication. Only this entry goes into the 50-request history.
        self.debug = _PermissionHistoryEntry(method, path)
        # If a plugin implements the hook, start an uncapped list after
        # authentication. Include only the request actor, excluding checks
        # made under SkipPermissions. None means collection is disabled.
        self.hook_actor = None
        self.hook_checks: list[PermissionCheck] | None = None

    def add(self, check: PermissionCheck, *, skip: bool):
        if len(self.debug.checks) < 200:
            self.debug.checks.append(check)
        else:
            self.debug.truncated += 1
        if self.hook_checks is not None and not skip and check.actor == self.hook_actor:
            self.hook_checks.append(check)


@dataclass(frozen=True)
class PermissionDecision:
    """A permission result which can be marked used later in this request."""

    allowed: bool
    action: str
    resource: Resource | None
    actor: dict | None
    _checks: tuple[PermissionCheck, ...] = field(repr=False, compare=False)

    def __bool__(self):
        return self.allowed

    def used(self) -> None:
        """Mark this grant and its prerequisites as used. Safe to call repeatedly."""
        if self.allowed:
            for check in self._checks:
                check.used = True


class AllowedResource(NamedTuple):
    """A resource with the reason it was allowed (for debugging)."""

    resource: Resource
    reason: str


@dataclass(frozen=True, kw_only=True)
class Action:
    name: str
    description: str | None
    abbr: str | None = None
    resource_class: type[Resource] | None = None
    also_requires: str | None = None  # Optional action name that must also be allowed

    def normalize_child(self, child: str | None) -> str | None:
        if self.resource_class is None:
            return child
        return self.resource_class.normalize_child(child)

    @property
    def takes_parent(self) -> bool:
        """
        Whether this action requires a parent identifier when instantiating its resource.

        Returns False for global-only actions (no resource_class).
        Returns True for all actions with a resource_class (all resources require a parent identifier).
        """
        return self.resource_class is not None

    @property
    def takes_child(self) -> bool:
        """
        Whether this action requires a child identifier when instantiating its resource.

        Returns False for global actions (no resource_class).
        Returns False for parent-level resources (DatabaseResource - parent_class is None).
        Returns True for child-level resources (TableResource, QueryResource - have a parent_class).
        """
        if self.resource_class is None:
            return False
        return self.resource_class.parent_class is not None


_reason_id = 1


@dataclass
class PermissionSQL:
    """
    A plugin contributes SQL that yields:
      parent TEXT NULL,
      child  TEXT NULL,
      allow  INTEGER,    -- 1 allow, 0 deny
      reason TEXT

    For restriction-only plugins, sql can be None and only restriction_sql is provided.
    """

    sql: str | None = (
        None  # SQL that SELECTs the 4 columns above (can be None for restriction-only)
    )
    params: dict[str, Any] | None = (
        None  # bound params for the SQL (values only; no ':' prefix)
    )
    source: str | None = None  # System will set this to the plugin name
    restriction_sql: str | None = (
        None  # Optional SQL that returns (parent, child) for restriction filtering
    )

    @classmethod
    def allow(cls, reason: str, _allow: bool = True) -> "PermissionSQL":
        global _reason_id
        i = _reason_id
        _reason_id += 1
        return cls(
            sql=f"SELECT NULL AS parent, NULL AS child, {1 if _allow else 0} AS allow, :reason_{i} AS reason",
            params={f"reason_{i}": reason},
        )

    @classmethod
    def deny(cls, reason: str) -> "PermissionSQL":
        return cls.allow(reason=reason, _allow=False)


# This is obsolete, replaced by Action and ResourceType
@dataclass
class Permission:
    name: str
    abbr: str | None
    description: str | None
    takes_database: bool
    takes_resource: bool
    default: bool
    # This is deliberately undocumented: it's considered an internal
    # implementation detail for view-table/view-database and should
    # not be used by plugins as it may change in the future.
    implies_can_view: bool = False
