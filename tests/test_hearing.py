"""Sound and video files: opened behind the wall, pictures at a time, and words that are kept once they were heard."""

import os
import subprocess
import sys

import pytest

from aura import hearing
from aura.gate import Decision
from aura.tools import document, files
from aura.tools.base import Out, ToolError
from helpers import call


def film(p, seconds=12, rate=5):
    import av
    import numpy as np
    from av import AudioFrame, VideoFrame
    with av.open(str(p), "w") as c:
        c.metadata["title"] = "The boat trip"
        v, a = c.add_stream("mpeg4", rate=rate), c.add_stream("aac", rate=16000)
        v.codec_context.width, v.codec_context.height, v.codec_context.pix_fmt = 160, 120, "yuv420p"
        for i in range(seconds * rate):
            c.mux(v.encode(VideoFrame.from_ndarray(np.full((120, 160, 3), [i * 255 // (seconds * rate), 0, 0], np.uint8), format="rgb24")))
        c.mux(v.encode())
        f = AudioFrame.from_ndarray((np.sin(np.arange(16000 * seconds) * 0.2) * 0.3).astype(np.float32).reshape(1, -1), format="fltp", layout="mono")
        f.rate = 16000
        c.mux(a.encode(f))
        c.mux(a.encode())
    return p


@pytest.fixture
def run(make):
    r = make().new_run("Look at it")
    r.model.context, r.model.max_output = 32_000, 4000
    return r


def test_a_video_says_what_it_is_and_shows_pictures_at_a_time(run):
    film(run.folder / "trip.mp4")
    got = files.read_file(run, "trip.mp4")
    assert isinstance(got, Out) and "video, 0:12 long" in got.text and "The boat trip" in got.text and "wasn't listened to yet" in got.text and len(got.images) == 6
    from io import BytesIO

    from PIL import Image
    red = [Image.open(BytesIO(x.data)).convert("RGB").getpixel((80, 60))[0] for x in files.read_file(run, "trip.mp4", part="0:01-0:11").images]
    assert len(red) == 6 and red == sorted(red) and red[0] < 40 and red[-1] > 200
    with pytest.raises(ToolError, match="only 0:12 long"):
        files.read_file(run, "trip.mp4", part="3:00")
    run.model.vision = False
    assert "can't see pictures" in files.read_file(run, "trip.mp4")


def test_what_was_heard_is_kept_and_found(run, monkeypatch):
    """The listening itself is played here; it is tried for real on GitHub's Mac and Windows machines."""
    film(run.folder / "talk.mp4", 4)
    real, asked = hearing._ask, []

    def ask(run_, p, q, *a):
        if q["do"] == "about":
            return real(run_, p, q, *a) | {"seconds": 700.0}
        asked.append(q["start"])
        return {"said": [[q["start"] + 3, "Welcome back."], [q["start"] + 30, f"The boiler code is {7000 + int(q['start'])}."]]}
    monkeypatch.setattr(hearing, "_ask", ask)
    monkeypatch.setattr(hearing, "ready", lambda cfg: True)
    assert "wasn't searched" in files.find_text(run, "boiler", "talk.mp4")
    got = document.listen(run, "talk.mp4", start="5:10")
    assert asked == [300, 600] and "[5:30] The boiler code is 7300." in got and "[10:30]" in got and "7000" not in got and "<outside" in got
    assert "0:00 to 5:00 was listened to yet" in files.find_text(run, "boiler", "talk.mp4") and "7600" in files.find_text(run, "boiler", "talk.mp4")
    from aura import opened
    opened._kept.clear()                              # as after a new start
    document.listen(run, "talk.mp4")
    assert asked == [300, 600, 0]
    assert [h["part"] for h in run.aura.recall.find("boiler 7600")][0] == "10:00 to 11:40"
    assert hearing.lines([[0, "a"], [5, "b"], [40, "c"], [3700, "d"]]) == "[0:00] a b\n[0:40] c\n[1:01:40] d"


def test_the_speech_model_is_fetched_only_after_a_yes(make, person, monkeypatch):
    a = make(call("listen", path="talk.mp4"), "I couldn't hear it.")
    film(a.cfg.workspace / "talk.mp4", 2)
    fetched = []
    monkeypatch.setattr(hearing, "fetch", lambda *a, **k: fetched.append(1))
    person.answer = Decision(False)
    a.do("What is said in talk.mp4?")
    assert not fetched and len(person.cards) == 1 and "speech model" in person.cards[0].summary and "190 MB" in person.cards[0].details


def test_a_wrong_download_is_thrown_away(run, monkeypatch):
    import http.server
    import threading

    class H(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            self.send_response(200)
            self.end_headers()
            self.wfile.write(b"not a model")

        def log_message(self, *a):
            pass
    s = http.server.HTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=s.serve_forever, daemon=True).start()
    monkeypatch.setenv("NO_PROXY", "127.0.0.1")
    monkeypatch.setattr(hearing, "WHERE", f"http://127.0.0.1:{s.server_port}/")
    with pytest.raises(RuntimeError, match="isn't the one expected"):
        hearing.fetch(run.cfg)
    s.shutdown()
    assert not hearing.ready(run.cfg) and not list((run.cfg.home / "speech").iterdir())


@pytest.mark.skipif(not os.environ.get("AURA_TRY_SPEECH"), reason="fetches the speech model, 190 MB")
def test_a_real_voice_is_understood(run):
    said = "Good morning. The new boiler code is seven four two one. Please bring the ladder on Thursday."
    if sys.platform == "darwin":
        subprocess.run(["say", "-o", str(run.folder / "note.aiff"), said], check=True, timeout=60)
        name = "note.aiff"
    elif sys.platform == "win32":
        name = "note.wav"
        subprocess.run(["powershell", "-NoProfile", "-Command", f"Add-Type -AssemblyName System.Speech; $s = New-Object System.Speech.Synthesis.SpeechSynthesizer; $s.SetOutputToWaveFile('{run.folder / name}'); $s.Speak('{said}'); $s.Dispose()"], check=True, timeout=90)
    else:
        name = "note.wav"
        subprocess.run(["espeak-ng", "-w", str(run.folder / name), said], check=True, timeout=60)
    got = document.listen(run, name)
    print(got)
    text = got.lower().replace(" ", "").replace("-", "").replace(",", "")
    assert "boiler" in text and ("7421" in text or "sevenfourtwoone" in text) and "thursday" in text
