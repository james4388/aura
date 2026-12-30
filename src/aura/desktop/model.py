"""One shape for every desktop: windows, and trees of controls in them.

The Windows, Mac and Linux readers all return this, so everything above them
(what the model reads, what a click lands on, what needs asking) is written once.
Positions are in the units each system's own mouse uses: pixels on Windows and
Linux, points on a Mac.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
from typing import Iterator


class Role(str, Enum):
    """Normalized control roles. Per-OS tables map native roles onto these."""

    WINDOW = "window"
    DIALOG = "dialog"
    PANE = "pane"
    GROUP = "group"
    BUTTON = "button"
    TEXT_FIELD = "text_field"
    CHECKBOX = "checkbox"
    RADIO = "radio"
    COMBOBOX = "combobox"
    LIST = "list"
    LIST_ITEM = "list_item"
    MENU = "menu"
    MENU_ITEM = "menu_item"
    TAB = "tab"
    TAB_LIST = "tab_list"
    TABLE = "table"
    ROW = "row"
    CELL = "cell"
    TREE = "tree"
    TREE_ITEM = "tree_item"
    LINK = "link"
    TEXT = "text"
    IMAGE = "image"
    SLIDER = "slider"
    SCROLLBAR = "scrollbar"
    TOOLBAR = "toolbar"
    DOCUMENT = "document"
    UNKNOWN = "unknown"


#: Roles a person can act on.
INTERACTIVE_ROLES = frozenset(
    {
        Role.BUTTON,
        Role.TEXT_FIELD,
        Role.CHECKBOX,
        Role.RADIO,
        Role.COMBOBOX,
        Role.LIST_ITEM,
        Role.MENU_ITEM,
        Role.TAB,
        Role.CELL,
        Role.TREE_ITEM,
        Role.LINK,
        Role.SLIDER,
    }
)

#: Roles that hold many similar children and can be collapsed.
COLLECTION_ROLES = frozenset({Role.LIST, Role.TABLE, Role.TREE, Role.MENU})


class Action(str, Enum):
    """Actions an accessibility API can perform without moving the mouse."""

    INVOKE = "invoke"
    SET_VALUE = "set_value"
    TOGGLE = "toggle"
    EXPAND = "expand"
    COLLAPSE = "collapse"
    SELECT = "select"
    SCROLL_INTO_VIEW = "scroll_into_view"
    FOCUS = "focus"


@dataclass(frozen=True)
class Bounds:
    """A rectangle on the screen."""

    x: float
    y: float
    width: float
    height: float

    @property
    def right(self) -> float:
        return self.x + self.width

    @property
    def bottom(self) -> float:
        return self.y + self.height

    @property
    def area(self) -> float:
        return max(0.0, self.width) * max(0.0, self.height)

    @property
    def center(self) -> tuple[float, float]:
        return (self.x + self.width / 2, self.y + self.height / 2)

    def intersection(self, other: "Bounds") -> float:
        w = min(self.right, other.right) - max(self.x, other.x)
        h = min(self.bottom, other.bottom) - max(self.y, other.y)
        return w * h if w > 0 and h > 0 else 0.0

    def contains_point(self, px: float, py: float) -> bool:
        return self.x <= px <= self.right and self.y <= py <= self.bottom


@dataclass
class State:
    enabled: bool = True
    focused: bool = False
    selected: bool = False
    checked: bool | None = None
    expanded: bool | None = None
    read_only: bool = False
    offscreen: bool = False
    default: bool = False    # the button Enter presses


@dataclass
class Node:
    """One UI element in the normalized tree."""

    node_id: str
    role: Role
    name: str = ""
    value: str | None = None
    description: str = ""
    state: State = field(default_factory=State)
    bounds: Bounds | None = None
    actions: frozenset[Action] = frozenset()
    native_role: str = ""
    children: list["Node"] = field(default_factory=list)

    @property
    def interactive(self) -> bool:
        return self.role in INTERACTIVE_ROLES or bool(self.actions)

    def walk(self) -> Iterator["Node"]:
        """Depth-first walk including this node."""
        yield self
        for child in self.children:
            yield from child.walk()

    def find(self, node_id: str) -> "Node | None":
        for node in self.walk():
            if node.node_id == node_id:
                return node
        return None


@dataclass
class WindowInfo:
    window_id: str
    title: str
    app: str
    bounds: Bounds | None = None
    focused: bool = False
    modal: bool = False      # a dialog window that blocks its owner
    popup: bool = False      # an open menu or list, with no title of its own
    minimized: bool = False
    pid: int = 0
