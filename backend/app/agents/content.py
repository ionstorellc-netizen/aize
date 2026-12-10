"""Idea generator + Script agent (Claude)."""
import json
import re

from ..store import video_language, get_setting, use_language
from ..db import SessionLocal, Idea, Script, ResearchRun
from ..providers import claude
from ..util import StageError, has_non_roman, has_cjk
from .schemas import IdeaList, ScriptOut

VOICE_URDU = """Creator voice: a Pakistani e-commerce mentor talking to camera the way educated Pakistanis really speak
in a casual video (Lahore/Karachi), written in ROMAN URDU (Latin letters only, never Urdu or Devanagari script).
- Everyday spoken Urdu, not bookish Urdu and not Hindi: "zaroori", "faida", "mushkil", "istemal", "shukriya",
  "masla", "asaan", "kamai" (never aavashyak, laabh, kathin, upyog, dhanyavaad, samasya).
- Code-mix English exactly where Pakistanis do: business words stay English (Amazon FBA, FBM, Private Label, Product
  Hunting, PPC, Shopify, Wholesale, Sourcing, AI Automation, Seller Central, listing, supplier, profit margin,
  product, order, customer, budget, start, invest, sale). The grammar and little words stay Urdu.
- Use the common spoken forms: "hai", "hain", "nahin", "kya", "kyun", "yeh", "woh", "aap", "bohat", "sab se",
  "toh", "phir", "abhi", "bhi", "achha", "theek", "chahte hain", "karna", "karein", "dekhein".
  Spell each word the same way every time.
- Spoken rhythm: short sentences, natural fillers used sparingly ("dekhein", "yaar", "suniye", "asal mein"),
  addressing "aap" (respectful), never stiff or translated-sounding.
- Write amounts as words the way you say them ("teen sau dollar", "pachaas percent"); keep names like 1688 as digits.
Example: "Agar aap Amazon pe business start karna chahte hain, toh pehle yeh ek ghalti mat karna." """

VOICE_EN = """Creator voice: an experienced e-commerce mentor speaking clear, natural, conversational ENGLISH for an
international English-speaking audience. Use standard e-commerce terms (Amazon FBA, FBM, Private Label, Product
Hunting, PPC, Shopify, Wholesale, Sourcing, AI Automation, Seller Central, listing, supplier, profit margin).
Simple words, no slang that non-native speakers would miss. Energetic, direct to camera, short sentences."""


VOICE_ZH = """Creator voice: a friendly foreign entrepreneur (from Pakistan) who lives in China and speaks natural,
simple MANDARIN CHINESE. Write every spoken line in Simplified Chinese characters (简体中文), never pinyin. Keep brand
names as they are (Amazon, 1688, 淘宝, 拼多多, 义乌). Short, warm, direct-to-camera sentences; easy words a learner can
pronounce. Hook_title, hook_subtitle, keywords and cta are in Simplified Chinese too (stock-footage queries stay in English)."""

CHINA_TOPICS = """China niche (life in China, suppliers, buying, travel, food): share real, first-hand, practical
experience of living and doing business in China: daily life and costs, apps (WeChat Pay, Alipay, Didi, Taobao),
markets and suppliers (Yiwu, Guangzhou, 1688), how to buy safely, travel tips (high-speed rail, cities, visas
without giving legal advice), and food (street food, regional dishes, ordering). Respectful and positive about China
and its people; no politics, no comparisons that mock any country, no medical or legal claims."""

CHINA_CATEGORIES = {"China Life", "China Sourcing", "China Buying", "China Travel", "Chinese Food"}


def _voice():
    return {"english": VOICE_EN, "mandarin": VOICE_ZH}.get(video_language(), VOICE_URDU)


def _lang_name():
    return {"english": "English", "mandarin": "Simplified Chinese (Mandarin)"}.get(video_language(), "Roman Urdu")


def duration_range():
    """(min, max) seconds from Settings > Default duration."""
    try:
        lo, hi = get_setting("preferences").get("default_duration_s", [30, 50])
        lo, hi = int(lo), int(hi)
    except (TypeError, ValueError):
        lo, hi = 30, 50
    lo = max(5, min(lo, 170))
    return lo, max(lo + 5, min(hi, 180))


