"""Plans visual beats against the narration, renders them, burns captions, mixes music."""
import math
import os
import random
import subprocess
from pathlib import Path

from . import config, visuals

MUSIC_DIR = config.ROOT / "assets" / "music"


def plan_beats(script):
    """Split each section's duration into beats of ~6.5s; fill extra beats by reusing stock queries."""
    n_sec = len(script["sections"])
    for si, sec in enumerate(script["sections"]):
        d = sec["duration"]
        given = list(sec["visuals"])
        n = max(len(given), math.ceil(d / config.SECONDS_PER_BEAT))
        # never let a single beat run too short
        n = max(1, min(n, int(d // 3)))
        stock_q = [v["query"] for v in given if v["type"] == "stock"] or ["spotlight stage", "crowd cheering"]
        beats = given[:n]
        i = 0
        while len(beats) < n:
            beats.append({"type": "stock", "query": stock_q[i % len(stock_q)]})
            i += 1
        # interleave extras so stock clips are spread out, keep the first beat first
        weights = []
        for b in beats:
            weights.append({"person": 1.15, "stat": 0.8, "title": 0.55}.get(b["type"], 1.0))
        total_w = sum(weights)
        durs = [d * w / total_w for w in weights]
        # snap to frames, fix rounding on the last beat
        durs = [round(x * config.FPS) / config.FPS for x in durs]
        durs[-1] = round(d * config.FPS) / config.FPS - sum(durs[:-1])
        chap = f"{si + 1:02d} / {n_sec:02d}"
        sec["beats"] = [dict(b, dur=x, chapter=chap) for b, x in zip(beats, durs)]


def _ass_time(t):
    h = int(t // 3600)
    m = int(t % 3600 // 60)
    s = t % 60
    return f"{h}:{m:02d}:{s:05.2f}"


def captions(words, out_ass: Path):
    """Short phrase captions (max ~5 words), break at punctuation, numbers highlighted in gold."""
    groups, cur = [], []
    for w in words:
        if cur and (len(cur) >= 5 or w["end"] - cur[0]["start"] > 2.0 or w["start"] - cur[-1]["end"] > 0.35):
            groups.append(cur)
            cur = []
        cur.append(w)
        if w["text"].endswith((".", "?", "!", ",", ":", ";")) and len(cur) >= 2:
            groups.append(cur)
            cur = []
    if cur:
        groups.append(cur)
    head = f"""[Script Info]
ScriptType: v4.00+
PlayResX: {config.W}
PlayResY: {config.H}
WrapStyle: 0

[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
Style: Cap,DejaVu Sans,62,&H00FFFFFF,&H00FFFFFF,&H00000000,&H00000000,1,0,0,0,100,100,0,0,1,5,2,2,200,200,80,1

[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
"""
    import re as _re
    lines = []
    for i, g in enumerate(groups):
        start = g[0]["start"]
        end = g[-1]["end"] + 0.12
        if i + 1 < len(groups):
            end = min(end, groups[i + 1][0]["start"])
        toks = []
        for w in g:
            t = w["text"].replace("{", "(").replace("}", ")")
            if _re.search(r"\d", t):
                t = "{\\c&H00B4F4&}" + t + "{\\c&HFFFFFF&}"  # gold numbers
            toks.append(t)
        pop = "{\\fscx92\\fscy92\\t(0,90,\\fscx100\\fscy100)}"
        lines.append(f"Dialogue: 0,{_ass_time(start)},{_ass_time(end)},Cap,,0,0,0,,{pop}" + " ".join(toks))
    out_ass.write_text(head + "\n".join(lines) + "\n")
    return out_ass


def whoosh(path: Path):
    """Procedural whoosh SFX (filtered noise sweep), no licensing issues."""
    if not path.exists():
        subprocess.run(["ffmpeg", "-y", "-v", "error", "-f", "lavfi", "-i",
                        "anoisesrc=color=pink:duration=0.6:amplitude=0.6", "-af",
                        "highpass=f=300,lowpass=f=5000,afade=t=in:d=0.25,afade=t=out:st=0.3:d=0.3,volume=0.5",
                        "-ar", "48000", "-ac", "2", str(path)], check=True)
    return path


def build(script, work: Path, narration: Path, words, out_mp4: Path):
    plan_beats(script)
    clips = work / "clips"
    clips.mkdir(parents=True, exist_ok=True)
    stock = visuals.Stock(work / "stock")
    people = visuals.People(script.get("person", script.get("topic", "")), script.get("wiki_title"), work / "people")
    order = []
    for si, sec in enumerate(script["sections"]):
        for bi, beat in enumerate(sec["beats"]):
            out = clips / f"s{si:02d}_b{bi:02d}.mp4"
            if not out.exists():
                visuals.render_beat(beat, beat["dur"], out, stock, work / "tmp", people)
            order.append(out)
        print(f"  visuals s{si}: {len(sec['beats'])} beats")
    lst = work / "clips.txt"
    lst.write_text("".join(f"file '{p}'\n" for p in order))
    ass = captions(words, work / "captions.ass")

    # whoosh on title/stat/chart beats (pattern interrupts)
    sfx_times, t = [], 0.0
    for sec in script["sections"]:
        for b in sec["beats"]:
            if b["type"] in ("title", "stat") and t > 1:
                sfx_times.append(max(0.0, t - 0.25))
            t += b["dur"]
    sfx = whoosh(work / "whoosh.wav")
    music = sorted(p for p in MUSIC_DIR.glob("*") if p.suffix.lower() in (".mp3", ".wav", ".m4a")) \
        if MUSIC_DIR.exists() else []
    cmd = ["ffmpeg", "-y", "-v", "error", "-f", "concat", "-safe", "0", "-i", str(lst), "-i", str(narration)]
    inputs, mix = 2, ["[1:a]"]
    parts = []
    if music:
        cmd += ["-stream_loop", "-1", "-i", str(random.choice(music))]
        parts.append(f"[{inputs}:a]volume=0.16,afade=t=in:d=2[m]")
        mix.append("[m]")
        inputs += 1
    if sfx_times:
        cmd += ["-i", str(sfx)]
        n = len(sfx_times)
        split = "".join(f"[s{i}]" for i in range(n))
        parts.append(f"[{inputs}:a]volume=0.55,asplit={n}{split}" if n > 1 else f"[{inputs}:a]volume=0.55[s0]")
        for i, st in enumerate(sfx_times):
            ms = int(st * 1000)
            parts.append(f"[s{i}]adelay={ms}|{ms}[d{i}]")
            mix.append(f"[d{i}]")
        inputs += 1
    if len(mix) > 1:
        parts.append("".join(mix) + f"amix=inputs={len(mix)}:duration=first:normalize=0,"
                     "loudnorm=I=-14:TP=-1.5:LRA=11[a]")
    else:
        parts.append("[1:a]loudnorm=I=-14:TP=-1.5:LRA=11[a]")
    afilter = ";".join(parts)
    vfilt = f"[0:v]ass={ass}[v]" if os.environ.get("CAPTIONS", "on").lower() != "off" else "[0:v]null[v]"
    cmd += ["-filter_complex", f"{vfilt};{afilter}", "-map", "[v]", "-map", "[a]",
            "-c:v", "libx264", "-preset", "veryfast", "-crf", "20", "-pix_fmt", "yuv420p",
            "-c:a", "aac", "-b:a", "192k", "-ar", "48000", "-shortest", "-movflags", "+faststart", str(out_mp4)]
    subprocess.run(cmd, check=True)
    # photos of the person also used on screen when beats were already rendered in an earlier (failed) run
    script["photo_credits"] = people.credits() or [f"Photo: {p['artist']}, {p['license']}, via Wikimedia Commons "
                                                    f"({p['page']})" for p in people.photos[:4]]
    script["photo_credits"] += list(dict.fromkeys(stock.credits))
    thumb = out_mp4.with_name("thumbnail.jpg")
    try:
        from . import thumbs
        spec = script.get("thumbnail") or {}
        spec.setdefault("lines", [{"text": w} for w in script.get("thumbnail_text", "THE RISE").split()[:3]])
        faces = []
        for _ in range(min(3, len(people.photos))):
            f = people.get()
            if f:
                faces.append(f)
        from . import lemo
        made = False
        if lemo.enabled() and faces:  # Lemo-rendered thumbnail: person cut-out with warm rim, Anton lines, gold box
            try:
                from PIL import Image
                # tallest photo first (portraits beat wide match shots), keep only the biggest cut-out blob
                faces.sort(key=lambda f: -(Image.open(f).height / max(1, Image.open(f).width)))
                cut = thumbs.main_subject(thumbs._cutout(Image.open(faces[0]).convert("RGB")))
                cpng = out_mp4.parent / "thumbs" / "cutout.png"
                cpng.parent.mkdir(parents=True, exist_ok=True)
                cut.save(cpng)
                lines = [ln.get("text", "") for ln in spec.get("lines", [])][:3]
                made = lemo.thumbnail(thumb, lines, spec.get("badge", ""), cpng)
            except Exception as e:
                print("  lemo thumbnail skipped:", e)
        if not made:
            best = thumbs.candidates(spec, out_mp4.parent / "thumbs", person_files=faces)[0]
            thumb.write_bytes(best.read_bytes())
    except Exception as e:
        print("  new thumbnail failed, using basic one:", e)
        visuals.thumbnail(script, stock, thumb)
    return out_mp4, thumb
