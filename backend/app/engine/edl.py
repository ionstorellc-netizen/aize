"""Edit Decision List: the single source of truth that the editor agent writes, the timeline UI edits,
and the renderer turns into an MP4. Everything that sits on spoken words is anchored to SOURCE time
(src_t), so cutting/trimming/reordering shots keeps overlays and subtitles locked to the words.
"""
import re

from ..util import has_cjk, join_words
import uuid

NICHE_TERMS = [
    "amazon fba", "amazon fbm", "fba", "fbm", "private label", "brand launch", "shopify", "dropshipping",
    "automation", "ai", "product hunting", "winning product", "alibaba", "1688", "yiwu", "guangzhou",
    "china", "sourcing", "wholesale", "factory", "manufacturer", "packaging", "branding", "ppc", "listing",
    "shipping", "mentorship", "training", "course", "video courses", "seller central", "profit", "supplier",
    "business", "e-commerce", "ecommerce", "inventory", "warehouse",
]


def _id():
    return uuid.uuid4().hex[:8]


def _norm(w):
    return re.sub(r"[^\w']", "", w.lower())


# ------------------------------------------------------------------ cleanup passes

def remove_stutters(words):
    """Drop the first copy of immediately repeated 2-6 word runs ("ke upar business start, ke upar business start")."""
    keep = [True] * len(words)
    n = [_norm(w["w"]) for w in words]
    i = 0
    while i < len(words):
        hit = False
        for k in range(6, 1, -1):
            if i + 2 * k <= len(words) and n[i:i + k] == n[i + k:i + 2 * k] and all(n[i:i + k]):
                for j in range(i, i + k):
                    keep[j] = False
                i += k
                hit = True
                break
        if not hit:
            i += 1
    return [w for w, k in zip(words, keep) if k]


def sentences(words):
    """Group words into sentences using punctuation and pauses."""
    out, cur = [], []
    for i, w in enumerate(words):
        cur.append(w)
        nxt = words[i + 1] if i + 1 < len(words) else None
        gap = (nxt["s"] - w["e"]) if nxt else 1
        if re.search(r"[.?!]$", w["w"]) or gap > 0.6 or (len(cur) >= 18 and re.search(r",$", w["w"])):
            out.append(cur)
            cur = []
    if cur:
        out.append(cur)
    return [{"id": i, "words": s, "s": s[0]["s"], "e": s[-1]["e"], "text": " ".join(x["w"] for x in s)}
            for i, s in enumerate(out)]


def trim_redundant(sents, max_s, keep_ids=None):
    """Bring the talk under max_s seconds by dropping the most repetitive sentences (never the first or last two)."""
    if keep_ids is not None:
        return [s for s in sents if s["id"] in set(keep_ids)]
    total = lambda ss: sum(s["e"] - s["s"] + 0.1 for s in ss)
    cur = list(sents)
    if total(cur) <= max_s:
        return cur
    stop = {"hai", "hain", "ke", "ki", "ka", "ko", "se", "me", "mein", "aur", "to", "toh", "jo", "the", "a", "and",
            "you", "will", "kar", "karna", "karne", "is", "it", "be", "ek", "yeh", "ye", "woh", "wo", "bhi", "nahi"}
    while total(cur) > max_s and len(cur) > 4:
        seen, scores = set(), []
        for idx, s in enumerate(cur):
            toks = {_norm(w["w"]) for w in s["words"]} - stop - {""}
            overlap = len(toks & seen) / max(1, len(toks))
            seen |= toks
            if 0 < idx < len(cur) - 2:
                scores.append((overlap, -(s["e"] - s["s"]), idx))
        if not scores:
            break
        scores.sort(reverse=True)
        cur.pop(scores[0][2])
    return cur


# ------------------------------------------------------------------ build

