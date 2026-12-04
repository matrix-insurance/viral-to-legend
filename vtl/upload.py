"""Upload to YouTube through Zernio as a scheduled (private until release) video."""
import os
import time

import requests

from . import config

API = "https://zernio.com/api/v1"


def _h(json_body=True):
    h = {"Authorization": f"Bearer {config.env('ZERNIO_API_KEY')}"}
    if json_body:
        h["Content-Type"] = "application/json"
    return h


def list_accounts():
    r = requests.get(f"{API}/accounts", headers=_h(), timeout=60)
    r.raise_for_status()
    data = r.json()
    accounts = data.get("accounts", data) if isinstance(data, dict) else data
    for a in accounts:
        print(f"  zernio account: {a.get('platform')} | {a.get('displayName') or a.get('username') or a.get('name')} "
              f"| id={a.get('_id') or a.get('id')}")
    return accounts


def youtube_account_id():
    accounts = list_accounts()
    yt = [a for a in accounts if a.get("platform") == "youtube"]
    ids = {a.get("_id") or a.get("id") for a in yt}
    forced = config.env("ZERNIO_YOUTUBE_ACCOUNT_ID", required=False)
    if forced and forced in ids:
        return forced
    if forced:
        print(f"  ZERNIO_YOUTUBE_ACCOUNT_ID {forced} is not in this API key's accounts; matching by channel name")
    if not yt:
        raise SystemExit("No YouTube channel is connected to the Zernio account of this ZERNIO_API_KEY.")
    for a in yt:
        name = (a.get("displayName") or a.get("username") or a.get("name") or "").lower()
        if any(h in name for h in config.CHANNEL_HINTS):
            return a.get("_id") or a.get("id")
    names = [a.get("displayName") or a.get("username") for a in yt]
    raise SystemExit(f"No 'Viral to Legend' YouTube channel in this Zernio account (found: {names}).")


def _put(path, content_type):
    r = requests.post(f"{API}/media/presign", headers=_h(),
                      json={"filename": os.path.basename(path), "contentType": content_type}, timeout=60)
    r.raise_for_status()
    pre = r.json()
    with open(path, "rb") as f:
        up = requests.put(pre["uploadUrl"], data=f, headers={"Content-Type": content_type}, timeout=3600)
    up.raise_for_status()
    return pre["publicUrl"]


def upload(video, thumb, title, description, tags, scheduled_for=None):
    account = youtube_account_id()
    print("Uploading media to Zernio")
    video_url = _put(video, "video/mp4")
    thumb_url = _put(thumb, "image/jpeg")
    body = {
        "content": description[:5000],
        "tags": _tags(tags),
        "mediaItems": [{"type": "video", "url": video_url, "thumbnail": thumb_url}],
        "platforms": [{
            "platform": "youtube",
            "accountId": account,
            "platformSpecificData": {
                "title": title[:100],
                "visibility": os.environ.get("YT_VISIBILITY", "private"),
                "categoryId": "24",  # Entertainment
                "madeForKids": False,
                "containsSyntheticMedia": False,  # real photos + stock footage, AI narration only
            },
        }],
    }
    if scheduled_for:  # uploaded early as private, YouTube releases it publicly at this time
        body["scheduledFor"] = scheduled_for
        body["timezone"] = "America/New_York"
        body["platforms"][0]["platformSpecificData"]["visibility"] = "public"
    else:
        body["publishNow"] = True
        body["platforms"][0]["platformSpecificData"]["visibility"] = os.environ.get("YT_VISIBILITY", "public")
    r = requests.post(f"{API}/posts", headers=_h(), json=body, timeout=120)
    if r.status_code >= 300:
        raise RuntimeError(f"Zernio post failed: {r.status_code} {r.text[:500]}")
    post = r.json().get("post", r.json())
    post_id = post.get("_id") or post.get("id")
    print("Zernio post:", post_id)
    url = None
    for _ in range(15 if scheduled_for else 60):  # wait for YouTube processing
        time.sleep(20)
        try:
            g = requests.get(f"{API}/posts/{post_id}", headers=_h(), timeout=60)
        except requests.RequestException as e:  # the post exists already; a status check must never fail the run
            print("  status check error (ignored):", str(e)[:120])
            continue
        if g.status_code != 200:
            continue
        p = g.json().get("post", g.json())
        plats = p.get("platforms", [])
        url = next((x.get("platformPostUrl") for x in plats if x.get("platformPostUrl")), None)
        status = p.get("status")
        errs = [x.get("errorMessage") or x.get("error") for x in plats if x.get("status") == "failed"]
        if url or status in ("failed", "error") or any(errs):
            if errs and not url:
                raise RuntimeError(f"YouTube upload failed: {errs}")
            break
    return post_id, url


