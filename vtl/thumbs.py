"""Click-worthy thumbnails: emotional person cutout + huge 2-3 line headline + highlight box + arrow/badge.

Spec example:
{"lines": [{"text": "FROM 0"}, {"text": "TO 750", "box": "gold"}], "badge": "NO DEBT",
 "photo": "happy woman smiling", "arrow": "up", "accent": "green"}
"""
import io
import json
import os
import re
import subprocess
from pathlib import Path

import requests
from PIL import Image, ImageDraw, ImageFilter, ImageFont

from . import config

TW, TH = 1280, 720
COLORS = {"gold": (255, 200, 0), "green": (34, 214, 99), "red": (235, 45, 58), "white": (255, 255, 255)}


def _font(size):
    return ImageFont.truetype(config.first_existing(config.HEAD_FONT_CANDIDATES), size)


def _pixabay_people(query, n=4):
    raw = config.env("PIXABAY_API_KEY")
    m = re.search(r"key=([^&\s]+)", raw)
    key = m.group(1) if m else raw
    r = requests.get("https://pixabay.com/api/", params={"key": key, "q": query, "image_type": "photo",
                                                         "category": "people", "per_page": 30,
                                                         "safesearch": "true", "min_width": 1000}, timeout=40)
    hits = r.json().get("hits", [])
    out = []
    for h in hits[:n]:
        img = requests.get(h["largeImageURL"], timeout=60).content
        out.append(Image.open(io.BytesIO(img)).convert("RGB"))
    return out


def _cutout(img):
    from rembg import new_session, remove
    global _SESSION
    try:
        _SESSION
    except NameError:
        _SESSION = new_session("isnet-general-use")
    cut = remove(img, session=_SESSION)
    bbox = cut.getbbox()
    return cut.crop(bbox) if bbox else cut


def main_subject(cut):
    """Keep only the largest connected figure of a cut-out (drops background people), cropped tight."""
    try:
        import numpy as np
        from scipy import ndimage
        a = np.array(cut)[:, :, 3] > 40
        lab, n = ndimage.label(a)
        if n > 1:
            sizes = ndimage.sum(a, lab, range(1, n + 1))
            keep = lab == (int(np.argmax(sizes)) + 1)
            arr = np.array(cut)
            arr[:, :, 3] = np.where(keep, arr[:, :, 3], 0)
            from PIL import Image
            cut = Image.fromarray(arr)
        box = cut.getbbox()
        return cut.crop(box) if box else cut
    except Exception as e:
        print("  main_subject skipped:", e)
        return cut


def _background(accent):
    bg = Image.new("RGB", (TW, TH), (10, 10, 14))
    glow = Image.new("RGB", (TW, TH), COLORS.get(accent, COLORS["gold"]))
    mask = Image.new("L", (TW, TH), 0)
    ImageDraw.Draw(mask).ellipse([TW * 0.45, -TH * 0.3, TW * 1.25, TH * 1.2], fill=110)
    mask = mask.filter(ImageFilter.GaussianBlur(160))
    d = ImageDraw.Draw(bg)
    for x in range(-TH, TW, 46):  # subtle diagonal texture
        d.line([(x, TH), (x + TH, 0)], fill=(22, 22, 28), width=2)
    return Image.composite(glow, bg, mask)


def _arrow(d, x, y, size, color, up=True):
    s = size
    if up:
        pts = [(x, y + s), (x + s * 0.35, y + s), (x + s * 0.35, y + s * 0.45), (x + s * 0.55, y + s * 0.45),
               (x + s * 0.175, y), (x - s * 0.2, y + s * 0.45), (x, y + s * 0.45)]
    else:
        pts = [(x, y), (x + s * 0.35, y), (x + s * 0.35, y + s * 0.55), (x + s * 0.55, y + s * 0.55),
               (x + s * 0.175, y + s), (x - s * 0.2, y + s * 0.55), (x, y + s * 0.55)]
    d.polygon(pts, fill=color, outline=(0, 0, 0), width=5)


