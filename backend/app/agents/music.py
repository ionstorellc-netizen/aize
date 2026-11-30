"""Automatic background music: picks the best-fitting track for every video.

Only copyright-safe music is used:
  * tracks you put in Library -> Music (royalty-free downloads, e.g. Pixabay Music or the YouTube Audio Library),
  * otherwise music the studio composes itself (no copyright owner).
Trending songs from TikTok / Instagram / Douyin are never downloaded: add those inside the app when you post.

How a track is chosen (no Claude call, costs nothing):
  1. the mood the video needs, from the editing reference's pace, the category and the script's words;
  2. each track's mood and tempo (from its tags/name, else measured from the audio once and remembered);
  3. score = mood match + tempo fit + long enough for the video, minus tracks used in the last few videos.
"""
import random
import subprocess

import numpy as np

from ..config import FFMPEG, MUSIC_DIR
from ..db import Asset, SessionLocal
from ..store import get_setting, set_setting

MOODS = ("energetic", "upbeat", "chill", "emotional", "dramatic", "chinese")
MOOD_LABEL = {"energetic": "energetic", "upbeat": "upbeat / positive", "chill": "calm / chill",
              "emotional": "emotional / inspiring", "dramatic": "dramatic / suspense", "chinese": "Chinese / Asian"}
MOOD_WORDS = {
    "energetic": ("energetic", "energy", "hype", "edm", "trap", "phonk", "workout", "power", "fast", "drive", "action", "sport", "rock", "bass"),
    "upbeat": ("upbeat", "happy", "fun", "positive", "pop", "corporate", "business", "bright", "summer", "uplift", "motivat", "success", "vlog", "funk"),
    "chill": ("chill", "lofi", "lo-fi", "calm", "relax", "ambient", "soft", "acoustic", "cafe", "jazz", "smooth", "travel", "morning"),
    "emotional": ("emotional", "inspir", "piano", "cinematic", "hope", "sad", "story", "heart", "dream", "epic"),
    "dramatic": ("dramatic", "suspense", "tension", "dark", "mystery", "thriller", "intense", "trailer"),
    "chinese": ("chinese", "china", "asian", "oriental", "guzheng", "erhu", "pipa", "dizi", "kungfu", "kung fu", "zen", "beijing", "shanghai"),
}
# words in the script that tell us what the video feels like
SCRIPT_MOOD = {
    "emotional": ("story", "struggle", "dream", "lost", "failed", "life changed", "mother", "father", "never give up", "journey", "kahani", "sapna", "故事", "梦想"),
    "dramatic": ("scam", "secret", "warning", "mistake", "truth", "exposed", "danger", "fraud", "dhoka", "galti", "骗", "秘密", "千万别"),
    "energetic": ("fast", "profit", "million", "viral", "hack", "instantly", "explode", "crazy", "insane", "jaldi", "赚钱", "爆"),
}
# generated fallback beds (studio-made, tempo per mood)
GEN_BPM = {"energetic": 126, "upbeat": 112, "chill": 88, "emotional": 76, "dramatic": 96, "chinese": 92}


# ------------------------------------------------------------------ track analysis
def _decode(path, seconds=60, sr=11025):
    cmd = [FFMPEG, "-v", "error", "-t", str(seconds), "-i", str(path), "-ac", "1", "-ar", str(sr), "-f", "f32le", "-"]
    out = subprocess.run(cmd, capture_output=True, timeout=120).stdout
    return np.frombuffer(out, dtype=np.float32), sr


