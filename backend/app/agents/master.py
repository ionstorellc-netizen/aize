"""Master Agent: drives every project through 12 stages, persists each stage's output,
pauses at approval gates, and resumes/retries from any stage without redoing finished work."""
import json
import shutil
import threading
import time
import traceback
from datetime import datetime, timezone
from pathlib import Path

from ..config import PROJECTS_DIR, REFERENCES_DIR, WORKER_THREADS
from ..db import SessionLocal, Project, Stage, Job, Script, Idea, ResearchRun, Asset, now
from ..store import get_setting, video_language, use_language, LANGS
from .. import styles as S
from ..providers import claude, heygen, youtube
from ..engine import transcribe as T, edl as E, render as R
from ..util import StageError, write_json, has_non_roman, has_cjk, join_words
from . import research, content, broll, qc, compliance
from .schemas import CutChoice, SubtitleFix

STAGES = [
    ("research", "Research"),
    ("competitor_analysis", "Competitor analysis"),
    ("topic_approval", "Topic approval"),
    ("script_generation", "Script generation"),
    ("script_approval", "Script approval"),
    ("avatar_generation", "Avatar generation"),
    ("style_choice", "Choose editing reference + B-roll"),
    ("broll_selection", "B-roll selection"),
    ("video_editing", "Video editing"),
    ("subtitle_generation", "Subtitle generation"),
    ("audio_mixing", "Audio mixing + master render"),
    ("quality_control", "Quality control"),
    ("compliance_check", "Copyright + platform guidelines"),
    ("export", "Export"),
]
STAGE_NAMES = [s for s, _ in STAGES]


class NeedsApproval(Exception):
    def __init__(self, message, output=None):
        super().__init__(message)
        self.output = output or {}


class Skip(Exception):
    pass


def project_dir(pid):
    d = PROJECTS_DIR / str(pid)
    d.mkdir(parents=True, exist_ok=True)
    return d


def create_stages(project):
    project.stages = [Stage(name=n, order=i) for i, (n, _) in enumerate(STAGES)]


# ------------------------------------------------------------------ context helpers

class Ctx:
    def __init__(self, pid, job_id=None):
        self.pid, self.job_id = pid, job_id
        self.dir = project_dir(pid)

    def project(self):
        with SessionLocal() as s:
            return s.get(Project, self.pid)

    def data(self):
        return dict(self.project().data or {})

    def update(self, **kw):
        with SessionLocal() as s:
            p = s.get(Project, self.pid)
            d = dict(p.data or {})
            d.update(kw)
            p.data = d
            s.commit()

    def stage_output(self, name):
        with SessionLocal() as s:
            st = s.query(Stage).filter_by(project_id=self.pid, name=name).first()
            return dict(st.output or {}) if st else {}

    def log(self, msg):
        line = f"[{datetime.now(timezone.utc).strftime('%H:%M:%S')}] {msg}"
        print(f"project {self.pid}: {msg}", flush=True)
        if self.job_id:
            with SessionLocal() as s:
                j = s.get(Job, self.job_id)
                if j:
                    j.log = ((j.log or "") + line + "\n")[-20000:]
                    s.commit()


def approved_script(ctx):
    d = ctx.data()
    if not d.get("script_id"):
        return None
    with SessionLocal() as s:
        sc = s.get(Script, d["script_id"])
        return (sc.status, sc.data, sc.id) if sc else None


def own_take(ctx):
    """An already-recorded video uploaded to be edited as-is (no script attached): planning stages are skipped."""
    d = ctx.data()
    return ctx.project().avatar_mode == "own_recording" and d.get("recording_asset_id") and not d.get("script_id")


# ------------------------------------------------------------------ stages

def st_research(ctx):
    d = ctx.data()
    if own_take(ctx) and not d.get("research_run_id"):
        raise Skip("Editing your uploaded video: no research needed.")
    if d.get("research_run_id"):
        with SessionLocal() as s:
            rr = s.get(ResearchRun, d["research_run_id"])
            if rr and rr.status == "done":
                return f"Using research run #{rr.id} ({rr.result.get('video_count', 0)} verified videos)", {"research_run_id": rr.id}
    if not youtube.configured():
        raise Skip("No research provider configured (add YOUTUBE_API_KEY). Topic used as entered.")
    p = ctx.project()
    with SessionLocal() as s:
        rr = ResearchRun(query=p.topic or p.title, categories=[p.category] if p.category else [], markets=[])
        s.add(rr)
        s.commit()
        rid = rr.id
    research.run(rid, log=ctx.log)
    ctx.update(research_run_id=rid)
    return f"Research run #{rid} complete", {"research_run_id": rid}


def st_competitors(ctx):
    rid = ctx.data().get("research_run_id")
    if not rid:
        raise Skip("No research data for this project.")
    with SessionLocal() as s:
        rr = s.get(ResearchRun, rid)
        comps = (rr.result or {}).get("competitors", [])[:20]
    return f"{len(comps)} competitor accounts analysed (verified YouTube metrics)", {
        "competitors": [{k: c.get(k) for k in ("name", "url", "followers", "found_views", "top_videos")} for c in comps]}


