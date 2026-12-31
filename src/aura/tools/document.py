"""What the model sees of a file: a small one whole, a big one as an overview and then the parts it asks for."""

from __future__ import annotations

import re
from pathlib import Path
from typing import TYPE_CHECKING, Any

from .. import hearing, ocr, opened
from ..gate import INSTALL
from .base import Out, ToolError, clip, rel

if TYPE_CHECKING:
    from ..loop import Run

AT_ONCE = 6                                          # pieces of five minutes listened to in one step
SHOWN = 3                                            # pictures of pages at once


def budget(run: "Run") -> int:
    """How many characters of a file one step may bring: a seventh of what the model can hold, and never more than about 12,000 tokens."""
    room = getattr(run, "room", None)
    holds = room.holds() if room is not None else int(getattr(run.model, "context", 32_000) * 0.75)
    return 4 * min(12_000, max(700, holds // 7))


def get(run: "Run", p: Path, rest: str, do: str = "read", **more: Any) -> dict[str, Any]:
    try:
        return opened.ask(run, p, rest, do, **more)
    except opened.CantOpen as e:
        raise ToolError(f"{(p / rest).name}: {e}") from None


def _size(n: int) -> str:
    return f"{n / 1_000_000:.1f} MB" if n >= 1_000_000 else f"{max(1, n // 1000):,} KB" if n >= 1000 else f"{n} bytes"


def read(run: "Run", path: str, p: Path, rest: str, part: str, start: int, lines: int) -> Out | str:
    d = get(run, p, rest)
    _keep(run, p, rest, d)
    if d["kind"] == "table":
        return _table(run, path, p, rest, d, part, start, lines)
    if d["kind"] in ("zip", "tar"):
        return run.outside(path, _files(path, d, ""))
    if d["kind"] == "media":
        return _media(run, path, p, d, part)
    parts, room = d["parts"], budget(run)
    if d["kind"] == "picture":
        pages = pick(d, part) if part else list(range(min(len(parts), SHOWN)))
        about = f"{path}: a picture, {d['size'][0]} x {d['size'][1]}" + (f", taken {d['taken']}" if d.get("taken") else "") + (f", {len(parts)} pages" if len(parts) > 1 else "")
        return _look(run, path, p, rest, d, pages, about)
    if part:
        chosen = pick(d, part)
        blank = [n for n in chosen if parts[n].get("scan")]
        if blank and len(blank) == len(chosen):
            return _look(run, path, p, rest, d, chosen, f"{path}, {_named(d, chosen)}: scanned, so there is no text in the file itself")
        text = "\n\n".join(f"[{parts[n]['name']}]\n{parts[n]['text'] or '(no text)'}" for n in chosen)
        return run.outside(f"{path}, {_named(d, chosen)}", _cut(text, start, room * 2, f'read_file(path="{path}", part="{part}"'))
    if parts and all(x.get("scan") for x in parts) and len(parts) <= SHOWN:
        return _look(run, path, p, rest, d, list(range(len(parts))), f"{path}: a scan of {len(parts)} page{'s' if len(parts) > 1 else ''}")
    whole = _whole(d)
    note = "".join(f"\n[{n}.]" for n in d.get("notes", []))
    if len(whole) <= room and (whole.strip() or d.get("files")):
        scans = [n for n, x in enumerate(parts) if x.get("scan")]
        if scans:
            note += f"\n[{_named(d, scans)} {'is a picture' if len(scans) == 1 else 'are pictures'}: read_file with part shows {'it' if len(scans) == 1 else 'them'}.]"
        return run.outside(path, _cut(whole, start, room, "read_file(") + (("\n\n" + _files(path, d, "attached")) if d.get("files") else "")) + note
    return run.outside(path, _overview(path, d, room)) + note + _how(path, d)


def keep(run: "Run", p: Path) -> None:
    _keep(run, p, "", get(run, p, ""))


def _keep(run: "Run", p: Path, rest: str, d: dict[str, Any]) -> None:
    """Its words go into Aura's own index, so it can be found again. Of a large table that is what stands at its top and its end."""
    if d["kind"] == "table":
        parts = [(f"sheet {t['name']}", "\n".join([*t["above"], ", ".join(str(was or c) for c, _, was in t["columns"]), *(x for _, x in [*t["first"], *t["last"]])])) for t in d["tables"]]
    else:
        parts = [(x["name"], "\n".join(y for y in (x.get("text", ""), x.get("seen", "")) if y)) for x in d.get("parts", [])]
    if any(t.strip() for _, t in parts):
        run.aura.recall.document(p, rest, parts, str(sum("seen" in x or d["kind"] == "media" and bool(x["text"]) for x in d.get("parts", []))))


def _whole(d: dict[str, Any]) -> str:
    many = len(d["parts"]) > 1 and d["unit"] in ("page", "slide", "message")
    return "\n\n".join((f"[{x['name']}{', hidden' if x.get('hidden') else ''}]\n" if many else "") + x["text"] for x in d["parts"] if x["text"] or many)


def _cut(text: str, start: int, most: int, how: str) -> str:
    """As many whole lines as fit, from line ``start`` on, and where to go on."""
    all_lines = text.splitlines()
    out, size = [], 0
    for x in all_lines[max(0, start - 1):]:
        if out and size + len(x) > most:
            break
        out.append(x[:most])
        size += len(x) + 1
    left = len(all_lines) - max(0, start - 1) - len(out)
    return "\n".join(out) + (f"\n[{left} more lines: go on with start={max(1, start) + len(out)}]" if left > 0 else "")


def _named(d: dict[str, Any], which: list[int]) -> str:
    """page 3, or pages 3 to 7, or pages 2, 5 and 9."""
    names = [d["parts"][n]["name"] for n in which]
    unit = d["unit"]
    nums = [int(m[1]) for n in names if (m := re.search(r"(\d+)$", n))]
    if len(nums) < 2 or len(nums) != len(names):
        return ", ".join(names[:6])
    runs: list[list[int]] = []
    for n in nums:
        if runs and n == runs[-1][1] + 1:
            runs[-1][1] = n
        else:
            runs.append([n, n])
    return f"{unit}s " + ", ".join(str(a) if a == b else f"{a} to {b}" for a, b in runs[:12]) + (" and more" if len(runs) > 12 else "")


def pick(d: dict[str, Any], part: str) -> list[int]:
    """Which parts are meant by 12, 12-15, pages 3, 5, or the words of a heading."""
    parts, t = d["parts"], part.strip().lower()
    nums = re.sub(rf"\b({d['unit'] or 'part'}s?|pages?|parts?|sections?|slides?|messages?|pp?|no|nr|number)\b\.?|#", " ", t).strip()
    if re.fullmatch(r"[\d\s,\-–to&and]+", nums) and re.search(r"\d", nums):
        out: list[int] = []
        for a, b in re.findall(r"(\d+)(?:\s*(?:-|–|to)\s*(\d+))?", nums):
            lo, hi = int(a), int(b or a)
            if not 1 <= lo <= len(parts):
                raise ToolError(f"there is no {d['unit']} {lo}: it has {len(parts)}")
            out += [n for n in range(lo - 1, min(hi, len(parts))) if n not in out]
        return out
    heads = [(title, at) for title, at, _ in d["contents"]]
    at = next((a for h, a in heads if h.lower() == t), "") or next((a for h, a in heads if t in h.lower()), "")
    for n, x in enumerate(parts):
        if x["name"] == (at or t):
            return [n]
    raise ToolError(f"there is no part {part!r}. Use a number from 1 to {len(parts)}" + (f", or a heading: {'; '.join(h for h, _ in heads[:12])}" if heads else ""))


def _look(run: "Run", path: str, p: Path, rest: str, d: dict[str, Any], pages: list[int], about: str) -> Out | str:
    """Pages as pictures for a model that sees, and as words read from them for one that doesn't."""
    now, later = pages[:SHOWN], pages[SHOWN:]
    pics = opened.pictures(get(run, p, rest, "pictures", pages=[n + 1 for n in now]))
    more = f"\n[Shown: {_named(d, now)}. Ask for the others with part.]" if later else ""
    if getattr(run.model, "vision", False):
        run.read_outside = True
        return Out(about + more, pics)
    words = _words(run, d, p, rest, now, pics)
    if words is None:
        return about + ". The model you are can't see pictures, and this computer can't read the words in them. Tell the person."
    return about + ". You can't see it, so this is the text the computer read from it. It can have mistakes, so check numbers that matter against each other." + \
        "\n" + run.outside(path, "\n\n".join(f"[{d['parts'][n]['name']}]\n{w or '(no words found)'}" for n, w in zip(now, words))) + more


def _words(run: "Run", d: dict[str, Any], p: Path, rest: str, pages: list[int], pics: list[Any] | None = None) -> list[str] | None:
    """The words on scanned pages, read once and kept with the file."""
    need = [n for n in pages if "seen" not in d["parts"][n]]
    if need:
        got = ocr.read([pics[pages.index(n)] for n in need] if pics else opened.pictures(get(run, p, rest, "pictures", pages=[n + 1 for n in need], side=2200)))
        if got is None:
            return None
        for n, w in zip(need, got):
            d["parts"][n]["seen"] = w
        _keep(run, p, rest, d)
    return [d["parts"][n].get("seen", "") for n in pages]


def _overview(path: str, d: dict[str, Any], room: int) -> str:
    parts, chars = d["parts"], sum(len(x["text"]) for x in d["parts"])
    unit = d["unit"]
    head = f"{path}: {d['called']}, {_size(d['bytes'])}, {len(parts)} {unit}{'s' if len(parts) != 1 else ''}, about {round(chars / 6, -2 if chars > 6000 else -1):,.0f} words. Too long to read whole, so here is what is in it."
    out = [head]
    if d.get("title") and d["title"].lower() not in ("untitled", "microsoft word"):
        out.append(f"Title: {d['title']}")
    left = room - sum(map(len, out)) - 900
    if d["contents"]:
        top = [c for c in d["contents"]]
        while top and sum(len(t) + 20 for t, _, _ in top) > left * 0.7 and max(lv for *_, lv in top) > min(lv for *_, lv in top):
            deepest = max(lv for *_, lv in top)
            top = [c for c in top if c[2] < deepest]
        rows, size = [], 0
        for t, at, lv in top:
            rows.append(f"{'  ' * max(0, lv - min(x[2] for x in top))}{at}: {t}")
            size += len(rows[-1])
            if size > left * 0.7:
                rows.append(f"({len(top) - len(rows)} more headings)")
                break
        out.append("Contents:\n" + "\n".join(rows))
    else:                                            # no headings: how each page starts, evenly over the whole file
        step = max(1, len(parts) // max(4, int(left * 0.6 / 90)))
        out.append(f"How {'each' if step == 1 else 'every ' + str(step) + '.'} {unit} starts:\n" + "\n".join(
            f"{x['name']}: {_start(x['text']) or ('(a scan)' if x.get('scan') else '(empty)')}" for x in parts[::step]))
    first = next((x for x in parts if len(x["text"]) > 40), None)
    if first:
        out.append(f"The start of {first['name']}:\n{clip(first['text'], max(400, min(800, left // 4)))}")
    scans = [n for n, x in enumerate(parts) if x.get("scan")]
    if scans:
        out.append(f"Scanned, so without text in the file: {_named(d, scans)}")
    if d.get("files"):
        out.append(_files(path, d, "attached"))
    return "\n\n".join(out)


def _start(text: str) -> str:
    return " ".join(text.split())[:80]


def _how(path: str, d: dict[str, Any]) -> str:
    return f'\n[Look for words in it with find_text(pattern="...", path="{path}"), then read what you need with read_file(path="{path}", part="3") or part="3-5". Say in your answer which {d["unit"]} a fact is from.]'


def _files(path: str, d: dict[str, Any], what: str) -> str:
    files = d["files"]
    rows = [f"{f[0]}\t{_size(f[1])}" + (f"\t{f[2]}" if len(f) > 2 else "") for f in files[:200]]
    name = files[0][0] if files else "name"
    return f"{d['called'].capitalize()}, {len(files)} file{'s' if len(files) != 1 else ''}{' ' + what if what else ''}:\n" + "\n".join(rows) + (f"\n({len(files) - 200} more)" if len(files) > 200 else "") + \
        (f'\n[Open one with read_file(path="{path}/{name}"). Nothing is unpacked on the disk.]' if files else "")


# -- sound and video -------------------------------------------------------------------------------------------

def _media(run: "Run", path: str, p: Path, d: dict[str, Any], part: str) -> Out | str:
    """What it is and what was heard of it so far, and of a video some pictures: spread over all of it, or at the time asked for."""
    long, pics = d["seconds"], []
    try:
        times = [hearing.seconds(x) for x in re.split(r"\s*(?:,|-|–|to)\s*", part) if x] if part else []
    except ValueError as e:
        raise ToolError(str(e)) from None
    if times and max(times) > long + 1:
        raise ToolError(f"it is only {hearing.clock(long)} long")
    head = f"{path}: {d['called']}, {hearing.clock(long)} long, {_size(d['bytes'])}" + (f", {d['video'][0]} x {d['video'][1]}" if d["video"] else "") + ("" if d["sound"] else ", without sound") + "."
    about = "\n".join([*(f"{k}: {v}" for k, v in d["tags"].items()), *(["Chapters: " + "; ".join(f"{at} {t}" for t, at, _ in d["contents"][:60])] if d["contents"] else [])])
    heard = [x for x in d["parts"] if x["text"]]
    if heard:
        about += "\n\nWhat is said in it:\n" + _cut("\n".join(x["text"] for x in heard), 1, budget(run), "listen(")
    note = "".join(f"\n[{n}.]" for n in d["notes"])
    if (deaf := [x for x in d["parts"] if x.get("unheard")]):
        note += f"\n[{'It' if len(deaf) == len(d['parts']) else 'The rest of it'} wasn't listened to yet: listen(path=\"{path}\") gives the words.]"
    if d["video"] and getattr(run.model, "vision", False):
        if len(times) == 2 and times[1] > times[0]:
            times = [times[0] + (times[1] - times[0]) * k / 5 for k in range(6)]
        try:
            got = hearing.frames(run, p, times or [long * (k + 0.5) / 6 for k in range(6)])["pictures"]
        except opened.CantOpen as e:
            raise ToolError(f"{p.name}: {e}") from None
        pics = opened.pictures({"pictures": got})
        note += f"\n[Pictures from {', '.join(hearing.clock(float(x['at'])) for x in got)}. For others use part, like 2:30 or 2:00-2:30.]"
    elif d["video"]:
        note += "\n[The model you are can't see pictures, so only the sound can be used.]"
    text = head + ("\n" + run.outside(path, about.strip()) if about.strip() else "") + note
    if pics:
        run.read_outside = True
        return Out(text, pics)
    return text


def listen(run: "Run", path: str, start: str = "", end: str = "", language: str = "") -> str:
    from .files import place
    p, rest = place(run, path)
    if not p.is_file() or rest or not hearing.is_media(p):
        raise ToolError(f"{path} is no sound or video file" + (" of its own: take it out first" if rest else ""))
    d = get(run, p, "")
    if not d["sound"]:
        raise ToolError(f"{path} has no sound")
    try:
        a, b = hearing.seconds(start) if start else 0.0, hearing.seconds(end) if end else d["seconds"]
    except ValueError as e:
        raise ToolError(str(e)) from None
    want = [n for n, x in enumerate(d["parts"]) if x["to"] > a and x["at"] < b]
    if not want:
        raise ToolError(f"it is only {hearing.clock(d['seconds'])} long")
    now = [n for n in want if d["parts"][n].get("unheard")][:AT_ONCE]
    try:
        if now:
            hearing.fetch(run.cfg, run.stop_event)
        hearing.hear(run, p, d, now, language)
    except (opened.CantOpen, RuntimeError) as e:
        raise ToolError(f"{p.name}: {e}") from None
    _keep(run, p, "", d)
    said, size, last = [], 0, b
    for n in want:
        x = d["parts"][n]
        if x.get("unheard"):
            last = x["at"]
            break
        for t, text in x["said"] or []:
            if a <= t < b:
                said.append([t, text])
    text = hearing.lines(said)
    kept = []
    for line in text.splitlines():
        size += len(line) + 1
        if kept and size > budget(run) * 2:
            last = hearing.seconds(line[1:line.index("]")])
            break
        kept.append(line)
    more = f'\n[That is as far as {hearing.clock(last)}. Go on with start="{hearing.clock(last)}"' + (", or search what was heard with find_text" if len(kept) > 20 else "") + ".]" if last < b - 1 else ""
    return (run.outside(f"what is said in {path}", "\n".join(kept)) + "\n[Written down by a speech model. Names and numbers can be wrong.]" if kept else "Nothing is said there.") + more


def listen_risk(run: "Run", a: dict[str, Any]) -> tuple[str, set[str], str]:
    from .files import _read_risk
    said, risks, more = _read_risk(run, a)
    if not hearing.ready(run.cfg):
        name, size, _ = hearing._which(run.cfg)
        return f"Fetch a speech model to hear what is said in {Path(str(a['path'])).name}", {*risks, INSTALL}, f"{size // 1_000_000} MB, once, from huggingface.co ({name}). The sound stays on this computer."
    return said, risks, more


# -- tables ----------------------------------------------------------------------------------------------------

def _table(run: "Run", path: str, p: Path, rest: str, d: dict[str, Any], part: str, start: int, lines: int) -> str:
    room, tabs = budget(run), d["tables"]
    if not tabs:
        return f"{path} has no sheets with cells."
    note = "".join(f"\n[{n}.]" for n in d.get("notes", []))
    if part or start > 1:
        got = get(run, p, rest, "rows", sheet=part, start=max(1, start), count=lines, most=room * 2)
        last = got["rows"][-1][0] if got["rows"] else start - 1
        text = "\n".join(f"row {n}: {x}" for n, x in got["rows"]) or "(nothing there)"
        return run.outside(f"{path}, sheet {got['name']}", text) + (f"\n[Rows {start} to {last} of {got['of']}. Go on with start={last + 1}, or work it out with ask_table.]" if last < got["of"] else "")
    if sum(t["chars"] + 9 * t["rows"] for t in tabs) <= room:
        out = []
        for t in tabs:
            got = get(run, p, rest, "rows", sheet=t["table"], start=1, count=100_000, most=room * 2)
            out.append(f"Sheet {t['name']!r}{' (hidden)' if t['hidden'] else ''}:\n" + ("\n".join(f"row {n}: {x}" for n, x in got["rows"]) or "(empty)"))
        return run.outside(path, "\n\n".join(out)) + note + _sums(tabs)
    out, each = [f"{path}: {d['called']}, {_size(d['bytes'])}, {len(tabs)} sheet{'s' if len(tabs) > 1 else ''}. Too large to read whole, so here is what is in it."], max(600, room // len(tabs[:12]))
    for t in tabs[:30]:
        rows = [f"Table {t['table']} = sheet {t['name']!r}{' (hidden)' if t['hidden'] else ''}, {t['rows']:,} rows" + (f", names of the columns in row {t['header']}" if t["header"] else ", no row with names of columns")]
        if t["above"]:
            rows.append("Above it: " + clip(" / ".join(x.strip(" |") for x in t["above"]), each // 5))
        rows.append("Columns: " + clip(", ".join(f"{c} ({k}{', ' + repr(was) if was and re.sub(r'\\W+', '_', was.lower()).strip('_') != c else ''})" for c, k, was in t["columns"]), max(300, each // 2)))
        rows += [f"row {n}: {clip(x, each // 5)}" for n, x in (t["first"] if t["rows"] <= 12 else t["first"][: 5 if each > 1500 else 2])]
        rows += ["..."] + [f"row {n}: {clip(x, each // 5)}" for n, x in t["last"]] if t["last"] else []
        out.append("\n".join(rows))
    if len(tabs) > 30:
        out.append(f"({len(tabs) - 30} more sheets: {', '.join(t['name'] for t in tabs[30:80])})")
    return run.outside(path, "\n\n".join(out)) + note + _sums(tabs) + \
        f'\n[Don\'t add up by reading. Use ask_table(path="{path}", sql="SELECT ... FROM t1 ..."): it works on all rows. Some rows as they are: read_file with part="{tabs[0]["name"]}" and start.]'


def _sums(tabs: list[dict[str, Any]]) -> str:
    rows = [f"{t['table']}: row {', '.join(map(str, t['sums'][:8]))}" for t in tabs if t["sums"]]
    return f"\n[Rows that look like totals, so leave them out when you add up: {'; '.join(rows)}.]" if rows else ""


def ask_table(run: "Run", path: str, sql: str, header: int = 0) -> str:
    from .files import place
    p, rest = place(run, path)
    if not p.is_file():
        raise ToolError(f"there is no file {path}")
    got = get(run, p, rest, "ask", sql=sql, header=header, most=min(budget(run), 24_000))
    if not got["rows"]:
        return "No rows. (The query worked and found nothing.)"
    return run.outside(path, " | ".join(got["heads"]) + "\n" + "\n".join(got["rows"])) + ("\n[There are more rows. Add up or narrow it in the query, or use LIMIT and OFFSET.]" if got["more"] else "")


# -- finding ---------------------------------------------------------------------------------------------------

def find(run: "Run", p: Path, rest: str, rx: re.Pattern[str], most: int = 60) -> tuple[list[str], str]:
    """Where it stands in a document, with the page or row, and what couldn't be searched."""
    d, name = get(run, p, rest), rel(p / rest if rest else p, run.folder)
    if d["kind"] == "table":
        got = get(run, p, rest, "find", pattern=rx.pattern, most=20_000)
        many = len(d["tables"]) > 1
        return [f"{name}, {f'sheet {t}, ' if many else ''}row {n}: {clip(x, 300)}" for t, n, x in got["rows"][:most]], "[There are more]" if got["more"] or len(got["rows"]) > most else ""
    if d["kind"] in ("zip", "tar"):
        return [f"{name}/{f[0]}" for f in d["files"] if rx.search(f[0])][:most], ""
    scans = [n for n, x in enumerate(d["parts"]) if x.get("scan") and "seen" not in x]
    note = f"[{name}: {'nothing of it' if len(deaf) == len(d['parts']) else ', '.join(deaf[:8])} was listened to yet, so it wasn't searched. Use listen first.]" if (deaf := [x["name"] for x in d["parts"] if x.get("unheard")]) else ""
    if scans:
        if _words(run, d, p, rest, scans[:20]) is None:
            note = f"[{name}: {_named(d, scans)} are scans without text, so they weren't searched. Look at them with read_file and part.]"
        elif len(scans) > 20:
            note = f"[{name}: {_named(d, scans[20:])} are scans that weren't searched yet. Search again to go on.]"
    out = []
    for x in d["parts"]:
        text = " ".join((x["text"] + " " + x.get("seen", "")).split())      # a line can end in the middle of what is looked for
        for m in rx.finditer(text):
            a, b = max(0, m.start() - 110), min(len(text), m.end() + 160)
            out.append(f"{name}, {x['name'] or 'text'}: {'…' if a else ''}{text[a:b]}{'…' if b < len(text) else ''}")
            if len(out) >= most:
                return out, note + "[There are more: narrow the search]"
            if m.end() == m.start() or sum(o.startswith(f"{name}, {x['name']}:") for o in out[-5:]) >= 5:
                break
    return out, note
