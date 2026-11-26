"""
Очередь «что делать сегодня» и скоркард менеджеров.

Приоритет игрока = самый срочный из его поводов. Поводы двух типов:
- из данных (signals.py) — посчитаны кодом;
- из LLM-разбора — ошибки менеджера, RG-сигналы, «ждёт ответа», риск оттока.

Важные RG-правила приоритизации:
- самоисключённого игрока не «возвращаем»: сигналы оттока по нему гасятся;
- у игрока с лимитом падение депозитов ожидаемо — это не повод для реактивации;
- если менеджер уже грамотно отработал RG-ситуацию, это «проконтролировать», а не «пожар».
"""
from statistics import median

import pandas as pd

from .analyze import PlayerContext, content_hash
from .rules import RG_TITLES, SEVERITY_TO_PRIORITY, issue_severity, issue_title
from .rules import THRESHOLDS as T

# Действия по умолчанию, если LLM-разбора нет (кеш пуст)
FALLBACK_ACTIONS = {
    "CHASING_PATTERN": ("team_lead", "RG-проверка: связаться без промо, предложить лимиты/паузу"),
    "PAYMENT_FAILS": ("payments", "Проверить причину отказов, предложить игроку другой метод"),
    "DEPOSIT_DROP": ("manager", "Персональный контакт без промо: выяснить, что изменилось"),
    "DORMANT": ("manager", "Персональный контакт без промо: выяснить, почему пропал"),
    "PENDING_WITHDRAWAL": ("payments", "Проверить статус вывода, сообщить игроку срок"),
    "UPGRADE_CANDIDATE": ("team_lead", "Рассмотреть перевод в VIP, назначить онбординг"),
    "BIRTHDAY": ("manager", "Подготовить поздравление и подарок по любимой игре"),
    "BONUS_HEAVY": ("team_lead", "Проверить экономику бонусов и RG-риск"),
}

PRIO_ORDER = {"P0": 0, "P1": 1, "P2": 2, "P3": 3}
_CHURN_CODES = {"DEPOSIT_DROP", "DORMANT"}


def _reason(priority, kind, text, source, code, short=None):
    return {"priority": priority, "kind": kind, "text": text, "source": source, "code": code,
            "short": short or text}


def is_stale(c: PlayerContext, item: dict | None) -> bool:
    """Переписка есть, а разбора нет или он сделан до новых сообщений."""
    return bool(c.dialog) and (item is None or item.get("hash") != content_hash(c, item.get("model", "")))