def st_topic(ctx):
    d = ctx.data()
    if d.get("idea_id") or d.get("topic_approved"):
        return "Topic approved", {"topic": ctx.project().topic}
    if own_take(ctx):
        raise Skip("Editing your uploaded video: no topic approval needed.")
    raise NeedsApproval("Approve the topic (or pick one of the research ideas) to continue.",
                        {"topic": ctx.project().topic})


def st_script(ctx):
    d = ctx.data()
    sc = approved_script(ctx)
    if sc:
        return f"Script #{sc[2]} attached", {"script_id": sc[2]}
    p = ctx.project()
    if own_take(ctx):
        raise Skip("Using your uploaded recording as-is (no script needed).")
    if not claude.configured():
        raise NeedsApproval("Claude is not configured: write or paste the script in Script Studio and attach it to this project.")
    idea = None
    if d.get("idea_id"):
        with SessionLocal() as s:
            i = s.get(Idea, d["idea_id"])
            idea = {"id": i.id, **(i.data or {})} if i else None
    sid = content.generate_script(idea=idea, topic=p.topic or p.title, project_id=p.id, log=ctx.log,
                                  language=video_language())  # the project's language
    ctx.update(script_id=sid)
    return f"Script #{sid} generated", {"script_id": sid}


def st_script_approval(ctx):
    sc = approved_script(ctx)
    if sc is None:
        p = ctx.project()
        if p.avatar_mode == "own_recording" and ctx.data().get("recording_asset_id"):
            raise Skip("No script: editing your recording directly.")
        raise NeedsApproval("Attach a script to this project.")
    if sc[0] == "approved":
        return "Script approved", {"script_id": sc[2]}
    raise NeedsApproval("Review and approve the script in Script Studio.", {"script_id": sc[2]})


def st_avatar(ctx):
    p, d = ctx.project(), ctx.data()
    prefs = get_setting("preferences")
    raw = ctx.dir / "avatar_raw.mp4"
    if p.avatar_mode == "heygen":
        if not heygen.configured():
            raise StageError("HeyGen is not configured (API key, avatar_id, voice_id). Switch this project to "
                             "'Own recording' and upload a take, or add HeyGen in Integrations.")
        sc = approved_script(ctx)
        if not sc:
            raise StageError("An approved script is required for avatar generation.")
        vid = d.get("heygen_video_id")
        if not vid:
            from . import avatars
            av = avatars.get(d.get("avatar_key"))
            if av:
                ctx.log(f"Avatar: {av['name']}")
            say = sc[1]["spoken_full"]
            from . import pronounce
            if video_language() == "roman_urdu" or (video_language() != "mandarin" and pronounce.is_roman_urdu(say)):
                say, vmode = pronounce.voice_text_for(ctx, say)
                ctx.log({"hindi": "Avatar reads the Hindi-letter version of your Roman Urdu script (correct Urdu sounds)",
                         "urdu": "Avatar reads the Urdu-script version of your Roman Urdu script",
                         "roman": "Avatar reads the Roman Urdu script (tidied spelling + your pronunciation list)"}[vmode])
            vid = heygen.generate(say, project_id=p.id,
                                  avatar_id=(av or {}).get("look_id"), voice_id=(av or {}).get("voice_id"),
                                  engine=(av or {}).get("engine") or None)
            ctx.update(heygen_video_id=vid, avatar_used=(av or {}).get("name"))
        else:
            ctx.log("Using the avatar take HeyGen already made for this video (no new credit). To record it again with the "
                    "current script and pronunciation, press 'Make a new avatar take' on the project page.")
        ctx.log(f"HeyGen video {vid} rendering")
        heygen.wait(vid, raw, project_id=p.id, on_status=lambda s_: ctx.log(f"HeyGen status: {s_}"))
        with SessionLocal() as s:
            s.add(Asset(kind="avatar", path=str(raw), name=f"HeyGen {vid}", source="heygen", project_id=p.id))
            s.commit()
    else:
        aid = d.get("recording_asset_id")
        if not aid:
            raise NeedsApproval("Upload your recording for this project (Production Queue > project > Upload recording), then continue.")
        with SessionLocal() as s:
            a = s.get(Asset, aid)
            src = a.path
        raw = Path(src)
    norm = ctx.dir / "avatar.mp4"
    ctx.log("Preparing the video (1080x1920, 30 fps)")
    R.normalize_source(raw, norm)
    lang = video_language()
    if p.avatar_mode == "heygen" and lang == "english":
        from . import pronounce
        sc = approved_script(ctx)
        if sc and pronounce.is_roman_urdu(sc[1].get("spoken_full", "")):
            lang = "roman_urdu"  # project set to English but the script is Roman Urdu: hear it as Roman Urdu
    ctx.log(f"Transcribing (word timestamps, {SPOKEN_NAMES.get(lang, lang)})")
    if lang == "mandarin":
        tr = T.transcribe(norm, ctx.dir, roman=False, language="zh", prompt="以下是普通话的句子，使用简体中文。")
    else:
        tr = T.transcribe(norm, ctx.dir, roman=lang == "roman_urdu", prompt=prefs.get("whisper_prompt"),
                          language="en" if lang == "english" else None)
    write_json(ctx.dir / "transcript.json", tr)
    what = "Avatar video ready" if p.avatar_mode == "heygen" else "Your recording is ready (no avatar used)"
    return f"{what} ({tr['duration']:.1f}s, {len(tr['words'])} words transcribed)", {
        "avatar_path": str(norm), "transcript_path": str(ctx.dir / "transcript.json"), "words": len(tr["words"])}


