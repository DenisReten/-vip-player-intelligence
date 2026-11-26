"""
Рекламный ролик ~46 с, 1920×1080, 60 fps: монтаж в такт музыке (120 BPM), плавная камера по интерфейсу,
размытие в движении, переходы «наезд», «смахивание» и фирменная шторка цветов приоритетов P0–P3.

Кадры: capture_ad.py (3×) + живые сцены из capture_fast.py (2×).
    python render_ad.py <frames_ad> <frames_fast> <out.mp4>
"""
import json
import math
import os
import shutil
import subprocess
import sys
import tempfile
from functools import lru_cache
from multiprocessing import Pool
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw, ImageFilter

import render as R
from render import font, rounded, text_layer

W, H, FPS = 1920, 1080, 60
SHUTTER = 0.75
ZOOM_SETTLE, ZOOM_LEAD = 0.32, 0.26
SW, SH = 5440, 3060                       # «сцена», по которой ездит камера
WW, IH, BAR = 4800, 2700, 96              # окно приложения: 1600×900 css × 3
WX, WY = (SW - WW) // 2, (SH - IH - BAR) // 2
AX, AY = WX, WY + BAR                     # левый верхний угол самого приложения
FULLAPP = (AX + WW / 2, AY + IH / 2, float(WW))
INK, WHITE = (21, 23, 26), (255, 255, 255)
DARK = (13, 14, 17)
P0C, P1C, P2C, P3C = (229, 72, 77), (247, 107, 21), (245, 165, 36), (48, 164, 108)
SUB = (176, 182, 192)


# ---------------------------------------------------------------- плавность
def c01(x):
    return min(max(x, 0.0), 1.0)


def e_io(t):  # quint in-out
    t = c01(t)
    return 16 * t ** 5 if t < 0.5 else 1 - (-2 * t + 2) ** 5 / 2


def e_c(t):  # cubic in-out
    t = c01(t)
    return 4 * t ** 3 if t < 0.5 else 1 - (-2 * t + 2) ** 3 / 2


def e_o(t):  # quart out
    return 1 - (1 - c01(t)) ** 4


def e_s(t):  # sine in-out
    return 0.5 - 0.5 * math.cos(math.pi * c01(t))


def lin(t):
    return c01(t)


EASE = {"io": e_io, "c": e_c, "o": e_o, "s": e_s, "lin": lin}


def lerp(a, b, p):
    return a + (b - a) * p


# ---------------------------------------------------------------- кадры
class Sources:
    def __init__(self, dirs: list[Path]):
        self.shots: dict[str, tuple[Path, dict]] = {}
        for d in dirs:
            m = json.loads((d / "shots.json").read_text(encoding="utf-8"))
            for k, v in m["shots"].items():
                self.shots.setdefault(k, (d, v))

    def box(self, shot, key):
        x, y, w, h = self.shots[shot][1][key]
        return AX + x * 3, AY + y * 3, AX + (x + w) * 3, AY + (y + h) * 3

    def boxes(self, shot, keys):
        bs = [self.box(shot, k) for k in keys if k in self.shots[shot][1]]
        return min(b[0] for b in bs), min(b[1] for b in bs), max(b[2] for b in bs), max(b[3] for b in bs)

    def point(self, shot, key, fx=0.5, fy=0.5):
        x0, y0, x1, y1 = self.box(shot, key)
        return x0 + (x1 - x0) * fx, y0 + (y1 - y0) * fy

    def app(self, shot) -> Image.Image:
        d, _ = self.shots[shot]
        im = Image.open(d / f"{shot}.jpg").convert("RGB")
        return im if im.size == (WW, IH) else im.resize((WW, IH), Image.LANCZOS)


SRC: Sources | None = None


def clamp_cam(cam):
    cx, cy, vw = cam
    vh = vw * 9 / 16
    if vw <= WW:
        cx = min(max(cx, AX + vw / 2), AX + WW - vw / 2)
        cy = min(max(cy, AY + vh / 2), AY + IH - vh / 2)
    else:
        cx = min(max(cx, vw / 2), SW - vw / 2)
        cy = min(max(cy, vh / 2), SH - vh / 2)
    return cx, cy, vw


def fit(shot, keys, pad=70, vmin=1800, vmax=WW, dy=0.07):
    """Камера, при которой элементы целиком в кадре; dy — сдвиг вниз, чтобы снизу было место подписи."""
    x0, y0, x1, y1 = SRC.boxes(shot, keys)
    vw = max(x1 - x0 + 2 * pad, (y1 - y0 + 2 * pad) * 16 / 9)
    vw = min(max(vw, vmin), vmax)
    return clamp_cam(((x0 + x1) / 2, (y0 + y1) / 2 + vw * 9 / 16 * dy, vw))


def at(shot, key, vw, fx=0.5, fy=0.5, dy=0.07):
    x, y = SRC.point(shot, key, fx, fy)
    return clamp_cam((x, y + vw * 9 / 16 * dy, vw))


def at_chat(shot, key, vw, dy=0.10):
    """Крупный план реплики: левый край кадра не заходит на список игроков."""
    x, y = SRC.point(shot, key)
    left = min(SRC.box(shot, k)[0] for k in SRC.shots[shot][1] if k.startswith("bub")) - 40
    return clamp_cam((max(x, left + vw / 2), y + vw * 9 / 16 * dy, vw))


