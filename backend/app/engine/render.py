"""EDL -> MP4 renderer (FFmpeg + libass + Pillow overlays)."""
import json
import re
import shutil
from pathlib import Path

from ..config import FONTS_DIR, FFMPEG
from ..util import ffmpeg, run, probe, ass_color, StageError, has_cjk, join_words
from . import graphics, sfx
from .face import detect as detect_face, crop_y, head_top
from .edl import resolved


_FLAG = None


def _filter_script_flag():
    """FFmpeg 7+ reads an option's value from a file with "-/filter_complex"; FFmpeg 9 removed the old
    -filter_complex_script. Pick the right one for the installed FFmpeg (6.x still needs the old flag)."""
    global _FLAG
    if _FLAG is None:
        try:
            m = re.search(r"version n?(\d+)\.", run([FFMPEG, "-version"], timeout=30).stdout)
            major = int(m.group(1)) if m else 99  # git builds ("N-12345-...") are recent
        except Exception:
            major = 99
        _FLAG = "-/filter_complex" if major >= 7 else "-filter_complex_script"
    return _FLAG
import os
from ..config import STORAGE


def _setup_fontconfig():
    """Make libass see the bundled fonts (fontsdir alone is ignored when fontconfig is the provider)."""
    conf = STORAGE / "fontconfig.conf"
    conf.write_text(
        '<?xml version="1.0"?><!DOCTYPE fontconfig SYSTEM "fonts.dtd"><fontconfig>'
        '<include ignore_missing="yes">/etc/fonts/fonts.conf</include>'
        f'<dir>{FONTS_DIR}</dir><cachedir>{STORAGE / "fontcache"}</cachedir></fontconfig>')
    os.environ["FONTCONFIG_FILE"] = str(conf)


_setup_fontconfig()


def normalize_source(src, out, W=1080, H=1920, fps=30):
    """Any phone/HeyGen clip -> 9:16 1080x1920, constant 30 fps, H.264 + 48 kHz AAC (edit-friendly)."""
    vf = f"scale={W}:{H}:force_original_aspect_ratio=increase:flags=lanczos,crop={W}:{H},fps={fps},format=yuv420p"
    ffmpeg("-i", str(src), "-vf", vf, "-c:v", "libx264", "-preset", "fast", "-crf", "16", "-g", "30",
           "-c:a", "aac", "-b:a", "256k", "-ar", "48000", "-ac", "2", "-movflags", "+faststart", str(out))
    return out


# ------------------------------------------------------------------ subtitles (ASS)

