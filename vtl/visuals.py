"""Visual beats: Wikimedia Commons photos of the person, Pixabay stock B-roll, stat and title cards."""
import hashlib
import re
import math
import subprocess
from pathlib import Path

import requests  # noqa: E402
from PIL import Image, ImageDraw, ImageFilter, ImageFont  # noqa: E402

from . import config  # noqa: E402

W, H, FPS = config.W, config.H, config.FPS
X264 = ["-c:v", "libx264", "-preset", "veryfast", "-crf", "21", "-pix_fmt", "yuv420p", "-r", str(FPS), "-an"]
FALLBACK_QUERIES = ["spotlight stage", "crowd cheering", "city night", "stadium lights", "camera flash", "sunrise road"]


class Stock:
    """Pixabay search with de-duplication across the whole video."""

    def __init__(self, cache: Path):
        self.cache = cache
        self.cache.mkdir(parents=True, exist_ok=True)
        self.used = set()
        raw = config.env("PIXABAY_API_KEY", required=False)
        m = re.search(r"key=([^&\s]+)", raw)
        self.key = m.group(1) if m else raw  # accepts a bare key or a pasted API URL
        if not self.key:
            print("  no PIXABAY_API_KEY: B-roll comes from Wikimedia Commons (free licenses, credited)")
        self._results = {}
        self.credits = []

    def _search(self, kind, query):
        k = (kind, query)
        if not self.key:
            if kind == "video":
                return []
            if k not in self._results:
                from . import sources
                try:
                    self._results[k] = [dict(id=c["file"], largeImageURL=c["url"], credit=c)
                                        for c in sources.commons_search(query)]
                except Exception as e:
                    print("  commons error", query, e)
                    self._results[k] = []
            return self._results[k]
        if k not in self._results:
            url = "https://pixabay.com/api/videos/" if kind == "video" else "https://pixabay.com/api/"
            params = {"key": self.key, "q": query[:90], "per_page": 30, "safesearch": "true"}
            if kind == "photo":
                params.update(image_type="photo", orientation="horizontal", min_width=1600)
            try:
                r = requests.get(url, params=params, timeout=40)
                r.raise_for_status()
                self._results[k] = r.json().get("hits", [])
            except Exception as e:
                print("  pixabay error", query, str(e).split(" for url")[0])
                self._results[k] = []
        return self._results[k]

    def _download(self, url, suffix):
        name = hashlib.md5(url.encode()).hexdigest() + suffix
        p = self.cache / name
        if not p.exists():
            with requests.get(url, stream=True, timeout=120, headers=config.UA) as r:
                r.raise_for_status()
                with open(p, "wb") as f:
                    for c in r.iter_content(1 << 20):
                        f.write(c)
        return p

    def get(self, query, prefer="video"):
        """Returns (path, 'video'|'photo'). Tries the query, simpler variants, then generic fallbacks."""
        words = query.split()
        variants = [query]
        if len(words) > 2:
            variants.append(" ".join(words[:2]))
        if len(words) > 1:
            variants.append(words[-1])
        variants += FALLBACK_QUERIES
        kinds = ["video", "photo"] if prefer == "video" else ["photo", "video"]
        for q in variants:
            for kind in kinds:
                for hit in self._search(kind, q):
                    hid = (kind, hit["id"])
                    if hid in self.used:
                        continue
                    if kind == "video":
                        vids = hit.get("videos", {})
                        pick = None
                        for size in ("large", "medium"):
                            v = vids.get(size) or {}
                            if v.get("url") and v.get("width", 0) >= 1280:
                                pick = v["url"]
                                break
                        if not pick or hit.get("duration", 0) < 4:
                            continue
                        self.used.add(hid)
                        try:
                            return self._download(pick, ".mp4"), "video"
                        except Exception as e:
                            print("  download failed, next:", str(e)[:120])
                            continue
                    url = hit.get("largeImageURL")
                    if url:
                        self.used.add(hid)
                        try:
                            path = self._download(url, ".jpg")
                        except Exception as e:
                            print("  download failed, next:", str(e)[:120])
                            continue
                        if hit.get("credit"):
                            c = hit["credit"]
                            self.credits.append(f"Image: {c['artist']}, {c['license']}, via Wikimedia Commons ({c['page']})")
                        return path, "photo"
        # nothing new found (rate limit or no results): reuse media already downloaded in this video
        old = sorted(self.cache.glob("*.mp4")) + sorted(self.cache.glob("*.jpg")) + \
            sorted((self.cache.parent / "people").glob("*.jpg"))
        if old:
            self._reuse = getattr(self, "_reuse", 0) + 1
            f = old[self._reuse % len(old)]
            print(f"  no new media for '{query}', reusing {f.name}")
            return f, "video" if f.suffix == ".mp4" else "photo"
        raise RuntimeError(f"No stock media found for '{query}'")


