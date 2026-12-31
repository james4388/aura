"""Where a model's key lives: the Mac's Keychain, Windows' Credential Manager, or a file only you can read elsewhere.

A key is never put on a command line, where other programs could see it, and
never in the settings. It is read when a model is first used and not kept in
Aura's environment, so no program Aura starts can find it there.
"""

from __future__ import annotations

import getpass
import os
import re
import subprocess
import sys
from pathlib import Path

SERVICE = "aura-agent"
_SECURITY = "/usr/bin/security"


def _keychain() -> bool:
    return sys.platform == "darwin" and Path(_SECURITY).exists()


def _windows() -> bool:
    return sys.platform == "win32"


class _Vault:
    """Windows' own store for passwords, which it locks with the person's sign-in."""

    def __init__(self) -> None:
        import ctypes
        from ctypes import wintypes as w

        class Credential(ctypes.Structure):
            _fields_ = [("Flags", w.DWORD), ("Type", w.DWORD), ("TargetName", w.LPWSTR), ("Comment", w.LPWSTR), ("LastWritten", w.FILETIME), ("Size", w.DWORD), ("Blob", ctypes.POINTER(ctypes.c_char)),
                        ("Persist", w.DWORD), ("AttributeCount", w.DWORD), ("Attributes", ctypes.c_void_p), ("TargetAlias", w.LPWSTR), ("UserName", w.LPWSTR)]
        self.c, self.Credential, self.dll = ctypes, Credential, ctypes.WinDLL("advapi32", use_last_error=True)
        self.dll.CredReadW.argtypes = [w.LPCWSTR, w.DWORD, w.DWORD, ctypes.POINTER(ctypes.POINTER(Credential))]
        self.dll.CredWriteW.argtypes = [ctypes.POINTER(Credential), w.DWORD]
        self.dll.CredDeleteW.argtypes = [w.LPCWSTR, w.DWORD, w.DWORD]
        self.dll.CredFree.argtypes = [ctypes.c_void_p]

    def read(self, var: str) -> str:
        p = self.c.POINTER(self.Credential)()
        if not self.dll.CredReadW(f"{SERVICE}:{var}", 1, 0, self.c.byref(p)):
            return ""
        try:
            return self.c.string_at(p.contents.Blob, p.contents.Size).decode("utf-16-le")
        finally:
            self.dll.CredFree(p)

    def write(self, var: str, value: str) -> bool:
        raw = value.encode("utf-16-le")
        box = self.c.create_string_buffer(raw, len(raw))
        cred = self.Credential(Type=1, TargetName=f"{SERVICE}:{var}", Comment="A key Aura uses for a model", Size=len(raw), Blob=self.c.cast(box, self.c.POINTER(self.c.c_char)), Persist=2, UserName="Aura")
        return bool(self.dll.CredWriteW(self.c.byref(cred), 0))

    def delete(self, var: str) -> bool:
        return bool(self.dll.CredDeleteW(f"{SERVICE}:{var}", 1, 0))


def place() -> str:
    """Where keys go on this computer, in words."""
    return "your Mac's Keychain" if _keychain() else "Windows' Credential Manager" if _windows() else "a file only you can read"


def find(var: str, home: Path) -> str:
    """From the environment, then the Keychain or Credential Manager. (The .env file was read into the environment before.)"""
    if (got := os.environ.get(var)):
        return got
    if _keychain():
        r = subprocess.run([_SECURITY, "find-generic-password", "-s", SERVICE, "-a", var, "-w"], capture_output=True, text=True, timeout=60)
        if r.returncode == 0:
            return r.stdout.strip()
    return _Vault().read(var) if _windows() else ""


def save(var: str, value: str, home: Path) -> str:
    """Keep a key. Says where it went."""
    if not re.fullmatch(r"[\x21-\x7e]{8,500}", value) or re.search(r"[\"'\\]", value):
        raise ValueError("that doesn't look like a key: it should be one line of letters, digits and dashes")
    if _keychain():
        # through its input, not its arguments, which every program on the computer can read
        r = subprocess.run([_SECURITY, "-i"], input=f'add-generic-password -U -s {SERVICE} -a {var} -l "Aura: {var}" -w "{value}"\n', capture_output=True, text=True, timeout=60)
        if r.returncode == 0 and not r.stderr.strip() and find(var, home) == value:
            return "your Mac's Keychain"
        raise ValueError("the Keychain didn't take the key" + (f": {r.stderr.strip().replace(value, '…')[:200]}" if r.stderr.strip() else ""))
    if _windows():
        if _Vault().write(var, value) and find(var, home) == value:
            return place()
        raise ValueError("Windows' Credential Manager didn't take the key")
    from .config import save_key
    save_key(home, var, value)
    return str(home / ".env")


def forget(var: str, home: Path) -> bool:
    gone = False
    if _keychain():
        gone = subprocess.run([_SECURITY, "delete-generic-password", "-s", SERVICE, "-a", var], capture_output=True, timeout=60).returncode == 0
    if _windows():
        gone = _Vault().delete(var)
    env = home / ".env"
    if env.exists():
        old = env.read_text(encoding="utf-8").splitlines()
        keep = [x for x in old if not re.match(rf"\s*(export\s+)?{re.escape(var)}\s*=", x)]
        if keep != old:
            env.write_text("\n".join(keep) + "\n" if keep else "", encoding="utf-8")
            gone = True
    os.environ.pop(var, None)
    return gone


def ask(var: str) -> str:
    """Typed or pasted at a prompt that shows nothing."""
    return getpass.getpass(f"Paste your {var} and press Return (nothing shows as you paste): ").strip()


__all__ = ["ask", "find", "forget", "place", "save"]
