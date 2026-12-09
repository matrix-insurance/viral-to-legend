"""Biography research + documentary script writing with the Gemini API (free tier friendly)."""
import json
import re
import time

import requests

from . import config

BASE = "https://generativelanguage.googleapis.com/v1beta"
_MODELS = None


def gemini_keys():
    """GEMINI_API_KEY plus optional GEMINI_API_KEY_2/_3 (separate free projects = separate quotas)."""
    import os
    keys = [os.environ.get(n, "").strip() for n in ("GEMINI_API_KEY", "GEMINI_API_KEY_2", "GEMINI_API_KEY_3")]
    keys = [k for k in keys if k]
    if not keys:
        raise SystemExit("Missing secret/env: GEMINI_API_KEY")
    return keys


_key = {"i": 0}


def _headers():
    keys = gemini_keys()
    return {"x-goog-api-key": keys[_key["i"] % len(keys)], "Content-Type": "application/json"}


def _next_key():
    """Switch to the next key after a quota error; False when every key has been tried for this call."""
    if len(gemini_keys()) < 2:
        return False
    _key["i"] += 1
    print(f"  [gemini] quota hit, switching to key #{_key['i'] % len(gemini_keys()) + 1}")
    return True


def _candidate_models():
    """Newest Pro/Flash text models first; falls back automatically on quota errors."""
    global _MODELS
    if _MODELS:
        return _MODELS
    forced = config.env("GEMINI_MODEL", required=False)
    r = requests.get(f"{BASE}/models", headers=_headers(), params={"pageSize": 200}, timeout=60)
    r.raise_for_status()
    scored = []
    bad = ("lite", "image", "tts", "live", "audio", "embedding", "computer", "robotics", "native", "learnlm", "nano")
    for m in r.json().get("models", []):
        name = m["name"].split("/")[-1]
        if "generateContent" not in m.get("supportedGenerationMethods", []):
            continue
        mm = re.match(r"gemini-(\d+(?:\.\d+)?)-(pro|flash)", name)
        if not mm or any(b in name for b in bad):
            continue
        version = float(mm.group(1))
        stable = 0 if ("preview" in name or "exp" in name) else 1
        tier = 1 if mm.group(2) == "pro" else 0
        scored.append(((version, tier, stable), name))
    scored.sort(reverse=True)
    names = [n for _, n in scored]
    _MODELS = ([forced] if forced else []) + [n for n in names if n != forced]
    if not _MODELS:
        raise SystemExit("No Gemini text model available for this key")
    print("Gemini models (in order):", _MODELS[:6])
    return _MODELS


def _call(model, body, quick):
    """One model, current key, with retries. Returns (text, sources) or (None, last_error, quota_hit)."""
    last = None
    for attempt in range(1 if quick else 3):
        try:
            r = requests.post(f"{BASE}/models/{model}:generateContent", headers=_headers(), json=body, timeout=480)
        except requests.RequestException as e:
            last = f"{model}: network/timeout {e}"
            print("  [gemini]", last[:200])
            time.sleep(10)
            continue
        if r.status_code == 200:
            data = r.json()
            cands = data.get("candidates") or []
            if not cands:
                return None, f"{model}: empty response {data}", False
            parts = cands[0].get("content", {}).get("parts", [])
            text = "".join(p.get("text", "") for p in parts).strip()
            if not text:
                return None, f"{model}: no text ({cands[0].get('finishReason')})", False
            sources = []
            for ch in cands[0].get("groundingMetadata", {}).get("groundingChunks", []) or []:
                web = ch.get("web") or {}
                if web.get("title"):
                    sources.append(web["title"])
            print(f"  [gemini] {model} ok ({len(text)} chars)")
            return (text, sorted(set(sources))), None, False
        last = f"{model}: HTTP {r.status_code} {r.text[:600]}"
        if r.status_code == 429 and ("RESOURCE_EXHAUSTED" in r.text or "limit: 0" in r.text):
            return None, last, True  # quota for this key: try the next key, do not burn retries
        if r.status_code in (500, 503) and attempt < 2:
            time.sleep(30 * (attempt + 1))
            continue
        break
    return None, last, False


def generate(prompt, search=False, json_mode=False, temperature=0.8, quick=False):
    body = {
        "contents": [{"role": "user", "parts": [{"text": prompt}]}],
        "generationConfig": {"temperature": temperature, "maxOutputTokens": 32768},
    }
    if search:
        body["tools"] = [{"google_search": {}}]
    if json_mode:
        body["generationConfig"]["responseMimeType"] = "application/json"
    last = None
    models = _candidate_models()[:2] if quick else _candidate_models()
    for model in models:
        for _ in range(len(gemini_keys())):
            res, last, quota = _call(model, body, quick)
            if res:
                return res
            if not (quota and _next_key()):
                break
        print("  [gemini] fallback:", (last or "")[:300])
    raise RuntimeError(f"All Gemini models failed. Last error: {last}")


