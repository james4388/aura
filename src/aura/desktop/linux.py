"""Linux through AT-SPI and xdotool, on X11. Aura is made for Windows and Mac; this is what its own tests drive."""

from __future__ import annotations

import os
import re
import shutil
import subprocess
from typing import TYPE_CHECKING, Any

from .model import Action, Bounds, Node, Role, State, WindowInfo
from .roles import normalize
from .system import System

if TYPE_CHECKING:
    from PIL.Image import Image

_VERB = {Action.INVOKE: ("click", "press", "activate", "jump", "clicked"), Action.TOGGLE: ("toggle", "click", "press"),
         Action.EXPAND: ("expand or contract", "expand", "press", "click"), Action.COLLAPSE: ("expand or contract", "press", "click")}
XKEY = {"enter": "Return", "tab": "Tab", "escape": "Escape", "space": "space", "backspace": "BackSpace", "delete": "Delete", "up": "Up", "down": "Down",
        "left": "Left", "right": "Right", "home": "Home", "end": "End", "pageup": "Prior", "pagedown": "Next", "+": "plus", "-": "minus", ".": "period",
        ",": "comma", "/": "slash"}


class Linux(System):
    name = "linux"

    def __init__(self) -> None:
        if not os.environ.get("DISPLAY") or not shutil.which("xdotool"):
            raise RuntimeError("no X11 screen, or xdotool is missing")
        import gi
        gi.require_version("Atspi", "2.0")
        from gi.repository import Atspi
        self.A = Atspi
        Atspi.init()
        self._live: dict[str, dict[str, Any]] = {}
        self._tops: dict[str, Any] = {}

    def _x(self, *args: Any) -> str:
        r = subprocess.run(["xdotool", *map(str, args)], capture_output=True, text=True, timeout=20)
        if r.returncode:
            raise RuntimeError(r.stderr.strip()[:200] or "xdotool failed")
        return r.stdout

    def windows(self) -> list[WindowInfo]:
        A, out = self.A, []
        desk = A.get_desktop(0)
        self._tops = {}
        for a in range(desk.get_child_count()):
            app = desk.get_child_at_index(a)
            try:
                kids = [app.get_child_at_index(i) for i in range(app.get_child_count())] if app else []
                for n, w in enumerate(kids):
                    s = w.get_state_set()
                    if not s.contains(A.StateType.SHOWING):
                        continue
                    pid, title = app.get_process_id(), w.get_name() or ""
                    key = f"{pid}.{n}"
                    self._tops[key] = w
                    role = w.get_role_name()
                    out.append(WindowInfo(key, title, (app.get_name() or "").removesuffix(".py"), self._bounds(w), s.contains(A.StateType.ACTIVE),
                                          modal=s.contains(A.StateType.MODAL) or role in ("dialog", "alert", "file chooser"), popup=role == "window" and not title, pid=pid))
            except Exception:  # noqa: BLE001 - an app closing while it is read
                continue
        out.sort(key=lambda w: (not w.popup, not w.focused, not w.modal))
        return out

    def _bounds(self, el: Any) -> Bounds | None:
        try:
            e = el.get_extents(self.A.CoordType.SCREEN)
        except Exception:  # noqa: BLE001
            return None
        return Bounds(e.x, e.y, e.width, e.height) if e and e.width > 0 else None

    def tree(self, window_id: str) -> Node:
        top = self._tops.get(window_id) or (self.windows() and self._tops.get(window_id))
        if not top:
            raise KeyError("that window is gone")
        A, live = self.A, {}

        def read(el: Any, node_id: str, parent: Role | None) -> Node:
            native, st = el.get_role_name(), el.get_state_set()
            has = lambda n: st.contains(getattr(A.StateType, n))                               # noqa: E731
            role = normalize("linux", native, parent)
            acts, verbs = set(), []
            ai = el.get_action_iface()
            if ai:
                verbs = [(A.Action.get_action_name(ai, i) or "").lower() for i in range(A.Action.get_n_actions(ai))]
            if any(v in verbs for v in _VERB[Action.INVOKE]):
                acts.add(Action.TOGGLE if role is Role.CHECKBOX else Action.INVOKE)
            if has("EXPANDABLE"):
                acts |= {Action.EXPAND, Action.COLLAPSE}
            value = None
            ti = el.get_text_iface()
            bare = role is Role.TEXT and ti and not el.get_name() and not el.get_child_count()      # a paragraph in an office app: its words are only in there
            words = A.Text.get_text(ti, 0, min(A.Text.get_character_count(ti), 20_000)) if bare else ""
            if bare and el.get_editable_text_iface() and has("EDITABLE"):
                role = Role.TEXT_FIELD
            if ti and native != "password text" and role is not Role.TEXT:
                value = A.Text.get_text(ti, 0, min(A.Text.get_character_count(ti), 20_000))
            if el.get_editable_text_iface() and has("EDITABLE") and native != "password text":
                acts.add(Action.SET_VALUE)
            if has("FOCUSABLE"):
                acts.add(Action.FOCUS)
            if has("SELECTABLE") and role in (Role.LIST_ITEM, Role.ROW, Role.TREE_ITEM, Role.TAB):
                acts.add(Action.SELECT)
            sees = role in (Role.CHECKBOX, Role.RADIO) or "check" in native
            node = Node(node_id, role, (el.get_name() or (words if role is Role.TEXT else "")).strip(), value, "password" if native == "password text" else "",
                        State(has("ENABLED") or has("SENSITIVE"), has("FOCUSED"), has("SELECTED"), has("CHECKED") if sees else None,
                              has("EXPANDED") if has("EXPANDABLE") else None, role is Role.TEXT_FIELD and not has("EDITABLE"), not has("SHOWING"), has("IS_DEFAULT")),
                        self._bounds(el), frozenset(acts), native)
            live[node_id] = el
            seen: dict[str, int] = {}
            if native == "menu" and (k := el.get_child_at_index(0)) is not None and not k.get_state_set().contains(A.StateType.SHOWING):
                return node                                      # closed: an office app has over a thousand entries in there
            if native == "table" and el.get_child_count() > 500 and (sheet := el.get_table_iface()):
                node.children = self._sheet(el, sheet, node_id, read)
                return node
            for i in range(min(el.get_child_count(), 500)):
                k = el.get_child_at_index(i)
                if k is None:
                    continue
                kind = re.sub(r"\W+", "", k.get_role_name())
                seen[kind] = seen.get(kind, -1) + 1
                node.children.append(read(k, f"{node_id}/{kind}{seen[kind]}", role))
            if node.value and "\ufffc" in node.value:            # a browser puts what is in a box into a part of its own
                node.value = " ".join(t for x in node.children if (t := x.value or x.name)) or None
            if role is Role.COMBOBOX and (on := [x.name for x in node.walk() if x is not node and x.state.selected]):
                node.value = on[0]
            return node

        root = read(top, "w", None)
        self._live[window_id] = live
        return root

    def _sheet(self, el: Any, table: Any, node_id: str, read: Any) -> list[Node]:
        """The part of a spreadsheet that can be seen, row by row, up to one row and one column past what is filled in."""
        A, area = self.A, el.get_extents(self.A.CoordType.SCREEN)
        first = el.get_component_iface().get_accessible_at_point(area.x + 3, area.y + 3, A.CoordType.SCREEN)
        if first is None:
            return []
        row, col = divmod(first.get_index_in_parent(), table.get_n_columns())
        ends = lambda cell, way: (e := cell.get_extents(A.CoordType.SCREEN)).width <= 0 or (e.x >= area.x + area.width if way else e.y >= area.y + area.height)       # noqa: E731
        cols = next((c for c in range(col, min(col + 60, table.get_n_columns())) if ends(table.get_accessible_at(row, c), 1)), col + 60)
        rows = next((r for r in range(row, min(row + 80, table.get_n_rows())) if ends(table.get_accessible_at(r, col), 0)), row + 80)

        def text(r: int, c: int) -> str:
            t = table.get_accessible_at(r, c).get_text_iface()
            return A.Text.get_text(t, 0, -1) if t else ""
        full = [(r, c) for r in range(row, rows) for c in range(col, cols) if text(r, c)]
        last_r, last_c = max((r for r, _ in full), default=row - 1) + 1, max((c for _, c in full), default=col - 1) + 1
        out = []
        for r in range(row, min(last_r + 1, rows)):
            line = Node(f"{node_id}/r{r}", Role.ROW, native_role="table row")
            line.children = [read(table.get_accessible_at(r, c), f"{node_id}/r{r}/c{c}", Role.ROW) for c in range(col, min(last_c + 1, cols))]
            out.append(line)
        return out

    def perform(self, window_id: str, node_id: str, action: Action, value: str | None = None) -> None:
        el = self._live.get(window_id, {}).get(node_id)
        if el is None:
            raise KeyError(node_id)
        if action is Action.SET_VALUE:
            if not el.get_editable_text_iface().set_text_contents(value or ""):
                raise RuntimeError("it wouldn't take the text")
        elif action is Action.FOCUS:
            if not el.get_component_iface().grab_focus():
                raise RuntimeError("it wouldn't take the focus")
        elif action is Action.SELECT:
            p = el.get_parent()
            si = p.get_selection_iface() if p else None
            if not si or not si.select_child(el.get_index_in_parent()):
                raise RuntimeError("it wouldn't be selected")
        else:
            A, ai = self.A, el.get_action_iface()
            names = [(A.Action.get_action_name(ai, i) or "").lower() for i in range(A.Action.get_n_actions(ai))]
            i = next((names.index(v) for v in _VERB.get(action, ()) if v in names), None)
            if i is None or not ai.do_action(i):
                raise RuntimeError(f"it can't {action.value}")

    def focus(self, window_id: str) -> None:
        w = next((w for w in self.windows() if w.window_id == window_id), None)
        if w is None:
            raise KeyError("that window is gone")
        if not w.focused and not w.popup:
            ids = self._x("search", "--onlyvisible", "--pid", w.pid, "--name", re.escape(w.title) or ".").split()
            if ids:
                self._x("windowactivate", "--sync", ids[-1])

    def pointer(self) -> tuple[int, int]:
        m = re.search(r"x:(-?\d+) y:(-?\d+)", self._x("getmouselocation"))
        return (int(m[1]), int(m[2])) if m else (0, 0)

    def click(self, x: float, y: float, button: str = "left", times: int = 1) -> None:
        self._x("mousemove", int(x), int(y), "click", "--repeat", times, "--delay", 60, 3 if button == "right" else 1)

    def drag(self, x: float, y: float, to_x: float, to_y: float) -> None:
        self._x("mousemove", int(x), int(y), "mousedown", 1)
        for k in range(1, 11):
            self._x("mousemove", int(x + (to_x - x) * k / 10), int(y + (to_y - y) * k / 10))
        self._x("mouseup", 1)

    def scroll(self, x: float, y: float, notches: int) -> None:
        self._x("mousemove", int(x), int(y), "click", "--repeat", max(1, abs(notches)), "--delay", 15, 5 if notches > 0 else 4)

    def type(self, text: str) -> None:
        for part in re.findall(r"[\n\t -~]+|[^\n\t -~]{1,100}", text):      # a letter the keyboard doesn't have gets a key for a moment, and an app needs time to hear of it
            self._x("type", "--clearmodifiers", "--delay", 8 if part.isascii() else 120, "--", part)

    def press(self, mods: list[str], key: str) -> None:
        self._x("key", "--clearmodifiers", "+".join([*("super" if m == "cmd" else m for m in mods), XKEY.get(key, key.upper() if key[0] == "f" and key[1:].isdigit() else key)]))

    def grab(self, area: Bounds | None) -> tuple["Image", Bounds]:
        from PIL import ImageGrab
        im = ImageGrab.grab(xdisplay=os.environ["DISPLAY"])
        if area is None:
            return im, Bounds(0, 0, *im.size)
        x, y, r, b = max(0, int(area.x)), max(0, int(area.y)), min(im.width, int(area.right)), min(im.height, int(area.bottom))
        return im.crop((x, y, r, b)), Bounds(x, y, r - x, b - y)

    def open_app(self, name: str) -> None:
        exe = shutil.which(name.lower()) or shutil.which(name.lower().replace(" ", "-"))
        if not exe:
            raise RuntimeError(f"there is no app called {name}")
        subprocess.Popen([exe], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)

    def open_file(self, path: str) -> None:
        subprocess.Popen(["xdg-open", path], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)
