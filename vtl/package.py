"""yt-script / yt-package / yt-seo rules from github.com/Jakeschincariol/youtube-agent-skill (MIT), automated.
- hooks: 8 candidates written against the 21 formulas, scored with hookscore.py, best one opens the video
- titles: 10 candidates linted with title.py against the thumbnail words, best one wins
- SEO: first two description lines carry the 3 search queries the video should win
"""
import importlib.util
import json
from pathlib import Path

from . import config
from .script import _json, generate

VENDOR = config.ROOT / "vendor" / "yas"


def _load(name):
    spec = importlib.util.spec_from_file_location(name, VENDOR / f"{name}.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


hookscore = _load("hookscore")
title_lint = _load("title")
FORMULAS = json.loads((VENDOR / "hooks.json").read_text())


def best_hooks(topic, research):
    formulas = "\n".join(f"- {f['name']}: {f['shape']} Example: {f['example']} Fails when: {f['fails_when']}"
                         for f in FORMULAS["hooks"])
    prompt = f"""Write 8 different opening hooks (the first sentence a narrator says, 12-24 words each) for a YouTube
biography documentary about {topic} on "Viral to Legend", a channel of cinematic motivational documentaries
about people who are trending right now (audience: US, UK, Canada, Australia).
Rules: {' '.join(FORMULAS['rules'])}
Say "you" early where natural, name the person, use one concrete documented number/date ONLY if it is in the
research, leave a question the viewer cannot close (how did they do it / what happened before). Never invent facts. Use a different formula for each hook.
FORMULAS:
{formulas}
RESEARCH (only source of numbers):
{research[:6000]}
Return ONLY JSON: {{"hooks": ["...", "..."]}}"""
    raw, _ = generate(prompt, json_mode=True, temperature=0.9)
    hooks = [h.strip() for h in _json(raw)["hooks"] if h.strip()]
    ranked = []
    for h in hooks:
        parts, verdict, name, _ = hookscore.score(h)
        ranked.append({"hook": h, "verdict": verdict, "formula": name, "parts": parts})
    ranked.sort(key=lambda r: -r["verdict"])
    for r in ranked[:3]:
        print(f"  hook {r['verdict']:3d} [{r['formula']}] {r['hook']}")
    return ranked


def package(script):
    """Titles (10, linted), thumbnail words that do not repeat the title, SEO description head."""
    narration = " ".join(s["narration"] for s in script["sections"])[:5000]
    thumb_words = " ".join(l["text"] for l in script.get("thumbnail", {}).get("lines", [])) or script.get(
        "thumbnail_text", "")
    prompt = f"""You package YouTube biography documentaries for the channel "Viral to Legend" (trending people, motivational).
VIDEO TOPIC: {script['topic']}
OPENING HOOK: {script['sections'][0]['narration'][:400]}
THUMBNAIL WORDS (title must NOT repeat these words): {thumb_words}
SCRIPT (excerpt): {narration}

1. The 3 exact search queries people type into YouTube about this person (name + story/biography/how/age/net worth etc.) this video should win.
2. 10 titles. Rules: under 65 characters, the person's name in the title, a number/name/date where true,
   at most 2 ALL-CAPS words, no vague hype words (amazing, insane, secret, ultimate, best...), must not reuse the
   thumbnail words, must contain the main words of the top search query, true to the content.
3. The first 2 lines of the description: say what the video gives them in the words of those queries.
4. 10-15 tags: spellings, abbreviations and phrases people actually type (no stuffing).
Return ONLY JSON: {{"queries": ["", "", ""], "titles": ["..."], "description_head": "line 1\\nline 2", "tags": ["..."]}}"""
    raw, _ = generate(prompt, json_mode=True, temperature=0.8)
    p = _json(raw)
    scored = [title_lint.check(t, thumb_words) for t in p.get("titles", []) if t.strip()]
    q = " ".join(p.get("queries", [])).lower()
    for s in scored:  # small bonus when the title contains words of the target queries
        s["score"] += 2 * sum(1 for w in title_lint.words(s["title"]) if w in q and w not in title_lint.STOP)
    scored.sort(key=lambda s: -s["score"])
    for s in scored[:3]:
        print(f"  title {s['score']:3d} {s['title']}  issues={[k for k, _ in s['issues']]}")
    if scored:
        script["title"] = scored[0]["title"]
        script["title_candidates"] = [{"title": s["title"], "score": s["score"]} for s in scored[:5]]
    if p.get("description_head"):
        script["description"] = p["description_head"].strip() + "\n\n" + script.get("description", "")
    if p.get("tags"):
        script["tags"] = p["tags"][:15]
    script["search_queries"] = p.get("queries", [])
    return script
