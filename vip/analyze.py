"""
Пайплайн: данные → сигналы → LLM → проверка → кеш data/analysis.json.

Запуск:
    python -m vip.analyze              # разобрать всё, что изменилось
    python -m vip.analyze --force      # пересчитать всё
    python -m vip.analyze --only P1003,P1010

Кеш хранится по player_id вместе с хешем входа (промпт + данные + модель):
если ничего не поменялось, повторный запуск не тратит токены.
"""
import argparse
import hashlib
import json
import re
import sys
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass
from datetime import datetime

import pandas as pd
from pydantic import ValidationError

from .data import ANALYSIS_JSON, dialogs_by_player, load_dialogs, load_players
from .llm import get_llm, llm_label
from .prompt import system_prompt, user_prompt
from .rules import PROMPT_VERSION
from .schema import Analysis
from .signals import DialogStats, Signal, dialog_signals, dialog_stats, player_signals


@dataclass
class PlayerContext:
    player: pd.Series
    dialog: dict | None
    signals: list[Signal]
    stats: DialogStats

    @property
    def pid(self) -> str:
        return self.player.player_id


def build_contexts() -> tuple[dict[str, PlayerContext], datetime]:
    players = load_players()
    dialogs, as_of = load_dialogs()
    by_player = dialogs_by_player(dialogs)
    vip_median = players.loc[players.status == "VIP", "deposits_30d_usd"].median()
    ctx = {}
    for _, p in players.iterrows():
        d = by_player.get(p.player_id)
        st = dialog_stats(d, as_of)
        sig = player_signals(p, as_of, vip_median) + dialog_signals(st)
        ctx[p.player_id] = PlayerContext(p, d, sig, st)
    return ctx, as_of


def _norm(s: str) -> str:
    return re.sub(r"\s+", " ", s.lower().replace("ё", "е")).strip(" «»\"'.,!?")


def unverified_evidence(a: Analysis, dialog: dict | None, facts: list[str] = ()) -> list[str]:
    """Цитаты, которых нет ни в переписке, ни в сигналах, посчитанных кодом (facts).
    Защита от галлюцинаций: такие флаги в интерфейсе помечаются как «не подтверждено»."""
    msgs = dialog["messages"] if dialog else []
    corpus = _norm(" ".join([*(m["text"] for m in msgs), *facts]))
    times = {f"{m['sent_at']:%Y-%m-%d %H:%M}" for m in msgs}
    bad = []
    for item in [*a.issues, *a.rg_signals]:
        # Модель иногда копирует строку вместе с префиксом стенограммы «[2] 2026-11-17 13:00 · ИГРОК:»
        # или цитирует только время сообщений (медленный ответ). Время сверяем с перепиской отдельно.
        stamps = _STAMP.findall(item.evidence)
        text = _PREFIX.sub(" … ", item.evidence)
        text = _STAMP.sub(" … ", text)
        pieces = [p for p in (_norm(x) for x in re.split(r"\.\.\.|…", text)) if len(p) >= 4]
        ok_times = all(t in times for t in stamps)
        if not ok_times or not (pieces or stamps) or not all(p in corpus for p in pieces):
            bad.append(item.evidence)
    return bad


_STAMP = re.compile(r"\d{4}-\d{2}-\d{2} \d{2}:\d{2}")
_PREFIX = re.compile(r"(?:\[\d+\]\s*)?(?:\d{4}-\d{2}-\d{2} \d{2}:\d{2}(?:\s*·\s*[^·:\n]{1,20}?)??\s*·\s*)?"
                     r"(?:ИГРОК|МЕНЕДЖЕР(?:\s*\([^)]*\))?)\s*:")


def content_hash(c: "PlayerContext", model: str) -> str:
    """Хеш того, что реально влияет на разбор: правила, модель, данные игрока и текст переписки.

    Время среза в хеш не входит: иначе каждая синхронизация (новый «сейчас»)
    заставляла бы заново разбирать все переписки, а не только изменившиеся.
    """
    msgs = [(m["from"], m["sent_at"].isoformat(), m["text"]) for m in c.dialog["messages"]] if c.dialog else []
    payload = json.dumps({"v": PROMPT_VERSION, "model": model, "system": system_prompt(),
                          "player": {k: str(v) for k, v in c.player.items()}, "messages": msgs},
                         ensure_ascii=False, sort_keys=True)
    return hashlib.sha256(payload.encode()).hexdigest()[:16]


