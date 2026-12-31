"""Between Aura and its small extension in the person's Chrome.

Chrome starts this program when the extension asks for it, and only for that extension. It waits for Aura on a port of this
computer that is new each time, with a secret that is written where only this person can read it. A web page can't get in:
it doesn't know the secret, and whatever comes from a page says so and is turned away. The extension holds the limits (see
extension/background.js); this only carries messages, one Aura at a time.
"""

from __future__ import annotations

import hmac
import json
import os
import secrets
import shutil
import struct
import subprocess
import sys
import threading
from pathlib import Path
from typing import Any

NAME = "app.aura.chrome"
ID = "elbhaoblanjodnnlpdpakndeokcdflfe"              # follows from the key in the extension's manifest
SOURCE = Path(__file__).with_name("extension")
MOST = 1_000_000                                     # Chrome takes no longer message from a program


def folder(home: Path) -> Path:
    """The extension as the person adds it to Chrome."""
    return home / "Aura extension"


def installed(home: Path) -> bool:
    return (folder(home) / "manifest.json").exists()


def _files(home: Path) -> Path:
    """The extension's own files, and the program's starter."""
    to = folder(home)
    to.mkdir(parents=True, exist_ok=True)
    for f in SOURCE.iterdir():
        if f.is_file():
            shutil.copyfile(f, to / f.name)
    run = home / "chrome"
    run.mkdir(exist_ok=True)
    if os.name == "posix":
        run.chmod(0o700)
        q = lambda x: "'" + str(x).replace("'", "'\\''") + "'"                                       # noqa: E731
        start = run / "start.sh"
        start.write_text(f"#!/bin/sh\nexec {q(sys.executable)} -I -m aura.browser.link {q(home)} \"$@\"\n", encoding="utf-8")
        start.chmod(0o700)
    else:
        start = run / "start.bat"
        start.write_text(f"@echo off\r\nchcp 65001 >nul\r\n\"{sys.executable}\" -I -m aura.browser.link \"{home}\" %*\r\n".replace("%*", "\0").replace("%", "%%").replace("\0", "%*"), encoding="utf-8")
    return start


def install(home: Path, chrome: Path | None = None) -> Path:
    """Put the extension where Chrome can be shown it, and tell Chrome which program it may start. ``chrome`` is the folder of a Chrome with a profile of its own."""
    home = home.resolve()
    start, run = _files(home), home / "chrome"
    says = json.dumps({"name": NAME, "description": "Aura on this computer", "path": str(start), "type": "stdio", "allowed_origins": [f"chrome-extension://{ID}/"]}, indent=1)
    if sys.platform == "win32":
        import winreg
        (run / f"{NAME}.json").write_text(says, encoding="utf-8")
        with winreg.CreateKey(winreg.HKEY_CURRENT_USER, rf"Software\Google\Chrome\NativeMessagingHosts\{NAME}") as k:
            winreg.SetValueEx(k, "", 0, winreg.REG_SZ, str(run / f"{NAME}.json"))
    else:
        base = chrome or (Path.home() / ("Library/Application Support/Google/Chrome" if sys.platform == "darwin" else ".config/google-chrome"))
        (base / "NativeMessagingHosts").mkdir(parents=True, exist_ok=True)
        (base / "NativeMessagingHosts" / f"{NAME}.json").write_text(says, encoding="utf-8")
    return folder(home)


def remove(home: Path) -> None:
    """Nothing of it stays, but for the entry in Chrome's own list of extensions, which only the person can take out."""
    if sys.platform == "win32":
        import winreg
        try:
            winreg.DeleteKey(winreg.HKEY_CURRENT_USER, rf"Software\Google\Chrome\NativeMessagingHosts\{NAME}")
        except OSError:
            pass
    else:
        for base in ("Library/Application Support/Google/Chrome", ".config/google-chrome"):
            (Path.home() / base / "NativeMessagingHosts" / f"{NAME}.json").unlink(missing_ok=True)
    for d in (folder(home), home / "chrome"):
        shutil.rmtree(d, ignore_errors=True)


def refresh(home: Path) -> bool:
    """After an update of Aura: the new version of the extension, where there was an old one. True when something was new."""
    if not installed(home) or all((folder(home) / f.name).exists() and (folder(home) / f.name).read_bytes() == f.read_bytes() for f in SOURCE.iterdir() if f.is_file()):
        return False
    _files(home.resolve())
    return True


def places(home: Path) -> list[str]:
    """Where a Chrome with the extension waits for Aura, the one started last first."""
    out = []
    for f in sorted((home / "chrome").glob("*.json"), key=lambda p: p.stat().st_mtime, reverse=True):
        try:
            d = json.loads(f.read_text(encoding="utf-8"))
            out.append(f"ws://127.0.0.1:{int(d['port'])}/{d['secret']}")
        except (OSError, ValueError, KeyError, TypeError):
            pass                                     # Chrome's own file on Windows, or one that is being written
    return out


