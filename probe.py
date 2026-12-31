import subprocess, sys, time
from pathlib import Path
from aura import hearing
from aura.config import Config
cfg = Config(home=Path("/tmp/aura-home"), workspace=Path("/tmp/ws")); cfg.workspace.mkdir(exist_ok=True)
hearing.fetch(cfg); m = hearing.model(cfg)
code = """
import sys, time, av, numpy as np
from pywhispercpp.model import Model
gpu, n, flash = sys.argv[1] == "1", int(sys.argv[2]), sys.argv[3] == "1"
turn = av.AudioResampler(format="flt", layout="mono", rate=16000)
w = np.concatenate([x.to_ndarray().reshape(-1) for f in av.open("talk.aiff").decode(audio=0) for x in turn.resample(f)]).astype(np.float32)
t = time.time(); m = Model(sys.argv[4], redirect_whispercpp_logs_to=None, print_progress=False, context_params={"use_gpu": gpu, "flash_attn": flash}, n_threads=n)
t1 = time.time(); got = m.transcribe(w, language="auto"); print("GPU", gpu, "threads", n, "flash", flash, "sound", round(len(w) / 16000, 1), "s: load", round(t1 - t, 1), "listen", round(time.time() - t1, 1), str(got[0].text)[:60], flush=True)
"""
for gpu, n, flash in (("0", "3", "0"), ("0", "3", "1"), ("1", "2", "1")):
    try:
        r = subprocess.run([sys.executable, "-c", code, gpu, n, flash, str(m)], capture_output=True, text=True, timeout=150)
        print(r.stdout[-300:], [x for x in r.stderr.splitlines() if "backend" in x.lower() or "metal" in x.lower() and "picking" in x.lower()][:6], r.returncode, r.stderr[-300:] if r.returncode else "", flush=True)
    except subprocess.TimeoutExpired:
        print("over 150 s", gpu, n, flash, flush=True)
