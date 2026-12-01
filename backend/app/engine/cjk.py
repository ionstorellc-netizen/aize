"""Chinese font lookup: a font with Simplified Chinese glyphs for subtitles and on-screen titles.

Uses NotoSansSC from assets/fonts when present, otherwise a Chinese system font (PingFang / Heiti / Hiragino on
macOS, WenQuanYi or Noto CJK on Linux)."""
from functools import lru_cache
from pathlib import Path

from ..config import FONTS_DIR

CANDIDATES = [
    *sorted(FONTS_DIR.glob("NotoSansSC*")),
    Path("/System/Library/Fonts/PingFang.ttc"),
    Path("/System/Library/Fonts/STHeiti Medium.ttc"),
    Path("/System/Library/Fonts/Hiragino Sans GB.ttc"),
    Path("/System/Library/Fonts/Supplemental/Arial Unicode.ttf"),
    Path("/Library/Fonts/Arial Unicode.ttf"),
    Path("/usr/share/fonts/opentype/noto/NotoSansCJK-Bold.ttc"),
    Path("/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc"),
    Path("/usr/share/fonts/truetype/wqy/wqy-zenhei.ttc"),
    Path("/usr/share/fonts/truetype/wqy/wqy-microhei.ttc"),
]


@lru_cache(maxsize=1)
def find():
    """(path, ttc index, family name) of a Chinese font, or None."""
    from PIL import ImageFont
    for p in CANDIDATES:
        if not p.exists():
            continue
        best = None
        for idx in range(12 if p.suffix.lower() == ".ttc" else 1):
            try:
                f = ImageFont.truetype(str(p), 40, index=idx)
            except OSError:
                break
            fam, sty = f.getname()
            if f.getbbox("中文")[2] <= 0:
                continue
            score = (("SC" in fam or "GB" in fam or "Zen Hei" in fam or "Noto Sans SC" in fam) * 2
                     + (sty.lower() in ("semibold", "bold", "medium", "regular")))
            if best is None or score > best[0]:
                best = (score, idx, fam)
        if best:
            return str(p), best[1], best[2]
    return None


def font(size):
    from PIL import ImageFont
    f = find()
    return ImageFont.truetype(f[0], size, index=f[1]) if f else None
