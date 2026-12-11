"""Which API routes belong to which screen, and what a view-only login may still POST (CLAUDE.md 6.58). Pure - no FastAPI, no database.

A route is checked only when it is listed here. Everything not listed (sign-in, bootstrap, notices, the Summary's figures, the drill-down panels,
filters, exports of shared data) is open to every signed-in person. A route may serve several screens (the Exceptions page carries the manual
matching and refund panels), so each rule is "any of these screens".
"""
from __future__ import annotations

# (path prefix after /api/mop, screens - holding ANY one is enough). The first matching prefix (longest first) wins.
ROUTE_SCREENS: list[tuple[str, tuple[str, ...]]] = [
    ("/tasks", ("tasks",)),
    ("/cash", ("cash",)),
    ("/store-sheet", ("cash",)),
    ("/float", ("float",)),
    ("/cms", ("cms",)),
    ("/exceptions", ("exceptions",)),
    ("/parked", ("exceptions", "uploads")),
    ("/bulk-accept", ("exceptions", "matching")),
    ("/bulk", ("exceptions", "matching", "refunds")),
    ("/matching", ("exceptions", "matching")),
    ("/refunds", ("exceptions", "matching", "refunds")),
    ("/uploads/refunds", ("exceptions", "matching", "refunds", "uploads")),
    ("/uploads/store-master", ("masters", "uploads")),
    ("/uploads", ("uploads",)),
    ("/runs", ("uploads", "runs")),
    ("/masters-import", ("masters",)),
    ("/masters", ("masters",)),
    ("/export/tasks", ("tasks",)),
    ("/export/cash", ("cash",)),
    ("/export/float", ("float",)),
    ("/export/exceptions", ("exceptions",)),
]
_ORDERED = sorted(ROUTE_SCREENS, key=lambda r: -len(r[0]))

# The only writes a view-only login may make: sign out and change its own password (and ask for the emailed code for that).
VIEWER_OK_POSTS = frozenset({"/auth/logout", "/auth/password", "/auth/password/code"})


def screens_for_path(path: str) -> tuple[str, ...]:
    """The screens that may use this route (empty = open to every signed-in person)."""
    p = path.rstrip("/") or "/"
    for prefix, screens in _ORDERED:
        if p == prefix or p.startswith(prefix + "/"):
            return screens
    return ()
