# Viral to Legend: automatic biography documentary pipeline

Sirf **abhi trending** personalities par 12–20 minute ki cinematic, motivational English documentaries aur har video se 3 Shorts. Sab kuch GitHub Actions par chalta hai: Gemini (research + script + awaaz), Wikipedia/Wikimedia Commons (facts + free-license photos), Google Trends + Google News RSS (trend scan), Pixabay (B-roll), FFmpeg (editing), Zernio (YouTube scheduling). **Claude ke credits nahi lagte.**

## Hafte ka schedule (khud chalta hai)
| Kab (Pakistan time) | Kya hota hai |
|---|---|
| Rozana 3:30 PM | **TREND research**: Wikipedia most-read + Google Trends (US, UK, CA, AU) se 10 trending log, har ek 2+ news outlets se verify, score, report `research/trends-<date>.md`. Top 2 naye log `topics.csv` ke upar. |
| Itwar, Mangal, Jumeraat, Hafta 8:30 PM | **Documentary**: queue ka sab se naya trending shakhs → research → script (hooks scored) → awaaz → video → 3 Shorts → YouTube par scheduled. |

- Long video agle din **12 PM US Eastern** (10 PM Pakistan) par public hoti hai. Is se pehle kam az kam 18 ghante aapke review ke liye hain.
- Shorts us ke baad 9 AM / 5 PM US Eastern slots par ek ek kar ke.
- 10 din se purana pending shakhs `stale` ho jata hai (sirf jo abhi trending hai).

## Review
- `output/<date>-<person>/REVIEW.md`: title, release time, description, poori script
- `research.md`: har fact ka source tag. **VERIFY** list wali koi baat video mein nahi honi chahiye.
- Video download: Actions run > Artifacts > `video` (14 din)
- Video release time tak Zernio dashboard (Scheduled posts) mein rehti hai, YouTube par tab hi jati hai. Pasand nahi? Release se pehle Zernio mein delete kar dein.

## Secrets (Settings > Secrets and variables > Actions > New repository secret)
| Secret | Kahan se |
|---|---|
| `ZERNIO_API_KEY` | Zernio dashboard > API keys |
| `GEMINI_API_KEY` | aistudio.google.com > Get API key. **Naye project mein nayi key banayein** taake American Money Crisis ka free quota alag rahe. |
| `PIXABAY_API_KEY` | pixabay.com/api/docs (wahi key jo finance channel mein hai, chal jayegi) |

Optional variables (Variables tab): `ZERNIO_YOUTUBE_ACCOUNT_ID` (agar Zernio mein ek se zyada channel hain), `GEMINI_VOICE` (default `Charon`), `VOICE` (edge-tts fallback), `GEMINI_MODEL`.

Zernio mein YouTube channel **Viral to Legend** connect hona chahiye (naam mein "viral" ya "legend" ho to pipeline khud dhoond leti hai).

## Manual chalana
- GitHub > Actions > **Viral to Legend** > Run workflow: person ka naam likhein, ya khali chhorein (queue ka agla), ya `TREND` / `SAMPLES` (awaaz ke samples) / `DIAGNOSE`.
- Ya `triggers/run.txt` ki pehli line mein naam likh kar commit karein.

## Copyright
- Person ki photos sirf Wikimedia Commons se, free licenses (CC BY, CC BY-SA, CC0, public domain), credits description mein khud lagte hain.
- B-roll Pixabay (free commercial use), music `assets/music` (original, generated).
- Match footage, movie clips, TV ya doosre YouTubers ki videos use nahi hoti.
- 18 saal se kam umar walon par sirf career-only story.

## Captions
Har section ki awaaz alag se Whisper (small.en) se suni jaati hai aur script ke apne words un timings par lagte hain, is liye captions awaaz se aage peeche nahi hote. Captions band karne hon to Settings > Secrets and variables > Actions > **Variables** > `CAPTIONS` = `off`.

## Animations (Lemo-Opuscar)
Chapter cards, number/year cards, photo beats (photo on a backlit light table with a loupe zooming on the face, catalogue labels, photo credit) and the thumbnail are drawn by `vtl/lemo/index.html` in the Lemo-Opuscar "Archive Light Table" style and rendered by the library's headless-Chrome tools (github.com/lemomo-ai/lemo-opuscar). If the toolkit fails to install, the old plain cards are used automatically. Turn off: Variables > `LEMO` = `off`.

## Voice
Gemini TTS (voice `Charon`, change with Variables > `GEMINI_VOICE`) with per-scene acting direction: hushed cold open, reflective early years, tension at the turning point, energy in the rise, warm inspiring finale.

## Real photos and clips of the person
Visuals come first from the real person: photos from Wikimedia Commons and Openverse (Flickr etc., CC BY / BY-SA / CC0 / public domain only) and real video clips from Wikimedia Commons. When there are 6+ real items, about two of every three scenes show the real person (light-table loupe, full-frame push or a real clip); stock is used only for places/eras. Every photo/clip is credited in the description. TV, match, film or other YouTubers' footage is never used (Content ID claims and copyright strikes).
