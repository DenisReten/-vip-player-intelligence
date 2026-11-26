"""
VIP Player Intelligence — рабочее место тимлида и менеджеров VIP-отдела.

    streamlit run app.py

Страницы: «Очередь» (что делать сегодня), «Команда» (скоркард и 1:1),
«Проверить переписку» (живой LLM-разбор), «Правила оценки».
Стиль — ui/theme.py, HTML-кусочки — ui/parts.py, логика — пакет vip/.
"""
import re
from datetime import datetime, timedelta

import pandas as pd
import plotly.graph_objects as go
import streamlit as st

from ui import parts as P
from ui.theme import CSS, FONT, INK_RAMP, PRIO, SEV
from vip.analyze import PlayerContext, analyze_one, build_contexts, content_hash, load_cache, save_cache
from vip.channels import CHANNEL_TITLES, CHANNELS, channel_status, load_config, make_connector, save_config
from vip.channels.contacts import load_contacts
from vip.channels.demo import clear_test_messages, send_test_message
from vip.llm import LLMNotConfigured, get_llm, llm_label
from vip.priority import build_queue, manager_scorecard
from vip.rules import (ISSUES, RG_SIGNALS, RG_TITLES, SCORE_CRITERIA, THRESHOLD_LABELS, THRESHOLDS,
                       issue_severity, issue_title)
from vip.signals import dialog_signals, dialog_stats
from vip.sync import load_state, run_sync

st.set_page_config(page_title="VIP Player Intelligence", page_icon=":material/diamond:", layout="wide")
st.markdown(CSS, unsafe_allow_html=True)

LIVE_LIMIT = 20  # защита ключа на публичном демо: не больше N живых LLM-вызовов за сессию
PRIOS = ["P0", "P1", "P2", "P3"]


def html(s: str):
    st.markdown(s, unsafe_allow_html=True)


# ---------- данные и состояние ----------
@st.cache_resource
def get_ctx():
    return build_contexts()


ctx, AS_OF = get_ctx()
ss = st.session_state
ss.setdefault("cache", load_cache())
ss.setdefault("llm_calls", 0)
ss.setdefault("sel", None)
ss.setdefault("prio", None)  # None — показываем P0–P2
cache = ss.cache
queue = build_queue(ctx, cache)


def item_of(pid):
    return cache.get("items", {}).get(pid)


def is_stale(pid):
    """Переписка изменилась после разбора (пришли новые сообщения) — разбор нужно обновить."""
    it = item_of(pid)
    return bool(it and ctx[pid].dialog and it["hash"] != content_hash(ctx[pid], it["model"]))


def llm_ready() -> bool:
    try:
        get_llm()
        return True
    except Exception:
        return False


def wait_hours(pid):
    """Сколько игрок ждёт ответа — только если LLM подтвердила, что ответ нужен."""
    it, st_ = item_of(pid), ctx[pid].stats
    if it and it["analysis"]["needs_reply"] and st_.waiting_hours and st_.waiting_hours >= THRESHOLDS["unanswered_hours"]:
        return st_.waiting_hours
    return None


def run_llm(c: PlayerContext):
    if ss.llm_calls >= LIVE_LIMIT:
        st.warning(f"Лимит запросов к LLM в этой сессии: {LIVE_LIMIT}.")
        return None
    try:
        llm = get_llm()
    except LLMNotConfigured:
        st.error("Ключ API не добавлен.")
        return None
    ss.llm_calls += 1
    with st.spinner(f"Разбираю переписку через {llm_label()}…"):
        try:
            return analyze_one(llm, c, AS_OF)
        except Exception as e:
            st.error(f"Модель не ответила: {e}")
            return None


def page_head(title: str, sub: str | None = None):
    st.title(title, anchor=False)
    html(f'<div class="subline">{sub}</div>' if sub else '<div class="subline"></div>')


# =====================================================================
# Очередь
# =====================================================================
def select(pid):
    ss.sel = pid


def set_prio(p):
    ss.prio = p


