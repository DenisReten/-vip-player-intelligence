"""HTML-кусочки интерфейса. Чистые функции: данные на входе, строка HTML на выходе."""
import html
import re

import pandas as pd

from vip.rules import OWNER_LABELS, issue_severity, issue_title

from .theme import PRIO, SEV

MONTHS = ["янв", "фев", "мар", "апр", "мая", "июн", "июл", "авг", "сен", "окт", "ноя", "дек"]
DEADLINE = {"today": "сегодня", "48h": "48 часов", "this_week": "на этой неделе"}
CRITERIA_RU = {"responsiveness": "Скорость ответа", "problem_solving": "Решение вопроса",
               "personalization": "Персонализация", "responsible_gambling": "Ответственная игра",
               "accuracy": "Точность условий"}
SOURCE_RU = {"данные": "по цифрам", "LLM": "по переписке", "LLM+данные": "переписка и цифры"}
STATUS_RU = {"active": "активен", "limit_set": "стоит лимит", "self_excluded": "самоисключён"}
CHANNEL_RU = {"telegram": "Telegram", "whatsapp": "WhatsApp", "email": "почта", "sandbox": "песочница"}


def esc(s) -> str:
    return html.escape(str(s))


def plural(n: int, one: str, few: str, many: str) -> str:
    n10, n100 = n % 10, n % 100
    if n10 == 1 and n100 != 11:
        return one
    if 2 <= n10 <= 4 and not 12 <= n100 <= 14:
        return few
    return many


def money(v) -> str:
    return "$" + f"{int(v):,}".replace(",", " ")


def dt(ts) -> str:
    ts = pd.Timestamp(ts)
    return f"{ts.day} {MONTHS[ts.month - 1]}, {ts:%H:%M}"


def day(ts) -> str:
    ts = pd.Timestamp(ts)
    return f"{ts.day} {MONTHS[ts.month - 1]}"


