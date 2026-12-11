"""HeyGen avatar video generation (Digital Twin + cloned voice).

Docs: https://developers.heygen.com — v3 API: POST /v3/videos, GET /v3/videos/{id},
GET /v3/avatars/looks/{look_id}, GET /v3/models/audio/voices/{voice_id}, GET /v3/users/me.

HEYGEN_AVATAR_ID is a *look* id (one look of your avatar in HeyGen's web app).
The id in the avatar page URL is usually the avatar *group* id; the test below
detects that and lists the group's looks so you can paste the right one.
The legacy v2 endpoints this file used before were sunset by HeyGen on 2026-10-31.
"""
import time
from pathlib import Path

import httpx

from ..store import get_secret, get_setting, log_event
from ..util import StageError

BASE = "https://api.heygen.com"


def configured():
    if not get_secret("HEYGEN_API_KEY"):
        return False
    if get_secret("HEYGEN_AVATAR_ID") and get_secret("HEYGEN_VOICE_ID"):
        return True
    from ..agents import avatars
    return avatars.get() is not None


def _pages(path, **params):
    """All pages of a v3 list endpoint (has_more / next_token)."""
    out, token = [], None
    for _ in range(20):
        q = dict(params, limit=50, **({"token": token} if token else {}))
        body = _check(_get(path, **q), f"list {path}")
        out += body.get("data") or []
        token = body.get("next_token")
        if not (body.get("has_more") and token):
            break
    return out


def my_looks():
    """Your own avatar looks (private only: your Digital Twin / photo avatars, never HeyGen's public avatars). Free."""
    looks = _pages("/v3/avatars/looks", ownership="private")
    engine = get_setting("preferences").get("heygen_engine") or "avatar_iii"
    return [{"look_id": l.get("id"), "name": l.get("name") or "", "type": l.get("avatar_type") or "",
             "group_id": l.get("group_id"), "preview": l.get("preview_image_url") or "",
             "preview_video": l.get("preview_video_url") or "", "default_voice_id": l.get("default_voice_id"),
             "status": l.get("status") or "", "engines": l.get("supported_api_engines") or [],
             "engine_ok": not l.get("supported_api_engines") or engine in l.get("supported_api_engines")}
            for l in looks if l.get("id")]


def my_voices():
    """Your own voices (cloned / designed in your HeyGen account). Free."""
    vs = _pages("/v3/models/audio/voices", type="private")
    return [{"voice_id": v.get("voice_id") or v.get("id"), "name": v.get("name") or "", "language": v.get("language") or "",
             "status": v.get("status") or "", "preview_audio": v.get("preview_audio_url") or "", "mode": v.get("mode") or ""}
            for v in vs if v.get("voice_id") or v.get("id")]


def _h():
    key = get_secret("HEYGEN_API_KEY")
    if not key:
        raise StageError("HeyGen is not configured. Add HEYGEN_API_KEY in Integrations.")
    return {"X-Api-Key": key, "Content-Type": "application/json", "Accept": "application/json"}


def _body(r):
    try:
        return r.json()
    except ValueError:
        return {"raw": r.text[:300]}


def _err_msg(body):
    err = body.get("error")
    if isinstance(err, dict):
        return err.get("message") or err.get("code") or str(err)
    return err or body.get("message") or body


def _check(r, what, project_id=None):
    body = _body(r)
    if r.status_code >= 400 or body.get("error"):
        msg = _err_msg(body)
        log_event("heygen", "error", False, f"{what}: {r.status_code} {msg}", project_id=project_id)
        raise StageError(f"HeyGen {what} failed ({r.status_code}): {msg}")
    return body


def _get(path, **params):
    return httpx.get(f"{BASE}{path}", headers=_h(), params=params or None, timeout=30)


def generate(text, project_id=None, width=1080, height=1920, speed=1.0, avatar_id=None, voice_id=None, engine=None):
    if not (avatar_id and voice_id):
        avatar_id, voice_id = get_secret("HEYGEN_AVATAR_ID"), get_secret("HEYGEN_VOICE_ID")
    if not (avatar_id and voice_id):
        raise StageError("Set your HeyGen avatar_id and voice_id in Integrations (your own Digital Twin only).")
    payload = {
        "type": "avatar",
        "avatar_id": avatar_id,
        "script": text,
        "voice_id": voice_id,
        "aspect_ratio": "9:16" if height > width else "16:9",
        "resolution": "1080p" if min(width, height) >= 1080 else "720p",
    }
    engine = engine or get_setting("preferences").get("heygen_engine") or "avatar_iii"
    payload["engine"] = {"type": engine}
    if speed and speed != 1.0:
        payload["voice_settings"] = {"speed": speed}
    r = httpx.post(f"{BASE}/v3/videos", headers=_h(), json=payload, timeout=60)
    body = _check(r, "generate", project_id)
    vid = (body.get("data") or {}).get("video_id")
    if not vid:
        raise StageError(f"HeyGen did not return a video_id: {body}")
    log_event("heygen", "call", True, f"generate video {vid} ({len(text.split())} words)", units=1, project_id=project_id)
    return vid


