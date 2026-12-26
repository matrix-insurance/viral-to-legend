"""Daily trend research: find 10 genuinely trending personalities, verify each with recent news from 2+ outlets,
score them, write research/trends-<date>.md and put the best new ones at the front of topics.csv."""
import csv
import json
import re
from datetime import date, timedelta

import requests

from . import config, sources
from .script import _json, generate

GEOS = ("US", "GB", "CA", "AU")
NEW_PER_DAY = 2          # new people added to the queue per day
STALE_DAYS = 5          # pending topics older than this are dropped (we only cover what is trending now)

PICK_PROMPT = """You are the trend researcher for "Viral to Legend", an English YouTube channel that makes cinematic,
motivational biography documentaries ONLY about people who are trending right now (worldwide audience: USA, UK,
Canada, Australia). Today is {today}.

TREND SIGNALS
Most-read Wikipedia articles (last 2 days, views):
{wiki}

Google Trends "trending now" (country: query [traffic] -> headlines):
{trends}

Top news headlines right now (section: headline):
{news}

Pick up to 15 PEOPLE (not teams, films, events or companies) who appear in these signals.
Any category: footballers, cricketers, other athletes, TikTokers, YouTubers, Instagram influencers, streamers,
actors, singers, entrepreneurs, other viral personalities.
ONLY people who are ACTIVE NOW and whose best years are now or ahead: athletes playing today, creators,
streamers and influencers posting today, actors/singers/entrepreneurs with a hit, record, launch, award, transfer,
viral moment or big release in the last few days. Young and rising beats old and famous.
EXCLUDE: deaths, obituaries, tributes, memorials and death anniversaries (we never make these); retired people or
anyone whose fame is mainly from before 2010 unless they have a brand-new project that is the news; active
politicians and election candidates; anyone whose news is a crime, trial, arrest, abuse or scandal; fictional
characters.
For each person say why they trend, using ONLY what the signals show (if unclear, say "unclear").
Return ONLY JSON:
{{"people": [{{"name": "full name as on Wikipedia", "category": "...", "why": "one line from the signals",
  "event": "the recent event in a few words", "story_arc": 1-10 (how strong is the struggle-to-success life story),
  "angle": "motivational|comeback|breakout", "minor": true/false (under 18?),
  "born": year or null, "active_now": true/false,
  "title_idea": "documentary title under 70 chars"}}]}}"""


def _youtube_competition(name):
    """Rough count of existing biography/documentary videos about this person (first results page)."""
    try:
        r = requests.get("https://www.youtube.com/results", params={"search_query": f"{name} biography story"},
                         headers={"User-Agent": "Mozilla/5.0", "Accept-Language": "en-US"},
                         cookies={"CONSENT": "YES+1"}, timeout=40)
        titles = re.findall(r'"title":\{"runs":\[\{"text":"([^"]{5,140})"', r.text)
        last = name.split()[-1].lower()
        hits = [t for t in titles if last in t.lower() and re.search(
            r"biograph|story|documentar|life|rise|how .* became|journey|who is", t, re.I)]
        return len(set(hits))
    except Exception as e:
        print("  competition check failed:", e)
        return None


def _level(n):
    if n is None:
        return "unknown"
    return "low" if n <= 3 else "medium" if n <= 8 else "high"


def collect_signals():
    wiki = sources.wiki_top_articles(1) + sources.wiki_top_articles(2)
    best = {}
    for a in wiki:
        best[a["title"]] = max(best.get(a["title"], 0), a["views"])
    wiki_lines = "\n".join(f"- {t} ({v:,})" for t, v in sorted(best.items(), key=lambda x: -x[1])[:120])
    trends = []
    for g in GEOS:
        trends += sources.google_trends(g)
    trend_lines = "\n".join(f"- {t['geo']}: {t['query']} [{t['traffic']}] -> {' | '.join(t['news'])}"
                            for t in trends[:160])
    news_lines = "\n".join(f"- {n['section']}: {n['title']}" for n in sources.news_topics())
    return best, trends, wiki_lines, trend_lines, news_lines


