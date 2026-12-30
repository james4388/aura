"""Skills in the open SKILL.md format: a folder with a SKILL.md that starts with a name and a description.

Only names and descriptions go in front of the model; it opens the rest when a job fits.
Folders searched: ~/.aura/skills, <workspace>/skills, and any `skill_folders` in the settings
(for example ~/.claude/skills). The first one with a name wins.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

_NAME = re.compile(r"[a-z0-9]+(-[a-z0-9]+)*")


@dataclass
class Skill:
    name: str
    description: str
    folder: Path

    def body(self) -> str:
        return split(self.folder.joinpath("SKILL.md").read_text(encoding="utf-8"))[1]

    def files(self) -> list[str]:
        return sorted(p.relative_to(self.folder).as_posix() for p in self.folder.rglob("*") if p.is_file())[:50]


def split(text: str) -> tuple[dict[str, str], str]:
    """The settings at the top of a SKILL.md (plain `key: value`, folded values joined) and the rest."""
    m = re.match(r"\ufeff?---\s*\n(.*?)\n---\s*(?:\n|$)(.*)", text, re.S)
    if not m:
        return {}, text
    meta: dict[str, str] = {}
    key = ""
    for line in m.group(1).splitlines():
        kv = re.match(r"([A-Za-z_][\w\-]*):\s*(.*)$", line)
        if kv:
            key, val = kv.group(1), kv.group(2).strip()
            meta[key] = "" if val in (">", "|", ">-", "|-") else val.strip("'\"")
        elif key and line.strip():
            meta[key] = (meta[key] + " " + line.strip()).strip()
    return meta, m.group(2).strip()


class Skills:
    def __init__(self, folders: list[Path]) -> None:
        self.folders = folders
        self._all: dict[str, Skill] = {}
        self.problems: list[str] = []
        self.reload()

    def reload(self) -> None:
        self._all, self.problems = {}, []
        for root in self.folders:
            if not root.is_dir():
                continue
            for f in sorted(root.glob("*/SKILL.md")):
                try:
                    meta, _ = split(f.read_text(encoding="utf-8"))
                except (OSError, UnicodeDecodeError) as e:
                    self.problems.append(f"{f}: {e}")
                    continue
                name = meta.get("name") or f.parent.name
                if not meta.get("description"):
                    self.problems.append(f"{f}: no description, so Aura can't tell when to use it")
                    continue
                self._all.setdefault(name, Skill(name, meta["description"][:1024], f.parent))

    def get(self, name: str) -> Skill | None:
        return self._all.get(name)

    def names(self) -> list[str]:
        return sorted(self._all)

    def catalog(self, leave_out: Callable[[str], bool] = lambda name: False) -> str:
        return "\n".join(f"- {n}: {self._all[n].description}" for n in self.names() if not leave_out(n))

    def save(self, name: str, description: str, body: str) -> Skill:
        name = re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")[:64]
        if not _NAME.fullmatch(name):
            raise ValueError("a skill needs a name in letters and digits")
        folder = self.folders[0] / name
        folder.mkdir(parents=True, exist_ok=True)
        one_line = " ".join(description.split())
        folder.joinpath("SKILL.md").write_text(f"---\nname: {name}\ndescription: {one_line}\n---\n\n{body.strip()}\n", encoding="utf-8")
        self.reload()
        return self._all[name]
