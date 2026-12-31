"""Opens one file somebody gave, in a process of its own behind the wall, and prints what is in it as JSON.

Files can be hostile, so nothing here is imported by the rest of Aura: ``opened.py``
starts this as a program that may read that one file, write nothing and reach
nothing. No macro, script or link in a file is ever run or followed, files in
an archive are only read into memory, and everything has a size limit.
"""

from __future__ import annotations

import base64
import csv
import datetime as dt
import html
import html.parser
import io
import json
import os
import re
import sqlite3
import sys
import time
import zipfile
from typing import Any, Iterator
from xml.etree import ElementTree as ET

MOST = 300_000_000                                   # bytes of one file, and of one thing taken out of an archive
MOST_TEXT = 30_000_000                               # characters kept of one file
MOST_PARTS = 5000
SIDE = 1568                                          # the longest side of a picture for a model

PICTURE = {"png", "jpg", "jpeg", "gif", "webp", "heic", "heif", "avif", "bmp", "tif", "tiff", "ico", "psd", "tga", "ppm", "jp2"}
TABLE = {"xlsx", "xlsm", "xlsb", "xls", "ods", "csv", "tsv", "xltx"}
MEDIA = {"mp3", "wav", "m4a", "aac", "flac", "ogg", "opus", "mp4", "mov", "avi", "mkv", "webm", "m4v", "wmv", "aiff"}


class Cant(Exception):
    """It can't be opened. The message says why, and what would work."""


# -- what kind of file it is ----------------------------------------------------------------------------

def kind_of(name: str, raw: bytes) -> str:
    """By what is in it first: names can be wrong."""
    ext = name.rsplit(".", 1)[-1].lower() if "." in name else ""
    if raw[:5] == b"%PDF-" or b"%PDF-" in raw[:1024]:
        return "pdf"
    if raw[:4] == b"PK\3\4" or raw[:4] == b"PK\5\6":
        try:
            names = set(zipfile.ZipFile(io.BytesIO(raw)).namelist())
        except (zipfile.BadZipFile, ValueError, NotImplementedError):
            raise Cant("it looks like a zip file, but it is damaged") from None
        if "word/document.xml" in names:
            return "docx"
        if "ppt/presentation.xml" in names:
            return "pptx"
        if any(n.startswith("xl/workbook") for n in names):
            return "table"
        if "META-INF/container.xml" in names:
            return "epub"
        if "content.xml" in names and "mimetype" in names:
            return "table" if ext in ("ods", "ots") else "odf"
        return "zip"
    if raw[:8] == b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1":
        return {"msg": "msg", "xls": "table", "xlt": "table"}.get(ext, "ole")
    if raw[:5] == b"{\\rtf":
        return "rtf"
    if ext in ("eml", "mht", "mhtml", "emlx"):
        return "mail"
    if ext == "mbox":
        return "mbox"
    if raw[:3] == b"\xff\xd8\xff" or raw[:8] == b"\x89PNG\r\n\x1a\n" or raw[:4] in (b"GIF8", b"II*\0", b"MM\0*", b"8BPS") or raw[:4] == b"RIFF" and raw[8:12] == b"WEBP":
        return "picture"
    if raw[4:8] == b"ftyp":
        return "picture" if raw[8:12] in (b"heic", b"heix", b"mif1", b"msf1", b"heim", b"heis", b"hevc", b"avif", b"avis") else "media"
    if ext in PICTURE - {"ico"} and b"\0" in raw[:4000]:
        return "picture"
    if ext in MEDIA:
        return "media"
    if raw[:2] == b"\x1f\x8b" or raw[:6] == b"\xfd7zXZ\0" or raw[:3] == b"BZh" or raw[257:262] == b"ustar":
        return "tar"
    if ext in ("csv", "tsv"):
        return "table"
    text = raw[:2] in (b"\xff\xfe", b"\xfe\xff") or b"\0" not in raw[:4000]
    if text and (ext in ("html", "htm", "xhtml") or re.match(rb"\s*(<!doctype html|<html)", raw[:300], re.I)):
        return "html"
    return "text" if text else "other"


NAMES = {"pdf": "PDF", "docx": "Word document", "pptx": "slides", "table": "table", "epub": "book (EPUB)", "odf": "document", "zip": "zip file", "tar": "archive", "msg": "Outlook mail",
         "mail": "saved mail", "mbox": "mailbox", "rtf": "RTF document", "picture": "picture", "html": "web page", "text": "text", "ole": "old Office file", "other": "file of an unknown kind",
         "media": "sound or video"}


def words(raw: bytes) -> str:
    if raw[:2] in (b"\xff\xfe", b"\xfe\xff"):
        return raw.decode("utf-16", errors="replace")
    try:
        return raw.decode("utf-8-sig")
    except UnicodeDecodeError as e:
        cut = raw[: len(raw) - 3] if e.start > len(raw) - 4 else None
        if cut is not None:
            return cut.decode("utf-8-sig", errors="replace")
        return raw.decode("cp1252", errors="replace")


def tidy(text: str) -> str:
    text = re.sub(r"[ \t\xa0\u200b]+", " ", text.replace("\r\n", "\n").replace("\r", "\n").replace("\f", "\n"))
    return re.sub(r"\n{3,}", "\n\n", re.sub(r" ?\n ?", "\n", text)).strip()


# -- documents: every one becomes parts with a name -------------------------------------------------------

def pdf(raw: bytes, password: str = "") -> dict[str, Any]:
    import pypdfium2 as pdfium
    doc = _pdf(raw)
    parts, chars, contents = [], 0, []
    for n in range(min(len(doc), MOST_PARTS)):
        page = doc[n]
        text = ""
        if chars < MOST_TEXT:
            t = page.get_textpage()
            text = tidy(t.get_text_bounded() if t.count_chars() else "")
            t.close()
        pictured = len(text) < 40 and any(True for _ in page.get_objects(filter=[pdfium.raw.FPDF_PAGEOBJ_IMAGE], max_depth=2))
        page.close()
        chars += len(text)
        parts.append({"name": f"page {n + 1}", "text": text, **({"scan": True} if pictured else {})})
    try:
        for b in list(doc.get_toc(max_depth=3))[:400]:
            at = b.get_dest()
            if (title := tidy(b.get_title())) and at is not None and at.get_index() is not None:
                contents.append([title[:120], f"page {at.get_index() + 1}", b.level])
    except Exception:  # noqa: BLE001 - a broken table of contents: the pages are still there
        contents = []
    meta = {k: v for k, v in doc.get_metadata_dict(skip_empty=True).items() if k in ("Title", "Author", "CreationDate")}
    return {"unit": "page", "parts": parts, "contents": contents, "title": tidy(meta.get("Title", ""))[:200], "notes": ["Only the first part of the text was kept"] if chars >= MOST_TEXT else []}