def _font(size, head=True):
    path = config.first_existing(config.HEAD_FONT_CANDIDATES if head else config.BODY_FONT_CANDIDATES)
    return ImageFont.truetype(path, size)


def _fit_lines(draw, text, font_fn, max_w, start_size, min_size=40, max_lines=3):
    size = start_size
    while size >= min_size:
        font = font_fn(size)
        words, lines, cur = text.split(), [], ""
        for w in words:
            t = (cur + " " + w).strip()
            if draw.textlength(t, font=font) <= max_w:
                cur = t
            else:
                lines.append(cur)
                cur = w
        lines.append(cur)
        if len(lines) <= max_lines and all(draw.textlength(l, font=font) <= max_w for l in lines):
            return font, lines
        size -= 6
    return font_fn(min_size), lines


def _bg():
    img = Image.new("RGB", (W, H), config.NAVY)
    d = ImageDraw.Draw(img)
    for y in range(H):  # soft vertical gradient
        t = y / H
        c = tuple(int(a + (b - a) * t) for a, b in zip((34, 28, 18), (8, 8, 12)))
        d.line([(0, y), (W, y)], fill=c)
    return img


def _draw_center(d, text, font, y_top, fill, **kw):
    """Draw text horizontally centered with its real ink box starting at y_top; returns ink bottom."""
    l, t, r, b = d.textbbox((0, 0), text, font=font, stroke_width=kw.get("stroke_width", 0))
    d.text(((W - (r - l)) / 2 - l, y_top - t), text, font=font, fill=fill, **kw)
    return y_top + (b - t)


def stat_card(beat, out_png):
    img = _bg()
    d = ImageDraw.Draw(img)
    d.rectangle([0, 0, 24, H], fill=config.RED)
    big = beat.get("big", "")
    font, _ = _fit_lines(d, big, lambda s: _font(s), W - 300, 280, 110, 1)
    lf, llines = _fit_lines(d, beat.get("label", ""), lambda s: _font(s, head=False), W - 420, 64, 40, 2)
    # measure block, keep it above the caption zone (bottom ~ 900px)
    bl, bt, br, bb = d.textbbox((0, 0), big, font=font)
    big_h = bb - bt
    line_h = [d.textbbox((0, 0), l, font=lf)[3] - d.textbbox((0, 0), l, font=lf)[1] for l in llines]
    block = big_h + 60 + sum(line_h) + 18 * (len(llines) - 1)
    y = max(90, (860 - block) / 2)
    y = _draw_center(d, big, font, y, config.GOLD, stroke_width=3, stroke_fill="#000000")
    y += 60
    for l, h in zip(llines, line_h):
        _draw_center(d, l, lf, y, config.WHITE)
        y += h + 18
    if beat.get("source"):
        sf = _font(30, head=False)
        _draw_center(d, "Source: " + beat["source"], sf, min(y + 30, 880), config.GREY)
    img.save(out_png)


def title_card(beat, out_png, number=None):
    img = _bg()
    d = ImageDraw.Draw(img)
    text = beat.get("text", "").upper()
    font, lines = _fit_lines(d, text, lambda s: _font(s), W - 360, 170, 80, 3)
    total = len(lines) * (font.size + 16)
    y = (860 - total) / 2 + 40
    bar_y = y - 50
    d.rectangle([(W - 220) / 2, bar_y, (W + 220) / 2, bar_y + 14], fill=config.RED)
    for l in lines:
        tw = d.textlength(l, font=font)
        d.text(((W - tw) / 2, y), l, font=font, fill=config.WHITE)
        y += font.size + 16
    img.save(out_png)


