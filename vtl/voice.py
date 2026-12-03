"""Narration: Gemini TTS storyteller voice (free tier) with edge-tts fallback.
Caption timings come from faster-whisper word timestamps on the final narration."""
import asyncio
import base64
import json
import os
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


def _gemini(text, out_wav):
    from .script import gemini_keys
    keys = gemini_keys()
    body = {"contents": [{"parts": [{"text": NOTES + text}]}],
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


def word_timings(wav):
    from faster_whisper import WhisperModel
    pcm = subprocess.run(["ffmpeg", "-v", "error", "-i", str(wav), "-f", "s16le", "-ac", "1", "-ar", "16000", "-"],
                         capture_output=True, check=True).stdout
    audio = np.frombuffer(pcm, np.int16).astype(np.float32) / 32768.0
    model = WhisperModel("base.en", device="cpu", compute_type="int8")
    segs, _ = model.transcribe(audio, word_timestamps=True, vad_filter=False)
    words = []
    for s in segs:
        for w in s.words or []:
            words.append({"start": w.start, "end": w.end, "text": w.word.strip()})
    return words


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
                    used = _gemini(sec["narration"], wav)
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
    words = word_timings(full)
    (work / "words.json").write_text(json.dumps(words))
    return full, words, offset
