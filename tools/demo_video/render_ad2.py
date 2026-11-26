"""
Рекламный ролик под готовый трек (Andronicus — Make You Whole, 125.5 BPM).
Монтаж по сетке тактов: живые фрагменты админки «парят» в 3D на тёмной сцене, заголовки проявляются из-под маски,
полноэкранные сцены интерфейса — с камерой и курсором. Все склейки и акценты — на сильные доли.

    python render_ad2.py <frames_ad> <frames_fast> <song.mp3> <out.mp4>
"""
import math
import shutil
import subprocess
import sys
import tempfile
import wave
from functools import lru_cache
from multiprocessing import Pool
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw, ImageFilter

import render as R
import render_ad as A
from render_ad import (AX, AY, DARK, FULLAPP, H, P0C, P1C, P2C, P3C, SUB, W, WHITE, Caption, PrioBar, Seg, WindowSeg,
                       c01, clamp_cam, e_c, e_o, fit, at_chat, scaled, put, layout, word_img)

FPS = A.FPS
BEAT = 0.4781573
BAR = 4 * BEAT
SONG_START = 0.0             # трек с самого начала
D0 = 0.6649                  # первая сильная доля трека; до неё — тишина
N_BARS = 32                  # такт 8 — дроп, такт 32 — трек уходит в брейкдаун
TAIL = 0.7


def Bt(x):  # такты → секунды ролика
    return D0 + x * BAR


DURATION = Bt(N_BARS) + TAIL


def e_i(t):
    return c01(t) ** 3


def e_od(t):
    return 0.8 * e_o(t) + 0.2 * c01(t)


EASE = {"c": e_c, "o": e_od, "i": e_i, "lin": c01, "s": A.e_s}


# ---------------------------------------------------------------- карточки-фрагменты интерфейса
SHADOW_M = 70


@lru_cache(maxsize=64)
def card_base(shot: str, keys: tuple, disp_w: int, pad_css: int = 14, radius: int = 22) -> Image.Image:
    src = A.SRC
    x0, y0, x1, y1 = src.boxes(shot, list(keys))
    p = pad_css * 3
    box = (max(0, int(x0 - AX - p)), max(0, int(y0 - AY - p)), min(A.WW, int(x1 - AX + p)), min(A.IH, int(y1 - AY + p)))
    crop = src.app(shot).crop(box)
    h = round(crop.height * disp_w / crop.width)
    crop = crop.resize((disp_w, h), Image.LANCZOS)
    m = SHADOW_M
    out = Image.new("RGBA", (disp_w + 2 * m, h + 2 * m), (0, 0, 0, 0))
    sh = Image.new("L", out.size, 0)
    ImageDraw.Draw(sh).rounded_rectangle((m, m + 28, m + disp_w, m + h + 28), radius, fill=165)
    sh = sh.filter(ImageFilter.GaussianBlur(30))
    sh2 = Image.new("L", out.size, 0)
    ImageDraw.Draw(sh2).rounded_rectangle((m, m + 6, m + disp_w, m + h + 6), radius, fill=90)
    sh2 = sh2.filter(ImageFilter.GaussianBlur(7))
    shadow = Image.new("RGBA", out.size, (0, 0, 0, 0))
    shadow.putalpha(Image.fromarray(np.maximum(np.asarray(sh), np.asarray(sh2))))
    out.alpha_composite(shadow)
    mask = Image.new("L", (disp_w, h), 0)
    ImageDraw.Draw(mask).rounded_rectangle((0, 0, disp_w - 1, h - 1), radius, fill=255)
    panel = crop.convert("RGBA")
    panel.putalpha(mask)
    out.alpha_composite(panel, (m, m))
    return out


