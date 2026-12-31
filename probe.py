import json, os, subprocess, sys, tempfile, time
from pathlib import Path
from aura import hearing
from aura.config import Config
from aura.sandbox import Sandbox
cfg = Config(home=Path("/tmp/aura-home"), workspace=Path("/tmp/ws")); cfg.workspace.mkdir(exist_ok=True)
t = time.time(); hearing.fetch(cfg); print("fetch", round(time.time() - t, 1))
p = Path("talk.aiff").resolve(); m = hearing.model(cfg)
sb = Sandbox(cfg.workspace)
for wall in (True, False, True):
    s = os.path.realpath(tempfile.mkdtemp())
    argv = [sys.executable, "-I", str(hearing.HEAR), json.dumps({"path": str(p), "do": "hear", "start": 0, "end": 300, "model": str(m), "language": ""})]
    if wall:
        argv = sb.wrap(argv, Path(s), False, s, write=[], read=[p, hearing.HEAR, m])
    t = time.time(); r = subprocess.run(argv, capture_output=True, cwd=s)
    print("wall", wall, sb.kind, round(time.time() - t, 1), "s", len(r.stdout), r.stdout[:150])
    print("\n".join(x for x in r.stderr.decode(errors="replace").splitlines() if any(w in x.lower() for w in ("metal", "time", "backend", "threads")))[:2500])