def scaled(cam, k):
    return clamp_cam((cam[0], cam[1], cam[2] * k))


# ---------------------------------------------------------------- фон и окно
@lru_cache(maxsize=1)
def backdrop_small() -> np.ndarray:
    """Тёмный фон с мягким светом за окном, 1/4 размера сцены (дальше растягивается)."""
    w, h = SW // 4, SH // 4
    y = np.linspace(0, 1, h)[:, None]
    x = np.linspace(0, 1, w)[None, :]
    top, bot = np.array((32, 35, 41), float), np.array((12, 13, 16), float)
    base = top[None, None] * (1 - y[..., None]) + bot[None, None] * y[..., None]
    glow = np.exp(-(((x - 0.5) / 0.42) ** 2 + ((y - 0.42) / 0.34) ** 2))[..., None]
    base = base + glow * np.array((22, 24, 30))[None, None]
    return np.clip(base, 0, 255).astype(np.uint8)


@lru_cache(maxsize=1)
def stage_template() -> Image.Image:
    st = Image.fromarray(backdrop_small()).resize((SW, SH), Image.BICUBIC)
    win = Image.new("RGBA", (WW, BAR + IH), (0, 0, 0, 0))
    d = ImageDraw.Draw(win)
    d.rounded_rectangle((0, 0, WW - 1, BAR + IH - 1), 40, fill=(247, 247, 248, 255))
    d.line((0, BAR - 1, WW, BAR - 1), fill=(228, 230, 233, 255), width=3)
    for i, c in enumerate([(236, 106, 95), (245, 191, 79), (98, 197, 84)]):
        d.ellipse((40 + i * 50, 33, 40 + i * 50 + 30, 63), fill=c + (255,))
    url = "vip-intelligence.app"
    f = font(500, 32)
    uw = f.getlength(url) + 100
    d.rounded_rectangle(((WW - uw) / 2, 20, (WW + uw) / 2, 76), 14, fill=WHITE + (255,))
    d.text(((WW - f.getlength(url)) / 2, 28), url, font=f, fill=(100, 106, 115, 255))
    st.paste(win, (WX, WY), win)
    return st


_stage_cache: dict[str, Image.Image] = {}


def stage(shot: str) -> Image.Image:
    if shot not in _stage_cache:
        if len(_stage_cache) >= 4:
            _stage_cache.pop(next(iter(_stage_cache)))
        st = stage_template().copy()
        mask = Image.new("L", (WW, IH), 0)
        ImageDraw.Draw(mask).rounded_rectangle((0, -80, WW - 1, IH - 1), 40, fill=255)
        st.paste(SRC.app(shot), (AX, AY), mask)
        _stage_cache[shot] = st
    return _stage_cache[shot]


def crop(shot, cam, fast=False) -> Image.Image:
    cx, cy, vw = cam
    vh = vw * 9 / 16
    return stage(shot).resize((W, H), Image.BILINEAR if fast else Image.BICUBIC,
                              box=(cx - vw / 2, cy - vh / 2, cx + vw / 2, cy + vh / 2))


@lru_cache(maxsize=1)
def backdrop_frame() -> Image.Image:
    return Image.fromarray(backdrop_small()).resize((W, H), Image.BICUBIC)


@lru_cache(maxsize=4)
def window_layer(shot: str) -> Image.Image:
    """Окно приложения размером ровно в кадр (полоса браузера — над ним), с прозрачной рамкой 2 px."""
    bar = round(BAR * W / WW)
    app = SRC.app(shot).resize((W, H), Image.LANCZOS)
    lay = Image.new("RGBA", (W + 4, H + bar + 4), (0, 0, 0, 0))
    chrome = stage_template().crop((WX, WY, WX + WW, WY + BAR + 60)).resize((W, bar + 24), Image.LANCZOS)
    body = Image.new("RGBA", (W, H + bar), (0, 0, 0, 0))
    body.paste(chrome, (0, 0))
    body.paste(app, (0, bar))
    mask = Image.new("L", body.size, 0)
    ImageDraw.Draw(mask).rounded_rectangle((0, 0, W - 1, H + bar - 1), 16, fill=255)
    lay.paste(body, (2, 2), mask)
    return lay


def persp_coeffs(src, dst):
    a, b = [], []
    for (x, y), (u, v) in zip(dst, src):
        a += [[x, y, 1, 0, 0, 0, -u * x, -u * y], [0, 0, 0, x, y, 1, -v * x, -v * y]]
        b += [u, v]
    return np.linalg.solve(np.array(a, float), np.array(b, float))


def project_window(lay: Image.Image, tilt_x, s, ty, tilt_y=0.0, f=2400.0) -> Image.Image:
    lw, lh = lay.size
    bar = lh - 4 - H
    cy0 = -bar / 2  # центр слоя смещён: приложение ровно в кадре при s=1, ty=0
    rx, ry = math.radians(tilt_x), math.radians(tilt_y)
    pts = []
    for X, Y in ((-lw / 2, -lh / 2), (lw / 2, -lh / 2), (lw / 2, lh / 2), (-lw / 2, lh / 2)):
        x, y = X * s, Y * s
        y1, z1 = y * math.cos(rx), y * math.sin(rx)
        x2, z2 = x * math.cos(ry) + z1 * math.sin(ry), -x * math.sin(ry) + z1 * math.cos(ry)
        k = f / (f + z2)
        pts.append((W / 2 + x2 * k, H / 2 + cy0 * s + ty + y1 * k))
    src = [(0, 0), (lw, 0), (lw, lh), (0, lh)]
    c = persp_coeffs(src, pts)
    return lay.transform((W, H), Image.PERSPECTIVE, tuple(c), Image.BICUBIC)


