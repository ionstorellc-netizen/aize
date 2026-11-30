"""Research Agent + Content Strategist.

Data comes only from official APIs (YouTube Data API v3, Instagram Graph API) and user-entered
competitors. Metrics from APIs are labelled 'verified'; Claude's judgement scores are 'estimated';
anything we cannot measure is 'unavailable'. Nothing is invented.
"""
import math
from datetime import datetime, timezone

from ..db import SessionLocal, ResearchRun, Competitor
from ..providers import youtube, claude
from ..util import StageError
from ..store import video_language
from .schemas import OpportunityList

CATEGORY_QUERIES = {
    "Amazon": ["amazon fba urdu", "amazon fba hindi", "amazon private label", "amazon fbm", "amazon ppc tips",
               "amazon product listing optimization"],
    "Shopify": ["shopify dropshipping", "shopify store tips", "dropshipping winning product"],
    "China Sourcing": ["china sourcing yiwu market", "guangzhou wholesale market", "alibaba supplier tips",
                       "1688 sourcing", "china factory product sourcing", "visiting chinese supplier factory",
                       "义乌 采购", "1688 找供应商"],
    "China Life": ["living in china as a foreigner", "foreigner daily life in china", "cost of living in china 2026",
                   "pakistani in china vlog", "china life vlog", "外国人在中国生活", "老外 中国 日常"],
    "China Buying": ["taobao buying guide", "1688 buying guide for beginners", "pinduoduo vs taobao", "yiwu market tour",
                     "shopping in china haul", "淘宝 购物 攻略", "义乌小商品市场"],
    "China Travel": ["china travel vlog 2026", "china high speed train travel", "china travel tips first time",
                     "chongqing travel", "visa free china travel", "中国旅行 vlog", "外国人 中国旅游"],
    "Chinese Food": ["chinese street food", "chinese food tour", "foreigner tries chinese food", "china night market food",
                     "halal food in china", "中国美食 街头小吃", "老外 吃 中国菜"],
    "AI Automation": ["ai ecommerce automation", "ai tools amazon sellers", "chatgpt amazon listing"],
    "Product Hunting": ["amazon product research", "winning product hunting", "product research amazon fba"],
    "E-commerce News": ["amazon seller news", "ecommerce news 2026"],
    "Business Case Studies": ["amazon fba case study", "ecommerce success story"],
    "Tutorials": ["amazon seller central tutorial", "how to start amazon fba"],
}
NICHE_WORDS = {"amazon", "fba", "fbm", "shopify", "dropshipping", "alibaba", "yiwu", "guangzhou", "china", "sourcing",
               "wholesale", "private", "label", "ppc", "listing", "product", "ecommerce", "e-commerce", "seller",
               "supplier", "factory", "brand", "1688", "ai", "automation", "shipping", "chinese", "taobao", "pinduoduo",
               "travel", "food", "vlog", "foreigner", "beijing", "shanghai", "shenzhen", "chongqing", "chengdu",
               "market", "street", "life", "living", "visa", "train", "halal",
               "中国", "义乌", "淘宝", "美食", "旅行", "旅游", "外国人", "老外", "采购", "供应商", "生活", "小吃", "攻略"}


AUDIENCE = {
    "roman_urdu": ("Roman Urdu short videos (audience: Pakistani/Indian/Gulf e-commerce beginners and sellers targeting Amazon\n"
                   "Saudi Arabia, UAE, USA, UK, Canada, Australia, Japan; Shopify; China sourcing)."),
    "english": ("English short videos (audience: English-speaking e-commerce beginners and sellers worldwide, mainly\n"
                "USA, UK, Canada, Australia and the Gulf; Amazon, Shopify, China sourcing)."),
    "mandarin": ("Mandarin Chinese short videos for Douyin, WeChat Channels and Chinese-speaking viewers worldwide: a foreign\n"
                 "entrepreneur's view of life in China, suppliers and buying, travel and food, plus e-commerce."),
}


def _dur():
    from .content import duration_range
    return duration_range()


def _audience():
    return AUDIENCE[video_language()]


def _iso_age_days(ts):
    try:
        d = datetime.fromisoformat(ts.replace("Z", "+00:00"))
        return max(0.5, (datetime.now(timezone.utc) - d).total_seconds() / 86400)
    except Exception:
        return None


