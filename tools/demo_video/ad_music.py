"""
Музыка для рекламного ролика: 120 BPM, ля минор (Am F C G).
Вступление → нарастание → дроп на 8 с → монтажная часть → финал с ударом на 40 с.
Звуки переходов (свисты, щелчки) ставятся точно на склейки из сценария.
"""
import wave
from pathlib import Path

import numpy as np
from scipy.signal import butter, fftconvolve, sosfilt

SR = 44100
BPM = 120
BEAT = 60 / BPM
BAR = 4 * BEAT
RNG = np.random.default_rng(11)


def tt(sec):
    return np.arange(int(sec * SR)) / SR


def lp(x, f, order=2):
    return sosfilt(butter(order, f, "low", fs=SR, output="sos"), x)


def hp(x, f, order=2):
    return sosfilt(butter(order, f, "high", fs=SR, output="sos"), x)


def bp(x, lo, hi, order=2):
    return sosfilt(butter(order, [lo, hi], "band", fs=SR, output="sos"), x)


def noise(sec):
    return RNG.standard_normal(int(sec * SR))


# ---------------------------------------------------------------- инструменты
def kick():
    t = tt(0.5)
    f = 46 + 110 * np.exp(-t * 28)
    body = np.sin(2 * np.pi * np.cumsum(f) / SR) * np.exp(-t * 9.5)
    click = hp(noise(0.5), 2500) * np.exp(-t * 300) * 0.5
    return np.tanh((body + click) * 1.6)


def clap():
    t = tt(0.35)
    n = bp(noise(0.35), 900, 3200)
    env = np.zeros_like(t)
    for d in (0.0, 0.011, 0.022):
        env += (t >= d) * np.exp(-np.clip(t - d, 0, None) * 140) * 0.6
    env += (t >= 0.03) * np.exp(-np.clip(t - 0.03, 0, None) * 16)
    return n * env


def snare():
    t = tt(0.3)
    return bp(noise(0.3), 1200, 7000) * np.exp(-t * 20) * 0.8 + np.sin(2 * np.pi * 190 * t) * np.exp(-t * 30) * 0.5


def hat(open_=False):
    sec = 0.32 if open_ else 0.06
    t = tt(sec)
    return hp(noise(sec), 7500, 4) * np.exp(-t * (9 if open_ else 75))


def crash():
    t = tt(2.4)
    return hp(noise(2.4), 3500, 2) * np.exp(-t * 2.2) * 0.8


def saw(f, t, phase=0.0):
    return 2 * ((f * t + phase) % 1.0) - 1


def supersaw(freqs, sec, cutoff=2600):
    t = tt(sec)
    L, R = np.zeros_like(t), np.zeros_like(t)
    for f in freqs:
        for i, det in enumerate((-0.14, -0.07, 0.0, 0.07, 0.14)):
            v = saw(f * 2 ** (det / 12), t, RNG.random())
            (L if i % 2 == 0 else R)[:] += v
            if det == 0.0:
                R[:] += v
    env = np.clip(t / 0.012, 0, 1) * np.clip((sec - t) / 0.09, 0, 1)
    k = 1 / (len(freqs) * 3.5)
    return lp(L * env * k, cutoff), lp(R * env * k, cutoff)


def pluck(f, sec=0.45, bright=1.0):
    t = tt(sec)
    x = sum(np.sin(2 * np.pi * k * f * t) / k * np.exp(-t * (7 + 5 * k / bright)) for k in range(1, 12))
    return x * np.clip(t / 0.003, 0, 1) * 0.5


def bass(f, sec):
    t = tt(sec)
    x = lp(saw(f, t), 420) * 0.8 + np.sin(2 * np.pi * f * t) * 0.9
    env = np.clip(t / 0.006, 0, 1) * np.exp(-t * 2.5) * np.clip((sec - t) / 0.03, 0, 1)
    return np.tanh(x * 1.3) * env


def pad(freqs, sec):
    t = tt(sec)
    x = sum(np.sin(2 * np.pi * f * t + i) + 0.25 * np.sin(2 * np.pi * 2.003 * f * t) for i, f in enumerate(freqs))
    env = np.clip(t / 0.6, 0, 1) * np.clip((sec - t) / 0.8, 0, 1)
    return x * env / len(freqs)


def riser(sec):
    t = tt(sec)
    n = noise(sec)
    out = np.zeros_like(n)
    blk = 1024
    for i in range(0, len(n), blk):
        p = i / len(n)
        c = 300 * (9000 / 300) ** p
        out[i:i + blk] = bp(n[max(0, i - 4096):i + blk], c * 0.7, min(c * 1.4, SR / 2 - 100))[-len(n[i:i + blk]):]
    f = 110 * 2 ** (2 * t / sec)
    tone = lp(np.sign(np.sin(2 * np.pi * np.cumsum(f) / SR)), 1800) * 0.25
    return (out * 0.9 + tone) * (t / sec) ** 2.2


