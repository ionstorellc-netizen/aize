"""Procedurally synthesised sound effects and an ambient music bed.

Everything here is generated from math at first run, so there is no licensing question.
Users can add their own licensed music in the B-Roll Library (kind=music).
"""
import wave

import numpy as np

from ..config import SFX_DIR, MUSIC_DIR

SR = 44100


def _write(path, x):
    x = np.clip(x, -1, 1)
    st = np.stack([x, x], axis=1)
    with wave.open(str(path), "wb") as w:
        w.setnchannels(2)
        w.setsampwidth(2)
        w.setframerate(SR)
        w.writeframes((st * 32767 * 0.9).astype(np.int16).tobytes())


def _env(n, attack, release):
    e = np.ones(n)
    a, r = int(attack * SR), int(release * SR)
    if a:
        e[:a] = np.linspace(0, 1, a) ** 2
    if r:
        e[-r:] *= np.linspace(1, 0, r) ** 2
    return e


def _noise(n, seed=1):
    return np.random.default_rng(seed).standard_normal(n)


def _sweep_filter(x, f0, f1):
    """Cheap time-varying one-pole low-pass to make noise 'move' (whoosh)."""
    n = len(x)
    fc = np.geomspace(f0, f1, n)
    alpha = 1 - np.exp(-2 * np.pi * fc / SR)
    y = np.zeros(n)
    acc = 0.0
    for i in range(n):
        acc += alpha[i] * (x[i] - acc)
        y[i] = acc
    return y


def whoosh(d=0.45):
    n = int(d * SR)
    x = _noise(n, 3)
    up = _sweep_filter(x, 300, 6000)
    hp = up - _sweep_filter(up, 150, 400)
    e = np.sin(np.linspace(0, np.pi, n)) ** 1.6
    y = hp * e
    return y / (np.abs(y).max() + 1e-9)


def click(d=0.05):
    n = int(d * SR)
    t = np.arange(n) / SR
    y = np.sin(2 * np.pi * 2400 * t) * np.exp(-t * 140) + 0.4 * _noise(n, 5) * np.exp(-t * 400)
    return y / np.abs(y).max()


def pop(d=0.12):
    n = int(d * SR)
    t = np.arange(n) / SR
    f = 900 * np.exp(-t * 18) + 250
    y = np.sin(2 * np.pi * np.cumsum(f) / SR) * np.exp(-t * 35)
    return y / np.abs(y).max()


def impact(d=0.6):
    n = int(d * SR)
    t = np.arange(n) / SR
    f = 110 * np.exp(-t * 6) + 42
    body = np.sin(2 * np.pi * np.cumsum(f) / SR) * np.exp(-t * 7)
    hit = _sweep_filter(_noise(n, 9), 2000, 200) * np.exp(-t * 30)
    y = body + 0.5 * hit
    return y / np.abs(y).max()


def notify(d=0.35):
    n = int(d * SR)
    t = np.arange(n) / SR
    y = np.where(t < 0.12, np.sin(2 * np.pi * 988 * t), np.sin(2 * np.pi * 1319 * t))
    y = y * _env(n, 0.005, 0.2) * np.exp(-t * 4)
    return y / np.abs(y).max()


def ambient_pad(seconds=75.0):
    """Soft, slow-moving chord bed (Am - F - C - G), low-passed. Meant to sit ~-27 dB under the voice."""
    n = int(seconds * SR)
    t = np.arange(n) / SR
    chords = [[220.0, 261.63, 329.63], [174.61, 220.0, 261.63], [130.81, 196.0, 261.63], [196.0, 246.94, 293.66]]
    seg = 4.0
    y = np.zeros(n)
    for i, ch in enumerate(chords * int(np.ceil(seconds / (seg * 4)))):
        s, e = int(i * seg * SR), min(n, int((i + 1) * seg * SR + 0.8 * SR))
        if s >= n:
            break
        tt = t[s:e] - t[s]
        env = np.minimum(1, tt / 1.2) * np.minimum(1, np.maximum(0, (e - s) / SR - tt) / 1.2)
        for f in ch:
            y[s:e] += env * (np.sin(2 * np.pi * f * tt) + 0.3 * np.sin(2 * np.pi * f * 2.003 * tt)) / 3
    y += 0.02 * _sweep_filter(_noise(n, 11), 800, 800)
    trem = 0.85 + 0.15 * np.sin(2 * np.pi * 0.2 * t)
    y *= trem
    return y / np.abs(y).max() * 0.8


