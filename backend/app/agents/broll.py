"""B-roll Intelligence Agent: one visual decision per spoken sentence.

Source priority (configurable): your uploaded library -> free stock (Pexels, else Pixabay) -> typographic graphic.
Graphics are clearly designed cards (headline text on the brand colour); the agent never fabricates
screenshots, dashboards, results or statistics.
"""
import json
import re
from pathlib import Path

from ..db import SessionLocal, Asset
from ..providers import stock, claude
from ..engine import graphics
from ..engine.edl import sentences, remove_stutters
from ..util import probe
from .schemas import BrollPlan

LEXICON = [
    (("amazon", "fba", "seller", "listing"), ["amazon warehouse boxes", "online shopping delivery package", "laptop ecommerce dashboard"]),
    (("fbm",), ["packing shipping boxes home office", "shipping label printer"]),
    (("china", "chinese", "yiwu", "guangzhou", "wholesale", "market"), ["china wholesale market", "asian market stalls products", "warehouse shelves products"]),
    (("factory", "manufacturer", "manufacturing", "production"), ["factory production line", "manufacturing workers assembly"]),
    (("alibaba", "supplier", "sourcing", "1688"), ["business video call supplier", "product samples inspection"]),
    (("shipping", "container", "freight"), ["shipping containers port", "cargo ship"]),
    (("packaging", "branding", "brand", "label"), ["product packaging design", "branded boxes packaging"]),
    (("shopify", "dropshipping", "store"), ["online store laptop shopping", "ecommerce website on phone"]),
    (("ai", "automation", "chatgpt", "tools"), ["artificial intelligence computer screen", "automation workflow technology"]),
    (("ppc", "ads", "marketing"), ["digital marketing analytics screen", "advertising on smartphone"]),
    (("profit", "money", "paisa", "income", "loss"), ["counting money", "business finance calculator"]),
    (("training", "mentorship", "mentor", "learn", "seekhna", "course", "courses", "student"), ["mentor teaching student laptop", "business coaching session", "online course laptop learning"]),
    (("problem", "mistake", "galti"), ["frustrated man laptop", "stressed entrepreneur"]),
    (("business", "start"), ["entrepreneur working laptop", "small business owner"]),
    (("product", "products", "hunting", "research"), ["product research laptop", "products on shelf"]),
]

SYSTEM = """You are the B-roll Intelligence Agent for short e-commerce education videos (spoken in Roman Urdu or English).
For each numbered sentence, pick the most visual 1-4 words in it (a thing, place or action, e.g. "factory",
"shipping container", "counting money") and copy them exactly into anchor_words: the clip appears the moment those
words are spoken, so the picture must show exactly that. Then give 2 concrete English stock-footage queries that
literally depict those words
(prefer real-world footage: warehouses, markets in China, factories, packaging, laptops with stores, shipping).
Set prefer_graphic=true only when the sentence is abstract (an opinion/claim) and a typographic card fits better;
then label is a 2-4 word headline taken from the sentence. Never suggest fake dashboards or fake statistics."""


def _norm(x):
    return re.sub(r"[^\w]", "", x.lower())


def _anchor_time(words, anchor_words, query=""):
    """Start time of the words the visual illustrates: Claude's anchor words, else the first word that names what the
    clip shows (from the lexicon / search query)."""
    target = [_norm(x) for x in anchor_words.split() if _norm(x)]
    ws = [_norm(w["w"]) for w in words]
    if target:
        for i in range(len(ws) - len(target) + 1):
            if ws[i:i + len(target)] == target:
                return words[i]["s"]
        for i, x in enumerate(ws):  # partial: the first anchor word that occurs
            if x and x in target:
                return words[i]["s"]
    qwords = {_norm(x) for x in query.split() if len(_norm(x)) > 3}
    lex = {k for ks, qs in LEXICON if not query or query in qs for k in ks}  # the word that led to this clip's search
    for keys in (qwords, lex):
        for i, x in enumerate(ws):
            if x in keys:
                return words[i]["s"]
    return None


def _split_long(sents, max_s=4.5):
    """Long sentences are split into short spoken pieces, so each piece gets its own matching visual."""
    out = []
    for sn in sents:
        ws, cur = sn["words"], []
        for i, w in enumerate(ws):
            cur.append(w)
            nxt = ws[i + 1] if i + 1 < len(ws) else None
            if nxt is None or (nxt["e"] - cur[0]["s"] > max_s and len(cur) >= 4):
                out.append(cur)
                cur = []
    return [{"id": i, "words": c, "s": c[0]["s"], "e": c[-1]["e"], "text": " ".join(x["w"] for x in c)}
            for i, c in enumerate(out)]


def _lexicon_queries(text):
    t = set(re.findall(r"[a-z0-9]+", text.lower()))
    for keys, qs in LEXICON:
        if t & set(keys):
            return qs
    return []


