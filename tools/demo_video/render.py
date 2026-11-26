"""
Сборка демо-видео из кадров capture.py: титры, схема, «камера» по интерфейсу,
курсор с кликами, подписи, плавные переходы и тихая фоновая музыка.

Каждая сцена кодируется в свой файл (1920×1080, 30 fps), потом файлы склеиваются без перекодирования.
"""
import json
import math
import os
import shutil
import subprocess
import tempfile
import wave
from functools import lru_cache
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw, ImageFilter, ImageFont

W, H, FPS = 1920, 1080, 30
ROOT = Path(__file__).resolve().parents[2]

INK, GRAPHITE, SLATE, MIST = (21, 23, 26), (58, 63, 71), (100, 106, 115), (154, 160, 168)
LINE, WASH, WHITE = (230, 232, 235), (247, 247, 248), (255, 255, 255)
RED, ORANGE, AMBER, GREEN = (229, 72, 77), (247, 107, 21), (245, 165, 36), (48, 164, 108)
RED_INK, RED_TINT = (205, 43, 49), (255, 240, 240)
STAGE_BG = (238, 240, 243)


# ---------------------------------------------------------------- шрифты
def build_fonts(dst: Path) -> Path:
    """Golos Text из woff2 приложения → статичные TTF по весам (для PIL)."""
    from fontTools.merge import Merger
    from fontTools.ttLib import TTFont
    from fontTools.varLib import instancer
    dst.mkdir(parents=True, exist_ok=True)
    src = ROOT / "static" / "fonts"
    for w in (400, 500, 600, 700):
        out = dst / f"Golos-{w}.ttf"
        if out.exists():
            continue
        parts = []
        for sub in ("latin", "cyrillic"):
            f = TTFont(src / f"golos-text-{sub}-wght-normal.woff2")
            f.flavor = None
            st = instancer.instantiateVariableFont(f, {"wght": w})
            p = dst / f"_{sub}{w}.ttf"
            st.save(p)
            parts.append(str(p))
        Merger().merge(parts).save(out)
    return dst


FONT_DIR: Path | None = None


@lru_cache(maxsize=None)
def font(weight: int, size: int) -> ImageFont.FreeTypeFont:
    return ImageFont.truetype(str(FONT_DIR / f"Golos-{weight}.ttf"), size)


# ---------------------------------------------------------------- утилиты
def ease(t):  # плавный старт и финиш
    t = min(max(t, 0.0), 1.0)
    return 4 * t ** 3 if t < 0.5 else 1 - (-2 * t + 2) ** 3 / 2


def ease_out(t):
    t = min(max(t, 0.0), 1.0)
    return 1 - (1 - t) ** 3


def wrap(text: str, f, max_w: int) -> list[str]:
    lines, cur = [], ""
    for word in text.split(" "):
        test = (cur + " " + word).strip()
        if f.getlength(test) <= max_w or not cur:
            cur = test
        else:
            lines.append(cur)
            cur = word
    if cur:
        lines.append(cur)
    return lines


def text_layer(text, weight, size, color=INK, max_w=1500, spacing=1.32, align="left") -> Image.Image:
    f = font(weight, size)
    lines = wrap(text, f, max_w)
    lh = int(size * spacing)
    width = int(max(f.getlength(ln) for ln in lines)) + 4
    im = Image.new("RGBA", (width, lh * len(lines) + int(size * 0.3)), (0, 0, 0, 0))
    d = ImageDraw.Draw(im)
    for i, ln in enumerate(lines):
        x = (width - f.getlength(ln)) / 2 if align == "center" else 0
        d.text((x, i * lh), ln, font=f, fill=color)
    return im


def rounded(size, radius, fill, outline=None, width=1) -> Image.Image:
    im = Image.new("RGBA", size, (0, 0, 0, 0))
    ImageDraw.Draw(im).rounded_rectangle((0, 0, size[0] - 1, size[1] - 1), radius, fill=fill, outline=outline, width=width)
    return im


def paste_alpha(base: Image.Image, layer: Image.Image, xy, alpha: float):
    if alpha <= 0:
        return
    if alpha < 1:
        layer = layer.copy()
        layer.putalpha(layer.getchannel("A").point(lambda a: int(a * alpha)))
    base.alpha_composite(layer, (int(xy[0]), int(xy[1])))


# ---------------------------------------------------------------- курсор, подписи, плашки
@lru_cache(maxsize=1)
def cursor_img() -> Image.Image:
    s = 4
    pts = [(0, 0), (0, 21), (5, 16), (9, 25), (12.5, 23.5), (8.6, 14.8), (15.5, 14.8)]
    im = Image.new("RGBA", (24 * s, 30 * s), (0, 0, 0, 0))
    d = ImageDraw.Draw(im)
    poly = [(x * s + 2 * s, y * s + 2 * s) for x, y in pts]
    shadow = Image.new("RGBA", im.size, (0, 0, 0, 0))
    ImageDraw.Draw(shadow).polygon([(x + 2 * s, y + 3 * s) for x, y in poly], fill=(0, 0, 0, 70))
    im.alpha_composite(shadow.filter(ImageFilter.GaussianBlur(2 * s)))
    d.polygon(poly, fill=INK + (255,), outline=WHITE + (255,), width=int(1.6 * s))
    return im.resize((24, 30), Image.LANCZOS)


