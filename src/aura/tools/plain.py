"""The rest of the everyday tools: tasks, questions, web pages as text, skills and sub-agents."""

from __future__ import annotations

import html
import ipaddress
import re
import socket
from html.parser import HTMLParser
from typing import TYPE_CHECKING, Any
from urllib.parse import urljoin, urlsplit

from ..gate import SKILL
from ..store import TASK_STATUS, task_lines
from .base import Tool, ToolError, b, clip, gist, i, s, short_title

if TYPE_CHECKING:
    from ..loop import Run


# ---- the task list ------------------------------------------------------------------------------


def add_tasks(run: "Run", titles: list[str], together: bool = False, after: list[int] | None = None, parent: int = 0, later: bool = False, job: str = "") -> str:
    rows = run.store.tasks(run.root_id)
    there = {t["id"] for t in rows}
    if job and run is run.root:
        run.call_it(job)
    if not parent and not later and after is None:   # what turns out to be needed on the way belongs to the task it is needed for
        now = [t["id"] for t in rows if t["status"] == "doing" and not t["helper"]]
        parent = run.line if run is not run.root else now[-1] if now else 0
    if (odd := [n for n in after or [] if n not in there] + ([parent] if parent and parent not in there else [])):
        raise ToolError(f"there is no task {', '.join(f'#{n}' for n in odd)} yet. Yours: {', '.join(f'#{x}' for x in sorted(there)) or 'none'}")
    before = list(after) if after is not None else run.root.last_added if not parent else []
    ids: list[int] = []
    same = lambda s: " ".join(str(s).lower().split()).rstrip(".")                                    # noqa: E731
    open_, had = {same(t["title"]): t["id"] for t in rows if t["status"] in ("todo", "doing")}, []
    for t in titles:
        if same(t) in open_:
            had.append(open_[same(t)])
        elif str(t).strip():
            ids.append(run.store.add_task(str(t), parent or None, run.root_id, after=before if together or not ids else ids[-1:]))
    if ids and not parent:
        run.root.last_added = ids if together else ids[-1:]
    said = [*(["Added " + ", ".join(f"#{x}" for x in ids)] if ids else []), *([", ".join(f"#{x}" for x in had) + " was there already, so go on with it" if len(had) == 1 else ", ".join(f"#{x}" for x in had) + " were there already, so go on with those"] if had else [])]
    return "\n".join(said) + "\n" + task_lines(run.store.tasks(run.root_id))


def set_task(run: "Run", id: int, status: str = "", note: str = "") -> str:
    mine = {t["id"] for t in run.store.tasks(run.root_id)}
    if id not in mine:
        raise ToolError(f"there is no task #{id} in this run. Yours: {', '.join(f'#{x}' for x in sorted(mine)) or 'none yet'}")
    run.store.set_task(id, status or None, gist(note) or None)
    return task_lines(run.store.tasks(run.root_id))


# ---- the person -----------------------------------------------------------------------------------


def ask_person(run: "Run", question: str, options: list[str] | None = None) -> str:
    answer = run.gate.ask(run.id, question, [str(o) for o in options or []])
    run.trace.add("question", question=question, answer=answer)
    return f"They answered: {answer}" if answer else (
        "Nobody answered. Carry on with the safest reading of the request, or stop and say what you need.")


def hand_over(run: "Run", step: str) -> str:
    """The person does one step themselves: a password, a payment, a signature, a robot check."""
    if run.aura._browser is not None and not (run.depth or run.background):
        run.aura._browser.rest(run)                  # what they do there is between them and the page
    answer = run.gate.ask(run.id, f"This step is yours: {step}\nDo it on the screen, then tell me when it's done.",
                                 ["Done", "I won't do this"])
    run.trace.add("question", question=step, answer=answer)
    if answer.strip().lower().startswith(("done", "ok", "yes")):
        return "They say it's done. Look at the screen again before you go on."
    raise ToolError(f"The person didn't do that step ({answer or 'no answer'}). Don't try another way round it.")


# ---- a web page as text, without a browser -------------------------------------------------------------