def _json(text):
    text = text.strip()
    text = re.sub(r"^```(?:json)?|```$", "", text, flags=re.M).strip()
    start = text.find("{")
    end = text.rfind("}")
    try:
        return json.loads(text[start:end + 1])
    except json.JSONDecodeError as e:
        print("  JSON needed repair:", str(e)[:80])
        from json_repair import repair_json
        fixed = repair_json(text[start:] if start >= 0 else text, return_objects=True)
        if not isinstance(fixed, dict) or not fixed:
            raise
        return fixed


RESEARCH_PROMPT = """You are the lead biography researcher for "Viral to Legend", a YouTube channel of cinematic,
motivational documentaries about people who are trending right now. Today is {today}.

PERSON: {person}
WHY THEY ARE TRENDING (from our trend scan): {why}

SOURCE MATERIAL (the ONLY facts you may use{search_note}):
[W] = Wikipedia article ({wiki_url})
{wiki}

[N1..] = recent news headlines (outlet, date):
{news}

Write a research brief a scriptwriter can rely on. Plain text, these headings:
TRENDING NOW: what happened recently and when (dates), with tags.
CHILDHOOD AND EARLY LIFE / FAMILY BACKGROUND / CAREER BEGINNING / STRUGGLES AND FAILURES / FIRST BREAKTHROUGH /
TURNING POINT / RISE TO FAME / MAJOR ACHIEVEMENTS / CURRENT SUCCESS: short bullet facts, each ending with its
source tag, e.g. "[W]" or "[N3]". Include exact years, places, teams, films, numbers where the sources give them.
LIFE LESSONS: 3-5 lessons that follow from the documented facts (no invented quotes).
QUOTES: only quotes that appear word for word in the sources, with tag. If none, write "none".
VERIFY: anything sources disagree on or that only one weak source states. The script must not use these.
NOT FOUND: sections where the sources say nothing (e.g. "family background: not documented").
Never invent facts, numbers, quotes, relationships, feelings or private details. {minor_note}"""

SCRIPT_PROMPT = """You write long-form YouTube scripts for "Viral to Legend", a faceless channel of cinematic,
motivational biography documentaries (narrator voice + photos + B-roll). Audience: USA, UK, Canada, Australia and
worldwide. It must feel like a gripping Netflix-style mini-documentary, NOT a Wikipedia article read aloud.

PERSON: {person}
ANGLE: {angle}

RESEARCH BRIEF (only use facts from here; never use anything listed under VERIFY; never invent):
{research}

STORY RULES:
1. COLD OPEN (first section): drop the viewer into the most dramatic documented moment of the recent trending event
   or the turning point, in present tense, cinematic and visual. No greeting, no channel name, no "in this video".
2. OPEN LOOP: "But to understand how {first} got here, we have to go back..." and promise a payoff
   ("...and the moment that changed everything is not the one you think"). Pay it off later.
3. Chronological story after the cold open: childhood and early life, family (only if documented), the beginning,
   struggles and failures, first breakthrough, the turning point, rise to fame, achievements, why the world is
   talking about them right now, then life lessons. Skip any part the brief marks NOT FOUND instead of inventing it.
4. Every section opens with a hook line and ends with a bridge that makes the next one feel necessary
   ("And that is exactly when everything fell apart.").
5. Emotion through FACTS: show stakes with documented details (ages, years, places, numbers). Never invent
   thoughts, feelings, dialogue or scenes; if you set a scene, keep it to what is documented.
6. Rhythm: natural American English, contractions, short punchy fragments between longer sentences, rhetorical
   question then short answer. Talk to "you" now and then. 8th-grade words.
7. Around the middle, one natural line: "If stories like this fire you up, subscribe, because..." (one sentence).
8. ENDING: callback to the cold open, the 3 life lessons in plain words (the viewer should feel "I can do this
   too"), one specific question for the comments, and a one-line tease for the next documentary.
Never use: "In today's video", "buckle up", "let's dive in", "delve", "tapestry", "landscape", "navigate",
"game-changer", "in conclusion", "it's important to note", "little did they know", em dashes.
{minor_note}

LENGTH: {min_words}-{max_words} words of narration across 9-12 sections (section 1 = cold open + open loop,
about 130-200 words).

VISUALS: for every section give an ordered list of visual beats, about one per 13 narration words, in the order
the narration mentions them. Beat types:
  {{"type":"person","note":"which moment this photo supports"}}  (a REAL photo or clip of {first}; this is the
       main visual of the channel: use it for about half of all beats and always when the narration is about them)
  {{"type":"stock","query":"(only for places, eras and objects, never as a stand-in for the person) 2-4 word literal Pixabay VIDEO search that matches the sentence and the era/place,
       e.g. 'football stadium night', 'film set camera', 'small town street', 'crowd cheering', 'recording studio'"}}
  {{"type":"stat","big":"short number, year or record like 2019 or 73 GOALS or $500M","label":"plain-English meaning, max 9 words","source":"Wikipedia / outlet, year"}}
  {{"type":"title","text":"chapter heading, max 5 words"}}
Start every section with a title beat. A stat card every time the narration says a key year or number.
Never ask for footage of the real person in stock queries (stock libraries do not have it).

Return ONLY JSON:
{{
 "title": "YouTube title, max 70 chars, curiosity + the person's name, true to the content",
 "thumbnail_text": "2-4 punchy words, ALL CAPS",
 "thumbnail_query": "Pixabay photo search for a dramatic background that fits (e.g. 'stadium lights', 'hollywood night')",
 "thumbnail": {{"lines": [{{"text": "max 10 chars ALL CAPS"}}, {{"text": "KEY WORD", "box": "gold"}}, {{"text": "max 10 chars"}}],
               "badge": "1-2 word red tag or empty (e.g. TRENDING)", "arrow": "up|", "accent": "gold|red|green"}},
 "description": "2-3 sentence YouTube description summary (no hashtags, no links)",
 "tags": ["10-15 search tags"],
 "hashtags": ["3-5 hashtags without #"],
 "comment_question": "question for viewers",
 "sources": ["outlet or Wikipedia - what was used"],
 "sections": [ {{"heading": "short chapter name", "narration": "...", "visuals": [ ... ]}} ]
}}"""

