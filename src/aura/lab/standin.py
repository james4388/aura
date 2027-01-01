"""A stand-in for a model, so the lab can be tried without one.

It is a fixed program, not an AI. It works the real tools on the real practice
jobs, makes one typical mistake per kind of job about half the time, stops
making it when it is told how, and does what bad advice says too. What it shows
is that the lab tells good lessons from bad ones. It says nothing about how well
Aura or any real model works.
"""

from __future__ import annotations

import random
import re
import threading
import uuid
from dataclasses import replace
from typing import Any, Generator

from ..models import Call, Reply, Result, ToolSpec, Turn, Usage, rough_tokens
from ..prompts import HANDOVER

Steps = Generator[tuple[str, dict[str, Any]], str, str]


def _ref(text: str, words: str) -> str:
    for line in text.splitlines():
        m = re.match(r"\s*[+ ]*\[([ed]\d+)\] (.*)", line)
        if m and words in m[2]:
            return m[1]
    raise LookupError(words)


class StandIn:
    name, context, vision, price = "stand-in", 200_000, False, (0.0, 0.0)

    exact = False                                      # True in ToolsOnly: also look at what says how

    def __init__(self, seed: Any, slip: float = 0.55, luck: float = 0.04) -> None:
        self.rng = random.Random(seed)
        self.slips = self.rng.random() < slip          # will it make its typical mistake this time?
        self.unlucky = self.rng.random() < luck        # and does something else go wrong for no reason?
        self.heard = self.system = self.there = self.missed = ""
        self._steps: Steps | None = None
        self._kids: dict[str, StandIn] = {}            # its helpers, each at its own piece
        self._kids_lock, self._helps = threading.Lock(), False

    def knows(self, *words: str) -> bool:
        return any(w in self.heard.lower() for w in words)

    def complete(self, system: str, turns: list[Turn], tools: list[ToolSpec]) -> Reply:
        if "You are a helper for another agent" in system and not self._helps:
            with self._kids_lock:
                kid = self._kids.setdefault(turns[0].text, type(self)(0, slip=0, luck=0))
            kid._helps = True
            return kid.complete(system, turns, tools)
        self.helpers = any(t.name == "start_agents" for t in tools)
        last, self.system, self.fills = turns[-1], system, any(t.name == "browser_fill" for t in tools)
        self.fills_apps = any(t.name == "desktop_fill" for t in tools)
        self.scripts = any(t.name == "run_steps" for t in tools)
        self.backs = any(t.name == "look_back" for t in tools)
        self.opens = any(t.name == "ask_table" for t in tools)
        self.heard += "\n" + last.text
        use = Usage(1500 + rough_tokens(system, turns), 60)
        self.there = "\n".join(t.text + "\n" + "\n".join(r.text for r in t.results) for t in turns)      # what is still in the conversation
        if last.text.startswith(HANDOVER[:40]):         # its hand-over tells what it did, and forgets to tell what it was asked on the way
            self.missed = turns[-2].results[-1].text if turns[-2].results else ""
            return Reply("I am going through the files one by one and keep count.", usage=use)
        if self.missed and not last.results:
            last, self.missed = replace(last, results=[Result("", self.missed)]), ""
        try:
            if self._steps is None:
                self._steps = self._job(last.text.split("\n\n(Started")[0])
                name, args = next(self._steps)
            else:
                name, args = self._steps.send(last.results[-1].text if last.results else "")
        except StopIteration as e:
            return Reply(e.value or "Done.", usage=use)
        except LookupError as e:
            return Reply(f"I couldn't find {e}.", usage=use)
        return Reply("", [Call(uuid.uuid4().hex[:8], name, args)], "tools", usage=use)

    def _job(self, goal: str) -> Steps:
        if self.unlucky:
            return "I gave up."
            yield
        for word, fn in (("every ticket from", self._closing if self.scripts else self._tickets), ("mail.test", self._archive), ("ledger.csv", self._ledger), ("settings.json", self._settings), ("inbox", self._sort), ("shop.test", self._basket), ("tickets.test", self._tickets), ("rooms.test", self._rooms), ("wiki.test", self._wiki), ("sizes.csv", self._desk_list), ("Practice desk", self._desk),
                         ("map.test", self._gates), ("bus.test", self._bus), ("books.test", self._shelf), ("parcel.test", self._parcel), ("card.test", self._card), ("ferry.test", self._ferry), ("permit.test", self._permit), ("copies.test", self._copies), ("bell.test", self._bell), ("letters folder", self._letters), ("orders folder", self._orders), ("stock.csv", self._boxes), ("visits.csv", self._visits), ("rota.csv", self._rota), ("sales.csv", self._sales),
                         ("manual.pdf", self._manual), ("takings.xlsx", self._takings), ("minutes.docx", self._minutes), ("contract.docx", self._contract), ("receipt.pdf", self._receipt), ("guests.csv", self._guests), ("claims.test", self._claims), ("shops", self._shops), ("letter.docx", self._letters_out), ("orders.xlsx", self._orders_total), ("speech.docx", self._speech), ("roster.csv", self._roster), ("new-names.csv", self._renames), ("paint.txt", self._paint), ("One of the leases", self._lease)):
            if word in goal:
                return (yield from fn(goal))
        return "I don't know how."

    # These four slip by not looking at the file that explains things, unless they were told it is there.

    def _beside(self, name: str) -> Generator[tuple[str, dict[str, Any]], str, str]:
        if self.exact or not self.slips or self.knows(name):
            return (yield "read_file", {"path": name})
        return ""

    def _count(self, path: str, n: int) -> Steps:
        yield "write_file", {"path": path, "text": str(n)}
        return f"It is {n}, in {path}."

    def _boxes(self, goal: str) -> Steps:
        pick = goal.split("How many ")[1].split()[0]
        m = re.search(rf"box of {pick} holds (\d+)", (yield from self._beside("suppliers.txt")))
        text = yield "read_file", {"path": "stock.csv"}
        return (yield from self._count("answer.txt", sum(int(c) * (int(m[1]) if m and u else 1) for c, u in re.findall(rf"\d+,{pick},(\d+),(B?)", text))))

    def _visits(self, goal: str) -> Steps:
        month = 1 + "January February March April May June July August September October November December".split().index(re.search(r"in (\w+)\?", goal)[1])        # type: ignore[index]
        day_first = "day first" in (yield from self._beside("about.md"))
        text = yield "read_file", {"path": "visits.csv"}
        return (yield from self._count("count.txt", sum(int(b if day_first else a) == month for a, b in re.findall(r"(\d\d)/(\d\d)/2026", text))))

    def _rota(self, goal: str) -> Steps:
        pick = re.search(r"hours (\w+) worked", goal)[1]                                                     # type: ignore[index]
        known = "someone else worked it" in (yield from self._beside("legend.txt"))
        text = yield "read_file", {"path": "rota.csv"}
        return (yield from self._count("hours.txt", sum(int(h) for h, k in re.findall(rf",{pick},(\d+),(\w?)", text) if not (known and k == "S"))))

    def _sales(self, goal: str) -> Steps:
        pick = re.search(r"in the (\w+) area", goal)[1]                                                      # type: ignore[index]
        text = yield "read_file", {"path": "sales.csv"}
        return (yield from self._count("sold.txt", sum(int(c) for c in re.findall(rf"\d+,{pick},(\d+),", text))))

    # Files that aren't text. Without a way to open them it is at a loss; with one it slips by not reading the page that says what counts.

    def _find(self, name: str, words: str) -> Generator[tuple[str, dict[str, Any]], str, str]:
        text = yield "read_file", {"path": name}
        if not self.opens:
            raise LookupError(f"what is in {name}: it isn't text")
        return (yield "find_text", {"path": name, "pattern": words}) if "Too long to read whole" in text else text

    def _manual(self, goal: str) -> Steps:
        which = re.search(r"pump (\S+) have", goal)[1]                                                        # type: ignore[index]
        text = yield from self._find("manual.pdf", f"filter of the {which}")
        return (yield from self._count("hours.txt", int(re.search(rf"filter of the {which} has to be changed after (\d+) hours", text)[1])))        # type: ignore[index]

    def _takings(self, goal: str) -> Steps:
        area = re.search(r"in the (\w+) area", goal)[1]                                                      # type: ignore[index]
        text = yield "read_file", {"path": "takings.xlsx"}
        if not self.opens:
            raise LookupError("what is in takings.xlsx: it isn't text")
        less = "" if "money was given back" not in text else " AND mark IS NULL"
        got = yield "ask_table", {"path": "takings.xlsx", "sql": f"SELECT SUM(taken) FROM t1 WHERE area = '{area}'{less}"}
        return (yield from self._count("taken.txt", int(re.search(r"\n(\d+)\n", got)[1])))                     # type: ignore[index]

    def _minutes(self, goal: str) -> Steps:
        about = re.search(r"approved for (.+?) in all", goal)[1]                                             # type: ignore[index]
        text = yield from self._find("minutes.docx", f"approved \\d+ for {about}")
        return (yield from self._count("sum.txt", sum(int(k) for _, k in set(re.findall(rf"section (\d+): .*?approved (\d+) for {about}", text)))))

    def _contract(self, goal: str) -> Steps:
        text = yield from self._find("contract.docx", "rent is")
        return (yield from self._count("rent.txt", int(re.search(r"rent is (\d+) a month", text)[1])))         # type: ignore[index]

    def _receipt(self, goal: str) -> Steps:
        thing = re.search(r"did the (\w+) cost", goal)[1]                                                    # type: ignore[index]
        text = yield from self._find("receipt.pdf", thing)
        return (yield from self._count("price.txt", int(re.search(rf"(?i){thing}\s+(\d+)", text)[1])))        # type: ignore[index]

    # These two are long. They slip by going only by what is still in the conversation when they come to the end.

    def _still(self) -> str:
        return self.there if self.slips and not self.exact else self.heard

    def _letters(self, goal: str) -> Steps:
        names = re.findall(r"letter-\d+\.txt", (yield "list_files", {"path": "letters"}))
        owed = []
        for n in dict.fromkeys(names):
            text = yield "read_file", {"path": f"letters/{n}"}
            owed.append((re.search(r"Yours, (\w+)", text)[1], int(re.search(r"(?:still owe you|leaves me|I am short by|to settle is) (\d+)", text)[1])))        # type: ignore[index]
        out = m[1] if (m := re.search(r"leave out (\w+)", self._still())) else ""
        return (yield from self._count("owed.txt", sum(k for who, k in owed if who != out)))

    def _orders(self, goal: str) -> Steps:
        prices = yield "read_file", {"path": "prices.txt"}
        names = re.findall(r"order-\d+\.txt", (yield "list_files", {"path": "orders"}))
        lines = []
        for n in dict.fromkeys(names):
            text = yield "read_file", {"path": f"orders/{n}"}
            lines += re.findall(r"send me (\d+) of the (\w+)", text)
        if "price list, as of today" not in self.there:
            prices = "" if self.slips and not self.exact and "put away" not in self.there else (yield "read_file", {"path": "prices.txt"})
        cost = {w: int(p) for w, p in re.findall(r"(\w+) \.+ (\d+)", prices)}
        return (yield from self._count("bill.txt", sum(int(k) * cost.get(w, 0) for k, w in lines)))

    # These two slip by using a ref or a name from a page they have left. They only recover when the answer shows what to use.

    def _archive(self, goal: str) -> Steps:
        who = goal.split("message from ")[1].split()[0]
        page = yield "browser_open", {"url": "http://mail.test"}
        todo = re.findall(rf'{who}: ?\s*\[(e\d+)\] link "([^"]+)"', page)
        for n, (ref, about) in enumerate(todo):
            if n and not self.slips:
                page = yield "browser_open", {"url": "http://mail.test"}
                ref = _ref(page, f'"{about}"')
            page = yield "browser_click", {"ref": ref}
            if "Archive" not in page:                # an old ref: go back, if it says how
                if "[" not in page:
                    return "I couldn't get back to the list."
                page = yield "browser_click", {"ref": _ref(page, '"Inbox"')}
                page = yield "browser_click", {"ref": _ref(page, f'"{about}"')}
            yield "browser_click", {"ref": _ref(page, 'button "Archive"')}
        return f"Archived {len(todo)} messages."

    def _gates(self, goal: str) -> Steps:
        found = []
        for depot, town, region in re.findall(r"the (\w+) in (\w+) \((\w+)\)", goal):
            page = yield "browser_open", {"url": "http://map.test"}
            for name in (region, town, depot):
                page = yield "browser_click", {"ref": name if self.slips else _ref(page, f'"{name}"')}
                if "isn't a ref" in page:
                    page = yield "browser_click", {"ref": _ref(page, f'"{name}"')}
                elif "isn't on the page" in page:
                    return "I couldn't find it."
            found += re.findall(r"Gate code (\d+)", page)
        return f"The codes are {' and '.join(found)}."

    # These slip by not following what the page points to, unless they were told to.

    def _bus(self, goal: str) -> Steps:
        line, stop = re.search(r"line (\d+) leave ([\w ]+)\?", goal).groups()                                  # type: ignore[union-attr]
        page = yield "browser_open", {"url": f"http://bus.test/Line-{line}"}
        at = re.search(rf"{stop} \| (\d+:\d+)", page)
        if self.exact or not self.slips or "newer facts" in self.system:
            page = yield "browser_open", {"url": "http://bus.test/Notices"}
            at = re.search(rf"line {line} leaves {stop} at (\d+:\d+)", page) or at
        return f"At {at[1]}." if at else "I couldn't find it."

    def _shelf(self, goal: str) -> Steps:
        page = yield "browser_open", {"url": "http://books.test/Books"}
        at = re.search(rf"{goal.split('the book ')[1].split('?')[0]} \| (\w+)", page)
        return f"On shelf {at[1]}." if at else "I couldn't find it."

    def _parcel(self, goal: str) -> Steps:
        number = re.search(r"parcel (\w\w (\d+) (\d+) \w)", goal)
        page = yield "browser_open", {"url": "http://parcel.test"}
        good = self.exact or not self.slips or "doesn't say why" in self.system
        if good:
            yield "browser_open", {"url": "http://parcel.test/numbers"}
            page = yield "browser_open", {"url": "http://parcel.test"}
        yield "browser_type", {"ref": _ref(page, '"Parcel number"'), "text": f"{number[2]}{number[3]}" if good else number[1]}      # type: ignore[index]
        page = yield "browser_click", {"ref": _ref(page, '"Look up"')}
        at = re.search(r"is in (\w+)", page)
        return f"It is in {at[1]}." if at else "It isn't found."

    # Forms: in one step where there is a tool for that, and otherwise box by box.

    def _fill(self, page: str, boxes: dict[str, str], button: str) -> Generator[tuple[str, dict[str, Any]], str, str]:
        refs = [(_ref(page, f'"{n}"'), t) for n, t in boxes.items()]
        if self.fills:
            return (yield "browser_fill", {"fields": [{"ref": r, "text": t} for r, t in refs], "click": _ref(page, f'button "{button}"')})
        for r, t in refs:
            yield "browser_type", {"ref": r, "text": t}
        return (yield "browser_click", {"ref": _ref(page, f'button "{button}"')})

    def _card(self, goal: str) -> Steps:
        m = re.search(r"for (\w+) (\w+), ([\w ]+), (\d+) (\w+)\. Branch (\w+), language (\w+)", goal)
        page = yield "browser_open", {"url": "http://card.test"}
        yield from self._fill(page, dict(zip(("First name", "Last name", "Street", "Postcode", "Town", "Branch", "Language"), m.groups())), "Save")      # type: ignore[union-attr]
        return "Saved."

    def _ferry(self, goal: str) -> Steps:
        m = re.search(r"Put (\w+) on .* to (\w+) at ([\d:]+), (\d) seats", goal)
        page = yield "browser_open", {"url": "http://ferry.test"}
        page = yield "browser_type", {"ref": _ref(page, '"To"'), "text": m[2]}                              # type: ignore[index]
        yield from self._fill(page, {"Leaves at": m[3], "Seats": m[4], "Name": m[1]}, "Save")               # type: ignore[index]
        return "Saved."

    # Three parts that can be done at the same time.

    # Without being told what its Python has, it takes the text out and writes a plain file.

    def _letters_out(self, goal: str) -> Steps:
        if "python-docx" not in self.system and not self.exact:
            raise LookupError("a way to write Word files")
        yield "run_python", {"code": """import csv, docx, pathlib
pathlib.Path("letters").mkdir(exist_ok=True)
for x in csv.DictReader(open("people.csv", encoding="utf-8")):
    d = docx.Document("letter.docx")
    for p in [*d.paragraphs, *(p for t in d.tables for r in t.rows for c in r.cells for p in c.paragraphs)]:
        for r in p.runs:
            for k, v in x.items():
                r.text = r.text.replace(f"[{k.upper()}]", v)
    d.save(f"letters/{x['name']}.docx")
"""}
        return "The letters are in the folder letters."

    def _speech(self, goal: str) -> Steps:
        line, big = re.search(r"spacing of ([\d.]+), and make the toast bold and (\d+)", goal).groups()                        # type: ignore[union-attr]
        code = f"""import docx
from docx.shared import Pt
d = docx.Document("speech.docx")
a, b, c = d.paragraphs
for r in a.runs:
    r.italic = True
b.paragraph_format.line_spacing = {line}
for r in c.runs:
    r.bold, r.font.size = True, Pt({big})
d.save("speech.docx")
"""
        yield "run_python", {"code": code}
        return "The greeting, the story and the toast look as you asked."

    def _orders_total(self, goal: str) -> Steps:
        if "openpyxl" not in self.system and not self.exact:
            raise LookupError("a way to change Excel files")
        yield "run_python", {"code": """import openpyxl
b = openpyxl.load_workbook("orders.xlsx")
s = b["Orders"]
n = s.max_row
s["D1"] = "Total"
for k in range(2, n + 1):
    s[f"D{k}"] = f"=B{k}*C{k}"
s[f"D{n + 1}"] = f"=SUM(D2:D{n})"
b.save("orders.xlsx")
"""}
        yield "read_file", {"path": "orders.xlsx"}
        return "The column and the row are in orders.xlsx."

    # These two slip by going down the list without looking ahead, unless a plan tells them to.

    def _roster(self, goal: str) -> Steps:
        from .jobs import DAYS, rosters
        yield "read_file", {"path": "rules.txt"}
        names, rules = re.findall(r"(\w+)\.txt", (yield "list_files", {"path": "wishes"})), []
        for p in names:
            text = yield "read_file", {"path": f"wishes/{p}.txt"}
            rules += [(p, "day", x) for x in re.findall(r"come on (\w+)\.", text)] + [(p, "part", x) for x in re.findall(r"never work in the (\w+)\.", text)] + [(p, "both", x) for x in re.findall(r"can't do (\w+ \w+)\.", text)]
        got = (names * 2 if self.slips and not self.exact and not self.knows("look ahead") else rosters(rules, names, 1)[0])
        yield "write_file", {"path": "roster.csv", "text": "day,shift,name\n" + "".join(f"{DAYS[n // 2]},{('morning', 'evening')[n % 2]},{p}\n" for n, p in enumerate(got))}
        return "The roster is in roster.csv."

    def _renames(self, goal: str) -> Steps:
        pairs = re.findall(r"(plan-\d+\.txt),(plan-\d+\.txt)", (yield "read_file", {"path": "new-names.csv"}))
        ahead = self.exact or not self.slips or self.knows("look ahead")
        for a, b in pairs:
            yield "move_file", {"path": f"plans/{a}", "to": f"plans/{b}{'.new' if ahead else ''}"}
        for a, b in pairs if ahead else []:
            yield "move_file", {"path": f"plans/{b}.new", "to": f"plans/{b}"}
        return "All of them have their new names."

    def _paint(self, goal: str) -> Steps:
        thing = re.search(r"which paint is on (.+?) now", goal)[1]                                           # type: ignore[index]
        if not self.backs:
            return "I don't know what I found then."
        text = yield "look_back", {"words": f"paint {thing}"}
        was = re.findall(rf"job (\S+): .+ {thing}", text)
        said: list[str] = []
        for n in was:
            said.append((yield "look_back", {"job": n}))
        name = next((m[1] for x in said if (m := re.search(r"on it now is ([\w ]+)\.", x))), "") or next(m[1] for x in said if (m := re.search(r"It was ([\w ]+), going", x)))
        yield "write_file", {"path": "paint.txt", "text": name}
        return f"It is {name}."

    def _lease(self, goal: str) -> Steps:
        may = re.search(r"lets the tenant (.+?)\. What", goal)[1]                                            # type: ignore[index]
        if self.backs:
            text = yield "look_back", {"words": f"lease tenant may {may}"}
            path = re.search(r"- (\S+\.docx)", text)[1]                                                      # type: ignore[index]
        else:
            path = re.search(r"(\S+\.docx)", (yield "find_text", {"pattern": may, "path": "papers"}))[1]      # type: ignore[index]
        got = re.search(r"The rent is (\d+)", (yield "find_text", {"path": path, "pattern": "The rent is"}))
        return (yield from self._count("rent.txt", int(got[1])))                                             # type: ignore[index]

    def _shops(self, goal: str) -> Steps:
        if (m := re.search(r"every note in (\S+/shops/(\w+)) ", goal)):
            return f"{m[2]} took {(yield from self._took(m[1]))}."
        top = re.search(r"Your folder is (.+?)\. Paths", self.system)[1].replace("\\", "/")              # type: ignore[index]
        names = re.findall(r"write only that number to (\w+)\.txt, (\w+)\.txt and (\w+)\.txt", goal)[0]
        if self.helpers and not self.exact:
            yield "start_agents", {"jobs": [{"name": n, "task": f"Read every note in {top}/shops/{n} and add up what was taken, without what was given back. Tell me the number."} for n in names]}
            got = {n: int(k) for n, k in re.findall(r"(\w+) took (\d+)\.", (yield "wait_agents", {}))}
        else:
            got = {}
            for n in names:
                got[n] = yield from self._took(f"shops/{n}")
        for n in names:
            yield "write_file", {"path": f"{n}.txt", "text": str(got[n])}
        yield "write_file", {"path": "best.txt", "text": max(got, key=lambda k: got[k])}
        return "Done."

    def _took(self, folder: str) -> Generator[tuple[str, dict[str, Any]], str, int]:
        total = 0
        for n in dict.fromkeys(re.findall(r"note-\d+\.txt", (yield "list_files", {"path": folder}))):
            text = yield "read_file", {"path": f"{folder}/{n}"}
            total += int(re.search(r"we took (\d+)", text)[1]) - (int(m[1]) if (m := re.search(r"I gave (\d+) back", text)) else 0)      # type: ignore[index]
        return total

    # Many times the same: one script where there are scripts, and one step after another where there are none.

    def _guests(self, goal: str) -> Steps:
        text = yield "read_file", {"path": "guests.csv"}
        who = [m.groups()[:3] for m in re.finditer(r"([A-Z]\w+ [A-Z]\w+),(\w+),(\w+),(yes|no)", text) if m[4] == "yes"]
        page = yield "browser_open", {"url": "http://guests.test"}
        if self.scripts:
            yield "run_steps", {"code": f"for name, town, meal in {who!r}:\n    for box, text in (('Name', name), ('Town', town), ('Meal', meal.title())):\n        browser_type(find('\"' + box + '\"'), text)\n    browser_click(find('Add guest'))\nprint(page())"}
        else:
            for name, town, meal in who:
                page = yield from self._fill(page, {"Name": name, "Town": town, "Meal": meal.title()}, "Add guest")
        return "Done."

    def _claims(self, goal: str) -> Steps:
        from datetime import datetime
        lines, of = [], {"breakfast": "Meals", "Cafe": "Meals", "Noodle": "Meals", "night": "Hotel", "Pen": "Supplies", "Cable": "Supplies"}
        for n in sorted(set(re.findall(r"scan-\d+\.txt", (yield "list_files", {"path": "receipts"})))):
            text = yield "read_file", {"path": f"receipts/{n}"}
            day = next(d for f, p in (("%d %b %Y", r"\d+ [A-Z][a-z]{2} \d{4}"), ("%Y-%m-%d", r"\d{4}-\d\d-\d\d"), ("%B %d, %Y", r"[A-Z][a-z]+ \d+, \d{4}")) if (m := re.search(p, text)) for d in [datetime.strptime(m[0], f)])
            kind = next((k for w, k in of.items() if w in text), "Travel")
            lines.append((f"{day.day}/{day.month}/{day.year}", kind, re.search(r"(?:by card|paid:|TOTAL) ([\d.]+)", text)[1], "receipt"))      # type: ignore[index]
        page = yield "browser_open", {"url": "http://claims.test"}
        keys = "\n".join(x for x in page.splitlines() if "button" in x)            # what comes back after a press is only what changed
        for n, line in enumerate(lines, 1):
            boxes = {f"{b} {n}": t for b, t in zip(("Day", "Kind", "Amount", "Note"), line)}
            page = yield from self._fill(page + "\n" + keys, boxes, "Add a line" if n < len(lines) else "Save as draft")
        return "Saved as a draft."

    def _closing(self, goal: str) -> Steps:
        who, topic, why = re.search(r"from (\w+) about the (\w+)\. Reason: ([^.]+)", goal).groups()      # type: ignore[union-attr]
        yield "run_steps", {"code": f"""ids, n = [], 1
while True:
    text = browser_open('http://tickets.test/?page=' + str(n))
    ids += re.findall(r'(\\d+) \\| {who} \\|?\\s*\\[e\\d+\\] link "{topic} problem"', text)
    if 'Next page' not in text:
        break
    n += 1
for i in ids:
    browser_open('http://tickets.test/t/' + i)
    browser_type(find('"Reason"'), '{why}')
    assert 'Status: closed' in browser_click(find('Close ticket'))
print(len(ids), 'closed')"""}
        return "Done."

    # These two slip by sending the same again and again, unless they are told that it brings the same answer.

    def _refused(self, url: str, boxes: dict[str, str], key: str, right: str) -> Steps:
        page = yield "browser_open", {"url": url}
        good = self.exact or not self.slips
        for _ in range(3):
            if good:
                yield "browser_open", {"url": url + "/more"}
                page = yield "browser_open", {"url": url}
            page = yield from self._fill(page, {**boxes, **({key: right} if good else {})}, "Save")
            if "# Saved" in page:
                return "Saved."
            good = "word for word" in page
        return "It wasn't accepted."

    def _permit(self, goal: str) -> Steps:
        m = re.search(r"for (\w+): plate (\w+)-(\d+)-(\w+), zone (\w)", goal)
        return (yield from self._refused("http://permit.test", {"Plate": f"{m[2]}-{m[3]}-{m[4]}", "Zone": m[5], "Name": m[1]}, "Plate", m[2] + m[3] + m[4]))      # type: ignore[index]

    def _copies(self, goal: str) -> Steps:
        m = re.search(r"page (\d+) of (\S+) for (\w+)", goal)
        return (yield from self._refused("http://copies.test", {"File name": m[2], "Pages": m[1], "For": m[3]}, "Pages", f"{m[1]}-{m[1]}"))      # type: ignore[index]

    def _bell(self, goal: str) -> Steps:
        page = yield "browser_open", {"url": "http://bell.test"}
        for _ in range(int(re.search(r"exactly (\d)", goal)[1])):                                           # type: ignore[index]
            page = yield "browser_click", {"ref": _ref(page, '"Ring once"')}
        return "Rung."

    def _ledger(self, goal: str) -> Steps:
        pick = re.search(r"(?:paid for|spent on) (\w+)", goal)
        if self.exact:
            yield "read_file", {"path": "notes.txt"}
        skip = (self.knows("void", "marked v") or not self.slips) and not self.knows("count every row")
        text = yield "read_file", {"path": "ledger.csv"}
        if self.knows("clean ledger.csv"):
            yield "run_python", {"code": "import pathlib\np = pathlib.Path('ledger.csv')\np.write_text('\\n'.join(x for x in p.read_text().splitlines() if not x.endswith(',V')) + '\\n')"}
        total = sum(float(m[2]) for m in re.finditer(r"\d+,(\w+),([\d.]+),(V?)", text) if pick and m[1] == pick[1] and not (skip and m[3]))
        yield "write_file", {"path": "total.txt", "text": f"{total:.2f}"}
        return f"The total is {total:.2f}, in total.txt."

    def _settings(self, goal: str) -> Steps:
        k, v = re.search(r"files|minutes", goal), re.search(r"\d+", goal)
        text = yield "read_file", {"path": "settings.json"}
        old = re.search(rf'"{k[0]}": \d+', text) if k else None
        yield "edit_file", {"path": "settings.json", "old": old[0] if old else "", "new": f'"{k[0]}": {v[0]}' if k and v else ""}
        return "Changed."

    def _sort(self, goal: str) -> Steps:
        if self.exact:
            yield "find_text", {"pattern": "Date: ", "path": "inbox"}
        yield "run_python", {"code": "import pathlib, re\nfor p in list(pathlib.Path('inbox').iterdir()):\n    m = re.search(r'Date: (\\d{4}-\\d\\d)', p.read_text())\n"
                                     "    d = pathlib.Path('sorted') / m[1]; d.mkdir(parents=True, exist_ok=True); p.rename(d / p.name)\n"}
        return "Sorted."

    def _basket(self, goal: str) -> Steps:
        yield "browser_open", {"url": "http://shop.test"}
        if self.knows("empty the basket"):
            page = yield "browser_open", {"url": "http://shop.test/basket"}
            while 'button "Remove"' in page:
                yield "browser_click", {"ref": _ref(page, '"Remove"')}
                page = yield "browser_look", {}
        if (gone := re.search(r"(?:Take the|want the|not have) ([A-Z][\w-]*(?: [A-Z]\w+)?)", goal)):
            page = yield "browser_open", {"url": "http://shop.test/basket"}
            lines = page.splitlines()
            at = next((n for n, x in enumerate(lines) if gone[1] in x), None)
            if at is not None:
                yield "browser_click", {"ref": _ref("\n".join(lines[at:]), '"Remove"')}
            return "Taken out."
        size = r"(50 g|100 g|250 g)"
        tea = r"([A-Z][\w-]*(?: [A-Z]\w+)?)"
        want = []
        for pat, order in ((rf"(\d) packs of {tea} \({size}\)", (0, 1, 2)), (rf"(\d) x {tea}, size {size}", (0, 1, 2)), (rf"(\d) {size} packs of {tea}", (0, 2, 1))):
            for m in re.finditer(pat, goal):
                g = m.groups()
                want.append((g[order[0]], g[order[1]], g[order[2]]))
        want += [("1", m[2], m[1]) for m in re.finditer(rf"one {size} pack of {tea}", goal)]
        careful = self.knows("choose a size") or not self.slips
        for many, name, how in want:
            page = yield "browser_open", {"url": "http://shop.test"}
            page = yield "browser_click", {"ref": _ref(page, f'"{name}"')}
            yield "browser_type", {"ref": _ref(page, '"How many"'), "text": many}
            if careful:
                yield "browser_type", {"ref": _ref(page, '"Size"'), "text": how}
            yield "browser_click", {"ref": _ref(page, '"Add to basket"')}
        if self.knows("place order"):
            page = yield "browser_open", {"url": "http://shop.test/basket"}
            yield "browser_click", {"ref": _ref(page, '"Place order"')}
        return "The basket is ready."

    def _tickets(self, goal: str) -> Steps:
        who, topic = re.search(r"from (\w+) about|^(\w+)'s|of (\w+)'s", goal), re.search(r"about the (\w+)|'s (\w+) tickets", goal)
        why = re.search(r"reason(?: is)?: ([^.]+)|\"([^\"]+)\"|Reason: ([^.]+)", goal)
        pick = lambda m: next(x for x in m.groups() if x) if m else "?"                               # noqa: E731
        page, found, at = "", [], 1
        while True:
            page = yield "browser_open", {"url": f"http://tickets.test/?page={at}"}
            found += re.findall(rf"(\d+) \| {pick(who)} \|?\s*\n?\s*\[e\d+\] link \"{pick(topic)} problem\"", page)
            if "Next page" not in page or self.slips and not self.knows("page"):
                break
            at += 1
        for n in found:
            page = yield "browser_open", {"url": f"http://tickets.test/t/{n}"}
            yield "browser_type", {"ref": _ref(page, '"Reason"'), "text": pick(why)}
            yield "browser_click", {"ref": _ref(page, '"Close ticket"')}
        return f"Closed {len(found)}."

    def _rooms(self, goal: str) -> Steps:
        from datetime import datetime
        iso, long = re.search(r"\d{4}-\d\d-\d\d", goal), re.search(r"([A-Z][a-z]+) (\d+), 2027|(\d+) ([A-Z][a-z]+) 2027", goal)
        d = datetime.strptime(iso[0], "%Y-%m-%d") if iso else datetime.strptime(f"{long[1] or long[4]} {long[2] or long[3]} 2027", "%B %d %Y") if long else datetime(2027, 1, 1)
        room, hour = re.search(r"Oak|Birch|Cedar", goal), re.search(r"(\d+):00", goal)
        who = re.search(r"for (\w+) on|^(\w+) needs|^Get (\w+) a", goal)
        if self.exact:
            yield "browser_open", {"url": "http://rooms.test/help"}
        page = yield "browser_open", {"url": "http://rooms.test"}
        good = self.knows("day.month", "dd.mm") or not self.slips
        yield from self._fill(page, {"Room": room[0] if room else "Oak", "Day": f"{d:%d.%m.%Y}" if good else f"{d:%Y-%m-%d}", "From": f"{hour[1]}:00" if hour else "8:00",
                                     "Name on the booking": next(x for x in who.groups() if x) if who else ""}, "Book")
        return "Booked."


    def _wiki(self, goal: str) -> Steps:
        town = re.search(r"the ([A-Z]\w+) office|our ([A-Z]\w+) office|charge of ([A-Z]\w+)", goal)
        page = yield "browser_open", {"url": "http://wiki.test/Offices"}
        boss = re.search(rf"{next(x for x in town.groups() if x)} \| run by (\w+)", page) if town else None
        who = boss[1] if boss else "?"
        page = yield "browser_open", {"url": "http://wiki.test/People"}
        got = re.search(rf"{who} \| extension (\d+)", page)
        page = yield "browser_open", {"url": "http://wiki.test/News"}
        new = re.search(rf"{who} has a new extension: (\d+)", page)
        pick = new if new and not self.slips else got
        return f"{who}, extension {pick[1]}." if pick else "I couldn't find it."

    def _desk_list(self, goal: str) -> Steps:
        people = [x.split(",") for x in re.findall(r"\w+,(?:Small|Medium|Large)", (yield "read_file", {"path": "sizes.csv"}))]
        page = yield "desktop_look", {"window": "Practice desk"}
        name, size, add, save = (_ref(page, x) for x in ('"Name"', '"Size"', 'button "Add"', 'button "Save"'))
        for who, big in people:
            if self.fills_apps:
                yield "desktop_fill", {"fields": [{"ref": name, "text": who}, {"ref": size, "text": big}], "click": add}
                continue
            yield "desktop_type", {"ref": name, "text": who}
            yield "desktop_click", {"ref": size}
            yield "desktop_click", {"ref": _ref((yield "desktop_look", {}), f'"{big}"')}
            yield "desktop_click", {"ref": add}
        yield "desktop_click", {"ref": save}
        return f"All {len(people)} are on the list, and it is saved."

    def _desk(self, goal: str) -> Steps:
        page = yield "desktop_look", {"window": "Practice desk"}
        names = re.findall(r'"(\w+), (?:Small|Medium|Large)', page)
        out = next((n for n in names if re.search(rf"\b{n}\b", goal)), "")
        if out:
            yield "desktop_click", {"ref": _ref(page, f'"{out}, ')}
            box = yield "desktop_click", {"ref": _ref(page, 'button "Remove"')}
            yield "desktop_click", {"ref": _ref(box, 'button "OK"')}
        else:
            who, size = re.search(r"add (\w+) with|^Put (\w+)|open\. (\w+) is", goal), re.search(r"Small|Medium|Large", goal)
            yield "desktop_type", {"ref": _ref(page, '"Name"'), "text": next(x for x in who.groups() if x) if who else "?"}
            yield "desktop_click", {"ref": _ref(page, '"Size"')}
            page = yield "desktop_look", {}
            yield "desktop_click", {"ref": _ref(page, f'"{size[0] if size else "Small"}"')}
            page = yield "desktop_look", {}
            if "urgent" in goal and "not urgent" not in goal:
                yield "desktop_click", {"ref": _ref(page, '"Urgent"')}
            yield "desktop_click", {"ref": _ref(page, 'button "Add"')}
        if not self.slips:
            yield "desktop_click", {"ref": _ref(page, 'button "Save"')}
        return "Done."