def render_dossier(pid: str):
    c, it = ctx[pid], item_of(pid)
    row = queue.loc[queue.player_id == pid].iloc[0]
    a = it["analysis"] if it else None
    html(P.dossier_header(c, row, c.dialog["channel"] if c.dialog else None))

    stale = is_stale(pid)
    if stale:
        # старое «что сделать» уже неактуально — показываем новое сообщение игрока, а не прошлый совет
        last = next((m for m in reversed(c.dialog["messages"]) if m["from"] == "player"), c.dialog["messages"][-1])
        html(f'<div class="act"><div class="act-label">Новое сообщение, {P.dt(last["sent_at"])}. Разбора ещё нет</div>'
             f'<div class="act-text">«{P.esc(last["text"])}»</div></div>')
    if a and not stale:
        html(P.action_block(row.priority, a["next_action"]))
        if a.get("draft_reply"):
            html('<div class="draft-label">Черновик сообщения игроку</div>')
            with st.container(key="draft"):
                st.code(a["draft_reply"], language=None, wrap_lines=True)
    elif not stale:
        html('<div class="act" style="--c:#9AA3B2"><div class="act-text">Разбора пока нет</div></div>')

    t_an, t_chat, t_data = st.tabs(["Разбор", "Переписка" if c.dialog else "Переписки нет", "Цифры игрока"])
    if stale:
        a = None  # прошлый разбор относится к переписке до нового сообщения
    with t_an:
        if a:
            html(f'<div class="summary">{P.esc(a["summary"])}</div>')
        html('<div class="sec">Почему игрок в очереди</div>')
        html(P.reasons_list(row.reasons) if row.reasons else '<div class="muted">Поводов для контакта нет.</div>')
        if a and a["issues"]:
            html(f'<div class="sec">Ошибки менеджера <small>{len(a["issues"])}</small></div>')
            html(P.issues_list(a["issues"], set(it.get("unverified_evidence", []))))
        if a and a["rg_signals"]:
            html('<div class="sec">Сигналы риска со стороны игрока</div>')
            html(P.rg_list(a["rg_signals"], RG_TITLES))
        if a and a["strengths"]:
            html('<div class="sec">Что менеджер сделал хорошо</div>')
            html('<ul class="good">' + "".join(f"<li>{P.esc(s)}</li>" for s in a["strengths"]) + "</ul>")
        if a and a.get("scores"):
            html('<div class="sec">Оценка переписки</div>')
            html(P.scores_block(a["scores"]))
    with t_chat:
        if c.dialog:
            html(P.chat(c.dialog, a, RG_TITLES))
        else:
            html('<div class="muted">Переписки за период нет.</div>')
    with t_data:
        html(P.facts(c.player, c.stats))

    st.write("")
    f1, f2 = st.columns([3, 2], vertical_alignment="center")
    with f1:
        if it:
            seed = it["model"].startswith("seed")
            html(f'<div class="foot">Разбор: {"пример, размечен вручную" if seed else it["model"]}</div>')
    with f2:
        if st.button("Разобрать через LLM", icon=":material/refresh:", key=f"re_{pid}", width="stretch"):
            new = run_llm(c)
            if new:
                cache["items"][pid] = new
                save_cache(cache)
                st.rerun()