def speech_sample(text, voice_id=None, language=None, limit=600):
    """A short audio clip of your voice reading `text` (HeyGen text-to-speech, charged per character, a few cents for a
    sentence). Returns the local path of the downloaded mp3. Used to compare how the avatar pronounces Roman, Hindi-script and Urdu-script text."""
    if not voice_id:
        from ..agents import avatars
        voice_id = (avatars.get() or {}).get("voice_id") or get_secret("HEYGEN_VOICE_ID")
    if not voice_id:
        raise StageError("Save your AI avatar (Settings > My AI avatars) first, so the studio knows your voice.")
    body = {"voice_id": voice_id, "text": text[:limit], "output_format": {"encoding": "mp3"}}
    if language:
        body["language"] = language
    r = httpx.post(f"{BASE}/v3/models/audio/tts", headers=_h(), json=body, timeout=120)
    d = _check(r, "voice sample").get("data") or {}
    log_event("heygen", "call", True, f"voice sample ({len(body['text'])} characters): {d.get('audio_url')}", units=1)
    if not d.get("audio_url"):
        raise StageError("HeyGen did not return the audio.")
    # Keep a local copy: the browser plays it from the studio (HeyGen's link can expire or refuse direct playback).
    import hashlib
    from ..config import STORAGE
    out_dir = STORAGE / "voice_samples"
    out_dir.mkdir(parents=True, exist_ok=True)
    dest = out_dir / (hashlib.sha1(d["audio_url"].encode()).hexdigest()[:16] + ".mp3")
    with httpx.stream("GET", d["audio_url"], follow_redirects=True, timeout=120) as dl:
        if dl.status_code >= 400:
            raise StageError(f"Could not download the voice sample from HeyGen ({dl.status_code}).")
        with open(dest, "wb") as fh:
            for chunk in dl.iter_bytes(1 << 16):
                fh.write(chunk)
    if dest.stat().st_size < 1000:
        raise StageError("HeyGen returned an empty voice sample. Try again in a minute.")
    return dest


def _status(video_id, project_id=None):
    """(status, video_url, failure) from v3; falls back to v1 for jobs started before the v3 move."""
    r = _get(f"/v3/videos/{video_id}")
    if r.status_code == 404:
        d = _check(_get("/v1/video_status.get", video_id=video_id), "status", project_id).get("data") or {}
        return d.get("status"), d.get("video_url"), d.get("error")
    d = _check(r, "status", project_id).get("data") or {}
    return d.get("status"), d.get("video_url"), d.get("failure_message") or d.get("failure_code")


def wait(video_id, dest: Path, timeout_s=1800, project_id=None, on_status=None):
    t0 = time.time()
    while time.time() - t0 < timeout_s:
        st, url, failure = _status(video_id, project_id)
        if on_status:
            on_status(st)
        if st == "completed" and url:
            with httpx.stream("GET", url, follow_redirects=True, timeout=300) as dl:
                dl.raise_for_status()
                with open(dest, "wb") as fh:
                    for chunk in dl.iter_bytes(1 << 16):
                        fh.write(chunk)
            return dest
        if st == "failed":
            raise StageError(f"HeyGen render failed: {failure}")
        time.sleep(10)
    raise StageError("HeyGen render timed out. Retry this stage to keep polling the same job.")


def _balance_note():
    d = _check(_get("/v3/users/me"), "account").get("data") or {}
    bt = d.get("billing_type")
    if bt == "wallet":
        w = d.get("wallet") or {}
        bal, cur = w.get("remaining_balance") or 0, (w.get("currency") or "usd").upper()
        note = f"API balance: {bal:g} {cur}."
        if not bal:
            note += (" Warning: your HeyGen API balance is empty, so videos cannot be generated yet. "
                     "Add funds at platform.heygen.com (web-plan credits do not apply to the API).")
        return note
    if bt == "subscription":
        sub = d.get("subscription") or {}
        return f"Plan: {sub.get('plan', 'unknown')}."
    if bt == "usage_based":
        u = d.get("usage_based") or {}
        return f"Usage-based billing: ${u.get('spending_current_usd', 0)} spent (cap ${u.get('spending_cap_usd')})."
    return ""


def _look_note(aid):
    r = _get(f"/v3/avatars/looks/{aid}")
    if r.status_code < 400:
        look = _body(r).get("data") or {}
        st = look.get("status")
        note = f"Avatar found: {look.get('name')} ({look.get('avatar_type')})."
        engine = get_setting("preferences").get("heygen_engine") or "avatar_iii"
        engines = look.get("supported_api_engines") or []
        if engines and engine not in engines:
            note += f" Warning: this look does not support {engine}; pick one of {', '.join(engines)} in Settings."
        if st and st != "completed":
            note += f" Warning: this look is still {st}."
        return note
    # Not a look id: maybe the avatar *group* id copied from the web app's URL.
    r2 = _get("/v3/avatars/looks", group_id=aid)
    looks = (_body(r2).get("data") or []) if r2.status_code < 400 else []
    if looks:
        opts = "; ".join(f"{l.get('name')} ({l.get('avatar_type')}): {l.get('id')}" for l in looks)
        return ("Warning: this avatar_id is an avatar group, not a look. Paste one of these look IDs "
                f"into HEYGEN_AVATAR_ID instead (digital_twin is your video twin): {opts}.")
    return "Warning: avatar_id not found in your HeyGen account."


def _voice_note(vid):
    r = _get(f"/v3/models/audio/voices/{vid}")
    if r.status_code >= 400:
        return "Warning: voice_id not found in your HeyGen account."
    v = _body(r).get("data") or {}
    st = v.get("status")
    return f"Voice found: {v.get('name')}." + (f" Warning: voice status is {st}." if st and st != "ACTIVE" else "")


def test():
    msg = "Connected. " + _balance_note()
    aid, vid = get_secret("HEYGEN_AVATAR_ID"), get_secret("HEYGEN_VOICE_ID")
    if aid:
        msg += " " + _look_note(aid)
    if vid:
        msg += " " + _voice_note(vid)
    return msg.strip()
