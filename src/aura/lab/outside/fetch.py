"""Fetches one fixed version of a benchmark's files and unpacks what is needed of it."""

from __future__ import annotations

import hashlib
import io
import shutil
import zipfile
from pathlib import Path

import httpx2


def fetch(url: str, sha256: str, to: Path, keep: tuple[str, ...]) -> Path:
    """The folder with the files whose names start with one of ``keep``. Fetched once; anything but the exact file expected is refused."""
    if (to / "complete").exists():
        return to
    try:
        r = httpx2.get(url, timeout=120, follow_redirects=True)
        r.raise_for_status()
    except httpx2.HTTPError as e:
        raise RuntimeError(f"couldn't fetch {url}: {e}") from None
    if hashlib.sha256(r.content).hexdigest() != sha256:
        raise RuntimeError(f"{url} isn't the file it was when this was written, so it isn't used")
    part = to.with_name(to.name + ".part")
    shutil.rmtree(part, ignore_errors=True)
    with zipfile.ZipFile(io.BytesIO(r.content)) as z:
        for info in z.infolist():
            out = (part / info.filename).resolve()
            if info.is_dir() or not info.filename.startswith(keep) or not out.is_relative_to(part.resolve()):
                continue
            out.parent.mkdir(parents=True, exist_ok=True)
            out.write_bytes(z.read(info))
            if info.external_attr >> 16 & 0o100:            # a program stays one
                out.chmod(0o755)
    (part / "complete").write_text(url + "\n", encoding="utf-8")
    shutil.rmtree(to, ignore_errors=True)
    part.rename(to)
    return to
