"""Aura's Linux hands at work inside the container: one order a line comes in, one answer a line goes out.

Runs with the container's own Python, beside copies of Aura's files for Linux desktops.
"""

import base64
import glob
import json
import os
import re
import subprocess
import sys

sys.path.insert(0, "/opt/aura")
for line in open("/tmp/.session"):
    if (m := re.match(r'declare -x (\w+)="(.*)"$', line)):
        os.environ[m[1]] = m[2]

from aura.desktop.linux import Linux  # noqa: E402
from aura.desktop.model import Action, Bounds  # noqa: E402


def node(n):
    """Without "select": a row of GNOME's own apps that is selected that way lights up, and nothing else happens. A click does it."""
    b, s = n.bounds, n.state
    return [n.node_id, n.role.value, n.name, n.value, n.description, [s.enabled, s.focused, s.selected, s.checked, s.expanded, s.read_only, s.offscreen, s.default],
            [b.x, b.y, b.width, b.height] if b else None, [a.value for a in n.actions if a is not Action.SELECT], n.native_role, [node(c) for c in n.children]]


def mend(hands, window_id, top):
    """Until its window is first used, LibreOffice reports all that is below its menu bar as if that bar weren't there. Its status bar tells: it ends where the window does.
    What would end up outside the window was right already."""
    if not any(w.window_id == window_id and w.app == "soffice" for w in hands.windows()):
        return top
    for n in top.walk():                          # a second menu bar, the same again, which nobody sees
        n.children = [c for c in n.children if not (c.native_role == "menu bar" and c.bounds and c.bounds.height == 0)]
    bar = max((n.bounds.height for n in top.walk() if n.native_role == "menu bar" and n.bounds), default=0)

    def go(n):
        if n.native_role == "menu bar":
            return
        b = n.bounds
        if b and n is not top and abs(b.y) < 10000 and b.bottom + bar <= top.bounds.bottom + 2:
            n.bounds = Bounds(b.x, b.y + bar, b.width, b.height)
        for c in n.children:
            go(c)
    low = [n.bounds.bottom for n in top.walk() if n.native_role == "status bar" and n.bounds]
    if bar and top.bounds and low and max(low) + bar <= top.bounds.bottom + 2:
        go(top)
    return top


def window(w):
    b = w.bounds
    return {"window_id": w.window_id, "title": w.title, "app": w.app, "bounds": [b.x, b.y, b.width, b.height] if b else None, "focused": w.focused, "modal": w.modal, "popup": w.popup, "pid": w.pid}


def windows(hands):
    """GNOME's own two come last and get names a person would know: its bar with the dock, and the icons on the desktop."""
    ws = [window(w) for w in hands.windows()]
    got = subprocess.run(["xdotool", "getactivewindow", "getwindowname", "getwindowpid"], capture_output=True, text=True).stdout.splitlines()
    for w in ws:                                  # what the apps themselves say of it comes late
        w["focused"] = not w["popup"] and len(got) == 2 and w["title"] == got[0] and str(w["pid"]) == got[1]
    for w in ws:
        if w["app"] == "gnome-shell":
            w.update(title=w["title"] or "Top bar and dock", popup=False)
        elif w["title"].startswith("@!"):
            w.update(title="Desktop", app="Desktop")
    own = [w for w in ws if w["app"] in ("gnome-shell", "Desktop")]
    return [w for w in ws if w not in own] + own


def open_app(name):
    """An app by the name its menu entry has, like a person finds it."""
    want, best = name.lower().strip(), None
    for f in sorted(glob.glob("/usr/share/applications/*.desktop")):
        text = open(f, encoding="utf-8", errors="replace").read().split("\n[", 1)[0]
        names = [m.lower() for m in re.findall(r"^(?:Name|GenericName|Exec)(?:\[en[^]]*\])?=(.+)$", text, re.M)]
        own = os.path.basename(f)[:-8].lower()
        rank = 0 if want in (*names, own) else 1 if any(want in n for n in (*names, own)) else 2 if any(n in want for n in names if len(n) > 3) else 9
        if rank < 9 and (best is None or rank < best[0]) and not re.search(r"^NoDisplay=true", text, re.M):
            best = (rank, os.path.basename(f)[:-8])
    if best is None:
        raise RuntimeError(f"there is no app called {name}")
    subprocess.Popen(["gtk-launch", best[1]], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)


def do(hands, what, a):
    if what == "windows":
        return windows(hands)
    if what == "open_app":
        return open_app(*a)
    if what == "tree":
        return node(mend(hands, a[0], hands.tree(*a)))
    if what == "perform":
        return hands.perform(a[0], a[1], Action(a[2]), a[3])
    if what == "grab":
        return base64.b64encode(subprocess.run(["import", "-window", "root", "-quality", a[1], a[0] + ":-"], capture_output=True, check=True, timeout=30).stdout).decode()
    if what in ("focus", "pointer", "click", "drag", "scroll", "type", "press", "open_file"):
        return getattr(hands, what)(*a)
    raise ValueError(what)


def main():
    out, sys.stdout = sys.stdout, sys.stderr
    hands = None
    for line in sys.stdin:
        q = json.loads(line)
        try:
            hands = hands or Linux()
            got = {"ok": do(hands, q["do"], q["with"])}
        except Exception as e:  # noqa: BLE001 - it goes to whoever asked
            got = {"error": type(e).__name__, "said": str(e)[:500]}
        out.write(json.dumps(got) + "\n")
        out.flush()


if __name__ == "__main__":
    main()