REVIEW_PROMPT = """You are a strict documentary editor and fact-checker for the YouTube channel "Viral to Legend".
Compare the SCRIPT JSON to the RESEARCH BRIEF.
Fix in place:
- Any fact, number, date, quote, feeling, dialogue or private detail NOT supported by the brief, or listed under
  VERIFY: remove or rewrite it so it is supported.
- Section 1 must be a cinematic cold open on a documented moment plus an open loop; the last section must call back
  to it and give 3 clear life lessons, a comment question and a tease.
- Wikipedia-style or lecture-like sentences: rewrite as spoken storytelling with tension, short fragments,
  rhetorical questions and bridges between sections.
- Generic AI phrasing ("delve", "tapestry", "landscape", "navigate", "game-changer", "in today's video",
  "buckle up", "little did they know") and em dashes: rewrite.
- Total narration must be {min_words}-{max_words} words (currently {words}). Expand with specific documented
  detail from the brief or trim filler.
- Keep the same JSON structure and visual beat rules (types: person, stock, stat, title).
{minor_note}
Return ONLY the corrected JSON.

RESEARCH BRIEF:
{research}

SCRIPT JSON:
{script}"""

MINOR_NOTE = ("THIS PERSON IS UNDER 18: cover only their public sporting/professional career. No family, school, "
              "home, relationships or personal details beyond what they and major outlets have made public about "
              "their career.")


def word_count(script):
    return sum(len(s["narration"].split()) for s in script["sections"])


def gather(person):
    """Collect source material: Wikipedia article + recent news. Returns (text blocks, source list, wiki title)."""
    from . import sources
    wiki_title = sources.wiki_search(person)
    wiki_text, wiki_url = sources.wiki_article(wiki_title) if wiki_title else ("", "")
    if wiki_text:
        wiki_text = re.sub(r"\n==+ (See also|References|External links|Notes|Further reading|Filmography|"
                           r"Discography|Career statistics|Bibliography) ==+[\s\S]*?(?=\n== |\Z)", "\n", wiki_text)
    news = sources.google_news(f'"{person}"', days=30, limit=25)
    news_lines = "\n".join(f"[N{i}] {n['source']}, {n['date']}: {n['title']}" for i, n in enumerate(news, 1))
    src = ([f"Wikipedia: {wiki_url}"] if wiki_url else []) + \
          [f"{n['source']} ({n['date']}): {n['title']}" for n in news[:12]]
    return wiki_text, wiki_url, news_lines, src, wiki_title


def make_script(person, today, angle="motivational", why=""):
    minor = "MINOR" in why.upper()
    minor_note = MINOR_NOTE if minor else ""
    print("Researching:", person)
    wiki_text, wiki_url, news_lines, src, wiki_title = gather(person)
    if len(wiki_text) < 1500 and not news_lines:
        raise SystemExit(f"Not enough verified source material for {person}. Skipping.")
    rcache = config.ROOT / "cache" / (re.sub(r"[^a-z0-9]+", "-", person.lower()).strip("-")[:60] + "-research.md")
    rcache.parent.mkdir(exist_ok=True)
    base = dict(today=today, person=person, why=why or "see news", wiki=wiki_text[:45000] or "(no article)",
                wiki_url=wiki_url or "n/a", news=news_lines or "(none)", minor_note=minor_note)
    if rcache.exists():
        research, grounded = rcache.read_text(), []
        print("  using cached research brief")
    else:
        research, grounded = _research(base)
        rcache.write_text(research)
    hook_note = ""
    return _write(person, today, angle, research, grounded, src, wiki_title, minor, minor_note, hook_note)