def _tags(tags):
    out, total = [], 0
    for t in tags:
        t = t.strip()[:100]
        if t and total + len(t) <= 480:
            out.append(t)
            total += len(t)
    return out


def status(post_id):
    g = requests.get(f"{API}/posts/{post_id}", headers=_h(), timeout=60)
    p = g.json().get("post", g.json())
    print("  status:", p.get("status"), "| scheduledFor:", p.get("scheduledFor"))
    for x in p.get("platforms", []):
        print("  platform:", x.get("platform"), x.get("status"), x.get("platformPostUrl"), x.get("errorMessage"))


def get_post(post_id):
    g = requests.get(f"{API}/posts/{post_id}", headers=_h(), timeout=60)
    g.raise_for_status()
    return g.json().get("post", g.json())


def delete_post(post_id):
    """Delete a draft/scheduled Zernio post (used only when it is being replaced by a new render)."""
    r = requests.delete(f"{API}/posts/{post_id}", headers=_h(), timeout=60)
    print("  deleted old Zernio post", post_id, r.status_code, r.text[:200])
    r.raise_for_status()


def pending_posts_about(person, keep=()):
    """Scheduled/draft Zernio posts that mention this person (older renders to replace)."""
    import json as _j
    out = []
    for page in range(1, 4):
        r = requests.get(f"{API}/posts", headers=_h(), params={"page": page, "limit": 50}, timeout=60)
        if r.status_code != 200:
            break
        data = r.json()
        posts = data.get("posts", data) if isinstance(data, dict) else data
        if not posts:
            break
        for p in posts:
            pid = p.get("_id") or p.get("id")
            if pid in keep or p.get("status") not in ("scheduled", "draft", "failed"):
                continue
            if person.lower() in _j.dumps(p).lower():
                out.append(pid)
    return out


def reschedule(post_id, when):
    """Move a scheduled post. when = 'now' or 'YYYY-MM-DDTHH:MM' (US Eastern)."""
    from datetime import datetime, timedelta, timezone
    if when == "now":
        body = {"scheduledFor": (datetime.now(timezone.utc) + timedelta(minutes=2)).strftime("%Y-%m-%dT%H:%M"),
                "timezone": "UTC"}
    else:
        body = {"scheduledFor": when, "timezone": "America/New_York"}
    r = requests.put(f"{API}/posts/{post_id}", headers=_h(), json=body, timeout=60)
    print("  reschedule", post_id, "->", when, r.status_code, r.text[:300])
    r.raise_for_status()
    status(post_id)


def list_posts(term=""):
    for page in range(1, 4):
        r = requests.get(f"{API}/posts", headers=_h(), params={"page": page, "limit": 50}, timeout=60)
        if r.status_code != 200:
            print("  list failed", r.status_code, r.text[:200])
            break
        data = r.json()
        posts = data.get("posts", data) if isinstance(data, dict) else data
        if not posts:
            break
        import json as _j
        for p in posts:
            if term and term.lower() not in _j.dumps(p).lower():
                continue
            urls = [x.get("platformPostUrl") for x in p.get("platforms", [])]
            vis = [(x.get("platformSpecificData") or {}).get("visibility") for x in p.get("platforms", [])]
            for u in urls:
                if u:
                    o = requests.get("https://www.youtube.com/oembed", params={"url": u, "format": "json"}, timeout=30)
                    vis.append(f"oembed={o.status_code}")
            print(f"  post {p.get('_id')} | {p.get('status')} | {p.get('scheduledFor')} | {p.get('publishedAt')} | "
                  f"{(p.get('content') or '')[:40]!r} | {urls} | {vis}")
