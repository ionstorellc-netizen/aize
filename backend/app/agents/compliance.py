"""Platform compliance gate (runs after QC, before export).

Checks every element of the finished video against copyright/licensing and the community guidelines of
TikTok, Instagram, Facebook and YouTube:
  * licence of every B-roll clip, image, music track and sound effect (from the edit decision list)
  * spoken words, captions, titles and CTA reviewed by Claude for policy risks (misleading or guaranteed income
    claims, scams, engagement bait, hate/harassment, dangerous acts, adult content, privacy, trademarks)
  * frames of the master reviewed by Claude vision (watermarks, third-party logos, unsafe or adult visuals)
  * AI-generated presenter disclosure reminder
'block' findings pause the export until fixed or overridden. No automated check can guarantee a platform will
never flag a video; this lowers the risk and tells you what to change.
"""
import json
from pathlib import Path

from ..db import SessionLocal, Asset
from ..providers import claude
from ..engine.edl import resolved
from ..util import ffmpeg, StageError
from .schemas import ComplianceReview

PLATFORMS = ["TikTok", "Instagram", "Facebook", "YouTube"]

SYSTEM = """You are a strict content-policy reviewer for short-form videos about e-commerce (Amazon FBA, Shopify,
China sourcing, AI tools) that will be posted to TikTok, Instagram Reels, Facebook Reels and YouTube Shorts.
Review the material against those platforms' community guidelines, branded-content/ads-adjacent rules and
copyright rules. Report only real risks, each with the exact quote or frame, why it is a problem, which
platforms it affects and a concrete fix (a rewritten line when it is text).
Severity: block = likely removal, strike, ban or copyright claim (e.g. guaranteed income/"get rich" promises,
fake results, scams, hate, sexual content, dangerous acts, a visible third-party watermark or creator handle,
copyrighted characters/logos used as the main visual); warn = may limit reach or needs a disclaimer (bold
earnings claims, "comment X" engagement bait on Facebook, health/finance advice without context, brand names
used in a way that implies endorsement); info = best practice. Naming platforms like Amazon or Shopify in an
educational way is fine. If nothing is wrong return an empty issues list."""


def _check(name, status, detail, critical=False, platforms=None, fix=""):
    return {"check": name, "status": status, "detail": detail, "critical": critical,
            "platforms": platforms or PLATFORMS, "fix": fix}


