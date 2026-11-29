"""Measure an editing reference video and turn it into a style profile the engine can reproduce.

Measured locally with FFmpeg (always):
  * cut rhythm (hard cuts and smaller visual changes, from scene-change scores)
  * pause length kept between spoken phrases (silence detection)
  * loudness, brightness, saturation and colour temperature
Read from sampled frames by Claude vision (when Claude is configured):
  * what is on screen second by second (presenter, floating card B-roll, full-screen B-roll, graphics)
  * caption look (font family, size, colours, word highlight, box/outline, position, words per line)
  * title look, B-roll card placement, colour grade, punch-in zooms, palette

Everything maps onto the fields of the existing style profile, so the editor, renderer and the Editing
Templates form need nothing special. B-roll CONTENT is never copied: it is sourced fresh per video.
"""
import json
import re
import statistics
from copy import deepcopy
from pathlib import Path
from typing import Literal

from PIL import Image, ImageDraw
from pydantic import BaseModel

from ..config import FFMPEG
from ..util import probe, loudness, run, ffmpeg

FONT_CHOICES = Literal["Playfair Display", "Instrument Serif", "Inter Black", "Inter ExtraBold", "Inter Medium",
                       "Poppins ExtraBold", "Poppins SemiBold", "Anton", "Bebas Neue"]
FONT_HELP = ("Playfair Display = elegant high-contrast serif; Instrument Serif = thin editorial display serif; "
             "Inter Black / Inter ExtraBold = heavy clean sans; Inter Medium = plain sans; Poppins ExtraBold = round "
             "geometric heavy sans (typical bold TikTok captions); Poppins SemiBold = round geometric sans; "
             "Anton = tall condensed heavy; Bebas Neue = condensed all-caps.")


# ------------------------------------------------------------------ schema for the vision read

class FrameRead(BaseModel):
    t: float
    layout: Literal["presenter", "presenter_with_card", "split_screen", "fullscreen_broll", "fullscreen_graphic",
                    "text_only"]
    framing: Literal["wide", "medium", "close", "extreme_close", "none"]
    caption_visible: bool
    big_title_visible: bool


class CaptionStyle(BaseModel):
    present: bool
    font: FONT_CHOICES
    uppercase: bool
    words_per_line: int
    position_y_ratio: float
    size: Literal["small", "medium", "large", "huge"]
    text_color: str
    highlight_mode: Literal["active_word_color", "none"]
    active_word_color: str
    upcoming_word_color: str
    box: bool
    box_color: str
    outline: bool
    outline_color: str


class TitleStyle(BaseModel):
    present: bool
    hook_font: FONT_CHOICES
    keyword_font: FONT_CHOICES
    uppercase: bool
    position_y_ratio: float
    text_color: str
    accent_color: str
    bar_behind_keywords: bool
    bar_color: str


class CardStyle(BaseModel):
    present: bool
    y_ratio: float
    width_ratio: float
    corners: Literal["square", "slightly_rounded", "rounded"]
    border: bool
    border_color: str


class GradeRead(BaseModel):
    contrast: float
    saturation: float
    warmth: float
    vignette: float


class StyleVision(BaseModel):
    frames: list[FrameRead]
    captions: CaptionStyle
    titles: TitleStyle
    cards: CardStyle
    grade: GradeRead
    punch_in_zooms: Literal["none", "subtle", "strong"]
    card_entry_motion: Literal["cut", "pop_in", "slide_in"]
    fullscreen_broll_motion: Literal["static", "slow_zoom"]
    end_call_to_action_card: bool
    summary: str
    suggested_name: str