def project_style(ctx_or_pid):
    """The style profile of the editing reference chosen for this project (the default one if none)."""
    ctx = ctx_or_pid if isinstance(ctx_or_pid, Ctx) else Ctx(ctx_or_pid)
    return S.profile(ctx.data().get("style_id") or S.default_style_id())


BROLL_SOURCES = {"stock": "free stock (Pexels/Pixabay)", "mine": "my own clips", "mix": "my clips + stock"}


def st_style_choice(ctx):
    d = ctx.data()
    prefs = get_setting("preferences")
    ask = prefs.get("ask_style_each_video", True)
    sid = d.get("style_id")
    if sid:
        m = S.get_meta(sid)
        if not m or m["status"] != "ready":
            sid = None
            ctx.update(style_id=None)
    ready = S.ready_styles()
    if not sid and (len(ready) <= 1 or not ask):
        sid = S.default_style_id()
        ctx.update(style_id=sid)
    src = d.get("broll_source")
    if src not in BROLL_SOURCES and not ask:
        src = prefs.get("broll_source_default", "mix")
        ctx.update(broll_source=src)
    if not sid or src not in BROLL_SOURCES:
        raise NeedsApproval("Choose the editing reference to copy and where the B-roll should come from.",
                            {"choices": [m["id"] for m in ready], "default": S.default_style_id(),
                             "broll_source": src, "style_id": sid})
    m = S.get_meta(sid)
    return f"Editing like: {m['name']} · B-roll from {BROLL_SOURCES[src]}", {"style_id": sid, "name": m["name"], "broll_source": src}


def _transcript(ctx):
    return json.loads((ctx.dir / "transcript.json").read_text())


def st_broll(ctx):
    style = project_style(ctx)
    sc = approved_script(ctx)
    src = ctx.data().get("broll_source") or get_setting("preferences").get("broll_source_default", "mix")
    items = broll.plan(_transcript(ctx), ctx.dir, style, script=sc[1] if sc else None, project_id=ctx.pid, log=ctx.log,
                       source=src)
    write_json(ctx.dir / "broll_plan.json", items)
    return f"{len(items)} B-roll picks", {"count": len(items), "sources": {k: sum(1 for i in items if i["source"] == k)
                                                                          for k in ("library", "pexels", "pixabay", "generated")},
                                      "broll_source": src}


def st_edit(ctx):
    style, prefs = project_style(ctx), get_setting("preferences")
    tr = _transcript(ctx)
    sc = approved_script(ctx)
    sdata = sc[1] if sc else {}
    plan_items = json.loads((ctx.dir / "broll_plan.json").read_text()) if (ctx.dir / "broll_plan.json").exists() else []
    max_d = prefs["default_duration_s"][1]
    keep = None
    # every spoken word stays in, for your own recordings and AI-avatar videos alike (Settings > keep_every_word);
    # zooms, B-roll, titles and subtitles still follow the reference
    own = ctx.project().avatar_mode == "own_recording" or prefs.get("keep_every_word", True)
    sents = E.sentences(E.remove_stutters(tr["words"]))
    talk = sum(s["e"] - s["s"] + 0.1 for s in sents)
    if talk > max_d and claude.configured() and not own:
        ctx.log(f"Talk is {talk:.0f}s; asking the editor model which sentences to keep for <= {max_d}s")
        res = claude.structured(
            "You are a short-form video editor. Choose which sentences to keep so the cut is coherent, keeps the hook "
            "and the conclusion/CTA, removes repetition and bad takes, and stays under the duration limit.",
            json.dumps({"limit_s": max_d - 1, "sentences": [{"id": s["id"], "text": s["text"],
                                                             "dur": round(s["e"] - s["s"], 2)} for s in sents]},
                       ensure_ascii=False), CutChoice, project_id=ctx.pid, purpose="cut_selection", effort="low")
        keep = res.keep_sentence_ids
    hook = {"text": sdata.get("hook_title") or ctx.project().title, "sub": sdata.get("hook_subtitle", "")}
    kw = (sdata.get("cta_keyword") or "").upper()
    cta = {"text": sdata.get("cta") if sdata.get("cta") and len(sdata.get("cta", "")) < 70 else
           (f'Comment "{kw}" for the full guide' if kw else None), "sub": kw or None}
    if not cta["text"]:
        cta = ctx.data().get("cta") or {}
    edl = E.build(tr, style, ctx.dir / "avatar.mp4", script=sdata, broll_plan=plan_items, cta=cta,
                  max_duration=max_d, keep_sentence_ids=keep, hook=hook, as_recorded=own)
    if own:
        ctx.log("Keeping every spoken word: no cuts, pause removal or trims; zooms, B-roll, titles and subtitles follow the reference")
    low = [w["w"] for w in tr["words"] if w.get("p", 1) < 0.25]
    edl["_low_confidence_words"] = low[:40]
    edl["style_id"] = style.get("_style_id")
    ctx.update(edl=edl)
    write_json(ctx.dir / "edl.json", edl)
    if own:
        return (f"Kept every spoken word, no cuts ({E.timeline_duration(edl):.1f}s, {len(edl['segments'])} shots), added {len(edl['broll'])} B-roll, "
                f"{len(edl['titles'])} titles"), {"duration": E.timeline_duration(edl), "dropped": []}
    return (f"Edit built: {E.timeline_duration(edl):.1f}s, {len(edl['segments'])} shots, {len(edl['broll'])} B-roll, "
            f"{len(edl['titles'])} titles"), {"duration": E.timeline_duration(edl), "dropped": edl["dropped_sentences"]}