def run():
    today = date.today()
    best, trends, wiki_lines, trend_lines, news_lines = collect_signals()
    if not best and not trends:
        raise SystemExit("No trend signals could be loaded today.")
    prompt = PICK_PROMPT.format(today=today, wiki=wiki_lines or "(none)", trends=trend_lines or "(none)",
                                news=news_lines or "(none)")
    raw, _ = generate(prompt, json_mode=True, temperature=0.3)
    people = _json(raw).get("people", [])
    print(f"  trends: {len(people)} candidates from Gemini")

    scored = []
    for p in people:
        name = p.get("name", "").strip()
        if not name:
            continue
        news = sources.google_news(f'"{name}"', days=7)
        outlets = sorted({n["source"] for n in news if n["source"]})
        if len(outlets) < 2:
            print(f"  skip {name}: only {len(outlets)} outlet(s) in the last 7 days")
            continue
        wiki_title = sources.wiki_search(name)
        views = max([v for t, v in best.items() if t.lower() == (wiki_title or name).lower()] or [0])
        traffic = 0
        for t in trends:
            if name.split()[-1].lower() in t["query"].lower():
                m = re.match(r"([\d,]+)", t["traffic"].replace("+", ""))
                traffic = max(traffic, int(m.group(1).replace(",", "")) if m else 0)
        recent = sum(1 for n in news if n["date"] >= str(today - timedelta(days=3)))
        comp = _youtube_competition(name)
        spike = min(100, views / 3000 + traffic / 2000)
        recency = min(100, recent * 12)
        arc = min(10, max(1, int(p.get("story_arc", 5)))) * 10
        low_comp = {None: 50}.get(comp, max(0, 100 - comp * 9))
        verify = min(100, len(outlets) * 12 + (30 if wiki_title else 0))
        score = round(0.30 * spike + 0.20 * recency + 0.20 * arc + 0.15 * low_comp + 0.15 * verify)
        scored.append(dict(p, name=name, wiki=wiki_title, views=views, traffic=traffic, outlets=outlets,
                           news=news[:6], competition=_level(comp), competition_n=comp, score=score))
    scored = _explain(scored)
    scored.sort(key=lambda x: -x["score"])
    top = scored[:10]
    _report(today, top)
    _queue(today, top)
    return top


WHY_PROMPT = """For each person below you get their news headlines from the last 7 days.
Say WHY they are trending, using ONLY these headlines. Return ONLY JSON:
{{"people": [{{"name": "...", "why": "one factual line from the headlines, with the date",
  "event": "few words", "angle": "motivational|comeback|breakout", "born": year or null,
  "active_now": true/false, "skip": true/false, "skip_reason": "..."}}]}}
skip = true if: the headlines do not explain the trend; the person died or the news is a tribute, obituary,
memorial or death anniversary; the person is retired or not active now; their fame is mainly from before 2010 and
the news is not a brand-new project of theirs; or the news is a crime, arrest, trial, abuse, scandal or politics.

{people}"""


def _explain(scored):
    """Replace 'unclear' trend reasons with reasons read from each person's own recent headlines."""
    if not scored:
        return scored
    block = "\n\n".join(f"{p['name']}:\n" + "\n".join(f"- {n['source']} ({n['date']}): {n['title']}"
                                                         for n in p["news"]) for p in scored)
    try:
        raw, _ = generate(WHY_PROMPT.format(people=block), json_mode=True, temperature=0.2)
        info = {x["name"].lower(): x for x in _json(raw).get("people", [])}
    except Exception as e:
        print("  why-step failed, dropping unexplained people:", e)
        info = {}
    out = []
    for p in scored:
        x = info.get(p["name"].lower())
        if x and (x.get("active_now") is False or re.search(r"\b(died|death|dies|obituary|tribute|passed away|"
                                                             r"funeral|memorial|anniversary of)\b", x.get("why", ""), re.I)):
            x["skip"], x["skip_reason"] = True, "not active now / death or tribute news"
        if not x or x.get("skip") or "unclear" in x.get("why", "").lower():
            print(f"  skip {p['name']}: {(x or {}).get('skip_reason', 'trend reason not found in headlines')}")
            continue
        p.update(why=x["why"], event=x.get("event", p.get("event", "")), angle=x.get("angle", p.get("angle")),
                 born=x.get("born") or p.get("born"))
        try:  # younger and rising first: -1 point per year over 35, up to -25
            p["score"] = p["score"] - min(25, max(0, date.today().year - int(p["born"]) - 35))
        except (TypeError, ValueError):
            pass
        out.append(p)
    return out


