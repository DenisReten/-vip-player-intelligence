"""
Детерминированные сигналы: всё, что можно посчитать кодом, считаем кодом.

LLM не должна вычислять «на сколько упали депозиты» или «сколько минут
отвечал менеджер» — это делает Python, точно и бесплатно. Модель получает
эти цифры как контекст и занимается только смыслом переписки.
"""
from dataclasses import asdict, dataclass, field
from datetime import datetime
from statistics import median

import pandas as pd

from .rules import THRESHOLDS as T


@dataclass
class Signal:
    code: str
    kind: str      # churn | rg | money | opportunity | service | status
    priority: str  # P0..P3
    text: str

    def to_dict(self) -> dict:
        return asdict(self)


@dataclass
class DialogStats:
    n_messages: int = 0
    response_times_min: list[float] = field(default_factory=list)
    median_response_min: float | None = None
    max_response_min: float | None = None
    last_from_player: bool = False
    waiting_hours: float | None = None
    max_manager_streak: int = 0
    night_manager_msgs: int = 0

    def to_dict(self) -> dict:
        return asdict(self)


def _m(v: float) -> str:
    """Деньги в русском формате: $22 000."""
    return "$" + f"{v:,.0f}".replace(",", "\u202f")


def _ratio(a: float, b: float) -> float | None:
    return a / b if b else None


def _next_birthday(bday: pd.Timestamp, as_of: datetime) -> int | None:
    """Дней до ближайшего дня рождения (отрицательное — недавно прошёл)."""
    if pd.isna(bday):
        return None
    this_year = bday.replace(year=as_of.year)
    delta = (this_year.date() - as_of.date()).days
    if delta < -T["birthday_late_days"]:
        delta = (bday.replace(year=as_of.year + 1).date() - as_of.date()).days
    return delta


def player_signals(p: pd.Series, as_of: datetime, vip_median_dep: float) -> list[Signal]:
    s: list[Signal] = []
    dep, prev = p.deposits_30d_usd, p.deposits_prev_30d_usd
    cnt, prev_cnt = p.deposits_30d_count, p.deposits_prev_30d_count
    high_value = max(dep, prev) >= T["high_value_usd"]

    # Статусы — влияют на то, что вообще можно предлагать
    if p.account_status == "self_excluded":
        s.append(Signal("SELF_EXCLUDED", "status", "P3",
                        "Самоисключён: не контактировать с промо, исключить из всех рассылок"))
    elif p.account_status == "limit_set":
        s.append(Signal("LIMIT_SET", "status", "P3",
                        "Игрок сам поставил лимит: никаких предложений его поднять"))

    # Отток
    if prev >= T["deposit_drop_min_prev"] and dep < prev * T["deposit_drop_ratio"]:
        drop = round((1 - dep / prev) * 100)
        s.append(Signal("DEPOSIT_DROP", "churn", "P1" if high_value else "P2",
                        f"Депозиты упали на {drop}%: {_m(dep)} против {_m(prev)}"))
    if pd.notna(p.last_login_at):
        days = (as_of.date() - p.last_login_at.date()).days
        if days >= T["dormant_days"]:
            s.append(Signal("DORMANT", "churn", "P1" if high_value else "P2",
                            f"Не заходил {days} дн."))

    # Ответственная игра: «догон» — депозитов больше, а чек меньше
    cnt_r = _ratio(cnt, prev_cnt)
    avg_now = _ratio(dep, cnt)
    avg_prev = _ratio(prev, prev_cnt)
    avg_r = _ratio(avg_now or 0, avg_prev or 0) if avg_now and avg_prev else None
    if cnt_r and avg_r and cnt_r >= T["chasing_count_ratio"] and avg_r <= T["chasing_avg_ratio"]:
        s.append(Signal("CHASING_PATTERN", "rg", "P1",
                        f"Паттерн догона: депозитов {cnt} vs {prev_cnt}, "
                        f"средний чек {_m(avg_now)} vs {_m(avg_prev)}"))
    share = _ratio(p.bonuses_30d_usd, dep)
    if p.bonuses_30d_count >= T["bonus_heavy_count"] or (share and share >= T["bonus_heavy_share"] and dep > 0):
        s.append(Signal("BONUS_HEAVY", "rg", "P2",
                        f"Много бонусов: {p.bonuses_30d_count} шт. на {_m(p.bonuses_30d_usd)}"
                        + (f" ({share:.0%} от депозитов)" if share else "")))
    if prev and dep >= prev * T["growth_ratio"] and dep >= 2000 and not any(x.code == "CHASING_PATTERN" for x in s):
        s.append(Signal("SPEND_GROWTH", "rg", "P3",
                        f"Резкий рост депозитов ×{dep / prev:.1f}: проверить, что рост комфортен игроку"))

    # Деньги и платежи
    if p.failed_deposits_7d >= T["failed_deposits"]:
        s.append(Signal("PAYMENT_FAILS", "money", "P1",
                        f"{p.failed_deposits_7d} неуспешных депозитов за 7 дней"))
    if p.pending_withdrawal_usd > 0:
        s.append(Signal("PENDING_WITHDRAWAL", "money", "P2",
                        f"Висит вывод {_m(p.pending_withdrawal_usd)}"))

    # Возможности
    if p.status == "pre-VIP" and dep >= vip_median_dep:
        s.append(Signal("UPGRADE_CANDIDATE", "opportunity", "P2",
                        f"pre-VIP с депозитами {_m(dep)} — выше медианы VIP ({_m(vip_median_dep)})"))
    bd = _next_birthday(p.birthday, as_of)
    if bd is not None and 0 <= bd <= T["birthday_ahead_days"] and p.account_status != "self_excluded":
        when = "сегодня" if bd == 0 else f"через {bd} дн."
        s.append(Signal("BIRTHDAY", "opportunity", "P2" if bd <= 3 else "P3",
                        f"День рождения {when} ({p.birthday:%d.%m})"))
    return s


