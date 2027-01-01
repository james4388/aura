"""Working in the computer's own programs: windows as text, controls by ref, a picture when text isn't enough."""

from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING, Any

from ..gate import BLIND, READ_OUTSIDE, button_risks, inside
from .base import Out, Tool, ToolError, b, fields_of, i, s
from .files import guarded, resolve

if TYPE_CHECKING:
    from ..loop import Run

#: Files that run when opened.
RUNS = {".exe", ".msi", ".bat", ".cmd", ".com", ".ps1", ".vbs", ".js", ".jse", ".wsf", ".scr", ".lnk", ".url", ".reg", ".hta", ".jar", ".app", ".pkg", ".dmg", ".command",
        ".sh", ".py", ".pyw", ".scpt", ".workflow", ".desktop", ".run", ".appimage", ".deb", ".rpm", ".msix", ".appx", ".webloc"}


def _d(run: "Run") -> Any:
    return run.aura.desktop


def desktop_windows(run: "Run") -> str:
    wins = [w for w in _d(run).windows() if not w.popup]
    return run.outside("open windows", "\n".join(
        f'{n}. "{w.title}" ({w.app}{", in front" if w.focused else ""}{", minimized" if w.minimized else ""})' for n, w in enumerate(wins, 1)) or "none")


def desktop_look(run: "Run", window: str = "", part: str = "") -> str:
    return _d(run).look(run, window, part) + _own_browser(run)


def _own_browser(run: "Run") -> str:
    """Aura's own browser can be worked like any window, but far slower: say so, unless its page crashed too often to be worked any other way."""
    b, v = run.aura._browser, _d(run).views.get(run.id)
    if v is None or b is None or not b.pid or b.own or v.window.pid != b.pid or any(p.left for p in b.pages.get(run.id, [])):
        return ""
    return "\n(This is Aura's own browser. browser_look, browser_click and browser_fill work the page itself: they are faster and surer than the desktop tools, and browser_fill fills in many boxes in one step.)"


def _as_file(run: "Run", what: str) -> Path | None:
    p = resolve(run, what)
    return p if ("/" in what or "\\" in what or "." in what) and p.exists() else None


def desktop_open(run: "Run", what: str) -> str:
    f = _as_file(run, what)
    if f and f.suffix.lower() in RUNS:
        raise ToolError("that file is a program or a script. Run it with run_command, or open an app by its name")
    return _d(run).open(run, str(f) if f else what, bool(f))


def _open_risk(run: "Run", a: dict[str, Any]) -> tuple[str, set[str], str]:
    f = _as_file(run, a["what"])
    return f"Open {f or a['what']}", {READ_OUTSIDE} | guarded(run, f) if f and not inside(f, run.may_read()) else set(), ""


def desktop_click(run: "Run", ref: str, times: int = 1, right: bool = False, mouse: bool = False) -> Out:
    text, target = _d(run).click(run, ref, times, right, mouse)
    return Out(text, target=target)


def desktop_type(run: "Run", ref: str, text: str, enter: bool = False, append: bool = False) -> Out:
    said, target = _d(run).type(run, ref, text, enter, append)
    return Out(said, target=target)


def desktop_fill(run: "Run", fields: list[dict[str, Any]], click: str = "") -> Out:
    said, target = _d(run).fill(run, fields_of(fields), click)
    return Out(said, target=target)


def desktop_press(run: "Run", keys: str) -> str:
    return _d(run).press(run, keys)


def desktop_scroll(run: "Run", ref: str = "", up: bool = False, screens: int = 1) -> str:
    return _d(run).scroll(run, ref, up, screens)


def desktop_picture(run: "Run", window: str = "", whole_screen: bool = False) -> Out:
    text, im = _d(run).picture(run, window, whole_screen)
    return Out(text, [im])


def desktop_click_at(run: "Run", x: int, y: int, times: int = 1, right: bool = False) -> str:
    return _d(run).click_at(run, x, y, times, right)


