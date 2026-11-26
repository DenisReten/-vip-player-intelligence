"""
Динамичный ролик только по интерфейсу: быстрые наезды камеры, клики, короткие подписи,
склейки и музыка в ритме 120 BPM. Кадры — capture_fast.py.
"""
import json
import math
import shutil
import subprocess
import tempfile
import wave
from functools import lru_cache
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw

import render as R
from render import H, INK, W, WHITE, Screen, ScreenScene, ease_out, encode, paste_alpha, rounded, text_layer

RED_K, GREEN_K, AMBER_K, ORANGE_K = (255, 120, 124), (110, 214, 160), (250, 196, 90), (255, 160, 100)


def quint(t):
    t = min(max(t, 0.0), 1.0)
    return 16 * t ** 5 if t < 0.5 else 1 - (-2 * t + 2) ** 5 / 2


@lru_cache(maxsize=128)
def caption(text: str, kicker: str | None, accent: tuple | None, big=False) -> Image.Image:
    size = 56 if big else 40
    t = text_layer(text, 600, size, WHITE, max_w=1300, spacing=1.25)
    k = text_layer(kicker, 600, 24, accent or (200, 204, 210)) if kicker else None
    pad_l, pad_r, pad_y = 44, 40, 24
    h = pad_y * 2 + t.height - 8 + (k.height + 2 if k else 0)
    w = max(t.width, k.width if k else 0) + pad_l + pad_r
    im = rounded((w, h), 16, INK + (240,))
    d = ImageDraw.Draw(im)
    d.rounded_rectangle((0, 0, 7, h - 1), 3, fill=(accent or WHITE) + (255,))
    y = pad_y - 2
    if k:
        im.alpha_composite(k, (pad_l, y))
        y += k.height + 2
    im.alpha_composite(t, (pad_l, y))
    return im


class FastScene(ScreenScene):
    """Как ScreenScene, но быстрее: резкие наезды, «толчок» камеры на клик, лёгкий дрейф и новые подписи."""

    def __init__(self, scr, duration, state):
        super().__init__(scr, duration, state)
        self.caps = []
        self.fade_out = 0.0

    def say(self, t0, t1, text, kicker=None, accent=None, big=False):
        self.caps.append((t0, t1, text, kicker, accent, big))
        return self

    def state(self, t, name, fade=0.22):
        return super().state(t, name, fade)

    def click(self, t, then_state=None, fade=0.22):
        return super().click(t, then_state, fade)

    def _cam_at(self, t):
        cur, last_end = self.cam0, 0.0
        for t0, t1, tgt in sorted(self.cams, key=lambda e: e[0]):
            if t < t0:
                break
            if t < t1:
                p = quint((t - t0) / (t1 - t0))
                z = math.exp(math.log(cur[2]) + (math.log(tgt[2]) - math.log(cur[2])) * p)
                cam = (cur[0] + (tgt[0] - cur[0]) * p, cur[1] + (tgt[1] - cur[1]) * p, z)
                return self._punch(t, self.scr.clamp(cam))
            cur, last_end = tgt, t1
        drift = 1 + min((t - last_end) * 0.006, 0.025)  # медленный наезд, кадр никогда не стоит
        cam = (cur[0], cur[1], cur[2] * drift)
        return self._punch(t, self.scr.clamp(cam))

    def _punch(self, t, cam):
        for t_s, _, _ in self.states[1:]:
            dt = t - t_s
            if 0 <= dt < 0.45:
                k = 1 + 0.03 * math.sin(math.pi * dt / 0.45)
                return self.scr.clamp((cam[0], cam[1], cam[2] * k))
        return cam

    def frame(self, t):
        saved, self.captions = self.captions, []
        out = super().frame(t)
        self.captions = saved
        for t0, t1, text, kicker, accent, big in self.caps:
            if t0 <= t < t1:
                a_in, a_out = ease_out((t - t0) / 0.22), ease_out((t1 - t) / 0.18)
                a = min(a_in, a_out)
                im = caption(text, kicker, accent, big)
                x = (W - im.width) / 2 if big else 72 - 36 * (1 - a_in)
                y = (H - im.height) / 2 if big else H - 72 - im.height
                paste_alpha(out, im, (x, y), a)
        if self.fade_out and t > self.duration - self.fade_out:
            p = (t - (self.duration - self.fade_out)) / self.fade_out
            out = Image.blend(out.convert("RGB"), Image.new("RGB", (W, H), WHITE), ease_out(p)).convert("RGBA")
        return out