def render(spec, person=None):
    accent = spec.get("accent", "gold")
    img = _background(accent)
    px = TW
    if person is not None:
        h = int(TH * 1.02)
        w = int(person.width * h / person.height)
        p = person.resize((w, h), Image.LANCZOS)
        alpha = p.split()[-1]
        outline = alpha.filter(ImageFilter.MaxFilter(17))
        shadow = alpha.filter(ImageFilter.GaussianBlur(25))
        x = max(TW - w + int(w * 0.08), 700)
        y = TH - h + 10
        img.paste((0, 0, 0), (x + 12, y + 12), shadow)
        img.paste((255, 255, 255), (x, y), outline)
        img.paste(p, (x, y), alpha)
        px = x
    d = ImageDraw.Draw(img)
    lines = spec["lines"]
    max_w = 720 if person is not None else 1150
    size = 190
    while size > 70:
        f = _font(size)
        if all(d.textlength(l["text"], font=f) <= max_w - 40 for l in lines) and len(lines) * size * 1.05 < 600:
            break
        size -= 6
    f = _font(size)
    y = (TH - len(lines) * size * 1.08) / 2 + 10
    text_right = 0
    for l in lines:
        tx = 50
        l0, t0, r0, b0 = d.textbbox((tx, y), l["text"], font=f, stroke_width=8)
        if l.get("box"):
            d.rounded_rectangle([l0 - 14, t0 - 6, r0 + 14, b0 + 6], radius=14, fill=COLORS[l["box"]])
            d.text((tx, y), l["text"], font=f, fill=(10, 10, 10))
        else:
            d.text((tx, y), l["text"], font=f, fill=COLORS.get(l.get("color", "white")),
                   stroke_width=8, stroke_fill=(0, 0, 0))
        text_right = max(text_right, r0 + 14)
        y += size * 1.08
    if spec.get("badge"):
        bf = _font(56)
        bw = d.textlength(spec["badge"], font=bf)
        d.rounded_rectangle([40, 34, 40 + bw + 44, 34 + 84], radius=12, fill=COLORS["red"], outline=(0, 0, 0), width=4)
        d.text((62, 44), spec["badge"], font=bf, fill=(255, 255, 255))
    if spec.get("arrow") and person is not None:
        gap = px - text_right
        if gap >= 120:
            size = min(200, gap - 30)
            _arrow(d, text_right + (gap - size * 0.55) / 2 + size * 0.2, 260, size,
                   COLORS.get(accent, COLORS["green"]), up=spec["arrow"] == "up")
    img = img.filter(ImageFilter.UnsharpMask(radius=2, percent=70))
    return img


def candidates(spec, outdir: Path, person_files=None):
    """One thumbnail per freely licensed photo of the documentary subject (background removed)."""
    outdir.mkdir(parents=True, exist_ok=True)
    paths = []
    people = []
    for f in person_files or []:
        try:
            people.append(_cutout(Image.open(f).convert("RGB")))
        except Exception as e:
            print("  person cutout failed:", e)
    for i, p in enumerate(people or [None]):
        path = outdir / f"thumb_{i}.jpg"
        render(spec, p).save(path, quality=92)
        paths.append(path)
    # contact sheet for quick review
    sheet = Image.new("RGB", (TW, TH * ((len(paths) + 1) // 2) // 2), (0, 0, 0))
    for i, p in enumerate(paths):
        im = Image.open(p).resize((TW // 2, TH // 2))
        sheet.paste(im, ((i % 2) * TW // 2, (i // 2) * TH // 2))
    sheet.save(outdir / "sheet.jpg", quality=85)
    return paths


def apply(post_id, thumb_path):
    from .upload import _put, _h, API
    url = _put(str(thumb_path), "image/jpeg")
    r = requests.post(f"{API}/posts/{post_id}/update-metadata", headers=_h(),
                      json={"platform": "youtube", "thumbnailUrl": url}, timeout=120)
    print("  thumbnail update:", r.status_code, r.text[:300])
    r.raise_for_status()


def run_job():
    """triggers/thumb.json: {"post_id": "...", "slug": "...", "spec": {...}, "apply": null | index}"""
    job = json.loads((config.ROOT / "triggers" / "thumb.json").read_text())
    outdir = config.ROOT / "thumbs" / job["slug"]
    files = [config.ROOT / f for f in job.get("photos", [])]
    paths = candidates(job["spec"], outdir, person_files=files)
    print("  candidates:", [p.name for p in paths])
    if job.get("apply") is not None:
        apply(job["post_id"], outdir / f"thumb_{job['apply']}.jpg")
        print("  applied thumb", job["apply"])