class _Text(HTMLParser):
    BLOCK = {"p", "div", "br", "li", "tr", "h1", "h2", "h3", "h4", "h5", "h6", "section", "article", "table", "ul", "ol", "pre"}
    SKIP = {"script", "style", "noscript", "svg", "template", "head"}

    def __init__(self, base: str) -> None:
        super().__init__(convert_charrefs=True)
        self.base, self.out, self.skip, self.title, self._in_title, self._href = base, [], 0, "", False, ""

    def handle_starttag(self, tag: str, attrs: list) -> None:
        if tag == "title":
            self._in_title = True
        if tag in self.SKIP:
            self.skip += 1
        elif tag in self.BLOCK:
            self.out.append("\n" + ("#" * int(tag[1]) + " " if re.fullmatch(r"h[1-6]", tag) else "- " if tag == "li" else ""))
        elif tag == "a":
            self._href = dict(attrs).get("href") or ""
        elif tag in ("td", "th"):
            self.out.append(" | ")

    def handle_endtag(self, tag: str) -> None:
        if tag == "title":
            self._in_title = False
        if tag in self.SKIP:
            self.skip = max(0, self.skip - 1)
        elif tag == "a" and self._href and not self._href.startswith(("#", "javascript:")):
            self.out.append(f" <{urljoin(self.base, self._href)}>")
            self._href = ""

    def handle_data(self, data: str) -> None:
        if self._in_title:
            self.title += data
        elif not self.skip:
            self.out.append(re.sub(r"\s+", " ", data))


def page_text(markup: str, base: str) -> tuple[str, str]:
    p = _Text(base)
    p.feed(markup)
    text = re.sub(r"[ \t]*\n[ \t]*", "\n", "".join(p.out))
    return html.unescape(p.title.strip()), re.sub(r"\n{3,}", "\n\n", text).strip()


def _public(url: str) -> None:
    """Refuse addresses inside the home network: a page must not steer Aura at a router or a local server."""
    u = urlsplit(url)
    if u.scheme not in ("http", "https") or not u.hostname:
        raise ToolError("give a full http or https address")
    try:
        infos = socket.getaddrinfo(u.hostname, u.port or (443 if u.scheme == "https" else 80), type=socket.SOCK_STREAM)
    except OSError:
        return                                   # behind a proxy names may not resolve here; the request will say
    for info in infos:
        ip = ipaddress.ip_address(info[4][0].split("%")[0])
        if not ip.is_global:
            raise ToolError(f"{u.hostname} is an address inside your own network, which this tool doesn't open")


