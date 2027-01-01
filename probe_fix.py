"""Right (or deliberately wrong) edits written by hand for some office tasks, scored as they are and after LibreOffice saved them once."""
import copy, json, shutil, subprocess, sys, tempfile, zipfile
from pathlib import Path
from pptx import Presentation
from pptx.util import Pt, Cm, Inches
from pptx.dml.color import RGBColor
from pptx.enum.text import PP_ALIGN
from pptx.oxml.ns import qn
from pptx.oxml.xmlchemy import OxmlElement
from aura.config import Config
from aura.lab.outside import osworld, screen
from aura.lab.outside.docker import docker

cfg = Config.load(); osworld.ready(cfg)
T = {t["id"][:8]: t for _, t in screen._tasks(cfg)}

def leaves(shapes):
    for s in shapes:
        if s.shape_type == 6: yield from leaves(s.shapes)
        else: yield s
def runs(s): return [r for p in s.text_frame.paragraphs for r in p.runs] if s.has_text_frame else []
E = {}
def edit(i, tag="right"): return lambda f: E.setdefault(i, []).append((tag, f))
def deck(f):
    def g(path):
        p = Presentation(path); f(p); p.save(path)
    return g

@edit("7dbc52a6")
@deck
def _(p):
    s = p.slides[1]; t = s.shapes.title
    for r in runs(t): r.font.bold = True
    s.notes_slide.notes_text_frame.text = t.text
@edit("15aece23")
@deck
def _(p):
    t = p.slides[1].shapes[0]; t.top = p.slide_height - t.height - Inches(.3)
@edit("ac1b39ff")
@deck
def _(p):
    t = [x for x in p.slides[2].shapes if x.has_table][0]; t.top = p.slide_height - t.height
@edit("841b50aa")
@deck
def _(p):
    s = p.slides[0]; s.notes_slide.notes_text_frame.text = "APP"; s.background.fill.solid(); s.background.fill.fore_color.rgb = RGBColor(128, 0, 128)
@edit("5c1a6c3d")
@deck
def _(p):
    for s in leaves(p.slides[0].shapes):
        for r in runs(s):
            r.font.bold = True
            if s.name == "TextBox 18": r.font.size = Pt(44); r.font.underline = True
@edit("05dd4c1d")
@deck
def _(p):
    for n, a in ((2, PP_ALIGN.RIGHT), (3, PP_ALIGN.CENTER), (4, PP_ALIGN.LEFT)):
        s = next(s for s in leaves(p.slides[n].shapes) if s.has_text_frame and s.text.strip())
        for q in s.text_frame.paragraphs: q.alignment = a
def note(font):
    def f(p):
        q = p.slides[1].shapes[0].text_frame.paragraphs[0]; q.alignment = PP_ALIGN.RIGHT
        end = q._p.find(qn("a:endParaRPr")); r = q.add_run()
        if font and end is not None:
            x = copy.deepcopy(end); x.tag = qn("a:rPr"); r._r.insert(0, x)
        r.text = "Note"
    return deck(f)
edit("08aced46", "with the font the empty line had")(note(True)); edit("08aced46", "plain")(note(False))
@edit("a53f80cd")
@deck
def _(p):
    for n, title in ((1, "How to Use This Presentation"), (2, "Add an Agenda Page")):
        for r in runs(next(s for s in p.slides[n].shapes if s.has_text_frame and s.text == title)): r.font.bold = True; r.font.color.rgb = RGBColor(0, 0, 0)
    for s in list(p.slides[3].shapes):
        if s.shape_id in {79, 80, 81, 82, 83, 84, 89, 90, 91, 92}: s._element.getparent().remove(s._element)
@edit("73c99fb9")
@deck
def _(p): p.slides[1].shapes[1].text_frame.text = "Page 1"
@edit("f23acfd2", "the text gets a bullet")
@deck
def _(p):
    x = p.slides[0].shapes[1].text_frame.paragraphs[0]._p.get_or_add_pPr(); b = OxmlElement("a:buChar"); b.set("char", "•"); x.replace(x.find(qn("a:buNone")), b); x.set("marL", "342900"); x.set("indent", "-228600")
