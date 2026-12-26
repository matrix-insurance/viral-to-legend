"""Free, key-less fact sources: Wikipedia, Wikimedia Commons, Google Trends RSS, Google News RSS.
Every fact the script uses has to come from here (or from Gemini's Google Search grounding when available)."""
import hashlib
import html
import re
import xml.etree.ElementTree as ET
from datetime import date, datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
from pathlib import Path
from urllib.parse import quote

import requests

from . import config

WIKI = "https://en.wikipedia.org"
COMMONS = "https://commons.wikimedia.org/w/api.php"
OK_LICENSES = ("cc by", "cc-by", "cc0", "public domain", "pd", "cc by-sa", "cc-by-sa", "attribution")


_last = {"t": 0.0}


def _get(url, **kw):
    """GET with polite pacing for Wikimedia and backoff on HTTP 429."""
    import time
    kw.setdefault("timeout", 40)
    kw.setdefault("headers", config.UA)
    wiki = "wikimedia.org" in url or "wikipedia.org" in url
    for attempt in range(4):
        if wiki:
            gap = time.time() - _last["t"]
            if gap < 1.0:
                time.sleep(1.0 - gap)
            _last["t"] = time.time()
        r = requests.get(url, **kw)
        if r.status_code == 429 and attempt < 3:
            wait = int(r.headers.get("Retry-After", "0") or 0) or 10 * (attempt + 1)
            print(f"  rate limited ({url[:60]}...), waiting {min(wait, 60)}s")
            time.sleep(min(wait, 60))
            continue
        r.raise_for_status()
        return r
    r.raise_for_status()
    return r


# ---------- trend signals ----------

def wiki_top_articles(days_back=1, limit=120):
    """Most-read English Wikipedia articles for a day (real audience interest, worldwide)."""
    d = date.today() - timedelta(days=days_back)
    url = (f"https://wikimedia.org/api/rest_v1/metrics/pageviews/top/en.wikipedia/all-access/"
           f"{d:%Y/%m/%d}")
    try:
        items = _get(url).json()["items"][0]["articles"]
    except Exception as e:
        print("  wiki top failed:", e)
        return []
    skip = ("Main_Page", "Special:", "Wikipedia:", "Portal:", "File:", "Help:", "Talk:", "Category:")
    out = []
    for a in items:
        t = a["article"]
        if t.startswith(skip) or t in ("-", "Deaths_in_2026", "Deaths_in_2027"):
            continue
        out.append({"title": t.replace("_", " "), "views": a["views"], "date": str(d)})
        if len(out) >= limit:
            break
    return out


def google_trends(geo):
    """Google Trends 'trending now' RSS for one country (US, GB, CA, AU)."""
    try:
        root = ET.fromstring(_get(f"https://trends.google.com/trending/rss?geo={geo}").content)
    except Exception as e:
        print("  trends rss failed", geo, e)
        return []
    ns = {"ht": "https://trends.google.com/trending/rss"}
    out = []
    for it in root.iter("item"):
        news = [n.findtext("ht:news_item_title", default="", namespaces=ns) for n in it.findall("ht:news_item", ns)]
        out.append({"query": it.findtext("title", ""), "traffic": it.findtext("ht:approx_traffic", "", ns),
                    "geo": geo, "news": [html.unescape(n) for n in news if n][:3]})
    return out


def _bing_news(query, days, limit):
    """Fallback when Google News rate-limits the runner."""
    try:
        root = ET.fromstring(_get(f"https://www.bing.com/news/search?q={quote(query)}&format=rss&qft=sortbydate%3d%221%22",
                                  headers={"User-Agent": "Mozilla/5.0"}).content)
    except Exception as e:
        print("  bing news failed", query, e)
        return []
    cutoff = datetime.now(timezone.utc) - timedelta(days=days)
    out = []
    for it in root.iter("item"):
        try:
            dt = parsedate_to_datetime(it.findtext("pubDate", ""))
        except Exception:
            continue
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        if dt < cutoff:
            continue
        src = ""
        for child in it:
            if child.tag.endswith("Source"):
                src = child.text or ""
        link = it.findtext("link", "")
        src = src or re.sub(r"^https?://(www\.)?([^/]+).*", r"\2", link)
        out.append({"title": html.unescape(it.findtext("title", "")), "source": src,
                    "date": dt.strftime("%Y-%m-%d"), "link": link})
        if len(out) >= limit:
            break
    return out