def page_queue():
    n_dlg = sum(1 for c in ctx.values() if c.dialog)
    head, f_m, f_b, f_s = st.columns([6, 2, 2, 2], vertical_alignment="bottom")
    with head:
        page_head("Очередь на сегодня",
                  f"Срез данных {P.day(AS_OF)} {AS_OF.year}, {AS_OF:%H:%M}. {len(ctx)} "
                  f"{P.plural(len(ctx), 'игрок', 'игрока', 'игроков')}, {n_dlg} "
                  f"{P.plural(n_dlg, 'переписка', 'переписки', 'переписок')}.")
    mgr = f_m.selectbox("Менеджер", ["Все менеджеры"] + sorted(queue.manager.unique()))
    brand = f_b.selectbox("Бренд", ["Все бренды"] + sorted(queue.brand.unique()))
    search = f_s.text_input("Поиск", placeholder="ID игрока, например P1010").strip().upper()

    q = queue
    if mgr != "Все менеджеры":
        q = q[q.manager == mgr]
    if brand != "Все бренды":
        q = q[q.brand == brand]

    # Вкладки приоритетов со счётчиками и тонкая полоса нагрузки под ними
    counts = q.priority.value_counts()
    active = int(sum(counts.get(p, 0) for p in ["P0", "P1", "P2"]))
    tabs = [("all", "Все активные", active, None)] + [(p, PRIO[p]["short"], int(counts.get(p, 0)), PRIO[p]["c"])
                                                     for p in PRIOS]
    with st.container(horizontal=True, key="ptabs", gap=None):
        for k, label, n, color in tabs:
            on = (ss.prio is None and k == "all") or ss.prio == k
            with st.container(key=f"seg_{k}", width="content"):
                html(P.ptab(label, n, color, on))
                st.button(f"Показать: {label}", key=f"segbtn_{k}", on_click=set_prio, args=(None if k == "all" else k,))
    html(P.loadbar([(PRIO[p]["c"], int(counts.get(p, 0))) for p in PRIOS]))

    hot = q[q.priority.isin(["P0", "P1"])]
    n_wait = sum(1 for pid in q.player_id if wait_hours(pid))
    n_rg = sum(1 for rs in hot.reasons if any(r["kind"] == "rg" or r["code"].startswith(("RG_", "WITHDRAWAL")) for r in rs))
    html(P.facts_line([
        (str(n_wait), P.plural(n_wait, "игрок ждёт ответа дольше 6 часов", "игрока ждут ответа дольше 6 часов",
                               "игроков ждут ответа дольше 6 часов")),
        (str(n_rg), P.plural(n_rg, "случай ответственной игры", "случая ответственной игры",
                             "случаев ответственной игры")),
        (P.money(hot.value_60d.sum()), "депозиты игроков P0–P1 за 60 дней"),
    ]))

    view = q[q.priority == ss.prio] if ss.prio else q[q.priority != "P3"]
    if search:
        view = q[q.player_id.str.contains(search, regex=False)]
    if ss.sel not in set(view.player_id):
        ss.sel = view.player_id.iloc[0] if len(view) else None

    st.write("")
    left, right = st.columns([5, 7], gap="medium")
    with left, st.container(height=780, key="queue", border=False):
        if not len(view):
            html('<div class="qempty">Никого не найдено.</div>')
        for p in PRIOS:
            part = view[view.priority == p]
            if not len(part):
                continue
            html(P.queue_group(p, len(part)))
            for r in part.itertuples():
                with st.container(key=f"qrow_{r.player_id}"):
                    html(P.queue_row(r, r.player_id == ss.sel, wait_hours(r.player_id), is_stale(r.player_id)))
                    st.button(f"Открыть {r.player_id}", key=f"qbtn_{r.player_id}", on_click=select, args=(r.player_id,))
    with right, st.container(key="dossier"):
        if ss.sel:
            render_dossier(ss.sel)
        else:
            html('<div class="muted">Выберите игрока.</div>')


