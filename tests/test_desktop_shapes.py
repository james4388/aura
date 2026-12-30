"""Windows and Mac: turning what each system reports into Aura's shape, with made-up systems. Runs anywhere."""

import pytest
from test_browser import ref

from aura.desktop.hands import Desktop
from aura.desktop.mac import Mac
from aura.tools.base import ToolError
from aura.desktop.model import Action, Role
from aura.desktop.system import parse_keys
from aura.desktop.windows import RawElement as R
from aura.desktop.windows import RawWindow, Windows, key_events


class Hands:
    """A mouse and keyboard that only write down what they were told."""

    def __init__(self):
        self.did, self.at = [], (5, 5)

    def pointer(self):
        return self.at

    def __getattr__(self, name):
        return lambda *a: self.did.append((name, *a))


BTN, EDIT, TEXT, WIN, LIST, ITEM, DOC, CHECK, COMBO, PANE = 50000, 50004, 50020, 50032, 50008, 50007, 50030, 50002, 50003, 50033


class FakeWindows:
    def __init__(self):
        inv, val = frozenset({"invoke"}), frozenset({"value"})
        self.edit = R(EDIT, "", "name", rect=(100, 40, 300, 60), patterns=val, value="", live="edit")
        self.done = []
        self.root = R(WIN, "Orders", rect=(0, 0, 800, 600), children=[
            R(PANE, "", rect=(0, 30, 800, 600), children=[
                R(TEXT, "Customer:", rect=(10, 40, 90, 60)), self.edit,
                R(EDIT, "PIN", "pin", rect=(100, 70, 300, 90), patterns=val, password=True, value="1234", live="pin"),
                R(CHECK, "Rush", rect=(100, 100, 200, 120), patterns=frozenset({"toggle"}), toggle=0, live="rush"),
                R(BTN, "Dark mode", rect=(100, 130, 200, 150), patterns=frozenset({"toggle"}), toggle=1, live="dark"),
                R(BTN, "OK", rect=(10, 500, 60, 530), patterns=inv, default=True, live="ok"), R(BTN, "OK", rect=(70, 500, 120, 530), patterns=inv, live="ok2"),
                R(LIST, "Things", rect=(300, 100, 600, 400), children=[R(ITEM, f"Row {k}", rect=(300, 100 + k, 600, 110 + k), patterns=frozenset({"select"}), selected=False, live=k) for k in range(60)]),
                R(DOC, "Text", rect=(10, 420, 700, 490), value="one\ntwo", patterns=val, live="doc"),
                R(BTN, "Far", rect=(900, 40, 990, 60), patterns=inv), R(BTN, "Off", rect=(10, 540, 60, 560), patterns=inv, enabled=False)])])

    def top_windows(self):
        return [RawWindow(7, "Orders", r"C:\Program Files\Orders\orders.exe", (0, 0, 800, 600), focused=True, pid=3), RawWindow(8, "", r"C:\Windows\explorer.exe", (0, 600, 800, 640), cls="Shell_TrayWnd", pid=1),
                RawWindow(9, "", r"C:\Program Files\Orders\orders.exe", (50, 50, 150, 150), pid=3, kind=50009, cls="#32768")]

    def tree(self, handle, depth):
        return self.root if handle == 7 else R(50009, "", rect=(50, 50, 150, 150), children=[R(50011, "Print", rect=(50, 50, 150, 70), patterns=frozenset({"invoke"}), live="print")])

    def perform(self, live, action, value):
        self.done.append((live, action, value))
        if action is Action.SET_VALUE:
            self.edit.value = value


@pytest.fixture
def win():
    b, h = FakeWindows(), Hands()
    return b, h, Desktop(Windows(b, h))


def test_windows_window_as_text(win, make):
    b, h, d = win
    a = make(desktop=d)
    t = d.look(a.new_run("x"))
    print(t)
    for want in ('Window "Orders" (Orders)', "(open menu or list)", 'menu_item "Print"', 'text_field "Customer"', 'text_field "PIN" (secret', 'checkbox "Rush" (off)', 'checkbox "Dark mode" (on)',
                 'button "OK" (Enter presses this)', "… 20 more", "| two", '"Off" (disabled)'):
        assert want in t, want
    assert "1234" not in t and '"Far"' not in t and "taskbar" not in t.lower() and "Customer:" not in t


