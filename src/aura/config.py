"""Settings: ``~/.aura/config.toml``, ``~/.aura/.env`` for keys, and environment variables.

    AURA_HOME        where Aura keeps its settings, records and lessons (default ~/.aura)
    AURA_WORKSPACE   the folder Aura may freely work in (default ~/Aura)
    AURA_MODEL       use this model for everything in this run, by its name in config.toml
"""

from __future__ import annotations

import os
import re
import tomllib
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from . import keys
from .models import ChatModel, ClaudeModel, Model, ModelError, ResponsesModel

#: Jobs a model can be picked for. Anything not set falls back to "main".
ROLES = {
    "main": "does the work",
    "planner": "plans a job before it starts, and steps in when the work gets stuck",
    "helper": "sub-agents",
    "checker": "looks at finished work with fresh eyes",
    "learner": "turns a run into lessons",
    "reviewer": "looks at single steps in Autopilot; a small, quick one is best",
}

#: Starting points for `aura setup`. Local servers need no key.
PRESETS: dict[str, dict[str, Any]] = {
    "claude": {"kind": "claude", "model": "claude-opus-5-6", "key_env": "ANTHROPIC_API_KEY", "context": 1_000_000,
               "price_in": 4.0, "price_cached": 0.2, "price_out": 20.0},
    "openai": {"kind": "openai", "model": "gpt-6.3-astra", "key_env": "OPENAI_API_KEY", "context": 1_050_000,
               "price_in": 8.0, "price_out": 40.0},
    "ollama": {"kind": "chat", "model": "qwen3.8:27b", "base_url": "http://127.0.0.1:11434/v1", "context": 32_000},
    "lmstudio": {"kind": "chat", "model": "local-model", "base_url": "http://127.0.0.1:1234/v1", "context": 32_000},
    "vllm": {"kind": "chat", "model": "local-model", "base_url": "http://127.0.0.1:8000/v1", "context": 32_000},
    "openrouter": {"kind": "chat", "model": "pick-a-model", "base_url": "https://openrouter.ai/api/v1",
                   "key_env": "OPENROUTER_API_KEY", "context": 200_000, "vision": True},
    "gemini": {"kind": "chat", "model": "pick-a-model", "key_env": "GEMINI_API_KEY", "context": 1_000_000, "vision": True,
               "base_url": "https://generativelanguage.googleapis.com/v1beta/openai"},
}


def home() -> Path:
    return Path(os.environ.get("AURA_HOME") or Path.home() / ".aura").expanduser()


def load_env(path: Path) -> None:
    """Read KEY=value lines. A variable that is already set wins."""
    if not path.exists():
        return
    for line in path.read_text(encoding="utf-8").splitlines():
        m = re.match(r"\s*(?:export\s+)?([A-Za-z_][A-Za-z0-9_]*)\s*=\s*(.*?)\s*$", line)
        if m and not line.lstrip().startswith("#"):
            os.environ.setdefault(m.group(1), m.group(2).strip("'\""))


@dataclass
class Config:
    home: Path
    workspace: Path
    folders: list[Path] = field(default_factory=list)      # other folders Aura may read and write
    models: dict[str, dict[str, Any]] = field(default_factory=dict)
    roles: dict[str, str] = field(default_factory=dict)
    max_steps: int = 150
    permission: str = "ask"                          # how much to ask the person: ask, auto or always; see gate.MODES
    own_chrome: bool = False                         # work in the Chrome the person already uses, in tabs of Aura's own
    max_cost: float = 5.0                                  # US dollars for one run, 0 = no limit
    check: bool = True                                     # a fresh model checks finished work
    learn: bool = True
    remember: bool = True                                  # keep a word index of finished jobs and opened documents, on this computer only
    unproven: bool = True                                  # show lessons the lab hasn't tested yet, marked as such
    speech: str = "small"                                  # the speech model for sound and video: small, or large (three times the size, better)
    sandbox: str = "auto"                                  # auto, docker, none
    docker_image: str = "python:3.14-slim"
    browser: dict[str, Any] = field(default_factory=dict)  # attach, path, headless
    mcp: dict[str, dict[str, Any]] = field(default_factory=dict)
    skill_folders: list[Path] = field(default_factory=list)
    off: frozenset[str] = frozenset()                      # changes to Aura's own ways that are switched off; see prompts.CHANGES
    on: frozenset[str] = frozenset()                       # and those that are switched on before they are proven

    @classmethod
    def load(cls, home_dir: Path | None = None) -> "Config":
        h = Path(home_dir) if home_dir else home()
        load_env(h / ".env")
        d: dict[str, Any] = {}
        if (h / "config.toml").exists():
            try:
                d = tomllib.loads((h / "config.toml").read_text(encoding="utf-8"))
            except tomllib.TOMLDecodeError as e:
                raise SystemExit(f"{h / 'config.toml'} has a mistake: {e}") from None
        ws = os.environ.get("AURA_WORKSPACE") or d.get("workspace") or str(Path.home() / "Aura")
        limits = d.get("limits", {})
        c = cls(home=h, workspace=Path(ws).expanduser().resolve(),
                folders=[Path(p).expanduser().resolve() for p in d.get("folders", [])],
                models=d.get("models", {}), roles=d.get("roles", {}),
                max_steps=int(limits.get("steps", 150)), max_cost=float(limits.get("dollars", 5.0)),
                check=bool(d.get("check", True)), learn=bool(d.get("learn", True)), own_chrome=bool(d.get("own_chrome", False)), permission=d.get("permission") if d.get("permission") in ("ask", "auto", "always") else "ask", remember=bool(d.get("remember", True)), speech=str(d.get("speech", "small")), unproven=bool(d.get("unproven_lessons", True)),
                sandbox=d.get("sandbox", {}).get("kind", "auto"),
                docker_image=d.get("sandbox", {}).get("image", "python:3.14-slim"),
                browser=d.get("browser", {}), mcp=d.get("mcp", {}),
                skill_folders=[Path(p).expanduser() for p in d.get("skill_folders", [])], off=frozenset(d.get("off", [])), on=frozenset(d.get("on", [])))
        return c

    def ensure(self) -> None:
        for p in (self.home, self.home / "runs", self.home / "skills", self.workspace):
            p.mkdir(parents=True, exist_ok=True)

    def model_name(self, role: str = "main") -> str:
        name = os.environ.get("AURA_MODEL") or self.roles.get(role) or self.roles.get("main")
        if not name and self.models:
            name = next(iter(self.models))
        if not name:
            raise ModelError("no model is set up yet. Run: aura setup", "auth")
        if name not in self.models:
            raise ModelError(f"there is no model named {name!r} in {self.home / 'config.toml'}", "not_found")
        return name

    def model(self, role: str = "main") -> Model:
        name = self.model_name(role)
        return build_model(name, self.models[name])


