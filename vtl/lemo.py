"""Motion graphics rendered with the Lemo-Opuscar toolkit (github.com/lemomo-ai/lemo-opuscar).

Chapter cards, reading cards, photo-on-light-table beats and the thumbnail are drawn by vtl/lemo/index.html
(after the library's "Archive Light Table" style) and rendered frame by frame in headless Chrome by the library's
core/render tools. LEMO_LIB must point at a library clone with its core deps installed; if it is missing or a
render fails, callers fall back to the plain ffmpeg/Pillow cards.
"""
import hashlib
import os
import shutil
import subprocess
from pathlib import Path
from urllib.parse import urlencode

from . import config

PAGE = Path(__file__).resolve().parent / "lemo" / "index.html"
FONTS = {
    "PlayfairDisplay.ttf": "https://github.com/google/fonts/raw/main/ofl/playfairdisplay/PlayfairDisplay%5Bwght%5D.ttf",
    "IBMPlexMono-Regular.ttf": "https://github.com/google/fonts/raw/main/ofl/ibmplexmono/IBMPlexMono-Regular.ttf",
    "IBMPlexMono-SemiBold.ttf": "https://github.com/google/fonts/raw/main/ofl/ibmplexmono/IBMPlexMono-SemiBold.ttf",
    "Inter.ttf": "https://github.com/google/fonts/raw/main/ofl/inter/Inter%5Bopsz,wght%5D.ttf",
    "Anton-Regular.ttf": "https://github.com/google/fonts/raw/main/ofl/anton/Anton-Regular.ttf",
}
_project = {}
_failed = {"n": 0}


def lib():
    p = os.environ.get("LEMO_LIB", "").strip()
    if p and (Path(p) / "core" / "render" / "video.mjs").exists() and (Path(p) / "node_modules").exists():
        return Path(p)
    return None


def enabled():
    return lib() is not None and os.environ.get("LEMO", "on").lower() != "off" and _failed["n"] < 3


def project():
    """The page plus fonts and assets, in the work folder (served by the library at /@film/)."""
    if "dir" in _project:
        return _project["dir"]
    d = config.WORK / "_lemo"
    (d / "fonts").mkdir(parents=True, exist_ok=True)
    (d / "assets").mkdir(exist_ok=True)
    shutil.copy(PAGE, d / "index.html")
    import requests
    for name, url in FONTS.items():
        f = d / "fonts" / name
        cached = config.ROOT / "assets" / "fonts" / name
        if cached.exists():
            shutil.copy(cached, f)
        if not f.exists():
            try:
                r = requests.get(url, timeout=60, headers=config.UA)
                r.raise_for_status()
                f.write_bytes(r.content)
            except Exception as e:
                print("  font download failed (fallback font used):", name, e)
    _project["dir"] = d
    return d


def _asset(path):
    if not path:
        return ""
    d = project() / "assets"
    name = hashlib.md5(str(path).encode()).hexdigest()[:12] + Path(path).suffix.lower()
    if not (d / name).exists():
        shutil.copy(path, d / name)
    return f"assets/{name}"


def render_clip(kind, dur, out_mp4: Path, a="", b="", c="", idx="", img=None, seed=1):
    """Render one beat; returns True on success. Output is normalised to the pipeline's codec/fps/size."""
    L = lib()
    q = urlencode({"type": kind, "dur": f"{dur:.3f}", "a": a, "b": b, "c": c, "idx": idx,
                   "img": _asset(img), "seed": seed})
    raw = out_mp4.with_name(out_mp4.stem + ".lemo.mp4")
    try:
        subprocess.run(["node", "core/render/video.mjs", str(project()), "--fps", str(config.FPS), "--workers", "2",
                        "--q", q, "--out", str(raw)], cwd=L, check=True, capture_output=True, text=True, timeout=600)
        frames = max(1, int(round(dur * config.FPS)))
        subprocess.run(["ffmpeg", "-y", "-v", "error", "-i", str(raw), "-vf", f"scale={config.W}:{config.H},setsar=1",
                        "-frames:v", str(frames), "-c:v", "libx264", "-preset", "veryfast", "-crf", "20",
                        "-pix_fmt", "yuv420p", "-r", str(config.FPS), "-an", str(out_mp4)], check=True)
        raw.unlink(missing_ok=True)
        return True
    except subprocess.CalledProcessError as e:
        _failed["n"] += 1
        print("  lemo render failed, using plain card:", (e.stderr or str(e))[-400:])
    except Exception as e:
        _failed["n"] += 1
        print("  lemo render failed, using plain card:", str(e)[:300])
    return False


def thumbnail(out_jpg: Path, lines, badge="", cutout_png=None):
    """1280x720 thumbnail still: cut-out of the person with a warm rim, three lines of Anton, gold keyword box."""
    L = lib()
    q = urlencode({"type": "thumb", "dur": "1", "a": "|".join(lines[:3]), "b": badge, "img": _asset(cutout_png)})
    outdir = out_jpg.parent / "_thumbstill"
    try:
        subprocess.run(["node", "core/render/still.mjs", str(project()), "0", "--size", "1280x720", "--q", q,
                        "--out", str(outdir)], cwd=L, check=True, capture_output=True, text=True, timeout=180)
        shot = next(outdir.glob("*.jpg"))
        shutil.move(str(shot), out_jpg)
        shutil.rmtree(outdir, ignore_errors=True)
        return True
    except Exception as e:
        print("  lemo thumbnail failed:", str(getattr(e, "stderr", "") or e)[-300:])
        return False