# ---- the program Chrome starts ---------------------------------------------------------------------


def _browser() -> int:
    """The browser that started this program."""
    if sys.platform != "win32":
        return os.getppid()
    import ctypes
    from ctypes import wintypes as w

    class Row(ctypes.Structure):
        _fields_ = [("size", w.DWORD), ("usage", w.DWORD), ("pid", w.DWORD), ("heap", ctypes.c_size_t), ("module", w.DWORD), ("threads", w.DWORD), ("parent", w.DWORD),
                    ("base", w.LONG), ("flags", w.DWORD), ("name", ctypes.c_wchar * 260)]
    k = ctypes.WinDLL("kernel32", use_last_error=True)
    k.CreateToolhelp32Snapshot.restype = w.HANDLE
    k.Process32FirstW.argtypes = k.Process32NextW.argtypes = [w.HANDLE, ctypes.POINTER(Row)]
    k.CloseHandle.argtypes = [w.HANDLE]
    snap, row, all_ = k.CreateToolhelp32Snapshot(2, 0), Row(size=ctypes.sizeof(Row)), {}
    more = k.Process32FirstW(snap, ctypes.byref(row))
    while more:
        all_[row.pid] = (row.parent, row.name.lower())
        more = k.Process32NextW(snap, ctypes.byref(row))
    k.CloseHandle(snap)
    pid = os.getpid()
    for _ in range(5):                               # through python's own starter and the command window
        pid = all_.get(pid, (0, ""))[0]
        if all_.get(pid, (0, ""))[1] in ("chrome.exe", "chromium.exe", "msedge.exe"):
            return pid
    return 0


def serve(home: Path, take: Any, give: Any) -> None:
    from websockets.exceptions import ConnectionClosed
    from websockets.sync.server import serve as listen
    secret, lock, client = secrets.token_urlsafe(32), threading.Lock(), [None]
    turn = threading.Lock()

    def out(m: dict[str, Any]) -> None:
        data = json.dumps(m).encode()
        if len(data) > MOST:                         # Chrome would close the program for it
            raise OverflowError
        with lock:
            give.write(struct.pack("=I", len(data)) + data)
            give.flush()

    def door(ws: Any, req: Any) -> Any:
        if req.headers.get("Origin") or not hmac.compare_digest(req.path.encode(), f"/{secret}".encode()):
            return ws.respond(403, "no\n")
        return None

    def talk(ws: Any) -> None:
        if not turn.acquire(blocking=False):
            return ws.close(1013, "another Aura is using this Chrome")
        try:
            client[0] = ws
            for raw in ws:
                m = json.loads(raw)
                if "id" not in m and m.get("method") != "Aura.renew":
                    continue
                if m.get("method") == "SystemInfo.getProcessInfo":
                    ws.send(json.dumps({"id": m["id"], "result": {"processInfo": [{"type": "browser", "id": _browser()}]}}))
                    continue
                try:
                    out(m)
                except OverflowError:
                    ws.send(json.dumps({"id": m["id"], "error": {"message": "that is too long to send to this Chrome"}}))
        except (ConnectionClosed, OSError, ValueError):
            pass
        finally:
            client[0] = None
            try:
                out({"method": "Aura.gone"})
            except OSError:
                pass
            turn.release()

    with listen(talk, "127.0.0.1", 0, process_request=door, max_size=None, compression=None) as srv:
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        run = home / "chrome"
        run.mkdir(parents=True, exist_ok=True)
        f = run / f"{os.getpid()}.json"
        fd = os.open(f, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as h:
            json.dump({"port": srv.socket.getsockname()[1], "secret": secret}, h)
        try:
            while len(head := take.read(4)) == 4:    # until Chrome closes, or the extension is switched off
                data = take.read(struct.unpack("=I", head)[0])
                ws = client[0]
                if ws is not None:
                    try:
                        ws.send(data.decode())
                    except (ConnectionClosed, OSError):
                        pass
        finally:
            f.unlink(missing_ok=True)


def main() -> int:
    if len(sys.argv) < 3 or f"chrome-extension://{ID}/" not in sys.argv[2:]:
        print("Chrome starts this program for the Aura extension. There is nothing to run here.", file=sys.stderr)
        return 1
    take, give = sys.stdin.buffer, sys.stdout.buffer
    if sys.platform == "win32":
        import msvcrt
        for x in (take, give):
            msvcrt.setmode(x.fileno(), os.O_BINARY)
    sys.stdout = sys.stderr                          # nothing else may get in between the messages
    serve(Path(sys.argv[1]), take, give)
    os._exit(0)


def show(path: Path) -> None:
    """The folder in the Finder or the Explorer, to drag it from there."""
    try:
        subprocess.Popen(["open", "-R", str(path)] if sys.platform == "darwin" else ["explorer", f"/select,{path}"] if sys.platform == "win32" else ["xdg-open", str(path.parent)],
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    except OSError:
        pass


if __name__ == "__main__":
    sys.exit(main())