def fetch_page(run: "Run", url: str, part: int = 1) -> str:
    import httpx2
    seen = 0
    with httpx2.Client(timeout=30, follow_redirects=False, headers={"User-Agent": "Mozilla/5.0 (compatible; Aura)"}) as c:
        while True:
            _public(url)
            try:
                r = c.get(url)
            except httpx2.HTTPError as e:
                raise ToolError(f"couldn't open {url}: {type(e).__name__}. Try the browser") from None
            if r.is_redirect and seen < 5:
                url, seen = urljoin(url, r.headers["location"]), seen + 1
                continue
            break
    if r.status_code >= 400:
        raise ToolError(f"{url} answered {r.status_code}. The browser may still open it")
    kind = r.headers.get("content-type", "")
    if "html" in kind:
        title, text = page_text(r.text, url)
        text = f"# {title}\n{text}"
    elif re.search(r"text|json|xml", kind):
        text = r.text
    else:
        raise ToolError(f"that is a {kind or 'file'}, not a page. Use the browser to download it")
    size = 20_000
    parts = max(1, -(-len(text) // size))
    body = text[(part - 1) * size: part * size]
    return run.outside(f"{url} (part {part} of {parts})", body or "(nothing readable; the page may need the browser)")


# ---- skills ------------------------------------------------------------------------------------------------


def use_skill(run: "Run", name: str) -> str:
    sk = run.skills.get(name)
    if sk is None:
        raise ToolError(f"there is no skill {name!r}. There are: {', '.join(run.skills.names()) or 'none'}")
    files = [f for f in sk.files() if f != "SKILL.md"]
    run.used_skills.add(name)
    return f"# Skill: {name}\nFolder: {sk.folder}\n\n{sk.body()}" + (f"\n\nOther files in its folder: {', '.join(files)}" if files else "")


def save_skill(run: "Run", name: str, description: str, body: str) -> str:
    return f"Saved the skill {run.skills.save(name, description, body).name!r}. Later runs can use it."


def _skill_risk(run: "Run", a: dict[str, Any]) -> tuple[str, set[str], str]:
    return f"Save a skill called {a['name']}", {SKILL}, f"{a['description']}\n\n{a['body']}"


# ---- sub-agents -----------------------------------------------------------------------------------------------


def start_agents(run: "Run", jobs: list[dict[str, Any]]) -> str:
    return run.start_children(jobs)


def wait_agents(run: "Run", names: list[str] | None = None, seconds: int = 600) -> str:
    return run.wait_children(names or [], seconds)


TASK_TOOLS = [
    Tool("add_tasks", "Put steps on the task list the person sees. Use it for work with three or more steps. Each step waits for the one before it. "
         "Steps that don't depend on each other go in one call with together=true; what you add next waits for all of them.",
         {"titles": {"type": "array", "items": {"type": "string"}, "description": "Short titles, in order"}, "together": b("These can be done at the same time"),
          "after": {"type": "array", "items": {"type": "integer"}, "description": "Task numbers they wait for, if not the ones added last. [] for none"}, "parent": i("Id of the task they belong under. What you add while a task is being done goes under that one by itself"),
          "later": b("They come after everything else in the list, not before the task you are doing"), "job": s("The first time: a name for the whole job in 3 to 6 plain words, for the person's list")},
         add_tasks, ["titles"], reads=True),
    Tool("set_task", "Mark a task as you start and finish it.",
         {"id": i("Task number"), "status": s("New status", enum=list(TASK_STATUS)), "note": s("A few words on what came of it")}, set_task, ["id"], reads=True),
]
PERSON_TOOLS = [
    Tool("ask_person", "Ask the person one short question, only when a wrong guess would matter and you can't look it up.",
         {"question": s("The question"), "options": {"type": "array", "items": {"type": "string"}, "description": "Likely answers"}}, ask_person, ["question"], reads=True),
    Tool("hand_over", "Ask the person to do one step on the screen themselves: typing a password or code, paying, signing, a robot check.",
         {"step": s("What to do and where")}, hand_over, ["step"], reads=True),
]
WEB_TOOLS = [Tool("fetch_page", "Read a web page as text. Quicker than the browser, for pages that need no sign-in or clicking.",
                  {"url": s("Full address"), "part": i("Which part of a long page, default 1")}, fetch_page, ["url"], reads=True)]
SKILL_TOOLS = [
    Tool("use_skill", "Open a skill: instructions for a kind of job. Do this before you start a job one fits.", {"name": s("Skill name")}, use_skill, ["name"], reads=True),
    Tool("save_skill", "Save know-how for a kind of job as a skill, after it has worked. Write steps and pitfalls, not this run's details.",
         {"name": s("lower-case-with-dashes"), "description": s("What it does and when to use it, one sentence"), "body": s("The instructions, in Markdown")},
         save_skill, ["name", "description", "body"], risk=_skill_risk),
]
AGENT_TOOLS = [
    Tool("start_agents", "Start helpers that work at the same time as you, each with its own folder and browser tab. Use them for "
         "separate pieces of work that don't depend on each other. They know nothing but what you write. They can't use the mouse or the apps on this computer, so keep such steps for yourself.",
         {"jobs": {"type": "array", "description": "One entry per helper", "items": {
             "type": "object", "properties": {"name": s("Short name"), "task": s("Everything it needs to know, and what to bring back"),
                                              "step": i("The task number it does. If that step waits for others, the helper starts when they are done and is given what they found")},
             "required": ["name", "task"]}}}, start_agents, ["jobs"]),
    Tool("wait_agents", "Wait for helpers to finish and read their reports.",
         {"names": {"type": "array", "items": {"type": "string"}, "description": "Which ones, default all"}, "seconds": i("How long to wait, default 600")},
         wait_agents, reads=True),
]
__all__ = ["AGENT_TOOLS", "PERSON_TOOLS", "SKILL_TOOLS", "TASK_TOOLS", "WEB_TOOLS", "clip", "page_text"]