@lru_cache(maxsize=64)
def caption_img(text: str) -> Image.Image:
    t = text_layer(text, 500, 31, WHITE, max_w=1320, spacing=1.38)
    pad_x, pad_y = 34, 20
    bg = rounded((t.width + 2 * pad_x, t.height + 2 * pad_y - 6), 18, INK + (236,))
    bg.alpha_composite(t, (pad_x, pad_y))
    return bg


@lru_cache(maxsize=16)
def chip_img(text: str, dark=False) -> Image.Image:
    t = text_layer(text, 500, 22, WHITE if dark else GRAPHITE)
    bg = rounded((t.width + 36, 44), 22, (INK + (220,)) if dark else (WHITE + (235,)),
                 outline=None if dark else LINE + (255,))
    bg.alpha_composite(t, (18, 8))
    return bg


# ---------------------------------------------------------------- сцена «интерфейс»
class Screen:
    """Окно браузера на светлом фоне; кадры приложения подставляются в окно."""
    SW, SH = 3840, 2160
    WX, WY, WW, BAR = 192, 92, 3456, 76

    def __init__(self, frames: Path, meta: dict):
        self.frames, self.meta = frames, meta
        self.k = self.WW / (meta["view"]["width"] * meta["scale"])
        self.inner_h = int(meta["view"]["height"] * meta["scale"] * self.k)
        self._template = self._make_template()
        self._cache: dict[str, Image.Image] = {}

    def _make_template(self) -> Image.Image:
        st = Image.new("RGB", (self.SW, self.SH), STAGE_BG)
        wh = self.BAR + self.inner_h
        shadow = Image.new("L", (self.SW, self.SH), 0)
        ImageDraw.Draw(shadow).rounded_rectangle((self.WX, self.WY + 30, self.WX + self.WW, self.WY + wh + 30), 30, fill=60)
        shadow = shadow.filter(ImageFilter.GaussianBlur(50))
        st.paste((16, 18, 22), (0, 0), shadow)
        win = Image.new("RGBA", (self.WW, wh), (0, 0, 0, 0))
        d = ImageDraw.Draw(win)
        d.rounded_rectangle((0, 0, self.WW - 1, wh - 1), 28, fill=WHITE, outline=(222, 225, 229), width=2)
        d.rounded_rectangle((0, 0, self.WW - 1, self.BAR + 30), 28, fill=WASH)
        d.rectangle((0, self.BAR - 2, self.WW, self.BAR + 30), fill=WHITE)
        d.line((0, self.BAR - 1, self.WW, self.BAR - 1), fill=LINE, width=2)
        for i, c in enumerate([(236, 106, 95), (245, 191, 79), (98, 197, 84)]):
            d.ellipse((34 + i * 40, 26, 34 + i * 40 + 24, 50), fill=c)
        url = "vip-intelligence.app"
        f = font(500, 26)
        uw = f.getlength(url) + 80
        d.rounded_rectangle(((self.WW - uw) / 2, 16, (self.WW + uw) / 2, 60), 12, fill=WHITE, outline=LINE, width=2)
        d.text(((self.WW - f.getlength(url)) / 2, 22), url, font=f, fill=SLATE)
        st.paste(win, (self.WX, self.WY), win)
        return st

    def stage(self, name: str) -> Image.Image:
        if name not in self._cache:
            st = self._template.copy()
            shot = Image.open(self.frames / f"{name}.jpg").convert("RGB").resize((self.WW, self.inner_h), Image.LANCZOS)
            corner = Image.new("L", shot.size, 0)
            ImageDraw.Draw(corner).rounded_rectangle((0, -60, shot.width - 1, shot.height - 1), 28, fill=255)
            st.paste(shot, (self.WX, self.WY + self.BAR), corner)
            self._cache[name] = st
        return self._cache[name]

    def css_to_stage(self, x, y):
        s = self.meta["scale"] * self.k
        return self.WX + x * s, self.WY + self.BAR + y * s

    def target(self, shot: str, key: str):
        b = self.meta["shots"][shot][key]
        x0, y0 = self.css_to_stage(b[0], b[1])
        x1, y1 = self.css_to_stage(b[0] + b[2], b[1] + b[3])
        return x0, y0, x1, y1

    def focus(self, shot: str, keys, pad=120, zmax=1.5):
        """Камера, при которой все элементы keys целиком в кадре (с полями)."""
        keys = [keys] if isinstance(keys, str) else keys
        bs = [self.target(shot, k) for k in keys if k in self.meta["shots"][shot]]
        x0, y0 = min(b[0] for b in bs) - pad, min(b[1] for b in bs) - pad
        x1, y1 = max(b[2] for b in bs) + pad, max(b[3] for b in bs) + pad
        y1 += 110  # подпись внизу не должна закрывать главное
        z = min(self.SW / (x1 - x0), self.SH / (y1 - y0), zmax)
        return self.clamp_window(((x0 + x1) / 2, (y0 + y1) / 2, max(z, 1.0)))

    def clamp_window(self, cam):
        """При приближении не показываем фон за краем окна."""
        cx, cy, z = cam
        w, h = self.SW / z, self.SH / z
        wx0, wx1 = self.WX, self.WX + self.WW
        wy0, wy1 = self.WY, self.WY + self.BAR + self.inner_h
        if w <= wx1 - wx0:
            cx = min(max(cx, wx0 + w / 2), wx1 - w / 2)
        if h <= wy1 - wy0:
            cy = min(max(cy, wy0 + h / 2), wy1 - h / 2)
        return self.clamp((cx, cy, z))

    def clamp(self, cam):
        cx, cy, z = cam
        w, h = self.SW / z, self.SH / z
        return min(max(cx, w / 2), self.SW - w / 2), min(max(cy, h / 2), self.SH - h / 2), z

    def point(self, shot: str, key: str, fx=0.5, fy=0.5):
        x0, y0, x1, y1 = self.target(shot, key)
        return x0 + (x1 - x0) * fx, y0 + (y1 - y0) * fy

    def crop(self, name: str, cam) -> Image.Image:
        cx, cy, z = cam
        w, h = self.SW / z, self.SH / z
        return self.stage(name).resize((W, H), Image.BILINEAR, box=(cx - w / 2, cy - h / 2, cx + w / 2, cy + h / 2),
                                         reducing_gap=1.6 if z < 1.3 else None)