def impact():
    t = tt(2.6)
    f = 30 + 40 * np.exp(-t * 4)
    sub = np.sin(2 * np.pi * np.cumsum(f) / SR) * np.exp(-t * 1.6)
    thump = lp(noise(2.6), 700) * np.exp(-t * 7) * 0.9
    c = np.zeros_like(t)
    cr = crash()
    c[:len(cr)] = cr[:len(t)]
    return np.tanh((sub * 1.3 + thump) * 1.4) + c * 0.5


def whoosh(sec=0.55):
    """Свист перехода: пик громкости на 60% длины — ставить так, чтобы пик совпал со склейкой."""
    t = tt(sec)
    n = noise(sec)
    out = np.zeros_like(n)
    blk = 512
    for i in range(0, len(n), blk):
        p = i / len(n)
        c = 500 + 2600 * np.sin(np.pi * min(p / 0.6, 1.0) * 0.5) ** 2 * (1 if p < 0.6 else max(0.0, 1 - (p - 0.6) / 0.4))
        seg = bp(n[max(0, i - 2048):i + blk], c * 0.6, c * 1.6)
        out[i:i + blk] = seg[-len(n[i:i + blk]):]
    env = np.exp(-((t / sec - 0.6) / 0.22) ** 2)
    return out * env


def tick():
    t = tt(0.05)
    return np.sin(2 * np.pi * 2300 * t) * np.exp(-t * 160) * 0.6 + hp(noise(0.05), 4000) * np.exp(-t * 400) * 0.3


# ---------------------------------------------------------------- сведение
class Mix:
    def __init__(self, seconds):
        self.n = int(seconds * SR)
        self.buses = {k: np.zeros((self.n, 2)) for k in ("drums", "music", "fx", "sub")}
        self.verb = np.zeros((self.n, 2))
        self.kicks: list[float] = []

    def add(self, bus, sig, at, gain=1.0, pan=0.0, verb=0.0):
        if isinstance(sig, tuple):
            l, r = sig
        else:
            l = r = sig
        a = int(round(at * SR))
        if a >= self.n:
            return
        if a < 0:
            l, r, a = l[-a:], r[-a:], 0
        b = min(self.n, a + len(l))
        gl, gr = gain * min(1, 1 - pan), gain * min(1, 1 + pan)
        self.buses[bus][a:b, 0] += l[: b - a] * gl
        self.buses[bus][a:b, 1] += r[: b - a] * gr
        if verb:
            self.verb[a:b, 0] += l[: b - a] * gl * verb
            self.verb[a:b, 1] += r[: b - a] * gr * verb

    def render(self, path: Path, fade_out=(44.6, 46.0)):
        t = np.arange(self.n) / SR
        duck = np.ones(self.n)
        for k in self.kicks:
            a = int(k * SR)
            seg = slice(a, min(self.n, a + int(0.32 * SR)))
            x = np.arange(seg.stop - seg.start) / SR
            duck[seg] = np.minimum(duck[seg], 1 - 0.62 * np.exp(-x / 0.085))
        music = self.buses["music"] * duck[:, None]
        sub = self.buses["sub"] * duck[:, None] ** 0.7
        ir_t = tt(2.4)
        irl = lp(noise(2.4), 6000) * np.exp(-ir_t * 2.6)
        irr = lp(noise(2.4), 6000) * np.exp(-ir_t * 2.6)
        wet = np.stack([fftconvolve(self.verb[:, 0], irl)[: self.n], fftconvolve(self.verb[:, 1], irr)[: self.n]], 1)
        wet *= 0.9 / (np.abs(wet).max() + 1e-9) * (np.abs(self.verb).max() + 1e-9) ** 0.0 * 0.35
        out = self.buses["drums"] * 0.95 + music + sub + self.buses["fx"] + wet
        a, b = fade_out
        out *= np.clip((b - t) / (b - a), 0, 1)[:, None] ** 1.5
        out = np.tanh(out / (np.percentile(np.abs(out), 99.9) + 1e-9) * 1.15)
        out *= 0.93 / np.abs(out).max()
        with wave.open(str(path), "wb") as wf:
            wf.setnchannels(2)
            wf.setsampwidth(2)
            wf.setframerate(SR)
            wf.writeframes((out * 32767).astype(np.int16).tobytes())


A3, C4, E4, F3, G3, B3, D4, G4 = 220.0, 261.63, 329.63, 174.61, 196.0, 246.94, 293.66, 392.0
CHORDS = [[A3, C4, E4], [F3, A3, C4], [C4, E4, G4], [G3, B3, D4]]
ROOTS = [55.0, 43.65, 65.41, 49.0]


