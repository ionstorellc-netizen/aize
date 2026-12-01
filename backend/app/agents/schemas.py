"""Structured outputs exchanged between agents (validated pydantic models)."""
from typing import Literal

from pydantic import BaseModel, Field

Category = Literal["Amazon", "Shopify", "China Sourcing", "AI Automation", "Product Hunting",
                   "E-commerce News", "Business Case Studies", "Tutorials", "China Life", "China Buying", "China Travel", "Chinese Food"]


class OpportunityScores(BaseModel):
    audience_interest: int = Field(description="0-10")
    recent_popularity: int
    engagement_signals: int
    search_demand: int
    content_originality: int
    educational_value: int
    audience_relevance: int


class Opportunity(BaseModel):
    title: str
    topic: str
    category: Category
    why_now: str
    proven_hook: str
    format: str
    content_gap: str
    source_urls: list[str]
    scores: OpportunityScores


class OpportunityList(BaseModel):
    opportunities: list[Opportunity]
    audience_questions: list[str]
    trending_subjects: list[str]
    hook_patterns: list[str]


class IdeaOut(BaseModel):
    title: str
    topic: str
    category: Category
    viral_hook: str
    target_audience: str
    talking_points: list[str]
    why_it_matters: str
    competitor_inspiration_urls: list[str]
    suggested_visuals: list[str]
    estimated_duration_s: int
    cta: str
    viral_evidence: str = Field(default="", description="the real numbers behind this idea, copied from the research "
                                "data (e.g. '3 Shorts on this topic got 1.2M, 640K and 410K views in 30 days; one beat its "
                                "channel 18x'), or 'no research data' when none was given")


class IdeaList(BaseModel):
    ideas: list[IdeaOut]


class Scene(BaseModel):
    start_s: float
    end_s: float
    purpose: Literal["hook", "problem", "value", "payoff", "cta"]
    spoken: str = Field(description="Spoken line in the requested language: Simplified Chinese characters for Mandarin, Latin script for Roman Urdu (keep English e-commerce terms in English) and English")
    broll_queries: list[str] = Field(description="2-3 concrete English stock-footage search queries matching this line")
    visual_direction: str
    sfx: str


class HookOption(BaseModel):
    spoken: str = Field(description="the opening 1-2 spoken sentences (about 3 seconds), in the script's language")
    on_screen: str = Field(description="2-5 word on-screen hook title in the script's language")
    pattern: str = Field(description="the proven hook pattern used, e.g. curiosity gap, mistake warning, number list, "
                         "bold result with proof, direct question, before/after, POV, myth-busting, secret/insider, urgency-free challenge")
    inspired_by_url: str = Field(description="url of the top competitor video whose hook this adapts, copied exactly "
                                 "from the provided list, or empty")
    why: str = Field(description="one line on why this hook should stop the scroll for this audience")


class ScriptOut(BaseModel):
    title: str
    hooks: list[HookOption] = Field(default_factory=list, description="exactly 5 different hook options; the first "
                                    "one is used in scenes[0] by default")
    hook_variations: list[str]
    scenes: list[Scene]
    cta: str
    cta_keyword: str = Field(description="One short word shown as a badge on the end card, e.g. FBA")
    hook_title: str = Field(description="2-4 word on-screen hook headline")
    hook_subtitle: str = Field(description="3-5 word italic second line")
    keywords: list[str] = Field(description="4-6 key terms to show as on-screen callouts, exactly as spoken")
    fact_check_notes: list[str] = Field(description="Claims that the presenter should verify before publishing")


class BrollPick(BaseModel):
    sentence_id: int
    anchor_words: str = Field(default="", description="the exact 1-4 consecutive words copied from the sentence that "
                              "this visual shows; the clip appears the moment they are spoken")
    queries: list[str]
    label: str = Field(description="2-4 word on-screen label for a typographic graphic if no footage fits")
    prefer_graphic: bool
    library_asset_ids: list[int] = Field(default_factory=list, description="ids of the user's own clips that fit (may be empty)")


class BrollPlan(BaseModel):
    picks: list[BrollPick]


class CutChoice(BaseModel):
    keep_sentence_ids: list[int]
    reason: str


class PhraseFix(BaseModel):
    id: int
    words: list[str]


class SubtitleFix(BaseModel):
    phrases: list[PhraseFix]


class VisionQC(BaseModel):
    same_person_as_reference: bool
    identity_notes: str
    visible_third_party_watermark: bool
    watermark_notes: str
    visual_quality_ok: bool
    visual_notes: str


class ClipDescription(BaseModel):
    description: str = Field(description="One sentence: what the clip shows (place, objects, action)")
    tags: list[str] = Field(description="5-10 lowercase search tags")


class ComplianceIssue(BaseModel):
    severity: Literal["block", "warn", "info"]
    platforms: list[Literal["TikTok", "Instagram", "Facebook", "YouTube", "Douyin", "WeChat Channels"]]
    category: str = Field(description="e.g. misleading claims, financial claims, copyright/trademark, watermark, engagement bait, dangerous, adult, hate, privacy, AI disclosure")
    where: str = Field(description="the quoted words, or 'frame at Xs'")
    why: str
    fix: str


class ComplianceReview(BaseModel):
    issues: list[ComplianceIssue]
    summary: str


class ScriptIssue(BaseModel):
    severity: Literal["block", "warn"]
    platforms: list[Literal["TikTok", "Instagram", "Facebook", "YouTube", "Douyin", "WeChat Channels"]]
    quote: str = Field(description="the exact words from the script")
    problem: str
    fix: str = Field(description="a rewritten line in the script's language")


class ScriptReview(BaseModel):
    issues: list[ScriptIssue]
    summary: str
