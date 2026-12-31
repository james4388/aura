"""The bubble over a real desktop, on a Mac or a Windows PC. It uses the mouse and the keyboard, so only when asked: AURA_TRY_DESKTOP=1."""

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

if os.environ.get("AURA_TRY_DESKTOP") != "1" or sys.platform not in ("win32", "darwin"):
    pytest.skip("only when asked, on Windows or a Mac", allow_module_level=True)


def test_the_bubble(tmp_path):
    out = Path(os.environ.get("AURA_TRY_PICTURES") or tmp_path).resolve()
    r = subprocess.run([sys.executable, str(Path(__file__).with_name("bubble_try.py")), str(out)], capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=300)
    print((r.stdout + r.stderr[-6000:]).encode("ascii", "backslashreplace").decode())       # a Windows runner's own console can't show every letter
    if r.returncode == 3:
        pytest.skip(r.stdout)
    found = json.loads((out / "found.json").read_text())
    assert not {k: v for k, v in found.items() if not v["ok"]} and r.returncode == 0