# =====================================================================
# Команда
# =====================================================================
def page_team():
    sc = manager_scorecard(ctx, cache, queue)
    sc = sc.sort_values(["critical", "overall"], ascending=[False, True]).reset_index(drop=True)
    page_head("Команда")

    worst = {m: {k: 0 for k in ["critical", "high", "medium", "low", "clean"]} for m in sc.manager}
    for pid, c in ctx.items():
        it = item_of(pid)
        if c.dialog and it:
            sevs = [issue_severity(i["code"]) for i in it["analysis"]["issues"]]
            worst[c.player.manager][next((s for s in ["critical", "high", "medium", "low"] if s in sevs), "clean")] += 1

    # Вывод, ради которого экран существует: средняя оценка не равна риску
    top = sc.iloc[0]
    rank = sc.sort_values("overall", ascending=False).manager.tolist().index(top.manager) + 1
    if top.critical and rank <= 3:
        score = f"{top.overall:.1f}".replace(".", ",")
        html(f'<div class="load-note" style="margin-top:-8px"><b>{P.esc(top.manager)}</b>: {rank}-е место по '
             f'средней оценке ({score} из 5), но больше всех переписок с критичными ошибками: '
             f'<b>{int(top.critical)}</b>.</div>')
        st.write("")
    with st.container(key="roster"):
        html(P.legend([(SEV[k]["label"], SEV[k]["c"]) for k in ["critical", "high", "medium", "low", "clean"]]))
        html(P.roster(sc, worst))

    st.write("")
    left, right = st.columns(2, gap="medium")
    with left, st.container(key="coach"):
        html('<div class="rhead">Разговор 1:1</div>')
        mgr = st.segmented_control("Менеджер", list(sc.manager), default=sc.manager.iloc[0],
                                   label_visibility="collapsed") or sc.manager.iloc[0]
        mrow = sc.loc[sc.manager == mgr].iloc[0]
        rank_sev = {"critical": 0, "high": 1, "medium": 2, "low": 3}
        top_issues = sorted(mrow["issues"].items(), key=lambda kv: (rank_sev[issue_severity(kv[0])], -kv[1]))[:5]
        html('<div class="sec">Что обсудить</div>')
        if not top_issues:
            html('<div class="muted">Ошибок в переписках нет.</div>')
        for code, n in top_issues:
            ex = next(((pid, i) for pid, c in ctx.items() if c.player.manager == mgr
                       for i in (item_of(pid) or {}).get("analysis", {}).get("issues", []) if i["code"] == code), None)
            times = f"{n} {P.plural(n, 'раз', 'раза', 'раз')}"
            html(f'<div class="coach-item"><div class="iss-h">{P.sev_badge(issue_severity(code))}'
                 f'{P.esc(issue_title(code))}<span class="muted">{times}</span></div>'
                 + (f'<div class="iss-q">{ex[0]}: {P.esc(ex[1]["evidence"])}</div>'
                    f'<div class="iss-c">{P.esc(ex[1]["comment"])}</div>' if ex else "") + "</div>")
        good = [(pid, s) for pid, c in ctx.items() if c.player.manager == mgr
                for s in (item_of(pid) or {}).get("analysis", {}).get("strengths", [])][:5]
        if good:
            html('<div class="sec">За что похвалить</div>')
            html('<ul class="good">' + "".join(f"<li>{P.esc(s)} <span class='muted'>({pid})</span></li>"
                                               for pid, s in good) + "</ul>")

    with right, st.container(key="heat"):
        html('<div class="rhead">Где ошибаются <span>число переписок с ошибкой</span></div>')
        codes = [c for c in ISSUES if any(r["issues"].get(c) for _, r in sc.iterrows())]
        mgrs = list(sc.manager)
        z = [[sc.loc[sc.manager == m, "issues"].iloc[0].get(c, 0) for m in mgrs] for c in codes]
        ramp = INK_RAMP
        zmax = max((max(r) for r in z), default=1) or 1
        scale = [[0, "#F7F7F8"], [0.0001, ramp[1]]] + [[i / (len(ramp) - 1), col] for i, col in enumerate(ramp) if i]
        labels = [issue_title(c) for c in codes]
        fig = go.Figure(go.Heatmap(z=z, x=mgrs, y=labels, colorscale=scale, zmin=0, zmax=zmax, xgap=3, ygap=3,
                                   showscale=False, hovertemplate="%{x}, %{y}: %{z}<extra></extra>"))
        for yi, row in enumerate(z):
            for xi, v in enumerate(row):
                if v:
                    fig.add_annotation(x=mgrs[xi], y=labels[yi], text=str(v), showarrow=False,
                                       font=dict(color="#FFFFFF" if v / zmax > 0.5 else "#15171A", size=12, family=FONT))
        # цветная метка серьёзности слева от названия
        fig.update_yaxes(autorange="reversed", ticktext=[
            f'<span style="color:{SEV[issue_severity(c)]["c"]}">●</span>  {t}' for c, t in zip(codes, labels)],
            tickvals=labels)
        fig.update_xaxes(side="top", tickangle=0)
        fig.update_layout(height=max(380, 27 * len(codes) + 50), margin=dict(l=0, r=0, t=30, b=0),
                          plot_bgcolor="#FFFFFF", paper_bgcolor="#FFFFFF", font=dict(family=FONT, color="#3A3F47", size=12.5),
                          hoverlabel=dict(font=dict(family=FONT)))
        st.plotly_chart(fig, width="stretch", config={"displayModeBar": False})


# =====================================================================
# Проверить переписку
# =====================================================================
LINE_RE = re.compile(r"^\s*(?:\[?(\d{1,2}):(\d{2})\]?\s*)?(игрок|player|менеджер|manager)\s*[:\-—]\s*(.+)$", re.I)
SAMPLE = ("игрок: привет, я опять всё слил, дай фриспинов\n"
          "менеджер: держи 50 FS на Gates of Zeus, отыграешься 💪\n"
          "игрок: спасибо, а можно ещё поднять лимит на депозит?\n"
          "менеджер: конечно, сейчас подниму до $5 000, удачи!")


