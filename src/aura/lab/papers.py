"""Small writers for the files that practice jobs and tests need: PDF, Word, Excel. Just enough of each to be a real one."""

from __future__ import annotations

import io
import zipfile
from typing import Any
from xml.sax.saxutils import escape

_ZIP = '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
_OFFICE = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"


def pdf(pages: list[str], contents: list[tuple[str, int]] | None = None) -> bytes:
    """Pages of plain text in Helvetica. ``contents`` are chapters with the page they start on, from 1."""
    objs: list[bytes] = [b"", b"", b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica /Encoding /WinAnsiEncoding >>"]
    kids = []
    for text in pages:
        lines = "\n".join(f"({x.translate({92: r'\\', 40: r'\(', 41: r'\)'})}) Tj T*" for x in text.split("\n"))
        body = f"BT /F1 10 Tf 13 TL 50 790 Td\n{lines}\nET".encode("cp1252", "replace")
        objs.append(b"<< /Length %d >>\nstream\n" % len(body) + body + b"\nendstream")
        objs.append(b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 595 842] /Resources << /Font << /F1 3 0 R >> >> /Contents %d 0 R >>" % len(objs))
        kids.append(len(objs))
    more = b""
    if contents:
        top = len(objs) + 1
        objs.append(b"<< /Type /Outlines /First %d 0 R /Last %d 0 R /Count %d >>" % (top + 1, top + len(contents), len(contents)))
        for n, (title, page) in enumerate(contents):
            objs.append(b"<< /Title (%s) /Parent %d 0 R /Dest [%d 0 R /Fit]%s%s >>" % (title.encode("cp1252", "replace"), top, kids[page - 1], b" /Next %d 0 R" % (top + n + 2) if n < len(contents) - 1 else b"",
                                                                                 b" /Prev %d 0 R" % (top + n) if n else b""))
        more = b" /Outlines %d 0 R" % top
    objs[0] = b"<< /Type /Catalog /Pages 2 0 R%s >>" % more
    objs[1] = b"<< /Type /Pages /Kids [%s] /Count %d >>" % (b" ".join(b"%d 0 R" % k for k in kids), len(kids))
    out, at = bytearray(b"%PDF-1.4\n%\xe2\xe3\xcf\xd3\n"), []
    for n, o in enumerate(objs, 1):
        at.append(len(out))
        out += b"%d 0 obj\n" % n + o + b"\nendobj\n"
    start = len(out)
    out += b"xref\n0 %d\n0000000000 65535 f \n" % (len(objs) + 1) + b"".join(b"%010d 00000 n \n" % a for a in at)
    return bytes(out + b"trailer\n<< /Size %d /Root 1 0 R >>\nstartxref\n%d\n%%%%EOF\n" % (len(objs) + 1, start))


def picture(lines: list[str], size: tuple[int, int] = (1000, 1300)) -> Any:
    """A sheet of paper with words on it, as a scanner would see it."""
    from PIL import Image, ImageDraw, ImageFont
    im = Image.new("RGB", size, "#f6f3ec")
    d, font = ImageDraw.Draw(im), ImageFont.load_default(30)
    for n, x in enumerate(lines):
        d.text((80, 90 + n * 52), x, fill="#1d1d1d", font=font)
    return im


def scan(pages: list[list[str]]) -> bytes:
    """A PDF with pictures of pages in it and no text."""
    f = io.BytesIO()
    ims = [picture(p) for p in pages]
    ims[0].save(f, "PDF", save_all=True, append_images=ims[1:], resolution=120)
    return f.getvalue()


def _pack(files: dict[str, str]) -> bytes:
    f = io.BytesIO()
    with zipfile.ZipFile(f, "w", zipfile.ZIP_DEFLATED) as z:
        for name, text in files.items():
            z.writestr(name, _ZIP + text)
    return f.getvalue()


def docx(paragraphs: list[str]) -> bytes:
    """A Word document. A line that starts with # is a heading."""
    w = 'xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"'
    body = "".join(f'<w:p>{"<w:pPr><w:pStyle w:val=\"H1\"/></w:pPr>" if p.startswith("# ") else ""}<w:r><w:t xml:space="preserve">{escape(p.removeprefix("# "))}</w:t></w:r></w:p>' for p in paragraphs)
    kind = "application/vnd.openxmlformats-officedocument.wordprocessingml."
    return _pack({"[Content_Types].xml": f'<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types"><Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
                                         f'<Override PartName="/word/document.xml" ContentType="{kind}document.main+xml"/><Override PartName="/word/styles.xml" ContentType="{kind}styles+xml"/></Types>',
                  "_rels/.rels": f'<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships"><Relationship Id="r1" Type="{_OFFICE}/officeDocument" Target="word/document.xml"/></Relationships>',
                  "word/_rels/document.xml.rels": f'<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships"><Relationship Id="r1" Type="{_OFFICE}/styles" Target="styles.xml"/></Relationships>',
                  "word/styles.xml": f'<w:styles {w}><w:style w:type="paragraph" w:styleId="H1"><w:name w:val="heading 1"/></w:style></w:styles>',
                  "word/document.xml": f"<w:document {w}><w:body>{body}</w:body></w:document>"})


def xlsx(sheets: dict[str, list[list[Any]]], hidden: set[str] = frozenset()) -> bytes:
    """An Excel workbook of text and numbers."""
    m, kind = 'xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"', "application/vnd.openxmlformats-officedocument.spreadsheetml."

    def cell(v: Any) -> str:
        if v is None:
            return "<c/>"
        return f"<c><v>{v}</v></c>" if isinstance(v, (int, float)) else f'<c t="inlineStr"><is><t xml:space="preserve">{escape(str(v))}</t></is></c>'
    files = {"[Content_Types].xml": '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types"><Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
                                    f'<Override PartName="/xl/workbook.xml" ContentType="{kind}sheet.main+xml"/>' + "".join(f'<Override PartName="/xl/worksheets/s{n}.xml" ContentType="{kind}worksheet+xml"/>' for n in range(1, len(sheets) + 1)) + "</Types>",
             "_rels/.rels": f'<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships"><Relationship Id="r1" Type="{_OFFICE}/officeDocument" Target="xl/workbook.xml"/></Relationships>',
             "xl/workbook.xml": f'<workbook {m} xmlns:r="{_OFFICE}"><sheets>' + "".join(f'<sheet name="{escape(t)}" sheetId="{n}"{" state=\"hidden\"" if t in hidden else ""} r:id="r{n}"/>' for n, t in enumerate(sheets, 1)) + "</sheets></workbook>",
             "xl/_rels/workbook.xml.rels": '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">' + "".join(f'<Relationship Id="r{n}" Type="{_OFFICE}/worksheet" Target="worksheets/s{n}.xml"/>' for n in range(1, len(sheets) + 1)) + "</Relationships>"}
    for n, rows in enumerate(sheets.values(), 1):
        files[f"xl/worksheets/s{n}.xml"] = f"<worksheet {m}><sheetData>" + "".join(f'<row r="{k}">{"".join(map(cell, r))}</row>' for k, r in enumerate(rows, 1)) + "</sheetData></worksheet>"
    return _pack(files)