@lru_cache(maxsize=192)
def card_mip(shot, keys, disp_w, level):
    im = card_base(shot, keys, disp_w)
    if level == 0:
        return im
    f = 2 ** level
    return im.resize((max(1, im.width // f), max(1, im.height // f)), Image.LANCZOS)


class Card:
    """Фрагмент интерфейса в 3D. keys: [(t, {X,Y,Z,rx,ry,op,blur}, ease)] — недостающие поля наследуются."""

    def __init__(self, shot, elems, disp_w, keys, vp=(W / 2, H / 2)):
        self.shot, self.elems, self.disp_w, self.vp = shot, tuple(elems), disp_w, vp
        full = dict(X=0.0, Y=0.0, Z=0.0, rx=0.0, ry=0.0, op=1.0, blur=0.0)
        self.keys = []
        for t, st, e in sorted(keys, key=lambda k: k[0]):
            full = {**full, **st}
            self.keys.append((t, dict(full), e))

    def state(self, t):
        k = self.keys
        if t <= k[0][0]:
            return k[0][1]
        for (t0, s0, _), (t1, s1, e) in zip(k, k[1:]):
            if t < t1:
                p = EASE[e]((t - t0) / (t1 - t0))
                return {n: s0[n] + (s1[n] - s0[n]) * p for n in s0}
        return k[-1][1]

    def active(self, t):
        return self.keys[0][0] <= t <= self.keys[-1][0] + 0.05

    def quad(self, st, f=1800.0):
        base = card_base(self.shot, self.elems, self.disp_w)
        w, h = base.size
        rx, ry = math.radians(st["rx"]), math.radians(st["ry"])
        pts = []
        for x, y in ((-w / 2, -h / 2), (w / 2, -h / 2), (w / 2, h / 2), (-w / 2, h / 2)):
            y1, z1 = y * math.cos(rx), y * math.sin(rx)
            x2, z2 = x * math.cos(ry) + z1 * math.sin(ry), -x * math.sin(ry) + z1 * math.cos(ry)
            z = st["Z"] + z2
            if f + z < 120:
                return None
            k = f / (f + z)
            pts.append((self.vp[0] + (st["X"] + x2) * k, self.vp[1] + (st["Y"] + y1) * k))
        return pts

    def center(self, t):
        st = self.state(t)
        k = 1800 / max(120, 1800 + st["Z"])
        return self.vp[0] + st["X"] * k, self.vp[1] + st["Y"] * k

    def draw(self, img, t):
        st = self.state(t)
        if st["op"] <= 0.01:
            return
        pts = self.quad(st)
        if not pts:
            return
        xs, ys = [p[0] for p in pts], [p[1] for p in pts]
        bx0, by0 = max(0, int(min(xs)) - 2), max(0, int(min(ys)) - 2)
        bx1, by1 = min(W, int(max(xs)) + 3), min(H, int(max(ys)) + 3)
        if bx1 - bx0 < 2 or by1 - by0 < 2:
            return
        base_w = card_base(self.shot, self.elems, self.disp_w).width
        ratio = (max(xs) - min(xs)) / base_w
        level = 0 if ratio > 0.62 else (1 if ratio > 0.31 else 2)
        im = card_mip(self.shot, self.elems, self.disp_w, level)
        iw, ih = im.size
        dst = [(x - bx0, y - by0) for x, y in pts]
        coef = A.persp_coeffs([(0, 0), (iw, 0), (iw, ih), (0, ih)], dst)
        out = im.transform((bx1 - bx0, by1 - by0), Image.PERSPECTIVE, tuple(coef), Image.BICUBIC)
        if st["blur"] > 0.4:
            out = out.filter(ImageFilter.GaussianBlur(st["blur"]))
        put(img, out, bx0, by0, min(1.0, st["op"]))


# ---------------------------------------------------------------- типографика
class Headline:
    """Строки выезжают снизу из-под невидимой маски и уходят вверх."""

    def __init__(self, t0, t1, text, x, y, size=72, weight=700, color=WHITE, max_w=700, align="left",
                 kicker=None, kcolor=P0C, anchor="top"):
        self.t0, self.t1 = t0, t1
        self.lines = []
        f = R.font(weight, size)
        lh = round(size * 1.16)
        words, bw, _ = layout(text, weight, size, max_w, align)
        rows: dict[float, list] = {}
        for wd, wx, wy in words:
            rows.setdefault(wy, []).append((wd, wx))
        imgs = []
        for wy in sorted(rows):
            ln = Image.new("RGBA", (int(bw) + 8, lh + 8), (0, 0, 0, 0))
            d = ImageDraw.Draw(ln)
            for wd, wx in rows[wy]:
                d.text((wx, 0), wd, font=f, fill=color + (255,))
            imgs.append(ln)
        k_img = None
        if kicker:
            kf = R.font(600, 30)
            k_img = Image.new("RGBA", (int(kf.getlength(kicker)) + 8, 44), (0, 0, 0, 0))
            ImageDraw.Draw(k_img).text((0, 0), kicker, font=kf, fill=kcolor + (255,))
        total_h = (52 if k_img else 0) + lh * len(imgs)
        y0 = y if anchor == "top" else y - total_h / 2
        x0 = x - (bw / 2 if align == "center" else 0)
        cy = y0
        if k_img:
            self.lines.append((k_img, x0, cy, 44))
            cy += 52
        for ln in imgs:
            self.lines.append((ln, x0, cy, lh + 8))
            cy += lh
        self.lh = lh

    def draw(self, img, t):
        if not (self.t0 <= t <= self.t1):
            return
        for i, (ln, x, y, bh) in enumerate(self.lines):
            pin = e_o((t - self.t0 - i * 0.07) / 0.55)
            pout = e_i((t - (self.t1 - 0.32 + i * 0.04)) / 0.3)
            dy = (1 - pin) * bh * 1.05 - pout * bh * 1.05
            a = min(1.0, pin * 1.6) * (1 - pout * 0.6)
            if abs(dy) >= bh - 1:
                continue
            if dy >= 0:
                vis = ln.crop((0, 0, ln.width, max(0, int(bh - dy))))
                yy = y + dy
            else:
                vis = ln.crop((0, int(-dy), ln.width, bh))
                yy = y
            if vis.height > 0:
                put(img, vis, x, yy, a)


# ---------------------------------------------------------------- сцена с карточками
@lru_cache(maxsize=1)
def glow_alpha():
    s = 700
    yy, xx = np.mgrid[0:s, 0:s].astype(np.float32)
    r = np.sqrt((xx - s / 2) ** 2 + (yy - s / 2) ** 2) / (s / 2)
    a = np.clip(1 - r, 0, 1) ** 2.2
    return Image.fromarray((a * 255).astype(np.uint8)).resize((1600, 1600), Image.BICUBIC)


@lru_cache(maxsize=32)
def glow_sprite(color, strength):
    sp = Image.new("RGBA", (1600, 1600), color + (0,))
    sp.putalpha(glow_alpha().point(lambda v: int(v * strength)))
    return sp


class CardScene:
    def __init__(self, t0, t1, enter=("cut", 0.0), glow=None):
        self.t0, self.t1, self.enter, self.exit = t0, t1, enter, ("cut", 0.0)
        self.cards: list[Card] = []
        self.texts: list = []
        self.glow = glow or [(t0, (90, 100, 120), 0.0)]   # [(t, color, strength)]
        self.time_map = None

    @property
    def a0(self):
        return self.t0 - self.enter[1] / 2

    @property
    def a1(self):
        return self.t1 + self.exit[1] / 2

    def glow_at(self, t):
        g = self.glow
        if t <= g[0][0]:
            return g[0][1], g[0][2]
        for (ta, ca, sa), (tb, cb, sb) in zip(g, g[1:]):
            if t < tb:
                p = e_c((t - ta) / (tb - ta))
                return tuple(int(ca[i] + (cb[i] - ca[i]) * p) for i in range(3)), sa + (sb - sa) * p
        return g[-1][1], g[-1][2]

    def backdrop(self, t):
        im = A.backdrop_frame().convert("RGBA")
        col, s = self.glow_at(t)
        if s > 0.01:
            q = round(s * 20) / 20
            gx = 1240 + 60 * math.sin(t * 0.35)
            gy = 520 + 40 * math.cos(t * 0.27)
            im.alpha_composite(glow_sprite(col, q), (int(gx - 800), int(gy - 800)))
        return im

    def ct(self, t):
        return self.time_map(t) if self.time_map else t

    def layers(self, t, base):
        im = base.copy()
        tt = self.ct(t)
        for c in sorted((c for c in self.cards if c.active(tt)), key=lambda c: -c.state(tt)["Z"]):
            c.draw(im, tt)
        return im

    def render(self, t):
        base = self.backdrop(t)
        h = 0.5 / FPS
        sp = 0.0
        for c in self.cards:
            if c.active(self.ct(t)):
                (xa, ya), (xb, yb) = c.center(self.ct(t - h)), c.center(self.ct(t + h))
                sp = max(sp, math.hypot(xb - xa, yb - ya))
        span = sp * A.SHUTTER
        k = 1 if span < 3 else min(6, math.ceil(span / 6) + 1)
        if k == 1:
            im = self.layers(t, base)
        else:
            acc = None
            for i in range(k):
                ts = t + (i / (k - 1) - 0.5) * A.SHUTTER / FPS
                a = np.asarray(self.layers(ts, base).convert("RGB"), dtype=np.float32)
                acc = a if acc is None else acc + a
            im = Image.fromarray((acc / k + 0.5).astype(np.uint8)).convert("RGBA")
        for tx in self.texts:
            tx.draw(im, t)
        return im


# ---------------------------------------------------------------- переходы
def transition(typ, d, a, b, p):
    if typ == "dissolve":
        return Image.blend(a.convert("RGB"), b.convert("RGB"), e_c(p))
    return A.transition(typ, d, a, b, p)


# ---------------------------------------------------------------- сценарий
def build():
    S = A.SRC
    segs = []
    cuts = {"whoosh": [], "wipe": [], "tick": []}

    # =============== 0–8 тактов: история → поток ошибок → пауза
    hook = CardScene(0.0, Bt(8), glow=[(0.0, (110, 120, 140), 0.0), (Bt(1), (110, 120, 140), 0.35),
                                       (Bt(3.5), (150, 80, 85), 0.45), (Bt(6.5), (229, 72, 77), 0.6),
                                       (Bt(7.1), (229, 72, 77), 0.25)])
    TX = 120
    # 1) игрок просит закрыть аккаунт
    hook.cards.append(Card("chat_p1010", ["flag0"], 1060, [
        (Bt(0.15), dict(X=400, Y=20, Z=900, rx=16, ry=-8, op=0.0, blur=6), "lin"),
        (Bt(1.3), dict(X=370, Y=-20, Z=0, rx=4, ry=-3, op=1.0, blur=0), "o"),
        (Bt(2.0), dict(X=352, Y=-45, Z=-130, rx=2, ry=-1), "lin"),
        (Bt(2.6), dict(X=300, Y=-230, Z=450, rx=6, ry=4, op=0.75, blur=3), "c"),
        (Bt(4.0), dict(X=290, Y=-245, Z=410, rx=5, ry=5, op=0.75, blur=3), "lin"),
        (Bt(5.3), dict(X=120, Y=-420, Z=-1400, rx=10, ry=8, op=0.0, blur=6), "i")]))
    # 2) менеджер предлагает кешбэк
    hook.cards.append(Card("chat_p1010", ["flag1"], 1100, [
        (Bt(1.85), dict(X=1150, Y=170, Z=300, rx=0, ry=-38, op=0.0, blur=4), "lin"),
        (Bt(2.35), dict(X=380, Y=140, Z=0, rx=2, ry=-4, op=1.0, blur=0), "o"),
        (Bt(4.0), dict(X=350, Y=118, Z=-190, rx=1, ry=0), "lin"),
        (Bt(5.2), dict(X=420, Y=330, Z=-1450, rx=-6, ry=10, op=0.0, blur=6), "i")]))
    hook.texts += [Headline(Bt(0.55), Bt(1.95), "Игрок просит закрыть аккаунт", TX, H / 2, size=76, anchor="mid",
                            max_w=640),
                   Headline(Bt(2.15), Bt(3.95), "А менеджер предлагает ему кешбэк", TX, H / 2, size=76,
                            anchor="mid", max_w=640, kicker="22:40, через полчаса", kcolor=SUB)]
    # 3) поток ошибок навстречу камере — по половинам такта
    stream = [("chat_p1003", "flag1", (150, -250)), ("chat_p1005", "flag0", (380, 230)),
              ("chat_p1040", "flag0", (90, 120)), ("chat_p1010", "flag2", (430, -170)),
              ("chat_p1020", "flag0", (210, -30)), ("chat_p1020", "flag1", (360, 260))]
    for i, (sh, key, (x, y)) in enumerate(stream):
        tb = Bt(4.0 + 0.5 * i)
        life = Bt(1.45)
        hook.cards.append(Card(sh, [key], 980, [
            (tb - 0.35, dict(X=x, Y=y, Z=3000, rx=4, ry=-6 if i % 2 else 6, op=0.0, blur=3), "lin"),
            (tb, dict(Z=1700, op=1.0, blur=0), "lin"),
            (tb + life * 0.72, dict(Z=0, op=1.0), "lin"),
            (tb + life, dict(Z=-620, op=0.0, blur=4), "lin")]))
    hook.texts.append(Headline(Bt(4.08), Bt(6.92), "Такие ошибки тонут в сотнях переписок", TX, H / 2, size=76,
                               anchor="mid", max_w=640))
    hook.texts.append(Headline(Bt(7.04), Bt(7.92), "Кто это заметит?", W / 2, H / 2, size=128, align="center",
                               anchor="mid", max_w=1600))

    def ramp(t):  # к паузе поток замедляется втрое
        t7 = Bt(7.0)
        if t < t7:
            return t
        return t7 + 0.25 * (t - t7) + 0.75 * 0.35 * (1 - math.exp(-(t - t7) / 0.35))
    hook.time_map = ramp
    segs.append(hook)

    # пауза: размыть и затемнить всё, что осталось в кадре
    for c in hook.cards:
        last_t = c.keys[-1][0]
        if last_t > Bt(7.0):
            st = c.state(Bt(7.0))
            c.keys = [k for k in c.keys if k[0] < Bt(7.0)] + [(Bt(7.0), st, "lin")]
            # время сцены после 7-го такта замедлено (ramp): 1 такт ролика ≈ 0.75 с времени сцены
            c.keys.append((Bt(7.0) + 0.4, {**st, "Z": st["Z"] - 120, "blur": 14, "op": st["op"] * 0.4}, "o"))
            c.keys.append((Bt(7.0) + 0.78, {**st, "Z": st["Z"] - 220, "blur": 20, "op": 0.0}, "lin"))

    # =============== 8–10: дроп — продукт
    segs.append(WindowSeg(Bt(8), Bt(10), "q_all",
                          [(Bt(8), 36.0, 0.72, 900.0, "lin"), (Bt(8) + 0.95, 15.0, 0.78, 330.0, "o"),
                           (Bt(9.45), 11.0, 0.80, 300.0, "lin"), (Bt(10) - 0.06, 0.0, 1.0, 0.0, "c")],
                          caps=[Headline(Bt(8.03), Bt(9.5), "VIP Player Intelligence", W / 2, 96, size=104,
                                         align="center", max_w=1700),
                                Headline(Bt(8.3), Bt(9.5), "LLM-разбор VIP-переписок", W / 2, 222, size=42,
                                         weight=500, color=SUB, align="center", max_w=1700)],
                          flash=(Bt(8), Bt(8) + 0.3)))

    # =============== 10–13: очередь → «Критично» → карточка игрока
    tabs = fit("q_all", ["tabs", "loadbar", "facts"], pad=110, vmin=2600)
    rows = fit("q_crit", ["queue"], pad=60, vmin=2700, dy=0.02)
    rows = clamp_cam((rows[0], S.box("q_crit", "queue")[1] + rows[2] * 9 / 32 - 60, rows[2]))
    card = fit("q_p1010", ["dh", "act"], pad=90, vmin=2700)
    p0 = S.point("q_all", "seg_P0", 0.5, 0.55)
    r10 = S.point("q_crit", "row_P1010", 0.45, 0.55)
    c11, c12 = Bt(11), Bt(12)
    segs.append(Seg(Bt(10), Bt(13), "q_all",
                    [(Bt(10), FULLAPP, "lin"), (Bt(10.55), tabs, "c"), (c11, scaled(tabs, 0.985), "lin"),
                     (c11 + 0.55, rows, "c"), (c12 - 0.1, scaled(rows, 0.975), "lin"), (c12 + 0.6, card, "c"),
                     (Bt(13.3), scaled(card, 0.9), "lin")],
                    states=[(c11, "q_crit"), (c12, "q_p1010")],
                    cursor=[(Bt(10.35), (p0[0] + 420, p0[1] + 260), "lin"), (c11 - 0.05, p0, "c"),
                            (c11 + 0.95, p0, "lin"), (c12 - 0.05, r10, "c"), (c12 + 0.25, r10, "lin")],
                    clicks=[c11, c12],
                    caps=[Caption(Bt(10.12), Bt(10.97), "Утром — очередь: что горит сегодня"),
                          Caption(c11 + 0.12, Bt(11.97), "9 игроков нужно решить сегодня", kicker="Критично",
                                  accent=P0C),
                          Caption(c12 + 0.25, Bt(12.97), "Что сделать, кто отвечает и к какому сроку")]))
    cuts["tick"] += [c11, c12]

    # =============== 13–14: доказательство — цитата
    f1 = at_chat("chat_p1010", "flag1", 2250)
    f2 = at_chat("chat_p1010", "flag2", 2250)
    segs.append(Seg(Bt(13), Bt(14), "chat_p1010",
                    [(Bt(13) - 0.2, f1, "lin"), (Bt(13.35), scaled(f1, 0.97), "lin"), (Bt(13.85), f2, "c"),
                     (Bt(14.3), scaled(f2, 0.95), "lin")],
                    enter=("zoom", 0.4),
                    caps=[Caption(Bt(13.08), Bt(13.97), "Каждая ошибка — с цитатой из переписки")]))

    # =============== 14–24: монтаж и возможности — карточки на сцене
    feat = CardScene(Bt(14), Bt(28), enter=("wipe", 0.6),
                     glow=[(Bt(14), (229, 72, 77), 0.5), (Bt(17.6), (229, 72, 77), 0.5),
                           (Bt(18.2), (110, 120, 140), 0.4), (Bt(25.8), (110, 120, 140), 0.35),
                           (Bt(26.4), (48, 164, 108), 0.32), (Bt(28), (48, 164, 108), 0.3)])
    mont = [("q_p1003", "Бонус на догон проигрыша"), ("q_p1005", "Отговаривает от вывода"),
            ("q_p1032", "Неверно про лицензию в Онтарио"), ("q_p1023", "Пропущен фрод: общая карта"),
            ("q_p1033", "Отменил вывод и дал бонус"), ("q_p1040", "Предлагает поднять лимит"),
            ("q_p1020", "Игнорирует просьбу отписаться")]
    for i, (sh, label) in enumerate(mont):
        tb = Bt(14 + 0.5 * i)
        te = Bt(14 + 0.5 * (i + 1)) if i < len(mont) - 1 else Bt(18)
        side = -1 if i % 2 else 1
        feat.cards.append(Card(sh, ["dh", "act"], 1120, [
            (tb - 0.1, dict(X=1020, Y=40, Z=420, rx=6, ry=-58 * side, op=0.0, blur=3), "lin"),
            (tb + 0.3, dict(X=385, Y=20, Z=0, rx=2, ry=-5 * side, op=1.0, blur=0), "o"),
            (te - 0.12, dict(X=372, Y=8, Z=-90 if i < len(mont) - 1 else -230, rx=1, ry=-1 * side), "lin"),
            (te + 0.28, dict(X=300, Y=-260, Z=1500, rx=12, ry=8 * side, op=0.0, blur=8), "i")]))
        feat.texts.append(Headline(tb + 0.04, te - 0.02, label, TX, H / 2 + 10, size=66, anchor="mid", max_w=620,
                                   kicker="Критично", kcolor=P0C))
    # команда
    t18, t19 = Bt(18), Bt(19)
    feat.cards.append(Card("team", ["roster"], 1540, [
        (t18 - 0.15, dict(X=0, Y=430, Z=500, rx=-24, op=0.0, blur=4), "lin"),
        (t18 + 0.45, dict(X=0, Y=90, Z=0, rx=-2, op=1.0, blur=0), "o"),
        (t19 - 0.1, dict(X=-30, Y=78, Z=-150, rx=-1), "lin"),
        (t19 + 0.32, dict(X=-200, Y=-160, Z=1300, rx=8, op=0.0, blur=8), "i")]))
    feat.texts.append(Headline(t18 + 0.08, t19 - 0.02, "Средний балл прячет критичные ошибки", TX, 88, size=64,
                               max_w=1600))
    feat.cards.append(Card("team_alina", ["item"], 940, [
        (t19 - 0.12, dict(X=-420, Y=520, Z=300, rx=-20, op=0.0), "lin"),
        (t19 + 0.42, dict(X=-430, Y=110, Z=0, rx=-2, ry=6, op=1.0), "o"),
        (Bt(20) - 0.1, dict(X=-440, Y=100, Z=-50), "lin"),
        (Bt(20) + 0.3, dict(X=-560, Y=-200, Z=1300, op=0.0, blur=8), "i")]))
    feat.cards.append(Card("team_alina", ["heat"], 700, [
        (t19 + 0.02, dict(X=470, Y=560, Z=300, rx=-20, op=0.0), "lin"),
        (t19 + 0.55, dict(X=450, Y=120, Z=60, rx=-2, ry=-8, op=1.0), "o"),
        (Bt(20) - 0.1, dict(X=440, Y=110, Z=0), "lin"),
        (Bt(20) + 0.3, dict(X=560, Y=-200, Z=1300, op=0.0, blur=8), "i")]))
    feat.texts.append(Headline(t19 + 0.06, Bt(20) - 0.02, "Темы для 1:1 — с примерами из переписок", TX, 88,
                               size=64, max_w=1600))
    # каналы
    t20, t215 = Bt(20), Bt(21.5)
    feat.cards.append(Card("ch_synced", ["sync_panel"], 1500, [
        (t20 - 0.12, dict(X=0, Y=250, Z=400, rx=-22, op=0.0), "lin"),
        (t20 + 0.42, dict(X=0, Y=-125, Z=0, rx=-2, op=1.0), "o"),
        (t215 - 0.12, dict(Y=-135, Z=-70), "lin"),
        (t215 + 0.3, dict(Y=-330, Z=1300, op=0.0, blur=8), "i")]))
    feat.cards.append(Card("ch_synced", ["roster"], 1500, [
        (t20 + 0.12, dict(X=0, Y=600, Z=400, rx=-22, op=0.0), "lin"),
        (t20 + 0.66, dict(X=0, Y=245, Z=40, rx=-3, op=1.0), "o"),
        (t215 - 0.12, dict(Y=238, Z=-20), "lin"),
        (t215 + 0.3, dict(Y=40, Z=1300, op=0.0, blur=8), "i")]))
    feat.texts.append(Headline(t20 + 0.06, t215 - 0.02, "Telegram, WhatsApp и почта собираются сами", TX, 88,
                               size=64, max_w=1600))
    # новое сообщение
    t23 = Bt(23)
    feat.cards.append(Card("q_after", ["dh", "act"], 1120, [
        (t215 - 0.1, dict(X=1020, Y=30, Z=420, ry=-55, op=0.0, blur=3), "lin"),
        (t215 + 0.32, dict(X=385, Y=20, Z=0, ry=-5, op=1.0, blur=0), "o"),
        (t23 - 0.12, dict(X=370, Z=-160, ry=-1), "lin"),
        (t23 + 0.28, dict(X=300, Y=-260, Z=1500, op=0.0, blur=8), "i")]))
    feat.texts.append(Headline(t215 + 0.05, t23 - 0.02, "Новое сообщение — и игрок уже в очереди", TX, H / 2 + 10,
                               size=66, anchor="mid", max_w=620, kicker="Через секунды", kcolor=P0C))
    # живая проверка
    t24 = Bt(24)
    feat.cards.append(Card("check_result", ["act"], 1040, [
        (t23 - 0.1, dict(X=980, Y=-150, Z=420, ry=-55, op=0.0, blur=3), "lin"),
        (t23 + 0.32, dict(X=385, Y=-150, Z=0, ry=-5, op=1.0, blur=0), "o"),
        (t24 - 0.15, dict(X=345, Z=-60, ry=-3), "lin"),
        (t24 + 0.3, dict(X=320, Y=-380, Z=1400, op=0.0, blur=8), "i")]))
    feat.cards.append(Card("check_result", ["iss"], 1040, [
        (t23 + 0.08, dict(X=980, Y=230, Z=420, ry=-55, op=0.0, blur=3), "lin"),
        (t23 + 0.5, dict(X=385, Y=200, Z=30, ry=-5, op=1.0, blur=0), "o"),
        (t24 - 0.15, dict(X=345, Z=-30, ry=-3), "lin"),
        (t24 + 0.3, dict(X=320, Y=0, Z=1400, op=0.0, blur=8), "i")]))
    feat.texts.append(Headline(t23 + 0.05, t24 - 0.02, "Живой разбор моделью — за секунды", TX, H / 2 + 10,
                               size=66, anchor="mid", max_w=620))
    # своя очередь у каждого менеджера
    t26, t28 = Bt(26), Bt(28)
    S.shots["q_maxim"][1]["head"] = [315, 35, 1250, 190]
    feat.cards.append(Card("q_maxim", ["head"], 1640, [
        (t24 - 0.12, dict(X=0, Y=420, Z=420, rx=-24, op=0.0, blur=4), "lin"),
        (t24 + 0.45, dict(X=0, Y=90, Z=0, rx=-2, op=1.0, blur=0), "o"),
        (t26 - 0.12, dict(X=-20, Y=80, Z=-170, rx=-1), "lin"),
        (t26 + 0.3, dict(X=-120, Y=-200, Z=1400, rx=8, op=0.0, blur=8), "i")]))
    feat.texts.append(Headline(t24 + 0.08, t26 - 0.02, "У каждого менеджера — свой список на день", TX, 88,
                               size=64, max_w=1650))
    # хорошая работа — без ложной тревоги
    feat.cards.append(Card("q_p1009", ["dh", "act"], 1120, [
        (t26 - 0.1, dict(X=1020, Y=30, Z=420, ry=-55, op=0.0, blur=3), "lin"),
        (t26 + 0.32, dict(X=385, Y=20, Z=0, ry=-5, op=1.0, blur=0), "o"),
        (t28 - 0.12, dict(X=370, Z=-200, ry=-1), "lin"),
        (t28 + 0.28, dict(X=300, Y=-260, Z=1500, op=0.0, blur=8), "i")]))
    feat.texts.append(Headline(t26 + 0.05, t28 - 0.02, "Хорошую работу тоже видно — без ложных тревог", TX,
                               H / 2 + 10, size=66, anchor="mid", max_w=620, kicker="На этой неделе", kcolor=P2C))
    segs.append(feat)

    # =============== 24–28: финал на спаде трека
    segs.append(WindowSeg(Bt(28), DURATION, "q_end",
                          [(Bt(28) - 0.3, 34.0, 0.7, 980.0, "lin"), (Bt(28) + 1.4, 14.0, 0.74, 300.0, "o"),
                           (Bt(32), 10.0, 0.775, 282.0, "lin")],
                          enter=("dissolve", 0.6),
                          caps=[Headline(Bt(28.45), Bt(33), "VIP Player Intelligence", W / 2, 110, size=104,
                                         align="center", max_w=1700),
                                PrioBar(Bt(28.75), Bt(33), 262),
                                Headline(Bt(29.0), Bt(33), "Ни одна дорогая ошибка не утонет в переписке", W / 2,
                                         292, size=40, weight=500, color=SUB, align="center", max_w=1700)]))

    for a, b in zip(segs, segs[1:]):
        a.exit = b.enter
    for s in segs:
        if s.enter[0] in ("zoom", "whip"):
            cuts["whoosh"].append(s.t0)
        elif s.enter[0] == "wipe":
            cuts["wipe"].append(s.t0)
    fades = [(0.0, Bt(0) + 0.45, "in"), (Bt(7.75), Bt(8), "out"), (Bt(31.55), Bt(32), "out"),
             (Bt(32), DURATION + 1, "hold")]
    return segs, fades, cuts


class Timeline:
    def __init__(self):
        self.segs, self.fades, self.cuts = build()
        self.duration = DURATION

    def frame(self, t):
        act = [s for s in self.segs if s.a0 <= t < s.a1]
        if not act:
            act = [self.segs[-1]]
        if len(act) >= 2:
            a, b = act[0], act[1]
            typ, d = b.enter
            p = (t - (b.t0 - d / 2)) / d
            im = transition(typ, d, a.render(t), b.render(t), p)
        else:
            im = act[0].render(t)
        im = im.convert("RGB")
        for t0, t1, kind in self.fades:
            if t0 <= t <= t1:
                q = (t - t0) / (t1 - t0)
                k = 1.0 if kind == "hold" else (1 - e_c(q) if kind == "in" else e_c(q))
                im = Image.blend(im, Image.new("RGB", (W, H), DARK), k)
        return im


# ---------------------------------------------------------------- звук: трек + тихие звуки склеек
def make_audio(song: Path, out: Path, cuts: dict):
    import ad_music as M
    raw = out.with_suffix(".raw.wav")
    subprocess.run(["ffmpeg", "-y", "-v", "error", "-ss", f"{SONG_START:.3f}", "-t", f"{DURATION:.3f}", "-i",
                    str(song), "-ac", "2", "-ar", "44100", str(raw)], check=True)
    with wave.open(str(raw)) as w:
        x = np.frombuffer(w.readframes(w.getnframes()), np.int16).reshape(-1, 2).astype(np.float32) / 32767
    n = len(x)
    t = np.arange(n) / 44100
    fx = np.zeros_like(x)

    def add(sig, at_s, g):
        a = int(at_s * 44100)
        if a < 0 or a >= n:
            return
        b = min(n, a + len(sig))
        fx[a:b, 0] += sig[: b - a] * g
        fx[a:b, 1] += sig[: b - a] * g
    for at_s in cuts.get("whoosh", []):
        add(M.whoosh(0.55), at_s - 0.33, 0.10)
    for at_s in cuts.get("wipe", []):
        add(M.whoosh(0.8), at_s - 0.48, 0.14)
    for at_s in cuts.get("tick", []):
        add(M.tick(), at_s, 0.12)
    y = x + fx
    env = np.clip((DURATION - t) / (DURATION - Bt(N_BARS) + 0.08), 0, 1) ** 1.5
    y *= env[:, None]
    peak = np.abs(y).max()
    if peak > 0.98:
        y = np.tanh(y / peak * 1.2) * 0.97 / math.tanh(1.2)
    with wave.open(str(out), "wb") as w:
        w.setnchannels(2)
        w.setsampwidth(2)
        w.setframerate(44100)
        w.writeframes((np.clip(y, -1, 1) * 32767).astype(np.int16).tobytes())
    raw.unlink()


# ---------------------------------------------------------------- вывод
TL: Timeline | None = None


def _init(dirs):
    global TL
    R.FONT_DIR = R.build_fonts(Path(tempfile.gettempdir()) / "vip_video_fonts")
    A.SRC = A.Sources(dirs)
    TL = Timeline()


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


def render(dirs, song: Path, out: Path, workers=2, chunks=10):
    _init(dirs)
    work = Path(tempfile.mkdtemp(prefix="ad2_"))
    n = int(round(DURATION * FPS))
    bounds = [round(n * i / chunks) for i in range(chunks + 1)]
    jobs = [(bounds[i], bounds[i + 1], work / f"c{i:02d}.mp4") for i in range(chunks)]
    with Pool(workers, initializer=_init, initargs=(dirs,)) as pool:
        for p in pool.imap(_chunk, jobs):
            print("готово:", p, flush=True)
    (work / "list.txt").write_text("".join(f"file '{j[2]}'\n" for j in jobs))
    subprocess.run(["ffmpeg", "-y", "-v", "error", "-f", "concat", "-safe", "0", "-i", str(work / "list.txt"),
                    "-c", "copy", str(work / "video.mp4")], check=True)
    make_audio(song, work / "audio.wav", TL.cuts)
    tmp = out.with_name(out.stem + ".part.mp4")
    subprocess.run(["ffmpeg", "-y", "-v", "error", "-i", str(work / "video.mp4"), "-i", str(work / "audio.wav"),
                    "-map", "0:v", "-map", "1:a", "-c:v", "copy", "-c:a", "aac", "-b:a", "256k", "-shortest",
                    "-movflags", "+faststart", str(tmp)], check=True)
    tmp.rename(out)
    shutil.rmtree(work, ignore_errors=True)
    return out


def preview(dirs, out_dir: Path, times):
    _init(dirs)
    out_dir.mkdir(parents=True, exist_ok=True)
    for t in times:
        TL.frame(t).save(out_dir / f"t{t:06.2f}.jpg", quality=88)
    return sorted(out_dir.glob("*.jpg"))


if __name__ == "__main__":
    render([Path(sys.argv[1]), Path(sys.argv[2])], Path(sys.argv[3]), Path(sys.argv[4]))