SUB_LANGS = ("english", "roman_urdu", "mandarin", "none")
SUB_NAMES = {"english": "English", "roman_urdu": "Roman Urdu", "mandarin": "Chinese"}
SPOKEN_NAMES = {"english": "English", "roman_urdu": "Roman script", "mandarin": "Mandarin, Simplified Chinese"}


def _translate_subs(ctx, subs, target):
    """Translate caption phrases to the chosen language, keeping each phrase on the same spoken words' timing."""
    payload = [{"id": i, "text": join_words([w["w"] for w in ph["words"]])} for i, ph in enumerate(subs)]
    rule = {"english": "natural, simple English",
            "mandarin": "natural, simple Simplified Chinese (简体中文 characters, no pinyin); keep brand names like Amazon, "
                        "FBA, 1688 as they are. Split each phrase's words list into short chunks of 1-4 characters",
            }.get(target, "natural Roman Urdu (Urdu written in Latin letters, e.g. 'zaroori', 'chahte hain'); keep English "
                          "e-commerce terms such as FBA, FNSKU, Seller Central in English")
    res = claude.structured(
        f"Translate each spoken caption phrase into {rule}. Keep it short and faithful to what was said, "
        f"{'Chinese characters' if target == 'mandarin' else 'Latin script only'}, light punctuation. Return every phrase id with its translated words as a list.",
        json.dumps({"phrases": payload}, ensure_ascii=False), SubtitleFix,
        project_id=ctx.pid, purpose="subtitle_translate", effort="low")
    tr = {f.id: [x for x in f.words if x.strip()] for f in res.phrases}
    done = 0
    for i, ph in enumerate(subs):
        new, old = tr.get(i), ph["words"]
        if not new or any(has_non_roman(x) for x in new) or (target != "mandarin" and any(has_cjk(x) for x in new)):
            continue
        out, n, k = [], len(old), len(new)
        for j, wtxt in enumerate(new):  # spread the new words over the original words' time slots
            a, b = j * n / k, (j + 1) * n / k
            ia, ib = min(n - 1, int(a)), min(n - 1, max(int(a), int(b - 1e-9)))
            sa = old[ia]["s"] + (old[ia]["e"] - old[ia]["s"]) * (a - int(a))
            eb = old[ib]["s"] + (old[ib]["e"] - old[ib]["s"]) * max(0.0, min(1.0, b - ib))
            out.append({"w": wtxt, "s": round(sa, 3), "e": round(max(eb, sa + 0.05), 3)})
        ph["words"] = out
        done += 1
    ctx.log(f"Translated {done} of {len(subs)} caption phrases to {SUB_NAMES[target]}")