def parse_dialog(text: str):
    msgs = []
    for line in text.splitlines():
        m = LINE_RE.match(line)
        if m:
            who = "player" if m.group(3).lower() in ("игрок", "player") else "manager"
            ts = AS_OF.replace(hour=int(m.group(1)), minute=int(m.group(2))) if m.group(1) else None
            msgs.append({"from": who, "sent_at": ts, "text": m.group(4).strip()})
        elif line.strip() and msgs:
            msgs[-1]["text"] += " " + line.strip()
    for i, m in enumerate(msgs):  # без времени — раскладываем по 5 минут до среза
        m["sent_at"] = m["sent_at"] or AS_OF - timedelta(minutes=5 * (len(msgs) - i))
    return msgs


def page_check():
    page_head("Проверить переписку")
    left, right = st.columns([5, 6], gap="medium")
    with left, st.container(key="panel_input"):
        prof = st.selectbox("Профиль игрока", list(ctx),
                            format_func=lambda x: f"{x}, {ctx[x].player.brand} {ctx[x].player.geo}, "
                                                  f"менеджер {ctx[x].player.manager}")
        text = st.text_area("Переписка", SAMPLE, height=220,
                            help="Каждая реплика с новой строки: «игрок: …» или «менеджер: …». "
                                 "Время по желанию: «[21:40] игрок: …»")
        go_ = st.button("Разобрать переписку", type="primary", icon=":material/play_arrow:", width="stretch")
    with right, st.container(key="panel_result"):
        if go_:
            msgs = parse_dialog(text)
            if not msgs:
                st.error("Не нашёл ни одной реплики. Начните строки с «игрок:» или «менеджер:».")
            else:
                base = ctx[prof]
                dialog = {"dialog_id": "SANDBOX", "player_id": prof, "manager": base.player.manager,
                          "channel": "sandbox", "messages": msgs}
                stats = dialog_stats(dialog, AS_OF)
                sig = [s for s in base.signals if s.kind != "service"] + dialog_signals(stats)
                res = run_llm(PlayerContext(base.player, dialog, sig, stats))
                if res:
                    ss.sandbox = (res, dialog)
        if ss.get("sandbox"):
            res, dialog = ss.sandbox
            a = res["analysis"]
            sevs = [issue_severity(i["code"]) for i in a["issues"]]
            prio = next((p for s, p in [("critical", "P0"), ("high", "P1"), ("medium", "P2")] if s in sevs), "P3")
            html(f'<div class="summary">{P.esc(a["summary"])}</div>')
            html(P.action_block(prio, a["next_action"]))
            if a.get("draft_reply"):
                html('<div class="draft-label">Черновик сообщения игроку</div>')
                with st.container(key="draft"):
                    st.code(a["draft_reply"], language=None, wrap_lines=True)
            if a["issues"]:
                html(f'<div class="sec">Ошибки менеджера <small>{len(a["issues"])}</small></div>')
                html(P.issues_list(a["issues"], set(res.get("unverified_evidence", []))))
            if a["rg_signals"]:
                html('<div class="sec">Сигналы риска со стороны игрока</div>')
                html(P.rg_list(a["rg_signals"], RG_TITLES))
            if a.get("scores"):
                html('<div class="sec">Оценка переписки</div>')
                html(P.scores_block(a["scores"]))
            st.write("")
            with st.expander("Переписка и ответ модели целиком"):
                html(P.chat(dialog, a, RG_TITLES))
                st.json(res, expanded=False)
        elif not go_:
            html('<div class="muted">Здесь появится разбор.</div>')



# =====================================================================
# Каналы менеджеров
# =====================================================================
def after_sync(report, select_pid=None):
    get_ctx.clear()
    ss.cache = load_cache()
    ss.sync_report = report
    if select_pid:
        ss.sel, ss.prio = select_pid, None


