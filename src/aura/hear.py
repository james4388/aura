"""Opens one sound or video file, in a process of its own behind the wall, and prints what is asked of it as JSON.

Like ``reader.py`` it is started by ``opened.py``, may read that file and the
speech model, writes nothing and reaches nothing. The speech model is Whisper,
run on this computer by whisper.cpp.
"""

from __future__ import annotations

import base64
import io
import json
import os
import re
import sys
from typing import Any

RATE = 16_000
SIDE = 1024


class Cant(Exception):
    pass


def _open(path: str) -> Any:
    import av
    try:
        return av.open(path)
    except av.FFmpegError as e:
        raise Cant(f"it can't be played, so it may be damaged ({e.strerror})") from None


def _long(c: Any) -> float:
    if c.duration:
        return c.duration / 1_000_000
    return max((float(s.duration * s.time_base) for s in c.streams if s.duration and s.time_base), default=0.0)


def about(path: str) -> dict[str, Any]:
    with _open(path) as c:
        out: dict[str, Any] = {"seconds": round(_long(c), 1), "sound": bool(c.streams.audio), "video": None, "notes": [], "said": []}
        v = next((s for s in c.streams.video if not s.disposition & 0x400), None)            # 0x400: a cover picture, not a film
        if v is not None:
            out["video"] = [v.codec_context.width, v.codec_context.height]
        out["tags"] = {k.lower(): str(x)[:300] for k, x in c.metadata.items() if k.lower() in ("title", "artist", "album", "date", "creation_time", "comment", "description", "genre", "show", "episode_id")}
        out["chapters"] = [[round(float(x["start"] * x["time_base"]), 1), str(x["metadata"].get("title", ""))[:120]] for x in (c.chapters() if hasattr(c, "chapters") else [])][:200]
        subs = next((s for s in c.streams.subtitles), None)
        if subs is not None:
            try:
                for p in c.demux(subs):
                    for s in p.decode():
                        text = " ".join(re.sub(r"\{[^}]*\}|<[^>]+>", "", (getattr(r, "dialogue", b"") or getattr(r, "text", b"") or b"").decode("utf-8", "replace") if not isinstance(r, str) else r).replace("\\N", " ") for r in ([s] if hasattr(s, "dialogue") else s))
                        if text.strip():
                            out["said"].append([round(float((p.pts or 0) * p.time_base), 1), " ".join(text.split())])
            except Exception:  # noqa: BLE001 - subtitles are an extra
                out["said"] = []
        return out


def frames(path: str, times: list[float], side: int) -> list[dict[str, str]]:
    out = []
    with _open(path) as c:
        v = next((s for s in c.streams.video if not s.disposition & 0x400), None)
        if v is None:
            raise Cant("it has no moving picture, only sound")
        for t in times:
            c.seek(max(0, int(t * 1_000_000)))
            last = None
            for f in c.decode(v):
                last = f
                if f.time is None or f.time >= t:
                    break
            if last is None:
                continue
            im = last.to_image()
            if last.rotation:
                im = im.rotate(last.rotation, expand=True)
            im.thumbnail((side, side))
            b = io.BytesIO()
            im.convert("RGB").save(b, "JPEG", quality=82)
            out.append({"type": "image/jpeg", "data": base64.b64encode(b.getvalue()).decode(), "at": f"{last.time or t:.1f}"})
    return out


def hear(path: str, start: float, end: float, model: str, language: str) -> dict[str, Any]:
    """What is said between two moments, each line with the second it starts at."""
    import av
    import numpy as np
    bits: list[Any] = []
    with _open(path) as c:
        if not c.streams.audio:
            raise Cant("it has no sound")
        a, turn = c.streams.audio[0], av.AudioResampler(format="flt", layout="mono", rate=RATE)
        if start > 1:
            c.seek(int((start - 0.5) * 1_000_000))
        first = None
        for f in c.decode(a):
            if f.time is not None and f.time > end:
                break
            if f.time is not None and f.time + f.samples / f.sample_rate < start:
                continue
            first = f.time if first is None and f.time is not None else first
            bits += [x.to_ndarray().reshape(-1) for x in turn.resample(f)]
        bits += [x.to_ndarray().reshape(-1) for x in turn.resample(None)]
    wave = np.concatenate(bits).astype(np.float32) if bits else np.zeros(0, np.float32)
    wave = wave[: int((end - start + 1) * RATE)]
    if len(wave) < RATE // 2 or float(np.abs(wave).max()) < 0.002:
        return {"said": [], "language": ""}
    if len(wave) < RATE * 1.2:                       # whisper leaves out anything shorter than a second
        wave = np.concatenate([wave, np.zeros(int(RATE * 1.2) - len(wave), np.float32)])
    from pywhispercpp.model import Model
    if not os.path.exists(model):
        raise Cant("the speech model isn't there")
    m = Model(model, redirect_whispercpp_logs_to=None, print_progress=False, print_realtime=False, n_threads=max(2, min(8, (os.cpu_count() or 4) - 1)))
    got = m.transcribe(wave, language=language or "auto")
    at, said = first or start, []
    for s in got:
        text = " ".join(str(s.text).split())
        if text and not re.fullmatch(r"[\[(*♪ ][^\])]*[\])*♪ ]", text) and (not said or said[-1][1] != text):       # [music], and a line said over and over into silence
            said.append([round(at + s.t0 / 100, 1), text])
    return {"said": said, "language": language}


def main() -> int:
    out = os.fdopen(os.dup(1), "wb")
    os.dup2(2, 1)
    q = json.loads(sys.argv[1])
    try:
        got: dict[str, Any] = {"about": lambda: about(q["path"]), "frames": lambda: {"pictures": frames(q["path"], q["times"], q.get("side", SIDE))},
                               "hear": lambda: hear(q["path"], q["start"], q["end"], q["model"], q.get("language", ""))}[q["do"]]()
    except Cant as e:
        got = {"cant": str(e)}
    except MemoryError:
        got = {"cant": "it needs more memory than there is"}
    except Exception as e:  # noqa: BLE001 - a damaged file can break a decoder in any way
        got = {"cant": f"it seems damaged: {type(e).__name__}: {str(e)[:200]}"}
    out.write(json.dumps(got, ensure_ascii=False).encode("utf-8", "replace"))
    out.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