def hours(h: float) -> str:
    if h >= 48:
        d = int(h // 24)
        return f"{d} {plural(d, 'день', 'дня', 'дней')}"
    h = int(round(h))
    return f"{h} ч"


def var(p: dict) -> str:
    return f"--c:{p['c']};--ink:{p['ink']};--tint:{p['tint']}"


def pill(prio: str) -> str:
    p = PRIO[prio]
    return f'<span class="pill" style="{var(p)}"><i></i>{prio}&nbsp; {p["label"]}</span>'


def sev_badge(sev: str) -> str:
    s = SEV[sev]
    return f'<span class="sev" style="{var(s)}">{s["label"]}</span>'


def dots(v: int, n: int = 5) -> str:
    return '<span class="dots">' + "".join(f'<i class="{"on" if i < v else ""}"></i>' for i in range(n)) + "</span>"


# ---------- вкладки приоритетов ----------
def ptab(label: str, count: int, color: str | None, on: bool) -> str:
    dot = f'<i style="--c:{color}"></i>' if color else ""
    return f'<div class="ptab {"on" if on else ""}">{dot}{esc(label)} <b>{count}</b></div>'


def loadbar(parts: list[tuple[str, int]]) -> str:
    """Тонкая полоса: доля каждого приоритета в очереди."""
    segs = "".join(f'<i style="--c:{c};flex:{n}" title="{n}"></i>' for c, n in parts if n)
    return f'<div class="loadbar">{segs}</div>'


def facts_line(items: list[tuple[str, str]]) -> str:
    return '<div class="facts-line">' + "".join(f"<span><b>{v}</b>{esc(t)}</span>" for v, t in items) + "</div>"


# ---------- очередь ----------
def queue_group(prio: str, n: int) -> str:
    p = PRIO[prio]
    return f'<div class="qgroup" style="{var(p)}"><i></i>{p["label"]} <span>{n}</span></div>'


def queue_row(r, selected: bool, wait_h: float | None, stale: bool = False) -> str:
    p = PRIO[r.priority]
    more = r.n_reasons - 1
    wait = f'<span class="wait">ждёт {hours(wait_h)}</span>' if wait_h else ""
    extra = f"<span>ещё {more} {plural(more, 'повод', 'повода', 'поводов')}</span>" if more > 0 else ""
    if stale:
        extra += '<span class="stale">новые сообщения, нужен разбор</span>'
    return (
        f'<div class="qrow {"sel" if selected else ""}" style="{var(p)}"><span class="dot"></span>'
        f'<div class="qtop"><span class="pid">{r.player_id}</span><span>{r.brand}, {r.geo}</span>'
        f'<span>{esc(r.manager)}</span>{wait}</div>'
        f'<div class="qwhy">{esc(r.why_short)}</div>'
        f'<div class="qmeta"><span>{OWNER_LABELS[r.owner]}, {DEADLINE[r.deadline]}</span>{extra}'
        f'<span class="money">{money(r.value_60d)}</span></div></div>')


# ---------- досье ----------
def channels_text(dialog: dict | None) -> str:
    if not dialog:
        return "переписки нет"
    chans = dialog.get("channels") or [dialog["channel"]]
    names = [CHANNEL_RU.get(ch, ch) for ch in chans]
    return names[0] if len(names) == 1 else ", ".join(names[:-1]) + " и " + names[-1]


def dossier_header(c, row, channel: str | None) -> str:
    p = c.player
    tags = [f'<span class="tag">{p.status}</span>']
    if p.account_status != "active":
        cls = "alert" if p.account_status == "self_excluded" else "warn"
        tags.append(f'<span class="tag {cls}">{STATUS_RU[p.account_status]}</span>')
    where = f"{p.brand}, {p.geo}, язык {p.language}"
    ch = f", {channels_text(c.dialog)}"
    return (f'<div class="dh"><div><div class="dh-id">{p.player_id}</div>'
            f'<div class="dh-who">{where}. Менеджер <b>{esc(p.manager)}</b>{ch}</div></div>'
            f'<div class="chips">{pill(row.priority)}{"".join(tags)}</div></div>')


def action_block(prio: str, na: dict) -> str:
    return (f'<div class="act" style="{var(PRIO[prio])}"><div class="act-label">Что сделать</div>'
            f'<div class="act-text">{esc(na["action"])}</div>'
            f'<div class="act-facts"><span>Отвечает: <b>{OWNER_LABELS[na["owner"]]}</b></span>'
            f'<span>Срок: <b>{DEADLINE[na["deadline"]]}</b></span></div></div>')


def reasons_list(reasons: list[dict]) -> str:
    items = "".join(
        f'<li><span class="d" style="--c:{PRIO[r["priority"]]["c"]}"></span><span>{esc(r["text"])}</span>'
        f'<span class="src">{SOURCE_RU.get(r["source"], r["source"])}</span></li>' for r in reasons)
    return f'<ul class="rs">{items}</ul>'


def issues_list(issues: list[dict], unverified: set[str]) -> str:
    out = []
    for i in issues:
        sev = issue_severity(i["code"])
        unv = '<span class="unv">цитата не найдена в переписке</span>' if i["evidence"] in unverified else ""
        out.append(f'<div class="iss"><div class="iss-h">{sev_badge(sev)}{esc(issue_title(i["code"]))}{unv}</div>'
                   f'<div class="iss-q">{esc(i["evidence"])}</div><div class="iss-c">{esc(i["comment"])}</div></div>')
    return "".join(out)


def rg_list(rg: list[dict], titles: dict[str, str]) -> str:
    items = "".join(
        f'<li><span class="d" style="--c:{SEV["high"]["c"]}"></span><span><b>{esc(titles.get(r["code"], r["code"]))}.</b> '
        f'«{esc(r["evidence"])}»</span></li>' for r in rg)
    return f'<ul class="rs">{items}</ul>'


def scores_block(scores: dict) -> str:
    rows = "".join(f'<span>{CRITERIA_RU[k]}</span>{dots(v)}<span class="v">{v}/5</span>' for k, v in scores.items())
    return f'<div class="sc">{rows}</div>'


def _norm(s: str) -> str:
    return re.sub(r"\s+", " ", s.lower().replace("ё", "е"))


def chat(dialog: dict, a: dict | None, rg_titles: dict[str, str]) -> str:
    mixed = len(dialog.get("channels") or []) > 1
    issue_ev = [(_norm(i["evidence"]), i["code"]) for i in (a or {}).get("issues", [])]
    rg_ev = [(_norm(r["evidence"]), r["code"]) for r in (a or {}).get("rg_signals", [])]
    out, last_day = [], None
    for m in dialog["messages"]:
        d = day(m["sent_at"])
        if d != last_day:
            out.append(f'<div class="day">{d}</div>')
            last_day = d
        t = _norm(m["text"])
        flags = [code for ev, code in issue_ev if ev and (ev in t or t in ev)]
        rgs = [code for ev, code in rg_ev if ev and (ev in t or t in ev)]
        mine = m["from"] == "manager"
        style, cls = "", "mg" if mine else "pl"
        if flags:
            sev = min((issue_severity(f) for f in flags), key=["critical", "high", "medium", "low"].index)
            style, cls = f'style="--c:{SEV[sev]["c"]}"', cls + " flag"
        elif rgs:
            style, cls = f'style="--c:{SEV["high"]["c"]}"', cls + " flag"
        tags = "".join(f'<span class="sev" style="{var(SEV[issue_severity(f)])}">{esc(issue_title(f))}</span>' for f in flags)
        tags += "".join(f'<span class="sev" style="{var(SEV["high"])}">{esc(rg_titles.get(r, r))}</span>' for r in rgs)
        who = esc(dialog["manager"]) if mine else "Игрок"
        if mixed:
            who += f', {CHANNEL_RU.get(m.get("channel"), m.get("channel"))}'
        out.append(f'<div class="bub {cls}" {style}><div class="who">{who}, {m["sent_at"]:%H:%M}</div>'
                   f'{esc(m["text"])}{f"<div class=tags>{tags}</div>" if tags else ""}</div>')
    return f'<div class="chat">{"".join(out)}</div>'


def facts(p, stats) -> str:
    def avg(v, n):
        return money(v / n) if n else "—"

    def d(x):
        return "—" if pd.isna(x) else day(x)

    rows = [
        ("Депозиты за 30 дней", f'{money(p.deposits_30d_usd)}<small>было {money(p.deposits_prev_30d_usd)}</small>'),
        ("Количество депозитов", f'{p.deposits_30d_count}<small>было {p.deposits_prev_30d_count}</small>'),
        ("Средний депозит", f'{avg(p.deposits_30d_usd, p.deposits_30d_count)}'
                            f'<small>было {avg(p.deposits_prev_30d_usd, p.deposits_prev_30d_count)}</small>'),
        ("Бонусы за 30 дней", f'{money(p.bonuses_30d_usd)}<small>{p.bonuses_30d_count} шт.</small>'),
        ("Выводы за 30 дней", money(p.withdrawals_30d_usd)),
        ("Вывод в ожидании", money(p.pending_withdrawal_usd)),
        ("Неуспешные депозиты, 7 дней", str(p.failed_deposits_7d)),
        ("Последний депозит", d(p.last_deposit_at)),
        ("Последний вход", d(p.last_login_at)),
        ("VIP с", d(p.vip_since) + (f" {p.vip_since.year}" if pd.notna(p.vip_since) else "")),
        ("День рождения", d(p.birthday)),
        ("Любимая игра", esc(p.favorite_game)),
    ]
    if stats.response_times_min:
        rows.append(("Ответы менеджера, мин", ", ".join(f"{x:g}" for x in stats.response_times_min)))
    return '<div class="facts">' + "".join(f'<div class="fact"><span>{k}</span><b>{v}</b></div>' for k, v in rows) + "</div>"


# ---------- команда ----------
def legend(items: list[tuple[str, str]]) -> str:
    return '<div class="legend">' + "".join(f'<span><i style="--c:{c}"></i>{t}</span>' for t, c in items) + "</div>"


def roster(sc: pd.DataFrame, worst: dict[str, dict[str, int]]) -> str:
    head = ("<tr><th>Менеджер</th><th>Средняя оценка</th><th>Переписки по самой серьёзной ошибке</th>"
            "<th class='r'>Критичных переписок</th><th class='r'>Игроки ждут ответа</th>"
            "<th class='r'>Медиана ответа</th><th class='r'>Без контакта, но с риском</th></tr>")
    rows = []
    for _, r in sc.iterrows():
        w = worst[r.manager]
        total = sum(w.values()) or 1
        segs = "".join(
            f'<i style="--c:{SEV[k]["c"]};width:{w[k] / total * 100:.1f}%" title="{SEV[k]["label"]}: {w[k]}"></i>'
            for k in ["critical", "high", "medium", "low", "clean"] if w[k])
        overall = r.overall if pd.notna(r.overall) else 0

        def n(v, cls=""):
            return f'<span class="{cls if v else "zero"}">{int(v)}</span>'

        med = f"{r.median_response_min:g} мин" if pd.notna(r.median_response_min) else "—"
        rows.append(
            f'<tr><td><div class="mgr"><span class="av">{esc(r.manager[0])}</span><div>{esc(r.manager)}'
            f'<small>{r.players} {plural(int(r.players), "игрок", "игрока", "игроков")}, {r.dialogs} '
            f'{plural(int(r.dialogs), "переписка", "переписки", "переписок")}</small></div></div></td>'
            f'<td><div class="score"><b>{f"{overall:.1f}".replace(".", ",")}</b>{dots(round(overall))}</div></td>'
            f'<td><div class="bar">{segs}</div></td>'
            f'<td class="r">{n(r.critical, "crit")}</td><td class="r">{n(r.unanswered)}</td>'
            f'<td class="r">{med}</td><td class="r">{n(r.silent_risky)}</td></tr>')
    return f'<table class="roster">{head}{"".join(rows)}</table>'


def rule_row(title: str, code: str, text: str) -> str:
    return f'<div class="rule"><div><b>{esc(title)}</b><code>{esc(code)}</code></div><p>{esc(text)}</p></div>'


# ---------- каналы ----------
def channel_chip(state: str, title: str, note: str) -> str:
    label = {"ready": "Подключён", "missing": "Настроить", "off": "Выключен"}[state]
    return f'<span class="ch {state}" title="{esc(note)}"><i></i>{esc(label)}</span>'