def _timeline_segments(islands, pad, tl, framings, pattern):
    """Shots that change framing at the same relative moments as the reference. Pause removal still makes jump
    cuts, but a jump cut keeps the current framing unless the reference re-frames there too."""
    est = sum(isl[-1]["e"] - isl[0]["s"] + 2 * pad for isl in islands)
    targets = sorted(f * est for f in tl.get("reframes", []))
    segs, k, out_t, last_cut = [], 0, 0.0, 0.0
    for isl in islands:
        base = out_t + pad - isl[0]["s"]  # output time of a source time inside this island
        cuts = [0]
        for j in range(1, len(isl)):
            t_out = base + isl[j]["s"]
            if any(last_cut + 0.8 < tg <= t_out for tg in targets) and t_out - last_cut >= 0.8:
                cuts.append(j)
                last_cut = t_out
        cuts.append(len(isl))
        for a, b in zip(cuts, cuts[1:]):
            src_in = isl[a]["s"] - pad if a == 0 else (isl[a - 1]["e"] + isl[a]["s"]) / 2
            src_out = isl[b - 1]["e"] + pad if b == len(isl) else (isl[b - 1]["e"] + isl[b]["s"]) / 2
            if a > 0:
                k += 1  # a reference re-frame inside the island
            name = pattern[k % len(pattern)]
            segs.append({"id": _id(), "src_in": round(max(0.0, src_in), 3), "src_out": round(src_out, 3),
                         "framing": name, "zoom": framings[name], "push": True, "transition": "cut"})
        out_t += isl[-1]["e"] - isl[0]["s"] + 2 * pad
        # a jump cut between islands only changes framing when the reference re-frames near here
        if any(abs(tg - out_t) < 0.6 for tg in targets):
            k += 1
            last_cut = out_t
    return segs


def _place_on_timeline(edl, tl, total, broll_plan, style, tmap, tinv, kept_words, kw_list, hook_on):
    """Follow the reference's B-roll rhythm (how many clips, how long, box or full screen) and its title moments, but
    show every clip exactly when the words it illustrates are spoken, and never put a title on top of a clip."""
    cta_fade = style["cta"].get("end_fade_s", 1.2)
    cands = []
    for it in broll_plan or []:
        t = tmap(it["src_t"])
        if t is not None:
            cands.append({**it, "_t": t})
    # each clip appears when its words are spoken; the reference decides how many clips, how long and box/full screen
    used, spans = set(), []
    hook_end = (style["titles"]["duration_s"] + 0.2) if hook_on else 0.0
    end_lim = total - cta_fade * 0.5
    slots = sorted(tl.get("broll", []), key=lambda x: x["s"])
    for slot in slots:
        want = (slot["e"] - slot["s"]) * total
        if want < 0.5:
            continue
        s_ref = slot["s"] * total
        free_i = [i for i in range(len(cands)) if i not in used]
        if not free_i:
            break
        best = min(free_i, key=lambda i: abs(cands[i]["_t"] - s_ref))
        c = cands[best]
        s0 = max(c["_t"] - 0.1, hook_end)
        for a0, b0 in sorted(spans):  # don't run into a clip already placed
            if s0 < b0 + 0.15 and s0 + 0.8 > a0:
                s0 = b0 + 0.15
        dur = max(1.2, min(want, 4.5))
        nxt = [a0 for a0, b0 in spans if a0 > s0]
        e0 = min(s0 + dur, end_lim, (min(nxt) - 0.15) if nxt else 1e9)
        if e0 - s0 < 0.8 or s0 - c["_t"] > 1.2:  # no room near its words: skip rather than show it at the wrong moment
            continue
        used.add(best)
        spans.append((s0, e0))
        src_t = tinv(s0 + 1e-3)
        if src_t is None:
            continue
        mode = slot["mode"]
        edl["broll"].append({"id": _id(), "src_t": round(src_t, 3), "dur": round(e0 - s0, 2), "path": c["path"],
                             "media": c.get("media", "video"), "mode": mode, "label": c.get("label", ""),
                             "query": c.get("query", ""), "asset_id": c.get("asset_id"), "source": c.get("source", ""),
                             "in": c.get("in", 0.0), "sentence": c.get("sentence", ""), "words": c.get("anchor_words", "")})
        edl["sfx"].append({"id": _id(), "src_t": round(src_t, 3), "kind": "whoosh" if mode == "full" else "pop"})
    # titles: the reference's big-title moments, worded from what is said at that moment
    lowered = [_norm(w["w"]) for w in kept_words]
    word_t = [tmap(w["s"]) for w in kept_words]
    used_kw = set()
    for f in tl.get("titles", []):
        t = f * total
        if t < ((style["titles"]["duration_s"] + 0.3) if hook_on else 0.3) or t > total - style["cta"]["duration_s"]:
            continue  # the opening title is the hook; the end belongs to the CTA
        label, at = None, None
        for idx, w in enumerate(kept_words):  # a script keyword spoken within ~3 s
            if word_t[idx] is None or abs(word_t[idx] - t) > 3.0:
                continue
            for term in kw_list:
                parts = term.split()
                if term not in used_kw and lowered[idx:idx + len(parts)] == [_norm(x) for x in parts]:
                    label, at = " ".join(x["w"] for x in kept_words[idx:idx + len(parts)]).strip(",.?!"), idx
                    used_kw.add(term)
                    break
            if label:
                break
        if not label:  # otherwise the longest word being said right then
            near = [i for i, x in enumerate(word_t) if x is not None and abs(x - t) < 1.2]
            if not near:
                continue
            at = max(near, key=lambda i: len(_norm(kept_words[i]["w"])))
            label = kept_words[at]["w"].strip(",.?!")
        if at is not None and word_t[at] is not None:
            t = word_t[at]  # the title pops when its word is said
        clash = lambda t0: any(t0 < b0 + 0.1 and t0 + 1.4 > a0 - 0.1 for a0, b0 in spans)
        if clash(t):  # never on top of a B-roll picture: right after it if the word is still close, else leave it out
            later = min((b0 + 0.12 for a0, b0 in spans if b0 + 0.12 > t and not clash(b0 + 0.12)), default=None)
            if later is None or later - t > 1.5 or later > total - style["cta"]["duration_s"]:
                continue
            t = later
        src_t = tinv(t + 1e-3)
        if src_t is None:
            continue
        spans.append((t, t + 1.4))
        edl["titles"].append({"id": _id(), "kind": "keyword", "src_t": round(src_t, 3), "dur": 1.4, "text": label, "sub": ""})
        edl["sfx"].append({"id": _id(), "src_t": round(src_t, 3), "kind": "click"})