def tall(group):
    def f(p):
        pic = [s for s in p.slides[2].shapes if s.shape_type == 13][0]; pic.height = Cm(20)
        for s in leaves(p.slides[5].shapes):
            if s.has_text_frame and s.name.startswith("TextBox "):
                for q in s.text_frame.paragraphs:
                    q.font.size = Pt(40)
                    for r in q.runs: r.font.size = Pt(40)
        if group:
            g = [s for s in p.slides[2].shapes if s.shape_id == 127][0]; g.height = Cm(20); g._element.grpSpPr.xfrm.chExt.cy = Cm(20); g.shapes[0].height = Cm(20)
    return deck(f)
edit("e4ef0baf", "one picture, before the second look")(tall(False)); edit("e4ef0baf", "both pictures, after it")(tall(True))
def blue(c):
    def f(p):
        for s in p.slides: s.background.fill.solid(); s.background.fill.fore_color.rgb = RGBColor.from_string(c)
    return deck(f)
edit("3b27600c", "light blue")(blue("D6EAF8")); edit("3b27600c", "blue")(blue("0000FF"))
def orange(title):
    def f(p):
        s = p.slides[0]; s.background.fill.solid(); s.background.fill.fore_color.rgb = RGBColor(255, 0, 0)
        for x in s.shapes:
            if title or x.name != "PlaceHolder 1":
                for r in runs(x): r.font.size = Pt(12); r.font.color.rgb = RGBColor(255, 165, 0)
    return deck(f)
edit("a434992a", "title too")(orange(True)); edit("a434992a", "content only")(orange(False))
def table(drop):
    def f(p):
        s = p.slides[2]; h = next(x for x in s.shapes if x.name == "PlaceHolder 2"); s.shapes.add_table(5, 2, h.left, h.top, h.width, h.height)
        if drop: h._element.getparent().remove(h._element)
    return deck(f)