def measure(path):
    """Tempo (BPM) and energy of a music file, from the audio itself."""
    try:
        x, sr = _decode(path)
    except Exception:
        return {}
    if len(x) < sr * 4:
        return {}
    hop = 256
    frames = len(x) // hop
    e = np.sqrt(np.mean(x[: frames * hop].reshape(frames, hop) ** 2, axis=1) + 1e-12)
    onset = np.maximum(0, np.diff(np.log(e)))
    onset -= onset.mean()
    ac = np.correlate(onset, onset, mode="full")[len(onset) - 1:]
    fps = sr / hop
    lo, hi = int(fps * 60 / 180), int(fps * 60 / 60)
    if hi >= len(ac):
        return {}
    lag = lo + int(np.argmax(ac[lo:hi]))
    bpm = 60 * fps / lag
    while bpm < 70:
        bpm *= 2
    while bpm > 170:
        bpm /= 2
    rms_db = float(20 * np.log10(np.sqrt(np.mean(x ** 2)) + 1e-9))
    busy = float(np.mean(onset > onset.std()))  # how often the music "hits"
    return {"bpm": round(float(bpm)), "rms_db": round(rms_db, 1), "busy": round(busy, 3)}


def mood_from_words(text):
    low = (text or "").lower()
    for m in ("chinese", "dramatic", "emotional", "chill", "energetic", "upbeat"):
        if any(w in low for w in MOOD_WORDS[m]):
            return m
    return None


def mood_from_measure(m):
    bpm, busy = m.get("bpm") or 100, m.get("busy") or 0.05
    if bpm >= 120:
        return "energetic"
    if bpm >= 100:
        return "upbeat"
    if bpm < 82 and busy < 0.035:
        return "emotional"
    return "chill"


def track_info(a: Asset, s=None):
    """Mood and tempo of a library track; measured once and saved on the track."""
    meta = dict(a.meta or {})
    tag_mood = next((t for t in (a.tags or []) if t in MOODS), None)
    if "bpm" not in meta and "measured" not in meta:
        meta.update(measure(a.path))
        meta["measured"] = True
    mood = tag_mood or mood_from_words(f"{a.name} {' '.join(a.tags or [])}") or mood_from_measure(meta)
    meta["mood"] = mood
    if s is not None and meta != (a.meta or {}):
        a.meta = meta
    return {"id": a.id, "path": a.path, "name": a.name, "mood": mood, "bpm": meta.get("bpm"),
            "duration": a.duration or 0, "license": a.license or ""}


# ------------------------------------------------------------------ what the video needs
def wanted_mood(category="", script_text="", style=None, language=""):
    """Main mood + a second-best mood + target tempo for this video."""
    cat = (category or "").lower()
    pace = ((style or {}).get("pacing") or {}).get("visual_change_every_s") or [2, 4]
    fast = (pace[0] + pace[-1]) / 2 <= 2.0
    slow = (pace[0] + pace[-1]) / 2 >= 5.0
    low = (script_text or "").lower()
    script_mood = next((m for m, ws in SCRIPT_MOOD.items() if any(w in low for w in ws)), None)
    if "food" in cat or "travel" in cat or "china life" in cat:
        main, second = ("chinese", "chill") if not fast else ("upbeat", "chinese")
    elif "china" in cat or "sourcing" in cat or "buying" in cat:
        main, second = "upbeat", "chinese"
    elif "case stud" in cat or "news" in cat:
        main, second = "dramatic", "upbeat"
    elif "tutorial" in cat:
        main, second = "chill", "upbeat"
    else:  # Amazon, Shopify, product hunting, AI automation, own uploads with no category
        main, second = ("energetic", "upbeat") if fast else ("upbeat", "energetic")
    if script_mood and script_mood != main:
        main, second = script_mood, main
    if slow and main == "energetic":
        main, second = "upbeat", "energetic"
    bpm = GEN_BPM[main] + (8 if fast else -6 if slow else 0)
    china = "china" in cat or "chinese" in cat or (language == "mandarin")
    return {"mood": main, "second": second, "bpm": bpm, "china": china}


# ------------------------------------------------------------------ choosing
def _recent():
    return list((get_setting("music_history") or {}).get("ids", []))


def _remember(aid):
    ids = [i for i in _recent() if i != aid]
    set_setting("music_history", {"ids": ([aid] + ids)[:8]})