def length_target():
    """(min, max, unit) of spoken text that fits the duration setting."""
    lo, hi = duration_range()
    if video_language() == "mandarin":
        return round(lo * 4.2), round(hi * 4.0), "Chinese characters"
    return round(lo * 2.6), round(hi * 2.5), "words"


def _length_ok(spoken):
    a, b, unit = length_target()
    n = len([c for c in spoken if has_cjk(c)]) if unit == "Chinese characters" else word_count(spoken)
    return a * 0.93 <= n <= b * 1.07, f"{n} {unit}", f"{a}-{b} {unit}"


def _structure():
    lo, hi = duration_range()
    p = lambda f: round(hi * f)
    return (f"Structure (seconds, total {lo}-{hi}): 0-3 powerful hook; 3-{p(.25)} problem or curiosity; {p(.25)}-{p(.6)} main "
            f"value; {p(.6)}-{p(.85)} key insight or payoff; {p(.85)}-{hi} call to action (a genuine question viewers want "
            "to answer, or 'follow for part 2').")


def _china(*texts):
    t = " ".join(x or "" for x in texts).lower()
    return any(k in t for k in ("china", "chinese", "yiwu", "guangzhou", "1688", "taobao", "shenzhen", "beijing",
                                "shanghai", "中国", "义乌")) or video_language() == "mandarin"


IDEAS_SYSTEM = """You are the Viral Content Idea Generator for a channel about e-commerce and life in China.
{voice}
Use the research data provided. Base every idea on evidence: topics and angles whose videos have high views per
day, beat their own channel's size (outlier) or have strong engagement, then add a fresh angle this creator can own.
Put the real numbers you relied on in viral_evidence (never invent numbers; say 'no research data' if none).
Each viral_hook must use a proven hook pattern (curiosity gap, mistake warning, number list, bold result with proof,
direct question, before/after, POV, myth-busting, insider secret). competitor_inspiration_urls must be copied exactly from the provided source urls
(or be empty if none fit). Ideas must be factually sound and teachable in {lo}-{hi} seconds. No income guarantees."""

SCRIPT_SYSTEM = """You are the Script Agent. Write a {lo}-{hi} second short-form script for the creator's AI avatar.
{voice}
{structure}
Speaking rate is about {rate}, so the total spoken text must be {length}. Stay inside this length.
Every scene needs 2-3 concrete stock-footage queries in English that literally show what is being said
(e.g. "amazon warehouse conveyor", "yiwu market shop stalls", "factory production line packaging").
Be factually accurate; put any claim that needs checking (fees, numbers, policies) in fact_check_notes.
Never claim fake results, earnings or fake screenshots."""


LANG_RULE = {"roman_urdu": "Write every text field (title, topic, viral_hook, talking_points, why_it_matters, target_audience, "
                          "cta) in Roman Urdu (Urdu in Latin letters), keeping English e-commerce terms in English.",
             "english": "Write every text field in English.",
             "mandarin": "Write every text field (title, topic, viral_hook, talking_points, why_it_matters, target_audience, "
                         "cta) in Simplified Chinese (简体中文)."}


def generate_ideas(topic="", research_run_id=None, category=None, n=10, log=print, language=None):
    with use_language(language):
        return _generate_ideas(topic, research_run_id, category, n, log)


def _generate_ideas(topic="", research_run_id=None, category=None, n=10, log=print):
    if not claude.configured():
        raise StageError("Idea generation needs Claude (add ANTHROPIC_API_KEY in Integrations).")
    ctx = {}
    if research_run_id:
        with SessionLocal() as s:
            rr = s.get(ResearchRun, research_run_id)
            if rr and rr.result:
                ctx = {"opportunities": rr.result.get("opportunities", [])[:20],
                       "top_viral_videos": rr.result.get("top_hooks", [])[:20],
                       "other_platforms": rr.result.get("other_platforms", [])[:15],
                       "insights": rr.result.get("insights", {}),
                       "competitors": [{k: c.get(k) for k in ("name", "url", "followers", "top_videos")}
                                       for c in rr.result.get("competitors", [])[:20]]}
    prompt = f"Generate {n} video ideas. {LANG_RULE[video_language()]} The category value stays one of the given English names."
    if category in CHINA_CATEGORIES or _china(topic):
        prompt += "\n" + CHINA_TOPICS
    if topic:
        prompt += f"\nRequested topic: {topic}"
    if category:
        prompt += f"\nCategory filter: {category}"
    if not ctx:
        ctx = _latest_research()
    prompt += f"\nRESEARCH DATA (verified metrics, may be empty):\n{json.dumps(ctx, ensure_ascii=False)[:60000]}"
    lo, hi = duration_range()
    res = claude.structured(IDEAS_SYSTEM.format(voice=_voice(), lo=lo, hi=hi), prompt, IdeaList, purpose="ideas")
    valid = set()
    for o in ctx.get("opportunities", []):
        valid |= set(o.get("source_urls", []))
    valid |= {v.get("url") for v in ctx.get("top_viral_videos", []) + ctx.get("other_platforms", []) if v.get("url")}
    created = []
    with SessionLocal() as s:
        for i in res.ideas:
            d = i.model_dump()
            d["competitor_inspiration_urls"] = [u for u in d["competitor_inspiration_urls"] if u in valid]
            d["language"] = video_language()
            row = Idea(title=i.title, category=i.category, data=d, research_run_id=research_run_id)
            s.add(row)
            s.flush()
            created.append(row.id)
        s.commit()
    return created