def make_music(path: Path, seconds: float, cuts: dict):
    """cuts: {'whoosh': [...], 'tick': [...], 'wipe': [...]} — моменты склеек (сек)."""
    m = Mix(seconds)
    K, CL, SN, HC, HO = kick(), clap(), snare(), hat(), hat(True)
    drop, montage, b_part, outro = 8.0, 20.0, 28.0, 40.0
    n_bars = int(seconds / BAR) + 1
    for bar in range(n_bars):
        t0 = bar * BAR
        ch = CHORDS[bar % 4]
        root = ROOTS[bar % 4]
        intro = t0 < drop
        in_outro = t0 >= outro
        # --- арпеджио-щипок: всегда, кроме самого конца
        if t0 < seconds - 2:
            arp = [ch[0] * 2, ch[1] * 2, ch[2] * 2, ch[1] * 4]
            for s in range(16):
                ts = t0 + s * BEAT / 4
                if in_outro and ts > 44.0:
                    break
                bright = 0.55 + 0.45 * min(1.0, ts / drop) if intro else 1.0
                g = 0.24 if intro else (0.12 if t0 < b_part else 0.14)
                m.add("music", pluck(arp[s % 4], 0.4, bright), ts, g, pan=(-0.35 if s % 2 else 0.35), verb=0.25)
                if not intro:  # эхо 3/16
                    m.add("music", pluck(arp[s % 4], 0.4, 0.8), ts + 0.375, g * 0.35, pan=(0.5 if s % 2 else -0.5))
        # --- пэд
        if t0 < seconds - 1:
            m.add("music", pad(ch, BAR + 0.6), t0, 0.15 if intro else 0.08, verb=0.3)
        # --- ударные
        if intro:
            if t0 >= BAR:  # со второго такта — приглушённая бочка
                for i in range(4):
                    tb = t0 + i * BEAT
                    if tb >= 7.75:
                        continue
                    lpf = 180 + 900 * max(0.0, (tb - 2) / 6)
                    m.add("drums", lp(K, lpf), tb, 0.42)
                    m.kicks.append(tb)
            if t0 >= 2 * BAR:
                for i in range(8):
                    tb = t0 + i * BEAT / 2
                    if tb < 7.75:
                        m.add("drums", HC, tb, 0.16 + 0.08 * (i % 2), pan=0.25)
        elif not in_outro:
            for i in range(4):
                tb = t0 + i * BEAT
                m.add("drums", K, tb, 0.78)
                m.kicks.append(tb)
                if i in (1, 3):
                    m.add("drums", CL, tb, 0.7, verb=0.18)
                m.add("drums", HO, tb + BEAT / 2, 0.2, pan=-0.2)
            for s in range(16):
                acc = 0.2 if s % 4 == 2 else 0.11
                m.add("drums", HC, t0 + s * BEAT / 4, acc, pan=0.3)
            if montage <= t0 < b_part:  # монтаж: шейкер шестнадцатыми
                for s in range(16):
                    m.add("drums", hp(HC, 9000), t0 + s * BEAT / 4 + 0.02, 0.06, pan=-0.4)
        # --- бас и аккорды
        if not intro and not in_outro:
            for e in range(8):
                m.add("sub", bass(root * (2 if e % 2 else 1), BEAT / 2), t0 + e * BEAT / 2, 0.17)
            cut = 3200 if t0 < b_part else 2200
            m.add("music", supersaw(ch, BAR, cut), t0, 0.5 if t0 < b_part else 0.38, verb=0.2)
    # --- нарастание к дропу и к финалу
    for start, end in ((6.0, 7.75), (38.0, 39.75)):
        r = riser(end - start)
        m.add("fx", r, start, 0.35)
        rev = crash()[::-1][-int((end - start) * SR):]
        m.add("fx", rev, start, 0.35, verb=0.2)
        n_16 = int((end - start) / (BEAT / 4))
        for s in range(n_16):
            ts = start + s * BEAT / 4
            if s < n_16 / 2 and s % 2:
                continue
            m.add("drums", SN, ts, 0.12 + 0.35 * (s / n_16) ** 1.5, pan=0.1)
    # заглушить дроп-брейк перед финалом: бочки 39.75–40 не трогаем — их там нет
    # --- удары
    for at, g in ((drop, 1.0), (b_part, 0.45), (outro, 1.0)):
        m.add("sub", impact(), at, 0.6 * g, verb=0.3 * g)
        m.add("drums", crash(), at, 0.45 * g, verb=0.2)
        m.add("drums", K, at, 1.0)
    # --- финал: большой аккорд и редкие удары
    big = [A3 / 2, A3, C4, E4, A3 * 2]
    m.add("music", supersaw(big, 6.0, 2400), outro, 0.5, verb=0.45)
    m.add("music", pad(big, 6.2), outro, 0.14, verb=0.4)
    for tb in (41.0, 42.0):
        m.add("drums", lp(K, 400), tb, 0.6)
    m.add("sub", bass(55.0, 4.5), outro, 0.25)
    # --- звуки монтажа
    for at in cuts.get("whoosh", []):
        w = whoosh(0.55)
        m.add("fx", w, at - 0.33, 0.30, verb=0.15)
    for at in cuts.get("wipe", []):
        w = whoosh(0.8)
        m.add("fx", w, at - 0.48, 0.42, verb=0.2)
    for at in cuts.get("tick", []):
        m.add("fx", tick(), at, 0.35)
    m.render(path)
