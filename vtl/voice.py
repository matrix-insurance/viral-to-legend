"""Narration: Gemini TTS storyteller voice (free tier) with edge-tts fallback.
Caption timings come from faster-whisper word timestamps on the final narration."""
import asyncio
import base64
import json
import os
import re
import subprocess
import time

import edge_tts
import numpy as np
import requests

from . import config

PAUSE = 0.45  # breathing room between sections (seconds)
GEMINI_VOICE = os.environ.get("GEMINI_VOICE") or "Charon"
TTS_MODELS = ["gemini-3.8-flash-tts", "gemini-3.1-flash-tts-preview", "gemini-3.8-flash-lite-tts"]
BASE = "https://generativelanguage.googleapis.com/v1beta"

NOTES = ("### DIRECTOR'S NOTES\n"
         "Style: cinematic documentary narrator for a motivational biography channel, like a Netflix sports or "
         "music documentary. Deep, warm, gripping American delivery with real emotion: quiet tension in the hard "
         "years, rising energy at the breakthrough, goosebumps on the big moments, inspiring lift on the life "
         "lessons. Stress names, years and numbers. Short dramatic pause before each reveal. Never flat, never "
         "robotic, never announcer-like, never over the top.\n"
         "Pace: steady and engaging, about 155 words per minute, slower on the most emotional lines.\n"
         "Read ONLY the transcript below, word for word, nothing else.\n\n#### TRANSCRIPT\n")


def duration(path):
    out = subprocess.check_output(["ffprobe", "-v", "error", "-show_entries", "format=duration",
                                   "-of", "default=nw=1:nk=1", str(path)])
    return float(out)


def scene_note(i, n, heading):
    """Per-section acting direction: the arc of a documentary, not one flat read."""
    if i == 0:
        mood = "cold open: hushed, tense, intimate, like the opening of a film; let the hook land, then lean in"
    elif i == n - 1:
        mood = "finale: warm, rising, inspiring; slow down on the three lessons, smile in the voice on the last line"
    elif i < n * 0.35:
        mood = "the early years: reflective, curious, a little nostalgic"
    elif i < n * 0.7:
        mood = "the struggle and the turning point: tension builds, short pauses before each setback and each reveal"
    else:
        mood = "the rise: energy and momentum, proud but never shouting"
    return f"Scene {i + 1} of {n}, '{heading}'. Delivery for this scene: {mood}.\n"


def _gemini(text, out_wav, note=""):
    from .script import gemini_keys
    keys = gemini_keys()
    body = {"contents": [{"parts": [{"text": NOTES.replace("#### TRANSCRIPT", note + "#### TRANSCRIPT") + text}]}],
            "generationConfig": {"responseModalities": ["AUDIO"],
                                 "speechConfig": {"voiceConfig": {"prebuiltVoiceConfig": {"voiceName": GEMINI_VOICE}}}}}
    last = None
    for attempt in range(7):
        key = keys[attempt % len(keys)]  # a quota hit on one free key moves to the next
        for model in TTS_MODELS:
            try:
                r = requests.post(f"{BASE}/models/{model}:generateContent", json=body, timeout=400,
                                  headers={"x-goog-api-key": key, "Content-Type": "application/json"})
            except requests.RequestException as e:
                last = str(e)
                continue
            if r.status_code == 200:
                try:
                    part = r.json()["candidates"][0]["content"]["parts"][0]["inlineData"]
                except (KeyError, IndexError):
                    last = f"{model}: no audio"
                    continue
                pcm = base64.b64decode(part["data"])
                mt = part.get("mimeType", "")
                rate = int(mt.split("rate=")[1].split(";")[0]) if "rate=" in mt else 24000
                subprocess.run(["ffmpeg", "-y", "-v", "error", "-f", "s16le", "-ar", str(rate), "-ac", "1", "-i", "-",
                                "-af", f"apad=pad_dur={PAUSE}", "-ar", "48000", "-ac", "2", str(out_wav)],
                               input=pcm, check=True)
                # sanity: the model must not read the notes aloud or stop early
                wpm = len(text.split()) / ((duration(out_wav) - PAUSE) / 60)
                if 110 <= wpm <= 230:
                    return model
                last = f"{model}: suspicious pace {wpm:.0f} wpm"
                print("  ", last)
                continue
            last = f"{model}: HTTP {r.status_code} {r.text[:200]}"
        wait = 65 if "429" in (last or "") else 15
        print(f"  gemini tts retry in {wait}s: {last}")
        time.sleep(wait)
    raise RuntimeError(f"Gemini TTS failed: {last}")


async def _edge(text, mp3):
    await edge_tts.Communicate(text, config.VOICE, rate=config.VOICE_RATE).save(str(mp3))


def _edge_wav(text, out_wav):
    mp3 = out_wav.with_suffix(".mp3")
    for attempt in range(5):
        try:
            asyncio.run(_edge(text, mp3))
            if duration(mp3) > 1:
                break
        except Exception as e:
            print("  edge retry", attempt, str(e)[:100])
            time.sleep(3 + attempt * 5)
    subprocess.run(["ffmpeg", "-y", "-v", "error", "-i", str(mp3), "-af", f"apad=pad_dur={PAUSE}",
                    "-ar", "48000", "-ac", "2", str(out_wav)], check=True)


