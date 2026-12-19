"""
Who may read which knowledge documents.

A document belongs to a department, or to "global" for everyone in the organization. Owners
and admins read everything. Everybody else reads global documents and those of the department
on their user profile, which only an owner or admin can set. The scope in a request can narrow
a search, but never widen it.
"""

from typing import Collection, FrozenSet, Optional

GLOBAL = "global"
# Marks a reader without department limits. Not a name a department can have.
EVERYTHING = "*"
ALL_DEPARTMENTS: FrozenSet[str] = frozenset({EVERYTHING})
UNRESTRICTED_ROLES = {"owner", "admin"}


def normalize_department(name: Optional[str]) -> str:
    """Department names compare without case or surrounding spaces; empty means global."""
    cleaned = " ".join((name or "").lower().split())
    return GLOBAL if cleaned in ("", "all", EVERYTHING) else cleaned[:50]


def readable_departments(role: str, department: Optional[str]) -> FrozenSet[str]:
    """Departments whose documents this member may read."""
    if role in UNRESTRICTED_ROLES:
        return ALL_DEPARTMENTS
    return frozenset({GLOBAL, normalize_department(department)})


def is_visible(department: Optional[str], scope: Optional[str], allowed: Optional[Collection[str]]) -> bool:
    """
    Whether a chunk may be used for this search.

    `allowed` is the reader's permission. Only trusted internal code leaves it out; then the
    scope alone decides.
    """
    owner = normalize_department(department)
    if allowed is not None and EVERYTHING not in allowed and owner != GLOBAL and owner not in allowed:
        return False
    wanted = normalize_department(scope)
    return wanted == GLOBAL or owner in (GLOBAL, wanted)