def st_subtitles(ctx):
    d = ctx.data()
    lang = d.get("subtitle_lang")
    if lang not in SUB_LANGS:
        raise NeedsApproval("Choose the subtitles for this video: English, Roman Urdu, or no subtitles.",
                            {"ask": "subtitle_lang", "spoken": video_language()})
    edl = d["edl"]
    if lang == "none":
        edl["subtitles_off"] = True
        ctx.update(edl=edl)
        write_json(ctx.dir / "edl.json", edl)
        return "No subtitles (your choice)", {"captions": 0, "lang": "none"}
    edl["subtitles_off"] = False
    subs = edl["subtitles"]
    polished = False
    english = lang == "english"
    lang_name = SUB_NAMES[lang]
    spoken = video_language()
    translated = False
    if lang != spoken and subs:
        if not claude.configured():
            raise StageError(f"Turning your words into {lang_name} subtitles needs Claude (add the key in Integrations), "
                             "or choose the language you speak in.")
        _translate_subs(ctx, subs, lang)
        translated = True
    if claude.configured() and subs and not translated:
        sc = approved_script(ctx)
        ref = sc[1].get("spoken_full", "") if sc else ""
        payload = [{"id": i, "words": [w["w"] for w in ph["words"]]} for i, ph in enumerate(subs)]
        rules = ("Fix spelling, capitalisation and obvious mis-hearings in English, keep punctuation light."
                 if english else
                 "Fix mis-heard characters to correct Simplified Chinese (简体中文), convert any Traditional characters to "
                 "Simplified, keep punctuation light. Keep each item as the same short chunk."
                 if lang == "mandarin" else
                 "Fix spelling to natural Roman Urdu (e.g. 'zaroori', 'chahte hain', 'sabse'), keep English e-commerce "
                 "terms in English, keep punctuation light.")
        res = claude.structured(
            f"You correct {lang_name} subtitles produced by speech recognition. Return every phrase with the SAME number "
            f"of words in the same order. {rules} {'Chinese characters' if lang == 'mandarin' else 'Latin script only'}. If a script is given, "
            "use it as the spelling reference but never add or drop words.",
            json.dumps({"script_reference": ref, "phrases": payload}, ensure_ascii=False), SubtitleFix,
            project_id=ctx.pid, purpose="subtitle_polish", effort="low")
        fixes = {f.id: f.words for f in res.phrases}
        changed = 0
        for i, ph in enumerate(subs):
            nw = fixes.get(i)
            if nw and len(nw) == len(ph["words"]) and not any(has_non_roman(x) for x in nw) \
                    and (lang == "mandarin" or not any(has_cjk(x) for x in nw)):
                for w, x in zip(ph["words"], nw):
                    if w["w"] != x:
                        changed += 1
                    w["w"] = x
        polished = True
        ctx.log(f"Claude polished {changed} subtitle words")
    edl["_subtitles_polished"] = polished
    bad = [w["w"] for ph in subs for w in ph["words"] if has_non_roman(w["w"])]
    ctx.update(edl=edl)
    write_json(ctx.dir / "edl.json", edl)
    if bad:
        raise StageError(f"Subtitles contain non-Roman script: {bad[:6]}. Fix them in the Video Editor.")
    return (f"{len(subs)} {lang_name} captions{' (translated)' if translated else ''}{' (Claude-polished)' if polished else ''}",
            {"captions": len(subs), "polished": polished, "lang": lang})


def _music_path(prefs):
    a_id = (prefs.get("audio") or {}).get("music_asset_id")
    if a_id:
        with SessionLocal() as s:
            a = s.get(Asset, a_id)
            if a:
                return a.path
    return None


def _auto_music(ctx, edl, style):
    """Pick the best copyright-safe music for this video (your Music library, else a studio-made beat)."""
    from . import music
    words = " ".join(w.get("w", "") for ph in edl.get("subtitles", []) for w in ph.get("words", []))
    if not words and ctx.data().get("script_id"):
        with SessionLocal() as s:
            sc = s.get(Script, ctx.data()["script_id"])
            words = json.dumps(sc.data, ensure_ascii=False) if sc else ""
    return music.pick_for(edl, style, category=ctx.project().category or "", script_text=words,
                          project_id=ctx.pid, language=project_language(ctx.pid), log=ctx.log)


def st_audio_render(ctx):
    style, prefs = project_style(ctx), get_setting("preferences")
    edl = ctx.data()["edl"]
    out = ctx.dir / "master.mp4"
    own = ctx.project().avatar_mode == "own_recording"
    edl.setdefault("audio", {})["original"] = own  # your own video: voice untouched, music/effects added underneath
    mpath = _auto_music(ctx, edl, style)
    ctx.update(edl=edl)
    R.render(edl, style, ctx.dir, out, preview=False, music_path=mpath, log=ctx.log,
             crf=prefs["export"].get("crf", 18), preset=prefs["export"].get("preset", "medium"))
    from ..util import loudness
    ld = loudness(out)
    if own:
        return "Video rendered: your voice as recorded, with music and sound effects underneath", {
            "master": str(out), "srt": str(out.with_suffix(".srt")), "loudness": ld}
    return f"Master rendered: {ld['integrated_lufs']} LUFS, peak {ld['true_peak_db']} dBTP", {
        "master": str(out), "srt": str(out.with_suffix(".srt")), "loudness": ld}


def st_qc(ctx):
    style, prefs = project_style(ctx), get_setting("preferences")
    edl = ctx.data()["edl"]
    ref = REFERENCES_DIR / "avatar_ref.jpg"
    rep = qc.run_qc(ctx.dir / "master.mp4", edl, style, prefs, ref, ctx.project().avatar_mode, ctx.dir, ctx.pid)
    write_json(ctx.dir / "qc.json", rep)
    if not rep["passed"] and not ctx.data().get("qc_override"):
        raise NeedsApproval("QC flagged critical issues: " + ", ".join(rep["critical_failures"]) +
                            ". Fix them in the Video Editor and re-render, or approve to override.", rep)
    n = sum(1 for c in rep["checks"] if c["status"] == "pass")
    return f"QC {'passed' if rep['passed'] else 'overridden'}: {n}/{len(rep['checks'])} checks pass", rep


