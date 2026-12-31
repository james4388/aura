import os, re, subprocess, sys, tempfile
sys.path.insert(0, "src")
print(sys.version, tempfile.gettempdir(), subprocess.run(["getconf", "DARWIN_USER_TEMP_DIR"], capture_output=True, text=True).stdout)
work = os.path.realpath(tempfile.mkdtemp()); scratch = os.path.realpath(tempfile.mkdtemp(prefix="aura-"))
subprocess.run(["screencapture", "-x", work + "/a.png"]); print(os.listdir(work))
T = os.path.realpath(subprocess.run(["getconf", "DARWIN_USER_TEMP_DIR"], capture_output=True, text=True).stdout.strip())
base = f'(version 1)(allow default)(deny file-write*)(allow file-write* (subpath "{work}"))(allow file-write* (subpath "{scratch}"))(allow file-write* (subpath "/dev"))(deny network*)(deny mach-lookup (global-name-prefix "com.apple.windowserver"))'
cmds = {"out": ["sips", "-Z", "300", "a.png", "--out", "b.png"], "jpeg": ["sips", "-s", "format", "jpeg", "a.png", "--out", "b.jpg"], "same": ["sips", "-Z", "300", "a.png"], "toscratch": ["sips", "-Z", "300", "a.png", "--out", scratch + "/c.png"]}
for name, extra in {"as now": "", "regex": f'(allow file-write* (regex #"^{re.escape(T)}/(sips|TemporaryItems|com.apple)[^/]*"))', "all T": f'(allow file-write* (subpath "{T}"))'}.items():
    for k, c in cmds.items():
        r = subprocess.run(["sandbox-exec", "-p", base + extra, *c], cwd=work, env={**os.environ, "TMPDIR": scratch}, capture_output=True, text=True)
        print(name, "|", k, "|", r.returncode, "|", (r.stdout + r.stderr)[-500:].replace("\n", " / "))
print(os.listdir(T))
fs = subprocess.run(["sudo", "-n", "fs_usage", "-w", "-t", "5", "-f", "pathname", "sips"], capture_output=True, text=True) if False else None
p = subprocess.Popen(["sudo", "-n", "fs_usage", "-w", "-t", "6", "-f", "pathname"], stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
import time; time.sleep(3)
subprocess.run(cmds["out"], cwd=work, env={**os.environ, "TMPDIR": scratch}, capture_output=True)
out = p.communicate()[0]
print("\n".join(x[:260] for x in out.splitlines() if "sips" in x and ("/T/" in x or "b.png" in x or "rename" in x)))