def build_model(name: str, d: dict[str, Any]) -> Model:
    kind = d.get("kind", "chat")
    key_env = d.get("key_env", "")
    key = (keys.find(key_env, home()) or None) if key_env else None
    kw: dict[str, Any] = {"name": name, "api_key": key, "price": (float(d.get("price_in", 0)), float(d.get("price_out", 0)))}
    for k in ("context", "max_output", "effort", "vision", "timeout", "price_cached"):
        if k in d:
            kw[k] = d[k]
    about = {k: d[k] for k in ("quantization", "loaded_context", "runner", "thinks") if d.get(k)}
    if kind == "claude" and d.get("azure") and not key:
        raise ModelError(f"{name} needs a key. Give it one with: aura key {name}", "auth")
    if kind == "claude":
        # With no key set, Anthropic's SDK looks for its own sign-in (`ant auth login`).
        return ClaudeModel(d["model"], base_url=d.get("base_url"), azure=bool(d.get("azure")), **kw)
    if key_env and not key:
        raise ModelError(f"{name} needs a key. Give it one with: aura key {name}", "auth")
    if kind == "openai":
        if d.get("base_url"):
            kw["base_url"] = d["base_url"]
        return ResponsesModel(d["model"], **kw)
    if kind == "chat":
        m = ChatModel(d["model"], base_url=d["base_url"], tools=d.get("tools", "native"), extra=d.get("extra"), **kw)
        m.about = about
        return m
    raise ModelError(f"model {name!r} has an unknown kind {kind!r} (use claude, openai or chat)", "bad_request")


def _toml(v: Any) -> str:
    if isinstance(v, bool):
        return "true" if v else "false"
    if isinstance(v, (int, float)):
        return str(v)
    if isinstance(v, list):
        return "[" + ", ".join(_toml(x) for x in v) + "]"
    return '"' + str(v).replace("\\", "\\\\").replace('"', '\\"') + '"'


def write_config(home_dir: Path, workspace: Path, models: dict[str, dict[str, Any]], roles: dict[str, str]) -> Path:
    lines = ["# Aura's settings. Keys never go here. To give a model its key: aura key NAME", "",
             "# The folder Aura may freely work in, and other folders you let it use.",
             f"workspace = {_toml(str(workspace))}", "folders = []", "",
             "check = true    # a fresh model checks finished work", "learn = true    # learn from each run",
             "remember = true # find earlier jobs and opened documents again by their words",
             "unproven_lessons = true   # show lessons the lab has not tested yet, marked as not proven", "",
             "[limits]        # for one run", "steps = 150", "dollars = 5.0", "",
             "[sandbox]", "kind = \"auto\"   # auto, docker or none", "",
             "[browser]", "# attach = \"http://127.0.0.1:9222\"   # use a Chrome you started yourself", "",
             "[roles]         # which model does what; unset ones use main"]
    lines += [f"{r} = {_toml(m)}" for r, m in roles.items()]
    for name, d in models.items():
        lines += ["", f"[models.{_toml(name)}]"] + [f"{k} = {_toml(v)}" for k, v in d.items() if not isinstance(v, dict)]
    path = home_dir / "config.toml"
    home_dir.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return path