def analyze_one(llm, c: PlayerContext, as_of: datetime) -> dict:
    system = system_prompt()
    user = user_prompt(c.player, c.dialog, c.signals, c.stats, as_of)
    prompt = user
    last_err = None
    for _ in range(3):  # ответ не прошёл схему → объясняем модели ошибку и просим исправить
        raw = llm.complete(system, prompt)
        try:
            a = Analysis.model_validate(raw)
            break
        except ValidationError as e:
            last_err = e
            prompt = (f"{user}\n\nТвой прошлый ответ не прошёл валидацию схемы:\n{e}\n"
                      f"Исправь и верни корректный ответ.")
    else:
        raise RuntimeError(f"{c.pid}: ответ модели не прошёл валидацию: {last_err}")
    return {
        "player_id": c.pid,
        "dialog_id": c.dialog["dialog_id"] if c.dialog else None,
        "mode": "dialog" if c.dialog else "no_dialog",
        "model": llm_label(),
        "prompt_version": PROMPT_VERSION,
        "hash": content_hash(c, llm_label()),
        "analyzed_at": datetime.now().isoformat(timespec="seconds"),
        "unverified_evidence": unverified_evidence(a, c.dialog, [x.text for x in c.signals]),
        "analysis": a.model_dump(),
    }


def load_cache() -> dict:
    if ANALYSIS_JSON.exists():
        return json.loads(ANALYSIS_JSON.read_text(encoding="utf-8"))
    return {"meta": {}, "items": {}}


def save_cache(cache: dict) -> None:
    models = sorted({it["model"] for it in cache["items"].values()})
    cache["meta"] = {
        "models": models,
        "prompt_version": PROMPT_VERSION,
        "updated_at": datetime.now().isoformat(timespec="seconds"),
        "n_items": len(cache["items"]),
    }
    ANALYSIS_JSON.write_text(json.dumps(cache, ensure_ascii=False, indent=1), encoding="utf-8")


def run(force: bool = False, only: list[str] | None = None, workers: int = 4, progress=None) -> dict:
    """progress(i, total, player_id) — необязательный колбэк для индикатора в интерфейсе."""
    ctx, as_of = build_contexts()
    cache = load_cache()
    llm = get_llm()
    todo = []
    for pid, c in ctx.items():
        if only and pid not in only:
            continue
        cached = cache["items"].get(pid)
        # Переписка не менялась → разбор актуален, даже если сейчас подключена другая модель.
        # Пересчитать всё новой моделью — явно, через --force.
        fresh = cached and cached.get("hash") == content_hash(c, cached.get("model", ""))
        if force or not fresh:
            todo.append(c)
    print(f"Модель: {llm_label()} · к разбору: {len(todo)} из {len(ctx)}")

    errors = 0
    with ThreadPoolExecutor(max_workers=workers) as ex:
        futures = {ex.submit(analyze_one, llm, c, as_of): c.pid for c in todo}
        for i, f in enumerate(as_completed(futures), 1):
            pid = futures[f]
            try:
                cache["items"][pid] = f.result()
                n_issues = len(cache["items"][pid]["analysis"]["issues"])
                print(f"[{i}/{len(todo)}] {pid}: ок, ошибок менеджера: {n_issues}")
            except Exception as e:  # один сбой не должен ронять весь прогон
                errors += 1
                print(f"[{i}/{len(todo)}] {pid}: ОШИБКА {e}", file=sys.stderr)
            if progress:
                progress(i, len(todo), pid)
            if i % 5 == 0:
                save_cache(cache)
    save_cache(cache)
    print(f"Готово. Ошибок: {errors}. Кеш: {ANALYSIS_JSON}")
    cache["run"] = {"todo": len(todo), "done": len(todo) - errors, "errors": errors}  # для отчёта, в файл не пишется
    return cache


def reverify() -> None:
    """Перепроверить цитаты в уже готовых разборах без новых запросов к LLM."""
    ctx, _ = build_contexts()
    cache = load_cache()
    for pid, it in cache["items"].items():
        c = ctx.get(pid)
        if c:
            it["unverified_evidence"] = unverified_evidence(Analysis(**it["analysis"]), c.dialog,
                                                            [x.text for x in c.signals])
    save_cache(cache)
    n = sum(len(it.get("unverified_evidence", [])) for it in cache["items"].values())
    print(f"Цитаты перепроверены. Не подтверждено: {n}")


def main():
    ap = argparse.ArgumentParser(description="LLM-разбор VIP-переписок")
    ap.add_argument("--force", action="store_true", help="пересчитать всё, игнорируя кеш")
    ap.add_argument("--only", help="через запятую: P1001,P1003")
    ap.add_argument("--workers", type=int, default=4)
    ap.add_argument("--reverify", action="store_true", help="только перепроверить цитаты, без LLM")
    args = ap.parse_args()
    if args.reverify:
        return reverify()
    run(force=args.force, only=args.only.split(",") if args.only else None, workers=args.workers)


if __name__ == "__main__":
    main()