def _pdf(raw: bytes) -> Any:
    import pypdfium2 as pdfium
    try:
        return pdfium.PdfDocument(raw)
    except pdfium.PdfiumError as e:
        if "assword" in str(e):
            raise Cant("it is locked with a password. Ask the person for a copy without one") from None
        raise Cant("the PDF is damaged and can't be opened") from None


W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
A = "{http://schemas.openxmlformats.org/drawingml/2006/main}"
P = "{http://schemas.openxmlformats.org/presentationml/2006/main}"
R = "{http://schemas.openxmlformats.org/officeDocument/2006/relationships}"


def take(z: zipfile.ZipFile, name: str, most: int = MOST) -> bytes:
    """One thing out of an archive, never more than ``most``, whatever the archive says about its size."""
    try:
        with z.open(name) as f:
            data = f.read(most + 1)
    except (RuntimeError, NotImplementedError):
        raise Cant(f"{name} in it is locked with a password, or packed in a way I can't open") from None
    except (zipfile.BadZipFile, EOFError, OSError, ValueError) as e:
        raise Cant(f"{name} in it is damaged ({type(e).__name__})") from None
    except KeyError:
        raise Cant(f"there is no {name} in it") from None
    if len(data) > most:
        raise Cant(f"{name} in it is over {most // 1_000_000} MB when unpacked, so I left it")
    return data


def _xml(z: zipfile.ZipFile, name: str) -> Any:
    try:
        return ET.fromstring(take(z, name, 150_000_000))
    except ET.ParseError:
        raise Cant(f"{name} in it is damaged") from None


class Sections:
    """Text that grows, cut into parts where a heading stands."""

    def __init__(self) -> None:
        self.parts: list[dict[str, Any]] = [{"name": "", "level": 0, "title": "", "text": []}]

    def head(self, title: str, level: int) -> None:
        title = tidy(title).replace("\n", " ")[:200]
        if title and len(self.parts) < MOST_PARTS:
            self.parts.append({"name": "", "level": level, "title": title, "text": ["#" * min(level, 6) + " " + title]})

    def say(self, text: str) -> None:
        if text.strip():
            self.parts[-1]["text"].append(text)

    def done(self, **more: Any) -> dict[str, Any]:
        out, contents = [], []
        for p in self.parts:
            text = tidy("\n".join(p["text"]))
            if text:
                # a very long stretch with no heading is cut too, or there would be nothing to pick from
                for k, piece in enumerate(pieces(text)):
                    out.append({"name": f"section {len(out) + 1}", "text": piece})
                    if p["title"] and not k:
                        contents.append([p["title"], out[-1]["name"], p["level"]])
        return {"unit": "section", "parts": out, "contents": contents, **more}