_model = {}


def _whisper(wav):
    from faster_whisper import WhisperModel
    if "m" not in _model:
        _model["m"] = WhisperModel("small.en", device="cpu", compute_type="int8")
    pcm = subprocess.run(["ffmpeg", "-v", "error", "-i", str(wav), "-f", "s16le", "-ac", "1", "-ar", "16000", "-"],
                         capture_output=True, check=True).stdout
    audio = np.frombuffer(pcm, np.int16).astype(np.float32) / 32768.0
    segs, _ = _model["m"].transcribe(audio, word_timestamps=True, vad_filter=False, beam_size=5,
                                     condition_on_previous_text=False)
    return [{"start": w.start, "end": w.end, "text": w.word.strip()} for s in segs for w in (s.words or [])]


def _norm(t):
    return re.sub(r"[^a-z0-9]", "", t.lower())


def align(script_text, heard, dur):
    """Put the SCRIPT's own words (correct spelling) on whisper's timings. Words whisper missed get times
    interpolated between their matched neighbours, so captions never drift away from the voice."""
    import difflib
    toks = script_text.split()
    if not toks:
        return []
    a = [_norm(t) for t in toks]
    b = [_norm(w["text"]) for w in heard]
    times = [None] * len(toks)
    for blk in difflib.SequenceMatcher(None, a, b, autojunk=False).get_matching_blocks():
        for k in range(blk.size):
            w = heard[blk.b + k]
            times[blk.a + k] = (w["start"], w["end"])
    # virtual anchors at both ends, then fill unmatched runs between neighbours, weighted by word length
    lo = heard[0]["start"] if heard else 0.0
    hi = heard[-1]["end"] if heard and times[-1] is not None else dur
    full = [(lo, lo)] + times + [(hi, hi)]
    i = 1
    while i < len(full) - 1:
        if full[i] is not None:
            i += 1
            continue
        j = i
        while full[j] is None:
            j += 1
        t0, t1 = full[i - 1][1], full[j][0]
        t1 = max(t1, t0)
        weights = [max(1, len(toks[k - 1])) for k in range(i, j)]
        tot, acc = sum(weights), 0
        for k, wgt in zip(range(i, j), weights):
            s0 = t0 + (t1 - t0) * acc / tot
            acc += wgt
            full[k] = (s0, t0 + (t1 - t0) * acc / tot)
        i = j
    times = full[1:-1]
    matched = sum(1 for x in a if x) and len([1 for blk in difflib.SequenceMatcher(None, a, b, autojunk=False)
                                              .get_matching_blocks() for _ in range(blk.size)]) / len(a)
    print(f"  captions aligned: {matched:.0%} of script words matched the audio")
    return [{"start": s0, "end": max(e0, s0 + 0.05), "text": t} for t, (s0, e0) in zip(toks, times)]


def word_timings(sections):
    """Transcribe each section on its own (short audio = no long-file drift) and shift by its start time."""
    out = []
    for sec in sections:
        try:
            heard = _whisper(sec["audio"])
        except Exception as e:
            print("  whisper failed on a section, spreading words evenly:", str(e)[:120])
            heard = []
        for w in align(sec["narration"], heard, sec["duration"]):
            out.append({"start": w["start"] + sec["start"], "end": w["end"] + sec["start"], "text": w["text"]})
    return out


def narrate(script, work):
    vdir = work / "voice"
    vdir.mkdir(parents=True, exist_ok=True)
    engine = os.environ.get("TTS_ENGINE") or "gemini"
    offset = 0.0
    for i, sec in enumerate(script["sections"]):
        wav = vdir / f"s{i:02d}.wav"
        if not wav.exists():
            if engine == "gemini":
                try:
                    used = _gemini(sec["narration"], wav,
                                   scene_note(i, len(script["sections"]), sec.get("heading", "")))
                    print(f"  voice s{i}: gemini {used} ({GEMINI_VOICE})")
                except RuntimeError as e:
                    print("  !! falling back to edge-tts for this section:", str(e)[:200])
                    _edge_wav(sec["narration"], wav)
            else:
                _edge_wav(sec["narration"], wav)
        d = duration(wav)
        sec["audio"] = str(wav)
        sec["start"] = offset
        sec["duration"] = d
        offset += d
        print(f"  voice s{i}: {d:.1f}s")
    lst = vdir / "list.txt"
    lst.write_text("".join(f"file '{s['audio']}'\n" for s in script["sections"]))
    full = work / "narration.wav"
    subprocess.run(["ffmpeg", "-y", "-v", "error", "-f", "concat", "-safe", "0", "-i", str(lst),
                    "-c", "copy", str(full)], check=True)
    print("  aligning captions (whisper)")
    words = word_timings(script["sections"])
    (work / "words.json").write_text(json.dumps(words))
    return full, words, offset