def _metrics(v):
    age = _iso_age_days(v.get("published_at") or "")
    views, likes, comments = v.get("views"), v.get("likes"), v.get("comments")
    v["age_days"] = round(age, 1) if age else None
    v["views_per_day"] = round(views / age, 1) if views is not None and age else None
    v["engagement_rate"] = (round(((likes or 0) + (comments or 0)) / views * 100, 2) if views else None)
    text = (v.get("title", "") + " " + " ".join(v.get("tags", []))).lower().replace("#", " ")
    words = set(text.split()) | {w for w in NICHE_WORDS if not w.isascii() and w in text}
    v["niche_relevance"] = round(min(1.0, len(words & NICHE_WORDS) / 3), 2)
    return v


def _viral_score(v):
    """Evidence-based score: daily views, beating the channel's own size, engagement and niche fit."""
    s = 0.0
    if v.get("views_per_day"):
        s += math.log10(v["views_per_day"] + 1) * 3
    if v.get("outlier"):
        s += min(math.log10(v["outlier"] + 1) * 4, 8)
    if v.get("views"):
        s += math.log10(v["views"] + 1)
    if v.get("engagement_rate"):
        s += min(v["engagement_rate"], 15) / 3
    return s + v.get("niche_relevance", 0) * 3


def _other_platform_evidence(log=print):
    """Posts of competitors on other platforms: Instagram via the free Graph API (refreshed when it is connected),
    TikTok / Douyin / others as entered by hand in Competitor Intelligence."""
    from ..providers import instagram
    out = []
    with SessionLocal() as s:
        rows = [(c.id, c.platform, c.name, c.url, c.followers, dict(c.data or {})) for c in
                s.query(Competitor).filter(Competitor.platform != "YouTube").limit(40)]
    for cid, plat, name, url, followers, data in rows:
        if plat == "Instagram" and instagram.configured() and data.get("handle"):
            try:
                data = instagram.business_discovery(data["handle"])
                followers = data.get("followers")
                with SessionLocal() as s:
                    c = s.get(Competitor, cid)
                    c.data, c.followers = data, followers
                    s.commit()
                log(f"Instagram: refreshed @{data.get('handle')}")
            except Exception as e:  # keep going with what we have
                log(f"Instagram refresh failed for {name}: {e}")
        for m in (data.get("videos") or data.get("top_videos") or [])[:12]:
            eng = (m.get("likes") or 0) + (m.get("comments") or 0)
            out.append({"platform": plat, "account": name, "url": m.get("url") or url, "title": m.get("title", ""),
                        "views": m.get("views"), "likes": m.get("likes"), "comments": m.get("comments"),
                        "published_at": m.get("published_at"), "account_followers": followers,
                        "beat_account": round(eng / max(followers or 0, 1000), 3) if followers else None,
                        "verification": m.get("verification", "entered by you" if plat != "Instagram" else "verified")})
    out.sort(key=lambda x: (x.get("views") or 0) + 20 * ((x.get("likes") or 0) + (x.get("comments") or 0)), reverse=True)
    return out[:40]


def _deterministic_rank(videos, limit=20):
    def score(v):
        s = 0
        if v.get("views"):
            s += math.log10(v["views"] + 1) * 2
        if v.get("views_per_day"):
            s += math.log10(v["views_per_day"] + 1) * 3
        if v.get("engagement_rate"):
            s += min(v["engagement_rate"], 15) / 3
        s += v.get("niche_relevance", 0) * 4
        return s
    ranked = sorted(videos, key=score, reverse=True)[:limit]
    out = []
    for v in ranked:
        out.append({
            "title": v["title"], "topic": v["title"], "category": "", "why_now": "",
            "proven_hook": v["title"], "format": "short-form video", "content_gap": "",
            "source_urls": [v["url"]],
            "scores": {"audience_interest": {"value": v.get("views"), "label": "verified", "unit": "views"},
                       "recent_popularity": {"value": v.get("views_per_day"), "label": "verified", "unit": "views/day"},
                       "engagement_signals": {"value": v.get("engagement_rate"), "label": "verified", "unit": "% (likes+comments)/views"},
                       "search_demand": {"value": None, "label": "unavailable"},
                       "content_originality": {"value": None, "label": "unavailable"},
                       "educational_value": {"value": None, "label": "unavailable"},
                       "audience_relevance": {"value": v.get("niche_relevance"), "label": "estimated", "unit": "keyword match 0-1"}},
            "ranking_method": "deterministic (Claude not configured)",
        })
    return out