def pieces(text: str, most: int = 12_000) -> list[str]:
    out = []
    while len(text) > most * 1.5:
        at = max(text.rfind("\n\n", most // 2, most), text.rfind("\n", most // 2, most))
        at = at if at > 0 else most
        out.append(text[:at])
        text = text[at:].lstrip("\n")
    return [*out, text]


def docx(raw: bytes) -> dict[str, Any]:
    z = zipfile.ZipFile(io.BytesIO(raw))
    names = set(z.namelist())
    heads: dict[str, int] = {}
    if "word/styles.xml" in names:
        for st in _xml(z, "word/styles.xml").iter(W + "style"):
            nm = st.find(W + "name")
            name = (nm.get(W + "val") or "").lower() if nm is not None else ""
            lvl = st.find(f"{W}pPr/{W}outlineLvl")
            if m := re.fullmatch(r"heading (\d)", name):
                heads[st.get(W + "styleId", "")] = int(m[1])
            elif name == "title":
                heads[st.get(W + "styleId", "")] = 1
            elif lvl is not None and (lvl.get(W + "val") or "9").isdigit() and int(lvl.get(W + "val") or 9) < 6:
                heads[st.get(W + "styleId", "")] = int(lvl.get(W + "val") or 0) + 1
    out, notes = Sections(), []

    def line(p: Any) -> str:
        bits = []
        for e in p.iter():
            if e.tag == W + "t":
                bits.append(e.text or "")
            elif e.tag == W + "tab":
                bits.append("\t")
            elif e.tag in (W + "br", W + "cr"):
                bits.append("\n")
            elif e.tag == W + "footnoteReference":
                bits.append(f"[note {e.get(W + 'id')}]")
        return "".join(bits)

    def walk(body: Any) -> None:
        for e in body:
            if e.tag == W + "p":
                text, st = line(e), e.find(f"{W}pPr/{W}pStyle")
                level = heads.get(st.get(W + "val", "") if st is not None else "", 0)
                if level and text.strip():
                    out.head(text, level)
                elif text.strip():
                    out.say(("- " if e.find(f"{W}pPr/{W}numPr") is not None else "") + text)
            elif e.tag == W + "tbl":
                rows = [" | ".join(tidy("\n".join(line(p) for p in c.iter(W + "p"))).replace("\n", " ") for c in r.findall(W + "tc")) for r in e.iter(W + "tr")]
                out.say("\n" + "\n".join(rows) + "\n")
            elif e.tag in (W + "sdt", W + "sdtContent", W + "ins", W + "smartTag", W + "customXml"):
                walk(e)
    doc = _xml(z, "word/document.xml")
    for body in doc.iter(W + "body"):
        walk(body)
    if next(doc.iter(W + "del"), None) is not None or next(doc.iter(W + "ins"), None) is not None:
        notes.append("It has tracked changes: what was struck out is left out here, what was added is in")
    for f, what, tag in (("word/footnotes.xml", "Notes", "footnote"), ("word/endnotes.xml", "End notes", "endnote"), ("word/comments.xml", "Comments", "comment")):
        if f in names:
            got = [(x.get(W + "id"), x.get(W + "author"), tidy("\n".join(line(p) for p in x.iter(W + "p")))) for x in _xml(z, f).iter(W + tag) if x.get(W + "type") is None]
            if got := [g for g in got if g[2]]:
                out.head(what, 1)
                out.say("\n".join(f"[note {i}] {t}" if tag != "comment" else f"{who or 'Someone'}: {t}" for i, who, t in got))
    if "word/vbaProject.bin" in names:
        notes.append("It has macros. They are not run")
    return out.done(notes=notes, pictures=[n for n in z.namelist() if n.startswith("word/media/")][:50])


def pptx(raw: bytes) -> dict[str, Any]:
    z = zipfile.ZipFile(io.BytesIO(raw))
    names = set(z.namelist())

    def rels(of: str) -> dict[str, str]:
        f = f"{of.rsplit('/', 1)[0]}/_rels/{of.rsplit('/', 1)[1]}.rels"
        return {r.get("Id", ""): os.path.normpath(os.path.join(of.rsplit("/", 1)[0], r.get("Target", ""))).replace("\\", "/").lstrip("/") for r in _xml(z, f)
                if r.get("TargetMode") != "External"} if f in names else {}

    def said(root: Any) -> tuple[str, list[str]]:
        title, lines = "", []
        for shape in root.iter():
            if shape.tag == P + "sp":
                text = tidy("\n".join("".join((t.text or "") if t.tag == A + "t" else "\n" if t.tag == A + "br" else "" for t in p.iter()) for p in shape.iter(A + "p")))
                ph = shape.find(f"{P}nvSpPr/{P}nvPr/{P}ph")
                kind = ph.get("type", "") if ph is not None else ""
                if kind in ("sldNum", "dt", "ftr") or not text:
                    continue
                if kind in ("title", "ctrTitle") and not title:
                    title = text.replace("\n", " ")
                else:
                    lines.append(text)
            elif shape.tag == A + "tbl":
                lines.append("\n".join(" | ".join(tidy("".join(t.text or "" for t in c.iter(A + "t"))) for c in r.findall(A + "tc")) for r in shape.iter(A + "tr")))
        return title, lines
    main = "ppt/presentation.xml"
    links, parts, contents = rels(main), [], []
    order = [links.get(s.get(R + "id", ""), "") for s in _xml(z, main).iter(P + "sldId")]
    for n, f in enumerate((x for x in order if x in names), 1):
        root = _xml(z, f)
        title, lines = said(root)
        mine = rels(f)
        for t in mine.values():
            if "/charts/chart" in t and t in names:
                lines.append(chart(_xml(z, t)))
        notes = next((t for t in mine.values() if "notesSlide" in t and t in names), "")
        if notes and (spoken := "\n".join(said(_xml(z, notes))[1])):
            lines.append("Speaker notes: " + spoken)
        pics = [t for t in mine.values() if t.startswith("ppt/media/") and t in names]
        parts.append({"name": f"slide {n}", "text": tidy("\n".join([f"# {title}" if title else "", *lines])), **({"pictures": pics[:10]} if pics else {}), **({"hidden": True} if root.get("show") == "0" else {})})
        contents.append([title or (lines[0].split("\n")[0][:80] if lines else "(no text)"), f"slide {n}", 1])
    return {"unit": "slide", "parts": parts, "contents": contents, "notes": []}


def chart(root: Any) -> str:
    c = "{http://schemas.openxmlformats.org/drawingml/2006/chart}"
    rows = []
    for ser in root.iter(c + "ser"):
        get = lambda what: [v.text or "" for v in ser.iterfind(f"{c}{what}//{c}v")][:60]      # noqa: E731, B023
        rows.append(f"{' '.join(get('tx')) or 'values'}: " + ", ".join(f"{a}={b}" for a, b in zip(get("cat") or map(str, range(1, 61)), get("val"))))
    return "Chart: " + "\n".join(rows) if rows else ""


class _Page(html.parser.HTMLParser):
    SKIP = {"script", "style", "noscript", "template", "svg", "head", "iframe", "object"}
    BLOCK = {"p", "div", "br", "li", "tr", "section", "article", "ul", "ol", "table", "blockquote", "pre", "dd", "dt", "figcaption", "header", "footer", "main", "nav"}
    EMPTY = {"br", "img", "hr", "input", "meta", "link", "source", "wbr", "col", "area", "base", "embed", "track", "param"}

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.out, self.buf, self.title = Sections(), [], ""
        self.open: list[tuple[str, bool]] = []       # tags that are open, and whether what is in them isn't shown
        self.head = 0

    def _flush(self) -> None:
        if text := "".join(self.buf):
            self.out.head(text, self.head) if self.head else self.out.say(text)
        self.buf = []

    def handle_starttag(self, tag: str, attrs: Any) -> None:
        a = {k: v or "" for k, v in attrs}
        if tag in self.BLOCK and not self.head:
            self.buf.append("\n- " if tag == "li" else "\n")
        elif tag in ("td", "th"):
            self.buf.append(" | ")
        elif tag == "img" and a.get("alt") and not self._hid():
            self.buf.append(f"[picture: {a['alt'][:200]}]")
        if re.fullmatch(r"h[1-6]", tag) and not self._hid():
            self._flush()
            self.head = int(tag[1])
        if tag not in self.EMPTY:
            shy = tag in self.SKIP - {"head"} or "hidden" in a or re.search(r"display\s*:\s*none|visibility\s*:\s*hidden|font-size\s*:\s*0(?![.\d])|opacity\s*:\s*0(?![.\d])", a.get("style", ""), re.I) is not None
            self.open.append((tag, shy))

    def _hid(self) -> bool:
        return any(h for _, h in self.open)

    def handle_endtag(self, tag: str) -> None:
        if re.fullmatch(r"h[1-6]", tag) and self.head:
            self._flush()
            self.head = 0
        for k in range(len(self.open) - 1, -1, -1):
            if self.open[k][0] == tag:
                del self.open[k:]
                break
        if tag in self.BLOCK and not self.head:
            self.buf.append("\n")

    def handle_data(self, data: str) -> None:
        if self.open and self.open[-1][0] == "title" and not self.title:
            self.title = tidy(data)[:200]
        elif not self._hid() and not any(t == "head" for t, _ in self.open):
            self.buf.append(re.sub(r"\s+", " ", data) if not any(t == "pre" for t, _ in self.open) else data)


def web(text: str) -> dict[str, Any]:
    p = _Page()
    p.feed(text[:MOST_TEXT])
    p.close()
    p._flush()
    return p.out.done(title=p.title, notes=[])


def epub(raw: bytes) -> dict[str, Any]:
    z = zipfile.ZipFile(io.BytesIO(raw))
    root = next((x.get("full-path", "") for x in _xml(z, "META-INF/container.xml").iter() if x.tag.endswith("rootfile")), "")
    book, here = _xml(z, root), root.rsplit("/", 1)[0] + "/" if "/" in root else ""
    items = {x.get("id"): x.get("href", "") for x in book.iter() if x.tag.endswith("}item")}
    title = next((x.text or "" for x in book.iter() if x.tag.endswith("}title")), "")
    parts, contents = [], []
    for ref in (x.get("idref") for x in book.iter() if x.tag.endswith("}itemref")):
        f = os.path.normpath(here + (items.get(ref) or "").split("#")[0]).replace("\\", "/")
        if f in z.namelist():
            got = web(words(take(z, f, 50_000_000)))
            for p in got["parts"]:
                was = p["name"]
                parts.append({**p, "name": f"section {len(parts) + 1}"})
                contents += [[t, parts[-1]["name"], lv] for t, at, lv in got["contents"] if at == was]
    return {"unit": "section", "parts": parts, "contents": contents, "title": title, "notes": []}


def odf(raw: bytes) -> dict[str, Any]:
    z = zipfile.ZipFile(io.BytesIO(raw))
    out = Sections()
    t, tb = "{urn:oasis:names:tc:opendocument:xmlns:text:1.0}", "{urn:oasis:names:tc:opendocument:xmlns:table:1.0}"
    draw = "{urn:oasis:names:tc:opendocument:xmlns:drawing:1.0}"

    def line(e: Any) -> str:
        bits = [e.text or ""]
        for c in e:
            bits.append({t + "tab": "\t", t + "line-break": "\n", t + "s": " " * min(int(c.get(t + "c") or 1), 50)}.get(c.tag, "") or line(c))
            bits.append(c.tail or "")
        return "".join(bits)

    def walk(e: Any) -> None:
        for c in e:
            if c.tag == t + "h":
                out.head(line(c), int(c.get(t + "outline-level") or 1))
            elif c.tag == t + "p":
                out.say(line(c))
            elif c.tag == tb + "table":
                out.say("\n".join(" | ".join(tidy(line(x)) for x in r.iter(tb + "table-cell")) for r in c.iter(tb + "table-row")))
            elif c.tag == t + "tracked-changes":
                continue
            else:
                if c.tag == draw + "page":
                    out.head(c.get(draw + "name") or "Slide", 1)
                walk(c)
    walk(_xml(z, "content.xml"))
    return out.done(notes=[])


def rtf(raw: bytes) -> dict[str, Any]:
    text, out, stack, skip, uc = raw.decode("latin-1"), [], [], False, 1
    gone = 0
    for m in re.finditer(r"\\([a-z]{1,32})(-?\d{1,10})? ?|\\'([0-9a-f]{2})|\\([^a-z])|([{}])|[\r\n]+|([^\\{}\r\n]+)", text, re.I):
        word, num, hx, sym, brace, plain = m.groups()
        if brace == "{":
            stack.append((skip, uc))
        elif brace == "}":
            skip, uc = stack.pop() if stack else (False, 1)
        elif sym == "*" or word in ("fonttbl", "colortbl", "stylesheet", "info", "pict", "object", "header", "footer", "themedata", "listtable", "generator"):
            skip = True
        elif skip:
            continue
        elif word:
            if word in ("par", "line", "row", "sect", "page"):
                out.append("\n")
            elif word in ("tab", "cell"):
                out.append("\t")
            elif word == "uc":
                uc = int(num or 1)
            elif word == "u" and num:
                out.append(chr(int(num) % 65536))
                gone = uc
            elif word in ("emdash", "endash"):
                out.append("-")
            elif word in ("lquote", "rquote"):
                out.append("'")
            elif word in ("ldblquote", "rdblquote"):
                out.append('"')
        elif hx:
            if gone:
                gone -= 1
            else:
                out.append(bytes.fromhex(hx).decode("cp1252", errors="replace"))
        elif sym:
            out.append(sym if sym in "\\{}" else " " if sym == "~" else "")
        elif plain:
            cut = min(gone, len(plain))
            gone -= cut
            out.append(plain[cut:])
    s = Sections()
    s.say("".join(out).encode("utf-16", "surrogatepass").decode("utf-16", "replace"))
    return s.done(notes=[])


# -- mail --------------------------------------------------------------------------------------------------

def _mail(raw: bytes) -> Any:
    import email
    import email.policy
    return email.message_from_bytes(raw, policy=email.policy.default)


def _attached(m: Any) -> list[tuple[str, Any]]:
    out: list[tuple[str, Any]] = []
    for p in m.walk():
        name = p.get_filename()
        if p.get_content_type() == "message/rfc822" and p is not m and not name:
            name = "forwarded.eml"
        if name and not p.is_multipart() or p.get_content_type() == "message/rfc822" and p is not m:
            name = re.sub(r"[\\/\0]", "_", str(name))
            if name in (x for x, _ in out):
                name = f"{len(out) + 1}-{name}"
            out.append((name, p))
    return out


def _bytes(p: Any) -> bytes:
    if p.get_content_type() == "message/rfc822":
        return p.get_payload(0).as_bytes()
    return p.get_payload(decode=True) or b""


def mail_text(m: Any) -> str:
    heads = "\n".join(f"{h}: {tidy(str(m[h]))[:1000]}" for h in ("From", "To", "Cc", "Date", "Subject", "Reply-To") if m[h])
    body = m.get_body(("plain", "html"))
    text = ""
    if body is not None:
        try:
            text = body.get_content()
        except (LookupError, UnicodeError, ValueError):
            text = words(body.get_payload(decode=True) or b"")
        if body.get_content_type() == "text/html":
            text = "\n\n".join(p["text"] for p in web(text)["parts"])
    return heads + "\n\n" + tidy(text)


def mail(raw: bytes) -> dict[str, Any]:
    if raw[:12].split(b"\n")[0].strip().isdigit():     # Apple Mail puts the length in front
        raw = raw.split(b"\n", 1)[1]
    m = _mail(raw)
    files = [[n, len(_bytes(p))] for n, p in _attached(m)]
    return {"unit": "part", "parts": [{"name": f"part {k}", "text": t} for k, t in enumerate(pieces(mail_text(m)), 1)], "contents": [], "title": tidy(str(m["Subject"] or ""))[:200], "files": files, "notes": []}


def mbox(raw: bytes) -> dict[str, Any]:
    parts, contents = [], []
    for k, one in enumerate(re.split(rb"(?m)^From .*\r?\n", raw)[1:MOST_PARTS], 1):
        m = _mail(one)
        parts.append({"name": f"message {k}", "text": mail_text(m)})
        contents.append([f"{tidy(str(m['Date'] or ''))[:40]}, {tidy(str(m['From'] or ''))[:60]}: {tidy(str(m['Subject'] or ''))[:100]}", f"message {k}", 1])
    return {"unit": "message", "parts": parts, "contents": contents, "notes": []}


def _msg(raw: bytes) -> tuple[Any, Any]:
    import olefile
    o = olefile.OleFileIO(io.BytesIO(raw))

    def get(tag: str, at: str = "") -> str:
        for kind, enc in (("001F", "utf-16-le"), ("001E", "cp1252")):
            f = f"{at}__substg1.0_{tag}{kind}"
            if o.exists(f):
                return o.openstream(f).read(MOST_TEXT).decode(enc, errors="replace").strip("\0")
        return ""
    return o, get


def msg(raw: bytes) -> dict[str, Any]:
    o, get = _msg(raw)
    who = " ".join(x for x in (get("0C1A"), f"<{get('5D01') or get('0C1F')}>" if get("5D01") or get("0C1F") else "") if x)
    date = re.search(r"^Date: (.*)$", get("007D"), re.M)
    body = get("1000")
    if not body and o.exists("__substg1.0_10130102"):
        body = "\n\n".join(p["text"] for p in web(words(o.openstream("__substg1.0_10130102").read(MOST_TEXT)))["parts"])
    heads = [("From", who), ("To", get("0E04")), ("Cc", get("0E03")), ("Date", date[1].strip() if date else ""), ("Subject", get("0037"))]
    text = "\n".join(f"{k}: {v}" for k, v in heads if v) + "\n\n" + tidy(body)
    return {"unit": "part", "parts": [{"name": f"part {k}", "text": t} for k, t in enumerate(pieces(text), 1)], "contents": [], "title": get("0037"), "files": [[n, len(d)] for n, d in _msg_files(raw)], "notes": []}


def _msg_files(raw: bytes) -> list[tuple[str, bytes]]:
    o, get = _msg(raw)
    out = []
    for at in sorted({d[0] for d in o.listdir() if d[0].startswith("__attach")}):
        if o.exists(f := f"{at}/__substg1.0_37010102"):
            name = re.sub(r"[\\/\0]", "_", get("3707", at + "/") or get("3704", at + "/") or "attachment")
            out.append((name if name not in (n for n, _ in out) else f"{len(out) + 1}-{name}", o.openstream(f).read(MOST)))
    return out


# -- archives ------------------------------------------------------------------------------------------------

def _tar(raw: bytes) -> Any:
    import tarfile
    try:
        return tarfile.open(fileobj=io.BytesIO(raw), mode="r:*")
    except (tarfile.TarError, EOFError, OSError):
        return None


def _one_packed(name: str, raw: bytes) -> tuple[str, bytes]:
    """A single packed file, like notes.txt.gz."""
    import bz2
    import gzip
    import lzma
    how = gzip.GzipFile if raw[:2] == b"\x1f\x8b" else bz2.BZ2File if raw[:3] == b"BZh" else lzma.LZMAFile
    try:
        with how(io.BytesIO(raw)) as f:
            data = f.read(MOST + 1)
    except (OSError, EOFError, lzma.LZMAError):
        raise Cant("the archive is damaged") from None
    if len(data) > MOST:
        raise Cant("it is too large when unpacked")
    return re.sub(r"\.(gz|bz2|xz)$", "", name) or "file", data


def listing(name: str, raw: bytes, kind: str) -> dict[str, Any]:
    if kind == "zip":
        files = [[i.filename, i.file_size, "%04d-%02d-%02d" % i.date_time[:3]] for i in zipfile.ZipFile(io.BytesIO(raw)).infolist() if not i.is_dir() and not i.filename.startswith("__MACOSX/")]
    else:
        t, files = _tar(raw), []
        if t is None:
            inner, data = _one_packed(name, raw)
            files = [[inner, len(data)]]
        else:
            for m in t:
                if m.isfile():
                    files.append([m.name, m.size, time.strftime("%Y-%m-%d", time.gmtime(m.mtime))])
                if len(files) >= 20_000:
                    break
    return {"unit": "file", "parts": [], "contents": [], "files": files, "notes": []}


def inside(name: str, raw: bytes, rest: str) -> tuple[str, bytes, str]:
    """One file out of an archive, a mail or a document, in memory only, and what is left of the way: an attachment can be a zip again."""
    kind = kind_of(name, raw)
    here: list[str] = []
    if kind in ("zip", "tar", "mail", "msg"):
        here = [f[0] for f in (mail(raw) if kind == "mail" else msg(raw) if kind == "msg" else listing(name, raw, kind))["files"]]
    elif raw[:2] == b"PK":
        here = zipfile.ZipFile(io.BytesIO(raw)).namelist()
    want = max((n for n in here if rest == n or rest.startswith(n + "/")), key=len, default=rest)
    got, data = _inside(name, raw, want, kind)
    return got, data, rest[len(want) + 1:]


def _inside(name: str, raw: bytes, want: str, kind: str) -> tuple[str, bytes]:
    if kind in ("mail", "msg"):
        got = _attached(_mail(raw)) if kind == "mail" else _msg_files(raw)
        for n, p in got:
            if n == want:
                return n, p if kind == "msg" else _bytes(p)
        raise Cant(f"there is no {want} attached. There is: {', '.join(n for n, _ in got) or 'nothing'}")
    if kind == "tar":
        t = _tar(raw)
        if t is None:
            n, data = _one_packed(name, raw)
            if n == want:
                return n, data
            raise Cant(f"there is no {want} in it, only {n}")
        for m in t:
            if m.isfile() and m.name == want:
                if m.size > MOST:
                    raise Cant(f"{want} is too large")
                return want.rsplit("/", 1)[-1], t.extractfile(m).read(MOST)
        raise Cant(f"there is no {want} in it")
    if raw[:2] == b"PK":
        z = zipfile.ZipFile(io.BytesIO(raw))
        if want not in z.namelist():
            near = [n for n in z.namelist() if n.lower().endswith(want.lower().rsplit("/", 1)[-1])][:5]
            raise Cant(f"there is no {want} in it." + (f" There is: {', '.join(near)}" if near else ""))
        return want.rsplit("/", 1)[-1], take(z, want)
    raise Cant(f"{name} is a {NAMES[kind]}, so it has no files inside")


# -- tables ----------------------------------------------------------------------------------------------------

def sheets(name: str, raw: bytes) -> Iterator[tuple[str, list[list[Any]], bool]]:
    """Each sheet with its rows and whether it is hidden."""
    if raw[:2] == b"PK" or raw[:4] == b"\xd0\xcf\x11\xe0":
        import python_calamine as pc
        try:
            book = pc.CalamineWorkbook.from_filelike(io.BytesIO(raw))
        except pc.PasswordError:
            raise Cant("it is locked with a password. Ask the person for a copy without one") from None
        except pc.CalamineError as e:
            raise Cant(f"the workbook can't be opened ({str(e)[:200]})") from None
        waiting = unworked(raw)
        for m in book.sheets_metadata:
            if str(m.typ).endswith("WorkSheet"):
                more = {} if name.lower().endswith("ods") else {"load_merged_cells": False}
                rows = book.get_sheet_by_name(m.name, **more).to_python(skip_empty_area=False)
                for r, c, formula in waiting.get(m.name, []):
                    rows += [[] for _ in range(r - len(rows))]
                    rows[r - 1] += [""] * (c - len(rows[r - 1]))
                    rows[r - 1][c - 1] = rows[r - 1][c - 1] or formula
                yield m.name, rows, not str(m.visible).endswith("Visible")
        return
    text = words(raw)
    try:
        by = "\t" if name.lower().endswith("tsv") else csv.Sniffer().sniff(text[:20_000], ",;\t|").delimiter
    except csv.Error:
        by = ","
    csv.field_size_limit(10_000_000)
    yield re.sub(r"\.\w+$", "", name), [[value(x) for x in r] for r in csv.reader(io.StringIO(text, newline=""), delimiter=by)], False


def unworked(raw: bytes) -> dict[str, list[tuple[int, int, str]]]:
    """Formulas that nobody has worked out yet: a script wrote them, and no spreadsheet program has opened the file since."""
    if raw[:2] != b"PK" or len(raw) > 20_000_000:
        return {}
    try:
        z = zipfile.ZipFile(io.BytesIO(raw))
        bare = re.compile(rb"</f>\s*(<v\s*/>|<v>\s*</v>)?\s*</c>")
        if not any(n.startswith("xl/worksheets/") and n.endswith(".xml") and bare.search(take(z, n)) for n in z.namelist()):
            return {}
        import openpyxl
        book, known = openpyxl.load_workbook(io.BytesIO(raw), read_only=True), openpyxl.load_workbook(io.BytesIO(raw), read_only=True, data_only=True)
        return {s.title: [(c.row, c.column, c.value) for row, was in zip(s.iter_rows(), known[s.title].iter_rows()) for c, w in zip(row, was) if isinstance(c.value, str) and c.value.startswith("=") and w.value is None] for s in book.worksheets}
    except Exception:                                # noqa: BLE001 - the values that are there can still be read
        return {}


def value(x: str) -> Any:
    """A number where the text is plainly one. Things like 007 or +1 555 stay as they are written."""
    t = x.strip()
    if re.fullmatch(r"-?(0|[1-9]\d{0,14})", t):
        return int(t)
    if re.fullmatch(r"-?(0|[1-9]\d{0,14})\.\d{1,12}", t):
        return float(t)
    return x


def plain(v: Any) -> Any:
    if v is None or v == "":
        return None
    if isinstance(v, bool):
        return int(v)
    if isinstance(v, float) and v.is_integer() and abs(v) < 1e15:
        return int(v)
    if isinstance(v, dt.datetime):
        return v.isoformat(" ") if v.time() != dt.time() else v.date().isoformat()
    if isinstance(v, (dt.date, dt.time)):
        return v.isoformat()
    if isinstance(v, dt.timedelta):
        return v.total_seconds() / 3600
    return v if isinstance(v, (int, float, str)) else str(v)


def header(rows: list[list[Any]]) -> int:
    """Which row holds the names of the columns, counted from 0. -1 when none does."""
    full = [sum(c not in (None, "") for c in r) for r in rows[:200]]
    if not full or not max(full):
        return -1
    wide = sorted(full)[int(len(full) * 0.8)] if len(full) > 5 else max(full)
    for n, r in enumerate(rows[:40]):
        cells = [c for c in r if c not in (None, "")]
        if not any(full[n + 1:]):
            return -1                                # nothing below it: that is a remark, not a heading
        if len(cells) >= max(1, wide * 0.6) and all(isinstance(c, str) for c in cells) and len(set(cells)) > len(cells) * 0.7:
            if len(cells) > 1 or wide == 1 and len(cells[0]) < 40:
                return n
    return -1


def columns(names: list[Any], wide: int) -> list[str]:
    out: list[str] = []
    for k in range(wide):
        c = names[k] if k < len(names) else None
        s = re.sub(r"\W+", "_", str(c or "").strip().lower()).strip("_")[:40] or f"col{k + 1}"
        s = f"c_{s}" if s[0].isdigit() else s
        s = f"{s}_" if s in ("row", "select", "from", "where", "order", "group", "table", "index", "to", "by", "limit", "values", "all", "and", "or", "not", "in", "is", "as", "on", "set", "case", "when", "end", "desc", "asc", "check", "default", "references", "union", "join") else s
        n, base = 2, s
        while s in out:
            s, n = f"{base}_{n}", n + 1
        out.append(s)
    return out


def _wide(rows: list[list[Any]]) -> int:
    wide = max((len(r) for r in rows), default=0)
    while wide and all(len(r) < wide or r[wide - 1] in (None, "") for r in rows):
        wide -= 1
    return wide


_TOTAL = re.compile(r"^\W*(grand |sub ?)?(totals?|sum|summe|gesamt|average|tổng( cộng)?)\b", re.I)


def tables(name: str, raw: bytes) -> dict[str, Any]:
    out = []
    for k, (title, rows, hidden) in enumerate(sheets(name, raw), 1):
        wide, at = _wide(rows), header(rows)
        while rows and all(c in (None, "") for c in rows[-1]):
            rows.pop()
        data = rows[at + 1:]
        cols = columns(rows[at] if at >= 0 else [], wide)
        kinds = []
        for c in range(wide):
            vals = [plain(r[c]) for r in data if c < len(r) and r[c] not in (None, "")]
            num = sum(isinstance(v, (int, float)) for v in vals)
            kinds.append("empty" if not vals else "number" if num == len(vals) else "text" if not num else "mixed")
        sums = [at + 2 + n for n, r in enumerate(data) if any(isinstance(c, str) and _TOTAL.match(c) for c in r[:3])]
        out.append({"table": f"t{k}", "name": title, "rows": len(data), "header": at + 1, "columns": [[c, k_, tidy(str(rows[at][n]))[:60] if at >= 0 and n < len(rows[at]) else ""] for n, (c, k_) in enumerate(zip(cols, kinds))],
                    "above": [_row(r) for r in rows[:max(at, 0)] if any(c not in (None, "") for c in r)][:10], "first": [[at + 2 + n, _row(r[:wide])] for n, r in enumerate(data[:5 if len(data) > 12 else 12])],
                    "last": [[len(rows) - n, _row(rows[len(rows) - n - 1][:wide])] for n in (1, 0) if len(data) > 12], "sums": sums[:20], "hidden": hidden, "chars": sum(len(str(c)) + 1 for r in rows for c in r if c is not None)})
    return {"unit": "sheet", "parts": [], "contents": [], "tables": out, "notes": (["It has macros. They are not run"] if name.lower().endswith("xlsm") else [])
            + (["Cells that start with = are formulas without a result yet. A spreadsheet program works them out when it opens the file"] if unworked(raw) else [])}


def _row(r: list[Any]) -> str:
    return " | ".join("" if (v := plain(c)) is None else str(v).replace("\n", " ")[:300] for c in r)


def rows_of(name: str, raw: bytes, sheet: str, start: int, count: int, most: int) -> dict[str, Any]:
    all_ = list(sheets(name, raw))
    k = _which(all_, sheet)
    title, rows, _ = all_[k]
    wide = _wide(rows)
    out, size = [], 0
    for n, r in enumerate(rows[start - 1:start - 1 + count], start):
        line = _row(r[:wide])
        if size + len(line) > most and out:
            break
        out.append([n, line])
        size += len(line) + 1
    return {"name": title, "rows": out, "of": len(rows)}


def _which(all_: list[Any], sheet: str) -> int:
    if not sheet:
        return 0
    s = sheet.strip().lower()
    for k, (title, _, _) in enumerate(all_):
        if s in (title.lower(), f"t{k + 1}", str(k + 1), f"sheet {k + 1}"):
            return k
    raise Cant(f"there is no sheet {sheet!r}. There is: {', '.join(t for t, _, _ in all_)}")


def num(x: Any) -> float | None:
    """What a person means with $1,234.50 or (12) or 1.234,50 €."""
    if x is None or isinstance(x, (int, float)):
        return x
    t = str(x).strip()
    neg = t.startswith("(") and t.endswith(")") or "-" in t[:3] or t.endswith("-")
    t = re.sub(r"[^\d.,]", "", t)
    if not re.search(r"\d", t):
        return None
    if re.fullmatch(r"\d{1,3}(\.\d{3})+(,\d+)?", t) and ("," in t or t.count(".") > 1) or re.fullmatch(r"\d+,\d{1,2}", t):
        t = t.replace(".", "").replace(",", ".")
    t = t.replace(",", "")
    try:
        return (-1 if neg else 1) * float(t) / (100 if str(x).strip().endswith("%") else 1)
    except ValueError:
        return None


def find(name: str, raw: bytes, pattern: str, most: int) -> dict[str, Any]:
    rx, out, size = re.compile(pattern, re.I), [], 0
    for title, rows, _ in sheets(name, raw):
        wide = _wide(rows)
        for n, r in enumerate(rows, 1):
            line = _row(r[:wide])
            if rx.search(line):
                out.append([title, n, line[:1000]])
                size += len(line)
                if len(out) >= 200 or size > most:
                    return {"rows": out, "more": True}
    return {"rows": out, "more": False}


def ask(name: str, raw: bytes, sql: str, head: int, most: int) -> dict[str, Any]:
    db = sqlite3.connect(":memory:")
    db.create_function("num", 1, num, deterministic=True)
    for k, (title, rows, _) in enumerate(sheets(name, raw), 1):
        wide, at = _wide(rows), head - 1 if head > 0 else header(rows)
        cols = columns(rows[at] if 0 <= at < len(rows) else [], wide)
        db.execute(f"CREATE TABLE t{k} (row INTEGER" + "".join(f', "{c}"' for c in cols) + ")")
        db.executemany(f"INSERT INTO t{k} VALUES ({','.join('?' * (wide + 1))})",
                       ((n, *(plain(c) for c in r[:wide]), *[None] * (wide - len(r))) for n, r in enumerate(rows[at + 1:], at + 2) if any(c not in (None, "") for c in r)))
    may = {sqlite3.SQLITE_SELECT, sqlite3.SQLITE_READ, sqlite3.SQLITE_FUNCTION, sqlite3.SQLITE_RECURSIVE}
    db.set_authorizer(lambda what, *a: sqlite3.SQLITE_OK if what in may and "load_extension" not in a else sqlite3.SQLITE_DENY)
    end = time.monotonic() + 40
    db.set_progress_handler(lambda: int(time.monotonic() > end), 100_000)
    try:
        cur = db.execute(sql.strip().rstrip(";"))
        heads = [d[0] for d in cur.description or []]
        got, size = [], 0
        for r in cur:
            line = " | ".join("" if v is None else repr(round(v, 10)) if isinstance(v, float) else str(v).replace("\n", " ")[:500] for v in r)
            size += len(line) + 1
            if size > most or len(got) >= 500:
                return {"heads": heads, "rows": got, "more": True}
            got.append(line)
        return {"heads": heads, "rows": got, "more": False}
    except sqlite3.Error as e:
        said = "it took too long" if "interrupted" in str(e) else "only SELECT is possible here: the file isn't changed" if "not authorized" in str(e) else str(e)
        raise Cant(f"{said}. The tables: " + "; ".join(f"{t}({', '.join(c[1] for c in db_cols(db, t))})" for t in (f"t{n}" for n in range(1, k + 1)))[:2500]) from None


def db_cols(db: Any, t: str) -> list[Any]:
    db.set_authorizer(None)
    return db.execute(f"PRAGMA table_info({t})").fetchall()


# -- pictures ------------------------------------------------------------------------------------------------------

def _image(raw: bytes) -> Any:
    from PIL import Image
    Image.MAX_IMAGE_PIXELS = 250_000_000
    try:
        import pillow_heif
        pillow_heif.register_heif_opener()
    except ImportError:
        pass
    try:
        return Image.open(io.BytesIO(raw))
    except (OSError, ValueError, Image.DecompressionBombError) as e:
        raise Cant(f"the picture can't be opened ({str(e)[:150]})") from None


def _send(im: Any, side: int = SIDE) -> dict[str, Any]:
    from PIL import ImageOps
    im = ImageOps.exif_transpose(im)
    seen = "A" in im.getbands() or im.mode == "P"
    im.thumbnail((side, side))
    f = io.BytesIO()
    small = im.convert("RGBA" if seen else "RGB")
    if seen or im.width * im.height < 400_000 and (small.getcolors(5000) or 0):
        small.save(f, "PNG")
        return {"type": "image/png", "data": base64.b64encode(f.getvalue()).decode()}
    small.save(f, "JPEG", quality=85)
    return {"type": "image/jpeg", "data": base64.b64encode(f.getvalue()).decode()}


def picture(raw: bytes) -> dict[str, Any]:
    im = _image(raw)
    n = getattr(im, "n_frames", 1) if (im.format or "") in ("TIFF", "MPO") else 1
    taken = ""
    try:
        ex = im.getexif()
        taken = str(ex.get_ifd(0x8769).get(36867) or ex.get(306) or "")[:16].replace(":", "-", 2)
    except Exception:  # noqa: BLE001 - only a date hangs on it
        pass
    return {"unit": "page", "parts": [{"name": f"page {k + 1}", "text": "", "scan": True} for k in range(min(n, 500))], "contents": [], "size": [im.width, im.height], "taken": taken, "format": im.format, "notes": []}


def show(name: str, raw: bytes, pages: list[int], side: int) -> dict[str, Any]:
    kind = kind_of(name, raw)
    if kind == "picture":
        im, out = _image(raw), []
        for p in pages:
            try:
                im.seek(p - 1)
            except EOFError:
                raise Cant(f"there is no page {p}") from None
            out.append(_send(im.copy(), side))
        return {"pictures": out}
    if kind != "pdf":
        raise Cant(f"a {NAMES[kind]} has no pages that can be shown as a picture")
    doc, out = _pdf(raw), []
    for p in pages:
        if not 1 <= p <= len(doc):
            raise Cant(f"there is no page {p}. It has {len(doc)}")
        page = doc[p - 1]
        w, h = page.get_size()
        out.append(_send(page.render(scale=min(6, side / max(w, h, 1)), may_draw_forms=True).to_pil(), side))
        page.close()
    return {"pictures": out}


# -- the program -------------------------------------------------------------------------------------------------------

HOW = {"pdf": pdf, "docx": docx, "pptx": pptx, "epub": epub, "odf": odf, "rtf": rtf, "mail": mail, "mbox": mbox, "msg": msg, "picture": picture}


def answer(q: dict[str, Any]) -> dict[str, Any]:
    if os.path.getsize(q["path"]) > MOST:
        raise Cant(f"it is over {MOST // 1_000_000} MB")
    with open(q["path"], "rb") as f:
        raw = f.read()
    name = os.path.basename(q["path"])
    rest, deep = q.get("rest", ""), 0
    while rest and deep < 4:
        name, raw, rest = inside(name, raw, rest)
        deep += 1
    kind = kind_of(name, raw)
    about = {"kind": kind, "called": NAMES[kind], "bytes": len(raw), "name": name}
    if q["do"] == "pictures":
        return about | show(name, raw, q["pages"], q.get("side", SIDE))
    if q["do"] == "rows":
        return about | rows_of(name, raw, q.get("sheet", ""), q["start"], q["count"], q["most"])
    if q["do"] == "find":
        return about | find(name, raw, q["pattern"], q["most"])
    if q["do"] == "ask":
        if kind != "table":
            raise Cant(f"{name} is a {NAMES[kind]}, not a table")
        return about | ask(name, raw, q["sql"], q.get("header", 0), q["most"])
    if kind == "table":
        return about | tables(name, raw)
    if kind in ("zip", "tar"):
        return about | listing(name, raw, kind)
    if kind == "html":
        return about | web(words(raw))
    if kind == "text":
        return about | {"unit": "", "parts": [{"name": "", "text": words(raw)[:MOST_TEXT]}], "contents": [], "notes": []}
    if kind in HOW:
        return about | HOW[kind](raw)
    raise Cant({"media": "a sound or video file has to be taken out of the zip or mail first", "ole": "it is in an old Office format. Ask the person to save it as a new one (.docx, .pptx), or open it in its own app"}.get(
        kind, f"it is a kind of file I don't know, starting with {raw[:12]!r}. Its own app may open it"))


def main() -> int:
    try:
        import resource
        resource.setrlimit(resource.RLIMIT_AS, (4 << 30, 4 << 30)) if sys.platform.startswith("linux") else None
        resource.setrlimit(resource.RLIMIT_CPU, (110, 110))
    except (ImportError, ValueError, OSError):
        pass                                         # Windows: the job it runs in has the limits
    out = os.fdopen(os.dup(1), "wb")
    os.dup2(2, 1)                                    # what a library prints doesn't get into the answer
    try:
        got = answer(json.loads(sys.argv[1]))
    except Cant as e:
        got = {"cant": str(e)}
    except MemoryError:
        got = {"cant": "it is too large to open"}
    except Exception as e:  # noqa: BLE001 - a damaged file can break a parser in any way
        got = {"cant": f"it seems damaged: {type(e).__name__}: {str(e)[:200]}"}
    out.write(json.dumps(got, ensure_ascii=False).encode("utf-8", "replace"))
    out.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
