"""Editing reference library: several reference videos, each with its own measured style profile.

The built-in style (id "default") is the original profile measured from IMG_4762 and still lives in the
`style_profile` setting, so the Editing Templates form and older projects keep working unchanged.
Every other reference lives in storage/styles/<id>/ (reference video, browser preview, thumbnail, style.json).
"""
import json
import shutil
import uuid
from copy import deepcopy
from datetime import datetime, timezone
from pathlib import Path

from .config import STORAGE, REFERENCES_DIR
from .store import get_setting, set_setting

STYLES_DIR = STORAGE / "styles"
STYLES_DIR.mkdir(parents=True, exist_ok=True)
DEFAULT_ID = "default"


def style_dir(sid):
    return STYLES_DIR / sid


def _read(sid):
    f = style_dir(sid) / "style.json"
    if not f.exists():
        return None
    try:
        return json.loads(f.read_text())
    except ValueError:
        return None


def _write(sid, data):
    d = style_dir(sid)
    d.mkdir(parents=True, exist_ok=True)
    tmp = d / "style.json.tmp"
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2))
    tmp.replace(d / "style.json")


def default_style_id():
    sid = get_setting("preferences").get("default_style_id") or DEFAULT_ID
    if sid != DEFAULT_ID:
        st = _read(sid)
        if not st or st.get("_status") != "ready":
            return DEFAULT_ID
    return sid


def get_meta(sid):
    """Full record: {'id','name','status','profile', ...} or None."""
    if sid == DEFAULT_ID:
        prof = get_setting("style_profile")
        pv = REFERENCES_DIR / "style_preview.mp4"
        return {"id": DEFAULT_ID, "name": prof.get("name", "Editorial Forest"), "status": "ready", "builtin": True,
                "profile": prof, "preview": pv if pv.exists() else None, "thumb": None,
                "summary": prof.get("notes", ""), "measured": prof.get("_measured") or {}, "error": "",
                "created_at": None}
    st = _read(sid)
    if st is None:
        return None
    d = style_dir(sid)
    return {"id": sid, "name": st.get("name") or "Untitled reference", "status": st.get("_status", "ready"),
            "builtin": False, "profile": st.get("profile") or {}, "summary": st.get("summary", ""),
            "measured": st.get("measured") or {}, "error": st.get("_error", ""),
            "preview": d / "preview.mp4" if (d / "preview.mp4").exists() else None,
            "thumb": d / "thumb.jpg" if (d / "thumb.jpg").exists() else None,
            "reference": d / st["reference_file"] if st.get("reference_file") else None,
            "created_at": st.get("created_at"), "progress": st.get("_progress", "")}


def list_all():
    out = [get_meta(DEFAULT_ID)]
    rows = []
    for d in STYLES_DIR.iterdir() if STYLES_DIR.exists() else []:
        if d.is_dir() and (d / "style.json").exists():
            m = get_meta(d.name)
            if m:
                rows.append(m)
    rows.sort(key=lambda m: m.get("created_at") or "")
    return out + rows


def ready_styles():
    return [m for m in list_all() if m["status"] == "ready"]


def profile(sid):
    """Style profile for rendering; falls back to the default when the id is unknown or not analysed yet."""
    m = get_meta(sid) if sid else None
    if not m or m["status"] != "ready":
        m = get_meta(DEFAULT_ID)
    prof = deepcopy(m["profile"])
    prof["_style_id"] = m["id"]
    prof.setdefault("name", m["name"])
    return prof


def create(name, upload_name):
    sid = uuid.uuid4().hex[:10]
    ext = Path(upload_name or "ref.mp4").suffix.lower() or ".mp4"
    _write(sid, {"name": name.strip() or Path(upload_name or "Reference").stem, "_status": "uploading",
                 "reference_file": f"reference{ext}", "upload_name": upload_name,
                 "created_at": datetime.now(timezone.utc).isoformat()})
    return sid, style_dir(sid) / f"reference{ext}"


def update(sid, **kw):
    st = _read(sid) or {}
    st.update(kw)
    _write(sid, st)


def save_profile(sid, prof, name=None):
    prof = {k: v for k, v in prof.items() if not k.startswith("_")}
    if sid == DEFAULT_ID:
        set_setting("style_profile", prof)
        return
    st = _read(sid) or {}
    st["profile"] = prof
    if name:
        st["name"] = name
        prof["name"] = name
    _write(sid, st)


def delete(sid):
    if sid == DEFAULT_ID:
        raise ValueError("The built-in style cannot be deleted.")
    shutil.rmtree(style_dir(sid), ignore_errors=True)
    prefs = get_setting("preferences")
    if prefs.get("default_style_id") == sid:
        prefs["default_style_id"] = DEFAULT_ID
        set_setting("preferences", prefs)


def set_default(sid):
    prefs = get_setting("preferences")
    prefs["default_style_id"] = sid
    set_setting("preferences", prefs)