def _report(today, top):
    lines = [f"# Trending personalities, {today}", "",
             "Score = 30% search spike + 20% recency + 20% story arc + 15% low competition + 15% verifiability.",
             "Only people confirmed by 2+ news outlets in the last 7 days are listed.", "",
             "| # | Name | Category | Why trending | Competition | Story arc | Score |",
             "|---|---|---|---|---|---|---|"]
    for i, p in enumerate(top, 1):
        lines.append(f"| {i} | {p['name']} | {p.get('category', '')} | {p.get('why', '')} | {p['competition']} | "
                     f"{p.get('story_arc', '')}/10 | {p['score']} |")
    for i, p in enumerate(top, 1):
        lines += ["", f"## {i}. {p['name']} ({p.get('category', '')})",
                  f"- Why trending: {p.get('why', '')}",
                  f"- Recent event: {p.get('event', '')}",
                  f"- Audience interest: Wikipedia {p['views']:,} views/day, Google Trends {p['traffic'] or 'n/a'}",
                  f"- Competition: {p['competition']} ({p['competition_n']} existing biography-style videos found)",
                  f"- Biography potential: {p.get('story_arc', '')}/10, angle: {p.get('angle', '')}"
                  + (" | MINOR: career-only story" if p.get("minor") else ""),
                  f"- Suggested title: {p.get('title_idea', '')}",
                  "- Sources:"]
        lines += [f"  - {n['source']} ({n['date']}): {n['title']}" for n in p["news"]]
        if p.get("wiki"):
            lines.append(f"  - Wikipedia: https://en.wikipedia.org/wiki/{p['wiki'].replace(' ', '_')}")
    out = config.ROOT / "research" / f"trends-{today}.md"
    out.parent.mkdir(exist_ok=True)
    out.write_text("\n".join(lines) + "\n")
    print("  trends report:", out.name)


FIELDS = ["id", "title", "status", "date", "youtube_url", "added", "angle", "why"]


def read_topics():
    if not config.TOPICS_CSV.exists():
        return []
    rows = list(csv.DictReader(open(config.TOPICS_CSV, encoding="utf-8")))
    for r in rows:
        for f in FIELDS:
            r.setdefault(f, "")
    return rows


def write_topics(rows):
    with open(config.TOPICS_CSV, "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=FIELDS, extrasaction="ignore")
        w.writeheader()
        w.writerows(rows)


def _queue(today, top):
    rows = read_topics()
    done = {r["title"].lower() for r in rows}
    for r in rows:  # trend-only channel: old pending people are no longer trending
        if r["status"] == "pending" and r["added"] and r["added"] < str(today - timedelta(days=STALE_DAYS)):
            r["status"] = "stale"
    new = []
    for p in top:
        if p["name"].lower() in done or p["score"] < 35:
            continue
        new.append({"id": f"t{today:%m%d}-{len(new) + 1}", "title": p["name"], "status": "pending", "date": "",
                    "youtube_url": "", "added": str(today), "angle": p.get("angle", ""),
                    "why": (p.get("why", "") + (" [MINOR: career only]" if p.get("minor") else ""))[:200]})
        if len(new) >= NEW_PER_DAY:
            break
    write_topics(new + rows)
    print("  queued:", [n["title"] for n in new])
