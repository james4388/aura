"""Role normalization.

Mapping tables live in data files (``data/roles_<platform>.json``) rather than
code, so supporting a new OS is mostly adding one table. Unknown native roles
map to ``Role.UNKNOWN`` and are counted, so gaps in a table show up in tests.
"""

from __future__ import annotations

import json
from functools import lru_cache
from importlib import resources

from .model import Role

KNOWN_PLATFORMS = ("windows", "macos", "linux")


@lru_cache(maxsize=None)
def load_table(platform: str) -> dict[str, Role]:
    if platform not in KNOWN_PLATFORMS:
        raise ValueError(f"no role table for platform {platform!r}; known: {KNOWN_PLATFORMS}")
    raw = json.loads(resources.files(__package__).joinpath(f"data/roles_{platform}.json").read_text(encoding="utf-8"))
    return {native: Role(role) for native, role in raw.items() if not native.startswith("_")}


#: Context rules: (platform, native role, normalized parent role) -> role.
#: macOS has no list-item role; rows inside an AXList act as list items.
CONTEXT_RULES: dict[tuple[str, str, Role], Role] = {
    ("macos", "AXRow", Role.LIST): Role.LIST_ITEM,
    ("macos", "AXRow", Role.TREE): Role.TREE_ITEM,
    ("macos", "AXRadioButton", Role.TAB_LIST): Role.TAB,
}


def normalize(platform: str, native_role: str, parent_role: Role | None = None) -> Role:
    """Map a platform's native role name to a normalized role.

    ``parent_role`` lets a few roles depend on context, such as a macOS row
    inside a list, which acts as a list item.
    """
    table = load_table(platform)
    # UI Automation sometimes reports "ControlType.Button"; accept both spellings.
    short = native_role if native_role in table else native_role.rsplit(".", 1)[-1]
    if parent_role is not None and (platform, short, parent_role) in CONTEXT_RULES:
        return CONTEXT_RULES[(platform, short, parent_role)]
    return table.get(short, Role.UNKNOWN)