def st_compliance(ctx):
    d = ctx.data()
    edl = d["edl"]
    sc = approved_script(ctx)
    rep = compliance.run(ctx.dir / "master.mp4", edl, ctx.project().avatar_mode, ctx.dir, ctx.pid,
                         script=sc[1] if sc else None)
    write_json(ctx.dir / "compliance.json", rep)
    if not rep["passed"] and not d.get("compliance_override"):
        raise NeedsApproval("Copyright / guideline check found problems: " + "; ".join(rep["blocking"][:4]) +
                            ". Fix them (see the suggested fixes) and re-render, or approve to export anyway.", rep)
    warn = sum(1 for c in rep["checks"] if c["status"] in ("warn", "manual"))
    return (f"{'Passed' if rep['passed'] else 'Overridden'}: " + ", ".join(f"{k} {v}" for k, v in rep["platforms"].items())
            + (f" · {warn} thing(s) to review" if warn else "")), rep


def st_export(ctx):
    prefs = get_setting("preferences")
    d = ctx.data()
    if prefs.get("require_final_approval", True) and not d.get("final_approved"):
        raise NeedsApproval("Preview the master and approve the final export.")
    p = ctx.project()
    exp = ctx.dir / "export"
    exp.mkdir(exist_ok=True)
    slug = "".join(c if c.isalnum() else "_" for c in p.title)[:50].strip("_") or f"project_{p.id}"
    final = exp / f"{slug}.mp4"
    shutil.copy(ctx.dir / "master.mp4", final)
    for ext in (".srt", ".ass"):
        if (ctx.dir / f"master{ext}").exists():
            shutil.copy(ctx.dir / f"master{ext}", final.with_suffix(ext))
    from ..util import ffmpeg
    ffmpeg("-ss", "1.0", "-i", str(final), "-frames:v", "1", "-vf", "scale=540:-2", str(exp / "thumb.jpg"))
    with SessionLocal() as s:
        s.add(Asset(kind="render", path=str(final), name=p.title, source="engine", project_id=p.id))
        s.commit()
    return "Exported MP4 + subtitles", {"mp4": str(final), "srt": str(final.with_suffix(".srt")),
                                         "ass": str(final.with_suffix(".ass")), "thumb": str(exp / "thumb.jpg")}


HANDLERS = {"research": st_research, "competitor_analysis": st_competitors, "topic_approval": st_topic,
            "script_generation": st_script, "script_approval": st_script_approval, "avatar_generation": st_avatar,
            "style_choice": st_style_choice,
            "broll_selection": st_broll, "video_editing": st_edit, "subtitle_generation": st_subtitles,
            "audio_mixing": st_audio_render, "quality_control": st_qc, "compliance_check": st_compliance,
            "export": st_export}


# ------------------------------------------------------------------ pipeline

def _set_stage(pid, name, **kw):
    with SessionLocal() as s:
        st = s.query(Stage).filter_by(project_id=pid, name=name).first()
        for k, v in kw.items():
            setattr(st, k, v)
        s.commit()


def _set_project(pid, **kw):
    with SessionLocal() as s:
        p = s.get(Project, pid)
        for k, v in kw.items():
            setattr(p, k, v)
        s.commit()


def _ensure_stages(pid):
    """Projects made before a stage was added get it now: skipped when the work after it is already done,
    pending otherwise. Orders are renumbered to the current stage list."""
    with SessionLocal() as s:
        rows = {st.name: st for st in s.query(Stage).filter_by(project_id=pid)}
        if set(rows) == set(STAGE_NAMES):
            return
        for i, name in enumerate(STAGE_NAMES):
            if name in rows:
                continue
            nxt = next((rows[n] for n in STAGE_NAMES[i + 1:] if n in rows), None)
            done = nxt is not None and nxt.status in ("completed", "skipped", "processing")
            st = Stage(project_id=pid, name=name, order=i, status="skipped" if done else "pending",
                       message="added after this video was made" if done else "")
            s.add(st)
            rows[name] = st
        for i, name in enumerate(STAGE_NAMES):
            rows[name].order = i
        s.commit()


def project_language(pid):
    """The project's own language (chosen when it was made, or taken from its script / idea), else Settings."""
    with SessionLocal() as s:
        p = s.get(Project, pid)
        d = (p.data or {}) if p else {}
        lang = d.get("language")
        if lang not in LANGS and d.get("script_id"):
            sc = s.get(Script, d["script_id"])
            lang = (sc.data or {}).get("language") if sc else None
        if lang not in LANGS and d.get("idea_id"):
            i = s.get(Idea, d["idea_id"])
            lang = (i.data or {}).get("language") if i else None
    return lang if lang in LANGS else video_language()


def run_pipeline(pid, job_id=None):
    with use_language(project_language(pid)):
        return _run_pipeline(pid, job_id)