def build(transcript, style, source_path, script=None, broll_plan=None, cta=None, max_duration=50.0,
          keep_sentence_ids=None, hook=None, as_recorded=False):
    """as_recorded: your own video is used exactly as filmed (no cuts, pause removal, trims or zooms);
    only B-roll, titles and subtitles go on top."""
    pace = style["pacing"]
    words = transcript["words"] if as_recorded else remove_stutters(transcript["words"])
    sents = sentences(words)
    kept = sents if as_recorded else trim_redundant(sents, max_duration - 0.5, keep_sentence_ids)
    kept_words = [w for s in kept for w in s["words"]]

    # 1) speech islands -> jump cuts
    islands, cur = [], [kept_words[0]] if kept_words else []
    for a, b in zip(kept_words, kept_words[1:]):
        if b["s"] - a["e"] > pace["remove_pauses_longer_than"] or b["s"] < a["e"] - 0.01:
            islands.append(cur)
            cur = []
        cur.append(b)
    if cur:
        islands.append(cur)
    pad = pace["keep_padding"]

    # 2) split islands into shots of 3..6 s on word boundaries, assign framing pattern
    lo, hi = pace["angle_change_every_s"]
    framings = {f["name"]: f["zoom"] for f in style["camera"]["framings"]}
    pattern = style["camera"]["framing_pattern"]
    tl = style.get("timeline") if style.get("match") == "timeline" else None
    segments, k = [], 0
    end = float(transcript.get("duration") or (kept_words[-1]["e"] + 0.5 if kept_words else 0))
    if as_recorded:  # one continuous take: shots (zooms/reframes) follow the reference, but nothing is cut out
        islands = [kept_words] if kept_words else []
    if tl and islands:
        segments = _timeline_segments(islands, pad, tl, framings, pattern)
    for isl in (islands if not tl else []):
        start_i = 0
        while start_i < len(isl):
            j = start_i
            while j + 1 < len(isl) and isl[j + 1]["e"] - isl[start_i]["s"] < hi:
                j += 1
                if isl[j]["e"] - isl[start_i]["s"] >= lo and re.search(r"[,.?!，。？！、]$", isl[j]["w"]):
                    break
            src_in = max(0.0, isl[start_i]["s"] - (pad if start_i == 0 else 0.0))
            src_out = isl[j]["e"] + (pad if j == len(isl) - 1 else 0.0)
            if j + 1 < len(isl):  # inner split: cut exactly between words
                mid = (isl[j]["e"] + isl[j + 1]["s"]) / 2
                src_out = mid
            if start_i > 0:
                src_in = segments[-1]["src_out"]
            name = pattern[k % len(pattern)]
            segments.append({"id": _id(), "src_in": round(src_in, 3), "src_out": round(src_out, 3),
                             "framing": name, "zoom": framings[name], "push": True, "transition": "cut"})
            k += 1
            start_i = j + 1
    if as_recorded:
        if not segments:
            segments = [{"id": _id(), "src_in": 0.0, "src_out": round(end, 3), "framing": "as_recorded", "zoom": 1.0,
                         "push": False, "transition": "cut"}]
        segments[0]["src_in"], segments[-1]["src_out"] = 0.0, round(max(end, segments[-1]["src_out"]), 3)
        for a, b in zip(segments, segments[1:]):  # no gaps: every moment of the recording stays in
            b["src_in"] = a["src_out"]
    # avoid overlaps between consecutive islands
    for a, b in zip(segments, segments[1:]):
        if b["src_in"] < a["src_out"]:
            m = round((a["src_out"] + b["src_in"]) / 2, 3)
            a["src_out"], b["src_in"] = m, m

    edl = {"version": 1, "canvas": style["canvas"], "source": str(source_path), "segments": segments,
           "broll": [], "titles": [], "subtitles": [], "sfx": [], "cta": None,
           "audio": {"music": "generated_pad", "music_path": None, "music_db": style["audio"]["music_db"],
                     "sfx_db": style["audio"]["sfx_db"], "voice_lufs": style["audio"]["voice_target_lufs"],
                     "voice_tp": style["audio"]["voice_true_peak_db"], "duck": style["audio"]["duck_music_during_speech"]},
           "grade": dict(style["grade"]), "style_name": style.get("name"), "dropped_sentences":
               [s["text"] for s in sents if s not in kept]}
    total = timeline_duration(edl)

    # 3) subtitles (phrase chunks), anchored to source time
    sub = style["subtitles"]
    phrases, cur = [], []
    for i, w in enumerate(kept_words):
        cur.append(w)
        nxt = kept_words[i + 1] if i + 1 < len(kept_words) else None
        joined = join_words([x["w"] for x in cur])
        text_len = len(joined) + sum(1 for c in joined if has_cjk(c))  # Chinese characters are about twice as wide
        brk = (len(cur) >= sub["max_words_per_line"] * (3 if has_cjk(w["w"]) else 1) or text_len >= sub["max_chars_per_line"]
               or re.search(r"[,.?!，。？！、]$", w["w"]) or nxt is None or nxt["s"] - w["e"] > 0.45)
        if brk:
            phrases.append(cur)
            cur = []
    for ph in phrases:
        edl["subtitles"].append({"id": _id(), "words": [{"w": x["w"], "s": x["s"], "e": x["e"]} for x in ph]})

    # 4) hook title on first shot
    tstyle = style["titles"]
    first_src = segments[0]["src_in"] if segments else 0
    hook_text = (hook or {}).get("text") or " ".join(w["w"] for w in kept_words[:4]).strip(",.?!")
    hook_sub = (hook or {}).get("sub", "")
    titles_on = tstyle.get("enabled", True)
    if tl:  # the reference decides whether the video opens on a big title
        titles_on = titles_on and any(f < 0.12 for f in tl.get("titles", [])) or (titles_on and not tl.get("titles"))
    if titles_on:
        edl["titles"].append({"id": _id(), "kind": "hook", "src_t": first_src, "dur": tstyle["duration_s"],
                              "text": hook_text, "sub": hook_sub})
    edl["sfx"].append({"id": _id(), "src_t": first_src, "kind": "impact"})

    # 5) overlays schedule: keyword callouts + B-roll, never overlapping each other
    busy = [(0.0, tstyle["duration_s"] + 0.3)] if titles_on else [(0.0, 1.0)]
    cta_len = style["cta"]["duration_s"]
    cta_start = max(0, total - cta_len)

    def free(t0, t1, spans=None):
        return t1 <= cta_start - 0.2 and all(t1 <= a or t0 >= b for a, b in (busy if spans is None else spans))

    tmap = make_src_to_tl(edl)
    tinv = make_tl_to_src(edl)
    if tl:
        kw = [k.lower() for k in ((script or {}).get("keywords") or [])] or NICHE_TERMS
        if tstyle.get("enabled", True):
            _place_on_timeline(edl, tl, total, broll_plan, style, tmap, tinv, kept_words, kw, titles_on)
        else:
            _place_on_timeline(edl, {**tl, "titles": []}, total, broll_plan, style, tmap, tinv, kept_words, kw, titles_on)
        broll_plan = []  # placed
        titles_on_kw = False
    else:
        titles_on_kw = titles_on
    # B-roll first (it is the priority visual layer)
    bst = style["broll"]
    gap_lo, gap_hi = bst["gap_s"]
    target = bst.get("coverage_target", 0.45)
    heavy = target >= 0.6  # B-roll-led reference: clips run back to back and continue under the CTA card
    min_gap = 0.15 if heavy else min(0.4, gap_lo * 0.5)
    end_limit = (total - style["cta"].get("end_fade_s", 1.2) - 0.2) if heavy else cta_start - 0.2
    min_ok = max(1.2, min(bst["min_len_s"], 2.0) * 0.75)
    head_end = busy[0][1]
    broll_spans = []
    covered = 0.0
    for i, item in enumerate(broll_plan or []):
        t0 = tmap(item["src_t"])
        if t0 is None:
            continue
        dur = max(bst["min_len_s"], min(bst["max_len_s"], item.get("dur", 2.2)))
        # start at the sentence, or slide a little later / trim, so a clip that overlaps the previous one still fits
        s0 = max(t0, head_end)
        for a, b in sorted(broll_spans):
            if s0 < b + min_gap and s0 + min_ok > a - min_gap:
                s0 = b + min_gap
        if s0 > t0 + max(1.5, dur * 0.6):
            continue
        nxt = min([a for a, _ in broll_spans if a >= s0] + [end_limit + min_gap])
        e0 = min(s0 + dur, nxt - min_gap, end_limit)
        if e0 - s0 < min_ok:
            continue
        dur = e0 - s0
        # keep B-roll close to the reference's share of screen time (running budget, a little headroom)
        if covered + dur > target * 1.25 * max(e0, total * 0.35) + 0.5:
            continue
        src_t = tinv(s0) if s0 > t0 + 1e-3 else item["src_t"]
        if src_t is None:
            continue
        covered += dur
        broll_spans.append((s0, e0))
        busy.append((s0, e0))
        edl["broll"].append({"id": _id(), "src_t": round(src_t, 3), "dur": round(dur, 2), "path": item["path"],
                             "media": item.get("media", "video"), "mode": item.get("mode", "card"),
                             "label": item.get("label", ""), "query": item.get("query", ""),
                             "asset_id": item.get("asset_id"), "source": item.get("source", ""),
                             "in": item.get("in", 0.0)})
        edl["sfx"].append({"id": _id(), "src_t": round(src_t, 3), "kind": "whoosh" if item.get("mode") == "full" else "pop"})
    title_spans = [busy[0]] if heavy else busy  # in B-roll-led styles the callouts sit on top of the B-roll

    # keyword callouts at first mention of niche terms / script keywords
    kw_list = [k.lower() for k in ((script or {}).get("keywords") or [])] or NICHE_TERMS
    used = set()
    lowered = [_norm(w["w"]) for w in kept_words]
    for idx, w in enumerate(kept_words if titles_on_kw else []):
        for term in kw_list:
            parts = term.split()
            if lowered[idx:idx + len(parts)] == [_norm(p) for p in parts] and term not in used:
                t0 = tmap(w["s"])
                if t0 is None or not free(t0, t0 + 1.4, title_spans):
                    continue
                used.add(term)
                title_spans.append((t0, t0 + 1.4))
                label = join_words([x["w"] for x in kept_words[idx:idx + len(parts)]]).strip(",.?!，。？！")
                edl["titles"].append({"id": _id(), "kind": "keyword", "src_t": w["s"], "dur": 1.4,
                                      "text": label, "sub": ""})
                edl["sfx"].append({"id": _id(), "src_t": w["s"], "kind": "click"})
                break
        if len(used) >= 6:
            break

    # 6) CTA over the last seconds
    c = cta or {}
    zh = any(has_cjk(w["w"]) for w in kept_words)
    edl["cta"] = {"text": c.get("text") or ("关注我，看更多" if zh else "Follow for more"),  # no 'comment X' bait
                  "sub": c.get("sub") or "", "dur": cta_len, "fade": style["cta"]["end_fade_s"]}
    return edl


