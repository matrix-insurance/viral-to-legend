"""yt-shorts, automated: pick 2 self-contained 20-50s spans from the long video, give each a NEW scored
first line (spoken) + on-screen text, render vertical 1080x1920, return files for upload."""
import subprocess
from pathlib import Path

from PIL import Image, ImageDraw

from . import config, voice
from .package import hookscore
from .script import _json, generate
from .visuals import _font, _fit_lines

SW, SH = 1080, 1920


def _sentences(words):
    out, cur = [], []
    for w in words:
        cur.append(w)
        if w["text"].endswith((".", "?", "!")):
            out.append({"start": cur[0]["start"], "end": cur[-1]["end"], "text": " ".join(x["text"] for x in cur)})
            cur = []
    return out


def pick(script, words, n=config.SHORTS_PER_VIDEO):
    sents = _sentences(words)
    listing = "\n".join(f"[{s['start']:.1f}-{s['end']:.1f}] {s['text']}" for s in sents)
    prompt = f"""From this timed transcript of a long YouTube video, pick {n} spans of 20-48 seconds that work as
standalone YouTube Shorts. Each span must: open on a complete thought that needs no earlier context, contain a turn
(a claim then something that complicates or proves it), and end on a strong line (not a trail-off).
Use exact sentence boundaries from the list (start of first sentence, end of last sentence).
For each, write:
- new_first_line: a NEW spoken opening line (10-18 words) for viewers with zero context; name the person, leave a
  question open (how / what happened next). No numbers or facts unless they appear in the span.
- on_screen: 2-4 words of big on-screen text for the first seconds (different words from the spoken line)
- title: Short title under 60 characters, true to the content
TRANSCRIPT:
{listing[:14000]}
Return ONLY JSON: {{"shorts": [{{"start": 0.0, "end": 0.0, "new_first_line": "", "on_screen": "", "title": ""}}]}}"""
    raw, _ = generate(prompt, json_mode=True, temperature=0.6)
    picks = []
    for s in _json(raw).get("shorts", [])[:n]:
        dur = float(s["end"]) - float(s["start"])
        if 12 <= dur <= 56:
            s["hook_score"] = hookscore.score(s["new_first_line"])[1]
            picks.append(s)
            print(f"  short {s['start']:.0f}-{s['end']:.0f}s hook={s['hook_score']} {s['title']}")
    return picks


def _card(text, out_png):
    img = Image.new("RGB", (SW, SH), config.NAVY)
    d = ImageDraw.Draw(img)
    for y in range(SH):
        t = y / SH
        d.line([(0, y), (SW, y)], fill=tuple(int(a + (b - a) * t) for a, b in zip((34, 28, 18), (6, 6, 10))))
    font, lines = _fit_lines(d, text.upper(), lambda s: _font(s), SW - 140, 190, 90, 3)
    total = len(lines) * (font.size + 20)
    y = (SH - total) / 2 - 80
    d.rectangle([(SW - 200) / 2, y - 70, (SW + 200) / 2, y - 54], fill=config.RED)
    for i, l in enumerate(lines):
        w = d.textlength(l, font=font)
        d.text(((SW - w) / 2, y), l, font=font, fill=config.GOLD if i == len(lines) - 1 else config.WHITE,
               stroke_width=6, stroke_fill="black")
        y += font.size + 20
    sf = _font(44, head=False)
    tag = config.CHANNEL_NAME.upper()
    d.text(((SW - d.textlength(tag, font=sf)) / 2, SH - 260), tag, font=sf, fill=config.GREY)
    img.save(out_png)


def render(short, long_video: Path, work: Path, idx: int):
    sdir = work / "shorts"
    sdir.mkdir(parents=True, exist_ok=True)
    hook_wav = sdir / f"hook{idx}.wav"
    try:
        voice._gemini(short["new_first_line"], hook_wav)
    except Exception as e:
        print("  short hook tts fallback:", e)
        voice._edge_wav(short["new_first_line"], hook_wav)
    hd = voice.duration(hook_wav)
    start = float(short["start"])
    end = min(float(short["end"]), start + 58 - hd)
    card = sdir / f"card{idx}.png"
    _card(short["on_screen"] or short["title"], card)
    out = sdir / f"short{idx}.mp4"
    z = "if(lte(on,8),1.2-0.2*on/8,1+0.0006*(on-8))"
    fc = (f"[0:v]scale={SW * 2}:{SH * 2},zoompan=z='{z}':d={int(hd * config.FPS) + 1}:x='iw/2-(iw/zoom/2)':"
          f"y='ih/2-(ih/zoom/2)':s={SW}x{SH}:fps={config.FPS},setsar=1,trim=duration={hd:.3f}[iv];"
          f"[1:a]aresample=48000,aformat=channel_layouts=stereo[ia];"
          f"[2:v]split[a][b];[a]scale={SW}:{SH}:force_original_aspect_ratio=increase,crop={SW}:{SH},"
          f"boxblur=25:2,eq=brightness=-0.12[bg];[b]scale={SW}:-2[fg];"
          f"[bg][fg]overlay=(W-w)/2:(H-h)/2,fps={config.FPS},setsar=1[bv];"
          f"[2:a]aresample=48000,aformat=channel_layouts=stereo[ba];"
          f"[iv][ia][bv][ba]concat=n=2:v=1:a=1[v][a]")
    subprocess.run(["ffmpeg", "-y", "-v", "error", "-loop", "1", "-i", str(card), "-i", str(hook_wav),
                    "-ss", f"{start:.2f}", "-to", f"{end:.2f}", "-i", str(long_video),
                    "-filter_complex", fc, "-map", "[v]", "-map", "[a]", "-c:v", "libx264", "-preset", "veryfast",
                    "-crf", "21", "-pix_fmt", "yuv420p", "-c:a", "aac", "-b:a", "160k", "-movflags", "+faststart",
                    str(out)], check=True)
    thumb = sdir / f"short{idx}.jpg"
    Image.open(card).save(thumb, quality=90)
    print(f"  short{idx}: {voice.duration(out):.1f}s")
    return out, thumb
