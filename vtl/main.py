"""Run: python -m vtl.main [--topic "Person Name" | TREND | SAMPLES | THUMB | DIAGNOSE] [--no-upload]
Takes the newest pending trending person from topics.csv, makes the documentary + Shorts, schedules them on YouTube
through Zernio (public only after the review window), and writes a review file."""
import argparse
import json
import os
import re
from datetime import date, datetime, timedelta

from . import assemble, config, script as scriptmod, trends, upload, voice


def next_topic():
    for r in trends.read_topics():  # newest trends are at the top
        if r["status"].strip().lower() == "pending":
            return r
    raise SystemExit("No pending trending person in topics.csv. Run the TREND job first.")


def mark_topic(title, status, url=""):
    rows = trends.read_topics()
    found = False
    for r in rows:
        if r["title"].strip().lower() == title.lower():
            r.update(status=status, date=str(date.today()), youtube_url=url)
            found = True
    if not found:
        rows.insert(0, {"id": f"m{date.today():%m%d}", "title": title, "status": status, "date": str(date.today()),
                        "youtube_url": url, "added": str(date.today()), "angle": "", "why": "manual"})
    trends.write_topics(rows)


def _slots_file(name):
    f = config.ROOT / "research" / name
    f.parent.mkdir(exist_ok=True)
    return f


def release_time():
    """Next free day at RELEASE_HOUR_ET US Eastern that is at least REVIEW_HOURS away (one long video per day)."""
    from zoneinfo import ZoneInfo
    now = datetime.now(ZoneInfo("America/New_York"))
    f = _slots_file("release_dates.txt")
    taken = set(f.read_text().split()) if f.exists() else set()
    t = now.replace(hour=config.RELEASE_HOUR_ET, minute=0, second=0, microsecond=0)
    while t - now < timedelta(hours=config.REVIEW_HOURS) or t.strftime("%Y-%m-%d") in taken:
        t += timedelta(days=1)
    with open(f, "a") as fh:
        fh.write(t.strftime("%Y-%m-%d") + "\n")
    return t


def short_slot(after):
    """Next free Shorts slot (9 AM or 5 PM US Eastern) after the long video goes live."""
    f = _slots_file("short_slots.txt")
    taken = set(f.read_text().split()) if f.exists() else set()
    t = after.replace(minute=0, second=0, microsecond=0)
    while True:
        t += timedelta(hours=1)
        if t.hour in config.SHORT_SLOTS_ET and t.strftime("%Y-%m-%dT%H") not in taken:
            break
    with open(f, "a") as fh:
        fh.write(t.strftime("%Y-%m-%dT%H") + "\n")
    return t


def fmt(t):
    t = int(t)
    return f"{t // 3600}:{t % 3600 // 60:02d}:{t % 60:02d}" if t >= 3600 else f"{t // 60}:{t % 60:02d}"