def test_windows_acts_without_the_mouse_and_types_when_it_must(win, make):
    b, h, d = win
    r = make(desktop=d).new_run("x")
    t = d.look(r)
    said, target = d.type(r, ref(t, '"Customer"'), "Ann")
    assert b.done[-1] == ("edit", Action.SET_VALUE, "Ann") and '"Customer" now reads "Ann"' in said and not [x for x in h.did if x[0] == "type"]
    assert target == {"app": "Orders", "role": "text_field", "name": "Customer"}
    _, target = d.click(r, ref(t, '"OK" (Enter'))
    assert b.done[-1][0] == "ok" and target["nth"] == 0
    d.click(r, ref(t, '"Rush"'), mouse=True)
    assert ("click", 150.0, 110.0, "left", 1) in h.did
    b.perform = lambda *a: None                      # a box that ignores the system's way: fall back to typing
    d.type(r, ref(t, '"Customer"'), "Bo")
    assert ("press", ["ctrl"], "a") in h.did and ("type", "Bo") in h.did


def test_refs_never_hit_another_thing(win, make):
    b, h, d = win
    from aura.tools.base import ToolError
    r = make(desktop=d).new_run("x")
    t = d.look(r)
    row = ref(t, '"Row 5"')
    b.root.children[0].children[7].children.pop(0)   # everything moves up one
    with pytest.raises(ToolError, match="isn't"):
        d.click(r, row)
    assert ref(d.look(r), '"Row 5"') != row


def test_risks_on_the_desktop(win, make):
    b, h, d = win
    r = make(desktop=d).new_run("x")
    t = d.look(r)
    assert d.click_risk(r, ref(t, '"OK" (Enter'))[1] == set()
    b.root.children.append(R(WIN, "Confirm", rect=(100, 100, 400, 300), children=[
        R(TEXT, "Permanently delete 3 files?", rect=(110, 110, 390, 130)), R(BTN, "Yes", rect=(110, 200, 160, 220), patterns=frozenset({"invoke"}), live="y")]))
    assert d.click_risk(r, ref(d.look(r), '"Yes"'))[1] == {"delete"}
    b.top_windows = lambda: [RawWindow(7, "Windows PowerShell", "powershell.exe", (0, 0, 800, 600), focused=True, pid=3)]
    t = d.look(r)
    assert "command" in d.type_risk(r, ref(t, '"Customer"'), "dir", True, False)[1] and "delete" in d.type_risk(r, ref(t, '"Customer"'), "rm -rf x", False, False)[1]
    assert "command" in d.press_risk(r, "Enter")[1]
    b.top_windows = lambda: [RawWindow(7, "Settings", "SystemSettings.exe", (0, 0, 800, 600), focused=True, pid=3)]
    assert d.click_risk(r, ref(d.look(r), '"Dark mode"'))[1] == {"settings"}


def test_typing_as_text():
    assert key_events("é\n") == [(0, 0xE9, 4), (0, 0xE9, 6), (0x0D, 0, 0), (0x0D, 0, 2)]
    assert len(key_events("😀")) == 4
    assert parse_keys("Ctrl+Shift+S") == (["ctrl", "shift"], "s") and parse_keys("cmd++") == (["cmd"], "+") and parse_keys("Return") == ([], "enter")
    with pytest.raises(ValueError):
        parse_keys("Hyper+X")


class El(dict):
    """A made-up Mac control."""

    __hash__ = object.__hash__

    def __eq__(self, o):
        return self is o


def el(role, kids=(), verbs=(), **a):
    e = El({"AXRole": role, "AXChildren": list(kids), "AXPosition": (10, 10), "AXSize": (50, 20), "AXEnabled": True, **{f"AX{k}": v for k, v in a.items()}})
    e.verbs = tuple(verbs)
    return e