# ---------------------------------------------------------------- текст
@lru_cache(maxsize=512)
def word_img(word: str, weight: int, size: int, color: tuple) -> Image.Image:
    f = font(weight, size)
    w = int(f.getlength(word)) + 4
    im = Image.new("RGBA", (w, int(size * 1.35)), (0, 0, 0, 0))
    ImageDraw.Draw(im).text((0, 0), word, font=f, fill=color + (255,))
    return im


def layout(text, weight, size, max_w, align="left"):
    f = font(weight, size)
    space = f.getlength(" ")
    lines, cur, cur_w = [], [], 0.0
    for wd in text.split(" "):
        wl = f.getlength(wd)
        if cur and cur_w + space + wl > max_w:
            lines.append((cur, cur_w))
            cur, cur_w = [], 0.0
        cur_w = cur_w + (space if cur else 0) + wl
        cur.append(wd)
    if cur:
        lines.append((cur, cur_w))
    out, lh = [], size * 1.22
    block_w = max(w for _, w in lines)
    for i, (words, lw) in enumerate(lines):
        x = (block_w - lw) / 2 if align == "center" else 0
        for wd in words:
            out.append((wd, x, i * lh))
            x += f.getlength(wd) + space
    return out, block_w, lh * len(lines)


def put(base: Image.Image, im: Image.Image, x, y, alpha):
    if alpha <= 0.003:
        return
    if alpha < 0.997:
        im = im.copy()
        im.putalpha(im.getchannel("A").point(lambda a: int(a * alpha)))
    base.alpha_composite(im, (int(round(x)), int(round(y))))


class Caption:
    """Подпись слева внизу: тёмная плашка, слова выезжают по очереди."""

    def __init__(self, t0, t1, text, kicker=None, accent=WHITE, size=54):
        self.t0, self.t1, self.text, self.kicker, self.accent = t0, t1, text, kicker, accent
        self.size = size
        self.words, bw, bh = layout(text, 600, size, 1480)
        kh = 0
        if kicker:
            self.kwords, kw, kh = layout(kicker, 600, 27, 1480)
            bw = max(bw, kw)
            kh += 6
        self.kh = kh
        self.pad_l, self.pad_r, self.pad_y = 54, 46, 26
        self.pw, self.ph = int(bw + self.pad_l + self.pad_r), int(bh + kh + 2 * self.pad_y - 4)
        pill = rounded((self.pw, self.ph), 20, INK + (238,))
        ImageDraw.Draw(pill).rounded_rectangle((0, 0, 8, self.ph - 1), 4, fill=accent + (255,))
        self.pill = pill
        self.x, self.y = 80, H - 78 - self.ph

    def draw(self, img, t):
        if not (self.t0 <= t < self.t1 + 0.01):
            return
        pin = e_o((t - self.t0) / 0.3)
        pout = e_c((t - (self.t1 - 0.22)) / 0.22)
        a = pin * (1 - pout)
        dy = 22 * (1 - pin) + 14 * pout
        put(img, self.pill, self.x, self.y + dy, a * 0.98)
        y = self.y + self.pad_y - 4 + dy
        if self.kicker:
            for wd, x, yy in self.kwords:
                put(img, word_img(wd, 600, 27, self.accent), self.x + self.pad_l + x, y + yy, a)
            y += self.kh
        for i, (wd, x, yy) in enumerate(self.words):
            p = e_o((t - self.t0 - 0.07 - i * 0.035) / 0.34)
            put(img, word_img(wd, 600, self.size, WHITE), self.x + self.pad_l + x, y + yy + 18 * (1 - p),
                p * (1 - pout))


class BigText:
    """Крупный текст по центру (поверх затемнённого интерфейса)."""

    def __init__(self, t0, t1, text, size=118, y=None, color=WHITE, weight=700, stagger=0.07, rise=46):
        self.t0, self.t1, self.size, self.color, self.weight = t0, t1, size, color, weight
        self.stagger, self.rise = stagger, rise
        self.words, bw, bh = layout(text, weight, size, 1600, "center")
        self.x0 = (W - bw) / 2
        self.y0 = (H - bh) / 2 if y is None else y - bh / 2

    def draw(self, img, t, exit_dy=0.0):
        if not (self.t0 <= t < self.t1 + 0.01):
            return
        pout = e_c((t - (self.t1 - 0.25)) / 0.25)
        for i, (wd, x, yy) in enumerate(self.words):
            p = e_o((t - self.t0 - i * self.stagger) / 0.42)
            put(img, word_img(wd, self.weight, self.size, self.color), self.x0 + x,
                self.y0 + yy + self.rise * (1 - p) - 30 * pout - exit_dy, p * (1 - pout))


