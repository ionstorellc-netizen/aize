"""What the AI avatar actually reads aloud ("voice text") for Roman Urdu videos.

Problem: a Roman Urdu script ("Agar aap Amazon pe business start karna chahte hain") is read by HeyGen's text-to-speech
as if it were English, so many words come out wrong ("chahte" -> "chah-tee", "hai" -> "high").
HeyGen's own voice model lists Hindi but not Urdu, and spoken Urdu and Hindi sound the same. So the studio keeps the
Roman Urdu script for the screen and subtitles, and sends the avatar a copy written in a script the voice reads
natively:

  hindi  - Devanagari letters with the Urdu sounds marked (ज़रूरी, ख़याल, ग़लत, फ़ायदा), Urdu words kept (never
           swapped for Sanskrit-style Hindi). Default: it matches the "hi" language HeyGen supports.
  urdu   - Urdu (Nastaliq/Arabic) letters. Some voices read this with a Persian or Arabic accent; compare with
           "Hear a sample" in Settings before choosing it.
  roman  - send the Roman Urdu as written, only with consistent spelling and your pronunciation list applied.

Your pronunciation list (Settings > Avatar pronunciation) says how a word must be spoken, e.g. FBA -> "ef bee ay",
1688 -> "sola aath aath". It is applied in every mode.
"""
import hashlib
import json
import re

from pydantic import BaseModel

from ..store import get_setting
from ..util import StageError, ARABIC, DEVANAGARI

MODES = ("hindi", "urdu", "roman")

# Common variant spellings -> one consistent spelling that English-trained voices read closest to Pakistani speech.
SPELLINGS = {
    "hy": "hai", "hen": "hain", "hn": "hain",
    "nahi": "nahin", "nhi": "nahin", "nahee": "nahin",
    "kyu": "kyun", "kiun": "kyun",
    "mien": "mein",
    "ye": "yeh", "wo": "woh", "vo": "woh",
    "ap": "aap", "apko": "aap ko", "apka": "aap ka", "apki": "aap ki",
    "kr": "kar", "kro": "karo", "krna": "karna", "krte": "karte", "krein": "karein", "karen": "karein",
    "bht": "bohat", "bohot": "bohat", "bahut": "bohat", "boht": "bohat",
    "zaruri": "zaroori", "zarori": "zaroori", "sb": "sab", "sbse": "sabse",
    "tou": "toh", "phr": "phir", "fir": "phir", "abi": "abhi", "bi": "bhi",
    "acha": "achha", "accha": "achha", "thk": "theek", "theak": "theek",
}


class VoiceText(BaseModel):
    text: str


class VoiceWords(BaseModel):
    words: list[str]


URDU_MARKERS = {"hai", "hain", "ka", "ki", "ke", "ko", "se", "ne", "mein", "nahi", "nahin", "aap", "hum", "yeh", "woh",
                "kya", "kar", "karo", "karna", "karte", "raha", "rahe", "rahi", "tha", "thi", "bhi", "toh", "to", "par",
                "pe", "lekin", "agar", "sab", "bohat", "bhai", "apna", "apne", "hamara", "kaise", "kyun", "ho", "do"}


def is_roman_urdu(text):
    """True when Latin-letter text is mostly Urdu (so the project may be set to English but the script is Roman Urdu)."""
    words = re.findall(r"[a-z]+", (text or "").lower())
    return len(words) >= 4 and sum(w in URDU_MARKERS for w in words) / len(words) >= 0.12


def prefs():
    p = get_setting("preferences")
    mode = p.get("avatar_voice_script") or "hindi"
    return (mode if mode in MODES else "hindi"), [x for x in (p.get("pronunciations") or [])
                                                  if (x.get("write") or "").strip() and (x.get("say") or "").strip()]


def _word_re(word):
    return re.compile(r"(?<![\w])" + re.escape(word) + r"(?![\w])", re.IGNORECASE)


def tidy_roman(text):
    """Consistent Roman Urdu spelling (only unambiguous short forms are changed)."""
    def fix(m):
        w = m.group(0)
        to = SPELLINGS.get(w.lower())
        if not to:
            return w
        return to.capitalize() if w[0].isupper() else to
    return re.sub(r"[A-Za-z]+", fix, text)


def apply_dictionary(text, entries):
    for e in sorted(entries, key=lambda x: -len(x["write"])):
        text = _word_re(e["write"].strip()).sub(e["say"].strip(), text)
    return text


def _key(text, mode, entries):
    return hashlib.sha1(json.dumps([text, mode, entries], ensure_ascii=False).encode()).hexdigest()[:16]


SYSTEM = """You prepare the exact text that a text-to-speech voice will read aloud for a short video by a Pakistani
e-commerce mentor. The input is spoken Pakistani Urdu written in Roman (Latin) letters, mixed with English business words.
Rewrite it in {script_name} so that the voice pronounces every word exactly the way an educated Pakistani from Lahore or
Karachi says it in a casual video. Rules:
- You get a numbered list of words. Return exactly one item per word, in the same order: the same count, never merge
  two items into one and never split one word across two items. Keep separate words separate exactly as the speaker
  wrote them: "de do" is two items (दे, दो), "kar do" (कर, दो), "chal raha hai" (चल, रहा, है), "kya hai" (क्या, है).
  Never glue a helper verb, "ka/ki/ke/ko/se/ne/mein/pe" or "hai/hain" onto the word before it.
- Do not translate, summarise, add or drop anything. Punctuation is handled for you; return only the word.
- Keep Urdu vocabulary as Urdu ({urdu_examples}). {script_rules}
- English words that Pakistanis say in English (Amazon, business, product, supplier, profit, listing, order, sourcing,
  China, video, follow, start...) are written phonetically in {script_name} the way Pakistanis pronounce them.
- Abbreviations are spelled letter by letter the Pakistani way (FBA = ef bee ay, PPC = pee pee see, USA = yoo es ay).
- Numbers, prices and percentages are written out as words, the way they would be said in this sentence (in Urdu
  unless the speaker clearly says them in English). Currency symbols become words (dollar, riyal, rupay).
- Fix obvious Roman spelling mistakes by meaning (e.g. 'chahte' = want, 'hai' = is) instead of reading letters literally.
  Use the vowel a Pakistani actually says: "de" = دے/दे (long e), "do" = دو/दो, "ho" = ہو/हो, "mein" = میں/में,
  "hain" = ہیں/हैं, "nahin" = نہیں/नहीं, "yeh" = یہ/ये, "woh" = وہ/वो, "toh" = تو/तो, "pe" = پہ/पे.
- An item may contain spaces only when one written token is said as several words (a number, an abbreviation, a
  word from the pronunciation list).
- No Latin letters at all in the output.
{dictionary}"""