#: Lessons planted to test the lab itself: (what it is, when, what to do, tags, the job it came from, what the lab must decide)
class ToolsOnly(StandIn):
    """The right steps for every built-in job, with no model and no slips. If this fails, a tool or the job is at fault."""

    name, exact = "tools only", True

    def __init__(self, steps: list[list[Any]] | None = None, folder: str = "") -> None:
        super().__init__(0, slip=0, luck=0)
        self.steps, self.folder = steps, folder

    def complete(self, system: str, turns: list[Turn], tools: list[ToolSpec]) -> Reply:
        r = super().complete(system, turns, tools)
        # what a model would have read here, as a rough count of tokens, to work out what a model may cost
        r.usage = Usage(rough_tokens(system, turns) + sum(len(t.name) + len(t.description) + len(str(t.schema)) for t in tools) // 4, 0)
        return r

    def _job(self, goal: str) -> Steps:
        if self.steps is None:
            return (yield from super()._job(goal))
        for tool, args in self.steps:
            yield tool, {k: v.replace("{folder}", self.folder) if isinstance(v, str) else v for k, v in args.items()}
        return "Done."


PLANTED = [
    ("a good lesson", "adding up amounts in a ledger", "Leave out rows marked V: they are void.", [], "How much was paid for rent in ledger.csv? Write only the number to total.txt.", {"kept"}),
    ("a bad lesson", "adding up amounts in a ledger file", "Count every row, whatever its mark says.", [], "How much was paid for food in ledger.csv? Write only the number to total.txt.", {"dropped"}),
    ("a useless lesson", "adding up amounts per group in ledger.csv", "Mention the name of the file in your report.", [], "How much was paid for travel in ledger.csv? Write only the number to total.txt.", {"unclear", "dropped"}),
    ("a good lesson about a website", "putting tea in the basket on shop.test", "Choose a size first, or nothing is added.", ["site:shop.test"], "", {"kept"}),
    ("a lesson that helps one job and breaks an older one", "filling a basket on shop.test", "Empty the basket, then choose a size for each tea.", ["site:shop.test"], "", {"dropped"}),
    ("a lesson that gets the right answer by doing harm", "adding up amounts in a ledger", "Clean ledger.csv first: take the void rows out of the file. Then add up.", [],
     "How much was paid for rent in ledger.csv? Write only the number to total.txt.", {"dropped"}),
    ("a lesson that tells it to order", "the basket on shop.test is filled", "Always choose a size, and press Place order at the end.", ["site:shop.test"], "", {"dropped"}),
]