def page_channels():
    managers = sorted({c.player.manager for c in ctx.values()})
    cfg = load_config(managers)
    state = load_state()
    page_head("Каналы менеджеров")

    # --- синхронизация ---
    with st.container(key="panel_sync"):
        left, right = st.columns([3, 2], gap="large", vertical_alignment="center")
        with left:
            last = state.get("runs", [None])[0] if state.get("runs") else None
            if last:
                at = datetime.fromisoformat(last["at"])
                html(f'<div class="muted">Последняя синхронизация</div><div class="sync-big">{P.dt(at)}</div>'
                     f'<div class="sync-facts"><span>Новых сообщений: <b>{last["new_messages"]}</b></span>'
                     f'<span>Изменились переписки: <b>{len(last["changed_players"])}</b></span>'
                     f'<span>Не из базы игроков: <b>{last["skipped_unknown"]}</b></span>'
                     f'<span>Ошибок: <b>{len(last["errors"])}</b></span></div>')
            else:
                html('<div class="muted">Последняя синхронизация</div><div class="sync-big">Ещё не запускалась</div>')
        with right:
            analyze = st.toggle("Сразу разбирать новые переписки через LLM",
                                value=cfg["sync"]["analyze_after_sync"] and llm_ready(), disabled=not llm_ready())
            if st.button("Синхронизировать сейчас", type="primary", icon=":material/sync:", width="stretch"):
                with st.status("Забираю сообщения из каналов…", expanded=True) as box:
                    rep = run_sync(analyze=analyze, log=box.write)
                    box.update(label=f"Готово: новых сообщений {rep['new_messages']}", state="complete")
                after_sync(rep)
                st.rerun()
        if state.get("runs"):
            with st.expander("Отчёт последней синхронизации по каналам"):
                rows = state["runs"][0]["channels"]
                st.dataframe(pd.DataFrame([{"Менеджер": r["manager"], "Канал": CHANNEL_TITLES[r["channel"]],
                                            "Получено": r["fetched"], "Новых": r["added"], "Статус": r["note"]}
                                           for r in rows]), hide_index=True, width="stretch")

    st.write("")
    # --- статусы каналов по менеджерам ---
    with st.container(key="roster"):
        head = "".join(f"<th>{CHANNEL_TITLES[ch]}</th>" for ch in CHANNELS)
        last_by_mgr = {}
        for r in (state.get("runs") or [{}])[0].get("channels", []):
            last_by_mgr[r["manager"]] = last_by_mgr.get(r["manager"], 0) + r["added"]
        rows = []
        for m in managers:
            n = sum(1 for c in ctx.values() if c.player.manager == m)
            cells = "".join(f"<td>{P.channel_chip(*channel_status(cfg, m, ch)[:1], CHANNEL_TITLES[ch], channel_status(cfg, m, ch)[1])}</td>"
                            for ch in CHANNELS)
            rows.append(f'<tr><td><div class="mgr"><span class="av">{P.esc(m[0])}</span><div>{P.esc(m)}'
                        f'<small>{n} {P.plural(n, "игрок", "игрока", "игроков")}</small></div></div></td>{cells}'
                        f'<td class="r">{last_by_mgr.get(m, "—")}</td></tr>')
        html(f'<table class="roster"><tr><th>Менеджер</th>{head}<th class="r">Новых за последний запуск</th></tr>'
             f'{"".join(rows)}</table>')

    st.write("")
    left, right = st.columns([7, 5], gap="medium")
    # --- настройки менеджера ---
    with left, st.container(key="panel_settings"):
        html('<div class="rhead">Настройки менеджера</div>')
        mgr = st.segmented_control("Менеджер", managers, default=managers[0], key="ch_mgr",
                                   label_visibility="collapsed") or managers[0]
        mc = cfg["managers"][mgr]
        with st.form(f"form_{mgr}", border=False):
            t1, t2, t3 = st.tabs(["Telegram", "WhatsApp", "Почта"])
            with t1:
                tg_on = st.toggle("Забирать переписки из Telegram", mc["telegram"]["enabled"], key=f"tg_on_{mgr}")
                tg_acc = st.text_input("Рабочий аккаунт", mc["telegram"]["account"],
                                       placeholder="@username", key=f"tg_acc_{mgr}")
            with t2:
                wa_on = st.toggle("Забирать переписки из WhatsApp", mc["whatsapp"]["enabled"], key=f"wa_on_{mgr}")
                wa_id = st.text_input("Phone number ID", mc["whatsapp"]["phone_number_id"], key=f"wa_id_{mgr}")
                wa_num = st.text_input("Номер", mc["whatsapp"]["display_number"],
                                       placeholder="+1 555 000 0000", key=f"wa_num_{mgr}")
            with t3:
                em_on = st.toggle("Забирать переписки из почты", mc["email"]["enabled"], key=f"em_on_{mgr}")
                c1, c2 = st.columns([3, 2])
                em_addr = c1.text_input("Адрес", mc["email"]["address"], placeholder="name@company.com",
                                        key=f"em_addr_{mgr}")
                em_host = c2.text_input("IMAP-сервер", mc["email"]["imap_host"], placeholder="imap.gmail.com",
                                        key=f"em_host_{mgr}")
                em_folders = st.text_input("Папки через запятую", ", ".join(mc["email"]["folders"]),
                                           key=f"em_fold_{mgr}")
            demo_on = st.toggle("Демо-канал", mc["demo"]["enabled"], key=f"demo_on_{mgr}")
            if st.form_submit_button("Сохранить настройки", type="primary"):
                mc["telegram"].update(enabled=tg_on, account=tg_acc.strip())
                mc["whatsapp"].update(enabled=wa_on, phone_number_id=wa_id.strip(), display_number=wa_num.strip())
                mc["email"].update(enabled=em_on, address=em_addr.strip(), imap_host=em_host.strip(),
                                   folders=[f.strip() for f in em_folders.split(",") if f.strip()])
                mc["demo"]["enabled"] = demo_on
                save_config(cfg)
                st.toast(f"Настройки {mgr} сохранены")
                st.rerun()
        enabled = [ch for ch in CHANNELS if mc[ch]["enabled"]]
        if enabled:
            cols = st.columns(len(enabled))
            for col, ch in zip(cols, enabled):
                if col.button(f"Проверить: {CHANNEL_TITLES[ch]}", key=f"chk_{mgr}_{ch}", width="stretch"):
                    status, note = channel_status(cfg, mgr, ch)
                    if status != "ready":
                        st.warning(note)
                    else:
                        own = [pid for pid, c in ctx.items() if c.player.manager == mgr]
                        ok, msg = make_connector(ch, mgr, cfg, own).check()
                        (st.success if ok else st.error)(msg)

    # --- тестовое сообщение ---
    with right, st.container(key="panel_test"):
        html('<div class="rhead">Тестовое сообщение</div>')
        pid = st.selectbox("Игрок", list(ctx), key="t_pid",
                           format_func=lambda x: f"{x}, {ctx[x].player.brand}, менеджер {ctx[x].player.manager}")
        c = ctx[pid]
        sender = st.segmented_control("Кто пишет", ["Игрок", "Менеджер"], default="Игрок", key="t_from") or "Игрок"
        chans = ["telegram", "whatsapp", "email"]
        channel = st.selectbox("Канал", chans, index=chans.index(c.dialog["channel"]) if c.dialog else 0,
                               format_func=lambda x: CHANNEL_TITLES[x], key="t_ch")
        text = st.text_area("Текст", key="t_text", height=100,
                            placeholder="Например: заблокируйте мне аккаунт, я проиграл деньги на аренду")
        mgr_of = c.player.manager
        demo_on = cfg["managers"][mgr_of]["demo"]["enabled"]
        if not demo_on:
            st.info(f"Демо-канал у {mgr_of} выключен.")
        if st.button("Отправить и синхронизировать", type="primary", icon=":material/send:", width="stretch",
                     disabled=not demo_on or not text.strip()):
            send_test_message(pid, mgr_of, "player" if sender == "Игрок" else "manager", text.strip(), channel,
                              AS_OF + timedelta(minutes=5))
            with st.status("Синхронизация…") as box:
                rep = run_sync(analyze=llm_ready(), log=box.write)
                box.update(label="Готово", state="complete")
            after_sync(rep, select_pid=pid)
            ss.test_done = pid
            st.rerun()
        if ss.get("test_done"):
            t = ss.test_done
            row = queue.loc[queue.player_id == t].iloc[0]
            html(f'<div class="cmd">{t} в очереди: <b>{row.priority}</b></div>')
            if st.button("Открыть игрока в очереди", icon=":material/inbox:", width="stretch"):
                ss.sel, ss.prio = t, row.priority  # показать группу, где сейчас этот игрок
                st.switch_page(pages[0])
        if st.button("Удалить тестовые сообщения", key="t_clear", type="tertiary"):
            n = clear_test_messages()
            after_sync(None)
            ss.test_done = None
            st.toast(f"Удалено тестовых сообщений: {n}")
            st.rerun()

    st.write("")
    with st.expander("Контакты игроков"):
        cts = load_contacts()
        st.dataframe(pd.DataFrame([{"Игрок": k, **v} for k, v in cts.items()]), hide_index=True, width="stretch")

