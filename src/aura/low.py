"""Windows: start a program that can read, but change nothing.

Windows gives every program a level. One at "low" can't write to the person's
files, settings or other programs, whatever is in it (it is how browsers hold
their pages). The job it runs in ends with Aura, may start no other program, and
has a limit on memory.
"""

from __future__ import annotations

import ctypes
import os
import subprocess
import sys
import threading
from typing import Any

if sys.platform == "win32":
    import msvcrt
    from ctypes import wintypes as w

    k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    adv = ctypes.WinDLL("advapi32", use_last_error=True)

    class _Start(ctypes.Structure):
        _fields_ = [("cb", w.DWORD), ("lpReserved", w.LPWSTR), ("lpDesktop", w.LPWSTR), ("lpTitle", w.LPWSTR), ("dwX", w.DWORD), ("dwY", w.DWORD), ("dwXSize", w.DWORD), ("dwYSize", w.DWORD),
                    ("dwXCountChars", w.DWORD), ("dwYCountChars", w.DWORD), ("dwFillAttribute", w.DWORD), ("dwFlags", w.DWORD), ("wShowWindow", w.WORD), ("cbReserved2", w.WORD),
                    ("lpReserved2", ctypes.c_void_p), ("hStdInput", w.HANDLE), ("hStdOutput", w.HANDLE), ("hStdError", w.HANDLE)]

    class _Made(ctypes.Structure):
        _fields_ = [("hProcess", w.HANDLE), ("hThread", w.HANDLE), ("dwProcessId", w.DWORD), ("dwThreadId", w.DWORD)]

    class _SidAttr(ctypes.Structure):
        _fields_ = [("Sid", ctypes.c_void_p), ("Attributes", w.DWORD)]

    class _Basic(ctypes.Structure):
        _fields_ = [("PerProcessUserTimeLimit", ctypes.c_int64), ("PerJobUserTimeLimit", ctypes.c_int64), ("LimitFlags", w.DWORD), ("MinimumWorkingSetSize", ctypes.c_size_t),
                    ("MaximumWorkingSetSize", ctypes.c_size_t), ("ActiveProcessLimit", w.DWORD), ("Affinity", ctypes.c_size_t), ("PriorityClass", w.DWORD), ("SchedulingClass", w.DWORD)]

    class _Limits(ctypes.Structure):
        _fields_ = [("Basic", _Basic), ("Io", ctypes.c_uint64 * 6), ("ProcessMemoryLimit", ctypes.c_size_t), ("JobMemoryLimit", ctypes.c_size_t), ("PeakProcessMemoryUsed", ctypes.c_size_t),
                    ("PeakJobMemoryUsed", ctypes.c_size_t)]

    k32.GetCurrentProcess.restype = w.HANDLE
    k32.CreateJobObjectW.restype = w.HANDLE
    k32.CreateJobObjectW.argtypes = [ctypes.c_void_p, w.LPCWSTR]
    k32.SetInformationJobObject.argtypes = [w.HANDLE, ctypes.c_int, ctypes.c_void_p, w.DWORD]
    k32.AssignProcessToJobObject.argtypes = [w.HANDLE, w.HANDLE]
    k32.ResumeThread.argtypes = [w.HANDLE]
    k32.CloseHandle.argtypes = [w.HANDLE]
    k32.TerminateProcess.argtypes = [w.HANDLE, w.UINT]
    k32.WaitForSingleObject.argtypes = [w.HANDLE, w.DWORD]
    k32.SetHandleInformation.argtypes = [w.HANDLE, w.DWORD, w.DWORD]
    k32.LocalFree.argtypes = [ctypes.c_void_p]
    adv.OpenProcessToken.argtypes = [w.HANDLE, w.DWORD, ctypes.POINTER(w.HANDLE)]
    adv.DuplicateTokenEx.argtypes = [w.HANDLE, w.DWORD, ctypes.c_void_p, ctypes.c_int, ctypes.c_int, ctypes.POINTER(w.HANDLE)]
    adv.ConvertStringSidToSidW.argtypes = [w.LPCWSTR, ctypes.POINTER(ctypes.c_void_p)]
    adv.GetLengthSid.argtypes = [ctypes.c_void_p]
    adv.SetTokenInformation.argtypes = [w.HANDLE, ctypes.c_int, ctypes.c_void_p, w.DWORD]
    adv.CreateProcessAsUserW.argtypes = [w.HANDLE, w.LPCWSTR, w.LPWSTR, ctypes.c_void_p, ctypes.c_void_p, w.BOOL, w.DWORD, ctypes.c_void_p, w.LPCWSTR, ctypes.POINTER(_Start), ctypes.POINTER(_Made)]

    def _ok(done: Any) -> Any:
        if not done:
            raise ctypes.WinError(ctypes.get_last_error())
        return done

    def _token() -> w.HANDLE:
        mine, low, sid = w.HANDLE(), w.HANDLE(), ctypes.c_void_p()
        _ok(adv.OpenProcessToken(k32.GetCurrentProcess(), 0x0002 | 0x0008 | 0x0001 | 0x0080, ctypes.byref(mine)))
        try:
            _ok(adv.DuplicateTokenEx(mine, 0, None, 2, 1, ctypes.byref(low)))
        finally:
            k32.CloseHandle(mine)
        _ok(adv.ConvertStringSidToSidW("S-1-16-4096", ctypes.byref(sid)))      # the low level
        try:
            label = _SidAttr(sid, 0x20)
            _ok(adv.SetTokenInformation(low, 25, ctypes.byref(label), ctypes.sizeof(label) + adv.GetLengthSid(sid)))
        finally:
            k32.LocalFree(sid)
        return low

    _starting = threading.Lock()

    class _Process:
        """As much of subprocess.Popen as is needed here."""

        def __init__(self, h: Any, job: Any, in_w: int, out_r: int) -> None:
            self.h, self.job, self.stdin, self.stdout = h, job, os.fdopen(in_w, "wb"), os.fdopen(out_r, "rb")

        def poll(self) -> int | None:
            return None if self.h and k32.WaitForSingleObject(self.h, 0) else 0

        def kill(self) -> None:
            if self.h:
                k32.TerminateProcess(self.h, 1)

        def wait(self, timeout: float = 10) -> None:
            if self.h:
                k32.WaitForSingleObject(self.h, int(timeout * 1000))

        def close(self) -> None:
            self.kill()
            for h in (self.h, self.job):             # the job goes with its last handle, and the program with the job
                if h:
                    k32.CloseHandle(h)
            self.h = self.job = None

    def start_low(argv: list[str], env: dict[str, str], cwd: str) -> Any:
        """The program, with its input and output as files of ours."""
        if os.path.normcase(argv[0]) == os.path.normcase(sys.executable) and (real := getattr(sys, "_base_executable", "")) and os.path.normcase(real) != os.path.normcase(argv[0]):
            env = env | {"__PYVENV_LAUNCHER__": argv[0]}      # the environment's python.exe only starts this one, and it may start no other
            argv = [real, *argv[1:]]
        in_r, in_w = os.pipe()
        out_r, out_w = os.pipe()
        nul = os.open(os.devnull, os.O_RDWR)
        token = job = None
        made = _Made()
        try:
            token = _token()
            theirs = [msvcrt.get_osfhandle(fd) for fd in (in_r, out_w, nul)]
            for h in theirs:
                _ok(k32.SetHandleInformation(h, 1, 1))
            start = _Start(cb=ctypes.sizeof(_Start), dwFlags=0x100, hStdInput=theirs[0], hStdOutput=theirs[1], hStdError=theirs[2])
            block = ctypes.create_unicode_buffer("\0".join(f"{k}={v}" for k, v in sorted(env.items(), key=lambda x: x[0].upper())) + "\0\0")
            job = _ok(k32.CreateJobObjectW(None, None))
            limits = _Limits()
            limits.Basic.LimitFlags, limits.Basic.ActiveProcessLimit, limits.ProcessMemoryLimit = 0x2000 | 0x8 | 0x100, 1, 4 << 30      # ends with the job, one program, so much memory
            _ok(k32.SetInformationJobObject(job, 9, ctypes.byref(limits), ctypes.sizeof(limits)))
            with _starting:                          # another program started meanwhile must not get these ends of the pipes
                _ok(adv.CreateProcessAsUserW(token, None, ctypes.create_unicode_buffer(subprocess.list2cmdline(argv)), None, None, True, 0x4 | 0x400 | 0x8, block, cwd, ctypes.byref(start), ctypes.byref(made)))
                for h in theirs:
                    k32.SetHandleInformation(h, 1, 0)
            _ok(k32.AssignProcessToJobObject(job, made.hProcess))
            k32.ResumeThread(made.hThread)
        except BaseException:
            for fd in (in_w, out_r):
                os.close(fd)
            if made.hProcess:
                k32.TerminateProcess(made.hProcess, 1)
                k32.CloseHandle(made.hProcess)
            if job:
                k32.CloseHandle(job)
            raise
        finally:
            for fd in (in_r, out_w, nul):
                os.close(fd)
            for h in (made.hThread, token):
                if h:
                    k32.CloseHandle(h)
        return _Process(made.hProcess, job, in_w, out_r)

    def run_low(argv: list[str], env: dict[str, str], cwd: str, seconds: float, stop: Any) -> bytes:
        from .opened import wait
        p = start_low(argv, env, cwd)
        p.stdin.close()
        try:
            return wait(p, seconds, stop)
        finally:
            p.close()
else:
    def start_low(argv: list[str], env: dict[str, str], cwd: str) -> Any:
        raise OSError("only on Windows")

    def run_low(argv: list[str], env: dict[str, str], cwd: str, seconds: float, stop: Any) -> bytes:
        raise OSError("only on Windows")


def alive(pid: int) -> bool:
    """Whether a program with this number is running."""
    if sys.platform != "win32":
        try:
            os.kill(pid, 0)
        except ProcessLookupError:
            return False
        except PermissionError:
            pass
        return True
    k32 = ctypes.WinDLL("kernel32")            # there os.kill ends a program, whatever the signal
    k32.OpenProcess.restype, k32.OpenProcess.argtypes = ctypes.c_void_p, [ctypes.c_uint32, ctypes.c_int, ctypes.c_uint32]
    k32.WaitForSingleObject.argtypes, k32.CloseHandle.argtypes = [ctypes.c_void_p, ctypes.c_uint32], [ctypes.c_void_p]
    h = k32.OpenProcess(0x00100000, False, pid)
    if not h:
        return False
    there = k32.WaitForSingleObject(h, 0) == 0x102
    k32.CloseHandle(h)
    return there