def player_reasons(c: PlayerContext, item: dict | None) -> list[dict]:
    p = c.player
    a = item["analysis"] if item else None
    rg_handled = bool(a and a.get("scores") and a["scores"]["responsible_gambling"] >= 4)
    money_closed = bool(a and a["resolved"] and a["player_intent"] in ("payment_issue", "withdrawal"))
    in_touch = bool(a and a["player_sentiment"] == "positive")
    excluded = p.account_status == "self_excluded"
    out = []

    for s in c.signals:
        prio, text = s.priority, s.text
        if excluded and s.code in _CHURN_CODES | {"PENDING_WITHDRAWAL"}:
            continue  # самоисключённого не реактивируем
        if excluded and s.code in {"CHASING_PATTERN", "BONUS_HEAVY"}:
            prio, text = "P3", text + " — учтено: игрок самоисключён"
        elif s.code in {"CHASING_PATTERN", "BONUS_HEAVY"} and rg_handled:
            prio, text = "P2", text + " — менеджер уже отработал RG, проконтролировать follow-up"
        if p.account_status == "limit_set" and s.code in _CHURN_CODES:
            prio, text = "P3", text + " — ожидаемо: игрок сам поставил лимит"
        elif s.code in _CHURN_CODES and in_touch:
            prio, text = "P2", text + " — менеджер на связи, игрок отвечает позитивно"
        if s.code in {"PAYMENT_FAILS", "PENDING_WITHDRAWAL"} and money_closed:
            prio, text = "P3", text + " — решено в переписке"
        if s.code == "BIRTHDAY" and a and a["player_intent"] == "birthday":
            prio, text = "P3", text + " — уже поздравили"
        if s.code in {"SLOW_REPLY", "MANAGER_STREAK", "NIGHT_MESSAGES"} and a:
            continue  # это уже учтено в LLM-разборе как ошибки менеджера
        out.append(_reason(prio, s.kind, text, "данные", s.code))

    if is_stale(c, item):
        # содержимое нового сообщения ещё никто не оценил — оно может быть критичным
        if c.stats.last_from_player:
            out.append(_reason("P1", "service", "Новое сообщение игрока ещё не разобрано", "данные", "NEW_MESSAGE",
                               short="Новое сообщение, разбора ещё нет"))
        else:
            out.append(_reason("P3", "service", "Переписка обновилась после разбора", "данные", "STALE"))

    if a:
        for iss in a["issues"]:
            sev = issue_severity(iss["code"])
            out.append(_reason(SEVERITY_TO_PRIORITY[sev], "manager_error",
                               f"{issue_title(iss['code'])}: {iss['comment']}", "LLM", iss["code"],
                               short=issue_title(iss["code"])))
        wait = c.stats.waiting_hours
        if a["needs_reply"] and wait and wait >= T["unanswered_hours"] \
                and not any(i["code"] == "UNANSWERED" for i in a["issues"]):
            out.append(_reason("P1", "service", f"Игрок ждёт ответа {wait:.0f} ч", "LLM+данные", "WAITING",
                               short="Игрок ждёт ответа"))
        asks_exclusion = any(r["code"] == "self_exclusion_request" for r in a["rg_signals"])
        if asks_exclusion and not excluded and not rg_handled:
            # Просьбу закрыть аккаунт выполняют сразу, а не «в течение дня» — даже если менеджер ещё не успел ошибиться
            out.append(_reason("P0", "rg", "Игрок просит закрыть аккаунт, блокировка ещё не оформлена", "LLM",
                               "SELF_EXCLUSION_OPEN", short="Просит закрыть аккаунт"))
        if a["rg_signals"] and not excluded:
            if rg_handled:
                out.append(_reason("P2", "rg", "Риск для игрока: менеджер отработал, нужен повторный контакт",
                                   "LLM", "RG_FOLLOWUP", short="Повторный контакт после RG-разговора"))
            else:
                names = ", ".join(sorted({RG_TITLES.get(r["code"], r["code"]).lower() for r in a["rg_signals"]}))
                out.append(_reason("P1", "rg", f"Риск для игрока: {names}", "LLM", "RG_SIGNALS",
                                   short="Риск для игрока, менеджер не отреагировал"))
        if a["churn_risk"] == "high" and not excluded and c.dialog:
            out.append(_reason("P1", "churn", "Высокий риск оттока по переписке", "LLM", "CHURN_HIGH",
                               short="Высокий риск оттока"))

    # Внутри одного приоритета: сначала ошибки менеджера, потом цифры, потом общие выводы LLM
    rank = {"manager_error": 0}
    out.sort(key=lambda r: (PRIO_ORDER[r["priority"]],
                            rank.get(r["kind"], 1 if r["source"] == "данные" else 2)))
    return out