class People:
    """Freely licensed photos of the documentary subject (Wikimedia Commons), cycled across 'person' beats."""

    def __init__(self, name, wiki_title, cache: Path):
        from . import sources
        self.cache = cache
        self.name = name
        self.last = None
        self.photos = []
        self.used = []
        try:
            self.photos = sources.commons_photos(name, wiki_title, n=15)
        except Exception as e:
            print("  commons photos failed:", e)
        seen = {p["url"] for p in self.photos}
        self.photos += [p for p in sources.openverse_photos(name) if p["url"] not in seen]
        self.clips = sources.commons_videos(name)
        self.clip_i = 0
        self.turn = 0
        print(f"  real photos of {name}: {len(self.photos)}, real clips: {len(self.clips)}")
        self.i = 0

    def rich(self):
        """Enough real material to replace most stock footage."""
        return len(self.photos) + 3 * len(self.clips) >= 6

    def get_clip(self, dur, out_mp4):
        """A segment of a real (freely licensed) clip of the person, fitted to the frame; False if none works."""
        from . import sources
        while self.clips:
            c = self.clips[self.clip_i % len(self.clips)]
            self.clip_i += 1
            try:
                src = sources.download(c["url"], self.cache, suffix=Path(c["url"]).suffix or ".webm")
                length = float(subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of",
                                               "csv=p=0", str(src)], capture_output=True, text=True).stdout or 0)
                if length < 2:
                    raise RuntimeError("clip too short")
                start = ((self.clip_i * 7.3) % max(0.1, length - dur)) if length > dur else 0
                frames = max(1, int(round(dur * FPS)))
                vf = (f"[0:v]split[a][b];[a]scale={W}:{H}:force_original_aspect_ratio=increase,crop={W}:{H},"
                      f"boxblur=30:3,eq=brightness=-0.15[bg];[b]scale={W}:{H}:force_original_aspect_ratio=decrease[fg];"
                      f"[bg][fg]overlay=(W-w)/2:(H-h)/2,fps={FPS},setsar=1")
                subprocess.run(["ffmpeg", "-y", "-v", "error", "-ss", f"{start:.2f}", "-stream_loop", "-1", "-i", str(src),
                                "-filter_complex", vf, "-frames:v", str(frames), "-an", *X264, str(out_mp4)], check=True)
                if c not in self.used:
                    self.used.append(c)
                return True
            except Exception as e:
                print("  clip failed, dropping it:", str(e)[:120])
                self.clips.remove(c)
        return False

    def get(self):
        from . import sources
        while self.photos:
            ph = self.photos[self.i % len(self.photos)]
            self.i += 1
            try:
                path = sources.download(ph["url"], self.cache)
                self.last = ph
                if ph not in self.used:
                    self.used.append(ph)
                return path
            except Exception as e:
                print("  photo download failed:", e)
                self.photos.remove(ph)
        return None

    def credits(self):
        return [f"{'Video' if p.get('url', '').endswith(('.webm', '.ogv', '.mp4')) else 'Photo'}: {p['artist']}, "
                f"{p['license']}, via {'Wikimedia Commons' if 'wikimedia' in p.get('page', '') else p.get('source', 'Openverse').title()} "
                f"({p['page']})" for p in self.used]


def _portrait(path, frames, out_mp4):
    """Photo of the person: blurred full-frame copy behind, sharp photo centered, slow push-in."""
    vf = (f"[0:v]split[a][b];[a]scale={W}:{H}:force_original_aspect_ratio=increase,crop={W}:{H},boxblur=30:3,"
          f"eq=brightness=-0.18[bg];[b]scale=-2:{int(H * 0.92)}:force_original_aspect_ratio=decrease[fg];"
          f"[bg][fg]overlay=(W-w)/2:(H-h)/2,scale={W * 2}:{H * 2},"
          f"zoompan=z='min(zoom+0.0006,1.12)':d={frames}:x='iw/2-(iw/zoom/2)':y='ih/2-(ih/zoom/2)'"
          f":s={W}x{H}:fps={FPS},setsar=1")
    subprocess.run(["ffmpeg", "-y", "-v", "error", "-loop", "1", "-i", str(path), "-filter_complex", vf,
                    "-frames:v", str(frames), *X264, str(out_mp4)], check=True)


def render_beat(beat, dur, out_mp4: Path, stock: Stock, tmp: Path, people=None):
    """Render one beat to an exact-length 1920x1080 silent clip."""
    t = beat["type"]
    tmp.mkdir(parents=True, exist_ok=True)
    frames = max(1, int(round(dur * FPS)))
    vf_cover = f"scale={W}:{H}:force_original_aspect_ratio=increase,crop={W}:{H},setsar=1"
    from . import lemo
    seed = int(hashlib.md5(out_mp4.stem.encode()).hexdigest()[:6], 16) % 997 + 1
    chap = beat.get("chapter", "")
    if t == "stock" and people and people.rich() and (people.turn % 3 != 2):
        t = "person"  # real photos/clips of the person first; stock only for every third scene
    if t == "stock" and people:
        people.turn += 1
    if t == "person" and people:
        people.turn += 1
        if people.clips and people.turn % 3 == 0 and people.get_clip(dur, out_mp4):
            return
        path = people.get() if people else None
        if path:
            ph = people.last or {}
            credit = f"Photo: {ph.get('artist', 'Unknown')} · {ph.get('license', '')} · Wikimedia Commons"
            if people.turn % 2 == 0 and lemo.enabled() and lemo.render_clip(
                    "person", dur, out_mp4, a=people.name, c=credit, idx=chap, img=path, seed=seed):
                return
            _portrait(path, frames, out_mp4)  # full-frame slow push on the real photo
            return
        beat = {"type": "stock", "query": beat.get("query") or "spotlight stage"}
    if t == "title" and lemo.enabled() and lemo.render_clip(
            "title", dur, out_mp4, a=beat.get("text", ""), b=beat.get("sub", ""), idx=chap, seed=seed):
        return
    if t == "stat" and lemo.enabled() and lemo.render_clip(
            "stat", dur, out_mp4, a=str(beat.get("big", "")), b=beat.get("label", ""), c=beat.get("source", ""),
            idx=chap, seed=seed):
        return
    if t in ("stat", "title"):
        png = tmp / (out_mp4.stem + ".png")
        (stat_card if t == "stat" else title_card)(beat, png)
        _punch_in(png, frames, out_mp4)
        return
    try:
        path, kind = stock.get(beat.get("query", "spotlight stage"))
    except RuntimeError:
        if people and people.photos:  # no stock found: a real photo of the person instead
            return render_beat({"type": "person"}, dur, out_mp4, stock, tmp, people)
        raise
    if kind == "photo":
        _ken_burns(path, frames, out_mp4)
    else:
        subprocess.run(["ffmpeg", "-y", "-v", "error", "-stream_loop", "-1", "-i", str(path),
                        "-vf", f"{vf_cover},fps={FPS},eq=brightness=-0.03:saturation=1.05",
                        "-frames:v", str(frames), *X264, str(out_mp4)], check=True)


