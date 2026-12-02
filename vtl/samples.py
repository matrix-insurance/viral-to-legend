"""Voice samples so the owner can pick a narrator. Trigger with 'SAMPLES' in triggers/run.txt."""
import asyncio
import base64
import subprocess
from pathlib import Path

import edge_tts
import requests

from . import config
from .script import BASE, _headers

TEXT = ("Toronto, September. The lights go down in a theater full of strangers. On screen is a horror movie made "
        "in twenty days, for less than a million dollars, by a kid who learned filmmaking on YouTube. "
        "Nobody in that room knows his name yet. In a few months, everybody will. "
        "But to understand how he got here, we have to go back to Alabama, to a teenager with a camera and no "
        "connections at all. And the moment that changed everything is not the one you think.")

STYLE = ("### DIRECTOR'S NOTES\n"
         "Style: cinematic biography documentary narrator. Deep, warm, gripping, "
         "conversational American English, like telling a friend a story they need to hear. Punch key words and "
         "numbers, short natural pauses before reveals. Never robotic, never announcer-like.\n"
         "Pace: brisk and engaging, about 165 words per minute. Do not drag.\n"
         "Read ONLY the transcript below, nothing else.\n\n#### TRANSCRIPT\n")

GEMINI_VOICES = ["Charon", "Orus", "Fenrir", "Iapetus", "Puck", "Algenib"]
EDGE_VOICES = [("en-US-AndrewMultilingualNeural", "+12%"), ("en-US-BrianMultilingualNeural", "+10%"),
               ("en-US-ChristopherNeural", "+10%"), ("en-US-SteffanNeural", "+10%")]


def tts_models():
    r = requests.get(f"{BASE}/models", headers=_headers(), params={"pageSize": 200}, timeout=60)
    names = [m["name"].split("/")[-1] for m in r.json().get("models", [])]
    return sorted([n for n in names if "tts" in n], reverse=True)


def gemini_tts(model, voice, text, out_mp3):
    body = {"contents": [{"parts": [{"text": STYLE + text}]}],
            "generationConfig": {"responseModalities": ["AUDIO"],
                                 "speechConfig": {"voiceConfig": {"prebuiltVoiceConfig": {"voiceName": voice}}}}}
    r = requests.post(f"{BASE}/models/{model}:generateContent", headers=_headers(), json=body, timeout=300)
    if r.status_code != 200:
        return f"HTTP {r.status_code} {r.text[:400]}"
    part = r.json()["candidates"][0]["content"]["parts"][0]["inlineData"]
    pcm = base64.b64decode(part["data"])
    rate = 24000
    mt = part.get("mimeType", "")
    if "rate=" in mt:
        rate = int(mt.split("rate=")[1].split(";")[0])
    subprocess.run(["ffmpeg", "-y", "-v", "error", "-f", "s16le", "-ar", str(rate), "-ac", "1", "-i", "-",
                    "-b:a", "128k", str(out_mp3)], input=pcm, check=True)
    return "ok"


async def _edge(voice, rate, out):
    await edge_tts.Communicate(TEXT, voice, rate=rate).save(str(out))


def run():
    out = config.ROOT / "samples"
    out.mkdir(exist_ok=True)
    models = tts_models()
    print("TTS models:", models)
    for v in GEMINI_VOICES:
        for m in models[:3]:
            res = gemini_tts(m, v, TEXT, out / f"gemini_{v}.mp3")
            print("gemini", m, v, res[:300])
            if res == "ok":
                break
    try:
        from faster_whisper import WhisperModel
        wm = WhisperModel("base.en", device="cpu", compute_type="int8")
        for f in sorted(out.glob("gemini_*.mp3")):
            segs, info = wm.transcribe(str(f))
            text = " ".join(x.text.strip() for x in segs)
            print("CHECK", f.name, f"{info.duration:.1f}s", round(len(text.split()) / info.duration * 60), "wpm |", text[:160])
    except Exception as e:
        print("whisper check failed", e)
    return
    for v, rate in EDGE_VOICES:
        try:
            asyncio.run(_edge(v, rate, out / f"edge_{v.split('-')[2]}.mp3"))
            print("edge", v, "ok")
        except Exception as e:
            print("edge", v, e)