def _at_risk(run: "Run", a: dict[str, Any]) -> tuple[str, set[str], str]:
    d = _d(run)
    _, _, w, n, root = d.point(run, a["x"], a["y"])
    if w is None or n is None or not n.name:
        return f"Click a spot in {w.app if w else 'the desktop'} that has no name I can read", {BLIND}, ""
    near, modal = d.around(w, root, n)
    return f'Click "{n.name}" in {w.app}', button_risks(n.name, near, role=n.role.value, app=w.app, modal=modal), near[:900]


def desktop_drag(run: "Run", x: int, y: int, to_x: int, to_y: int) -> str:
    return _d(run).drag(run, x, y, to_x, to_y)


def desktop_wait(run: "Run", text: str, gone: bool = False, seconds: int = 20) -> str:
    return _d(run).wait(run, text, gone, seconds)


REF = s("The control's ref from the window, like d12")
XY = {"x": i("Across, in the last picture"), "y": i("Down, in the last picture")}
TOOLS = [
    Tool("desktop_open", "Open an app by its name, or a file with the app it belongs to, and read its window.", {"what": s("App name or file path")}, desktop_open, ["what"],
         group="ui", risk=_open_risk),
    Tool("desktop_look", "Read a window: its text, and a ref like [d12] for each control. Without a name, the window you are in.",
         {"window": s("Part of its title, or the app's name"), "part": s("A ref: only that part, in full")}, desktop_look, reads=True),
    Tool("desktop_windows", "List the open windows.", {}, desktop_windows, reads=True),
    Tool("desktop_click", "Click a control. You get back what changed.",
         {"ref": REF, "times": i("2 for a double click"), "right": b("Right click"), "mouse": b("Use the real mouse, for a control that ignored a normal click")}, desktop_click, ["ref"],
         group="ui", risk=lambda run, a: _d(run).click_risk(run, a["ref"])),
    Tool("desktop_type", "Replace the text in a box or a document.", {"ref": REF, "text": s("What to type"), "enter": b("Press Enter after"), "append": b("Add at the end instead")},
         desktop_type, ["ref", "text"], group="ui", risk=lambda run, a: _d(run).type_risk(run, a["ref"], a["text"], a.get("enter", False), a.get("append", False))),
    Tool("desktop_fill", "Fill in several boxes and lists of one window in one step, and then click its button if you want. Quicker than one box at a time.",
         {"fields": {"type": "array", "description": "The boxes, in order", "items": {"type": "object", "properties": {"ref": REF, "text": s("What to type, or the words of the choice in a list")},
                                                                                     "required": ["ref", "text"], "additionalProperties": False}},
          "click": s("The ref of the button to click after that. Leave it out to look first")},
         desktop_fill, ["fields"], group="ui", risk=lambda run, a: _d(run).fill_risk(run, fields_of(a["fields"]), a.get("click", ""))),
    Tool("desktop_press", "Press a key or a shortcut in the window you are in, like Enter, Escape, Ctrl+S or Cmd+S. Shortcuts are often the shortest way.", {"keys": s("Keys")},
         desktop_press, ["keys"], group="ui", risk=lambda run, a: _d(run).press_risk(run, a["keys"])),
    Tool("desktop_scroll", "Scroll a window, or the list a ref is in.", {"ref": s("A ref inside it"), "up": b("Up instead of down"), "screens": i("How many screens, default 1")},
         desktop_scroll, group="ui"),
    Tool("desktop_picture", "See a window as a picture, for programs that show no controls, charts and layout.", {"window": s("Which window"), "whole_screen": b("Everything on the screen")},
         desktop_picture, reads=True),
    Tool("desktop_click_at", "Click a spot in the last picture. Only when no ref covers it.", {**XY, "times": i("2 for a double click"), "right": b("Right click")}, desktop_click_at,
         ["x", "y"], group="ui", risk=_at_risk),
    Tool("desktop_drag", "Drag from one spot in the last picture to another.", {**XY, "to_x": i("Across, where to"), "to_y": i("Down, where to")}, desktop_drag, ["x", "y", "to_x", "to_y"],
         group="ui", risk=lambda run, a: ("Drag something in the window", {BLIND}, "")),
    Tool("desktop_wait", "Wait for words to appear in the window, or to go away.", {"text": s("The words"), "gone": b("Wait until they are gone"), "seconds": i("Longest wait, default 20")},
         desktop_wait, ["text"], reads=True),
]