STRONG = {"amazon": "Amazon", "fba": "Amazon FBA", "fbm": "Amazon FBM", "shopify": "Shopify", "dropshipping": "Dropshipping",
          "china": "China sourcing", "yiwu": "Yiwu market", "guangzhou": "Guangzhou", "alibaba": "Alibaba", "1688": "1688",
          "factory": "Factory", "supplier": "Suppliers", "ppc": "Amazon PPC", "listing": "Listing", "packaging": "Packaging",
          "mentorship": "Live mentorship", "mentor": "Mentor", "training": "Live training", "course": "Video courses",
          "courses": "Video courses", "shipping": "Shipping", "profit": "Profit", "ai": "AI tools", "automation": "Automation",
          "e-commerce": "E-commerce", "ecommerce": "E-commerce", "wholesale": "Wholesale", "private": "Private label"}


def _key_phrase(sent):
    """Headline for a typographic card when Claude is not configured: the niche term the sentence is about."""
    for w in sent["words"]:
        t = re.sub(r"[^\w-]", "", w["w"].lower())
        if t in STRONG:
            return STRONG[t]
    return None


def _library_match(queries, used, s):
    words = set(" ".join(queries).lower().split())
    best, score = None, 0
    for a in s.query(Asset).filter(Asset.kind.in_(["broll", "image"])).all():
        if a.id in used:
            continue
        sc = len(words & {t.lower() for t in (a.tags or [])} | (words & set(a.name.lower().split())))
        if sc > score:
            best, score = a, sc
    return best if score >= 1 else None


LIB_SYSTEM = SYSTEM + """
You also get the user's OWN clip library (each clip has an id, a name, tags and a description of what it shows).
For each sentence, list in library_asset_ids up to 2 ids of the user's own clips that genuinely fit what is said
(empty when none fit). Prefer the user's own clips whenever one fits reasonably."""


def _catalog(s):
    """The user's own reusable clips: uploads and items imported into the library (not per-project downloads)."""
    rows = s.query(Asset).filter(Asset.kind.in_(["broll", "image"]), Asset.project_id.is_(None)).all()
    return [a for a in rows if a.path and Path(a.path).exists()]


def _stock_item(q, used_stock, bdir, dur, project_id, log, s):
    try:
        found = [r for r in stock.search(q) if f"{r['provider']}_{r['id']}" not in used_stock]
    except Exception as e:
        log(f"Stock search failed for '{q}': {e}")
        return None
    if not found:
        return None
    r = found[0]
    used_stock.add(f"{r['provider']}_{r['id']}")
    dest = bdir / f"{r['provider']}_{r['id']}.mp4"
    if not dest.exists():
        stock.download(r, dest)
    info = probe(dest)
    a = Asset(kind="broll", path=str(dest), name=q, tags=q.split(), source=r["provider"],
              license=r["license"] + (f" — by {r['author']}" if r.get("author") else ""),
              source_url=r["url"], duration=info["duration"],
              width=(info["video"] or {}).get("width"), height=(info["video"] or {}).get("height"),
              project_id=project_id)
    # Commit in its own short session: holding a write transaction open across the
    # next network searches/downloads locked SQLite for the job log and event writers.
    with SessionLocal() as ws:
        ws.add(a)
        ws.commit()
        aid = a.id
    return {"path": str(dest), "media": "video", "asset_id": aid, "source": r["provider"], "query": q, "label": q,
            "license": a.license, "in": min(1.0, max(0, (info["duration"] or 3) - dur - 0.2))}


def _lib_item(a):
    return {"path": a.path, "media": "image" if a.kind == "image" else "video", "asset_id": a.id,
            "source": "library", "query": "", "label": a.name, "license": a.license or "Own footage"}