def build_queue(ctx: dict[str, PlayerContext], cache: dict) -> pd.DataFrame:
    rows = []
    for pid, c in ctx.items():
        p = c.player
        item = cache.get("items", {}).get(pid)
        reasons = player_reasons(c, item)
        prio = reasons[0]["priority"] if reasons else "P3"
        if item:
            na = item["analysis"]["next_action"]
            owner, action, deadline = na["owner"], na["action"], na["deadline"]
        else:
            top = next((r for r in reasons if r["code"] in FALLBACK_ACTIONS), None)
            owner, action = FALLBACK_ACTIONS[top["code"]] if top else ("manager", "Плановый контакт")
            deadline = "today" if prio in ("P0", "P1") else "this_week"
        rows.append({
            "player_id": pid,
            "priority": prio,
            "manager": p.manager,
            "brand": p.brand,
            "geo": p.geo,
            "status": p.status,
            "account_status": p.account_status,
            "top_reason": reasons[0]["text"] if reasons else "Сигналов нет",
            # коротко для таблицы: главный повод + сколько ещё
            "why": (reasons[0]["short"] + (f" (+{len(reasons) - 1})" if len(reasons) > 1 else "")
                    if reasons else "Сигналов нет"),
            "why_short": reasons[0]["short"] if reasons else "Поводов для контакта нет",
            "n_reasons": len([r for r in reasons if r["priority"] != "P3"]),
            "reasons": reasons,
            "owner": owner,
            "action": action,
            "deadline": deadline,
            "value_60d": int(p.deposits_30d_usd + p.deposits_prev_30d_usd),
            "pending": int(p.pending_withdrawal_usd),
            "dialog_id": c.dialog["dialog_id"] if c.dialog else None,
            "analyzed": item is not None,
            "n_critical": sum(1 for r in reasons if r["priority"] == "P0"),
        })
    df = pd.DataFrame(rows)
    df["_o"] = df["priority"].map(PRIO_ORDER)
    return df.sort_values(["_o", "value_60d"], ascending=[True, False]).drop(columns="_o").reset_index(drop=True)


def manager_scorecard(ctx: dict[str, PlayerContext], cache: dict, queue: pd.DataFrame) -> pd.DataFrame:
    rows: dict[str, dict] = {}
    for pid, c in ctx.items():
        m = c.player.manager
        r = rows.setdefault(m, {"manager": m, "players": 0, "dialogs": 0, "scores": [], "critical": 0,
                                "high": 0, "resp": [], "unanswered": 0, "silent_risky": 0,
                                "issues": {}, "best": None, "worst": None})
        r["players"] += 1
        item = cache.get("items", {}).get(pid)
        if not c.dialog:
            prio = queue.loc[queue.player_id == pid, "priority"].iloc[0]
            r["silent_risky"] += prio in ("P0", "P1")
            continue
        r["dialogs"] += 1
        r["resp"] += c.stats.response_times_min
        if not item:
            continue
        a = item["analysis"]
        if a.get("scores"):
            sc = a["scores"]
            overall = sum(sc.values()) / 5
            r["scores"].append(sc)
            if r["best"] is None or overall > r["best"][1]:
                r["best"] = (c.dialog["dialog_id"], overall)
            if r["worst"] is None or overall < r["worst"][1]:
                r["worst"] = (c.dialog["dialog_id"], overall)
        for iss in a["issues"]:
            r["issues"][iss["code"]] = r["issues"].get(iss["code"], 0) + 1
        sevs = {issue_severity(i["code"]) for i in a["issues"]}
        r["critical"] += "critical" in sevs   # считаем диалоги, а не отдельные флаги
        r["high"] += "high" in sevs and "critical" not in sevs
        if a["needs_reply"] and c.stats.last_from_player:
            r["unanswered"] += 1

    out = []
    for r in rows.values():
        sc = pd.DataFrame(r["scores"]) if r["scores"] else pd.DataFrame()
        means = sc.mean().round(2).to_dict() if not sc.empty else {}
        out.append({
            "manager": r["manager"],
            "players": r["players"],
            "dialogs": r["dialogs"],
            "overall": round(sum(means.values()) / len(means), 2) if means else None,
            **{k: means.get(k) for k in ["responsiveness", "problem_solving", "personalization",
                                         "responsible_gambling", "accuracy"]},
            "critical": r["critical"],
            "high": r["high"],
            "median_response_min": median(r["resp"]) if r["resp"] else None,
            "unanswered": r["unanswered"],
            "silent_risky": r["silent_risky"],
            "best": r["best"][0] if r["best"] else None,
            "worst": r["worst"][0] if r["worst"] else None,
            "issues": r["issues"],
        })
    return pd.DataFrame(out).sort_values("overall", na_position="last").reset_index(drop=True)