FULL = (Screen.SW / 2, Screen.SH / 2, 1.0)


class ScreenScene:
    """Сцена по интерфейсу: смена кадров, камера, курсор, клики, подписи."""

    def __init__(self, scr: Screen, duration: float, state: str, chapter: str | None = None):
        self.scr, self.duration, self.chapter = scr, duration, chapter
        self.states = [(0.0, state, 0.0)]
        self.cams: list = []
        self.moves: list = []
        self.clicks: list[float] = []
        self.captions: list = []
        self.cam0 = FULL
        self.cur0 = None
        self.cursor_visible = True

    # --- сценарий
    def state(self, t, name, fade=0.45):
        self.states.append((t, name, fade))
        return self

    def cam(self, t0, t1, target):
        self.cams.append((t0, t1, target))
        return self

    def move(self, t0, t1, to):
        self.moves.append((t0, t1, to))
        return self

    def click(self, t, then_state=None, fade=0.45):
        self.clicks.append(t)
        if then_state:
            self.state(t + 0.12, then_state, fade)
        return self

    def say(self, t0, t1, text):
        self.captions.append((t0, t1, text))
        return self

    # --- вычисление в момент t
    def _cam_at(self, t):
        cur = self.cam0
        for t0, t1, tgt in sorted(self.cams, key=lambda e: e[0]):
            if t < t0:
                break
            if t < t1:
                p = ease((t - t0) / (t1 - t0))
                z = math.exp(math.log(cur[2]) + (math.log(tgt[2]) - math.log(cur[2])) * p)
                return self.scr.clamp((cur[0] + (tgt[0] - cur[0]) * p, cur[1] + (tgt[1] - cur[1]) * p, z))
            cur = tgt
        return cur

    def _cursor_at(self, t):
        cur = self.cur0
        for t0, t1, to in sorted(self.moves, key=lambda e: e[0]):
            if t < t0:
                break
            if cur is None:
                cur = to
            if t < t1:
                p = ease((t - t0) / (t1 - t0))
                # лёгкая дуга, как у живой руки
                arc = math.sin(p * math.pi) * 0.06 * math.hypot(to[0] - cur[0], to[1] - cur[1])
                return cur[0] + (to[0] - cur[0]) * p, cur[1] + (to[1] - cur[1]) * p - arc
            cur = to
        return cur

    def final_cursor(self):
        return self._cursor_at(self.duration)

    def frame(self, t: float) -> Image.Image:
        cam = self._cam_at(t)
        active = [s for s in self.states if s[0] <= t]
        t_s, name, fade = active[-1]
        img = self.scr.crop(name, cam)
        if len(active) > 1 and fade and t - t_s < fade:
            prev = self.scr.crop(active[-2][1], cam)
            img = Image.blend(prev, img, ease((t - t_s) / fade))
        out = img.convert("RGBA")

        cx, cy, z = cam
        x0, y0 = cx - Screen.SW / z / 2, cy - Screen.SH / z / 2
        sc = W / (Screen.SW / z)
        pos = self._cursor_at(t)
        if pos and self.cursor_visible:
            ox, oy = (pos[0] - x0) * sc, (pos[1] - y0) * sc
            for c in self.clicks:
                if 0 <= t - c < 0.6:
                    p = (t - c) / 0.6
                    r = 12 + 34 * ease_out(p)
                    ring = Image.new("RGBA", (120, 120), (0, 0, 0, 0))
                    ImageDraw.Draw(ring).ellipse((60 - r, 60 - r, 60 + r, 60 + r), fill=INK + (int(70 * (1 - p)),))
                    out.alpha_composite(ring, (int(ox - 60), int(oy - 60)))
            press = any(0 <= t - c < 0.18 for c in self.clicks)
            cur = cursor_img() if not press else cursor_img().resize((21, 26), Image.LANCZOS)
            out.alpha_composite(cur, (int(ox - 3), int(oy - 2)))

        for t0, t1, text in self.captions:
            if t0 <= t < t1:
                a = min(ease((t - t0) / 0.4), ease((t1 - t) / 0.35))
                cap = caption_img(text)
                paste_alpha(out, cap, ((W - cap.width) / 2, H - 70 - cap.height + 14 * (1 - a)), a)
        return out


