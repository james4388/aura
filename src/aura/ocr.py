"""The words in a picture, read by the computer itself: macOS and Windows both can. Nothing leaves the computer.

This is for models that can't see, and for searching scanned pages. The pictures
come from the reader, so they are plain new ones and not somebody's file.
"""

from __future__ import annotations

import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
from functools import lru_cache
from pathlib import Path

from .models import Image

_WINDOWS = r"""
$ErrorActionPreference='Stop'
Add-Type -AssemblyName System.Runtime.WindowsRuntime
$null=[Windows.Storage.StorageFile,Windows.Storage,ContentType=WindowsRuntime]
$null=[Windows.Media.Ocr.OcrEngine,Windows.Foundation,ContentType=WindowsRuntime]
$null=[Windows.Graphics.Imaging.BitmapDecoder,Windows.Graphics,ContentType=WindowsRuntime]
$as=([System.WindowsRuntimeSystemExtensions].GetMethods()|?{$_.Name -eq 'AsTask' -and $_.GetParameters().Count -eq 1 -and $_.GetParameters()[0].ParameterType.Name -eq 'IAsyncOperation`1'})[0]
function Wait($op,$t){$k=$as.MakeGenericMethod($t).Invoke($null,@($op));$k.Wait();$k.Result}
$e=[Windows.Media.Ocr.OcrEngine]::TryCreateFromUserProfileLanguages()
if(-not $e){exit 3}
$out=@()
foreach($f in (Get-ChildItem -LiteralPath $env:AURA_OCR -File|Sort-Object Name)){
 $s=Wait ([Windows.Storage.StorageFile]::GetFileFromPathAsync($f.FullName)) ([Windows.Storage.StorageFile])
 $r=Wait ($s.OpenAsync([Windows.Storage.FileAccessMode]::Read)) ([Windows.Storage.Streams.IRandomAccessStream])
 $d=Wait ([Windows.Graphics.Imaging.BitmapDecoder]::CreateAsync($r)) ([Windows.Graphics.Imaging.BitmapDecoder])
 $b=Wait ($d.GetSoftwareBitmapAsync()) ([Windows.Graphics.Imaging.SoftwareBitmap])
 $o=Wait ($e.RecognizeAsync($b)) ([Windows.Media.Ocr.OcrResult])
 $w=@(foreach($l in $o.Lines){foreach($x in $l.Words){,@($x.Text,[int]$x.BoundingRect.X,[int]$x.BoundingRect.Y,[int]$x.BoundingRect.Width,[int]$x.BoundingRect.Height)}})
 $out+=,$w
 $r.Dispose()
}
[Console]::OutputEncoding=[Text.Encoding]::UTF8
ConvertTo-Json -InputObject @($out) -Depth 5 -Compress
"""


@lru_cache(maxsize=1)
def here() -> bool:
    """Can this computer do it at all? Found out once, by trying."""
    from .lab.papers import picture
    f = io.BytesIO()
    picture(["Paper 4711"], (600, 300)).save(f, "PNG")
    got = read([Image(f.getvalue())])
    return bool(got and "4711" in got[0])


def read(pics: list[Image]) -> list[str] | None:
    """The words of each picture. None when this computer can't."""
    if not pics:
        return []
    try:
        if sys.platform == "darwin":
            return [_mac(p) for p in pics]
        with tempfile.TemporaryDirectory(prefix="aura-ocr-") as t:
            for n, p in enumerate(pics):
                (Path(t) / f"{n:04d}.{'png' if 'png' in p.mime else 'jpg'}").write_bytes(p.data)
            return _windows(t, len(pics)) if sys.platform == "win32" else _tesseract(t)
    except (OSError, ValueError, ImportError, subprocess.SubprocessError):
        return None


def rows(words: list[tuple[str, float, float, float, float]]) -> str:
    """Words with their places as lines, so that a price stays beside its thing: engines give columns one after another."""
    out: list[list[tuple[str, float, float, float, float]]] = []
    for w in sorted((w for w in words if w[0].strip()), key=lambda w: w[2] + w[4] / 2):
        mid = w[2] + w[4] / 2
        if out and abs(mid - sum(x[2] + x[4] / 2 for x in out[-1]) / len(out[-1])) < max(w[4], out[-1][-1][4]) * 0.5:
            out[-1].append(w)
        else:
            out.append([w])
    lines = []
    for line in out:
        line.sort(key=lambda w: w[1])
        text = line[0][0]
        for a, b in zip(line, line[1:]):
            text += ("   " if b[1] - a[1] - a[3] > max(a[4], b[4]) * 1.5 else " ") + b[0]
        lines.append(text)
    return "\n".join(lines)


def _mac(p: Image) -> str:
    import objc
    import Vision
    from Foundation import NSData
    with objc.autorelease_pool():
        ask = Vision.VNRecognizeTextRequest.alloc().init()
        ask.setRecognitionLevel_(Vision.VNRequestTextRecognitionLevelAccurate)
        ask.setAutomaticallyDetectsLanguage_(True)
        h = Vision.VNImageRequestHandler.alloc().initWithData_options_(NSData.dataWithBytes_length_(p.data, len(p.data)), None)
        ok, _ = h.performRequests_error_([ask], None)
        found = []
        for o in (ask.results() or []) if ok else []:
            b, best = o.boundingBox(), o.topCandidates_(1)
            if best:
                found.append((str(best[0].string()), b.origin.x * 1000, (1 - b.origin.y - b.size.height) * 1000, b.size.width * 1000, b.size.height * 1000))
        return rows(found)


def _windows(folder: str, n: int) -> list[str] | None:
    r = subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", _WINDOWS], env={**os.environ, "AURA_OCR": folder}, capture_output=True, timeout=60 + 5 * n,
                       creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    if r.returncode:
        return None
    return [rows([(str(x[0]), *map(float, x[1:5])) for x in page or []]) for page in json.loads(r.stdout.decode("utf-8-sig", errors="replace") or "[]")]


def _tesseract(folder: str) -> list[str] | None:
    if not shutil.which("tesseract"):
        return None
    return [subprocess.run(["tesseract", str(f), "-", "--psm", "4"], capture_output=True, text=True, timeout=60).stdout.strip() for f in sorted(Path(folder).iterdir())]