STRATEGIST_SYSTEM = """You are the Content Strategist for an e-commerce education creator who makes {lo}-{hi} second
{audience}
You receive REAL video data from the YouTube Data API. Rank the strongest video opportunities.
Rules:
- Use only the videos provided. Every opportunity's source_urls must be copied exactly from the provided urls.
- Never invent numbers. Your 0-10 scores are your judgement and will be labelled 'estimated'.
- Prefer topics this creator can teach credibly (Amazon FBA/FBM, private label, China sourcing, product hunting,
  AI for e-commerce, and first-hand life in China: buying, suppliers, travel, food). Avoid get-rich-quick claims and
  anything political or sensitive in China.
- audience_questions, trending_subjects and hook_patterns must be derived from the provided titles/descriptions."""


def run(run_id, log=print):
    with SessionLocal() as s:
        rr = s.get(ResearchRun, run_id)
        rr.status = "running"
        s.commit()
        query, cats, markets = rr.query, rr.categories or [], rr.markets or []
    try:
        if not youtube.configured():
            raise StageError("Viral research needs the YouTube Data API key (Integrations). No results were generated.")
        queries = [query] if query else []
        china = [c for c in cats if c.startswith("China") or c == "Chinese Food"]
        for c in cats or ["Amazon", "China Sourcing", "Product Hunting"]:
            cq = CATEGORY_QUERIES.get(c, [])
            if video_language() != "roman_urdu":
                cq = [q for q in cq if not q.endswith((" urdu", " hindi"))]
            zh = [q for q in cq if not q.isascii()]
            en = [q for q in cq if q.isascii()]
            if c in china:  # wider sweep for the China niche, including Chinese-language videos on YouTube
                queries += en[:3] + zh[:2 if video_language() == "mandarin" else 1]
            else:
                queries += en[:2]
        queries = list(dict.fromkeys(q for q in queries if q))[:12 if china else 8]
        regions = (markets or [None])[:2]
        ids = []
        for q in queries:
            for r in regions:
                log(f"YouTube Shorts search: '{q}' region={r} (most viewed, last 90 days + rising this fortnight)")
                ids += youtube.search_videos(q, region=r, max_results=25)
                ids += youtube.search_videos(q, region=r, max_results=15, days=14)  # what is taking off right now
        ids = list(dict.fromkeys(ids))
        videos = [_metrics(v) for v in youtube.video_details(ids)]
        videos = [v for v in videos if v.get("niche_relevance", 0) > 0]
        ch_ids = list(dict.fromkeys(v["channel_id"] for v in videos if v.get("channel_id")))
        channels = {c["id"]: c for c in youtube.channel_details(ch_ids)}
        for v in videos:  # outlier = views divided by the channel's subscribers: a video that beat its own channel
            subs = (channels.get(v.get("channel_id")) or {}).get("followers")
            v["channel_followers"] = subs
            v["outlier"] = round(v["views"] / max(subs, 1000), 1) if v.get("views") is not None and subs is not None else None
            v["viral_score"] = round(_viral_score(v), 2)
        others = _other_platform_evidence(log)

        # competitors = channels that keep producing high-performing niche content
        by_ch = {}
        for v in videos:
            by_ch.setdefault(v["channel_id"], []).append(v)
        comp = []
        for cid, vids in by_ch.items():
            ch = channels.get(cid)
            if not ch:
                continue
            vids.sort(key=lambda x: x.get("views") or 0, reverse=True)
            comp.append({**ch, "found_videos": len(vids), "found_views": sum(v.get("views") or 0 for v in vids),
                         "top_videos": vids[:5]})
        comp.sort(key=lambda c: (c["found_views"], c.get("followers") or 0), reverse=True)
        comp = comp[:25]

        if claude.configured():
            compact = [{k: v.get(k) for k in ("url", "title", "channel", "published_at", "views", "likes", "comments",
                                               "views_per_day", "engagement_rate", "outlier", "channel_followers",
                                               "description")} for v in
                       sorted(videos, key=lambda x: x.get("viral_score") or 0, reverse=True)[:80]]
            import json
            res = claude.structured(STRATEGIST_SYSTEM.format(audience=_audience(), lo=_dur()[0], hi=_dur()[1]),
                                    f"Return the 20 strongest opportunities, strongest evidence first (high views_per_day, "
                                    f"outlier = how many times the video beat its own channel's subscriber count, engagement)."
                                    f"\nYOUTUBE SHORTS JSON:\n{json.dumps(compact, ensure_ascii=False)}"
                                    f"\nOTHER PLATFORMS (Instagram via API, TikTok/Douyin as entered by the user):\n"
                                    f"{json.dumps(others, ensure_ascii=False)[:20000]}",
                                    OpportunityList, purpose="strategist")
            valid = {v["url"] for v in videos} | {o["url"] for o in others if o.get("url")}
            opps = []
            for o in res.opportunities[:20]:
                d = o.model_dump()
                d["source_urls"] = [u for u in d["source_urls"] if u in valid]
                if not d["source_urls"]:
                    continue
                src = [v for v in videos if v["url"] in d["source_urls"]]
                d["verified_metrics"] = [{"url": v["url"], "views": v.get("views"), "likes": v.get("likes"),
                                          "comments": v.get("comments"), "published_at": v.get("published_at"),
                                          "views_per_day": v.get("views_per_day"), "outlier": v.get("outlier")} for v in src]
                d["viral_score"] = round(max([v.get("viral_score") or 0 for v in src] or [0]), 2)
                d["scores"] = {k: {"value": val, "label": "estimated", "unit": "0-10 (Claude judgement)"}
                               for k, val in d["scores"].items()}
                d["ranking_method"] = "Claude strategist over verified YouTube metrics"
                opps.append(d)
            opps.sort(key=lambda o: o.get("viral_score") or 0, reverse=True)
            insights = {"audience_questions": res.audience_questions, "trending_subjects": res.trending_subjects,
                        "hook_patterns": res.hook_patterns, "label": "estimated (Claude analysis of verified titles)"}
        else:
            opps = _deterministic_rank(videos)
            insights = {"audience_questions": [], "trending_subjects": [], "hook_patterns": [],
                        "label": "unavailable (configure Claude for qualitative insights)"}

        top_hooks = [{k: v.get(k) for k in ("url", "title", "views", "views_per_day", "outlier", "channel")}
                     for v in sorted(videos, key=lambda x: x.get("viral_score") or 0, reverse=True)[:25]]
        result = {"queries": queries, "regions": regions, "video_count": len(videos), "top_hooks": top_hooks,
                  "other_platforms": others,
                  "videos": sorted(videos, key=lambda x: x.get("views") or 0, reverse=True)[:150],
                  "competitors": [{k: c[k] for k in c if k != "top_videos"} | {"top_videos": [
                      {k: v.get(k) for k in ("url", "title", "views", "likes", "comments", "published_at")} for v in c["top_videos"]]}
                      for c in comp],
                  "opportunities": opps, "insights": insights,
                  "notes": ["YouTube metrics are verified API values at research time.",
                            "Douyin and WeChat Channels have no free public API for trends or view counts, so China-niche "
                            "research uses YouTube (including Chinese-language videos); check Douyin's own 抖音热点 / "
                            "creator centre for what is trending there.",
                            "TikTok: the official Research API is restricted to approved researchers, so TikTok accounts must be added manually.",
                            "Instagram: competitor accounts you add by username are refreshed through the free Graph API when it is connected.",
                            "Facebook: no free API for other people's Reels.",
                            "Outlier = views divided by the channel's subscribers; a high number means the topic/hook, not the channel size, drove the views."]}
        with SessionLocal() as s:
            for c in comp:
                if not s.query(Competitor).filter_by(platform="YouTube", external_id=c["id"]).first():
                    s.add(Competitor(platform="YouTube", name=c["name"], url=c["url"], external_id=c["id"],
                                     followers=c.get("followers"), source="youtube_api", verification="verified",
                                     research_run_id=run_id, data={k: c[k] for k in c if k != "top_videos"} | {
                                         "top_videos": result["competitors"][comp.index(c)]["top_videos"]}))
            rr = s.get(ResearchRun, run_id)
            rr.result, rr.status = result, "done"
            s.commit()
        return result
    except Exception as e:
        with SessionLocal() as s:
            rr = s.get(ResearchRun, run_id)
            rr.status, rr.error = "failed", str(e)
            s.commit()
        raise