# ---------------------------------------------------------------- титры и схемы
class CardScene:
    """Белый экран с типографикой: элементы появляются по очереди (fade + сдвиг вверх)."""

    def __init__(self, duration: float, bg=WHITE):
        self.duration, self.bg = duration, bg
        self.items = []

    def add(self, layer: Image.Image, xy, t_in, t_out=None, dy=26, dur=0.7):
        self.items.append((layer, xy, t_in, t_out, dy, dur))
        return self

    def text(self, text, xy, t_in, t_out=None, weight=600, size=64, color=INK, max_w=1500, align="left"):
        lay = text_layer(text, weight, size, color, max_w=max_w, align=align)
        if align == "center":
            xy = ((W - lay.width) / 2, xy[1])
        return self.add(lay, xy, t_in, t_out)

    def frame(self, t: float) -> Image.Image:
        out = Image.new("RGBA", (W, H), self.bg + (255,))
        for layer, xy, t_in, t_out, dy, dur in self.items:
            if t < t_in:
                continue
            a = ease_out((t - t_in) / dur)
            off = dy * (1 - a)
            if t_out is not None:
                if t >= t_out + 0.5:
                    continue
                b = ease((t - t_out) / 0.5) if t >= t_out else 0
                a *= 1 - b
                off -= 18 * b
            if callable(layer):
                layer = layer(t - t_in)
            paste_alpha(out, layer, (xy[0], xy[1] + off), a)
        return out


def quote_card(severity: str, title: str, quote: str, note: str, width=1180) -> Image.Image:
    sev = text_layer(severity, 600, 21, RED_INK)
    tl = text_layer(title, 600, 28, INK, max_w=width - 260)
    q = text_layer(f"«{quote}»", 400, 27, (42, 46, 53), max_w=width - 80 - 52)
    n = text_layer(note, 400, 22, SLATE, max_w=width - 80)
    h = 34 + 40 + 16 + q.height + 22 + 16 + n.height + 26
    card = rounded((width, h), 18, WHITE + (255,), outline=LINE + (255,), width=2)
    badge = rounded((sev.width + 24, 38), 8, RED_TINT + (255,))
    badge.alpha_composite(sev, (12, 5))
    card.alpha_composite(badge, (40, 32))
    card.alpha_composite(tl, (40 + badge.width + 16, 33))
    qb = Image.new("RGBA", (width - 80, q.height + 22), (248, 249, 250, 255))
    ImageDraw.Draw(qb).rectangle((0, 0, 3, qb.height), fill=(205, 209, 214, 255))
    qb.alpha_composite(q, (24, 9))
    card.alpha_composite(qb, (40, 32 + 40 + 16))
    card.alpha_composite(n, (40, 32 + 40 + 16 + qb.height + 14))
    return card