HOOK_GUIDE = """HOOKS: write exactly 5 different hook options in `hooks`, each a different proven pattern (curiosity gap,
mistake warning, number list, bold result with proof, direct question, before/after, POV, myth-busting, insider
secret). Each hook is the first ~3 seconds: concrete, specific, scroll-stopping, honest (no fake results, no clickbait
the video does not pay off, no absolute 'best/No.1/guaranteed' words). Adapt the strongest real competitor hooks
given below (put the url you adapted in inspired_by_url) rather than copying them. Put your strongest hook first and
use it as the opening of scenes[0]."""


def _latest_research(run_id=None):
    """Top viral videos and other-platform posts from a research run (the given one, else the newest finished one)."""
    with SessionLocal() as s:
        rr = s.get(ResearchRun, run_id) if run_id else None
        if not rr or rr.status != "done":
            rr = s.query(ResearchRun).filter_by(status="done").order_by(ResearchRun.id.desc()).first()
        if not rr or not rr.result:
            return {}
        return {"top_viral_videos": rr.result.get("top_hooks", [])[:20],
                "other_platforms": rr.result.get("other_platforms", [])[:15],
                "hook_patterns_seen": (rr.result.get("insights") or {}).get("hook_patterns", [])}


def word_count(text):
    """Words, counting each Chinese character as one (Chinese has no spaces)."""
    cjk = len([c for c in text if has_cjk(c)])
    return cjk + len(re.findall(r"\S+", re.sub(r"[\u3000-\u303f\u3400-\u9fff\uf900-\ufaff\uff00-\uffef]", " ", text)))


def estimate_seconds(text):
    cjk = len([c for c in text if has_cjk(c)])
    rest = word_count(text) - cjk
    return round(cjk / 4.2 + rest / 2.6, 1)


GUIDELINE_RULES = """Platform rules the script must follow (it is checked against Douyin, WeChat Channels, TikTok,
Instagram, Facebook and YouTube before approval): no political or sensitive topics (government, leaders, borders,
Taiwan/Tibet/Xinjiang/Hong Kong politics, protests); no VPN or bypassing internet rules; nothing negative or mocking
about China, any country or people; no absolute advertising words (best, No.1, cheapest, guaranteed / 最, 第一, 国家级);
no income, health or legal promises; no fake urgency; do not tell viewers to move to another app or contact you
outside the platform (no WeChat IDs, WhatsApp, phone numbers, 'link in bio' to other apps); no 'comment X to get Y'
engagement bait - end with a genuine question or 'follow for part 2' instead; no dangerous food or travel advice;
respect privacy (do not name private people or shops in a negative way)."""


def generate_script(idea=None, topic="", project_id=None, notes="", log=print, language=None):
    """language: the script's language; defaults to the idea's language, then the project's, then Settings."""
    lang = language or (idea or {}).get("language")
    if lang not in ("roman_urdu", "english", "mandarin") and project_id:
        from ..db import Project
        with SessionLocal() as s:
            p = s.get(Project, project_id)
            lang = ((p.data or {}).get("language") if p else None)
    with use_language(lang):
        return _generate_script(idea, topic, project_id, notes, log)