def dialog_stats(dialog: dict | None, as_of: datetime) -> DialogStats:
    st = DialogStats()
    if not dialog:
        return st
    msgs = dialog["messages"]
    st.n_messages = len(msgs)

    # Время ответа: от первого сообщения игрока в блоке до ответа менеджера
    waiting_since = None
    for m in msgs:
        if m["from"] == "player" and waiting_since is None:
            waiting_since = m["sent_at"]
        elif m["from"] == "manager" and waiting_since is not None:
            st.response_times_min.append(round((m["sent_at"] - waiting_since).total_seconds() / 60, 1))
            waiting_since = None
    if st.response_times_min:
        st.median_response_min = median(st.response_times_min)
        st.max_response_min = max(st.response_times_min)

    st.last_from_player = msgs[-1]["from"] == "player"
    if st.last_from_player and waiting_since is not None:
        st.waiting_hours = round((as_of - waiting_since).total_seconds() / 3600, 1)

    streak = 0
    for m in msgs:
        streak = streak + 1 if m["from"] == "manager" else 0
        st.max_manager_streak = max(st.max_manager_streak, streak)

    # Ночью считаем только инициативные сообщения менеджера (не ответы игроку)
    lo, hi = T["night_hours"]
    st.night_manager_msgs = sum(
        1 for prev, m in zip(msgs, msgs[1:])
        if m["from"] == "manager" and prev["from"] == "manager" and lo <= m["sent_at"].hour < hi
    ) + (1 if msgs[0]["from"] == "manager" and lo <= msgs[0]["sent_at"].hour < hi else 0)
    return st


def dialog_signals(st: DialogStats) -> list[Signal]:
    s: list[Signal] = []
    if st.max_response_min and st.max_response_min > T["slow_response_min"]:
        s.append(Signal("SLOW_REPLY", "service", "P2",
                        f"Самый долгий ответ менеджера: {st.max_response_min / 60:.1f} ч"))
    if st.max_manager_streak >= T["spam_streak"]:
        s.append(Signal("MANAGER_STREAK", "service", "P2",
                        f"{st.max_manager_streak} сообщений менеджера подряд без ответа игрока"))
    if st.night_manager_msgs:
        s.append(Signal("NIGHT_MESSAGES", "service", "P3",
                        f"Инициативных сообщений менеджера ночью: {st.night_manager_msgs}"))
    return s


def player_age(bday: pd.Timestamp, as_of: datetime) -> int | None:
    if pd.isna(bday):
        return None
    return as_of.year - bday.year - ((as_of.month, as_of.day) < (bday.month, bday.day))