SYSTEM = f"""You are a senior short-form video editor reverse-engineering the EDITING STYLE of a reference video
so an automatic editor can reproduce it on different footage. You get contact sheets of frames (each tile is
labelled with its time in seconds) and a few larger frames.

For EVERY labelled tile return one entry in `frames` (use the tile's time as t):
- layout: presenter (talking person fills the frame, maybe with captions/titles), presenter_with_card (presenter
  visible with a smaller picture/clip/screenshot floating over part of the frame), split_screen, fullscreen_broll
  (footage/screenshot fills the frame, presenter not visible), fullscreen_graphic (designed text/motion graphic fills
  the frame), text_only.
- framing of the presenter (wide = head and waist, medium = chest up, close = shoulders/face, extreme_close), or none.

Then describe the captions (the running subtitles of the spoken words, NOT big titles), the big titles / keyword
callouts, the floating B-roll cards (vertical position of the card's top edge and width as fractions of the frame),
and the colour grade relative to neutral phone footage (contrast 0.9-1.25 where 1 is neutral, saturation 0.6-1.3
where 1 is neutral, warmth -0.1 (cool) to 0.1 (warm), vignette 0-0.5).
Caption position_y_ratio is the vertical centre of the caption as a fraction of the frame height (0 top, 1 bottom).
Colours are #RRGGBB hex. When there is no word highlight, set active_word_color and upcoming_word_color equal to
text_color. Fonts: choose the closest of: {FONT_HELP}
card_entry_motion: how floating cards appear (cut = just appear, pop_in = scale/bounce in, slide_in = slide from
below or the side). fullscreen_broll_motion: whether full-screen B-roll/screenshots slowly zoom (Ken Burns) or stay static.
Ignore creator handles, logos and watermarks (they are never copied). summary: 2-3 plain sentences describing the
editing style (rhythm, captions, B-roll use). suggested_name: a 2-4 word name for this style."""


# ------------------------------------------------------------------ local measurements

def _scene_scores(video, fps=12):
    """[(t, score)] scene-change score per sampled frame."""
    p = run([FFMPEG, "-hide_banner", "-nostats", "-i", str(video), "-an",
             "-vf", f"fps={fps},scale=192:-2,select='gte(scene,0)',metadata=print", "-f", "null", "-"], timeout=1800)
    out, t = [], None
    for line in p.stderr.splitlines():
        m = re.search(r"pts_time:([\d.]+)", line)
        if m:
            t = float(m.group(1))
        m = re.search(r"lavfi\.scene_score=([\d.]+)", line)
        if m and t is not None:
            out.append((t, float(m.group(1))))
    return out


def _events(scores, thr, min_gap=0.25):
    ev = []
    for t, s in scores:
        if s >= thr and (not ev or t - ev[-1] >= min_gap):
            ev.append(t)
    return ev


def _silences(video):
    p = run([FFMPEG, "-hide_banner", "-nostats", "-i", str(video), "-vn",
             "-af", "highpass=f=120,silencedetect=noise=-30dB:d=0.1", "-f", "null", "-"], timeout=1800)
    starts = [float(x) for x in re.findall(r"silence_start: (-?[\d.]+)", p.stderr)]
    ends = [(float(a), float(b)) for a, b in re.findall(r"silence_end: ([\d.]+) \| silence_duration: ([\d.]+)", p.stderr)]
    return starts, ends


def _colour_stats(video):
    p = run([FFMPEG, "-hide_banner", "-nostats", "-i", str(video), "-an",
             "-vf", "fps=2,scale=270:-2,signalstats,metadata=print", "-f", "null", "-"], timeout=1800)
    vals = {"YAVG": [], "SATAVG": [], "UAVG": [], "VAVG": []}
    for k in vals:
        vals[k] = [float(x) for x in re.findall(rf"lavfi\.signalstats\.{k}=([\d.]+)", p.stderr)]
    return {k: round(statistics.mean(v), 2) if v else None for k, v in vals.items()}


def _pct(xs, q):
    xs = sorted(xs)
    if not xs:
        return None
    i = min(len(xs) - 1, max(0, int(round(q * (len(xs) - 1)))))
    return xs[i]


def _clamp(x, lo, hi):
    return max(lo, min(hi, x))


def _hex(c, fallback):
    c = (c or "").strip()
    if re.fullmatch(r"#?[0-9a-fA-F]{6}", c):
        return "#" + c.lstrip("#").upper()
    return fallback


# ------------------------------------------------------------------ frames for the vision read