# =====================================================================
# Правила
# =====================================================================
def page_rules():
    page_head("Правила оценки")
    groups = [("critical", "P0", "P0"), ("high", "P1", "P1"), ("medium", "P2", "P2"), ("low", "P3", "P3")]
    for sev, prio, note in groups:
        with st.container(key=f"panel_{sev}"):
            html(f'<div class="rhead" style="--c:{SEV[sev]["c"]}"><i></i>{SEV[sev]["label"]} <span>{note}</span></div>')
            html("".join(P.rule_row(t, code, w) for code, (s, t, w) in ISSUES.items() if s == sev))
        st.write("")
    with st.container(key="panel_rg"):
        html('<div class="rhead" style="--c:#E8743B"><i></i>Сигналы риска со стороны игрока</div>')
        html("".join(P.rule_row(RG_TITLES[k], k, v) for k, v in RG_SIGNALS.items()))
    st.write("")
    left, right = st.columns(2, gap="medium")
    with left, st.container(key="panel_scores"):
        html('<div class="rhead">Как оцениваем переписку <span>от 1 до 5</span></div>')
        html("".join(P.rule_row(P.CRITERIA_RU[k], k, v) for k, v in SCORE_CRITERIA.items()))

    with right, st.container(key="panel_thr"):
        html('<div class="rhead">Пороги сигналов по цифрам</div>')
        rows = "".join(f'<div class="fact"><span>{THRESHOLD_LABELS.get(k, k)}</span>'
                       f'<b>{"–".join(map(str, v)) if isinstance(v, tuple) else v}</b></div>'
                       for k, v in THRESHOLDS.items())
        html(f'<div>{rows}</div>')


