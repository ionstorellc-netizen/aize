"""Platform compliance gate (runs after QC, before export).

Checks every element of the finished video against copyright/licensing and the community guidelines of
TikTok, Instagram, Facebook, YouTube, Douyin and WeChat Channels:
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
from .schemas import ComplianceReview, ScriptReview

PLATFORMS = ["TikTok", "Instagram", "Facebook", "YouTube", "Douyin", "WeChat Channels"]

CHINA_RULES = """Douyin (抖音) and WeChat Channels (视频号) rules to apply strictly (they are stricter than TikTok):
- no political or sensitive content: government, leaders, borders and maps, Taiwan/Tibet/Xinjiang/Hong Kong politics,
  protests, historical controversies, religion promotion; nothing that 'smears' China, its people or any country;
- no VPN / 'over the wall' (翻墙) or bypassing internet controls; no foreign apps blocked in China presented as needed;
- Advertising Law: no absolute words (最, 第一, 唯一, 国家级, 顶级, best, No.1, cheapest), no guaranteed results,
  income, health or medical claims; prices and claims must be accurate;
- no diverting traffic: no WeChat IDs, phone numbers, QR codes, WhatsApp, 'DM me on another app', or naming other
  platforms (YouTube, TikTok, Instagram) as where to go; 'link in bio' to outside sites is risky;
- no inducing interaction (诱导互动): 'comment X to get Y', 'like and I will send', fake giveaways;
- no undisclosed ads or affiliate selling; supplier/brand promotion must be clearly educational or labelled;
- AI-generated presenters or voices must be labelled (China's AI-content labelling rules, Sept 2025);
- food and travel: no wildlife, dangerous or unhygienic food encouragement, no illegal travel/visa/work advice;
- privacy: no filming people's faces or shop details in a negative way without consent; no minors in risky scenes;
- respectful tone: no vulgar language, no mocking regional accents, dialects or foods."""

SCRIPT_SYSTEM = """You review a short-video SCRIPT before it is approved. It will be posted on Douyin, WeChat Channels,
TikTok, Instagram Reels, Facebook Reels and YouTube Shorts. Check every line against those platforms' community
guidelines and advertising rules. Report only real risks with the exact quote, the problem, the platforms it affects
and a rewritten line in the script's own language.
severity: block = likely removal, limited account, strike or ban on any listed platform; warn = may reduce reach.
""" + CHINA_RULES + """
Educational mentions of Amazon, Shopify, Alibaba, 1688 or Taobao are fine. If nothing is wrong return no issues."""


def check_script(script, project_id=None, log=print):
    """Guideline check of a script (all six platforms, Douyin + WeChat Channels rules included).
    Returns {passed, blocking, issues, platforms, checked, summary}."""
    if not claude.configured():
        return {"passed": False, "checked": False, "blocking": ["Claude is not connected, so the script could not be checked"],
                "issues": [], "platforms": {}, "summary": "Connect Claude in Integrations to check scripts."}
    body = {"title": script.get("title"), "lines": [sc.get("spoken", "") for sc in script.get("scenes", [])] or
            [script.get("spoken_full", "")], "hook_title": script.get("hook_title"), "hook_subtitle": script.get("hook_subtitle"),
            "on_screen_keywords": script.get("keywords", []), "call_to_action": script.get("cta")}
    try:
        rv = claude.structured(SCRIPT_SYSTEM, json.dumps(body, ensure_ascii=False), ScriptReview,
                               project_id=project_id, purpose="script_guidelines", effort="low")
    except StageError as e:
        return {"passed": False, "checked": False, "blocking": [f"the guideline check could not run ({e})"], "issues": [],
                "platforms": {}, "summary": "Try the check again once Claude works."}
    issues = [i.model_dump() for i in rv.issues]
    blocks = [i for i in issues if i["severity"] == "block"]
    per = {p: ("blocked" if any(p in i["platforms"] for i in blocks) else
               "review" if any(p in i["platforms"] for i in issues) else "clear") for p in PLATFORMS}
    log(f"Script guideline check: {len(blocks)} blocking, {len(issues) - len(blocks)} warnings")
    return {"passed": not blocks, "checked": True, "blocking": [f"{i['quote']}: {i['problem']}" for i in blocks],
            "issues": issues, "platforms": per, "summary": rv.summary}

SYSTEM = """You are a strict content-policy reviewer for short-form videos about e-commerce (Amazon FBA, Shopify,
China sourcing, AI tools) and life in China (buying, travel, food) that will be posted to TikTok, Instagram Reels,
Facebook Reels, YouTube Shorts, Douyin and WeChat Channels.
Review the material against those platforms' community guidelines, branded-content/ads-adjacent rules and
copyright rules. Report only real risks, each with the exact quote or frame, why it is a problem, which
platforms it affects and a concrete fix (a rewritten line when it is text).
Severity: block = likely removal, strike, ban or copyright claim (e.g. guaranteed income/"get rich" promises,
fake results, scams, hate, sexual content, dangerous acts, a visible third-party watermark or creator handle,
copyrighted characters/logos used as the main visual); warn = may limit reach or needs a disclaimer (bold
earnings claims, "comment X" engagement bait on Facebook, health/finance advice without context, brand names
used in a way that implies endorsement); info = best practice. Naming platforms like Amazon or Shopify in an
educational way is fine. If nothing is wrong return an empty issues list.
""" + CHINA_RULES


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
            name = (a.name if a else "") or "library track"
            safe = any(k in lic.lower() for k in ("royalty", "pixabay", "youtube audio", "cc0", "creative commons", "licensed",
                                                     "licenced", "no copyright", "free to use", "epidemic", "artlist", "own"))
            if safe:
                checks.append(_check("Music", "pass", f"'{name}', licence: {lic} (royalty-free)"))
            else:
                checks.append(_check("Music", "warn", f"'{name}', licence: {lic}. Commercial music triggers Content ID / audio muting.",
                                     fix="Use only royalty-free music (e.g. Pixabay Music, YouTube Audio Library) and write its source in the track's licence"))
        else:
            checks.append(_check("Music", "pass", "music is generated by the studio (no copyright owner)"))
    checks.append(_check("Sound effects", "pass", "synthesised by the studio"))
    checks.append(_check("Watermarks / creator branding (engine)", "pass", "the engine adds no watermark, logo or third-party handle"))
    # ---- 3. AI disclosure
    if avatar_mode == "heygen":
        checks.append(_check("AI-generated presenter", "warn",
                             "the presenter is an AI avatar. TikTok, YouTube, Instagram, Facebook, Douyin and WeChat Channels require realistic AI content to be labelled.",
                             fix="When posting: TikTok → 'AI-generated content' toggle; YouTube → 'Altered or synthetic content: Yes'; "
                                 "Instagram/Facebook → 'Add AI label'; Douyin → 作品声明 'AI生成' / 内容由AI生成; WeChat Channels → 声明 '内容由AI生成'"))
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