def _punch_in(img_path, frames, out_mp4):
    """Card 'pops' in (fast zoom-out over 8 frames) then drifts slowly: feels alive, not static."""
    z = "if(lte(on,8),1.22-0.22*on/8,1+0.0005*(on-8))"
    vf = (f"scale={W * 2}:{H * 2},zoompan=z='{z}':d={frames}:x='iw/2-(iw/zoom/2)':y='ih/2-(ih/zoom/2)'"
          f":s={W}x{H}:fps={FPS},setsar=1")
    subprocess.run(["ffmpeg", "-y", "-v", "error", "-loop", "1", "-i", str(img_path), "-vf", vf,
                    "-frames:v", str(frames), *X264, str(out_mp4)], check=True)


def _ken_burns(img_path, frames, out_mp4, zoom_speed=0.0007):
    vf = (f"scale={W * 2}:{H * 2}:force_original_aspect_ratio=increase,crop={W * 2}:{H * 2},"
          f"zoompan=z='min(zoom+{zoom_speed},1.18)':d={frames}:x='iw/2-(iw/zoom/2)':y='ih/2-(ih/zoom/2)'"
          f":s={W}x{H}:fps={FPS},setsar=1")
    subprocess.run(["ffmpeg", "-y", "-v", "error", "-loop", "1", "-i", str(img_path), "-vf", vf,
                    "-frames:v", str(frames), *X264, str(out_mp4)], check=True)


def thumbnail(script, stock: Stock, out_jpg: Path):
    try:
        path, kind = stock.get(script.get("thumbnail_query", "stadium lights"), prefer="photo")
        if kind == "video":
            frame = out_jpg.with_suffix(".frame.jpg")
            subprocess.run(["ffmpeg", "-y", "-v", "error", "-ss", "2", "-i", str(path), "-frames:v", "1", str(frame)],
                           check=True)
            path = frame
        bg = Image.open(path).convert("RGB")
    except Exception as e:
        print("  thumbnail bg fallback:", e)
        bg = _bg()
    tw, th = 1280, 720
    scale = max(tw / bg.width, th / bg.height)
    bg = bg.resize((int(bg.width * scale) + 1, int(bg.height * scale) + 1))
    left = (bg.width - tw) // 2
    top = (bg.height - th) // 2
    bg = bg.crop((left, top, left + tw, top + th))
    # darken left side for text
    shade = Image.new("L", (tw, th))
    sd = ImageDraw.Draw(shade)
    for x in range(tw):
        sd.line([(x, 0), (x, th)], fill=int(215 * max(0, 1 - x / (tw * 0.75))))
    dark = Image.new("RGB", (tw, th), (5, 12, 25))
    img = Image.composite(dark, bg, shade)
    d = ImageDraw.Draw(img)
    text = script.get("thumbnail_text", "THE RISE").upper()
    font, lines = _fit_lines(d, text, lambda s: _font(s), 700, 170, 80, 3)
    y = (th - len(lines) * (font.size + 8)) / 2 - 20
    for i, l in enumerate(lines):
        color = config.GOLD if i == len(lines) - 1 else config.WHITE
        d.text((60, y), l, font=font, fill=color, stroke_width=6, stroke_fill="black")
        y += font.size + 8
    d.rectangle([60, y + 40, 260, y + 56], fill=config.RED)
    img = img.filter(ImageFilter.UnsharpMask(radius=2, percent=60))
    img.save(out_jpg, quality=90)
    return out_jpg