def plan(transcript, workdir: Path, style, script=None, project_id=None, log=print, source="mix"):
    """B-roll candidates, one or more per sentence. source: 'stock' (Pexels/Pixabay), 'mine' (only the user's own
    clips, plus typographic graphics when nothing fits) or 'mix' (own clips first, stock for the rest)."""
    words = remove_stutters(transcript["words"])
    sents = _split_long(sentences(words))
    tl = style.get("timeline") if style.get("match") == "timeline" else None
    need = len(tl["broll"]) if tl else 0
    use_lib, use_stock = source in ("mine", "mix"), source in ("stock", "mix")
    bdir = workdir / "broll"
    bdir.mkdir(exist_ok=True)
    with SessionLocal() as s:
        catalog = _catalog(s) if use_lib else []
        by_id = {a.id: a for a in catalog}
        if source == "mine" and not catalog:
            log("No clips in your B-roll library yet: using typographic graphics only. Upload clips in B-roll Library.")
        picks = {}
        if claude.configured():
            numbered = [{"id": x["id"], "text": x["text"]} for x in sents]
            extra = ""
            if script:
                extra = "\nScript scene suggestions:\n" + json.dumps([{"spoken": sc["spoken"], "broll_queries": sc["broll_queries"]}
                                                                      for sc in script.get("scenes", [])], ensure_ascii=False)
            if catalog:
                cat = [{"id": a.id, "name": a.name, "tags": a.tags or [], "description": (a.meta or {}).get("description", ""),
                        "seconds": round(a.duration or 0, 1)} for a in catalog[:200]]
                extra += "\nUSER'S OWN CLIPS:\n" + json.dumps(cat, ensure_ascii=False)
            res = claude.structured(LIB_SYSTEM if catalog else SYSTEM, f"SENTENCES:\n{json.dumps(numbered, ensure_ascii=False)}{extra}",
                                    BrollPlan, project_id=project_id, purpose="broll")
            picks = {p.sentence_id: p.model_dump() for p in res.picks}
        used_assets, used_stock, used_labels = set(), set(), set()
        cands = []  # (sentence, pass, item)

        def make(sent, p, alt):
            queries = p.get("queries") or _lexicon_queries(sent["text"])
            dur = min(style["broll"].get("max_len_s", 3.0), max(style["broll"].get("min_len_s", 1.6), (sent["e"] - sent["s"]) * 0.7))
            if not p.get("prefer_graphic") or alt:
                if use_lib:
                    ids = [i for i in (p.get("library_asset_ids") or []) if i in by_id and i not in used_assets]
                    a = by_id.get(ids[0]) if ids else (None if picks else _library_match(queries, used_assets, s))
                    if a and (a.id in by_id or not picks):
                        used_assets.add(a.id)
                        return _lib_item(a), dur
                if use_stock and stock.configured() and queries:
                    for q in (queries[alt:] + queries[:alt]):
                        it = _stock_item(q, used_stock, bdir, dur, project_id, log, s)
                        if it:
                            used_assets.add(it["asset_id"])
                            return it, dur
            label = p.get("label") or _key_phrase(sent) or " ".join(w["w"] for w in sent["words"][:5]).strip(",.?!")
            if alt or label.lower() in used_labels:
                return None, dur  # never show the same graphic twice
            used_labels.add(label.lower())
            png = bdir / f"graphic_{sent['id']}.jpg"
            graphics.graphic_card(label, "", style, png)
            return {"path": str(png), "media": "image", "source": "generated", "query": "", "label": label,
                    "asset_id": None, "license": "Generated by the studio"}, dur

        def add(sent, alt):
            p = picks.get(sent["id"])
            if p is None:
                label = _key_phrase(sent)
                if picks or not _lexicon_queries(sent["text"]) or not label:
                    if not tl:
                        return False  # nothing concrete to show for this sentence: stay on the presenter
                p = {"queries": _lexicon_queries(sent["text"]), "label": label, "prefer_graphic": False}
            item, dur = make(sent, p, alt)
            if not item:
                return False
            w = sent["words"]
            anchor = _anchor_time(w, p.get("anchor_words") or "", item.get("query") or " ".join(p.get("queries") or []))
            if anchor is None:
                anchor = w[min(1, len(w) - 1)]["s"] if not alt else w[len(w) // 2]["s"]
            elif alt:
                anchor = w[len(w) // 2]["s"] if w[len(w) // 2]["s"] > anchor + 1.5 else min(w[-1]["s"], anchor + 1.5)
            item.update({"src_t": anchor, "dur": round(dur, 2), "sentence": sent["text"],
                         "anchor_words": p.get("anchor_words") or ""})
            cands.append(item)
            return True

        for idx, sent in enumerate(sents):
            if idx == 0 and not tl:
                continue  # the hook shot stays on the presenter
            add(sent, 0)
        if need > len(cands):  # the reference has more B-roll moments than there are sentences: a 2nd clip per sentence
            for sent in sorted(sents, key=lambda x: x["e"] - x["s"], reverse=True):
                if len(cands) >= need:
                    break
                add(sent, 1)
        s.commit()
    cands.sort(key=lambda x: x["src_t"])
    card_ratio = style["broll"]["card_ratio"]
    n_full = 0
    for i, item in enumerate(cands):
        want_full = item["media"] == "video" and (n_full + 1) / (i + 1) <= (1 - card_ratio)
        item["mode"] = "full" if want_full else "card"
        n_full += 1 if want_full else 0
    cnt = lambda k: sum(1 for i in cands if i["source"] == k)
    log(f"B-roll plan ({source}): {len(cands)} picks ({cnt('library')} your clips, {cnt('pexels')} Pexels, "
        f"{cnt('pixabay')} Pixabay, {cnt('generated')} graphics)" + (f"; the reference has {need} B-roll moments" if need else ""))
    return cands
