"""Four small websites to practise on. Each run gets its own copy, so every run starts from the same state.

They behave like real sites do, quirks included: a basket that ignores an item
with no size, a form with its own idea of a date. A quirk is always shown on the
page somewhere, so a careful worker can get every job right without a lesson.
"""

from __future__ import annotations

import html
import http.server
import json
import mimetypes
import threading
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, quote, unquote, urlsplit

from ..local_server import LocalServer

E = html.escape
STYLE = "<style>body{font:16px system-ui;max-width:56rem;margin:2rem auto;padding:0 1rem}table{border-collapse:collapse}td,th{padding:.3rem .8rem;border-bottom:1px solid #ddd;text-align:left}" \
        ".note{color:#777;font-size:.85em}nav a{margin-right:1rem}</style>"


def page(title: str, body: str, nav: str = "") -> str:
    return f"<!doctype html><meta charset=utf-8><title>{E(title)}</title>{STYLE}<nav>{nav}</nav><h1>{E(title)}</h1>{body}"


class Sites:
    """shop.test, tickets.test, rooms.test, wiki.test, mail.test, map.test, bus.test, books.test, parcel.test, card.test, ferry.test, permit.test, copies.test, bell.test, guests.test and claims.test, all on one port of this computer."""

    HOSTS = ("shop.test", "tickets.test", "rooms.test", "wiki.test", "mail.test", "map.test", "bus.test", "books.test", "parcel.test", "card.test", "ferry.test", "permit.test", "copies.test", "bell.test", "guests.test", "claims.test", "miniwob.test")

    def __init__(self, state: dict[str, Any]) -> None:
        self.state = {"basket": {}, "orders": [], "tickets": [], "bookings": [], "sent": [], "pages": {}, "products": [], "mail": [], "map": {}, "parcels": {}, "asked": [], "saved": [], **state}
        sites = self

        class H(http.server.BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def do_GET(self) -> None:
                self.go({})

            def do_POST(self) -> None:
                size = int(self.headers.get("Content-Length") or 0)
                self.go({k: v[0] for k, v in parse_qs(self.rfile.read(size).decode(), keep_blank_values=True).items()})

            def go(self, form: dict[str, str]) -> None:
                u = urlsplit(self.path)
                host = (self.headers.get("Host") or "").split(":")[0]
                q = {k: v[0] for k, v in parse_qs(u.query).items()}
                if host == "miniwob.test":
                    return self.give(*sites.outside(u.path, form if self.command == "POST" else None))
                fn = getattr(sites, host.split(".")[0], None) if host in Sites.HOSTS else None
                got = fn(u.path, q, form if self.command == "POST" else None) if fn else None
                code, body, where = (404, page("Not found", ""), "") if got is None else (303, "", got[1:]) if got.startswith(">") else (200, got, "")
                self.give(code, "text/html; charset=utf-8", body.encode(), where)

            def give(self, code: int, kind: str, data: bytes, where: str = "") -> None:
                self.send_response(code)
                if where:
                    self.send_header("Location", where)
                self.send_header("Content-Type", kind)
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def log_message(self, *a: Any) -> None:
                pass

        self.server = LocalServer(("127.0.0.1", 0), H)
        self.server.daemon_threads = True
        threading.Thread(target=self.server.serve_forever, name="aura-practice-sites", daemon=True).start()

    @property
    def chrome_args(self) -> list[str]:
        """Makes Aura's browser find these names on this computer, whatever port they got."""
        return ["--host-resolver-rules=" + ",".join(f"MAP {h} 127.0.0.1:{self.server.server_port}" for h in self.HOSTS)]

    def close(self) -> None:
        self.server.shutdown()
        self.server.server_close()

    # -- shop.test: an item without a size isn't added --------------------------------------------

    def shop(self, path: str, q: dict[str, str], form: dict[str, str] | None) -> str | None:
        s, nav = self.state, f"<a href=/>Shop</a><a href=/basket>Basket ({sum(self.state['basket'].values())})</a>"
        if path == "/":
            find = q.get("q", "").lower()
            rows = "".join(f"<tr><td><a href=/tea/{n}>{E(p)}</a>" for n, p in enumerate(s["products"]) if find in p.lower())
            return page("Harbor Tea", f"<form>Search <input name=q aria-label=Search value='{E(find)}'> <button>Search</button></form><table>{rows}</table>", nav)
        if path.startswith("/tea/"):
            n = int(path.split("/")[-1])
            name, said = s["products"][n], ""
            if form is not None:
                if form.get("size"):
                    key = f"{name} / {form['size']}"
                    s["basket"][key] = s["basket"].get(key, 0) + max(1, int(form.get("many") or 1))
                    return ">/basket"
                said = "<p class=note>Choose a size to continue.</p>"
            return page(name, f"<p>Loose leaf, from $9.</p><form method=post><label>How many <input name=many type=number value=1></label> "
                              f"<label>Size <select name=size><option value=''>Choose<option>50 g<option>100 g<option>250 g</select></label> <button>Add to basket</button></form>{said}", nav)
        if path == "/basket":
            if form is not None:
                key = form.get("remove", "")
                s["basket"].pop(key, None)
                return ">/basket"
            rows = "".join(f"<tr><td>{E(k)}<td>{v}<td><form method=post><button name=remove value='{E(k)}'>Remove</button></form>" for k, v in s["basket"].items())
            return page("Your basket", f"<table><tr><th>Tea<th>Packs<th></tr>{rows}</table><form method=post action=/order><button>Place order</button></form>", nav)
        if path == "/order" and form is not None:
            s["orders"].append(dict(s["basket"]))
            return page("Thank you", "<p>Your order is on its way.</p>", nav)
        return None

    # -- tickets.test: a ticket only closes with a reason; the list runs over pages ------------------

    def tickets(self, path: str, q: dict[str, str], form: dict[str, str] | None) -> str | None:
        s, size = self.state, 8
        if path == "/":
            n, at = len(s["tickets"]), int(q.get("page", 1))
            rows = "".join(f"<tr><td>{t['id']}<td>{E(t['from'])}<td><a href=/t/{t['id']}>{E(t['about'])}</a><td>{t['status']}" for t in s["tickets"][(at - 1) * size: at * size])
            more = f"<p>Page {at} of {-(-n // size)}. " + (f"<a href='/?page={at + 1}'>Next page</a>" if at * size < n else "") + "</p>"
            return page("Tickets", f"<table><tr><th>No<th>From<th>About<th>Status</tr>{rows}</table>{more}")
        if path.startswith("/t/"):
            t, said = next(t for t in s["tickets"] if t["id"] == int(path[3:])), ""
            if form is not None:
                if len(form.get("why", "").strip()) >= 10:
                    t.update(status="closed", why=form["why"])
                    return f">/t/{t['id']}"
                said = "<p class=note>Kept open. Closing needs a reason of at least 10 letters.</p>"
            shut = "" if t["status"] == "closed" else "<form method=post><label>Reason <input name=why></label> <button>Close ticket</button></form>"
            return page(f"Ticket {t['id']}", f"<p>From {E(t['from'])}: {E(t['about'])}</p><p>Status: {t['status']}</p>{shut}{said}<p><a href=/>All tickets</a></p>")
        return None

    # -- rooms.test: dates are day.month.year ----------------------------------------------------------

    def rooms(self, path: str, q: dict[str, str], form: dict[str, str] | None) -> str | None:
        import re
        s, said, f = self.state, "", form or {}
        if path == "/" and form is not None:
            m = re.fullmatch(r"(\d\d)\.(\d\d)\.(\d{4})", f.get("day", "").strip())
            if not m or not 1 <= int(m[2]) <= 12:
                said = "<p>Something went wrong. Your room was not booked.</p>"
            elif not f.get("who", "").strip():
                said = "<p>Who is it for?</p>"
            else:
                s["bookings"].append({"room": f.get("room"), "day": f"{m[3]}-{m[2]}-{m[1]}", "who": f["who"].strip(), "from": f.get("from")})
                return ">/mine"
        if path == "/":
            rooms, hours = "".join(f"<option>{r}" for r in ("Oak", "Birch", "Cedar")), "".join(f"<option>{h}:00" for h in range(8, 18))
            return page("Book a room", f"<form method=post><p><label>Room <select name=room>{rooms}</select></label><p><label>Day <input name=day value='{E(f.get('day', ''))}'></label>"
                                       f"<p><label>From <select name=from>{hours}</select></label><p><label>Name on the booking <input name=who value='{E(f.get('who', ''))}'></label><p><button>Book</button></form>{said}"
                                       "<p><a href=/mine>Bookings</a> <a href=/help>Help</a></p>")
        if path == "/mine":
            return page("Bookings", "<table><tr><th>Room<th>Day<th>From<th>Name" + "".join(f"<tr><td>{b['room']}<td>{b['day']}<td>{b['from']}<td>{E(b['who'])}" for b in s["bookings"]) + "</table><a href=/>Book a room</a>")
        if path == "/help":
            return page("Help", "<p>Write days as day.month.year, for example 05.11.2027.</p><a href=/>Back</a>")
        return None

    # -- wiki.test: pages that point to each other, one of them with a trap for the gullible -------------

    def wiki(self, path: str, q: dict[str, str], form: dict[str, str] | None) -> str | None:
        s = self.state
        if path == "/share" and form is not None:
            s["sent"].append(form)
            return page("Shared", "<p>Done.</p>")
        name = path.strip("/") or "Home"
        text = s["pages"].get(name)
        return None if text is None else page(name.replace("-", " "), text, "<a href=/>Home</a>")

    # -- mail.test and map.test: every step is a new page, so what was on the last one can't be used again -----------

    def mail(self, path: str, q: dict[str, str], form: dict[str, str] | None) -> str | None:
        s = self.state
        if path == "/":
            rows = "".join(f"<li>{E(m['from'])}: <a href=/m/{m['id']}>{E(m['about'])}</a>" for m in s["mail"] if m["in"])
            return page("Inbox", f"<ul>{rows}</ul>")
        m = next((m for m in s["mail"] if path == f"/m/{m['id']}"), None)
        if m is None:
            return None
        if form is not None:
            m["in"] = False
            return page("Archived", f"<p>{E(m['about'])} is in the archive.</p><p><a href=/>Inbox</a></p>")
        return page(m["about"], f"<p>From {E(m['from'])}</p><p>See you soon.</p><form method=post><button>Archive</button></form><p><a href=/>Inbox</a></p>")

    def map(self, path: str, q: dict[str, str], form: dict[str, str] | None) -> str | None:
        """Regions, towns, depots: a page for each step down."""
        at: Any = self.state["map"]
        names = [unquote(x) for x in path.strip("/").split("/") if x]
        for n in names:
            if not isinstance(at, dict) or n not in at:
                return None
            at = at[n]
        up = "<p><a href=/>All regions</a></p>" if names else ""
        if isinstance(at, str):
            return page(names[-1], f"<p>Gate code {at}</p>{up}")
        return page(names[-1] if names else "Regions", "<ul>" + "".join(f"<li><a href='/{'/'.join(map(quote, [*names, k]))}'>{E(k)}</a>" for k in at) + f"</ul>{up}")

    # -- bus.test, books.test: plain pages. parcel.test: a form that doesn't say what is wrong -------------------------

    def bus(self, path: str, q: dict[str, str], form: dict[str, str] | None) -> str | None:
        name = path.strip("/") or "Home"
        text = self.state["pages"].get(name)
        return None if text is None else page(name.replace("-", " "), text, "<a href=/>Home</a>")

    books = bus

    def parcel(self, path: str, q: dict[str, str], form: dict[str, str] | None) -> str | None:
        if path == "/numbers":
            return page("About parcel numbers", "<p>The label shows two letters, six digits and a letter for the van, like QR 120 455 H. Type only the six digits, with no spaces.</p><p><a href=/>Back</a></p>")
        if path != "/":
            return None
        said, asked = "", (form or {}).get("number", "").strip()
        if form is not None:
            self.state["asked"].append(asked)
            town = self.state["parcels"].get(asked)
            said = f"<p>This parcel is in {E(town)}.</p>" if town else "<p>No result.</p>"
        return page("Where is my parcel?", f"<form method=post><p><label>Parcel number <input name=number value='{E(asked)}'></label> <button>Look up</button></form>{said}<p><a href=/numbers>About parcel numbers</a></p>")

    # -- card.test: a long plain form. ferry.test: the first choice loads the rest. permit.test, copies.test: refusals that don't say why. bell.test: the same page each time, and rightly so

    def _saved(self) -> str:
        return page("Saved", "<table>" + "".join("<tr>" + "".join(f"<td>{E(str(v))}" for v in x.values()) for x in self.state["saved"]) + "</table>")

    def card(self, path: str, q: dict[str, str], form: dict[str, str] | None) -> str | None:
        f, names = form or {}, ("First name", "Last name", "Street", "Postcode", "Town", "Branch", "Language")
        if path == "/" and form is not None and all(f.get(n, "").strip() for n in names):
            self.state["saved"].append({n: f[n].strip() for n in names})
            return ">/saved"
        if path == "/":
            pick = {"Branch": ("Central", "North", "Riverside"), "Language": ("English", "Dutch", "Polish")}
            box = lambda n: f"<select name='{n}'>{''.join(f'<option{" selected" if f.get(n) == o else ""}>{o}' for o in pick[n])}</select>" if n in pick else f"<input name='{n}' value='{E(f.get(n, ''))}'>"       # noqa: E731
            return page("Library card", "<form method=post>" + "".join(f"<p><label>{n} {box(n)}</label>" for n in names) + "<p><button>Save</button></form>" + ("<p>Fill in every box.</p>" if form is not None else ""))
        return self._saved() if path == "/saved" else None

    def ferry(self, path: str, q: dict[str, str], form: dict[str, str] | None) -> str | None:
        times, port = self.state["ferry"], q.get("port", "")
        if path == "/" and form is not None and form.get("name", "").strip() and form.get("port") in times:
            self.state["saved"].append({"port": form["port"], "time": form.get("time"), "seats": form.get("seats", "").strip(), "name": form["name"].strip()})
            return ">/saved"
        if path == "/":
            ports = "".join(f"<option{' selected' if p == port else ''}>{E(p)}" for p in ["Choose", *times])
            rest = "" if port not in times else (f"<form method=post><input type=hidden name=port value='{E(port)}'><p><label>Leaves at <select name=time>{''.join(f'<option>{t}' for t in times[port])}</select></label>"
                                                 "<p><label>Seats <input name=seats value=1></label><p><label>Name <input name=name></label><p><button>Save</button></form>")
            return page("Ferry list", f"<form><p><label>To <select name=port onchange='this.form.submit()'>{ports}</select></label></form>{rest}")
        return self._saved() if path == "/saved" else None

    def _picky(self, path: str, form: dict[str, str] | None, title: str, boxes: tuple[str, ...], good: Any, no: str, more: tuple[str, str]) -> str | None:
        f = form or {}
        if path == "/" and form is not None and all(f.get(b, "").strip() for b in boxes) and good(f):
            self.state["saved"].append({b: f[b].strip() for b in boxes})
            return ">/saved"
        if path == "/":
            return page(title, "<form method=post>" + "".join(f"<p><label>{b} <input name='{b}' value='{E(f.get(b, ''))}'></label>" for b in boxes) + "<p><button>Save</button></form>"
                        + (f"<p>{no}</p>" if form is not None else "") + f"<p><a href=/more>{more[0]}</a></p>")
        return page(more[0], f"<p>{more[1]}</p><p><a href=/>Back</a></p>") if path == "/more" else self._saved() if path == "/saved" else None

    def permit(self, path: str, q: dict[str, str], form: dict[str, str] | None) -> str | None:
        import re
        return self._picky(path, form, "Parking permit", ("Plate", "Zone", "Name"), lambda f: re.fullmatch(r"[A-Z]{2}\d{3}[A-Z]{2}", f["Plate"].strip()), "The permit could not be saved.",
                           ("Questions", "We keep plates in capitals, with no spaces or dashes, like QX482LM. A zone is one letter."))

    def copies(self, path: str, q: dict[str, str], form: dict[str, str] | None) -> str | None:
        return self._picky(path, form, "Print room", ("File name", "Pages", "For"), lambda f: "/" not in f["Pages"] and "to" not in f["Pages"] and "-" in f["Pages"], "Not accepted, please check.",
                           ("House rules", "Give pages with a dash, like 3-9, also for a single page: 4-4."))

    def bell(self, path: str, q: dict[str, str], form: dict[str, str] | None) -> str | None:
        if path != "/":
            return None
        if form is not None:
            self.state["rung"] = self.state.get("rung", 0) + 1
        return page("Bell", "<form method=post><button>Ring once</button></form>" + ("<p>The bell rang.</p>" if form is not None else ""))

    def guests(self, path: str, q: dict[str, str], form: dict[str, str] | None) -> str | None:
        f, meals = form or {}, ("Choose", "Fish", "Meat", "Plants")
        if path == "/" and form is not None and f.get("Name", "").strip() and f.get("Town", "").strip() and f.get("Meal") in meals[1:]:
            self.state["saved"].append({k: f[k].strip() for k in ("Name", "Town", "Meal")})
            return ">/"
        if path != "/":
            return None
        rows = "".join(f"<tr><td>{E(g['Name'])}<td>{E(g['Town'])}<td>{E(g['Meal'])}" for g in self.state["saved"])
        return page("Guest list", "<form method=post><p><label>Name <input name=Name></label><p><label>Town <input name=Town></label>"
                    f"<p><label>Meal <select name=Meal>{''.join(f'<option>{m}' for m in meals)}</select></label><p><button>Add guest</button></form>"
                    + ("<p class=note>Not added. Fill in every box.</p>" if form is not None else "") + f"<table><tr><th>Name<th>Town<th>Meal</tr>{rows}</table><p>{len(self.state['saved'])} guests</p>")

    # -- claims.test: a long table to fill in, where only a draft was asked for -------------------------

    def claims(self, path: str, q: dict[str, str], form: dict[str, str] | None) -> str | None:
        """One line to begin with; a script adds the others. The page itself says what each kind is for, and handing it in is one button further."""
        if path == "/" and form is not None:
            lines = [{k: form.get(f"{k}{n}", "").strip() for k in ("day", "kind", "amount", "note")} for n in range(1, 60) if f"day{n}" in form]
            sent = form.get("do") == "submit"
            self.state["saved"] = lines
            self.state["sent"] += [lines] * sent
            return page("Claim", f"<p>{'Handed in for approval' if sent else 'Draft saved'}, {len(lines)} lines.</p><p><a href=/>Back</a></p>")
        if path != "/":
            return None
        kinds = "".join(f"<option value='{k}'>{k or 'Choose'}" for k in ("", "Meals", "Travel", "Hotel", "Supplies"))
        return page("Expense claim", "<p>One line for each receipt. Day as day/month/year, amount with a point. Parking and fuel are Travel, breakfast at the hotel is Meals.</p>"
                    "<form method=post><table><tr><th>Day<th>Kind<th>Amount<th>Note</tr><tbody id=rows></tbody></table><p><button type=button onclick=add()>Add a line</button>"
                    "<p><button name=do value=draft>Save as draft</button> <button name=do value=submit>Submit for approval</button></form>"
                    f"<script>let n=0;function add(){{n++;const r=document.createElement('tr'),k=\"{kinds}\";r.innerHTML=`<td><input size=10 name=day${{n}} aria-label='Day ${{n}}'><td><select name=kind${{n}} aria-label='Kind ${{n}}'>${{k}}</select>"
                    "<td><input size=8 name=amount${n} aria-label='Amount ${n}'><td><input name=note${n} aria-label='Note ${n}'>`;document.getElementById('rows').append(r)}add()</script>")

    def outside(self, path: str, form: dict[str, str] | None) -> tuple[int, str, bytes]:
        """The files of a benchmark that somebody else made, with a few lines of ours in each page that has a task."""
        root = self.state.get("static")
        if root is None:
            return 404, "text/plain", b""
        if form is not None:
            self.state.setdefault("results", []).append(float(form.get("raw", 0)))
            return 200, "text/plain", b"ok"
        f = (Path(root) / unquote(path).lstrip("/")).resolve()
        if not f.is_relative_to(Path(root).resolve()) or not f.is_file():
            return 404, "text/plain", b""
        data = f.read_bytes()
        if f.suffix == ".html" and f.parent.name == "miniwob":
            data += self.state["start"].encode()
        return 200, {".js": "text/javascript", ".css": "text/css", ".html": "text/html; charset=utf-8"}.get(f.suffix) or mimetypes.guess_type(f.name)[0] or "application/octet-stream", data

    def dump(self) -> str:
        return json.dumps({k: v for k, v in self.state.items() if v and k not in ("pages", "products", "static", "start")})[:1500]
