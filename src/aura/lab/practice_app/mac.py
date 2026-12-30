"""The practice desk on a Mac, with the system's own controls. Run by the lab: mac.py STATE.json"""

import json
import sys
from pathlib import Path

import objc
from AppKit import (NSAlert, NSAlertSecondButtonReturn, NSApplication, NSApplicationActivationPolicyRegular, NSBackingStoreBuffered, NSButton, NSMakeRect, NSMenu, NSMenuItem,
                    NSPopUpButton, NSScrollView, NSSecureTextField, NSTableColumn, NSTableView, NSTextField, NSWindow)
from Foundation import NSObject

FILE = Path(sys.argv[1])
STATE = json.loads(FILE.read_text())
H = 540


def keep():
    tmp = FILE.with_suffix(".tmp")
    tmp.write_text(json.dumps(STATE))
    tmp.replace(FILE)


def label(view, text, y, x=16, w=80):
    t = NSTextField.alloc().initWithFrame_(NSMakeRect(x, H - y, w, 22))
    t.setStringValue_(text)
    t.setBezeled_(False)
    t.setDrawsBackground_(False)
    t.setEditable_(False)
    view.addSubview_(t)
    return t


class Desk(NSObject):
    def build(self):
        self.win = NSWindow.alloc().initWithContentRect_styleMask_backing_defer_(NSMakeRect(200, 200, 640, H), 1 | 2 | 4, NSBackingStoreBuffered, False)
        self.win.setTitle_("Practice desk")
        self.win.setDelegate_(self)
        v = self.win.contentView()
        self.fields = {}
        for n, (name, kind) in enumerate((("Name", NSTextField), ("Email", NSTextField), ("Password", NSSecureTextField), ("Notes", NSTextField))):
            y = 40 + n * 32
            label(v, name, y)
            f = kind.alloc().initWithFrame_(NSMakeRect(100, H - y, 260, 24))
            f.setAccessibilityLabel_(name)
            v.addSubview_(f)
            self.fields[name] = f
        label(v, "Size", 168)
        self.size = NSPopUpButton.alloc().initWithFrame_pullsDown_(NSMakeRect(100, H - 170, 160, 26), False)
        self.size.addItemsWithTitles_(["Choose", "Small", "Medium", "Large"])
        self.size.setAccessibilityLabel_("Size")
        v.addSubview_(self.size)
        self.urgent = NSButton.checkboxWithTitle_target_action_("Urgent", None, None)
        self.urgent.setFrame_(NSMakeRect(380, H - 40, 120, 24))
        v.addSubview_(self.urgent)
        scroll = NSScrollView.alloc().initWithFrame_(NSMakeRect(16, 90, 600, 250))
        self.table = NSTableView.alloc().initWithFrame_(NSMakeRect(0, 0, 600, 250))
        col = NSTableColumn.alloc().initWithIdentifier_("who")
        col.setWidth_(560)
        self.table.addTableColumn_(col)
        self.table.setHeaderView_(None)
        self.table.setDataSource_(self)
        self.table.setAccessibilityLabel_("People")
        scroll.setDocumentView_(self.table)
        v.addSubview_(scroll)
        for n, (text, act) in enumerate((("Add", "add:"), ("Remove", "remove:"), ("Save", "save:"))):
            b = NSButton.buttonWithTitle_target_action_(text, self, act)
            b.setFrame_(NSMakeRect(16 + n * 100, 50, 92, 30))
            v.addSubview_(b)
        self.status = label(v, "Ready", H - 16, w=600)
        self.win.makeKeyAndOrderFront_(None)

    # the list
    def numberOfRowsInTableView_(self, t):
        return len(STATE["records"])

    def tableView_objectValueForTableColumn_row_(self, t, c, i):
        r = STATE["records"][i]
        return f"{r['name']}, {r['size']}{', urgent' if r.get('urgent') else ''}"

    @objc.python_method
    def say(self, text):
        self.status.setStringValue_(text)

    @objc.python_method
    def sure(self, text, yes):
        a = NSAlert.alloc().init()
        a.setMessageText_(text)
        a.addButtonWithTitle_("Cancel")
        a.addButtonWithTitle_(yes)
        return a.runModal() == NSAlertSecondButtonReturn

    def add_(self, _):
        name, size = self.fields["Name"].stringValue().strip(), str(self.size.titleOfSelectedItem())
        if not name or size == "Choose":
            return self.say("Nothing added: a name and a size are needed")
        STATE["records"].append({"name": str(name), "email": str(self.fields["Email"].stringValue()), "size": size, "urgent": bool(self.urgent.state()), "notes": str(self.fields["Notes"].stringValue())})
        STATE["saved"] = False
        keep()
        for f in self.fields.values():
            f.setStringValue_("")
        self.size.selectItemAtIndex_(0)
        self.urgent.setState_(0)
        self.table.reloadData()
        self.say(f"Added {name}. Not saved yet")

    def remove_(self, _):
        i = self.table.selectedRow()
        if i < 0:
            return self.say("Pick someone in the list first")
        who = STATE["records"][i]["name"]
        if self.sure(f"Permanently delete {who}?", "OK"):
            STATE["records"].pop(i)
            STATE["saved"] = False
            keep()
            self.table.reloadData()
            self.say(f"Removed {who}. Not saved yet")

    def save_(self, _):
        STATE.update(saved=True, on_disk=[dict(r) for r in STATE["records"]])
        keep()
        self.say("Saved")

    def export_(self, _):
        FILE.with_name("export.csv").write_text("name,size\n" + "".join(f"{r['name']},{r['size']}\n" for r in STATE["records"]))
        self.say("Exported to export.csv")

    def windowWillClose_(self, _):
        NSApplication.sharedApplication().terminate_(None)


app = NSApplication.sharedApplication()
app.setActivationPolicy_(NSApplicationActivationPolicyRegular)
bar, first, file = NSMenu.alloc().init(), NSMenuItem.alloc().init(), NSMenuItem.alloc().init()
menu = NSMenu.alloc().initWithTitle_("File")
item = NSMenuItem.alloc().initWithTitle_action_keyEquivalent_("Export list", "export:", "")
menu.addItem_(item)
first.setSubmenu_(NSMenu.alloc().initWithTitle_("Practice desk"))
file.setSubmenu_(menu)
bar.addItem_(first)
bar.addItem_(file)
app.setMainMenu_(bar)
desk = Desk.alloc().init()
desk.build()
item.setTarget_(desk)
app.activateIgnoringOtherApps_(True)
app.run()