# ------------------------------------------------------------------ time mapping

def timeline_duration(edl):
    return round(sum(s["src_out"] - s["src_in"] for s in edl["segments"]), 3)


def make_src_to_tl(edl):
    spans, t = [], 0.0
    for s in edl["segments"]:
        spans.append((s["src_in"], s["src_out"], t))
        t += s["src_out"] - s["src_in"]

    def f(src_t):
        for a, b, off in spans:
            if a - 1e-3 <= src_t < b:
                return round(off + (src_t - a), 3)
        return None
    return f


def make_tl_to_src(edl):
    spans, t = [], 0.0
    for s in edl["segments"]:
        d = s["src_out"] - s["src_in"]
        spans.append((t, t + d, s["src_in"]))
        t += d

    def f(tl):
        for a, b, src in spans:
            if a - 1e-3 <= tl < b:
                return round(src + (tl - a), 3)
        return None
    return f


def resolved(edl):
    """Timeline-time view used by the renderer and the UI."""
    f = make_src_to_tl(edl)
    total = timeline_duration(edl)
    out = {"duration": total, "segments": [], "broll": [], "titles": [], "subtitles": [], "sfx": []}
    t = 0.0
    for s in edl["segments"]:
        d = s["src_out"] - s["src_in"]
        out["segments"].append({**s, "t": round(t, 3), "dur": round(d, 3)})
        t += d
    for key in ("broll", "titles", "sfx"):
        for o in edl.get(key, []):
            tt = f(o["src_t"])
            if tt is not None:
                out[key].append({**o, "t": tt})
    for ph in edl.get("subtitles", []):
        ws = []
        for w in ph["words"]:
            a = f(w["s"])
            if a is None:
                continue
            b = f(max(w["s"], w["e"] - 0.01))
            ws.append({"w": w["w"], "t0": a, "t1": (b + 0.01) if b is not None else a + (w["e"] - w["s"])})
        if ws:
            out["subtitles"].append({"id": ph["id"], "t0": ws[0]["t0"], "t1": ws[-1]["t1"], "words": ws})
    # make phrases continuous until the next one starts (no flicker), but cap holds
    subs = out["subtitles"]
    for a, b in zip(subs, subs[1:]):
        if 0 < b["t0"] - a["t1"] < 0.6:
            a["t1"] = b["t0"]
    if edl.get("cta"):
        c = edl["cta"]
        out["cta"] = {**c, "t": max(0.0, total - c["dur"])}
    return out
