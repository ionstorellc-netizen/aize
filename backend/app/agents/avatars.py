"""Your saved AI avatars: several HeyGen looks (each with its voice), one picked per video.

Only your own avatars (private looks in your HeyGen account) can be saved: the studio never uses someone else's likeness.
The first entry is created from the avatar/voice ids in Integrations, so nothing changes until you add more.
"""
import re
import uuid

from ..store import get_secret, get_setting, set_setting


def _seed():
    aid, vid = get_secret("HEYGEN_AVATAR_ID"), get_secret("HEYGEN_VOICE_ID")
    items = [{"id": "main", "name": "My avatar", "look_id": aid, "voice_id": vid, "preview": "", "engine": ""}] if aid and vid else []
    return {"items": items, "default": "main" if items else None}


def saved():
    v = get_setting("avatars")
    if not v or "items" not in v:
        v = _seed()
        if v["items"]:
            set_setting("avatars", v)
    return v


def get(avatar_key=None):
    """The avatar to use: this video's choice, else your default, else the first one saved."""
    v = saved()
    by = {a["id"]: a for a in v["items"]}
    return by.get(avatar_key) or by.get(v.get("default")) or (v["items"][0] if v["items"] else None)


def add(name, look_id, voice_id, preview="", engine=""):
    v = saved()
    if not (look_id and voice_id):
        raise ValueError("Pick both an avatar look and a voice.")
    for a in v["items"]:
        if a["look_id"] == look_id and a["voice_id"] == voice_id:
            a.update(name=name or a["name"], preview=preview or a.get("preview", ""), engine=engine or a.get("engine", ""))
            set_setting("avatars", v)
            return a["id"]
    key = re.sub(r"[^a-z0-9]+", "-", (name or "avatar").lower()).strip("-")[:24] + "-" + uuid.uuid4().hex[:4]
    v["items"].append({"id": key, "name": name or "Avatar", "look_id": look_id, "voice_id": voice_id,
                       "preview": preview, "engine": engine})
    if not v.get("default"):
        v["default"] = key
    set_setting("avatars", v)
    return key


def update(key, **fields):
    v = saved()
    for a in v["items"]:
        if a["id"] == key:
            a.update({k: x for k, x in fields.items() if x is not None and k in ("name", "voice_id", "engine", "preview")})
    if fields.get("make_default"):
        v["default"] = key
    set_setting("avatars", v)


def remove(key):
    v = saved()
    v["items"] = [a for a in v["items"] if a["id"] != key]
    if v.get("default") == key:
        v["default"] = v["items"][0]["id"] if v["items"] else None
    set_setting("avatars", v)