def _contact_sheets(video, workdir: Path, duration, step):
    """Tiles of 270x480 with time labels, 4 columns x 3 rows per sheet."""
    fdir = workdir / "frames"
    fdir.mkdir(exist_ok=True)
    ffmpeg("-i", str(video), "-vf", f"fps=1/{step:.3f},scale=270:480:force_original_aspect_ratio=decrease,"
                                    "pad=270:480:(ow-iw)/2:(oh-ih)/2", "-q:v", "4", str(fdir / "f_%04d.jpg"))
    files = sorted(fdir.glob("f_*.jpg"))
    times = [round(i * step, 1) for i in range(len(files))]
    sheets = []
    for k in range(0, len(files), 12):
        sheet = Image.new("RGB", (1080, 1440), "black")
        d = ImageDraw.Draw(sheet)
        for j, (f, t) in enumerate(zip(files[k:k + 12], times[k:k + 12])):
            x, y = (j % 4) * 270, (j // 4) * 480
            sheet.paste(Image.open(f).convert("RGB"), (x, y))
            d.rectangle([x, y, x + 74, y + 26], fill="black")
            d.text((x + 5, y + 6), f"t={t:.1f}s", fill="yellow")
        out = workdir / f"sheet_{k // 12}.jpg"
        sheet.save(out, quality=82)
        sheets.append(out)
    big = []
    for i, frac in enumerate((0.3, 0.55, 0.8)):
        out = workdir / f"big_{i}.jpg"
        ffmpeg("-ss", f"{duration * frac:.2f}", "-i", str(video), "-frames:v", "1", "-vf", "scale=540:-2", str(out))
        big.append((round(duration * frac, 1), out))
    return sheets, big, times


# ------------------------------------------------------------------ main

def analyze(video, workdir, base_profile, name="", use_claude=True, log=print, structured=None, image_block=None):
    """Returns (profile, measured, summary, suggested_name)."""
    video, workdir = Path(video), Path(workdir)
    workdir.mkdir(parents=True, exist_ok=True)
    info = probe(video)
    if not info["video"]:
        raise ValueError("The reference file has no video stream.")
    dur = info["duration"] or 0.0
    v = info["video"]
    log(f"Reference: {v['width']}x{v['height']} @{v['fps']}fps, {dur:.1f}s")

    log("Measuring cut rhythm")
    scores = _scene_scores(video)
    hard = _events(scores, 0.30)
    shots = _events(scores, 0.18, 0.5)  # hard cuts + punch-ins / big re-frames
    changes = _events(scores, 0.10)
    shot_int = [b - a for a, b in zip([0.0] + shots, shots + [dur])]
    chg_int = [b - a for a, b in zip([0.0] + changes, changes + [dur])]

    log("Measuring pauses and loudness")
    sil_starts, sil = _silences(video) if info["audio"] else ([], [])
    # pauses the editor left between phrases (the closing seconds are usually the CTA, so they are ignored)
    inner_gaps = [d for e, d in sil if 0.3 < e < dur * 0.9 and d < 1.5]
    ld = loudness(video) if info["audio"] else {}
    log("Measuring colour")
    col = _colour_stats(video)

    measured = {
        "duration_s": round(dur, 1), "resolution": f"{v['width']}x{v['height']}", "fps": v["fps"],
        "hard_cuts": len(hard), "visual_changes": len(changes),
        "seconds_per_cut": round(dur / max(1, len(hard) + 1), 2),
        "seconds_per_reframe": round(dur / max(1, len(shots) + 1), 2),
        "seconds_per_visual_change": round(dur / max(1, len(changes) + 1), 2),
        "pauses_kept": len(inner_gaps),
        "longest_pause_kept_s": round(max(inner_gaps), 2) if inner_gaps else None,
        "loudness_lufs": ld.get("integrated_lufs"), "brightness": col["YAVG"], "saturation": col["SATAVG"],
    }

    prof = deepcopy(base_profile)
    for k in [k for k in prof if k.startswith("_")]:
        prof.pop(k)
    prof["name"] = name or prof.get("name")
    prof["source_reference"] = video.name
    pace, cam = prof["pacing"], prof["camera"]

    # pacing: the longest pause the editor left in is the cut-off for removing pauses
    if len(inner_gaps) >= 3:
        pace["remove_pauses_longer_than"] = round(_clamp(_pct(inner_gaps, 0.9) + 0.12, 0.2, 0.6), 2)
    elif dur > 0 and info["audio"]:
        pace["remove_pauses_longer_than"] = 0.22  # almost no audible pauses: tight jump cuts
    if len(shots) >= 2:
        lo = _clamp(_pct(shot_int, 0.25), 2.0, 8.0)
        hi = _clamp(max(_pct(shot_int, 0.75), lo + 1.5), 3.5, 12.0)
        pace["angle_change_every_s"] = [round(lo, 1), round(hi, 1)]
    else:  # one continuous take with no re-framing
        pace["angle_change_every_s"] = [8.0, 12.0]
    if len(changes) >= 2:
        pace["visual_change_every_s"] = [round(_clamp(_pct(chg_int, 0.25), 0.5, 6), 1),
                                         round(_clamp(_pct(chg_int, 0.75), 1.0, 10), 1)]
    if ld.get("integrated_lufs") is not None:
        prof["audio"]["voice_target_lufs"] = round(_clamp(ld["integrated_lufs"] - 1.0, -18.0, -13.0), 1)

    # grade from measurement (refined by vision below)
    g = prof["grade"]
    if col["SATAVG"] is not None:
        g["saturation"] = round(_clamp(1 + (col["SATAVG"] - 18.0) / 60.0, 0.8, 1.2), 2)
    if col["UAVG"] is not None and col["VAVG"] is not None:
        g["warmth"] = round(_clamp(((col["VAVG"] - 128) - (col["UAVG"] - 128)) / 200.0, -0.08, 0.08), 3)

    summary, suggested = "", ""
    vision_used = False
    if use_claude and structured and image_block and dur > 0:
        step = max(0.75, dur / 72.0)
        log("Sampling frames for the visual read")
        sheets, big, times = _contact_sheets(video, workdir, dur, step)
        content = [{"type": "text", "text": f"Reference video: {dur:.1f}s. Contact sheets follow, one tile every {step:.1f}s."}]
        content += [image_block(s) for s in sheets]
        content.append({"type": "text", "text": "Larger frames at " + ", ".join(f"t={t}s" for t, _ in big) + ":"})
        content += [image_block(p) for _, p in big]
        content.append({"type": "text", "text": "Measured: " + json.dumps(measured)})
        log("Reading captions, titles, B-roll and grade with Claude vision")
        vis = structured(SYSTEM, content, StyleVision)
        _apply_vision(prof, vis, step, measured)
        prof["timeline"] = _timeline(vis.frames, step, dur, shots)
        prof["match"] = "timeline"  # place B-roll, titles and re-frames where the reference has them
        measured["broll_slots"] = len(prof["timeline"]["broll"])
        summary, suggested = vis.summary, vis.suggested_name
        vision_used = True
    measured["vision"] = vision_used
    notes = (f"Measured from the reference: {dur:.1f}s, a cut or re-frame every ~{measured['seconds_per_reframe']}s, "
             f"a visual change every ~{measured['seconds_per_visual_change']}s"
             + (f", B-roll on screen {measured['broll_coverage'] * 100:.0f}% of the time" if "broll_coverage" in measured else "")
             + (f", loudness {measured['loudness_lufs']} LUFS" if measured.get("loudness_lufs") is not None else "")
             + ". B-roll clips are sourced fresh for each video; creator branding is not copied.")
    prof["notes"] = (summary + " " if summary else "") + notes
    if not vision_used:
        prof["notes"] += (" Captions, titles and B-roll layout were NOT read from the video (Claude is not configured), "
                          "so they use the built-in look; adjust them in the form.")
    return prof, measured, summary, suggested


def _timeline(frames, step, dur, shots):
    """The reference's edit as a timeline of fractions (0-1) of its length, so it can be laid over any new video:
    B-roll slots (start, end, card/full), big-title moments and presenter re-frame points."""
    fr = sorted(frames, key=lambda f: f.t)
    kind = lambda f: ("full" if f.layout in ("fullscreen_broll", "fullscreen_graphic") else
                      "card" if f.layout in ("presenter_with_card", "split_screen") else None)
    slots, cur = [], None
    for f in fr:
        k = kind(f)
        cut_inside = cur and any(cur["last"] + 0.05 < t <= f.t for t in shots)
        if k and cur and k == cur["mode"] and f.t - cur["last"] <= step * 1.6 and not cut_inside:
            cur["last"] = f.t
            continue
        if cur:
            slots.append(cur)
        cur = {"s": f.t, "last": f.t, "mode": k} if k else None
    if cur:
        slots.append(cur)
    out = []
    for c in slots:
        s0 = max(0.0, c["s"] - step * 0.5)
        e0 = min(dur, c["last"] + step * 0.5)
        # snap the edges to a nearby measured cut, which is more precise than the frame sampling
        s0 = min(shots, key=lambda t: abs(t - s0), default=s0) if any(abs(t - s0) < step * 0.6 for t in shots) else s0
        e0 = min(shots, key=lambda t: abs(t - e0), default=e0) if any(abs(t - e0) < step * 0.6 for t in shots) else e0
        if e0 - s0 >= 0.6:
            out.append({"s": round(s0 / dur, 4), "e": round(e0 / dur, 4), "mode": c["mode"]})
    titles, prev = [], False
    for f in fr:
        if f.big_title_visible and not prev:
            titles.append(round(max(0.0, f.t - step * 0.5) / dur, 4))
        prev = f.big_title_visible
    return {"duration": round(dur, 2), "broll": out, "titles": titles,
            "reframes": [round(t / dur, 4) for t in shots], "captions": any(f.caption_visible for f in fr)}


SIZE_PX = {"small": 52, "medium": 66, "large": 84, "huge": 104}
ZOOMS = {"none": (1.0, 1.04, 1.08, 0.004), "subtle": (1.0, 1.14, 1.32, 0.012), "strong": (1.0, 1.22, 1.45, 0.018)}


def _apply_vision(prof, vis: StyleVision, step, measured):
    pal = prof["palette"]
    # ---- what is on screen over time -> B-roll coverage, card/full split, clip lengths, gaps
    fr = sorted(vis.frames, key=lambda f: f.t)
    is_b = lambda f: f.layout in ("presenter_with_card", "split_screen", "fullscreen_broll", "fullscreen_graphic")
    if fr:
        nb = sum(1 for f in fr if is_b(f))
        nfull = sum(1 for f in fr if f.layout in ("fullscreen_broll", "fullscreen_graphic"))
        cover = nb / len(fr)
        b = prof["broll"]
        b["coverage_target"] = round(_clamp(cover, 0.0, 0.85), 2)
        if nb:
            b["fullscreen_ratio"] = round(nfull / nb, 2)
            b["card_ratio"] = round(1 - nfull / nb, 2)
        runs_b, runs_p, cur, n = [], [], None, 0
        for f in fr:
            k = is_b(f)
            if k == cur:
                n += 1
            else:
                if cur is not None:
                    (runs_b if cur else runs_p).append(n * step)
                cur, n = k, 1
        if cur is not None:
            (runs_b if cur else runs_p).append(n * step)
        if runs_b:
            b["min_len_s"] = round(_clamp(_pct(runs_b, 0.2), 1.0, 4.0), 1)
            b["max_len_s"] = round(_clamp(max(_pct(runs_b, 0.85), b["min_len_s"] + 0.6), 1.6, 6.0), 1)
        if runs_p and len(runs_p) > 1:
            b["gap_s"] = [round(_clamp(_pct(runs_p, 0.25), 0.4, 6.0), 1), round(_clamp(_pct(runs_p, 0.75), 0.8, 10.0), 1)]
        measured["broll_coverage"] = round(cover, 2)
        measured["broll_fullscreen_share"] = round(nfull / nb, 2) if nb else 0
        measured["frames_read"] = len(fr)
        # framing pattern of the presenter
        seq = []
        for f in fr:
            if f.framing != "none" and not is_b(f):
                nm = "close" if f.framing == "extreme_close" else f.framing
                if not seq or seq[-1] != nm:
                    seq.append(nm)
        if len(set(seq)) >= 2:
            prof["camera"]["framing_pattern"] = seq[:8]
        elif vis.punch_in_zooms == "none":
            prof["camera"]["framing_pattern"] = [seq[0] if seq else "medium"]
    zw, zm, zc, push = ZOOMS[vis.punch_in_zooms]
    prof["camera"]["framings"] = [{"name": "wide", "zoom": zw}, {"name": "medium", "zoom": zm}, {"name": "close", "zoom": zc}]
    prof["camera"]["slow_push_in_per_s"] = push
    prof["broll"]["card_motion"] = vis.card_entry_motion
    prof["broll"]["full_motion"] = vis.fullscreen_broll_motion

    # ---- captions
    c, s = vis.captions, prof["subtitles"]
    s["enabled"] = c.present
    if c.present:
        prof["fonts"]["subtitle"] = c.font
        s["uppercase"] = c.uppercase
        s["max_words_per_line"] = int(_clamp(c.words_per_line, 1, 8))
        s["max_chars_per_line"] = int(_clamp(c.words_per_line * 6 + 4, 8, 40))
        s["position_y_ratio"] = round(_clamp(c.position_y_ratio, 0.15, 0.9), 2)
        s["position_anchor"] = "center"  # the vision read gives the caption's centre
        s["font_size"] = SIZE_PX[c.size] + (8 if c.font in ("Anton", "Bebas Neue") else 0)
        s["text_color"] = _hex(c.text_color, s["text_color"])
        s["mode"] = "phrase_with_word_highlight" if c.highlight_mode == "active_word_color" else "phrase"
        s["active_word_color"] = _hex(c.active_word_color, s["text_color"]) if s["mode"] != "phrase" else s["text_color"]
        s["upcoming_word_color"] = _hex(c.upcoming_word_color, s["text_color"]) if s["mode"] != "phrase" else s["text_color"]
        s["box"] = c.box
        s["box_color"] = _hex(c.box_color, s["box_color"])
        s["outline_px"] = 0 if c.box or not c.outline else 6
        s["outline_color"] = _hex(c.outline_color, "#000000")

    # ---- titles
    t = vis.titles
    prof["titles"]["enabled"] = t.present
    if t.present:
        prof["fonts"]["title_serif"] = t.hook_font
        prof["fonts"]["title_sans"] = t.keyword_font
        prof["titles"]["uppercase"] = t.uppercase
        prof["titles"]["position_y_ratio"] = round(_clamp(t.position_y_ratio - 0.04, 0.04, 0.8), 2)
        prof["titles"]["keyword_bar"] = t.bar_behind_keywords
        pal["cream"] = _hex(t.text_color, pal["cream"])
        pal["gold"] = _hex(t.accent_color, pal["gold"])
        if t.bar_behind_keywords:
            pal["primary"] = _hex(t.bar_color, pal["primary"])
    elif c.present and c.box:
        pal["primary"] = s["box_color"]
    pal["highlight"] = s.get("active_word_color", pal.get("highlight"))

    # ---- B-roll cards
    k = vis.cards
    card = prof["broll"]["card"]
    if k.present:
        card["y_ratio"] = round(_clamp(k.y_ratio, 0.03, 0.6), 2)
        card["width_ratio"] = round(_clamp(k.width_ratio, 0.5, 0.96), 2)
        card["corner_radius"] = {"square": 0, "slightly_rounded": 14, "rounded": 30}[k.corners]
        card["border_px"] = 8 if k.border else 0
        card["border_color"] = _hex(k.border_color, card["border_color"])

    # ---- grade (vision judgement averaged with the measurement)
    g = prof["grade"]
    g["contrast"] = round(_clamp(vis.grade.contrast, 0.9, 1.25), 2)
    g["saturation"] = round(_clamp((g["saturation"] + _clamp(vis.grade.saturation, 0.6, 1.3)) / 2, 0.6, 1.3), 2)
    g["warmth"] = round(_clamp((g["warmth"] + _clamp(vis.grade.warmth, -0.1, 0.1)) / 2, -0.1, 0.1), 3)
    g["vignette"] = round(_clamp(vis.grade.vignette, 0.0, 0.5), 2)
    # the call-to-action card always stays on (your own comment keyword), whatever the reference does