def beat_bed(bpm=110, mood="upbeat", seconds=64.0):
    """A simple studio-composed music bed with drums, bass and chords at the given tempo.
    mood changes the feel: energetic (four-on-the-floor), upbeat (pop), chill (lo-fi), emotional (piano-like,
    no drums), dramatic (low pulse), chinese (pentatonic pluck melody)."""
    n = int(seconds * SR)
    t = np.arange(n) / SR
    y = np.zeros(n)
    beat = 60.0 / bpm
    bar = beat * 4
    minor = mood in ("emotional", "dramatic", "chill")
    prog = ([[220.0, 261.63, 329.63], [174.61, 220.0, 261.63], [130.81, 164.81, 196.0], [196.0, 246.94, 293.66]]
            if minor else [[261.63, 329.63, 392.0], [196.0, 246.94, 293.66], [220.0, 261.63, 329.63], [174.61, 220.0, 261.63]])

    def place(sig, at, gain=1.0):
        s = int(at * SR)
        if s >= n:
            return
        e = min(n, s + len(sig))
        y[s:e] += gain * sig[: e - s]

    def tone(f, d, decay=3.0, harm=0.3):
        k = int(d * SR)
        tt = np.arange(k) / SR
        return (np.sin(2 * np.pi * f * tt) + harm * np.sin(4 * np.pi * f * tt)) * np.exp(-tt * decay) * _env(k, 0.01, 0.05)

    kick = impact(0.35) * 0.9
    hat = _noise(int(0.05 * SR), 21) * np.exp(-np.arange(int(0.05 * SR)) / SR * 90)
    hat = hat - _sweep_filter(hat, 3000, 3000)
    snare = _noise(int(0.18 * SR), 23) * np.exp(-np.arange(int(0.18 * SR)) / SR * 22) * 0.6
    nbars = int(seconds / bar) + 1
    penta = [523.25, 587.33, 659.25, 783.99, 880.0]
    rng = np.random.default_rng(bpm)
    for b in range(nbars):
        ch = prog[b % 4]
        t0 = b * bar
        # chords
        pad = sum(tone(f, bar, decay=0.6 if mood != "chill" else 0.4, harm=0.15) for f in ch) / 3
        place(pad, t0, 0.35 if mood != "emotional" else 0.55)
        # bass
        for q in range(4 if mood in ("energetic", "upbeat") else 2):
            place(tone(ch[0] / 2, beat * 0.9, decay=4, harm=0.5), t0 + q * beat * (4 / (4 if mood in ("energetic", "upbeat") else 2)), 0.5)
        if mood == "emotional":
            for q in range(8):  # gentle arpeggio
                place(tone(ch[q % 3] * 2, beat, decay=3.5, harm=0.1), t0 + q * beat / 2, 0.22)
            continue
        if mood == "chinese":
            for q in range(8):
                if rng.random() < 0.7:
                    place(tone(penta[rng.integers(0, 5)], beat * 0.6, decay=7, harm=0.6), t0 + q * beat / 2, 0.25)
        for q in range(4):
            tb = t0 + q * beat
            if mood == "energetic" or q in (0, 2) or (mood == "dramatic" and q == 0):
                if not (mood == "dramatic" and q == 2):
                    place(kick, tb, 0.8)
            if q in (1, 3) and mood in ("energetic", "upbeat", "chinese", "chill"):
                place(snare, tb, 0.5 if mood != "chill" else 0.3)
            if mood != "dramatic":
                place(hat, tb + beat / 2, 0.25)
                if mood == "energetic":
                    place(hat, tb, 0.15)
    if mood == "chill":
        y = _sweep_filter(y, 2500, 2500) * 1.4  # warmer, lo-fi
    y += 0.01 * _noise(n, 31)
    return y / (np.abs(y).max() + 1e-9) * 0.8


SFX = {"whoosh": whoosh, "click": click, "pop": pop, "impact": impact, "notify": notify}


def ensure_assets():
    paths = {}
    for name, fn in SFX.items():
        p = SFX_DIR / f"{name}.wav"
        if not p.exists():
            _write(p, fn())
        paths[name] = p
    pad = MUSIC_DIR / "generated_pad.wav"
    if not pad.exists():
        _write(pad, ambient_pad())
    paths["generated_pad"] = pad
    return paths
