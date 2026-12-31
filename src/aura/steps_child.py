"""Runs a script a model wrote to do many steps, in a process of its own behind the wall.

The script gets Aura's own tools as functions and nothing else: no files, no
internet, no other programs. Each call goes out as a line of text, and Aura does
the step itself, through the same questions and the same record as any other
step. This file is started on its own (``-I``) and uses nothing of Aura.
"""

import ast
import json
import re
import sys

MODULES = {"re": None, "json": ("loads", "dumps"), "math": None, "datetime": ("date", "datetime", "time", "timedelta", "timezone"), "itertools": None, "collections": ("Counter", "OrderedDict", "defaultdict", "deque", "namedtuple"),
           "statistics": ("mean", "median", "mode", "stdev"), "string": ("ascii_letters", "ascii_lowercase", "ascii_uppercase", "digits", "punctuation"), "calendar": ("month_name", "month_abbr", "day_name", "day_abbr", "monthrange")}
BUILTINS = ("abs all any bool chr dict divmod enumerate filter float format frozenset int isinstance iter len list map max min next ord pow range repr reversed round set slice sorted str sum tuple zip "
            "Exception ValueError KeyError IndexError TypeError LookupError StopIteration ZeroDivisionError AssertionError RuntimeError True False None").split()
#: Ways from an ordinary value into Python's own insides. None of them has a use in a script of steps.
INSIDE = re.compile(r"^_|^(gi|cr|ag|tb|f|co|func)_|^mro$|^format_map$")


class StepFailed(Exception):
    """A step that didn't work. A script may catch it and try something else."""


class _Stop(BaseException):
    pass


def check(code: str) -> ast.Module:
    tree = ast.parse(code, "script")
    for n in ast.walk(tree):
        if isinstance(n, ast.Import) and (bad := [a.name for a in n.names if a.name not in MODULES]) or isinstance(n, ast.ImportFrom) and (bad := [n.module] if n.module not in MODULES or n.level else []):
            raise SyntaxError(f"line {n.lineno}: there is no {bad[0]} here. A script can use your tools as functions, and {', '.join(MODULES)}. For work on files, use run_python")
        if isinstance(n, ast.Attribute) and INSIDE.match(n.attr) or isinstance(n, ast.Name) and n.id.startswith("__"):
            raise SyntaxError(f"line {n.lineno}: {getattr(n, 'attr', '') or getattr(n, 'id', '')} can't be used here")
        if isinstance(n, (ast.AsyncFunctionDef, ast.Await, ast.AsyncFor, ast.AsyncWith)):
            raise SyntaxError(f"line {n.lineno}: the steps go one after another, so there is no async here")
    return tree


class _Some:
    """The harmless part of a module."""

    def __init__(self, name: str) -> None:
        whole = __import__(name)
        for k in MODULES[name] or [k for k in getattr(whole, "__all__", dir(whole)) if not k.startswith("_") and type(getattr(whole, k)).__name__ != "module"]:
            setattr(self, k, getattr(whole, k))


def main() -> int:
    out, back = sys.stdout, sys.stdin
    sys.stdin = None
    ask = json.loads(back.readline())
    now: dict = {}                                   # pages as they are now, until a step may have changed them

    def send(d: dict) -> dict:
        out.write(json.dumps(d) + "\n")
        out.flush()
        got = back.readline()
        if not got:
            raise _Stop
        d = json.loads(got)
        if d.get("stop"):
            raise _Stop
        return d

    def line() -> int:
        f = sys._getframe(1)
        while f is not None and f.f_code.co_filename != "script":
            f = f.f_back
        return f.f_lineno if f is not None else 0

    def step(name: str, args: dict) -> str:
        got = send({"call": name, "args": args, "line": line()})
        if name not in ask["reads"]:
            now.clear()
        if not got["ok"]:
            raise StepFailed(got["text"])
        return got["text"]

    def tool(name: str, takes: list) -> object:
        def fn(*a, **kw):
            if len(a) > len(takes):
                raise TypeError(f"{name} takes {', '.join(takes) or 'nothing'}")
            return step(name, {**dict(zip(takes, a)), **kw})
        return fn

    def page(window: str = "") -> str:
        """The page or window as it is now."""
        if window not in now:
            now[window] = step("desktop_look", {"window": window} if window else {}) if window or ask["on"] == "desktop" else step("browser_look", {})
        return now[window]

    def find_all(words: str, after: str = "", window: str = "") -> list:
        """Every ref on the page as it is now whose line has these words, those that are called exactly so first."""
        lines, w = page(window).splitlines(), words.lower()
        if after:
            at = next((n for n, x in enumerate(lines) if after.lower() in x.lower()), None)
            if at is None:
                raise StepFailed(f"{after!r} isn't on the page now")
            lines = lines[at:]
        hits = []
        for x in lines:
            for m in re.finditer(r"\[([ed]\d+)\]([^\[]*)", x):
                if w in m[2].lower():
                    name = re.search(r'"([^"]*)"', m[2])
                    hits.append((0 if name and name[1].lower().strip() == w else 1, len(hits), m[1]))
        return [r for _, _, r in (hits if after else sorted(hits))]

    def find(words: str, after: str = "", window: str = "") -> str:
        """The ref of the control called so. With ``after``, the first one after those words, like the button in Ann's row."""
        got = find_all(words, after, window)
        if not got:
            raise StepFailed(f"there is no control with {words!r}" + (f" after {after!r}" if after else "") + " on the page now")
        return got[0]

    said: list[str] = []

    def say(*a, sep=" ", end="\n", **kw) -> None:
        said.append(sep.join(map(str, a)) + end)
        if sum(map(len, said)) > 40_000:
            raise RuntimeError("the script printed too much")

    some: dict[str, object] = {}

    def bring(name, *a, **kw):
        if name not in MODULES:
            raise ImportError(f"there is no {name} here")
        return some.setdefault(name, _Some(name))
    base = __import__("builtins")
    names = {**{m: bring(m) for m in ("re", "json", "math", "datetime")}, "__builtins__": {**{k: getattr(base, k) for k in BUILTINS}, "print": say, "__import__": bring, "__build_class__": base.__build_class__}, "__name__": "script",
             "StepFailed": StepFailed, "page": page, "find": find, "find_all": find_all, **{n: tool(n, t) for n, t in ask["tools"].items()}}
    end: dict = {"end": True, "ok": True}
    try:
        exec(compile(check(ask["code"]), "script", "exec"), names)
    except _Stop:
        end = {"end": True, "ok": False, "stopped": True}
    except SyntaxError as e:
        end = {"end": True, "ok": False, "error": str(e) if str(e).startswith("line ") else f"line {e.lineno}: {e.msg}", "never": True}
    except BaseException as e:  # noqa: BLE001 - whatever the script does wrong, the model has to hear it
        t = e.__traceback__
        n = 0
        while t is not None:
            n = t.tb_lineno if t.tb_frame.f_code.co_filename == "script" else n
            t = t.tb_next
        what = str(e) if isinstance(e, StepFailed) else f"{type(e).__name__}: {e}"
        end = {"end": True, "ok": False, "error": f"line {n}: {what}"}
    out.write(json.dumps({**end, "said": "".join(said)}) + "\n")
    out.flush()
    return 0


if __name__ == "__main__":
    sys.exit(main())