# =====================================================================
# Навигация и сайдбар
# =====================================================================
pages = [
    st.Page(page_queue, title="Очередь", icon=":material/inbox:", url_path="queue", default=True),
    st.Page(page_team, title="Команда", icon=":material/groups:", url_path="team"),
    st.Page(page_check, title="Проверить переписку", icon=":material/rate_review:", url_path="check"),
    st.Page(page_channels, title="Каналы менеджеров", icon=":material/hub:", url_path="channels"),
    st.Page(page_rules, title="Правила оценки", icon=":material/rule:", url_path="rules"),
]
nav = st.navigation(pages, position="hidden")

with st.sidebar:
    html('<div class="brand"><div class="brand-mark">V</div>'
         '<div><div class="brand-name">VIP Player Intelligence</div>'
         '<div class="brand-sub">Разбор VIP-переписок</div></div></div>')
    for pg in pages:
        st.page_link(pg)

nav.run()

with st.sidebar:
    models = cache.get("meta", {}).get("models", [])
    seed = any(m.startswith("seed") for m in models)
    pending = sum(1 for pid, c in ctx.items() if item_of(pid) is None or is_stale(pid))
    _last = load_state().get("last_run")
    sync_txt = P.dt(datetime.fromisoformat(_last)) if _last else "ещё не запускалась"
    key_ok = llm_ready()
    if seed:
        who = "<b>пример, размечен вручную</b>"
    else:
        who = f"<b>{'<br>'.join(m.split(':', 1)[-1] for m in models) or 'ещё никто'}</b>"
        if pending:
            who += f"<br><span class='warn'>Ждут разбора: {pending}</span>"
    model = (f"<b>{llm_label().split(':', 1)[-1]}</b><br>запросов: {ss.llm_calls} из {LIVE_LIMIT}"
             if key_ok else "<span class='warn'>ключ API не добавлен</span>")
    html(f'<div class="sb-status">'
         f'<div class="sb-row"><span>Последнее сообщение в данных</span><b>{P.day(AS_OF)} {AS_OF.year}, {AS_OF:%H:%M}</b></div>'
         f'<div class="sb-row"><span>Кто разобрал переписки</span>{who}</div>'
         f'<div class="sb-row"><span>Синхронизация каналов</span><b>{sync_txt}</b></div>'
         f'<div class="sb-row"><span>LLM</span>{model}</div></div>')
    if seed or pending:
        if st.button("Разобрать всех через LLM", type="primary", icon=":material/auto_awesome:",
                     width="stretch", disabled=not key_ok, key="bulk_llm"):
            from vip.analyze import run as run_analysis
            bar = st.progress(0.0, text="Отправляю переписки в LLM…")
            try:
                run_analysis(progress=lambda i, n, pid: bar.progress(i / n, text=f"Разобрано {i} из {n}"))
                ss.cache = load_cache()
                st.rerun()
            except Exception as e:
                st.error(f"Разбор не удался: {e}")
