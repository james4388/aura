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


@pytest.mark.skipif(not os.environ.get("CI"), reason="it makes an icon for the person who runs it")
def test_aura_starts_by_its_icon():
    """What `aura install` makes is opened as a person would open it. With no settings yet, the full window comes to connect a model."""
    import time

    from aura import install
    from aura.bubble.shell import Only
    from aura.config import home
    f = install.install()
    log, only = home() / "aura.log", Only(home())
    try:
        subprocess.run(["/usr/bin/open", str(f)], check=True, timeout=60) if sys.platform == "darwin" else os.startfile(f)
        end = time.monotonic() + 60
        first = True
        while time.monotonic() < end:
            if only.lock.exists() and not (first := only.first()):
                break
            if only._f and not only._f.closed:
                only._f.close()
            time.sleep(1)
        assert not first, log.read_text() if log.exists() else "no log"
        time.sleep(8)
        if os.environ.get("AURA_TRY_PRINT"):
            import base64
            import io

            from PIL import Image, ImageGrab
            if sys.platform == "darwin":
                subprocess.run(["screencapture", "-x", "/tmp/icon-start.png"], check=True, timeout=30)
                im = Image.open("/tmp/icon-start.png")
            else:
                im = ImageGrab.grab(all_screens=True)
            im = im.convert("RGB")
            im.thumbnail((1400, 1400))
            im.save(buf := io.BytesIO(), "JPEG", quality=70)
            print("PICTURE started-by-icon", base64.b64encode(buf.getvalue()).decode())
        text = log.read_text(encoding="utf-8")
        assert "right edge of your screen" in text and "Traceback" not in text, text[-3000:]
        if sys.platform == "darwin":                 # which program macOS thinks is asking, when Aura asks for something
            seen = subprocess.run(["lsappinfo", "list"], capture_output=True, text=True, timeout=30).stdout
            assert '"Aura"' in seen and install.ID in seen, seen[-3000:]
            r = subprocess.run("log show --last 1m --info --debug --predicate 'process == \"tccd\"' --style compact 2>/dev/null | grep -iE 'attribution|identifier=' | grep -i aura | tail -8", shell=True, capture_output=True, text=True, timeout=100)
            print("TCC", r.stdout[-6000:])
    finally:
        if sys.platform == "darwin":
            subprocess.run(["pkill", "-f", "m aura bubble"], check=False)
        else:
            subprocess.run(["powershell", "-Command", "Get-CimInstance Win32_Process -Filter \"name='pythonw.exe'\" | ForEach-Object { Stop-Process -Id $_.ProcessId -Force }"], check=False)
        assert install.remove()