def google_news(query, days=10, limit=15):
    """Recent headlines about a query: title, outlet, date, link (Google News, Bing News as fallback)."""
    import time
    url = f"https://news.google.com/rss/search?q={quote(query)}+when:{days}d&hl=en-US&gl=US&ceid=US:en"
    root = None
    for wait in (0, 20):
        time.sleep(wait)
        try:
            root = ET.fromstring(_get(url, headers={"User-Agent": "Mozilla/5.0"}).content)
            break
        except Exception as e:
            print("  news rss failed", query, e)
    if root is None:
        return _bing_news(query, days, limit)
    out = []
    for it in root.iter("item"):
        src = it.find("source")
        try:
            dt = parsedate_to_datetime(it.findtext("pubDate", ""))
        except Exception:
            dt = datetime.now(timezone.utc)
        out.append({"title": html.unescape(it.findtext("title", "")), "source": src.text if src is not None else "",
                    "date": dt.strftime("%Y-%m-%d"), "link": it.findtext("link", "")})
        if len(out) >= limit:
            break
    return out


# ---------- biography facts ----------

def wiki_search(name):
    """Best matching English Wikipedia article title for a person name, or None."""
    try:
        r = _get(f"{WIKI}/w/api.php", params={"action": "query", "list": "search", "srsearch": name,
                                                 "srlimit": 3, "format": "json"})
        hits = r.json()["query"]["search"]
        return hits[0]["title"] if hits else None
    except Exception as e:
        print("  wiki search failed:", e)
        return None


def wiki_article(title, max_chars=60000):
    """Plain-text article (all sections) plus the page URL."""
    try:
        r = _get(f"{WIKI}/w/api.php", params={"action": "query", "prop": "extracts|info", "explaintext": 1,
                                                 "inprop": "url", "titles": title, "redirects": 1,
                                                 "format": "json"})
        page = next(iter(r.json()["query"]["pages"].values()))
        return page.get("extract", "")[:max_chars], page.get("fullurl", f"{WIKI}/wiki/{quote(title)}")
    except Exception as e:
        print("  wiki article failed:", e)
        return "", ""


def wiki_description(title):
    try:
        r = _get(f"{WIKI}/api/rest_v1/page/summary/{quote(title.replace(' ', '_'))}")
        j = r.json()
        return j.get("description", ""), j.get("extract", "")
    except Exception:
        return "", ""


def _strip(s):
    return re.sub(r"<[^>]+>", "", html.unescape(s or "")).strip()


def _imageinfo(t):
    r = _get(COMMONS, params={"action": "query", "titles": t, "prop": "imageinfo", "format": "json",
                              "iiprop": "url|extmetadata|size", "iiurlwidth": 1920})
    info = next(iter(r.json()["query"]["pages"].values()))["imageinfo"][0]
    meta = info.get("extmetadata", {})
    lic = _strip(meta.get("LicenseShortName", {}).get("value", ""))
    if not any(k in lic.lower() for k in OK_LICENSES) or "nc" in lic.lower().replace("-", " ").split():
        return None
    return {"file": t, "url": info.get("thumburl") or info["url"], "page": info.get("descriptionurl", ""),
            "artist": _strip(meta.get("Artist", {}).get("value", ""))[:80] or "Unknown",
            "license": lic, "width": info.get("width", 0), "height": info.get("height", 0)}


def _info_from(t, info):
    meta = info.get("extmetadata", {})
    lic = _strip(meta.get("LicenseShortName", {}).get("value", ""))
    if not any(k in lic.lower() for k in OK_LICENSES) or "nc" in lic.lower().replace("-", " ").split():
        return None
    return {"file": t, "url": info.get("thumburl") or info["url"], "page": info.get("descriptionurl", ""),
            "artist": _strip(meta.get("Artist", {}).get("value", ""))[:80] or "Unknown",
            "license": lic, "width": info.get("width", 0), "height": info.get("height", 0)}


def commons_search(query, n=6):
    """Generic B-roll photos (landscape, large, free license) when there is no Pixabay key. One API call."""
    r = _get(COMMONS, params={"action": "query", "generator": "search", "gsrsearch": f"{query} filetype:bitmap",
                              "gsrnamespace": 6, "gsrlimit": 20, "prop": "imageinfo", "format": "json",
                              "iiprop": "url|extmetadata|size", "iiurlwidth": 1920})
    pages = sorted((r.json().get("query") or {}).get("pages", {}).values(), key=lambda p: p.get("index", 99))
    out = []
    for p in pages:
        t = p.get("title", "")
        if not t.lower().endswith((".jpg", ".jpeg")) or not p.get("imageinfo"):
            continue
        c = _info_from(t, p["imageinfo"][0])
        if c and c["width"] >= 1600 and c["width"] > c.get("height", 0):
            out.append(c)
        if len(out) >= n:
            break
    return out