def _run_pipeline(pid, job_id=None):
    _ensure_stages(pid)
    ctx = Ctx(pid, job_id)
    _set_project(pid, status="running")
    with SessionLocal() as s:
        stages = [(st.name, st.status) for st in s.query(Stage).filter_by(project_id=pid).order_by(Stage.order)]
    for name, status in stages:
        if status in ("completed", "skipped"):
            continue
        _set_stage(pid, name, status="processing", started_at=now(), message="", attempts=Stage.attempts + 1)
        ctx.log(f"Stage {name}: started")
        try:
            msg, out = HANDLERS[name](ctx)
            _set_stage(pid, name, status="completed", message=msg, output=out, finished_at=now())
            ctx.log(f"Stage {name}: {msg}")
        except Skip as e:
            _set_stage(pid, name, status="skipped", message=str(e), finished_at=now())
            ctx.log(f"Stage {name}: skipped ({e})")
        except NeedsApproval as e:
            _set_stage(pid, name, status="requires_approval", message=str(e), output=e.output)
            _set_project(pid, status="waiting")
            ctx.log(f"Stage {name}: waiting for approval")
            return
        except Exception as e:
            msg = str(e) if isinstance(e, StageError) else f"{type(e).__name__}: {e}"
            _set_stage(pid, name, status="failed", message=msg, finished_at=now())
            _set_project(pid, status="failed")
            ctx.log(f"Stage {name} FAILED: {msg}\n{traceback.format_exc()[-1500:]}")
            return
    _set_project(pid, status="completed")


def reset_from(pid, name):
    """Mark `name` and every later stage pending (completed earlier stages are reused)."""
    with SessionLocal() as s:
        row = s.query(Stage).filter_by(project_id=pid, name=name).first()
        # use the project's own stage order: projects made before a stage was added have fewer stages
        idx = row.order if row else STAGE_NAMES.index(name)
        for st in s.query(Stage).filter_by(project_id=pid):
            if st.order >= idx:
                st.status, st.message = "pending", ""
        s.commit()


# ------------------------------------------------------------------ job queue + workers

def enqueue(kind, project_id=None, **payload):
    with SessionLocal() as s:
        j = Job(kind=kind, project_id=project_id, payload=payload)
        s.add(j)
        s.commit()
        return j.id


_claim = threading.Lock()


def _claim_job():
    with _claim, SessionLocal() as s:
        busy_projects = {j.project_id for j in s.query(Job).filter_by(status="running") if j.project_id}
        for j in s.query(Job).filter_by(status="queued").order_by(Job.id):
            if j.project_id and j.project_id in busy_projects:
                continue
            j.status, j.started_at = "running", now()
            s.commit()
            return j.id, j.kind, j.project_id, dict(j.payload or {})
    return None


def _execute(job_id, kind, pid, payload):
    log = lambda m: Ctx(pid or 0, job_id).log(m) if pid else print(m)
    if kind == "pipeline":
        run_pipeline(pid, job_id)
    elif kind == "research":
        research.run(payload["run_id"], log=lambda m: _job_log(job_id, m))
    elif kind == "ideas":
        content.generate_ideas(payload.get("topic", ""), payload.get("research_run_id"), payload.get("category"),
                               payload.get("n", 10), log=lambda m: _job_log(job_id, m), language=payload.get("language"))
    elif kind == "script":
        sid = content.generate_script(idea=payload.get("idea"), topic=payload.get("topic", ""),
                                      project_id=pid, notes=payload.get("notes", ""), language=payload.get("language"))
        if pid:
            Ctx(pid).update(script_id=sid)
        _job_log(job_id, f"script #{sid} created")
    elif kind == "describe_asset":
        describe_asset(payload["asset_id"], log=lambda m_: _job_log(job_id, m_))
    elif kind == "analyze_style":
        analyze_style(payload["style_id"], log=lambda m_: _job_log(job_id, m_))
    elif kind == "preview":
        ctx = Ctx(pid, job_id)
        edl = ctx.data()["edl"]
        mpath = _auto_music(ctx, edl, project_style(ctx))
        ctx.update(edl=edl)
        R.render(edl, project_style(ctx), ctx.dir, ctx.dir / "preview.mp4", preview=True,
                 music_path=mpath, log=ctx.log)
        ctx.update(preview_rendered_at=time.time())
    else:
        raise StageError(f"unknown job kind {kind}")