def _ts(t):
    t = max(0, t)
    h, m = int(t // 3600), int(t % 3600 // 60)
    s = t % 60
    return f"{h}:{m:02d}:{s:05.2f}"


# platform UI (caption text, buttons) covers roughly the bottom 18% of a 9:16 video on TikTok / Reels / Shorts
SAFE_BOTTOM = 0.82


def _above_head(png, y, head, H):
    """Move an overlay image up so its visible part ends above the presenter's head (shrinking it if needed)."""
    from PIL import Image
    im = Image.open(png)
    box = im.getbbox()
    if not box:
        return y
    limit = int((head - 0.015) * H)
    if y + box[3] <= limit:
        return y
    room = limit - int(0.03 * H)
    vis = box[3] - box[1]
    if vis > room > 40:  # too tall for the space above the head: scale it down
        k = room / vis
        im = im.resize((max(1, int(im.width * k)), max(1, int(im.height * k))), Image.LANCZOS)
        im.save(png)
        box = im.getbbox()
    return max(int(0.03 * H) - box[1], limit - box[3])


def caption_bottom(style, face, zooms, H=1920):
    """Bottom edge (0-1) of the caption block: the style's position, moved down until the caption clears the
    presenter's chin in every framing used, but never into the platform UI zone."""
    sub = style["subtitles"]
    lines = 2 if sub.get("max_chars_per_line", 22) > 26 else 1
    block = (sub["font_size"] * 1.3 * lines + (28 if sub.get("box", True) else 8)) / H
    pos = sub["position_y_ratio"]
    bottom = pos + block / 2 if sub.get("position_anchor") == "center" else pos
    if face:
        from .face import chin_on_screen
        chin = max(chin_on_screen(face, z, H) for z in (zooms or [1.0]))
        bottom = max(bottom, chin + 0.025 + block)
    return min(bottom, SAFE_BOTTOM)


def _join_tagged(parts, ws):
    """Join coloured caption words: no spaces between Chinese words."""
    out = ""
    for j, p in enumerate(parts):
        if j and not (has_cjk(ws[j - 1]["w"][-1:]) or has_cjk(ws[j]["w"][:1])):
            out += " "
        out += p
    return out


def write_ass(res, style, path, W=1080, H=1920, bottom=None):
    sub, pal = style["subtitles"], style["palette"]
    margin_v = int(H * (1 - (bottom if bottom is not None else sub["position_y_ratio"])))
    font_name = style.get("fonts", {}).get("subtitle") or "Playfair Display"
    if font_name in ("Playfair Display", "Playfair Display SemiBold"):
        font_name = "Playfair Display"
    if any(has_cjk(w["w"]) for ph in res["subtitles"] for w in ph["words"]):
        from . import cjk
        f = cjk.find()
        if f:
            font_name = f[2]  # Chinese subtitles need a font with Chinese characters
    outline = int(sub.get("outline_px", 0) or 0)
    boxed = sub.get("box", True)
    border_style, border_w = (3, 14) if boxed else (1, outline)
    edge = ass_color(sub["box_color"], 0x10) if boxed else ass_color(sub.get("outline_color", "#000000"))
    head = f"""[Script Info]
ScriptType: v4.00+
PlayResX: {W}
PlayResY: {H}
WrapStyle: 2
ScaledBorderAndShadow: yes

[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
Style: Cap,{font_name},{sub['font_size']},{ass_color(sub['text_color'])},{ass_color(sub['text_color'])},{edge},{edge},0,0,0,0,100,100,0,0,{border_style},{border_w},{0 if boxed else 2},2,60,60,{margin_v},1

[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
"""
    cream, gold, muted = ass_color(sub["text_color"]), ass_color(sub["active_word_color"]), ass_color(sub["upcoming_word_color"])
    if sub.get("mode") == "phrase":  # reference shows whole phrases without a moving word highlight
        gold = muted = cream
    lines = []
    for ph in (res["subtitles"] if sub.get("enabled", True) else []):
        ws = ph["words"]
        for k, w in enumerate(ws):
            t0 = w["t0"] if k else ph["t0"]
            t1 = ws[k + 1]["t0"] if k + 1 < len(ws) else ph["t1"]
            if t1 - t0 < 0.02:
                continue
            parts = []
            for j, x in enumerate(ws):
                col = cream if j < k else gold if j == k else muted
                txt = x["w"].replace("{", "(").replace("}", ")")
                if sub.get("uppercase"):
                    txt = txt.upper()
                parts.append(f"{{\\c{col}}}{txt}")
            anim = "{\\fscx92\\fscy92\\t(0,90,\\fscx100\\fscy100)}" if k == 0 else ""
            lines.append(f"Dialogue: 0,{_ts(t0)},{_ts(t1)},Cap,,0,0,0,,{anim}{_join_tagged(parts, ws)}")
    Path(path).write_text(head + "\n".join(lines) + "\n", encoding="utf-8")
    return path


def write_srt(res, path):
    out = []
    def ts(t):
        ms = int(round(t * 1000))
        return f"{ms // 3600000:02d}:{ms // 60000 % 60:02d}:{ms // 1000 % 60:02d},{ms % 1000:03d}"
    for i, ph in enumerate(res["subtitles"], 1):
        out.append(f"{i}\n{ts(ph['t0'])} --> {ts(ph['t1'])}\n{join_words([w['w'] for w in ph['words']])}\n")
    Path(path).write_text("\n".join(out), encoding="utf-8")
    return path


# ------------------------------------------------------------------ helpers

def _grade_filter(g):
    w = g.get("warmth", 0)
    f = (f"eq=contrast={g.get('contrast', 1)}:saturation={g.get('saturation', 1)}:brightness={g.get('brightness', 0)}"
         f":gamma={g.get('gamma', 1)},colorbalance=rs={w:.3f}:gs={w / 3:.3f}:bs={-w:.3f}:rm={w / 2:.3f}:bm={-w / 2:.3f}")
    if g.get("vignette", 0) > 0:
        f += f",vignette=angle={0.2 + 0.6 * g['vignette']:.3f}"
    return f


def _loudnorm_params(path, I, TP):
    p = run([FFMPEG, "-hide_banner", "-nostats", "-i", str(path), "-vn", "-af",
             f"loudnorm=I={I}:TP={TP}:LRA=11:print_format=json", "-f", "null", "-"])
    m = re.search(r"\{[^{}]*\"input_i\"[^{}]*\}", p.stderr, re.S)
    if not m:
        return f"loudnorm=I={I}:TP={TP}:LRA=11"
    d = json.loads(m.group(0))
    if d["input_i"] in ("-inf", "inf"):
        return f"loudnorm=I={I}:TP={TP}:LRA=11"
    return (f"loudnorm=I={I}:TP={TP}:LRA=11:measured_I={d['input_i']}:measured_TP={d['input_tp']}:"
            f"measured_LRA={d['input_lra']}:measured_thresh={d['input_thresh']}:offset={d['target_offset']}:linear=true")


def _mix_audio(fc, inputs, n, base, au, res, cta, total, music_path, sfx_paths, voice_in="[0:a]", keep_voice=False):
    """Voice, music with ducking, sound effects and the limiter. keep_voice: the voice is left exactly as recorded
    (no loudness change, no fade) and the music/effects are set relative to its real level instead."""
    if keep_voice:
        from ..util import loudness
        li = loudness(base).get("integrated_lufs")
        off = max(-25.0, min(10.0, (li - au.get("voice_lufs", -15)))) if isinstance(li, (int, float)) else 0.0
        au = dict(au, music_db=au.get("music_db", -27) + off, sfx_db=au.get("sfx_db", -22) + off)
        fc.append(f"{voice_in}aresample=48000,asplit=2[voice][key]")
    else:
        ln = _loudnorm_params(base, au.get("voice_lufs", -15), au.get("voice_tp", -3))
        fc.append(f"{voice_in}{ln},aresample=48000,asplit=2[voice][key]")
    mix = ["[voice]"]
    if au.get("music") == "library":
        mpath = au.get("music_path")
    elif au.get("music") in ("generated_pad", "auto"):
        mpath = music_path or sfx_paths.get("generated_pad")  # default music from Settings, else generated pad
    else:
        mpath = None
    if mpath and au.get("music") != "none":
        inputs += ["-stream_loop", "-1", "-i", str(mpath)]
        fc.append(f"[{n}:a]atrim=duration={total:.3f},aresample=48000,volume={au.get('music_db', -27)}dB,"
                  f"afade=t=in:d=0.8,afade=t=out:st={max(0, total - 1.5):.3f}:d=1.5[mus]")
        if au.get("duck", True):
            fc.append("[mus][key]sidechaincompress=threshold=0.03:ratio=6:attack=15:release=350:makeup=1[mduck]")
            mix.append("[mduck]")
        else:
            fc.append("[key]anullsink")
            mix.append("[mus]")
        n += 1
    else:
        fc.append("[key]anullsink")
    kinds = {}
    for e in res["sfx"]:
        if e["t"] < total - 0.05 and e["kind"] in sfx_paths:
            kinds.setdefault(e["kind"], []).append(e["t"])
    if cta:
        kinds.setdefault("notify", []).append(cta["t"] + 0.1)
    for kind, times in kinds.items():
        inputs += ["-i", str(sfx_paths[kind])]
        labels = [f"s_{kind}_{j}" for j in range(len(times))]
        fc.append(f"[{n}:a]aresample=48000,volume={au.get('sfx_db', -22)}dB,asplit={len(times)}" + "".join(f"[{l}i]" for l in labels)
                  if len(times) > 1 else f"[{n}:a]aresample=48000,volume={au.get('sfx_db', -22)}dB[{labels[0]}i]")
        for l, tt in zip(labels, times):
            ms = int(max(0, tt - (0.18 if kind == "whoosh" else 0)) * 1000)
            fc.append(f"[{l}i]adelay={ms}|{ms}[{l}]")
            mix.append(f"[{l}]")
        n += 1
    fc.append(f"{''.join(mix)}amix=inputs={len(mix)}:normalize=0:dropout_transition=0,"
              "alimiter=limit=0.89:level=false,"  # only touches peaks that would clip
              + ("" if keep_voice else f"afade=t=out:st={max(0, total - 1.0):.3f}:d=1.0,") +
              f"atrim=duration={total:.3f}[aout]")


# ------------------------------------------------------------------ render

def render(edl, style, workdir: Path, out_path: Path, preview=False, music_path=None, log=print, crf=18, preset="medium"):
    workdir = Path(workdir)
    tmp = workdir / ("render_preview" if preview else "render_final")
    if tmp.exists():
        shutil.rmtree(tmp)
    tmp.mkdir(parents=True)
    W, H, fps = edl["canvas"]["width"], edl["canvas"]["height"], edl["canvas"]["fps"]
    res = resolved(edl)
    total = res["duration"]
    if total <= 0 or not edl["segments"]:
        raise StageError("The edit has no shots. Add at least one scene in the timeline.")
    src = edl["source"]
    xenc = ["-c:v", "libx264", "-preset", "veryfast", "-crf", "15", "-pix_fmt", "yuv420p", "-g", str(fps)]
    face = detect_face(src, workdir)
    log("Face " + (f"found at {face['top']:.2f}-{face['bottom']:.2f} of the height" if face.get("detected")
                   else "position assumed (install opencv-python-headless for detection)"))

    # ---- A: cut + reframe each shot
    log(f"Cutting {len(edl['segments'])} shots")
    listfile = tmp / "concat.txt"
    with open(listfile, "w") as lf:
        for i, s in enumerate(edl["segments"]):
            z = max(1.0, float(s.get("zoom", 1.0)))
            cw, ch = int(W / z) // 2 * 2, int(H / z) // 2 * 2
            x, y = (W - cw) // 2, crop_y(face, z, H, ch)
            d = s["src_out"] - s["src_in"]
            vf = f"crop={cw}:{ch}:{x}:{y},scale={W}:{H}:flags=lanczos,setsar=1,fps={fps}"
            af = f"afade=t=in:d=0.012,afade=t=out:st={max(0, d - 0.015):.3f}:d=0.015"
            seg = tmp / f"seg_{i:03d}.mp4"
            ffmpeg("-ss", f"{s['src_in']:.3f}", "-i", src, "-t", f"{d:.3f}", "-vf", vf, "-af", af, *xenc,
                   "-c:a", "pcm_s16le", "-ar", "48000", "-ac", "2", str(seg.with_suffix(".mov")))
            lf.write(f"file '{seg.with_suffix('.mov').name}'\n")
    base = tmp / "base.mov"
    ffmpeg("-f", "concat", "-safe", "0", "-i", str(listfile), "-c", "copy", str(base))
    total = probe(base)["duration"] or total

    # ---- B: overlay assets
    sfx_paths = sfx.ensure_assets()
    inputs, fc, n = ["-i", str(base)], [], 1
    fc.append(f"[0:v]{_grade_filter(edl.get('grade', {}))},format=yuv420p[v0]")
    cur = "v0"
    card = style["broll"]["card"]
    cwid = int(W * card["width_ratio"]) // 2 * 2
    chei = int(cwid * 0.75) // 2 * 2
    zooms = sorted({max(1.0, float(s.get("zoom", 1.0))) for s in edl["segments"]})
    head = head_top(face, zooms, H)  # nothing may cover the presenter's face or body: overlays stay above this line
    seg_t, acc = [], 0.0  # output time span and zoom of each shot, so each B-roll box is sized for the framing under it
    for sg in edl["segments"]:
        dd = sg["src_out"] - sg["src_in"]
        seg_t.append((acc, acc + dd, max(1.0, float(sg.get("zoom", 1.0)))))
        acc += dd
    card_files, said = {}, set()
    card_spans = []  # (start, end, bottom px of the box or None for full screen): titles must not overlap these

    def head_at(t0, t1):  # top of the head for the shots shown between t0 and t1 (None: face not found)
        return head_top(face, [z for a0, a1, z in seg_t if a0 < t1 and a1 > t0] or zooms, H)

    def card_box(t0, t1):
        """(width, height, top y, files) for a box shown t0..t1, or None when it can only go full screen."""
        cw, chh, y = cwid, chei, card["y_ratio"]
        if face.get("detected"):
            hd = head_at(t0, t1)
            y = min(card["y_ratio"], 0.05)
            avail = (hd - 0.02 - y) * H
            if avail < 0.14 * H:
                return None
            if avail < chh:
                chh = int(avail) // 2 * 2
                cw = int(chh / 0.75) // 2 * 2
        if (cw, chh) not in card_files:
            k = len(card_files)
            card_files[(cw, chh)] = (graphics.card_mask(cw, chh, card["corner_radius"], tmp / f"card_mask{k}.png"),
                                     graphics.card_frame(cw, chh, card["corner_radius"], card["border_px"],
                                                         card["border_color"], tmp / f"card_frame{k}.png"))
            if face.get("detected"):
                log(f"B-roll box {cw}x{chh} placed above your head, clear of your face and body")
        return cw, chh, y, card_files[(cw, chh)]

    for i, b in enumerate(res["broll"]):
        t, d = b["t"], b["dur"]
        if t >= total - 0.1:
            continue
        d = min(d, total - t)
        if b.get("media") == "image":
            inputs += ["-loop", "1", "-t", f"{d + 0.1:.3f}", "-i", b["path"]]
            trim = f"trim=duration={d:.3f},setpts=PTS-STARTPTS"
        else:
            inputs += ["-stream_loop", "-1", "-i", b["path"]]
            trim = f"trim=start={b.get('in', 0):.3f}:duration={d:.3f},setpts=PTS-STARTPTS"
        vin = n
        n += 1
        fade = f"fade=t=in:st=0:d=0.12:alpha=1,fade=t=out:st={max(0, d - 0.12):.3f}:d=0.12:alpha=1"
        bst = style["broll"]
        box = None if b.get("mode") == "full" else card_box(t, t + d)
        if box is None and b.get("mode") != "full" and "full" not in said:
            said.add("full")
            log("Some B-roll is shown full screen because there is no room for a box above your head")
        if box is None:
            zoom = ""
            if bst.get("full_motion") == "slow_zoom":  # Ken Burns push-in like the reference
                nf = max(1, int(d * fps))
                zoom = (f"scale=w='trunc({W}*(1+0.08*n/{nf})/2)*2':h='trunc({H}*(1+0.08*n/{nf})/2)*2':eval=frame,"
                        f"crop={W}:{H},")
            fc.append(f"[{vin}:v]{trim},fps={fps},scale={W}:{H}:force_original_aspect_ratio=increase,crop={W}:{H},{zoom}"
                      f"setsar=1,{_grade_filter(edl.get('grade', {}))},format=yuva420p,{fade},setpts=PTS+{t:.3f}/TB[b{i}]")
            fc.append(f"[{cur}][b{i}]overlay=0:0:eof_action=pass:enable='between(t,{t:.3f},{t + d:.3f})'[vb{i}]")
        else:
            cwid_b, chei_b, y_card, (mask, (frame, pad)) = box
            inputs += ["-loop", "1", "-t", f"{d + 0.1:.3f}", "-i", str(mask)]
            min_ = n
            n += 1
            inputs += ["-loop", "1", "-t", f"{d + 0.1:.3f}", "-i", str(frame)]
            fin = n
            n += 1
            fc.append(f"[{vin}:v]{trim},fps={fps},scale={cwid_b}:{chei_b}:force_original_aspect_ratio=increase,"
                      f"crop={cwid_b}:{chei_b},setsar=1,format=yuva420p[bc{i}]")
            fc.append(f"[{min_}:v]format=gray,trim=duration={d:.3f},setpts=PTS-STARTPTS[bm{i}]")
            fc.append(f"[bc{i}][bm{i}]alphamerge[ba{i}]")
            fc.append(f"[{fin}:v]format=rgba,trim=duration={d:.3f},setpts=PTS-STARTPTS[bf{i}]")
            fc.append(f"[bf{i}][ba{i}]overlay={pad}:{pad}:format=auto,format=yuva420p,{fade},setpts=PTS+{t:.3f}/TB[b{i}]")
            x = (W - cwid_b) // 2 - pad
            y0 = int(H * y_card) - pad
            motion = bst.get("card_motion", "pop_in")
            if motion == "cut":
                yexp = f"{y0}"
            elif motion == "slide_in":
                yexp = f"{y0}-260*pow(max(0\\,1-(t-{t:.3f})/0.3)\\,2)"
            else:
                yexp = f"{y0}-50*max(0\\,1-(t-{t:.3f})/0.22)"
            fc.append(f"[{cur}][b{i}]overlay=x={x}:y='{yexp}':eof_action=pass:enable='between(t,{t:.3f},{t + d:.3f})'[vb{i}]")
            card_spans.append((t, t + d, y0 + chei_b + 2 * pad))
        if box is None:
            card_spans.append((t, t + d, None))  # full screen
        cur = f"vb{i}"

    # subtitles
    cap_bottom = caption_bottom(style, face, zooms, H)
    log(f"Captions placed with their bottom at {cap_bottom:.2f} of the height (clear of the face)")
    ass = None
    if not edl.get("subtitles_off"):
        sstyle = style
        if edl.get("subtitles_off") is False and not style["subtitles"].get("enabled", True):
            # you chose subtitles for this video: they are shown even when the editing reference had none
            sstyle = {**style, "subtitles": {**style["subtitles"], "enabled": True}}
            log("Showing your chosen subtitles (the editing reference itself has none)")
        ass = write_ass(res, sstyle, tmp / "subs.ass", W, H, bottom=cap_bottom)
        fc.append(f"[{cur}]subtitles=filename='{ass}':fontsdir='{FONTS_DIR}'[vs]")
        cur = "vs"
    else:
        log("No subtitles (turned off for this video)")

    # titles
    tcfg = style["titles"]
    cta0 = res["cta"]["t"] if res.get("cta") else total
    for i, ti in enumerate(res["titles"]):
        t, d = ti["t"], min(ti["dur"], max(0.2, total - ti["t"]))
        png = tmp / f"title_{i}.png"
        if ti["kind"] == "hook":
            graphics.hook_title(ti["text"], ti.get("sub", ""), style, png, W)
            y = int(H * 0.06)
            if head is not None:
                y = _above_head(png, y, head_at(t, t + d), H)
        else:
            graphics.keyword_bar(ti["text"], ti.get("sub", ""), style, png, W)
            y = int(H * tcfg["position_y_ratio"])
            if head is not None:  # keep title text above the head, never across the face or body
                y = _above_head(png, y, head_at(t, t + d), H)
        # never on top of a B-roll picture: go under the box if there is room above the head, else wait until it ends
        from PIL import Image
        bb = Image.open(png).getbbox() or (0, 0, 0, 0)
        ok = False
        for _ in range(4):
            hit = [c for c in card_spans if c[0] < t + d and c[1] > t]
            if not hit:
                ok = True
                break
            if all(c[2] is not None for c in hit):
                below = max(c[2] for c in hit) + int(0.01 * H) - bb[1]
                limit = int(((head_at(t, t + d) if head is not None else 0.62) - 0.015) * H)
                if max(y, below) + bb[3] <= limit:
                    y, ok = max(y, below), True
                    break
            t = max(c[1] for c in hit) + 0.05
            d = min(ti["dur"], cta0 - 0.1 - t)
            if d < 0.6:
                break
        if not ok:
            log(f"Title '{ti['text']}' left out: no free moment next to the B-roll")
            continue
        inputs += ["-loop", "1", "-t", f"{d + 0.1:.3f}", "-i", str(png)]
        fc.append(f"[{n}:v]format=yuva420p,trim=duration={d:.3f},fade=t=in:st=0:d=0.1:alpha=1,"
                  f"fade=t=out:st={max(0, d - 0.15):.3f}:d=0.15:alpha=1,setpts=PTS+{t:.3f}/TB[t{i}]")
        yexp = f"{y}-30*max(0\\,1-(t-{t:.3f})/0.18)"
        fc.append(f"[{cur}][t{i}]overlay=x=(W-w)/2:y='{yexp}':eof_action=pass:enable='between(t,{t:.3f},{t + d:.3f})'[vt{i}]")
        cur = f"vt{i}"
        n += 1

    # CTA
    cta = res.get("cta")
    if cta:
        t, d = cta["t"], total - cta["t"]
        png = graphics.cta_card(cta["text"], cta.get("sub", ""), style, tmp / "cta.png", W)
        cta_y = _above_head(png, int(H * 0.07), head_at(t, t + d), H) if head is not None else int(H * 0.07)
        inputs += ["-loop", "1", "-t", f"{d + 0.1:.3f}", "-i", str(png)]
        fc.append(f"[{n}:v]format=yuva420p,trim=duration={d:.3f},fade=t=in:st=0:d=0.2:alpha=1,setpts=PTS+{t:.3f}/TB[cta]")
        fc.append(f"[{cur}][cta]overlay=x=(W-w)/2:y={cta_y}:eof_action=pass:enable='gte(t,{t:.3f})'[vc]")
        cur = "vc"
        n += 1
        fadeout = cta.get("fade", 1.0)
        fc.append(f"[{cur}]fade=t=out:st={max(0, total - fadeout):.3f}:d={fadeout:.3f}[vf]")
        cur = "vf"
    if preview:
        fc.append(f"[{cur}]scale={W // 2}:{H // 2}[vp]")
        cur = "vp"

    # ---- C: audio mix
    au = edl["audio"]
    if au.get("original"):  # own recording: your voice stays exactly as recorded; music and effects go underneath
        voice_in = "[0:a]"
        if len(edl["segments"]) and all(abs(a["src_out"] - b["src_in"]) < 1e-3 for a, b in zip(edl["segments"], edl["segments"][1:])) \
                and edl["segments"][0]["src_in"] == 0:  # one continuous take: use the recording's own audio track
            inputs += ["-i", str(src)]
            fc.append(f"[{n}:a]atrim=duration={total:.3f},asetpts=PTS-STARTPTS[vsrc]")
            voice_in = "[vsrc]"
            n += 1
        if au.get("music") == "none" and not au.get("sfx_on", True):
            fc.append(f"{voice_in}aresample=48000,atrim=duration={total:.3f}[aout]")
            log("Keeping your original sound (no music, effects or volume changes)")
        else:
            _mix_audio(fc, inputs, n, base, au, res, cta, total, music_path, sfx_paths, voice_in=voice_in, keep_voice=True)
            log("Your voice is kept as recorded; music and sound effects added underneath like the reference")
    else:
        _mix_audio(fc, inputs, n, base, au, res, cta, total, music_path, sfx_paths)

    script = tmp / "filter.txt"
    script.write_text(";\n".join(fc))
    venc = (["-c:v", "libx264", "-preset", "ultrafast", "-crf", "28"] if preview else
            ["-c:v", "libx264", "-preset", preset, "-crf", str(crf), "-profile:v", "high", "-level", "4.2"])
    log(f"Compositing {len(res['broll'])} B-roll, {len(res['titles'])} titles, {len(res['subtitles'])} captions")
    ffmpeg(*inputs, _filter_script_flag(), str(script), "-map", f"[{cur}]", "-map", "[aout]",
           *venc, "-pix_fmt", "yuv420p", "-r", str(fps), "-c:a", "aac", "-b:a", "192k", "-ar", "48000",
           "-t", f"{total:.3f}", "-movflags", "+faststart", str(out_path), timeout=7200)
    if not preview:
        if ass:
            write_srt(res, out_path.with_suffix(".srt"))
            shutil.copy(ass, out_path.with_suffix(".ass"))
    return out_path