def choose(want, total_s, seed=0):
    """Best library track for the wanted mood, or None when the library has no music."""
    recent = _recent()
    with SessionLocal() as s:
        tracks = s.query(Asset).filter(Asset.kind == "music").all()
        infos = [track_info(a, s) for a in tracks]
        s.commit()
    if not infos:
        return None
    rnd = random.Random(seed)
    best, best_score = None, -1e9
    for t in infos:
        sc = 3.0 if t["mood"] == want["mood"] else 1.5 if t["mood"] == want["second"] else 0.0
        if t["mood"] == "chinese" and not want.get("china"):
            sc -= 1.5  # Chinese instruments only on China videos
        if t["bpm"]:
            sc += max(0.0, 1.0 - abs(t["bpm"] - want["bpm"]) / 40)
        if t["duration"] and t["duration"] >= total_s:
            sc += 0.4  # plays through without looping
        if t["id"] in recent:
            sc -= 2.0 - 0.2 * recent.index(t["id"])  # don't use the same song video after video
        sc += rnd.random() * 0.3
        if sc > best_score:
            best, best_score = t, sc
    return best


def generated_bed(mood):
    """A studio-composed beat in the wanted mood (no copyright owner)."""
    from ..engine import sfx
    p = MUSIC_DIR / f"generated_{mood}.wav"
    if not p.exists():
        sfx._write(p, sfx.beat_bed(GEN_BPM.get(mood, 104), mood))
    return p


def pick_for(edl, style, category="", script_text="", project_id=0, language="", log=print):
    """Fills edl['audio'] with the auto-picked music (unless you chose music yourself in the Editor).
    Returns the music file path to render with."""
    au = edl.setdefault("audio", {})
    prefs = get_setting("preferences")
    pa = prefs.get("audio") or {}
    if au.get("music") == "library" and not au.get("music_auto"):
        au["music_locked"] = True  # a track you chose yourself in the Editor
    if au.get("music_locked") or au.get("music") == "none":
        return au.get("music_path") if au.get("music") == "library" else None
    if not pa.get("auto_music", True):  # auto-pick switched off in Settings: old behaviour
        if pa.get("music_asset_id"):
            with SessionLocal() as s:
                a = s.get(Asset, pa["music_asset_id"])
                if a:
                    return a.path
        return None
    if au.get("music_auto") and au.get("music") != "auto":  # already picked for this video: keep the same song
        if au.get("music") == "library" and au.get("music_path"):
            from pathlib import Path
            if Path(au["music_path"]).exists():
                return au["music_path"]
        elif au.get("music_mood") in MOODS:
            return str(generated_bed(au["music_mood"]))
    from ..engine.edl import timeline_duration
    total = timeline_duration(edl)
    want = wanted_mood(category, script_text, style, language)
    t = choose(want, total, seed=project_id)
    if t:
        au.update(music="library", music_asset_id=t["id"], music_path=t["path"], music_auto=True,
                  music_name=t["name"], music_mood=t["mood"],
                  music_why=f"video needs {MOOD_LABEL[want['mood']]} (~{want['bpm']} BPM); track is "
                            f"{MOOD_LABEL[t['mood']]}{', ' + str(t['bpm']) + ' BPM' if t['bpm'] else ''}")
        _remember(t["id"])
        log(f"Music: '{t['name']}' ({au['music_why']})")
        return t["path"]
    p = generated_bed(want["mood"])
    au.update(music="generated_pad", music_asset_id=None, music_path=None, music_auto=True,
              music_name=f"Studio-made {MOOD_LABEL[want['mood']]} beat", music_mood=want["mood"],
              music_why="your Music library is empty, so the studio composed a beat for this mood. "
                        "Add royalty-free tracks in Library -> Music for better music.")
    log(f"Music: studio-made {want['mood']} beat (add royalty-free tracks in Library -> Music for real songs)")
    return str(p)