def description(s):
    lines = [s["description"].strip(), "", "Chapters:"]
    for i, sec in enumerate(s["sections"]):
        lines.append(f"{fmt(0 if i == 0 else sec['start'])} {sec['heading'] if i else 'Intro'}")
    lines += ["", f"Question for you: {s.get('comment_question', '')}", "", "Sources:"]
    lines += [f"- {x}" for x in s.get("sources", [])[:12]]
    if s.get("photo_credits"):
        lines += ["", "Photo credits:"] + [f"- {c}" for c in s["photo_credits"][:10]]
    lines += ["", "Stock footage: Pixabay. Narration: AI voice. Music: original.",
              "This documentary is based on public sources listed above. It is not affiliated with or endorsed by "
              f"{s.get('person', 'the person featured')}.", ""]
    tags = s.get("hashtags") or []
    lines.append(" ".join("#" + re.sub(r"\W", "", h) for h in (tags + ["biography", "documentary", "motivation"])[:6]))
    return "\n".join(lines)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--topic", default="")
    ap.add_argument("--no-upload", action="store_true")
    a = ap.parse_args()
    cmd = a.topic.strip().upper()
    backup = os.environ.get("BACKUP_RUN") == "1"
    if cmd.startswith("TREND"):
        if backup and (config.ROOT / "research" / f"trends-{date.today()}.md").exists():
            print("Backup trend run: today's research already exists, nothing to do.")
            raise SystemExit(0)
        trends.run()
        raise SystemExit(0)
    if cmd.startswith("THUMB"):
        from . import thumbs
        thumbs.run_job()
        raise SystemExit(0)
    if cmd.startswith("SAMPLES"):
        from . import samples
        samples.run()
        raise SystemExit(0)
    if cmd.startswith("RESCHEDULE"):  # RESCHEDULE <id>=now <id>=2026-12-04T17:00 ...
        bad = 0
        for pair in a.topic.split()[1:]:
            pid, when = pair.split("=", 1)
            try:
                upload.reschedule(pid, when)
            except Exception as e:
                bad += 1
                print("  reschedule failed:", pid, str(e)[:200])
        raise SystemExit(1 if bad else 0)
    if cmd.startswith("POSTS"):
        upload.list_posts(a.topic[5:].strip())
        raise SystemExit(0)
    if cmd.startswith("STATUS"):
        upload.status(a.topic.split()[-1])
        raise SystemExit(0)
    if cmd.startswith("ACCOUNTS"):
        upload.youtube_account_id()
        raise SystemExit(0)
    if cmd.startswith("DIAGNOSE"):
        scriptmod.diagnose()
        raise SystemExit(0)

    replace_id, replace_all, now, fixed_date = None, False, False, None
    if "|" in a.topic:  # "Person Name | replace [post id] | now"
        a.topic, extra = a.topic.split("|", 1)
        m = re.search(r"replace\s+([0-9a-f]{24})", extra)
        replace_id = m.group(1) if m else None
        replace_all = "replace" in extra.lower()
        now = bool(re.search(r"\bnow\b", extra.lower()))
        md = re.search(r"date\s+(\d{4}-\d{2}-\d{2})", extra)
        fixed_date = md.group(1) if md else None
    if backup and any(config.OUTPUT.glob(f"{date.today()}-*")):
        print("Backup documentary run: today's documentary was already made, nothing to do.")
        raise SystemExit(0)
    if a.topic.strip():
        person, angle, why = a.topic.strip(), "motivational", ""
        for r in trends.read_topics():
            if r["title"].strip().lower() == person.lower():
                angle, why = r.get("angle") or angle, r.get("why", "")
    else:
        row = next_topic()
        person, angle, why = row["title"].strip(), row.get("angle") or "motivational", row.get("why", "")
    slug = re.sub(r"[^a-z0-9]+", "-", person.lower()).strip("-")[:60]
    today = str(date.today())
    work = config.WORK / slug
    work.mkdir(parents=True, exist_ok=True)
    outdir = config.OUTPUT / f"{today}-{slug}"
    outdir.mkdir(parents=True, exist_ok=True)

    sp = config.ROOT / "cache" / f"{slug}.json"  # committed, so a failed run does not redo the research + script
    sp.parent.mkdir(exist_ok=True)
    if sp.exists():
        s = json.loads(sp.read_text())
    else:
        try:
            s = scriptmod.make_script(person, today, angle, why)
        except SystemExit as e:
            mark_topic(person, "skipped-no-sources")
            raise e
        sp.write_text(json.dumps(s, indent=2))
    (work / "script.json").write_text(json.dumps(s, indent=2))

    narration, words, total = voice.narrate(s, work)
    video = work / "video.mp4"
    video, thumb = assemble.build(s, work, narration, words, video)
    sp.write_text(json.dumps(s, indent=2))  # keeps photo credits
    desc = description(s)

    short_files = []
    try:
        from . import shorts
        for i, sh in enumerate(shorts.pick(s, words)):
            f, t = shorts.render(sh, video, work, i)
            short_files.append((sh, f, t))
    except Exception as e:
        print("  shorts skipped:", e)

    post_id, url, release = None, None, None
    short_urls = []
    if not a.no_upload and os.environ.get("UPLOAD", "true").lower() == "true":
        release = None
        if replace_id and not now:
            from zoneinfo import ZoneInfo
            try:
                old = upload.get_post(replace_id)
            except Exception as e:
                print("  old post not found (already replaced?):", str(e)[:120])
                old = {}
            if old.get("status") in ("published", "publishing"):
                raise SystemExit(f"Old post {replace_id} is already {old.get('status')}; not replacing it.")
            when = old.get("scheduledFor")
            if when:
                release = datetime.fromisoformat(when.replace("Z", "+00:00")).astimezone(ZoneInfo("America/New_York"))
                print("  replacing post", replace_id, "keeping its release time", release)
        if fixed_date and not now:  # "| date 2026-12-04": release that day at RELEASE_HOUR_ET
            from zoneinfo import ZoneInfo
            release = datetime.fromisoformat(f"{fixed_date}T{config.RELEASE_HOUR_ET:02d}:00").replace(
                tzinfo=ZoneInfo("America/New_York"))
            with open(_slots_file("release_dates.txt"), "a") as fh:
                fh.write(fixed_date + "\n")
        if now:
            from zoneinfo import ZoneInfo
            release = datetime.now(ZoneInfo("America/New_York"))
        release = release or release_time()
        post_id, url = upload.upload(str(video), str(thumb), s["title"], desc, s.get("tags", []),
                                     scheduled_for=None if now else release.isoformat(timespec="minutes"))
        mark_topic(person, "published" if now else "scheduled", url or str(post_id))
        if replace_all:
            for old_id in set(([replace_id] if replace_id else []) + upload.pending_posts_about(person, keep={post_id})):
                try:
                    upload.delete_post(old_id)
                except Exception as e:
                    print("  could not delete old post", old_id, str(e)[:120])
        for i, (sh, f, t) in enumerate(short_files):
            when = None if now else short_slot(release)
            sdesc = (f"{sh['title']}\n\nFull documentary on the channel: {s['title']}\n"
                     f"#shorts #{re.sub(r'[^A-Za-z0-9]', '', person)} #motivation")
            try:
                spid, surl = upload.upload(str(f), str(t), sh["title"][:92] + " #shorts", sdesc, s.get("tags", [])[:8],
                                           scheduled_for=when.isoformat(timespec="minutes") if when else None)
                short_urls.append((sh["title"], when or release, surl or spid))
            except Exception as e:
                print("  short upload failed:", e)
        mark_topic(person, "published" if now else "scheduled", url or str(post_id))
    else:
        mark_topic(person, "rendered", "")
    for i, (sh, f, t) in enumerate(short_files):
        (outdir / f"short{i}.jpg").write_bytes(t.read_bytes())

    (outdir / "script.json").write_text(json.dumps({k: v for k, v in s.items() if k != "research"}, indent=2))
    (outdir / "research.md").write_text(s.get("research", ""))
    (outdir / "thumbnail.jpg").write_bytes(thumb.read_bytes())
    review = [f"# {s['title']}", "", f"- Person: {person} ({angle})", f"- Why trending: {why}",
              f"- Length: {fmt(total)}",
              f"- Goes PUBLIC automatically at: {release:%a %d %b %Y, %I:%M %p} US Eastern" if release
              else "- Not uploaded",
              f"- YouTube: {url or 'appears in Studio as Scheduled'}", f"- Zernio post: {post_id}",
              "", "## Shorts", *[f"- {t} -> public {w:%a %d %b %I:%M %p} ET ({u})" for t, w, u in short_urls],
              "", "## Before it goes live",
              "- Watch the first 30 seconds and spot-check facts against research.md (VERIFY list = must not appear).",
              "- Don't like it? Delete it in YouTube Studio before the release time.",
              "", "## Title (best of 10, linted)", s["title"], "",
              *[f"- {c['score']}: {c['title']}" for c in s.get("title_candidates", [])],
              "", "## Target searches", *[f"- {q}" for q in s.get("search_queries", [])],
              "", "## Description", "```", desc, "```", "", "## Script"]
    for sec in s["sections"]:
        review += [f"### [{fmt(sec['start'])}] {sec['heading']}", sec["narration"], ""]
    (outdir / "REVIEW.md").write_text("\n".join(review))
    summary = os.environ.get("GITHUB_STEP_SUMMARY")
    if summary:
        with open(summary, "a") as f:
            f.write(f"## {s['title']}\n\nLength {fmt(total)}. Release: {release} ET. {url}\n\n"
                    f"Review file: output/{outdir.name}/REVIEW.md\n")
    print("DONE", s["title"], url)


if __name__ == "__main__":
    main()