def run(master: Path, edl, avatar_mode, workdir: Path, project_id=None, script=None):
    checks = []
    res = resolved(edl)
    # ---- 1. licences of every visual element
    with SessionLocal() as s:
        for b in res["broll"]:
            src = b.get("source", "")
            lic = ""
            if b.get("asset_id"):
                a = s.get(Asset, b["asset_id"])
                lic = (a.license if a else "") or ""
                src = src or (a.source if a else "")
            name = f"B-roll at {b['t']:.1f}s ({b.get('label') or Path(b['path']).name})"
            if src in ("pexels", "pixabay") or "pexels" in lic.lower() or "pixabay" in lic.lower():
                checks.append(_check(name, "pass", f"{src or 'stock'} licence: free for commercial use, no attribution needed"))
            elif src == "generated":
                checks.append(_check(name, "pass", "typographic graphic made by the studio"))
            elif src in ("library", "upload"):
                low = lic.lower()
                if any(k in low for k in ("youtube", "tiktok", "instagram", "downloaded", "screen record", "unknown")):
                    checks.append(_check(name, "fail", f"licence says '{lic}': clips taken from other creators or platforms get copyright claims",
                                         critical=True, fix="Replace it in the Video Editor with your own footage or a stock clip"))
                elif lic and lic.lower() not in ("own footage", ""):
                    checks.append(_check(name, "pass" if any(k in low for k in ("own", "licen", "cc0", "royalty", "pexels", "pixabay")) else "warn",
                                         f"licence: {lic}", fix="Make sure you have the rights for social media use"))
                else:
                    checks.append(_check(name, "pass", "your own footage"))
            else:
                checks.append(_check(name, "warn", "source unknown", fix="Replace it or confirm you own it"))
        # ---- 2. music + sound effects
        au = edl.get("audio", {})
        if au.get("music") == "library" and au.get("music_asset_id"):
            a = s.get(Asset, au["music_asset_id"])
            lic = (a.license if a else "") or "unknown"
            checks.append(_check("Music", "warn", f"library track, licence: {lic}. Commercial music triggers Content ID / audio muting.",
                                 fix="Use only music you licensed for social media, or switch to the studio's generated music"))
        else:
            checks.append(_check("Music", "pass", "music is generated by the studio (no copyright owner)"))
    checks.append(_check("Sound effects", "pass", "synthesised by the studio"))
    checks.append(_check("Watermarks / creator branding (engine)", "pass", "the engine adds no watermark, logo or third-party handle"))
    # ---- 3. AI disclosure
    if avatar_mode == "heygen":
        checks.append(_check("AI-generated presenter", "warn",
                             "the presenter is an AI avatar. TikTok, YouTube, Instagram and Facebook require realistic AI content to be labelled.",
                             fix="When posting: TikTok → 'AI-generated content' toggle; YouTube → 'Altered or synthetic content: Yes'; "
                                 "Instagram/Facebook → 'Add AI label'"))
    # ---- 4. words (Claude)
    reviewed, rv = False, None
    if claude.configured():
        spoken = " ".join(w["w"] for ph in res["subtitles"] for w in ph["words"])
        texts = [t["text"] + (" / " + t["sub"] if t.get("sub") else "") for t in res["titles"]]
        cta = (res.get("cta") or {}).get("text", "")
        frames = []
        dur = res["duration"]
        for i in range(8):
            t = dur * (i + 0.5) / 8
            f = workdir / f"compliance_{i}.jpg"
            ffmpeg("-ss", f"{t:.2f}", "-i", str(master), "-frames:v", "1", "-vf", "scale=432:-2", str(f))
            frames.append((round(t, 1), f))
        content = [{"type": "text", "text": json.dumps({"spoken_words_and_captions": spoken, "on_screen_titles": texts,
                                                        "call_to_action": cta,
                                                        "fact_check_notes_from_script": (script or {}).get("fact_check_notes", [])},
                                                       ensure_ascii=False)},
                   {"type": "text", "text": "Frames of the finished video:"}]
        for t, f in frames:
            content += [{"type": "text", "text": f"frame at {t}s"}, claude.image_block(f)]
        try:
            rv = claude.structured(SYSTEM, content, ComplianceReview, project_id=project_id, purpose="compliance", effort="medium")
        except StageError as e:
            rv = None
            checks.append(_check("Words, captions and visuals", "manual",
                                 f"the automatic guideline review could not run ({e}). Re-run this stage once Claude works, "
                                 "or read the captions yourself before posting"))
    if claude.configured() and rv is not None:
        reviewed = True
        for it in rv.issues:
            st = {"block": "fail", "warn": "warn", "info": "info"}[it.severity]
            checks.append(_check(f"{it.category}: {it.where}"[:140], st, it.why, critical=it.severity == "block",
                                 platforms=it.platforms or PLATFORMS, fix=it.fix))
        if not rv.issues:
            checks.append(_check("Words, captions and visuals", "pass", rv.summary or "no community-guideline risks found"))
    elif not claude.configured():
        checks.append(_check("Words, captions and visuals", "manual",
                             "connect Claude in Integrations for an automatic guideline review; read the captions yourself before posting"))
    blocks = [c for c in checks if c["critical"] and c["status"] == "fail"]
    per = {p: ("blocked" if any(p in c["platforms"] for c in blocks) else
               "review" if any(p in c["platforms"] and c["status"] in ("warn", "manual") for c in checks) else "clear")
           for p in PLATFORMS}
    return {"passed": not blocks, "blocking": [c["check"] for c in blocks], "checks": checks, "platforms": per,
            "ai_reviewed": reviewed,
            "note": "Automated checks lower the risk a lot but no tool can guarantee a platform will never flag a video."}