def commons_photos(name, wiki_title=None, n=8):
    """Freely licensed photos of a person from Wikimedia Commons with attribution data."""
    titles = []
    try:
        if wiki_title:  # images used on the person's own Wikipedia article first
            r = _get(f"{WIKI}/w/api.php", params={"action": "query", "prop": "images", "titles": wiki_title,
                                                     "imlimit": 50, "format": "json", "redirects": 1})
            page = next(iter(r.json()["query"]["pages"].values()))
            titles += [i["title"] for i in page.get("images", [])]
        r = _get(COMMONS, params={"action": "query", "list": "search", "srsearch": f'"{name}"', "srnamespace": 6,
                                  "srlimit": 30, "format": "json"})
        titles += [h["title"] for h in r.json()["query"]["search"]]
    except Exception as e:
        print("  commons search failed:", e)
    seen, out = set(), []
    last = name.split()[-1].lower()
    for t in titles:
        low = t.lower()
        if t in seen or not low.endswith((".jpg", ".jpeg", ".png")) or last not in low:
            continue
        if any(b in low for b in ("logo", "signature", "flag", "map", "icon", "crest", "kit", "badge")):
            continue
        seen.add(t)
        try:
            r = _get(COMMONS, params={"action": "query", "titles": t, "prop": "imageinfo", "format": "json",
                                      "iiprop": "url|extmetadata|size", "iiurlwidth": 1920})
            info = next(iter(r.json()["query"]["pages"].values()))["imageinfo"][0]
        except Exception:
            continue
        meta = info.get("extmetadata", {})
        lic = _strip(meta.get("LicenseShortName", {}).get("value", ""))
        if not any(k in lic.lower() for k in OK_LICENSES) or "nc" in lic.lower().split():
            continue
        if info.get("width", 0) < 500:
            continue
        out.append({"file": t, "url": info.get("thumburl") or info["url"], "page": info.get("descriptionurl", ""),
                    "artist": _strip(meta.get("Artist", {}).get("value", ""))[:80] or "Unknown",
                    "license": lic, "width": info.get("width", 0)})
        if len(out) >= n:
            break
    return out


def download(url, folder: Path, suffix=".jpg"):
    folder.mkdir(parents=True, exist_ok=True)
    p = folder / (hashlib.md5(url.encode()).hexdigest() + suffix)
    if not p.exists():
        p.write_bytes(_get(url, timeout=120).content)
    return p


def openverse_photos(name, n=20):
    """More freely licensed photos of the person (Flickr and other CC sources) through the Openverse API."""
    out = []
    last = name.split()[-1].lower()
    try:
        r = _get("https://api.openverse.org/v1/images/", params={
            "q": name, "license": "by,by-sa,cc0,pdm", "page_size": 40, "mature": "false"})
        for it in r.json().get("results", []):
            title = (it.get("title") or "") + " " + " ".join(t.get("name", "") for t in it.get("tags") or [])
            if last not in title.lower():
                continue  # must be about this person, not just a search hit
            if (it.get("width") or 0) < 600:
                continue
            lic = f"{(it.get('license') or '').upper()} {it.get('license_version') or ''}".strip()
            out.append({"file": it.get("id"), "url": it.get("url"), "page": it.get("foreign_landing_url", ""),
                        "artist": (it.get("creator") or "Unknown")[:80], "license": "CC " + lic if lic[:2] != "PD" else lic,
                        "width": it.get("width", 0), "source": it.get("source", "openverse")})
            if len(out) >= n:
                break
    except Exception as e:
        print("  openverse failed:", e)
    return out


def commons_videos(name, n=6):
    """Freely licensed video clips that show the person, from Wikimedia Commons."""
    out = []
    last = name.split()[-1].lower()
    try:
        r = _get(COMMONS, params={"action": "query", "generator": "search", "gsrsearch": f'"{name}" filetype:video',
                                  "gsrnamespace": 6, "gsrlimit": 15, "prop": "imageinfo", "format": "json",
                                  "iiprop": "url|extmetadata|size"})
        for p in (r.json().get("query") or {}).get("pages", {}).values():
            t = p.get("title", "")
            if last not in t.lower() or not p.get("imageinfo"):
                continue
            c = _info_from(t, p["imageinfo"][0])
            if c and p["imageinfo"][0].get("size", 0) < 300_000_000:
                c["url"] = p["imageinfo"][0]["url"]  # the video file itself, not a thumbnail
                out.append(c)
            if len(out) >= n:
                break
    except Exception as e:
        print("  commons videos failed:", e)
    return out


def news_topics(topics=("ENTERTAINMENT", "SPORTS", "TECHNOLOGY", "BUSINESS"), per=25):
    """Today's top headlines per Google News section (what is happening now; less death-heavy than Wikipedia)."""
    out = []
    for t in topics:
        try:
            root = ET.fromstring(_get(f"https://news.google.com/rss/headlines/section/topic/{t}?hl=en-US&gl=US&ceid=US:en",
                                      headers={"User-Agent": "Mozilla/5.0"}).content)
            for it in list(root.iter("item"))[:per]:
                out.append({"section": t.lower(), "title": html.unescape(it.findtext("title", ""))})
        except Exception as e:
            print("  news section failed", t, e)
    return out