# ---------------------------------------------------------------- музыка 120 BPM
def beat_track(path: Path, seconds: float, bpm=120, sr=44100):
    rng = np.random.default_rng(7)
    n = int(seconds * sr)
    beat = 60 / bpm
    out = np.zeros((n, 2))
    side = np.ones(n)  # «дыхание» под бочку

    def add(sig, at, gain, pan=0.5):
        a = int(at * sr)
        if a >= n:
            return
        b = min(n, a + len(sig))
        out[a:b, 0] += sig[: b - a] * gain * (1 - pan) * 2
        out[a:b, 1] += sig[: b - a] * gain * pan * 2

    tk = np.arange(int(0.42 * sr)) / sr
    kick = np.sin(2 * np.pi * np.cumsum(44 + 95 * np.exp(-tk * 32)) / sr) * np.exp(-tk * 8.5)
    kick += 0.25 * rng.standard_normal(len(tk)) * np.exp(-tk * 160)
    tc = np.arange(int(0.25 * sr)) / sr
    noise = rng.standard_normal(len(tc))
    clap = (noise - np.convolve(noise, np.ones(9) / 9, mode="same")) * np.exp(-tc * 22)
    th = np.arange(int(0.06 * sr)) / sr
    hn = rng.standard_normal(len(th))
    hat = (hn - np.convolve(hn, np.ones(3) / 3, mode="same")) * np.exp(-th * 70)

    roots = [110.0, 87.31, 130.81, 98.0]                       # Am  F  C  G
    chords = [[220, 261.63, 329.63], [174.61, 220, 261.63], [261.63, 329.63, 392], [196, 246.94, 293.66]]
    bars = int(seconds / (4 * beat)) + 1
    intro = 4 * beat * 2  # первые два такта — без бочки, ролик «разгоняется»
    for bar in range(bars):
        t_bar = bar * 4 * beat
        ci = (bar // 2) % 4
        for i in range(4):
            tb = t_bar + i * beat
            if tb >= intro:
                add(kick, tb, 0.95)
                a = int(tb * sr)
                env_len = int(0.28 * sr)
                if a < n:
                    seg = side[a:a + env_len]
                    seg *= 1 - 0.55 * np.exp(-np.arange(len(seg)) / sr * 14)
                if i in (1, 3):
                    add(clap, tb, 0.32, 0.55)
            for j in (0.5,):
                add(hat, tb + j * beat, 0.16, 0.65)
            if tb >= intro / 2:
                add(hat, tb, 0.08, 0.35)
        # бас восьмыми
        if t_bar >= intro / 2:
            f = roots[ci]
            tb_ = np.arange(int(beat / 2 * sr)) / sr
            note = np.tanh(2.2 * np.sin(2 * np.pi * f / 2 * tb_)) * np.exp(-tb_ * 5)
            for e in range(8):
                add(note, t_bar + e * beat / 2, 0.30, 0.5)
        # пэд
        tp = np.arange(int(4 * beat * sr)) / sr
        env = np.clip(tp / 0.4, 0, 1) * np.clip((4 * beat - tp) / 0.6, 0, 1)
        pad = sum(np.sin(2 * np.pi * fr * tp + k) + 0.3 * np.sin(4 * np.pi * fr * tp) for k, fr in enumerate(chords[ci]))
        add(pad * env / 3, t_bar, 0.13, 0.5)
    out *= side[:, None]
    for delay, g in ((0.375, 0.18),):
        d = int(delay * sr)
        out[d:, 0] += g * out[:-d, 1]
        out[d:, 1] += g * out[:-d, 0]
    t = np.arange(n) / sr
    out *= (np.clip(t / 1.0, 0, 1) * np.clip((seconds - t) / 2.5, 0, 1))[:, None]
    out = np.tanh(out / (np.abs(out).max() + 1e-9) * 1.4) * 0.42
    with wave.open(str(path), "wb") as wf:
        wf.setnchannels(2)
        wf.setsampwidth(2)
        wf.setframerate(sr)
        wf.writeframes((out * 32767).astype(np.int16).tobytes())


# ---------------------------------------------------------------- сценарий
def build(frames: Path, meta: dict) -> list:
    scr = Screen(frames, meta)
    info = meta.get("info", {})
    sh = meta["shots"]
    pt = scr.point
    F = scr.focus
    FULL = R.FULL

    def wide(shot):  # общий план очереди и карточки
        return F(shot, ["dh", "act"], pad=520, zmax=1.15) if "dh" in sh[shot] else FULL

    S = []

    # 1. Открытие: от вкладок — к общему плану
    s = FastScene(scr, 10, "q_all")
    s.cam0 = F("q_all", ["tabs"], pad=60, zmax=1.9)
    s.cam(0.6, 2.0, FULL)
    s.cur0 = (Screen.SW * 0.55, Screen.SH * 0.75)
    s.say(0.5, 4.4, "Все переписки VIP-отдела — в одной очереди", "VIP Player Intelligence", WHITE)
    s.say(4.6, 9.8, f"{info.get('p0', '9')} игроков нужно решить сегодня", "Критично", RED_K)
    s.move(5.0, 6.2, pt("q_all", "seg_P0", 0.4, 0.5))
    S.append(s)

    # 2. Вкладки
    s = FastScene(scr, 8, "q_all")
    s.move(0.2, 0.9, pt("q_all", "seg_P1", 0.4, 0.5)).click(1.0, "q_p1")
    s.cam(1.1, 1.9, F("q_p1", "queue", pad=40, zmax=1.5))
    s.say(1.2, 4.0, "Вкладки по срочности: критично, сегодня, на неделе")
    s.move(4.0, 4.7, pt("q_p1", "seg_P0", 0.4, 0.5)).click(4.8, "q_crit")
    s.cam(3.9, 4.6, FULL)
    s.cam(5.0, 5.8, F("q_crit", "queue", pad=40, zmax=1.5))
    s.say(5.1, 7.9, "Справа в строке — сколько часов игрок ждёт ответа")
    S.append(s)

    # 3. Самоисключение
    s = FastScene(scr, 22, "q_crit")
    s.cam0 = F("q_crit", "queue", pad=40, zmax=1.5)
    s.move(0.2, 0.9, pt("q_crit", "row_P1010", 0.35, 0.45)).click(1.0, "q_p1010")
    s.cam(1.1, 1.9, F("q_p1010", ["dh", "act"], pad=100))
    s.say(1.3, 5.3, "Игрок проиграл зарплату и просит закрыть аккаунт", "P0", RED_K)
    s.say(5.5, 9.3, "А менеджер отговаривает и предлагает кешбэк 20%", "Ошибка менеджера", RED_K)
    if sh["q_p1010"].get("draft"):
        s.cam(9.3, 10.1, F("q_p1010", "draft", pad=100))
        s.move(9.4, 10.2, pt("q_p1010", "draft", 0.93, 0.2))
        s.say(9.6, 13.0, "Готовый ответ игроку: блокировка, без промо", "Ответ игроку", WHITE)
    else:
        s.cam(9.3, 10.1, F("q_p1010", "act", pad=90, zmax=1.9))
        s.move(9.4, 10.2, pt("q_p1010", "act", 0.6, 0.5))
        s.say(9.6, 13.0, "Что делать сегодня: блокировка по RG и разбор с менеджером", "Действие", WHITE)
    s.cam(12.8, 13.5, wide("q_p1010"))
    s.move(13.0, 13.7, pt("q_p1010", "tab_chat", 0.5, 0.55)).click(13.8, "q_p1010_chat")
    s.cam(14.0, 14.8, F("q_p1010_chat", "chat", pad=70, zmax=1.55))
    s.say(14.1, 21.6, "Каждая ошибка подсвечена прямо в переписке — с цитатой")
    S.append(s)

    # 4. Быстрая серия критичных случаев
    def catch(scene, t, src, pid, text, kicker, accent=RED_K, hold=5.4):
        scene.cam(t, t + 0.6, wide(src) if "dh" in sh[src] else FULL)
        scene.move(t, t + 0.7, pt(src, f"row_{pid}", 0.35, 0.45)).click(t + 0.8, f"q_{pid.lower()}")
        scene.cam(t + 0.9, t + 1.6, F(f"q_{pid.lower()}", ["dh", "act"], pad=100))
        scene.say(t + 1.0, t + hold, text, kicker, accent)

    s = FastScene(scr, 13.0, "q_p1010_chat")
    s.cam0 = F("q_p1010_chat", "chat", pad=70, zmax=1.55)
    catch(s, 0.2, "q_p1010_chat", "P1003", "«Отыграешь всё сегодня же» — игроку, который «в минусе по уши»",
          "Бонус на догон", hold=6.2)
    s.move(6.2, 6.9, pt("q_p1003", "tab_facts", 0.5, 0.55)).click(7.0, "q_p1003_facts")
    s.cam(7.1, 7.9, F("q_p1003_facts", "facts_tab", pad=80, zmax=1.6))
    s.say(7.2, 12.8, "По цифрам тот же догон: депозитов втрое больше, средний чек меньше", "Python считает сам", AMBER_K)
    S.append(s)

    s = FastScene(scr, 26.5, "q_p1003_facts")
    s.cam0 = F("q_p1003_facts", "facts_tab", pad=80, zmax=1.6)
    catch(s, 0.2, "q_p1003_facts", "P1005", "Выиграл $12 400 — отговаривают от вывода ради турнира", "Вывод")
    catch(s, 5.6, "q_p1005", "P1032", "Переезд в Онтарио: «ничего не меняется». Меняется — там отдельная лицензия",
          "Комплаенс", hold=5.6)
    catch(s, 11.2, "q_p1032", "P1023", "Бонус на аккаунт жены с общей карты", "Фрод")
    catch(s, 16.6, "q_p1023", "P1033", "Отменил вывод и дал бонус в 22:50. В 01:40 — «всё слил»", "Догон ночью", hold=5.6)
    s.state(22.4, "q_p1033s", 0.25)
    s.cam(22.2, 22.8, wide("q_p1033s"))
    s.move(22.6, 23.3, pt("q_p1033s", "row_P1040", 0.35, 0.45)).click(23.4, "q_p1040")
    s.cam(23.5, 24.2, F("q_p1040", ["dh", "act"], pad=100))
    s.say(23.6, 26.4, "Предлагает поднять лимит, который игрок поставил сам", "Лимит", RED_K)
    S.append(s)

    s = FastScene(scr, 7.5, "q_p1040")
    s.cam0 = F("q_p1040", ["dh", "act"], pad=100)
    catch(s, 0.1, "q_p1040", "P1020", "Игрок просит отписать от рассылок — а ему шлют дальше", "Отписка", hold=7.3)
    S.append(s)

    # 5. Хорошая работа и фильтр по менеджеру
    s = FastScene(scr, 14, "q_p1020")
    s.cam0 = F("q_p1020", ["dh", "act"], pad=100)
    s.cam(0.1, 0.7, FULL)
    s.move(0.2, 0.9, pt("q_p1020", "seg_all", 0.4, 0.5)).click(1.0, "q_p1009", fade=0.3)
    s.cam(1.2, 2.0, F("q_p1009", ["dh", "act"], pad=100))
    s.say(1.3, 6.2, "Хорошую работу тоже видно: менеджер сам поставил игроку лимит", "Всё правильно", GREEN_K)
    s.cam(6.2, 6.9, FULL)
    s.move(6.3, 7.0, pt("q_p1009", "mgr", 0.5, 0.75)).click(7.1, "q_maxim")
    s.cam(7.3, 8.1, F("q_maxim", "queue", pad=40, zmax=1.45))
    s.say(7.4, 13.8, "Фильтр по менеджеру — его очередь на день")
    S.append(s)

    # 6. Команда
    s = FastScene(scr, 24, "q_maxim")
    s.cam0 = F("q_maxim", "queue", pad=40, zmax=1.45)
    s.cam(0.1, 0.7, FULL)
    s.move(0.2, 1.0, pt("q_maxim", "nav_Команда", 0.3, 0.5)).click(1.1, "team", fade=0.3)
    s.cam(1.3, 2.1, F("team", ["note", "roster"], pad=70, zmax=1.45))
    s.say(1.4, 5.2, "Команда: средняя оценка прячет риск")
    s.move(5.0, 5.8, pt("team", "crit_col", 0.5, 0.5))
    s.say(5.4, 9.0, "Поэтому критичные ошибки считаются отдельно", "Критично", RED_K)
    s.state(9.4, "team_coach", 0.25)
    s.cam(9.3, 10.1, F("team_coach", "coach", pad=60, zmax=1.4))
    s.move(10.2, 10.9, pt("team_coach", "opt_alina", 0.5, 0.5)).click(11.0, "team_alina")
    s.say(11.2, 16.2, "Разговор 1:1: что обсудить и за что похвалить — с цитатами")
    s.cam(16.2, 17.0, F("team_alina", "heat", pad=60, zmax=1.45))
    s.say(16.4, 23.8, "Теплокарта: где команда ошибается чаще всего")
    S.append(s)

    # 7. Каналы и живое сообщение
    llm = info.get("live_llm")
    s = FastScene(scr, 28, "team_alina")
    s.cam0 = F("team_alina", "heat", pad=60, zmax=1.45)
    s.cam(0.1, 0.7, FULL)
    s.move(0.2, 1.0, pt("team_alina", "nav_Каналы менеджеров", 0.3, 0.5)).click(1.1, "ch", fade=0.3)
    s.cam(1.3, 2.1, F("ch", ["sync_panel", "roster"], pad=60, zmax=1.35))
    s.say(1.4, 5.6, "Telegram, WhatsApp и почта подключаются каждому менеджеру", "Каналы", WHITE)
    s.move(5.4, 6.1, pt("ch", "sync", 0.5, 0.5)).click(6.2, "ch_synced")
    s.say(6.4, 10.6, "Синхронизация сама забирает новые сообщения")
    s.state(11.0, "ch_test", 0.25)
    s.cam(10.9, 11.7, F("ch_test", "panel", pad=70, zmax=1.5))
    s.move(11.0, 11.8, pt("ch_test", "text", 0.8, 0.5))
    s.say(11.2, 15.4, "Игрок пишет: «заблокируйте мне аккаунт, я проиграл деньги на аренду»", "Новое сообщение", AMBER_K)
    s.move(15.3, 16.0, pt("ch_test", "send", 0.5, 0.5)).click(16.1, "ch_test_sent")
    s.cam(16.3, 17.0, F("ch_test_sent", "panel", pad=70, zmax=1.5))
    s.say(16.3, 18.3, "Синхронизация…")
    s.move(18.3, 19.0, pt("ch_test_sent", "open", 0.5, 0.5)).click(19.1, "q_after", fade=0.3)
    s.cam(19.3, 20.1, F("q_after", ["dh", "act"], pad=100))
    if llm:
        s.say(19.5, 27.7, "Через секунды игрок в очереди — уже с разбором модели и действием",
              info.get("after_prio") or "P0", RED_K)
    else:
        s.say(19.5, 27.7, "Игрок сразу поднимается в очереди с новым сообщением", "Новое сообщение", AMBER_K)
    S.append(s)

    # 8. Живая проверка переписки (если LLM подключён)
    last = "q_after"
    if llm and "check_result" in sh:
        s = FastScene(scr, 15, "q_after")
        s.cam0 = F("q_after", ["dh", "act"], pad=100)
        s.cam(0.1, 0.7, FULL)
        s.move(0.2, 1.0, pt("q_after", "nav_Проверить переписку", 0.3, 0.5)).click(1.1, "check", fade=0.3)
        s.say(1.4, 4.8, "Любую переписку можно проверить вживую")
        s.move(4.4, 5.1, pt("check", "btn", 0.5, 0.5)).click(5.2, "check_result", fade=0.3)
        s.cam(5.4, 6.2, F("check_result", "result", pad=60, zmax=1.5))
        s.say(5.6, 14.8, "Модель находит ошибку, цитирует её и готовит ответ игроку", "LLM", WHITE)
        S.append(s)
        last = "check_result"

    # 9. Правила и финал
    s = FastScene(scr, 15, last)
    s.cam0 = F(last, "result", pad=60, zmax=1.5) if last == "check_result" else F(last, ["dh", "act"], pad=100)
    s.cam(0.1, 0.7, FULL)
    s.move(0.2, 1.0, pt(last, "nav_Правила оценки", 0.3, 0.5)).click(1.1, "rules", fade=0.3)
    s.cam(1.3, 2.1, F("rules", "panel", pad=60, zmax=1.35))
    s.say(1.4, 5.0, "Правила оценки — в одном месте. Новый тип ошибки — одна строка")
    s.move(5.0, 5.8, pt("rules", "nav_Очередь", 0.3, 0.5)).click(5.9, "q_end", fade=0.3)
    s.cam(6.0, 6.8, F("q_end", "status", pad=60, zmax=1.9))
    s.say(6.2, 9.4, "Разбор переписок делает модель, приоритет — код", "Кто разобрал", WHITE)
    s.cam(9.4, 10.6, FULL)
    s.say(10.4, 14.6, "VIP Player Intelligence", None, None, big=True)
    s.fade_out = 0.9
    S.append(s)
    return S


def render_fast(frames: Path, out: Path, draft: bool = False) -> Path:
    work = Path(tempfile.mkdtemp(prefix="vip_fast_"))
    R.FONT_DIR = R.build_fonts(work / "fonts")
    meta = json.loads((frames / "shots.json").read_text(encoding="utf-8"))
    scenes = build(frames, meta)
    files, prev = [], None
    for i, sc in enumerate(scenes):
        if draft:  # разбор в кадре не от модели — честно помечаем
            base = sc.frame
            sc.frame = lambda t, base=base: R.add_draft_mark(base(t))
        f = work / f"scene_{i:02d}.mp4"
        prev = encode(sc, f, prev, xfade=0.25)
        files.append(f)
        print(f"сцена {i + 1}/{len(scenes)} готова", flush=True)
    total = sum(sc.duration for sc in scenes)
    (work / "list.txt").write_text("".join(f"file '{f}'\n" for f in files))
    video = work / "video.mp4"
    subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-f", "concat", "-safe", "0", "-i", str(work / "list.txt"),
                    "-c", "copy", str(video)], check=True)
    beat_track(work / "music.wav", total)
    tmp = out.with_name(out.stem + ".part.mp4")
    subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-i", str(video), "-i", str(work / "music.wav"),
                    "-map", "0:v", "-map", "1:a", "-c:v", "copy", "-c:a", "aac", "-b:a", "192k", "-shortest",
                    "-movflags", "+faststart", str(tmp)], check=True)
    tmp.rename(out)
    shutil.rmtree(work, ignore_errors=True)
    return out


def preview(frames: Path, out_dir: Path, moments):
    R.FONT_DIR = R.build_fonts(Path(tempfile.gettempdir()) / "vip_video_fonts")
    meta = json.loads((frames / "shots.json").read_text(encoding="utf-8"))
    scenes = build(frames, meta)
    out_dir.mkdir(parents=True, exist_ok=True)
    for i, t in moments:
        scenes[i].frame(t).convert("RGB").save(out_dir / f"f{i:02d}_{t:05.1f}.jpg", quality=90)
    return [round(s.duration, 1) for s in scenes]


if __name__ == "__main__":
    import sys
    render_fast(Path(sys.argv[1]), Path(sys.argv[2]))