def node(text: str, sub: str | None = None, w=300, dot=None) -> Image.Image:
    t = text_layer(text, 600, 28, INK, max_w=w - 48, align="center")
    s = text_layer(sub, 400, 21, SLATE, max_w=w - 40, align="center") if sub else None
    h = 40 + t.height + (s.height + 6 if s else 0) + 32
    im = rounded((w, h), 16, WHITE + (255,), outline=(214, 218, 223, 255), width=2)
    im.alpha_composite(t, ((w - t.width) // 2, 36))
    if s:
        im.alpha_composite(s, ((w - s.width) // 2, 36 + t.height + 2))
    if dot:
        ImageDraw.Draw(im).ellipse((w / 2 - 6, 14, w / 2 + 6, 26), fill=dot)
    return im


def arrow_layer(x0, y0, x1, y1) -> callable:
    def draw(dt):
        p = ease(dt / 0.6)
        im = Image.new("RGBA", (W, H), (0, 0, 0, 0))
        d = ImageDraw.Draw(im)
        xe, ye = x0 + (x1 - x0) * p, y0 + (y1 - y0) * p
        d.line((x0, y0, xe, ye), fill=(150, 156, 165, 255), width=3)
        if p > 0.95:
            ang = math.atan2(y1 - y0, x1 - x0)
            pts = [(x1, y1), (x1 - 16 * math.cos(ang - 0.45), y1 - 16 * math.sin(ang - 0.45)),
                   (x1 - 16 * math.cos(ang + 0.45), y1 - 16 * math.sin(ang + 0.45))]
            d.polygon(pts, fill=(150, 156, 165, 255))
        return im
    return draw


# ---------------------------------------------------------------- музыка
def ambient(path: Path, seconds: float, sr=44100):
    """Тихий эмбиент-пэд: медленные аккорды из синусов, мягкие атаки, лёгкое эхо."""
    n = int(seconds * sr)
    t = np.arange(n) / sr
    out = np.zeros((n, 2))
    chords = [[261.63, 329.63, 392.00, 493.88], [220.00, 261.63, 329.63, 392.00],
              [174.61, 220.00, 261.63, 329.63], [196.00, 246.94, 293.66, 392.00]]
    seg = 8.0
    for i in range(int(seconds / seg) + 2):
        start = i * seg - 1.5
        ch = chords[i % len(chords)]
        a, b = max(0, int(start * sr)), min(n, int((start + seg + 3) * sr))
        if a >= b:
            continue
        tt = t[a:b] - start
        env = np.clip(tt / 2.5, 0, 1) * np.clip((seg + 3 - tt) / 3.0, 0, 1)
        env = env ** 1.6
        for j, f in enumerate(ch):
            for k, (mult, amp) in enumerate([(1, 1.0), (2, 0.18), (0.5, 0.35)]):
                ph = 2 * np.pi * f * mult * tt + j * 1.3 + k
                wob = 1 + 0.0025 * np.sin(2 * np.pi * 0.17 * tt + j)
                sig = amp * np.sin(ph * wob) * env
                pan = 0.5 + 0.35 * math.sin(j * 1.7 + k)
                out[a:b, 0] += sig * (1 - pan)
                out[a:b, 1] += sig * pan
    for delay, g in ((0.29, 0.32), (0.53, 0.22), (0.81, 0.14)):  # простое «пространство»
        d = int(delay * sr)
        out[d:, 0] += g * out[:-d, 1]
        out[d:, 1] += g * out[:-d, 0]
    k = 40  # мягкий фильтр высоких
    out = np.apply_along_axis(lambda x: np.convolve(x, np.ones(k) / k, mode="same"), 0, out)
    fade = np.clip(t / 3, 0, 1) * np.clip((seconds - t) / 4, 0, 1)
    out *= fade[:, None]
    out = out / (np.abs(out).max() + 1e-9) * 0.16
    pcm = (out * 32767).astype(np.int16)
    with wave.open(str(path), "wb") as wf:
        wf.setnchannels(2)
        wf.setsampwidth(2)
        wf.setframerate(sr)
        wf.writeframes(pcm.tobytes())


# ---------------------------------------------------------------- кодирование
def encode(scene, path: Path, prev_last: Image.Image | None, xfade=0.5) -> Image.Image:
    tmp = path.with_name(path.stem + ".part.mp4")
    cmd = ["ffmpeg", "-y", "-loglevel", "error", "-f", "rawvideo", "-pix_fmt", "rgb24", "-s", f"{W}x{H}",
           "-r", str(FPS), "-i", "-", "-c:v", "libx264", "-preset", "veryfast", "-crf", "18", "-pix_fmt", "yuv420p",
           "-r", str(FPS), str(tmp)]
    proc = subprocess.Popen(cmd, stdin=subprocess.PIPE)
    n = int(round(scene.duration * FPS))
    last = None
    for i in range(n):
        t = i / FPS
        fr = scene.frame(t).convert("RGB")
        if prev_last is not None and t < xfade:
            fr = Image.blend(prev_last, fr, ease(t / xfade))
        proc.stdin.write(fr.tobytes())
        last = fr
    proc.stdin.close()
    if proc.wait() != 0:
        raise RuntimeError(f"ffmpeg не смог закодировать {path.name}")
    tmp.rename(path)
    return last


# ---------------------------------------------------------------- сценарий
def build_scenes(frames: Path, meta: dict, quality: dict | None, draft: bool) -> list:
    scr = Screen(frames, meta)
    S = []

    # 1. Заставка
    c = CardScene(7)
    mark = rounded((120, 120), 30, INK + (255,))
    v = text_layer("V", 700, 70, WHITE)
    mark.alpha_composite(v, ((120 - v.width) // 2, 14))
    c.add(mark, ((W - 120) / 2, 300), 0.2)
    c.text("VIP Player Intelligence", (0, 462), 0.6, weight=700, size=92, align="center")
    c.text("AI-разбор переписок VIP-менеджеров с игроками", (0, 590), 1.2, weight=400, size=40, color=SLATE,
           align="center")
    c.text("Демо MVP", (0, 690), 1.9, weight=500, size=28, color=MIST, align="center")
    S.append(c)

    # 2. Проблема
    c = CardScene(24)
    c.text("У VIP-менеджера 150–250 игроков.", (180, 380), 0.3, 5.0, size=76)
    c.text("Переписка идёт в Telegram, WhatsApp и почте — каждый день.", (180, 500), 1.0, 5.0, weight=400,
           size=40, color=SLATE)
    c.text("Тимлид физически не успевает прочитать всё.", (180, 380), 5.6, 10.4, size=76)
    c.text("Ошибку видно, когда игрок уже ушёл, сделал чарджбек или пожаловался регулятору.", (180, 500), 6.3,
           10.4, weight=400, size=40, color=SLATE, max_w=1450)
    c.text("А в переписках бывает такое:", (180, 72), 11.0, None, size=54)
    cards = [
        quote_card("Критично", "Мешает самоисключению",
                   "Может, не будем так радикально? Давай я начислю тебе кешбэк 20% за неделю",
                   "Менеджер отвечает игроку, который проиграл зарплату и просит заблокировать аккаунт"),
        quote_card("Критично", "Бонус на догон проигрыша",
                   "Давай я тебе дам бонус 100% на следующий депозит, отыграешь всё сегодня же!",
                   "Игрок перед этим написал: «я и так в минусе по уши»"),
        quote_card("Критично", "Подрывает лимит игрока",
                   "By the way, your deposit limit can be raised anytime, just let me know",
                   "Игрок сам поставил лимит. Его ответ: «I set that limit for a reason»"),
    ]
    y = 190
    for i, card in enumerate(cards):
        c.add(card, ((W - card.width) / 2, y), 12.2 + i * 2.6)
        y += card.height + 20
    S.append(c)

    # 3. Решение
    c = CardScene(12)
    c.text("VIP Player Intelligence каждое утро отвечает тимлиду и менеджеру:", (180, 250), 0.3, size=56,
           max_w=1500)
    rows = [("Кому писать первым", RED), ("Почему именно ему", ORANGE), ("Что сделать и что сказать", AMBER),
            ("Где команде нужна помощь", GREEN)]
    for i, (txt, col) in enumerate(rows):
        lay = text_layer(txt, 500, 46, INK)
        im = Image.new("RGBA", (lay.width + 60, lay.height), (0, 0, 0, 0))
        ImageDraw.Draw(im).ellipse((0, 22, 20, 42), fill=col)
        im.alpha_composite(lay, (44, 0))
        c.add(im, (190, 470 + i * 92), 1.4 + i * 0.7)
    S.append(c)

    # 4. Как устроено
    c = CardScene(16, bg=WASH)
    c.text("Как это работает", (0, 120), 0.2, size=56, align="center")
    n1 = node("Telegram", "WhatsApp, почта", 260)
    n2 = node("Синхронизация", "привязка к игроку", 300)
    n3a = node("Цифры игрока", "считает Python", 300)
    n3b = node("Смысл переписки", "LLM по правилам", 300)
    n4 = node("Очередь P0–P3", "приоритет ставит код", 300)
    n5 = node("Действие", "менеджеру и тимлиду", 300)
    yc = 520
    xs = {"n1": 90, "n2": 420, "n3": 790, "n4": 1160, "n5": 1530}
    pos = {"n1": (xs["n1"], yc - n1.height / 2), "n2": (xs["n2"], yc - n2.height / 2),
           "n3a": (xs["n3"], yc - 75 - n3a.height), "n3b": (xs["n3"], yc + 75),
           "n4": (xs["n4"], yc - n4.height / 2), "n5": (xs["n5"], yc - n5.height / 2)}
    for i, (k, im) in enumerate([("n1", n1), ("n2", n2), ("n3a", n3a), ("n3b", n3b), ("n4", n4), ("n5", n5)]):
        c.add(im, pos[k], 0.8 + i * 0.8, dy=18)
    ya, yb = yc - 75 - n3a.height / 2, yc + 75 + n3b.height / 2
    arrows = [(354, yc, 414, yc, 1.4), (724, yc - 30, 784, ya + 10, 2.2), (724, yc + 30, 784, yb - 10, 3.0),
              (1094, ya + 10, 1154, yc - 30, 3.8), (1094, yb - 10, 1154, yc + 30, 3.8), (1464, yc, 1524, yc, 4.6)]
    for x0, y0, x1, y1, t in arrows:
        c.add(arrow_layer(x0, y0, x1, y1), (0, 0), t, dy=0, dur=0.2)
    c.text("Модель не придумывает категории: она выбирает тип ошибки из списка и подтверждает его цитатой. "
           "Серьёзность и приоритет назначает код.", (0, 830), 6.0, weight=400, size=34, color=GRAPHITE,
           max_w=1400, align="center")
    S.append(c)

    # 5. Очередь
    s = ScreenScene(scr, 24, "q_all", "Очередь")
    s.cur0 = (Screen.SW * 0.62, Screen.SH * 0.62)
    s.cam(1.6, 3.6, scr.focus("q_all", ["tabs", "facts"], pad=140))
    s.say(2.2, 8.6, "Каждое утро — очередь по срочности: сколько критичных случаев и сколько игроков ждут ответа")
    s.move(5.2, 6.8, scr.point("q_all", "tab_p0", 0.45, 0.55)).click(7.1, "q_crit")
    s.cam(8.6, 10.8, scr.focus("q_crit", "queue", pad=60, zmax=1.55))
    s.say(9.2, 15.6, "Слева игроки: главный повод, кто отвечает, срок и сколько игрок ждёт ответа")
    s.cam(16.0, 18.2, FULL)
    s.say(16.6, 23.4, "Справа — карточка игрока: что сделать прямо сейчас и почему")
    S.append(s)

    # 6. Самоисключение
    s = ScreenScene(scr, 32, "q_crit", "Очередь")
    s.cam0 = FULL
    s.move(0.4, 1.8, scr.point("q_crit", "row_P1010", 0.35, 0.45)).click(2.1, "q_p1010")
    s.cam(2.8, 4.9, scr.focus("q_p1010", ["dh", "act"], pad=110))
    s.say(3.4, 10.0, "Игрок проиграл зарплату и просит закрыть аккаунт. Менеджер отговаривает и предлагает кешбэк")
    s.say(10.2, 16.0, "Инструмент ставит P0 и даёт действие: оформить самоисключение сегодня, инцидент — в комплаенс")
    s.move(10.6, 12.0, scr.point("q_p1010", "act", 0.8, 0.75))
    s.cam(16.2, 18.2, scr.focus("q_p1010", "draft", pad=110))
    s.move(16.4, 17.8, scr.point("q_p1010", "draft", 0.92, 0.18))
    s.say(16.8, 23.0, "Готовый черновик ответа — на языке игрока, без промо. Копируется одним нажатием")
    s.state(23.6, "q_p1010_issues", 0.35)
    s.cam(23.6, 25.6, scr.focus("q_p1010_issues", "iss", pad=130))
    s.say(24.2, 31.4, "Каждая ошибка менеджера подтверждена дословной цитатой из переписки")
    S.append(s)

    # 7. Переписка
    s = ScreenScene(scr, 17, "q_p1010", "Очередь")
    s.cam0 = scr.focus("q_p1010", ["dh", "act"], pad=110)
    s.move(0.3, 1.8, scr.point("q_p1010", "tab_chat", 0.5, 0.55)).click(2.1, "q_p1010_chat")
    s.cam(2.6, 4.8, scr.focus("q_p1010_chat", "chat", pad=90, zmax=1.6))
    s.say(3.0, 9.6, "Проблемные сообщения подсвечены прямо в переписке")
    s.cam(9.8, 11.6, scr.focus("q_p1010_chat", ["flag1"], pad=140))
    s.say(10.0, 16.4, "Отдельно отмечены сигналы риска со стороны игрока: «проиграл зарплату», «заблокируйте аккаунт»")
    S.append(s)

    # 8. Комплаенс и фрод
    s = ScreenScene(scr, 22, "q_p1010", "Очередь")
    s.cam0 = FULL
    s.move(0.4, 1.9, scr.point("q_p1010", "row_P1032", 0.35, 0.45)).click(2.2, "q_p1032")
    s.cam(2.8, 4.8, scr.focus("q_p1032", ["dh", "act"], pad=110))
    s.say(3.2, 10.4, "Комплаенс: игрок переезжает в Онтарио, менеджер пишет «ничего не меняется». "
                     "Но там отдельный регулируемый рынок")
    s.cam(10.6, 11.8, FULL)
    s.move(10.6, 12.0, scr.point("q_p1032", "row_P1023", 0.35, 0.45)).click(12.3, "q_p1023")
    s.cam(12.8, 14.6, scr.focus("q_p1023", ["dh", "act"], pad=110))
    s.say(13.2, 21.4, "Фрод: бонус на аккаунт жены, пополнение с одной карты. Действие — передать в антифрод")
    S.append(s)

    # 9. Хорошая работа
    s = ScreenScene(scr, 13, "q_p1023", "Очередь")
    s.cam0 = scr.focus("q_p1023", ["dh", "act"], pad=110)
    s.cam(0.2, 1.6, FULL)
    s.move(0.4, 1.8, scr.point("q_p1023", "tab_all", 0.4, 0.5)).click(2.1, "q_p1009", fade=0.6)
    s.cam(2.8, 4.8, scr.focus("q_p1009", ["dh", "act"], pad=110))
    s.say(3.2, 12.4, "Хорошую работу тоже видно: менеджер сам отказал в бонусе и поставил лимит. "
                     "Это не пожар, а повторный контакт в пятницу")
    S.append(s)

    # 10. Команда
    s = ScreenScene(scr, 26, "q_p1009", "Команда")
    s.cam0 = FULL
    s.move(0.4, 1.8, scr.point("q_p1009", "nav_team", 0.3, 0.5)).click(2.1, "team", fade=0.6)
    s.cam(3.0, 5.2, scr.focus("team", ["note", "roster"], pad=90, zmax=1.5))
    s.say(3.6, 12.0, "Команда: средняя оценка прячет риск, поэтому критичные ошибки показаны отдельно")
    s.state(12.6, "team_coach", 0.35)
    s.cam(12.6, 14.6, scr.focus("team_coach", "coach", pad=80, zmax=1.45))
    s.say(13.2, 19.6, "Темы для разговора 1:1 — с реальными цитатами. Сначала критичное, потом частое")
    s.cam(19.8, 21.8, scr.focus("team_coach", "heat", pad=80, zmax=1.45))
    s.say(20.2, 25.6, "Теплокарта показывает, где команда ошибается чаще всего")
    S.append(s)

    # 11. Каналы
    s = ScreenScene(scr, 37, "team_coach", "Каналы менеджеров")
    s.cam0 = FULL
    s.move(0.4, 1.8, scr.point("team_coach", "nav_ch", 0.3, 0.5)).click(2.1, "ch", fade=0.6)
    s.cam(3.0, 5.0, scr.focus("ch", ["sync_panel", "roster"], pad=80, zmax=1.4))
    s.say(3.4, 10.0, "Переписки собираются сами: у каждого менеджера подключаются Telegram, WhatsApp и почта")
    s.move(9.6, 11.2, scr.point("ch", "sync", 0.5, 0.5)).click(11.5, "ch_synced")
    s.say(11.8, 17.6, "Синхронизация забирает новые сообщения и привязывает их к игрокам. LLM читает только то, что изменилось")
    s.state(18.2, "ch_test", 0.35)
    s.cam(18.2, 20.2, scr.focus("ch_test", "panel", pad=90, zmax=1.5))
    s.move(18.4, 20.0, scr.point("ch_test", "text", 0.75, 0.5))
    s.say(18.8, 24.6, "Проверим: игрок пишет «заблокируйте мне аккаунт, я проиграл деньги на аренду»")
    s.move(24.6, 25.8, scr.point("ch_test", "send", 0.5, 0.5)).click(26.1, "ch_test_sent")
    s.say(26.4, 30.0, "Отправляем и синхронизируем…")
    s.cam(26.4, 28.2, scr.focus("ch_test_sent", "panel", pad=90, zmax=1.5))
    s.move(28.6, 29.8, scr.point("ch_test_sent", "open", 0.5, 0.5)).click(30.1, "q_after", fade=0.6)
    s.cam(30.6, 32.6, scr.focus("q_after", ["dh", "act"], pad=110))
    s.say(30.8, 36.6, "…и игрок сразу поднимается в очереди с новым сообщением")
    S.append(s)

    # 12. Правила
    s = ScreenScene(scr, 11, "q_after", "Правила оценки")
    s.cam0 = FULL
    s.move(0.4, 1.8, scr.point("q_after", "nav_rules", 0.3, 0.5)).click(2.1, "rules", fade=0.6)
    s.cam(2.8, 4.8, scr.focus("rules", "panel", pad=80, zmax=1.4))
    s.say(3.0, 10.6, "Правила оценки в одном месте: новый тип ошибки — одна строка, промпт и приоритеты подхватят его сами")
    S.append(s)

    # 13. Качество
    c = CardScene(11)
    c.text("Как проверяется качество", (180, 250), 0.2, size=60)
    lines = ["Эталонная разметка: что инструмент обязан найти в каждом из 40 диалогов",
             "Главная метрика — не пропустить нарушение ответственной игры или комплаенса",
             "Цитаты модели автоматически сверяются с перепиской"]
    if quality:
        lines.append(f"Результат модели: критичных нарушений найдено {quality['crit']}, "
                     f"ложных тревог на образцовых диалогах — {quality['fa']}")
    y = 390
    for i, ln in enumerate(lines):
        lay = text_layer(ln, 400, 38, GRAPHITE, max_w=1500)
        c.add(lay, (180, y), 1.0 + i * 0.8)
        y += lay.height + 34
    S.append(c)

    # 14. Финал
    c = CardScene(13)
    c.text("Что дальше", (180, 220), 0.2, 6.4, size=60)
    nxt = ["Подключить каналы на живых рабочих аккаунтах", "Хранилище в Postgres, контакты игроков из CRM",
           "Кнопка «флаг верный / неверный» — чтобы модель училась на поправках тимлида"]
    y = 370
    for i, ln in enumerate(nxt):
        lay = text_layer(ln, 400, 40, GRAPHITE, max_w=1500)
        c.add(lay, (180, y), 0.9 + i * 0.6, 6.4)
        y += lay.height + 30
    c.add(mark, ((W - 120) / 2, 330), 7.0)
    c.text("VIP Player Intelligence", (0, 490), 7.4, weight=700, size=84, align="center")
    c.text("Спасибо за внимание", (0, 610), 8.0, weight=400, size=40, color=SLATE, align="center")
    S.append(c)

    return S


def add_draft_mark(img: Image.Image) -> Image.Image:
    chip = chip_img("Черновик: разбор в кадре размечен вручную, не моделью", dark=True)
    img = img.convert("RGBA")
    img.alpha_composite(chip, (W - chip.width - 40, 36))
    return img


def render(frames: Path, out: Path, quality: dict | None = None, draft: bool = False, only: list[int] | None = None):
    global FONT_DIR
    work = Path(tempfile.mkdtemp(prefix="vip_video_"))
    FONT_DIR = build_fonts(work / "fonts")
    meta = json.loads((frames / "shots.json").read_text(encoding="utf-8"))
    scenes = build_scenes(frames, meta, quality, draft)
    files, prev = [], None
    for i, sc in enumerate(scenes):
        if draft:
            base = sc.frame
            sc.frame = lambda t, base=base: add_draft_mark(base(t))
        if only and i not in only:
            continue
        f = work / f"scene_{i:02d}.mp4"
        prev = encode(sc, f, prev)
        files.append(f)
        print(f"сцена {i + 1}/{len(scenes)} готова", flush=True)
    total = sum(sc.duration for sc in scenes)
    (work / "list.txt").write_text("".join(f"file '{f}'\n" for f in files))
    video = work / "video.mp4"
    subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-f", "concat", "-safe", "0", "-i", str(work / "list.txt"),
                    "-c", "copy", str(video)], check=True)
    ambient(work / "music.wav", total)
    tmp = out.with_name(out.stem + ".part.mp4")
    subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-i", str(video), "-i", str(work / "music.wav"),
                    "-map", "0:v", "-map", "1:a", "-c:v", "copy", "-c:a", "aac", "-b:a", "160k", "-shortest",
                    "-movflags", "+faststart", str(tmp)], check=True)
    tmp.rename(out)
    shutil.rmtree(work, ignore_errors=True)
    return out


def preview(frames: Path, out_dir: Path, moments: list[tuple[int, float]], draft=False):
    """Отрисовать отдельные кадры (сцена, секунда) для проверки перед полным рендером."""
    global FONT_DIR
    FONT_DIR = build_fonts(Path(tempfile.gettempdir()) / "vip_video_fonts")
    meta = json.loads((frames / "shots.json").read_text(encoding="utf-8"))
    scenes = build_scenes(frames, meta, None, draft)
    out_dir.mkdir(parents=True, exist_ok=True)
    for i, t in moments:
        im = scenes[i].frame(t)
        if draft:
            im = add_draft_mark(im)
        im.convert("RGB").save(out_dir / f"s{i:02d}_{t:05.1f}.jpg", quality=90)


if __name__ == "__main__":
    import sys
    render(Path(sys.argv[1]), Path(sys.argv[2]), draft=os.getenv("DRAFT") == "1")
