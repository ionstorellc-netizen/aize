"""Where the presenter's face is, so captions never cover it and close-ups keep it well framed.

Uses OpenCV's bundled face detector when it is installed (pip install "opencv-python-headless<5");
otherwise assumes a typical talking-head position."""
import json
import statistics
from pathlib import Path

DEFAULT = {"top": 0.17, "bottom": 0.45, "cy": 0.30, "detected": False}


def detect(video, cache_dir: Path):
    cache = Path(cache_dir) / "face.json"
    src = str(video)
    if cache.exists():
        try:
            d = json.loads(cache.read_text())
            if d.get("source") == src:
                return d
        except ValueError:
            pass
    out = dict(DEFAULT)
    try:
        import cv2
        casc = cv2.CascadeClassifier(cv2.data.haarcascades + "haarcascade_frontalface_default.xml")
        cap = cv2.VideoCapture(src)
        n = int(cap.get(cv2.CAP_PROP_FRAME_COUNT) or 0)
        boxes = []
        for i in range(12):
            cap.set(cv2.CAP_PROP_POS_FRAMES, int(max(n, 1) * (i + 0.5) / 12))
            ok, fr = cap.read()
            if not ok:
                continue
            h, w = fr.shape[:2]
            g = cv2.cvtColor(cv2.resize(fr, (max(1, w * 480 // h), 480)), cv2.COLOR_BGR2GRAY)
            fs = casc.detectMultiScale(g, 1.1, 5, minSize=(36, 36))
            if len(fs):
                x, y, bw, bh = max(fs, key=lambda r: r[2] * r[3])
                boxes.append((y / 480, (y + bh * 1.18) / 480))  # +18%: the box stops above the chin
        cap.release()
        if len(boxes) >= 3:
            top = statistics.median(b[0] for b in boxes)
            bottom = max(statistics.median(b[1] for b in boxes), sorted(b[1] for b in boxes)[int(len(boxes) * 0.8)])
            out = {"top": round(top, 3), "bottom": round(min(bottom, 0.95), 3), "cy": round((top + bottom) / 2, 3),
                   "detected": True}
    except Exception:  # OpenCV missing or video unreadable: keep the typical position
        pass
    out["source"] = src
    try:
        cache.write_text(json.dumps(out))
    except OSError:
        pass
    return out


def crop_y(face, z, H, ch):
    """Top of the crop for a punch-in: keep the face where a normal medium shot would have it."""
    if not face or not face.get("detected"):
        return int((H - ch) * 0.35)
    y = face["cy"] * H - 0.33 * ch
    return int(max(0, min(H - ch, y)))


def chin_on_screen(face, z, H):
    """Lowest point of the face in the output frame (0-1) for zoom z."""
    ch = H / z
    y0 = crop_y(face, z, H, ch) / H
    return (face["bottom"] - y0) * z


def head_top(face, zooms, H):
    """Highest point of the presenter's head (hair included) in the output frame (0-1), over every framing used.
    Anything placed above this line never covers the face or body. None when the face wasn't detected."""
    if not face or not face.get("detected"):
        return None
    hair = 0.3 * (face["bottom"] - face["top"])  # the detector's box starts at the forehead; leave room for hair
    tops = []
    for z in zooms or [1.0]:
        y0 = crop_y(face, z, H, H / z) / H
        tops.append((face["top"] - hair - y0) * z)
    return max(0.0, min(tops))