def _generate_script(idea=None, topic="", project_id=None, notes="", log=print):
    if not claude.configured():
        raise StageError("Script generation needs Claude. Add ANTHROPIC_API_KEY, or write the script manually in Script Studio.")
    brief = {"topic": topic}
    if idea:
        brief.update(idea)
    prompt = f"BRIEF:\n{json.dumps(brief, ensure_ascii=False)}\n{('Extra notes: ' + notes) if notes else ''}"
    if _china(topic, json.dumps(idea or {}, ensure_ascii=False)):
        prompt += "\n" + CHINA_TOPICS
    prompt += "\n" + GUIDELINE_RULES
    research = _latest_research((idea or {}).get("research_run_id"))
    prompt += "\n" + HOOK_GUIDE + "\nTOP COMPETITOR HOOKS (verified metrics):\n" + json.dumps(research, ensure_ascii=False)[:15000]
    lo, hi = duration_range()
    a, b, unit = length_target()
    system = SCRIPT_SYSTEM.format(voice=_voice(), lo=lo, hi=hi, structure=_structure(), length=f"{a}-{b} {unit}",
                                  rate="4.2 Chinese characters per second" if unit != "words" else "2.6 words per second")
    out, check = None, None
    for attempt in range(3):
        out = claude.structured(system, prompt, ScriptOut, project_id=project_id, purpose="script")
        spoken = " ".join(sc.spoken for sc in out.scenes)
        ok, got, want = _length_ok(spoken)
        bad_script = has_non_roman(spoken) or (video_language() != "mandarin" and has_cjk(spoken))
        if not ok or bad_script:
            prompt += f"\n\nYour previous draft had {got}{' and the wrong script' if bad_script else ''}. Rewrite to {want}, {_lang_name()} only."
            continue
        from .compliance import check_script
        check = check_script(out.model_dump(), project_id=project_id, log=log)
        if check["passed"] or attempt == 2:
            break
        log("Script broke platform guidelines; rewriting: " + "; ".join(check["blocking"][:4]))
        prompt += ("\n\nYour previous draft broke these platform guidelines (fix every one, keep the same topic):\n- "
                   + "\n- ".join(f"{i['quote']}: {i['problem']} Fix: {i['fix']}" for i in check["issues"] if i["severity"] == "block"))
    d = out.model_dump()
    okurls = {v.get("url") for v in research.get("top_viral_videos", []) + research.get("other_platforms", [])}
    for h in d.get("hooks", []):
        if h.get("inspired_by_url") not in okurls:
            h["inspired_by_url"] = ""
        h["inspired_by"] = next((v for v in research.get("top_viral_videos", []) + research.get("other_platforms", [])
                                 if v.get("url") == h["inspired_by_url"]), None)
    d["hook_choice"] = 0 if d.get("hooks") else None
    if check is None:
        from .compliance import check_script
        check = check_script(d, project_id=project_id, log=log)
    d["guidelines"] = check
    d["language"] = video_language()
    d["spoken_full"] = " ".join(sc.spoken for sc in out.scenes)
    d["word_count"] = word_count(d["spoken_full"])
    d["estimated_duration_s"] = estimate_seconds(d["spoken_full"])
    d["subtitle_transcript"] = [sc.spoken for sc in out.scenes]
    with SessionLocal() as s:
        row = Script(project_id=project_id, idea_id=(idea or {}).get("id"), title=out.title, data=d, source="claude")
        s.add(row)
        s.commit()
        return row.id


def manual_script(title, text, project_id=None, language=None):
    sentences = [x.strip() for x in re.split(r"(?<=[.?!])\s+|(?<=[。？！])", text.strip()) if x.strip()]
    d = {"title": title, "spoken_full": text.strip(), "scenes": [
        {"start_s": 0, "end_s": 0, "purpose": "value", "spoken": s_, "broll_queries": [], "visual_direction": "", "sfx": ""}
        for s_ in sentences], "hook_variations": [], "cta": "", "cta_keyword": "", "hook_title": "", "hook_subtitle": "",
        "keywords": [], "fact_check_notes": [], "subtitle_transcript": sentences,
        "language": language if language in ("roman_urdu", "english", "mandarin") else
        ("mandarin" if has_cjk(text) else video_language())}
    d["word_count"] = word_count(text)
    d["estimated_duration_s"] = estimate_seconds(text)
    with SessionLocal() as s:
        row = Script(project_id=project_id, title=title, data=d, source="manual")
        s.add(row)
        s.commit()
        return row.id
