"""What each operating system has to provide. Everything else is shared, in hands.py."""

from __future__ import annotations

from typing import TYPE_CHECKING

from .model import Action, Bounds, Node, WindowInfo

if TYPE_CHECKING:
    from PIL.Image import Image

#: Key names every system understands; each maps them to its own codes.
KEYS = ("enter", "tab", "escape", "space", "backspace", "delete", "up", "down", "left", "right", "home", "end", "pageup", "pagedown",
        *(f"f{n}" for n in range(1, 13)))
SAME = {"return": "enter", "esc": "escape", "del": "delete", "arrowup": "up", "arrowdown": "down", "arrowleft": "left", "arrowright": "right",
        "page_up": "pageup", "page_down": "pagedown", "pgup": "pageup", "pgdn": "pagedown", "spacebar": "space", "plus": "+", "minus": "-"}
MODS = {"ctrl": "ctrl", "control": "ctrl", "shift": "shift", "alt": "alt", "option": "alt", "opt": "alt", "cmd": "cmd", "command": "cmd",
        "win": "cmd", "windows": "cmd", "super": "cmd", "meta": "cmd"}


#: Programs that only run other people's windows. Such a window goes by its title.
HOSTS = {"python", "pythonw", "java", "javaw", "node", "electron"}


def app_called(app: str, title: str) -> str:
    return title.split(" - ")[-1].strip() if app.lower() in HOSTS and title.strip() else app


def parse_keys(keys: str) -> tuple[list[str], str]:
    """'Ctrl+Shift+S' -> (['ctrl', 'shift'], 's')."""
    keys = keys.strip()
    parts = [p.strip().lower() for p in keys.split("+")] if keys != "+" and not keys.endswith("++") else [*keys[:-2].lower().split("+"), "+"]
    parts = [p for p in parts if p]
    if not parts:
        raise ValueError("no key given")
    *mods, key = parts
    key = SAME.get(key, key)
    bad = [m for m in mods if m not in MODS]
    if bad or (key not in KEYS and len(key) != 1):
        raise ValueError(f"I don't know the key {bad[0] if bad else key!r}. Try Enter, Tab, Escape, Down, F5, or a letter with Ctrl+ or Cmd+")
    return [MODS[m] for m in mods], key


class System:
    """One operating system's windows, controls, mouse, keyboard and screen."""

    name = ""
    #: the modifier for copy, save, select all
    main_mod = "ctrl"

    def problem(self) -> str:
        """What stops Aura from working this desktop (a missing permission), or nothing."""
        return ""

    def ask(self) -> list[str]:
        """Have the system ask the person for the permissions Aura still lacks, and say which those are."""
        return []

    def windows(self) -> list[WindowInfo]:
        """Open windows, the front one first."""
        raise NotImplementedError

    def closed(self, window_id: str) -> bool | None:
        """Whether a window that isn't listed is really gone. None when the system can't tell that from a program too busy to answer."""
        return None

    def tree(self, window_id: str) -> Node:
        raise NotImplementedError

    def perform(self, window_id: str, node_id: str, action: Action, value: str | None = None) -> None:
        """Work a control through the system, without the mouse. Raises when it can't."""
        raise NotImplementedError

    def focus(self, window_id: str) -> None:
        raise NotImplementedError

    def pointer(self) -> tuple[int, int]:
        raise NotImplementedError

    def click(self, x: float, y: float, button: str = "left", times: int = 1) -> None:
        raise NotImplementedError

    def drag(self, x: float, y: float, to_x: float, to_y: float) -> None:
        raise NotImplementedError

    def scroll(self, x: float, y: float, notches: int) -> None:
        """Down for a positive number."""
        raise NotImplementedError

    def type(self, text: str) -> None:
        raise NotImplementedError

    def press(self, mods: list[str], key: str) -> None:
        raise NotImplementedError

    def held(self) -> list[str]:
        """The keys like Cmd and Ctrl that are down right now, whoever holds them. With one down, a letter is a shortcut and a click means something else."""
        return []

    def let_go(self, mods: list[str]) -> None:
        """Let those go, when one of them was left down."""

    def grab(self, area: Bounds | None) -> tuple["Image", Bounds]:
        """A picture of an area (or the whole screen), and the area it shows."""
        raise NotImplementedError

    def open_app(self, name: str) -> None:
        raise NotImplementedError

    def open_file(self, path: str) -> None:
        raise NotImplementedError