def describe_asset(aid, log=print):
    """Let Claude look at one of the user's own clips and write what it shows (used to match clips to sentences)."""
    from .schemas import ClipDescription
    from ..util import ffmpeg as ff
    with SessionLocal() as s:
        a = s.get(Asset, aid)
        if not a or not claude.configured():
            return
        path, kind, dur = Path(a.path), a.kind, a.duration or 0
    frames = []
    tmp = PROJECTS_DIR.parent / "library" / ".thumbs"
    tmp.mkdir(parents=True, exist_ok=True)
    if kind == "image":
        out = tmp / f"{aid}_0.jpg"
        ff("-i", str(path), "-vf", "scale=512:-2", str(out))
        frames.append(out)
    else:
        for i, frac in enumerate((0.2, 0.5, 0.8)):
            out = tmp / f"{aid}_{i}.jpg"
            ff("-ss", f"{max(0.0, dur * frac):.2f}", "-i", str(path), "-frames:v", "1", "-vf", "scale=512:-2", str(out))
            frames.append(out)
    content = [claude.image_block(f) for f in frames] + [{"type": "text", "text": "Describe this B-roll clip."}]
    res = claude.structured("You catalogue B-roll footage for an e-commerce video editor. Describe what is visible "
                            "(place, products, people, action) plainly; tags are short search words.", content,
                            ClipDescription, purpose="describe_clip", effort="low")
    with SessionLocal() as s:
        a = s.get(Asset, aid)
        a.meta = {**(a.meta or {}), "description": res.description}
        a.tags = sorted({*(a.tags or []), *[t.strip().lower() for t in res.tags if t.strip()]})
        s.commit()
    log(f"Described clip #{aid}: {res.description}")


def analyze_style(sid, log=print):
    """Measure an uploaded editing reference and store its style profile in the library."""
    from ..engine import style_analyze as SA
    meta = S.get_meta(sid)
    if not meta:
        raise StageError("That editing reference no longer exists.")
    S.update(sid, _status="analyzing", _error="", _progress="Starting")

    def prog(msg):
        log(msg)
        S.update(sid, _progress=msg)
    try:
        d = S.style_dir(sid)
        if not (d / "preview.mp4").exists():  # browser-safe player copy (phones often record HEVC)
            prog("Making a preview copy")
            from ..util import ffmpeg
            ffmpeg("-i", str(meta["reference"]), "-vf", "scale=540:-2", "-c:v", "libx264", "-preset", "veryfast",
                   "-crf", "26", "-c:a", "aac", "-b:a", "96k", "-movflags", "+faststart", str(d / "preview.mp4"))
        use_claude = claude.configured()
        base = S.get_meta(S.DEFAULT_ID)["profile"]
        prof, measured, summary, suggested = SA.analyze(
            meta["reference"], S.style_dir(sid) / "analysis", base, name=meta["name"], use_claude=use_claude, log=prog,
            structured=lambda sys_, content, schema: claude.structured(sys_, content, schema, purpose="style_analysis",
                                                                       effort="medium", max_tokens=24000),
            image_block=claude.image_block)
        S.update(sid, profile=prof, measured=measured, summary=summary or prof.get("notes", ""),
                 suggested_name=suggested, _status="ready", _progress="")
        shutil.rmtree(S.style_dir(sid) / "analysis" / "frames", ignore_errors=True)
        log(f"Reference '{meta['name']}' analysed")
    except Exception as e:
        msg = str(e) if isinstance(e, StageError) else f"{type(e).__name__}: {e}"
        if meta.get("profile"):  # a re-measure failed: keep the previous, working style
            S.update(sid, _status="ready", _error="Last re-analysis failed: " + msg, _progress="")
        else:
            S.update(sid, _status="failed", _error=msg, _progress="")
        raise


def _job_log(job_id, m):
    with SessionLocal() as s:
        j = s.get(Job, job_id)
        if j:
            j.log = ((j.log or "") + m + "\n")[-20000:]
            s.commit()


def worker_loop(stop: threading.Event):
    while not stop.is_set():
        c = _claim_job()
        if not c:
            stop.wait(1.0)
            continue
        job_id, kind, pid, payload = c
        status, err = "done", ""
        try:
            _execute(job_id, kind, pid, payload)
        except Exception as e:
            status, err = "failed", str(e) if isinstance(e, StageError) else f"{type(e).__name__}: {e}"
            _job_log(job_id, traceback.format_exc()[-2000:])
        with SessionLocal() as s:
            j = s.get(Job, job_id)
            j.status, j.error, j.finished_at = status, err, now()
            s.commit()


def start_workers():
    # jobs that were running when the server stopped go back to the queue (stage outputs are already saved)
    with SessionLocal() as s:
        for j in s.query(Job).filter_by(status="running"):
            j.status = "queued"
        for st in s.query(Stage).filter_by(status="processing"):
            st.status = "pending"
        s.commit()
    # references analysed before timeline matching existed are measured again once (needs Claude vision)
    try:
        if claude.configured():
            for m_ in S.list_all():
                if not m_["builtin"] and m_["status"] == "ready" and not m_["profile"].get("timeline") \
                        and not (S._read(m_["id"]) or {}).get("_timeline_upgrade_queued"):
                    S.update(m_["id"], _timeline_upgrade_queued=True, _status="queued", _progress="Re-measuring for exact matching")
                    enqueue("analyze_style", style_id=m_["id"])
    except Exception as e:  # never block start-up
        print("reference upgrade skipped:", e)
    stop = threading.Event()
    for i in range(WORKER_THREADS):
        threading.Thread(target=worker_loop, args=(stop,), daemon=True, name=f"worker-{i}").start()
    return stop