def add_model(home_dir: Path, name: str, d: dict[str, Any]) -> Path:
    """Add a model to the settings, or change one Aura added before. The rest of the file stays as it is."""
    path = home_dir / "config.toml"
    if not path.exists():
        return write_config(home_dir, Path.home() / "Aura", {name: d}, {"main": name})
    text = path.read_text(encoding="utf-8")
    block = f"[models.{_toml(name)}]\n" + "".join(f"{k} = {_toml(v)}\n" for k, v in d.items())
    head = re.search(rf"^\[models\.(?:{re.escape(_toml(name))}|{re.escape(name)})\]\s*$", text, re.M)
    if head:
        end = re.search(r"^\[", text[head.end():], re.M)
        text = text[:head.start()] + block + ("\n" + text[head.end() + end.start():] if end else "")
    else:
        text = text.rstrip("\n") + "\n\n" + block
    tomllib.loads(text)                              # never leave a file that can't be read
    path.write_text(text, encoding="utf-8")
    return path


def find_model(models: dict[str, Any], given: str) -> str:
    """A model's name in the settings, from the whole name or a part that only one has."""
    if given in models:
        return given
    like = [n for n in models if given.lower() in n.lower() or given.lower() in str(models[n].get("model", "")).lower()]
    if len(like) == 1:
        return like[0]
    raise ModelError((f"{len(like)} models in your settings have {given} in their name: {', '.join(like)}" if like else
                      f"there is no model with {given} in its name in your settings. There is: {', '.join(models) or 'none yet, so run aura setup'}. For a new one, add --at and its server's address"), "not_found")


def set_main(home_dir: Path, name: str) -> Path:
    """Make a model the one that does the work from now on. The rest of the file stays as it is."""
    return set_role(home_dir, "main", name)


def set_role(home_dir: Path, role: str, name: str) -> Path:
    """Give a role a model, or with no name let it go by main again."""
    path = home_dir / "config.toml"
    text = path.read_text(encoding="utf-8")
    head = re.search(r"^\[roles\].*$", text, re.M)
    line = f"{role} = {_toml(name)}"
    if head is None and not name:
        return path
    if head is None:
        first = re.search(r"^\[", text, re.M)
        at = first.start() if first else len(text)
        text = text[:at] + f"[roles]\n{line}\n\n" + text[at:]
    else:
        end = re.search(r"^\[", text[head.end():], re.M)
        stop = head.end() + end.start() if end else len(text)
        part = text[head.end():stop]
        old = re.search(rf"^{role}\s*=.*\n?", part, re.M)
        if old:
            part = part[:old.start()] + (line + "\n" if name else "") + part[old.end():]
        elif name:
            part = f"\n{line}" + part
        text = text[:head.end()] + part + text[stop:]
    tomllib.loads(text)                              # never leave a file that can't be read
    path.write_text(text, encoding="utf-8")
    return path


def set_top(home_dir: Path, key: str, value: Any) -> Path:
    """Change one of the settings that stand above the first heading."""
    path = home_dir / "config.toml"
    text = path.read_text(encoding="utf-8")
    first = re.search(r"^\[", text, re.M)
    at = first.start() if first else len(text)
    head, rest = text[:at], text[at:]
    line = f"{key} = {_toml(value)}"
    new = re.sub(rf"^{key}\s*=.*$", lambda _: line, head, count=1, flags=re.M)
    text = (new if re.search(rf"^{key}\s*=", head, re.M) else head.rstrip("\n") + f"\n{line}\n\n") + rest
    if (d := tomllib.loads(text)).get(key) != value:      # a list over several lines, for example
        raise ValueError(f"I couldn't change {key} in {path}: please change it there by hand (it is now {d.get(key)!r})")
    path.write_text(text, encoding="utf-8")
    return path


def remove_model(home_dir: Path, name: str) -> Path:
    """Take a model out of the settings, and out of every role it had."""
    path = home_dir / "config.toml"
    for role, n in tomllib.loads(path.read_text(encoding="utf-8")).get("roles", {}).items():
        if n == name:
            set_role(home_dir, role, "")
    text = path.read_text(encoding="utf-8")
    head = re.search(rf"^\[models\.(?:{re.escape(_toml(name))}|{re.escape(name)})\]\s*$", text, re.M)
    if head:
        end = re.search(r"^\[", text[head.end():], re.M)
        text = text[:head.start()] + (text[head.end() + end.start():] if end else "")
        tomllib.loads(text)
        path.write_text(text, encoding="utf-8")
    return path


def save_key(home_dir: Path, var: str, value: str) -> None:
    """Add or replace one key in the .env file, readable only by its owner."""
    path = home_dir / ".env"
    old = path.read_text(encoding="utf-8").splitlines() if path.exists() else []
    keep = [x for x in old if not re.match(rf"\s*(export\s+)?{re.escape(var)}\s*=", x)]
    home_dir.mkdir(parents=True, exist_ok=True)
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        f.write("\n".join(keep + [f"{var}={value}"]) + "\n")
    os.environ[var] = value
