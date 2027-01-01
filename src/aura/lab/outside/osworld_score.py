"""Runs OSWorld's own comparing code on finished files. Started by osworld.py in a Python of its own; Aura never imports it."""

import importlib
import io
import json
import logging
import re
import sys
import types
import zipfile
from pathlib import Path
from unittest.mock import MagicMock


def bring(code: Path, name: str):
    """One comparing function, without starting the rest of OSWorld, which wants virtual machines."""
    top = code / "desktop_env"
    for mod, at in (("desktop_env", top), ("desktop_env.evaluators", top / "evaluators"), ("desktop_env.evaluators.metrics", top / "evaluators" / "metrics")):
        if mod not in sys.modules:
            m = types.ModuleType(mod)
            m.__path__ = [str(at)]
            sys.modules[mod] = m
    for mod in ("easyocr", "acoustid", "librosa", "fastdtw", "borb", "borb.pdf"):                 # only for tasks that aren't used here
        sys.modules.setdefault(mod, MagicMock())
    for f in sorted((top / "evaluators" / "metrics").glob("*.py")):
        if f.stem != "__init__" and re.search(rf"^def {re.escape(name)}\(", f.read_text(encoding="utf-8"), re.M):
            return getattr(importlib.import_module(f"desktop_env.evaluators.metrics.{f.stem}"), name)
    raise SystemExit(f"OSWorld has no {name}")


def work_out(path: Path) -> None:
    """Give formulas that a script wrote their results, as LibreOffice does when it saves. OSWorld reads the results."""
    raw = path.read_bytes()
    bare = re.compile(rb'(<c r="([A-Z]+[0-9]+)"[^>]*?)( t="[a-z]+")?(>\s*<f[^>]*>[^<]*</f>)\s*(?:<v\s*/>|<v>\s*</v>)?\s*</c>')
    z = zipfile.ZipFile(io.BytesIO(raw))
    if not any(n.startswith("xl/worksheets/") and bare.search(z.read(n)) for n in z.namelist() if n.endswith(".xml")):
        return
    import formulas
    done = formulas.ExcelModel().loads(str(path)).finish().calculate()
    known = {}
    for k, v in done.items():
        if (m := re.fullmatch(r"'\[[^\]]*\](.+)'!([A-Z]+[0-9]+)", str(k))):
            try:
                known[m[1].upper(), m[2]] = v.value[0, 0]
            except Exception:
                pass

    names = {}                                        # which part of the file each sheet is in
    rels = dict(re.findall(r'Id="([^"]+)"[^>]*?Target="/?(?:xl/)?([^"]+)"', z.read("xl/_rels/workbook.xml.rels").decode())) or {}
    rels.update({b: a for a, b in re.findall(r'Target="/?(?:xl/)?([^"]+)"[^>]*?Id="([^"]+)"', z.read("xl/_rels/workbook.xml.rels").decode())})
    for tag in re.findall(r"<sheet [^>]+>", z.read("xl/workbook.xml").decode()):
        n, r = re.search(r'name="([^"]+)"', tag), re.search(r'r:id="([^"]+)"', tag)
        if n and r:
            names[f"xl/{rels.get(r[1], '')}"] = n[1].replace("&amp;", "&").replace("&apos;", "'").replace("&quot;", '"').upper()
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as new:
        for info in z.infolist():
            data = z.read(info)
            if info.filename in names:
                def fill(m, sheet=names[info.filename]):
                    v = known.get((sheet, m[2].decode()))
                    if v is None or str(v) == "empty":
                        return m[0]
                    if isinstance(v, bool) or type(v).__name__ == "bool_":
                        return m[1] + b' t="b"' + m[4] + f"<v>{int(v)}</v></c>".encode()
                    try:
                        return m[1] + m[4] + f"<v>{float(v)!r}</v></c>".encode()
                    except (TypeError, ValueError):
                        text = str(v).replace("&", "&amp;").replace("<", "&lt;")
                        return m[1] + (b' t="e"' if text.startswith("#") else b' t="str"') + m[4] + f"<v>{text}</v></c>".encode()
                data = bare.sub(fill, data)
            new.writestr(info, data)
    path.write_bytes(out.getvalue())



def listed(x):
    return x if isinstance(x, list) else [x]


def main() -> None:
    q = json.loads(Path(sys.argv[1]).read_text(encoding="utf-8"))
    e, folder, said = q["evaluator"], Path(q["folder"]), io.StringIO()
    logging.basicConfig(stream=said, level=logging.INFO, format="%(message)s")
    work = Path(sys.argv[1]).parent / "files"
    work.mkdir()

    def text(r):
        """What the desktop itself said, or a file with that, for what OSWorld keeps in one."""
        if r["type"] != "cache_file":
            return r["_text"]
        f = work / Path(r["path"]).name
        f.write_text(r["_text"], encoding="utf-8")
        return str(f)

    def result(r):
        if "_text" in r:
            return text(r)
        out = []
        for n, p in enumerate(listed(r["path"])):       # all of them go there: what a sheet looks like printed is looked for beside it
            f, wanted = folder / p.removeprefix("/home/user/"), n in r.get("gives", [0])
            if not f.is_file():
                out += [None] if wanted else []
                continue
            to = work / listed(r["dest"])[n]
            to.write_bytes(f.read_bytes())
            if to.suffix.lower() == ".xlsx":
                try:
                    work_out(to)
                except Exception as x:
                    logging.info("formulas not worked out: %s", x)
            out += [str(to)] if wanted else []
        return out[0] if len(out) == 1 else out

    def expected(x):
        if x["type"] == "rule":
            return x["rules"]
        if "_text" in x:
            return text(x)
        if x["type"] == "vm_file":
            return result(x)
        got = []
        for n, p in enumerate(listed(x["path"])):
            f = Path(q["want"][p])
            if x.get("multi"):
                f = work / x["dest"][n]
                f.write_bytes(Path(q["want"][p]).read_bytes())
            got += [str(f)] if n in x.get("gives", [0]) else []
        return got[0] if len(got) == 1 else got

    names = listed(e["func"])
    many = isinstance(e["func"], list)
    col = lambda k, empty: (e.get(k) or [empty] * len(names)) if many else [e.get(k) or empty]
    scores = []
    for name, r, x, more in zip(names, col("result", {}), col("expected", None), col("options", {})):
        f = bring(Path(q["code"]), name)
        have = result(r)
        try:
            s = float(f(have, expected(x), **(more or {})) if x else f(have, **(more or {})))
        except FileNotFoundError:
            s = 0.0
        except Exception as x2:                       # a file so odd that their code trips over it isn't right either
            logging.info("%s: %s", type(x2).__name__, x2)
            s = 0.0
        scores.append(s)
    score = (0.0 if 0.0 in scores else sum(scores) / len(scores)) if e.get("conj", "and") == "and" else max(scores)
    print(json.dumps({"score": score, "said": said.getvalue()[-300:]}))


if __name__ == "__main__":
    main()