class FakeMac:
    def __init__(self):
        self.did = []
        p = ("AXPress",)
        self.ok, self.name = el("AXButton", verbs=p, Title="Save"), el("AXTextField", TitleUIElement=el("AXStaticText", Value="Name:"), Value="")
        self.win = el("AXWindow", [
            el("AXButton", verbs=p, Subrole="AXCloseButton"), el("AXStaticText", Value="Hello there"), self.name, el("AXTextField", Subrole="AXSecureTextField", Title="PIN", Value="••••"),
            el("AXCheckBox", verbs=p, Title="Bold", Value=1), el("AXPopUpButton", verbs=("AXShowMenu", *p), Title="Size", Value="Large"), self.ok,
            el("AXOutline", [el("AXRow", [el("AXCell", [el("AXStaticText", Value="Inbox")])], Selected=True)]), el("AXSheet", [el("AXStaticText", Value="Delete this note?"), el("AXButton", verbs=p, Title="OK")])],
            Title="Notes", DefaultButton=self.ok, Size=(800, 600), Position=(0, 0))
        self.bar = el("AXMenuBar", [el("AXMenuBarItem", Title="Apple"), el("AXMenuBarItem", [el("AXMenu", [el("AXMenuItem", verbs=p, Title="New")])], verbs=p, Title="File"),
                                    el("AXMenuBarItem", [el("AXMenu", [el("AXMenuItem", verbs=p, Title="Find")])], verbs=p, Title="Edit", Selected=True)])
        self.app = el("AXApplication", Windows=[self.win], FocusedWindow=self.win, MenuBar=self.bar)

    def problem(self): return ""
    def front_pid(self): return 4
    def apps(self): return [(4, "Notes", self.app)]
    def order(self): return {}
    def number(self, w): return 1
    def same(self, a, b): return a is b
    def get(self, e, k): return e.get(k)
    def many(self, e, names): return {k: e[k] for k in names if e.get(k) is not None}
    def verbs(self, e): return e.verbs
    def can_set(self, e, k): return e["AXRole"] in ("AXTextField", "AXRow")
    def pointer(self): return (5, 5)
    def raise_window(self, *a): pass

    def set(self, e, k, v):
        self.did.append((k, v))
        e[k] = v

    def do(self, e, verb):
        self.did.append((e.get("AXTitle"), verb))


def test_mac_window_as_text_and_acts(make):
    b = FakeMac()
    d = Desktop(Mac(b))
    r = make(desktop=d).new_run("x")
    t = d.look(r)
    print(t)
    for want in ('Window "Notes" (Notes)', '"Close window"', "Hello there", 'text_field "Name:"', '"PIN" (secret', 'checkbox "Bold" (on)', 'combobox "Size" = "Large"', 'button "Save" (Enter presses this)',
                 '"Inbox" (selected)', 'menu_item "File"', 'menu_item "Find"'):
        assert want in t, want
    assert '"New"' not in t and "Apple" not in t and "••" not in t
    d.click(r, ref(t, '"Save"'))
    d.type(r, ref(t, '"Name:"'), "Ann")
    assert b.did == [("Save", "AXPress"), ("AXValue", "Ann")]
    assert d.click_risk(r, ref(t, 'button "OK"'))[1] == {"delete"}
    assert next(n for n in d.sys.tree("4.1").walk() if n.name == "PIN").role is Role.TEXT_FIELD


class BusyMac(FakeMac):
    """A program that is too busy to answer a few times, and then answers again."""

    skip, gone = 0, False

    def many(self, e, names):
        if e is self.win and self.skip:
            self.skip -= 1
            return {}
        return super().many(e, names)

    def closed(self, w):
        return self.gone


def test_a_busy_program_is_not_taken_for_a_closed_window(make):
    b = BusyMac()
    d = Desktop(Mac(b))
    r = make(desktop=d).new_run("x")
    t = d.look(r)
    for skip in (1, 2, 3):                          # once in the list of windows, or while its controls are read
        b.skip = skip
        d.type(r, ref(t, '"Name:"'), f"Ann {skip}")
        assert b.did[-1] == ("AXValue", f"Ann {skip}")
    assert d.again == 3
    b.skip = 10 ** 6
    with pytest.raises(ToolError, match="open but can't be seen now"):
        d.control(r, ref(t, '"Name:"'))
    b.gone, b.app["AXWindows"] = True, []
    with pytest.raises(ToolError, match="has closed"):
        d.control(r, ref(t, '"Name:"'))