class PrioBar:
    """Фирменная полоска P0–P3 в пропорциях очереди (9 / 12 / 9 / 20)."""

    def __init__(self, t0, t1, y, width=820, h=10):
        self.t0, self.t1, self.y, self.width, self.h = t0, t1, y, width, h
        parts = [(P0C, 9), (P1C, 12), (P2C, 9), (P3C, 20)]
        tot = sum(n for _, n in parts)
        im = Image.new("RGBA", (width, h), (0, 0, 0, 0))
        d = ImageDraw.Draw(im)
        x, gap = 0.0, 6
        for c, n in parts:
            w = (width - gap * 3) * n / tot
            d.rounded_rectangle((x, 0, x + w, h - 1), h // 2, fill=c + (255,))
            x += w + gap
        self.im = im

    def draw(self, img, t):
        if t < self.t0:
            return
        p = e_io((t - self.t0) / 0.8)
        pout = e_c((t - (self.t1 - 0.25)) / 0.25)
        w = max(1, int(self.width * p))
        put(img, self.im.crop((0, 0, w, self.h)), (W - self.width) / 2, self.y, 1 - pout)


@lru_cache(maxsize=1)
def cursor() -> Image.Image:
    c = R.cursor_img()
    return c.resize((int(c.width * 1.35), int(c.height * 1.35)), Image.LANCZOS)


# ---------------------------------------------------------------- сегменты
SMOOTH = [(o, math.exp(-0.5 * (o / 0.07) ** 2)) for o in (-0.16, -0.12, -0.08, -0.04, 0.0, 0.04, 0.08, 0.12, 0.16)]


class Path3:
    def __init__(self, kfs):
        self.kfs = sorted(kfs, key=lambda k: k[0])

    def at(self, t):
        if len(self.kfs) < 2:
            return self.kfs[0][1]
        acc, wsum = [0.0, 0.0, 0.0], 0.0
        for off, w in SMOOTH:
            c = self.raw(t + off)
            acc[0] += c[0] * w
            acc[1] += c[1] * w
            acc[2] += math.log(c[2]) * w
            wsum += w
        return acc[0] / wsum, acc[1] / wsum, math.exp(acc[2] / wsum)

    def raw(self, t):
        k = self.kfs
        if t <= k[0][0]:
            return k[0][1]
        for (t0, c0, _), (t1, c1, e) in zip(k, k[1:]):
            if t < t1:
                p = EASE[e]((t - t0) / (t1 - t0))
                return (lerp(c0[0], c1[0], p), lerp(c0[1], c1[1], p),
                        math.exp(lerp(math.log(c0[2]), math.log(c1[2]), p)))
        return k[-1][1]


class Seg:
    def __init__(self, t0, t1, shot, kfs, enter=("cut", 0.0), states=(), cursor=(), clicks=(), caps=(), dim=()):
        self.t0, self.t1, self.shot = t0, t1, shot
        self.path = Path3([(t, c, e) for t, c, e in kfs])
        self.enter, self.exit = enter, ("cut", 0.0)
        self.states = sorted(states)
        self.cur = Path3([(t, (x, y, 1.0), e) for t, (x, y), e in cursor]) if cursor else None
        self.cur_span = (cursor[0][0], cursor[-1][0] + 0.6) if cursor else (0, 0)
        self.clicks = list(clicks)
        self.caps = list(caps)
        self.dim = list(dim)

    @property
    def a0(self):
        return self.t0 - self.enter[1] / 2

    @property
    def a1(self):
        return self.t1 + self.exit[1] / 2

    def camera(self, t):
        cx, cy, vw = self.path.at(t)
        # наезд-переход: уходящий кадр заранее разгоняется, входящий долго и мягко тормозит
        typ, d = self.enter
        if typ == "zoom":
            q = (t - (self.t0 - d / 2)) / (d / 2 + ZOOM_SETTLE)
            if q < 1:
                vw *= math.exp(-0.85 * (1 - e_o(q)))
        typ, d = self.exit
        if typ == "zoom":
            q = (t - (self.t1 - ZOOM_LEAD)) / (ZOOM_LEAD + d / 2)
            if q > 0:
                vw *= math.exp(-0.85 * c01(q) ** 4)
        for tc in self.clicks:
            q = (t - tc) / 0.4
            if 0 <= q < 1:
                vw *= 1 - 0.022 * math.sin(math.pi * q)
        return clamp_cam((cx, cy, vw))

    def shot_at(self, t):
        cur, prev, tsw = self.shot, None, -9.0
        for ts, name in self.states:
            if t >= ts:
                prev, cur, tsw = cur, name, ts
        return cur, prev, (t - tsw) / 0.14

    def base(self, t, fast):
        cam = self.camera(t)
        cur, prev, q = self.shot_at(t)
        im = crop(cur, cam, fast)
        if prev and q < 1:
            im = Image.blend(crop(prev, cam, fast), im, e_c(q))
        return im

    def dim_at(self, t):
        if not self.dim:
            return 0.0
        return e_c(float(np.interp(t, [d[0] for d in self.dim], [d[1] for d in self.dim])))

    def render(self, t) -> Image.Image:
        h = 0.5 / FPS
        c0, c1 = self.camera(t - h), self.camera(t + h)
        vw = (c0[2] + c1[2]) / 2
        disp = (abs(c1[0] - c0[0]) + abs(c1[1] - c0[1])) * W / vw + abs(c1[2] - c0[2]) / vw * W / 2
        span = disp * SHUTTER
        k = 1 if span < 1.0 else min(12, math.ceil(span / 1.5) + 1)
        if k == 1:
            im = self.base(t, False)
        else:
            acc = None
            for i in range(k):
                ts = t + (i / (k - 1) - 0.5) * SHUTTER / FPS
                a = np.asarray(self.base(ts, True), dtype=np.float32)
                acc = a if acc is None else acc + a
            im = Image.fromarray((acc / k + 0.5).astype(np.uint8))
        d = self.dim_at(t)
        if d > 0.01:
            sm = im.resize((W // 4, H // 4), Image.BILINEAR).filter(ImageFilter.GaussianBlur(5 * d))
            bl = sm.resize((W, H), Image.BICUBIC)
            im = Image.blend(im, bl, min(1.0, d * 1.4))
            im = Image.blend(im, Image.new("RGB", (W, H), DARK), 0.78 * d)
        im = im.convert("RGBA")
        self.overlay(im, t)
        return im

    def overlay(self, im, t):
        if self.cur and self.cur_span[0] <= t <= self.cur_span[1]:
            cx, cy, vw = self.camera(t)
            x, y, _ = self.cur.at(t)
            sx, sy = (x - (cx - vw / 2)) * W / vw, (y - (cy - vw * 9 / 32)) * W / vw
            a = c01((t - self.cur_span[0]) / 0.2) * c01((self.cur_span[1] - t) / 0.25)
            for tc in self.clicks:
                q = (t - tc) / 0.45
                if 0 <= q < 1:
                    r = 12 + 52 * e_o(q)
                    ring = Image.new("RGBA", (160, 160), (0, 0, 0, 0))
                    ImageDraw.Draw(ring).ellipse((80 - r, 80 - r, 80 + r, 80 + r), outline=INK + (int(150 * (1 - q)),),
                                                 width=5)
                    put(im, ring, sx - 80, sy - 80, a)
            put(im, cursor(), sx - 3, sy - 3, a)
        for c in self.caps:
            c.draw(im, t)


class WindowSeg(Seg):
    """Окно на тёмной сцене с перспективой (заставка и финал). keys: (t, tilt, scale, ty, ease)."""

    def __init__(self, t0, t1, shot, keys, enter=("cut", 0.0), caps=(), flash=None):
        super().__init__(t0, t1, shot, [(t0, FULLAPP, "lin")], enter, caps=caps)
        self.keys = keys
        self.flash = flash

    def params(self, t):
        acc, wsum = [0.0, 0.0, 0.0], 0.0
        for off, w in SMOOTH:
            v = self.raw_params(t + off)
            for i in range(3):
                acc[i] += v[i] * w
            wsum += w
        return tuple(a / wsum for a in acc)

    def raw_params(self, t):
        k = self.keys
        if t <= k[0][0]:
            return k[0][1:4]
        for a, b in zip(k, k[1:]):
            if t < b[0]:
                p = EASE[b[4]]((t - a[0]) / (b[0] - a[0]))
                return tuple(lerp(a[i], b[i], p) for i in (1, 2, 3))
        return k[-1][1:4]

    def render(self, t):
        h = 0.5 / FPS
        p0, p1 = self.params(t - h), self.params(t + h)
        disp = abs(p1[0] - p0[0]) * 30 + abs(p1[1] - p0[1]) * 1200 + abs(p1[2] - p0[2])
        span = disp * SHUTTER
        k = 1 if span < 1.0 else min(10, math.ceil(span / 1.5) + 1)
        lay = window_layer(self.shot)
        acc = None
        for i in range(k):
            ts = t + ((i / (k - 1) - 0.5) * SHUTTER / FPS if k > 1 else 0)
            tilt, s, ty = self.params(ts)
            fr = backdrop_frame().convert("RGBA")
            if abs(tilt) < 1e-3 and abs(s - 1) < 1e-4 and abs(ty) < 0.5:
                fr.alpha_composite(lay.crop((2, lay.height - 2 - H, 2 + W, lay.height - 2)))
            else:
                fr.alpha_composite(project_window(lay, tilt, s, ty))
            a = np.asarray(fr.convert("RGB"), dtype=np.float32)
            acc = a if acc is None else acc + a
        im = Image.fromarray((acc / k + 0.5).astype(np.uint8))
        if self.flash and self.flash[0] <= t < self.flash[1]:
            q = (t - self.flash[0]) / (self.flash[1] - self.flash[0])
            im = Image.blend(im, Image.new("RGB", (W, H), WHITE), 0.22 * (1 - e_o(q)))
        im = im.convert("RGBA")
        for c in self.caps:
            c.draw(im, t)
        return im


# ---------------------------------------------------------------- переходы
def hblur(a: np.ndarray, n: int) -> np.ndarray:
    if n < 2:
        return a
    c = np.cumsum(np.pad(a, ((0, 0), (n // 2 + 1, n - n // 2 - 1), (0, 0)), mode="edge"), axis=1, dtype=np.float32)
    return (c[:, n:] - c[:, :-n]) / n


@lru_cache(maxsize=1)
def skew_x():
    yy, xx = np.mgrid[0:H, 0:W].astype(np.float32)
    return xx + (yy / H) * 0.36 * H


def transition(typ, d, a: Image.Image, b: Image.Image, p: float) -> Image.Image:
    if typ == "zoom":
        return Image.blend(a, b, e_c((p - 0.36) / 0.28))
    A = np.asarray(a.convert("RGB"), dtype=np.float32)
    B = np.asarray(b.convert("RGB"), dtype=np.float32)
    if typ == "whip":
        s = e_s(p)
        off = int(round(W * s))
        strip = np.concatenate([A, B], axis=1)[:, off:off + W]
        speed = W * (math.pi / 2) * math.sin(math.pi * c01(p)) / d / FPS
        out = hblur(strip, int(speed * SHUTTER))
        return Image.fromarray(np.clip(out + 0.5, 0, 255).astype(np.uint8))
    if typ == "wipe":
        X = skew_x()
        sw = 0.17 * W
        span = W + 0.36 * H + 4 * sw * 1.6 + 40
        lead = -0.05 * W + span * e_c(p)
        spread = 1 + 0.6 * math.sin(math.pi * c01(p))
        out = A.copy()
        edges = [lead - i * sw * spread for i in range(5)]
        tail = edges[4]
        mb = np.clip((tail - X) / 2.0 + 0.5, 0, 1)[..., None]
        out = out * (1 - mb) + B * mb
        for i, col in enumerate((P0C, P1C, P2C, P3C)):
            right, left = edges[i], edges[i + 1]
            m = (np.clip((right - X) / 2.0 + 0.5, 0, 1) * np.clip((X - left) / 2.0 + 0.5, 0, 1))[..., None]
            out = out * (1 - m) + np.array(col, np.float32)[None, None] * m
        return Image.fromarray(np.clip(out + 0.5, 0, 255).astype(np.uint8))
    return b


# ---------------------------------------------------------------- сценарий
def build():
    S = SRC
    segs: list[Seg] = []
    over: list = []   # подписи поверх склеек
    cuts = {"whoosh": [], "wipe": [], "tick": []}

    def add(seg):
        segs.append(seg)
        if seg.enter[0] in ("zoom", "whip"):
            cuts["whoosh"].append(seg.t0)
        elif seg.enter[0] == "wipe":
            cuts["wipe"].append(seg.t0)
        return seg

    # ---------- 0–8 с: крючок — реальные переписки крупно
    c = "chat_p1010"
    p_flag0 = at_chat(c, "flag0", 2250)
    p_flag1 = at_chat(c, "flag1", 2150)
    add(Seg(0.0, 4.0, c, [(0.0, p_flag0, "lin"), (1.85, scaled(p_flag0, 0.9), "lin"),
                          (2.45, p_flag1, "c"), (4.2, scaled(p_flag1, 0.86), "lin")],
            caps=[Caption(0.35, 1.8, "Игрок просит закрыть аккаунт"),
                  Caption(2.5, 3.9, "А менеджер предлагает ему кешбэк", accent=P0C)]))
    hook = [("chat_p1003", "flag1"), ("chat_p1005", "flag0"), ("chat_p1040", "flag0")]
    for i, (sh, key) in enumerate(hook):
        t0 = 4.0 + i * 0.5
        cam = at_chat(sh, key, 2150)
        add(Seg(t0, t0 + 0.5, sh, [(t0 - 0.2, scaled(cam, 1.06), "lin"), (t0 + 0.7, scaled(cam, 0.94), "lin")],
                enter=("whip", 0.26)))
    c = "chat_p1020"
    cam = at_chat(c, "flag1", 2150)
    add(Seg(5.5, 8.0, c, [(5.3, scaled(cam, 1.06), "lin"), (6.05, scaled(cam, 0.95), "lin"),
                          (7.7, clamp_cam((cam[0], cam[1], WW * 0.96)), "c"), (8.2, clamp_cam((cam[0], cam[1], WW * 0.92)), "lin")],
            enter=("whip", 0.26), dim=[(6.05, 0.0), (6.8, 1.0), (8.0, 1.0)],
            caps=[BigText(6.35, 7.72, "Кто это заметит?", size=124)]))
    over.append(Caption(4.08, 5.98, "Такие ошибки тонут в сотнях переписок"))

    # ---------- 8–11 с: дроп — продукт
    add(WindowSeg(8.0, 11.0, "q_all",
                  [(8.0, 38.0, 0.72, 900.0, "lin"), (9.0, 16.0, 0.78, 330.0, "o"), (10.1, 12.0, 0.80, 300.0, "lin"),
                   (10.9, 0.0, 1.0, 0.0, "c")],
                  caps=[BigText(8.12, 10.45, "VIP Player Intelligence", size=104, y=150, stagger=0.09),
                        BigText(8.55, 10.45, "LLM-разбор VIP-переписок", size=42, y=246, color=SUB, weight=500,
                                stagger=0.04, rise=24)],
                  flash=(8.0, 8.3)))

    # ---------- 11–18 с: утренняя очередь → критичные → карточка
    tabs = fit("q_all", ["tabs", "loadbar", "facts"], pad=110, vmin=2600)
    rows = fit("q_crit", ["queue"], pad=60, vmin=2700, dy=0.02)
    rows = clamp_cam((rows[0], SRC.box("q_crit", "queue")[1] + rows[2] * 9 / 32 - 60, rows[2]))
    card = fit("q_p1010", ["dh", "act"], pad=90, vmin=2700)
    p0 = SRC.point("q_all", "seg_P0", 0.5, 0.55)
    r10 = SRC.point("q_crit", "row_P1010", 0.45, 0.55)
    add(Seg(11.0, 18.0, "q_all",
            [(11.0, FULLAPP, "lin"), (12.15, tabs, "c"), (12.5, scaled(tabs, 0.985), "lin"), (13.4, rows, "c"),
             (14.6, scaled(rows, 0.97), "lin"), (15.85, card, "c"), (18.2, scaled(card, 0.9), "lin")],
            states=[(12.5, "q_crit"), (15.0, "q_p1010")],
            cursor=[(11.85, (p0[0] + 420, p0[1] + 260), "lin"), (12.45, p0, "c"), (14.3, p0, "lin"),
                    (14.95, r10, "c"), (15.2, r10, "lin")],
            clicks=[12.5, 15.0],
            caps=[Caption(11.2, 12.4, "Утром — очередь: что горит сегодня"),
                  Caption(12.75, 14.75, "9 игроков нужно решить сегодня", kicker="Критично", accent=P0C),
                  Caption(15.45, 17.75, "Что сделать, кто отвечает и к какому сроку")]))
    cuts["tick"] += [12.5, 15.0]

    # ---------- 18–20 с: доказательства
    c = "chat_p1010"
    f1 = at_chat(c, "flag1", 2250)
    f2 = at_chat(c, "flag2", 2250)
    add(Seg(18.0, 20.0, c, [(17.8, f1, "lin"), (18.5, scaled(f1, 0.97), "lin"), (19.5, f2, "c"),
                            (20.4, scaled(f2, 0.95), "lin")],
            enter=("zoom", 0.4),
            caps=[Caption(18.3, 19.85, "Каждая ошибка — с цитатой из переписки")]))

    # ---------- 20–28 с: монтаж критичных
    mont = [("q_p1003", "Бонус на догон проигрыша"), ("q_p1005", "Отговаривает от вывода"),
            ("q_p1032", "Неверно про лицензию в Онтарио"), ("q_p1023", "Пропущен фрод: общая карта"),
            ("q_p1033", "Отменил вывод и дал бонус"), ("q_p1040", "Предлагает поднять лимит"),
            ("q_p1020", "Игнорирует просьбу отписаться")]
    for i, (sh, label) in enumerate(mont):
        t0 = 20.0 + i
        t1 = t0 + (2.0 if i == len(mont) - 1 else 1.0)
        cam = fit(sh, ["dh", "act"], pad=80, vmin=2700)
        add(Seg(t0, t1, sh, [(t0 - 0.3, scaled(cam, 1.05), "lin"), (t1 + 0.3, scaled(cam, 0.9), "lin")],
                enter=("wipe", 0.6) if i == 0 else ("zoom", 0.32),
                caps=[Caption(t0 + 0.1 + (0.2 if i == 0 else 0), t1 - 0.08, label, kicker="Критично", accent=P0C)]))

    # ---------- 28–33 с: команда
    ros = fit("team", ["roster"], pad=90, vmin=3000)
    cx = SRC.point("team", "crit_col")[0]
    add(Seg(28.0, 30.5, "team", [(27.7, scaled(ros, 1.05), "lin"), (28.7, ros, "lin"),
                                  (30.7, clamp_cam((cx, ros[1], ros[2] * 0.8)), "c")],
            enter=("wipe", 0.6), caps=[Caption(28.45, 30.35, "Средний балл прячет критичные ошибки")]))
    item = fit("team_alina", ["item"], pad=80, vmin=2700)
    heat = fit("team_alina", ["heat"], pad=60, vmin=2700)
    add(Seg(30.5, 33.0, "team_alina", [(30.3, item, "lin"), (30.9, scaled(item, 0.98), "lin"),
                                        (32.6, heat, "c"), (33.2, scaled(heat, 0.97), "lin")],
            enter=("whip", 0.34), caps=[Caption(30.75, 32.85, "Темы для 1:1 — с примерами из переписок")]))

    # ---------- 33–40 с: автоматика и живой LLM
    sync = fit("ch_synced", ["sync_panel"], pad=90, vmin=2900)
    add(Seg(33.0, 35.5, "ch_synced", [(32.8, scaled(sync, 1.04), "lin"), (35.7, scaled(sync, 0.88), "lin")],
            enter=("zoom", 0.4), caps=[Caption(33.3, 35.35, "Telegram, WhatsApp и почта собираются сами")]))
    aft = fit("q_after", ["dh", "act"], pad=90, vmin=2900)
    add(Seg(35.5, 38.0, "q_after", [(35.3, scaled(aft, 1.04), "lin"), (38.2, scaled(aft, 0.9), "lin")],
            enter=("zoom", 0.4),
            caps=[Caption(35.8, 37.85, "Новое сообщение — и игрок уже в очереди", kicker="Через секунды",
                          accent=P0C)]))
    chk = fit("check_result", ["iss", "act"], pad=80, vmin=2900)
    add(Seg(38.0, 40.0, "check_result", [(37.8, scaled(chk, 1.04), "lin"), (40.3, scaled(chk, 0.9), "lin")],
            enter=("whip", 0.34), caps=[Caption(38.3, 39.85, "Живой разбор моделью — за секунды")]))

    # ---------- 40–46 с: финал
    add(WindowSeg(40.0, 46.0, "q_end",
                  [(39.6, 0.0, 1.035, 0.0, "lin"), (40.1, 0.0, 1.02, 0.0, "lin"), (41.75, 14.0, 0.74, 300.0, "c"),
                   (46.0, 11.0, 0.765, 290.0, "lin")],
                  enter=("wipe", 0.6),
                  caps=[BigText(41.15, 46.5, "VIP Player Intelligence", size=104, y=165, stagger=0.09),
                        PrioBar(41.55, 46.5, 262),
                        BigText(41.95, 46.5, "Ни одна дорогая ошибка не утонет в переписке", size=40, y=318,
                                color=SUB, weight=500, stagger=0.035, rise=22)]))

    for a, b in zip(segs, segs[1:]):
        a.exit = b.enter
    fades = [(0.0, 0.55, "in"), (7.72, 8.0, "out"), (45.1, 46.0, "out")]
    return segs, over, fades, cuts


class Timeline:
    def __init__(self):
        self.segs, self.over, self.fades, self.cuts = build()
        self.duration = 46.0

    def frame(self, t) -> Image.Image:
        act = [s for s in self.segs if s.a0 <= t < s.a1]
        if len(act) >= 2:
            a, b = act[0], act[1]
            typ, d = b.enter
            p = (t - (b.t0 - d / 2)) / d
            im = transition(typ, d, a.render(t), b.render(t), p).convert("RGBA")
        else:
            im = act[0].render(t)
        for c in self.over:
            c.draw(im, t)
        im = im.convert("RGB")
        for t0, t1, kind in self.fades:
            if t0 <= t <= t1:
                q = (t - t0) / (t1 - t0)
                k = 1 - e_c(q) if kind == "in" else e_c(q)
                im = Image.blend(im, Image.new("RGB", (W, H), DARK), k)
        return im


# ---------------------------------------------------------------- вывод
def _init(dirs):
    global SRC, TL
    R.FONT_DIR = R.build_fonts(Path(tempfile.gettempdir()) / "vip_video_fonts")
    SRC = Sources(dirs)
    TL = Timeline()


TL: Timeline | None = None


def _chunk(args):
    f0, f1, path = args
    tmp = path.with_name(path.stem + ".part.mp4")
    cmd = ["ffmpeg", "-y", "-v", "error", "-f", "rawvideo", "-pix_fmt", "rgb24", "-s", f"{W}x{H}", "-r", str(FPS),
           "-i", "-", "-c:v", "libx264", "-preset", "veryfast", "-crf", "18", "-pix_fmt", "yuv420p", "-g", "120",
           str(tmp)]
    pr = subprocess.Popen(cmd, stdin=subprocess.PIPE)
    for f in range(f0, f1):
        pr.stdin.write(TL.frame(f / FPS).tobytes())
    pr.stdin.close()
    if pr.wait() != 0:
        raise RuntimeError(f"ffmpeg: {path}")
    tmp.rename(path)
    return str(path)


def render_ad(dirs: list[Path], out: Path, workers=2, chunks=8):
    _init(dirs)
    work = Path(tempfile.mkdtemp(prefix="ad_"))
    n = int(TL.duration * FPS)
    bounds = [round(n * i / chunks) for i in range(chunks + 1)]
    jobs = [(bounds[i], bounds[i + 1], work / f"c{i:02d}.mp4") for i in range(chunks)]
    with Pool(workers, initializer=_init, initargs=(dirs,)) as pool:
        for p in pool.imap(_chunk, jobs):
            print("готово:", p, flush=True)
    (work / "list.txt").write_text("".join(f"file '{j[2]}'\n" for j in jobs))
    subprocess.run(["ffmpeg", "-y", "-v", "error", "-f", "concat", "-safe", "0", "-i", str(work / "list.txt"),
                    "-c", "copy", str(work / "video.mp4")], check=True)
    from ad_music import make_music
    make_music(work / "music.wav", TL.duration, TL.cuts)
    tmp = out.with_name(out.stem + ".part.mp4")
    subprocess.run(["ffmpeg", "-y", "-v", "error", "-i", str(work / "video.mp4"), "-i", str(work / "music.wav"),
                    "-map", "0:v", "-map", "1:a", "-c:v", "copy", "-c:a", "aac", "-b:a", "192k", "-shortest",
                    "-movflags", "+faststart", str(tmp)], check=True)
    tmp.rename(out)
    shutil.rmtree(work, ignore_errors=True)
    return out


def preview(dirs: list[Path], out_dir: Path, times: list[float]):
    _init(dirs)
    out_dir.mkdir(parents=True, exist_ok=True)
    for t in times:
        TL.frame(t).save(out_dir / f"t{t:05.2f}.jpg", quality=88)
    return sorted(out_dir.glob("*.jpg"))


if __name__ == "__main__":
    render_ad([Path(sys.argv[1]), Path(sys.argv[2])], Path(sys.argv[3]))
