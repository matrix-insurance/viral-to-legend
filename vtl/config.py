"""Central settings for the Viral to Legend biography documentary pipeline."""
import os
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
WORK = Path(os.environ.get("VTL_WORK", ROOT / "work"))
OUTPUT = ROOT / "output"
TOPICS_CSV = ROOT / "topics.csv"

CHANNEL_NAME = "Viral to Legend"
CHANNEL_HINTS = ("viral", "legend")  # used to pick the right YouTube channel in Zernio

# Fallback narrator (edge-tts) if Gemini TTS is out of quota.
VOICE = os.environ.get("VOICE", "en-US-AndrewMultilingualNeural")
VOICE_RATE = os.environ.get("VOICE_RATE", "+4%")

# 12-20 minute documentaries: about 2,100-2,900 narrated words at ~150-170 wpm.
MIN_WORDS = int(os.environ.get("MIN_WORDS", "2100"))
MAX_WORDS = int(os.environ.get("MAX_WORDS", "2900"))

W, H, FPS = 1920, 1080, 30
SECONDS_PER_BEAT = 5.2  # a new visual every ~5 seconds keeps a documentary moving

# Brand colors: cinematic black + gold
NAVY = "#0c0c10"      # background (name kept for shared modules)
NAVY_2 = "#16161d"
RED = "#d7263d"
GOLD = "#f5b700"
WHITE = "#ffffff"
GREY = "#a9a9b8"

# Shorts per long video and long-video release hour (US Eastern)
SHORTS_PER_VIDEO = int(os.environ.get("SHORTS_PER_VIDEO", "3"))
RELEASE_HOUR_ET = int(os.environ.get("RELEASE_HOUR_ET", "12"))
SHORT_SLOTS_ET = (9, 17)  # shorts go out at 9 AM or 5 PM US Eastern, never two in one slot
REVIEW_HOURS = int(os.environ.get("REVIEW_HOURS", "18"))  # time the owner gets to check before it goes public

FONTS_DIR = Path.home() / ".fonts"
HEAD_FONT_CANDIDATES = [
    FONTS_DIR / "Anton-Regular.ttf",
    Path("/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"),
]
BODY_FONT_CANDIDATES = [
    Path("/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"),
]

UA = {"User-Agent": "ViralToLegendBot/1.0 (YouTube documentary research; github.com/matrix-insurance/viral-to-legend)"}


def first_existing(paths):
    for p in paths:
        if Path(p).exists():
            return str(p)
    raise FileNotFoundError(f"No font found in {paths}")


def env(name, required=True):
    val = os.environ.get(name, "").strip()
    if required and not val:
        raise SystemExit(f"Missing secret/env: {name}")
    return val


# Kept for shared modules; this channel has no data charts.
FRED_SERIES = {}
