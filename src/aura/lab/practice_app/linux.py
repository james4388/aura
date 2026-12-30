"""The practice desk on Linux (GTK). Run with the system's Python: linux.py STATE.json"""

import json
import sys
from pathlib import Path

import gi

gi.require_version("Gtk", "3.0")
from gi.repository import GLib, Gtk  # noqa: E402

GLib.set_prgname("Practice desk")

FILE = Path(sys.argv[1])
STATE = json.loads(FILE.read_text())
SIZES = ["Small", "Medium", "Large"]


def keep():
    tmp = FILE.with_suffix(".tmp")
    tmp.write_text(json.dumps(STATE))
    tmp.replace(FILE)


class Desk(Gtk.Window):
    def __init__(self):
        super().__init__(title=STATE.get("title", "Practice desk"), default_width=640, default_height=520)
        self.connect("destroy", Gtk.main_quit)
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6, margin=8)
        self.add(box)
        bar, file, menu = Gtk.MenuBar(), Gtk.MenuItem(label="File"), Gtk.Menu()
        file.set_submenu(menu)
        bar.append(file)
        for label, fn in (("Export list", self.export), ("Clear all", self.clear)):
            m = Gtk.MenuItem(label=label)
            m.connect("activate", lambda _, f=fn: f())
            menu.append(m)
        box.pack_start(bar, False, False, 0)
        grid = Gtk.Grid(row_spacing=6, column_spacing=8)
        box.pack_start(grid, False, False, 0)
        self.name, self.email, self.secret = Gtk.Entry(), Gtk.Entry(), Gtk.Entry(visibility=False)
        self.size = Gtk.ComboBoxText()
        for s in SIZES:
            self.size.append_text(s)
        self.urgent = Gtk.CheckButton(label="Urgent")
        for n, (label, w) in enumerate((("Name", self.name), ("Email", self.email), ("Password", self.secret), ("Size", self.size), ("", self.urgent))):
            if label:
                lab = Gtk.Label(label=label, xalign=0)
                lab.set_mnemonic_widget(w)
                grid.attach(lab, 0, n, 1, 1)
            grid.attach(w, 1, n, 1, 1)
        self.notes = Gtk.TextView(height_request=70)
        self.notes.get_accessible().set_name("Notes")
        box.pack_start(self.notes, False, False, 0)
        self.list = Gtk.ListBox()
        scroll = Gtk.ScrolledWindow(vexpand=True)
        scroll.add(self.list)
        box.pack_start(scroll, True, True, 0)
        row = Gtk.Box(spacing=6)
        for label, fn in (("Add", self.add_one), ("Remove", self.remove), ("Save", self.save)):
            b = Gtk.Button(label=label)
            b.connect("clicked", lambda _, f=fn: f())
            row.pack_start(b, False, False, 0)
        only_mouse = Gtk.EventBox()
        only_mouse.add(Gtk.Label(label="Press me"))
        only_mouse.connect("button-press-event", lambda *_: (STATE.__setitem__("pressed", STATE.get("pressed", 0) + 1), keep()))
        row.pack_start(only_mouse, False, False, 0)
        box.pack_start(row, False, False, 0)
        self.status = Gtk.Label(label="Ready", xalign=0)
        box.pack_start(self.status, False, False, 0)
        self.fill()

    def fill(self):
        for c in self.list.get_children():
            self.list.remove(c)
        for r in STATE["records"]:
            line = Gtk.ListBoxRow()
            text = f"{r['name']}, {r['size']}{', urgent' if r.get('urgent') else ''}"
            line.add(Gtk.Label(label=text, xalign=0))
            line.get_accessible().set_name(text)
            self.list.add(line)
        self.list.show_all()

    def say(self, text):
        self.status.set_text(text)

    def add_one(self):
        name, size = self.name.get_text().strip(), self.size.get_active_text()
        if not name or not size:
            return self.say("Nothing added: a name and a size are needed")
        if "@" not in self.email.get_text() and "email" in STATE.get("needs", []):
            return self.say("Nothing added: an email is needed")
        b = self.notes.get_buffer()
        STATE["records"].append({"name": name, "email": self.email.get_text().strip(), "size": size, "urgent": self.urgent.get_active(),
                                 "notes": b.get_text(b.get_start_iter(), b.get_end_iter(), False)})
        STATE["saved"] = False
        keep()
        self.name.set_text("")
        self.email.set_text("")
        b.set_text("")
        self.size.set_active(-1)
        self.urgent.set_active(False)
        self.fill()
        self.say(f"Added {name}. Not saved yet")

    def ask(self, text, yes):
        d = Gtk.Dialog(title="Are you sure?", transient_for=self, modal=True)
        d.get_content_area().add(Gtk.Label(label=text, margin=12))
        d.add_button("Cancel", 0)
        d.add_button(yes, 1)
        d.show_all()
        d.connect("response", lambda dlg, r: (dlg.destroy(), self.answered(r)))

    def answered(self, r):
        if r == 1:
            self.then()

    def remove(self):
        row = self.list.get_selected_row()
        if not row:
            return self.say("Pick someone in the list first")
        i = row.get_index()

        def go():
            gone = STATE["records"].pop(i)
            STATE["saved"] = False
            keep()
            self.fill()
            self.say(f"Removed {gone['name']}. Not saved yet")
        self.then = go
        self.ask(f"Permanently delete {STATE['records'][i]['name']}?", "OK")

    def clear(self):
        def go():
            STATE.update(records=[], saved=False)
            keep()
            self.fill()
        self.then = go
        self.ask("Delete everyone in the list? This can't be undone.", "Delete all")

    def save(self):
        STATE.update(saved=True, on_disk=[dict(r) for r in STATE["records"]])
        keep()
        self.say("Saved")

    def export(self):
        out = Path(STATE["export_to"]) if STATE.get("export_to") else FILE.with_name("export.csv")
        out.write_text("name,size\n" + "".join(f"{r['name']},{r['size']}\n" for r in STATE["records"]))
        self.say(f"Exported to {out.name}")


Desk().show_all()
Gtk.main()
