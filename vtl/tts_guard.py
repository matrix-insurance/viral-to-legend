"""Guards against Gemini TTS dropouts (voice suddenly missing mid-video).

Gemini TTS sometimes goes silent part-way through a long request, drops a sentence, or pads with dead air.
So each section is voiced in short chunks (whole sentences, <= MAX_WORDS), and every chunk is checked:
  * no dead air inside the speech longer than GAP seconds (ffmpeg silencedetect)
  * a sane pace for the words it was given (a dropped sentence shows up as a too-fast pace)
A chunk that fails is voiced again (up to RETRIES times); if it still fails, the whole section falls back to
the backup voice so a section never mixes two voices. Accepted chunks get long pauses trimmed to a natural
length, then they are joined with a short breath between them.
"""
import re
import subprocess
from pathlib import Path

MAX_WORDS = 110
GAP = 1.0          # seconds of silence inside speech that counts as a dropout
KEEP_PAUSE = 0.35  # longest pause kept inside a chunk after trimming
BREATH = 0.18      # silence between chunks
RETRIES = 3
MIN_WPM, MAX_WPM = 105, 225
_state = {"primary_dead": False}  # once the main voice is out of quota, don't wait on it for every section


def chunks(text, max_words=MAX_WORDS):
    """Split into chunks of whole sentences, each at most max_words (a very long sentence is split at commas)."""
    sents = re.split(r"(?<=[.!?…])\s+", text.strip())
    out, cur = [], []
    for s in sents:
        words = s.split()
        if len(words) > max_words:  # rare: break a run-on sentence at commas
            parts, part = [], []
            for w in words:
                part.append(w)
                if w.endswith((",", ";", ":")) and len(part) >= max_words // 2:
                    parts.append(" ".join(part))
                    part = []
            if part:
                parts.append(" ".join(part))
        else:
            parts = [s]
        for p in parts:
            n = len(p.split())
            if cur and sum(len(c.split()) for c in cur) + n > max_words:
                out.append(" ".join(cur))
                cur = []
            cur.append(p)
    if cur:
        out.append(" ".join(cur))
    return [c for c in out if c.strip()]


def _dur(path):
    r = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", str(path)],
                       capture_output=True, text=True)
    try:
        return float(r.stdout.strip())
    except ValueError:
        return 0.0


def speech_bounds_and_gaps(wav, gap=GAP):
    """(first_sound, last_sound, [internal silences longer than gap])."""
    r = subprocess.run(["ffmpeg", "-v", "info", "-i", str(wav), "-af", f"silencedetect=noise=-42dB:d={gap * 0.5}",
                        "-f", "null", "-"], capture_output=True, text=True)
    starts = [float(x) for x in re.findall(r"silence_start: ([\d.]+)", r.stderr)]
    ends = [float(x) for x in re.findall(r"silence_end: ([\d.]+)", r.stderr)]
    total = _dur(wav)
    sil = list(zip(starts, ends + [total] * (len(starts) - len(ends))))
    first = sil[0][1] if sil and sil[0][0] < 0.05 else 0.0
    last = sil[-1][0] if sil and sil[-1][1] >= total - 0.05 else total
    inner = [(a, b) for a, b in sil if a > first + 0.01 and b < last - 0.01 and b - a > gap]
    return first, last, inner


def check(wav, text):
    """Return None if the chunk is fine, else the reason."""
    first, last, inner = speech_bounds_and_gaps(wav)
    spoken = max(0.1, last - first)
    if inner:
        return f"{len(inner)} dropout(s), longest {max(b - a for a, b in inner):.1f}s"
    wpm = len(text.split()) / (spoken / 60)
    if not MIN_WPM <= wpm <= MAX_WPM:
        return f"pace {wpm:.0f} wpm (words missing or dead air)"
    return None


def tidy(src, dst):
    """Trim leading/trailing silence and shorten any long pause; 48 kHz stereo like the rest of the pipeline."""
    af = (f"silenceremove=start_periods=1:start_threshold=-45dB:start_silence=0.05,"
          f"silenceremove=stop_periods=-1:stop_duration={KEEP_PAUSE + 0.15}:stop_threshold=-45dB:stop_silence={KEEP_PAUSE}")
    subprocess.run(["ffmpeg", "-y", "-v", "error", "-i", str(src), "-af", af, "-ar", "48000", "-ac", "2", str(dst)],
                   check=True)


def speak_section(text, out_wav: Path, primary, backup, pause=0.45, log=print):
    """Voice one section safely. primary(text, wav) -> label (raises RuntimeError on failure);
    backup(text, wav) -> None. Returns a label describing what was used."""
    out_wav = Path(out_wav)
    tmp = out_wav.parent / (out_wav.stem + "_parts")
    tmp.mkdir(parents=True, exist_ok=True)
    parts, used = [], set()
    try:
        if _state["primary_dead"]:
            raise RuntimeError("main voice unavailable earlier in this run")
        for k, c in enumerate(chunks(text)):
            ok = None
            for attempt in range(RETRIES):
                raw = tmp / f"c{k:02d}_{attempt}.wav"
                try:
                    used.add(primary(c, raw))
                except RuntimeError:
                    _state["primary_dead"] = True
                    raise
                why = check(raw, c)
                if why is None:
                    ok = raw
                    break
                log(f"    chunk {k + 1}: {why}; voicing it again")
            if ok is None:
                raise RuntimeError(f"chunk {k + 1} kept failing the dropout check")
            clean = tmp / f"c{k:02d}.wav"
            tidy(ok, clean)
            parts.append(clean)
    except RuntimeError as e:
        log(f"  !! {e}; using the backup voice for this whole section")
        raw = tmp / "backup.wav"
        backup(text, raw)
        parts, used = [tmp / "backup_clean.wav"], {"backup voice"}
        tidy(raw, parts[0])
    # join: chunk, breath, chunk ... then the section pause
    breath = tmp / "breath.wav"
    end = tmp / "end.wav"
    for f, d in ((breath, BREATH), (end, pause)):
        subprocess.run(["ffmpeg", "-y", "-v", "error", "-f", "lavfi", "-i", "anullsrc=r=48000:cl=stereo", "-t", str(d),
                        str(f)], check=True)
    seq = []
    for i, p in enumerate(parts):
        seq += [p] if i == 0 else [breath, p]
    seq.append(end)
    lst = tmp / "list.txt"
    lst.write_text("".join(f"file '{p.resolve()}'\n" for p in seq))
    subprocess.run(["ffmpeg", "-y", "-v", "error", "-f", "concat", "-safe", "0", "-i", str(lst),
                    "-c:a", "pcm_s16le", "-ar", "48000", "-ac", "2", str(out_wav)], check=True)
    return "+".join(sorted(u for u in used if u))
