"""The icon: what `aura install` makes, without starting anything."""

import plistlib
import subprocess
import sys

import pytest

from aura import install
from aura.bubble.shell import Only


def test_the_mac_program_starts_this_aura(tmp_path, monkeypatch):
    monkeypatch.setattr(install.subprocess, "run", lambda *a, **k: None)
    monkeypatch.setattr(install, "_python", lambda to: bool(to.write_text("x")))
    app = install.mac(tmp_path)
    info = plistlib.loads((app / "Contents" / "Info.plist").read_bytes())
    run = app / "Contents" / "MacOS" / info["CFBundleExecutable"]
    assert sys.executable in run.read_text() and "-m aura bubble" in run.read_text() and (app / "Contents" / "Resources" / "aura.icns").read_bytes()[:4] == b"icns"
    assert install.mac(tmp_path) == app and [p.name for p in tmp_path.iterdir()] == ["Aura.app"]      # again: swapped, nothing left over
    if sys.platform != "win32":
        assert subprocess.Popen(["/bin/bash", "-n", str(run)]).wait() == 0 and run.stat().st_mode & 0o111


def test_someone_elses_aura_is_left_alone(tmp_path, monkeypatch):
    monkeypatch.setattr(install.subprocess, "run", lambda *a, **k: None)
    monkeypatch.setattr(install, "_python", lambda to: False)
    (tmp_path / "Aura.app" / "Contents").mkdir(parents=True)
    (tmp_path / "Aura.app" / "Contents" / "Info.plist").write_bytes(plistlib.dumps({"CFBundleIdentifier": "com.other.aura"}))
    with pytest.raises(ValueError, match="another program"):
        install.mac(tmp_path)


@pytest.mark.skipif(sys.platform != "win32", reason="a Windows shortcut")
def test_the_shortcut_starts_it_without_a_console(tmp_path, monkeypatch):
    monkeypatch.setenv("AURA_HOME", str(tmp_path / "h"))
    link = install.windows(tmp_path / "it's here")
    raw = link.read_bytes()
    assert "pythonw.exe".encode("utf-16-le") in raw or b"pythonw.exe" in raw
    assert (tmp_path / "h" / "aura.ico").read_bytes()[:4] == b"\0\0\1\0"


def test_a_second_start_calls_the_first(tmp_path):
    one, two = Only(tmp_path), Only(tmp_path)
    assert one.first() and not one.called()
    assert not two.first() and one.called() and not one.called()
    one._f.close()
    assert Only(tmp_path).first()