SCRIPT_INFO = {
    "hindi": ("Devanagari letters (Hindi script)",
              "Always mark the Urdu sounds with a nukta: ज़ (z), ख़ (kh), ग़ (gh), फ़ (f), क़ (q). Use Urdu words and "
              "spellings, never Sanskrit-style Hindi replacements (write ज़रूरी not आवश्यक, शुक्रिया not धन्यवाद, "
              "फ़ायदा not लाभ, मुश्किल not कठिन, इस्तेमाल not उपयोग)."),
    "urdu": ("Urdu script (Nastaliq / Perso-Arabic letters as used in Pakistan)",
             "Use standard Pakistani Urdu spelling with the letters ٹ ڈ ڑ ں ھ ے where Urdu uses them, and add zer/zabar/pesh "
             "only where a word is easy to misread."),
}


def _dict_rules(entries):
    if not entries:
        return ""
    return ("Pronunciation list from the creator (mandatory). Whenever the script contains the word on the left, the voice must "
            "say the sound on the right; write that sound in the target script:\n"
            + "\n".join(f"- {e['write']} -> {e['say']}" for e in entries))


def convert(text, mode=None, entries=None, project_id=None):
    """Roman Urdu -> the text the avatar reads. Raises StageError if it can't be done well."""
    return convert_pairs(text, mode, entries, project_id)[0]


def convert_pairs(text, mode=None, entries=None, project_id=None):
    """(voice text, [[roman word, voice word], ...]) so you can check each word."""
    m, ents = prefs()
    mode = mode or m
    entries = ents if entries is None else entries
    if mode == "roman":
        return apply_dictionary(tidy_roman(re.sub(r"[\"“”«»]", "", text)), entries), []
    from ..providers import claude
    if not claude.configured():
        raise StageError("Turning the Roman Urdu script into the avatar's voice text needs Claude (add the key in Integrations), "
                         "or set Settings > Avatar pronunciation to 'Roman as written'.")
    name, rules = SCRIPT_INFO[mode]
    system = SYSTEM.format(script_name=name, script_rules=rules, dictionary=_dict_rules(entries),
                           urdu_examples="zaroori, faida, mushkil, istemal, shukriya, khayal, ghalat")
    letters = ARABIC if mode == "urdu" else DEVANAGARI
    text = re.sub(r"[\"“”«»]", "", text)
    tokens = text.split()
    parts = [re.match(r"^([^\w]*)(.*?)([^\w]*)$", t).groups() for t in tokens]
    words = [w or t for (_, w, _), t in zip(parts, tokens)]
    prompt = ("Full sentence for context:\n" + text + "\n\nWords to write (" + str(len(words)) + " items):\n"
              + "\n".join(f"{i + 1}. {w}" for i, w in enumerate(words)))
    for _ in range(3):
        got = claude.structured(system, prompt, VoiceWords, project_id=project_id, max_tokens=6000,
                                purpose="voice_text", effort="low").words
        got = [g.strip() for g in got]
        if len(got) != len(words):
            prompt += f"\n\nYour previous answer had {len(got)} items; it must have exactly {len(words)}, one per word."
            continue
        out = " ".join(_punct(pre, mode) + g + _punct(post, mode) for (pre, w, post), g in zip(parts, got) if g or pre or post)
        out = re.sub(r"\s+", " ", out).strip()
        latin = len(re.findall(r"[A-Za-z]", out))
        native = len(letters.findall(out))
        if native and latin <= max(2, native // 25):
            return out, [[w, g] for w, g in zip(words, got)]
        prompt += f"\n\nYour previous answer still had Latin letters or the wrong script. Write every item in {name}."
    raise StageError("Claude could not write the avatar's voice text word for word. Retry, or set Settings > "
                     "Avatar pronunciation to 'Roman as written'.")


def _punct(p, mode):
    if mode == "urdu":
        return p.replace("?", "؟").replace(",", "،").replace(".", "۔")
    if mode == "hindi":
        return p.replace(".", "।")
    return p


def voice_text_for(ctx, spoken):
    """The voice text for this project's approved script: your edited version if you changed it, else a fresh conversion
    (kept, so retrying the stage doesn't call Claude again)."""
    mode, entries = prefs()
    k = _key(spoken, mode, entries)
    saved = ctx.data().get("voice_text") or {}
    if saved.get("text") and (saved.get("edited") and saved.get("source") == spoken or saved.get("key") == k):
        return saved["text"], saved.get("mode", mode)
    text, pairs = convert_pairs(spoken, mode, entries, project_id=ctx.pid)
    ctx.update(voice_text={"text": text, "mode": mode, "key": k, "source": spoken, "edited": False, "pairs": pairs})
    return text, mode


def heygen_language(mode):
    return {"hindi": "hi"}.get(mode)