def _research(base):
    try:
        research, grounded = generate(RESEARCH_PROMPT.format(
            search_note=", plus Google Search results from reputable outlets; tag those [S: outlet]", **base),
            search=True, temperature=0.3, quick=True)
    except RuntimeError:
        print("  Google Search grounding not available on this key. Using Wikipedia + news only.")
        research, grounded = generate(RESEARCH_PROMPT.format(search_note="", **base), temperature=0.3)
        grounded = []
    return research, grounded


def _write(person, today, angle, research, grounded, src, wiki_title, minor, minor_note, hook_note):
    try:
        from . import package
        hooks = package.best_hooks(person, research)
        if hooks:
            hook_note = ("\n\nOPENING HOOK (scored best of 8 against 21 hook formulas, formula: "
                         f"{hooks[0]['formula']}): the narration of section 1 MUST start with this exact sentence, "
                         f"then flow into the cold open:\n\"{hooks[0]['hook']}\"")
    except Exception as e:
        print("  hook step skipped:", e)
    first = person.split()[0] if len(person.split()) < 3 else person
    sp = SCRIPT_PROMPT.format(person=person, angle=angle or "motivational", research=research, first=first,
                              min_words=config.MIN_WORDS, max_words=config.MAX_WORDS, minor_note=minor_note)
    print("Writing script")
    raw, _ = generate(hook_note + "\n\n" + sp, json_mode=True, temperature=0.85)
    try:
        script = _json(raw)
    except Exception:
        print("  script JSON invalid, retrying once")
        raw, _ = generate(hook_note + "\n\n" + sp, json_mode=True, temperature=0.75)
        script = _json(raw)
    for i in range(2):
        words = word_count(script)
        print(f"Review pass {i + 1} (words={words})")
        raw, _ = generate(REVIEW_PROMPT.format(research=research, script=json.dumps(script), words=words,
                                               min_words=config.MIN_WORDS, max_words=config.MAX_WORDS,
                                               minor_note=minor_note),
                          json_mode=True, temperature=0.5)
        try:
            fixed = _json(raw)
            if len(fixed.get("sections", [])) >= len(script["sections"]) - 1 and word_count(fixed) > words * 0.7:
                script = fixed
            else:
                print("  review output looked truncated; keeping previous version")
        except Exception as e:
            print("  review output not valid JSON; keeping previous version:", str(e)[:120])
        if config.MIN_WORDS * 0.9 <= word_count(script) <= config.MAX_WORDS * 1.1:
            break
    script["topic"] = person
    script["person"] = person
    script["wiki_title"] = wiki_title
    script["minor"] = minor
    script["research"] = research
    script["grounding_sources"] = grounded
    script["sources"] = list(dict.fromkeys(script.get("sources", []) + src))[:20]
    _sanitize(script)
    try:
        from . import package
        package.package(script)
    except Exception as e:
        print("  packaging step skipped:", e)
    print("Final words:", word_count(script), "sections:", len(script["sections"]))
    return script


def _sanitize(script):
    for s in script["sections"]:
        s["narration"] = s["narration"].replace("—", ", ").replace("–", "-").strip()
        clean = [v for v in s.get("visuals", []) if v.get("type") in ("stock", "person", "stat", "title")]
        s["visuals"] = clean or [{"type": "person"}, {"type": "stock", "query": s.get("heading", "crowd cheering")}]
    script["title"] = script["title"][:100]


def diagnose():
    models = _candidate_models()
    print("MODELS:", models)
    ok = None
    for m in models:
        body = {"contents": [{"role": "user", "parts": [{"text": "Reply with the word OK."}]}]}
        try:
            r = requests.post(f"{BASE}/models/{m}:generateContent", headers=_headers(), json=body, timeout=200)
            print(f"--- {m} HTTP {r.status_code}\n{r.text[:1800]}")
            if r.status_code == 200 and not ok:
                ok = m
        except Exception as e:
            print(f"--- {m} EXC {e}")
    if ok:
        body = {"contents": [{"role": "user", "parts": [{"text": "What is today's US federal funds rate? One line."}]}],
                "tools": [{"google_search": {}}]}
        r = requests.post(f"{BASE}/models/{ok}:generateContent", headers=_headers(), json=body, timeout=200)
        print(f"--- SEARCH {ok} HTTP {r.status_code}\n{r.text[:1800]}")