edit("39be0d19", "beside the empty box")(table(False)); edit("39be0d19", "in its place")(table(True))
def kiosk(extras):
    def f(p):
        here = Path(p_dir[0])
        for sid in list(p.slides._sldIdLst): p.part.drop_rel(sid.rId); p.slides._sldIdLst.remove(sid)
        for i in range(1, 7):
            s = p.slides.add_slide(p.slide_layouts[0])
            for x in list(s.shapes): x._element.getparent().remove(x._element)
            if extras: s.background.fill.solid(); s.background.fill.fore_color.rgb = RGBColor(0, 0, 0)
            h = p.slide_height; w = round(h * 720 / 540); s.shapes.add_picture(str(here / f"pic{i}.png"), (p.slide_width - w) // 2, 0, w, h)
    return deck(f)
p_dir = [""]
edit("bf4e9888", "black background")(kiosk(True)); edit("bf4e9888", "plain")(kiosk(False))
@edit("9ec204e4", "slides copied")
def _(path):
    p = Presentation(path); n = len(p.slides); ids = p.slides._sldIdLst
    for k in (n - 2, n - 1):
        a = p.slides[k]; b = p.slides.add_slide(a.slide_layout)
        for x in list(b.shapes): x._element.getparent().remove(x._element)
        for x in a.shapes: b.shapes._spTree.append(copy.deepcopy(x._element))
        for r in a.part.rels.values():
            if "image" in r.reltype: assert b.part.rels.get_or_add(r.reltype, r.target_part)
        if a.has_notes_slide: b.notes_slide.notes_text_frame.text = a.notes_slide.notes_text_frame.text
    p.save(path)
def rate(formula):
    def f(path):
        import openpyxl
        w = openpyxl.load_workbook(path); s = w["Sheet1"]; s["C1"] = "Period Rate (%)"; v = {}
        for r in range(2, s.max_row + 1): v[r] = s.cell(r, 1).value / s.cell(r, 2).value; s.cell(r, 3, f"=A{r}/B{r}" if formula else v[r])
        c = s.cell(max(v, key=v.get), 3); x = copy.copy(c.font); x.color = "FF00FF00"; c.font = x; w.save(path)
    return f
edit("21ab7b40", "numbers")(rate(False)); edit("21ab7b40", "formulas")(rate(True))
def apart(breaks):
    def f(path):
        import re
        from docx import Document
        d = Document(path); p = d.paragraphs[0]; text = p.text
        parts = re.split(r"(?<=[.!?]) +(?=[A-Z])", text)
        if breaks: p.runs[0].text = "\n\n".join(parts)
        else:
            at = p._p; p.runs[0].text = parts[0]
            for x in parts[1:]:
                for y in ("", x):
                    q = copy.deepcopy(p._p); at.addnext(q); at = q
                    from docx.text.paragraph import Paragraph
                    Paragraph(q, p._parent).runs[0].text = y
        d.save(path)
    return f
edit("88fe4b2d", "line breaks")(apart(True)); edit("88fe4b2d", "paragraphs")(apart(False))

d = docker(); away = screen.ready(d, print)
c = d("run", "-d", "--entrypoint", "sleep", screen.image(), "infinity").strip()

def saved(folder, ext):
    """LibreOffice opens and saves the file, in the same format."""
    for f in folder.rglob(f"*{ext}"):
        d("cp", str(f), f"{c}:/tmp/in{ext}")
        said = d("exec", "-u", "user", "-e", "HOME=/home/user", c, "bash", "-c", f"mkdir -p /tmp/out; rm -f /tmp/out/*; soffice --headless --convert-to {ext[1:]} --outdir /tmp/out /tmp/in{ext} 2>&1", timeout=180)
        d("cp", f"{c}:/tmp/out/in{ext}", str(f))

def score(t, folder):
    got, said = osworld.compare(cfg, t, folder)
    bad = [x.strip() for x in said.splitlines() if "MISMATCH" in x or "equal: False" in x or " vs Name2" in x]
    return f"{got:g}" + (f"  ({'; '.join(bad)[:230]})" if got < 1 else "")

everything = len(sys.argv) > 1
if everything:                     # with nothing done, is it still wrong once LibreOffice has saved it? And is their own answer right as it came?
    names = [(k, i) for k in osworld.TASKS for i in osworld.TASKS[k].split()][int(sys.argv[1])::4]
    for k, i in names:
        t = T.get(i)
        if not t: print(i, "not there"); continue
        with tempfile.TemporaryDirectory() as q:
            q = Path(q)
            for s in t["config"]:
                for f in s["parameters"].get("files", []) if s["type"] == "download" else []:
                    to = osworld._place(q, f["path"]); to.parent.mkdir(parents=True, exist_ok=True); shutil.copy(osworld.get(cfg, f["url"]), to)
            try:
                a = score(t, q); saved(q, {"calc": ".xlsx", "impress": ".pptx", "writer": ".docx"}[k]); b = score(t, q)
                print(f"{k}-{i} nothing done: {a[:40]} | saved: {b[:40]}", flush=True)
            except Exception as x: print(k, i, "ERROR", str(x)[-200:], flush=True)
else:
    for i, ways in E.items():
        t = T[i]
        for tag, f in ways:
            with tempfile.TemporaryDirectory() as q:
                q = Path(q); first = None
                for s in t["config"]:
                    for g in s["parameters"].get("files", []) if s["type"] == "download" else []:
                        to = osworld._place(q, g["path"]); to.parent.mkdir(parents=True, exist_ok=True); shutil.copy(osworld.get(cfg, g["url"]), to)
                        if to.suffix in (".pptx", ".docx", ".xlsx"): first = to
                p_dir[0] = str(first.parent)
                try:
                    f(str(first)); a = score(t, q); saved(first.parent, first.suffix); b = score(t, q)
                    print(f"{i} {tag}\n    as it is: {a}\n    saved by LibreOffice: {b}", flush=True)
                except Exception as x: print(i, tag, "ERROR", type(x).__name__, str(x)[-300:], flush=True)
d("rm", "-f", c)
