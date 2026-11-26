"""
Визуальный стиль приложения: спокойный рабочий инструмент, где главное — текст и приоритет.

Палитра (дублируется в .streamlit/config.toml):
  Ink      #15171A — основной текст, главные кнопки, выбор
  Graphite #3A3F47 — второстепенный текст
  Slate    #646A73 — подписи
  Mist     #9AA0A8 — служебный текст
  Line     #E6E8EB — линии и рамки
  Wash     #F7F7F8 — боковая панель, подложки

Цвет используется только для приоритетов и состояний и всегда стоит рядом с текстом:
  P0 #E5484D · P1 #F76B15 · P2 #F5A524 · P3 #30A46C (для текста — более тёмные варианты).

Шрифт один — Golos Text, цифры моноширинные (tabular-nums), чтобы суммы и счётчики стояли ровно.
"""

PRIO = {
    "P0": {"c": "#E5484D", "ink": "#CD2B31", "tint": "#FFF0F0", "label": "Критично сегодня", "short": "Критично"},
    "P1": {"c": "#F76B15", "ink": "#BD4B00", "tint": "#FFF1E7", "label": "В течение дня", "short": "Сегодня"},
    "P2": {"c": "#F5A524", "ink": "#946200", "tint": "#FFF8E6", "label": "На этой неделе", "short": "На неделе"},
    "P3": {"c": "#30A46C", "ink": "#18794E", "tint": "#EAF7F0", "label": "Наблюдать", "short": "Наблюдать"},
}
SEV = {
    "critical": {"c": "#E5484D", "ink": "#CD2B31", "tint": "#FFF0F0", "label": "Критично"},
    "high": {"c": "#F76B15", "ink": "#BD4B00", "tint": "#FFF1E7", "label": "Высокая"},
    "medium": {"c": "#F5A524", "ink": "#946200", "tint": "#FFF8E6", "label": "Средняя"},
    "low": {"c": "#A4AAB2", "ink": "#646A73", "tint": "#F1F2F4", "label": "Низкая"},
    "clean": {"c": "#30A46C", "ink": "#18794E", "tint": "#EAF7F0", "label": "Без ошибок"},
}
FONT = "Golos Text, sans-serif"
INK_RAMP = ["#EDEEF0", "#D9DCE0", "#BCC1C7", "#959BA3", "#6B717A", "#454A52", "#15171A"]

CSS = """
<style>
/* ---------- каркас ---------- */
html, body, [class*="st-"] { -webkit-font-smoothing: antialiased; }
[data-testid="stMainBlockContainer"] { padding: 2rem 2.75rem 3rem; max-width: 1560px; }
[data-testid="stHeader"] { background: transparent; }
.stAppDeployButton { display: none; }
h1 { font-size: 1.75rem !important; font-weight: 650 !important; letter-spacing: -0.022em; color: #15171A !important;
     line-height: 1.2 !important; padding: 0 !important; }
.subline { color: #646A73; font-size: 14.5px; margin: 6px 0 20px; line-height: 1.5; }
.sec { font-weight: 600; font-size: 14.5px; color: #15171A; margin: 26px 0 8px; letter-spacing: -0.005em; }
.sec small { font-weight: 500; color: #9AA0A8; font-size: 13px; margin-left: 6px; }
.muted { color: #646A73; font-size: 14px; line-height: 1.55; }
.num, .money { font-variant-numeric: tabular-nums; }

/* ---------- боковая панель ---------- */
.brand { display: flex; gap: 11px; align-items: center; padding: 4px 4px 20px; }
.brand-mark { width: 30px; height: 30px; border-radius: 8px; background: #15171A; color: #FFFFFF; display: flex;
              align-items: center; justify-content: center; font-weight: 700; font-size: 15px; flex: none; }
.brand-name { font-weight: 650; font-size: 15px; color: #15171A; letter-spacing: -0.012em; line-height: 1.2; }
.brand-sub { font-size: 12.5px; color: #8A9099; margin-top: 2px; }
[data-testid="stSidebar"] [data-testid="stPageLink"] a { border-radius: 7px; padding: 5px 10px; }
.sb-status { margin-top: 22px; border-top: 1px solid #E6E8EB; padding-top: 4px; font-size: 13.5px; color: #3A3F47;
             line-height: 1.45; }
.sb-row { padding: 10px 4px; border-bottom: 1px solid #EDEEF0; }
.sb-row:last-child { border-bottom: none; }
.sb-row > span { display: block; font-size: 12px; color: #8A9099; margin-bottom: 2px; }
.sb-row b { font-weight: 600; color: #15171A; }
.sb-status .warn { color: #946200; }

/* ---------- вкладки приоритетов и полоса нагрузки ---------- */
.st-key-ptabs { gap: 28px !important; margin-bottom: 2px; }
[class*="st-key-seg_"] { position: relative; gap: 0 !important; }
.ptab { display: flex; align-items: center; gap: 8px; height: 42px; font-size: 14.5px; color: #646A73;
        border-bottom: 2px solid transparent; margin-bottom: -1px; white-space: nowrap; transition: color .12s; }
.ptab i { width: 8px; height: 8px; border-radius: 50%; background: var(--c); display: inline-block; }
.ptab b { font-weight: 600; color: #3A3F47; font-variant-numeric: tabular-nums; }
.ptab.on { color: #15171A; font-weight: 500; border-bottom-color: #15171A; }
.ptab.on b { color: #15171A; }
[class*="st-key-seg_"]:hover .ptab { color: #15171A; }
.loadbar { display: flex; gap: 3px; height: 4px; margin: 0; }
.loadbar i { display: block; height: 100%; border-radius: 3px; background: var(--c); }
.facts-line { display: flex; flex-wrap: wrap; gap: 6px 32px; margin: 14px 0 6px; font-size: 14px; color: #646A73; }
.facts-line b { color: #15171A; font-weight: 600; font-variant-numeric: tabular-nums; margin-right: 4px; }

/* ---------- кликабельные строки: невидимая кнопка поверх ---------- */
[class*="st-key-qbtn_"], [class*="st-key-segbtn_"] { position: absolute !important; inset: 0; z-index: 3;
                                                    margin: 0 !important; width: 100% !important; }
[class*="st-key-qbtn_"] .stButton, [class*="st-key-segbtn_"] .stButton { height: 100%; }
[class*="st-key-qbtn_"] button, [class*="st-key-segbtn_"] button {
    position: absolute; inset: 0; width: 100%; height: 100%; min-height: 0; opacity: 0; cursor: pointer; }
[class*="st-key-qrow_"]:has(button:focus-visible) .qrow,
[class*="st-key-seg_"]:has(button:focus-visible) .ptab { outline: 2px solid #15171A; outline-offset: -2px; }

/* ---------- очередь ---------- */
.st-key-queue { background: #FFFFFF; border: 1px solid #E6E8EB; border-radius: 10px; padding: 0 0 6px; }
.st-key-queue [data-testid="stVerticalBlock"] { gap: 0 !important; }
[data-testid="stLayoutWrapper"]:has(> .st-key-queue) { position: sticky; top: 16px; }
[class*="st-key-qrow_"] { position: relative; }
.qgroup { display: flex; align-items: center; gap: 8px; padding: 16px 18px 8px; font-size: 13px; font-weight: 600;
          color: #3A3F47; }
.qgroup i { width: 8px; height: 8px; border-radius: 50%; background: var(--c); display: inline-block; }
.qgroup span { color: #9AA0A8; font-weight: 500; }
.qrow { position: relative; padding: 12px 18px 13px 34px; border-top: 1px solid #F0F1F3; }
.qrow .dot { position: absolute; left: 16px; top: 18px; width: 8px; height: 8px; border-radius: 50%; background: var(--c); }
[class*="st-key-qrow_"]:hover .qrow { background: #FAFAFB; }
.qrow.sel, [class*="st-key-qrow_"]:hover .qrow.sel { background: #F2F3F5; }
.qrow.sel::before { content: ""; position: absolute; left: 0; top: 0; bottom: 0; width: 3px; background: #15171A; }
.qtop { display: flex; align-items: baseline; flex-wrap: wrap; gap: 2px 10px; font-size: 13px; color: #8A9099; }
.qtop .pid { font-weight: 600; color: #15171A; font-size: 14px; font-variant-numeric: tabular-nums; }
.qtop .wait { margin-left: auto; color: var(--ink); font-weight: 600; white-space: nowrap; }
.qtop span, .qmeta span { white-space: nowrap; }
.qwhy { font-size: 15px; font-weight: 500; color: #15171A; margin: 3px 0 5px; line-height: 1.38; }
.qmeta { display: flex; flex-wrap: wrap; gap: 2px 14px; font-size: 12.5px; color: #8A9099; }
.qmeta .money { margin-left: auto; color: #3A3F47; font-variant-numeric: tabular-nums; }
.qmeta .stale { color: #15171A; font-weight: 600; }
.qempty { padding: 40px 24px; color: #646A73; font-size: 14px; text-align: center; }

/* ---------- карточка игрока ---------- */
.st-key-dossier { padding: 2px 6px 0 14px; }
.dh { display: flex; justify-content: space-between; gap: 16px; align-items: flex-start; }
.dh-id { font-size: 28px; font-weight: 650; color: #15171A; letter-spacing: -0.025em; line-height: 1.1;
         font-variant-numeric: tabular-nums; }
.dh-who { color: #646A73; font-size: 14px; margin-top: 7px; }
.dh-who b { color: #15171A; font-weight: 600; }
.chips { display: flex; flex-wrap: wrap; gap: 6px; justify-content: flex-end; }
.pill { display: inline-flex; align-items: center; gap: 7px; padding: 4px 10px; border-radius: 6px; font-size: 13px;
        font-weight: 600; background: var(--tint); color: var(--ink); white-space: nowrap; }
.pill i { width: 7px; height: 7px; border-radius: 50%; background: var(--c); display: inline-block; }
.tag { display: inline-block; padding: 3px 9px; border-radius: 6px; background: #FFFFFF; color: #3A3F47;
       font-size: 12.5px; border: 1px solid #E3E5E8; white-space: nowrap; }
.tag.warn { color: #946200; border-color: #F3DEA6; background: #FFF8E6; }
.tag.alert { color: #CD2B31; border-color: #F6C9CA; background: #FFF0F0; }

.act { margin: 22px 0 6px; padding: 16px 20px 16px; border-radius: 10px; background: #F7F7F8; }
.act-label { font-size: 13px; color: #646A73; margin-bottom: 6px; }
.act-text { font-size: 17px; font-weight: 600; color: #15171A; line-height: 1.42; letter-spacing: -0.008em; }
.act-facts { display: flex; flex-wrap: wrap; gap: 6px 26px; margin-top: 10px; font-size: 13.5px; color: #646A73; }
.act-facts b { color: #15171A; font-weight: 600; }
.draft-label { font-size: 13px; color: #646A73; margin: 18px 0 6px; }
.st-key-draft pre { background: #F1F2F4 !important; border-radius: 14px 14px 4px 14px !important;
                    padding: 14px 46px 14px 16px !important; border: none !important; }
.st-key-draft code { font-family: "Golos Text", sans-serif !important; font-size: 15px !important;
                     color: #15171A !important; line-height: 1.55 !important; white-space: pre-wrap !important; }
.foot { color: #9AA0A8; font-size: 12.5px; }

.summary { font-size: 15.5px; line-height: 1.6; color: #15171A; margin: 8px 0 4px; max-width: 72ch; }
.rs { list-style: none; margin: 0; padding: 0; }
.rs li { display: flex; gap: 12px; padding: 9px 0; border-bottom: 1px solid #F0F1F3; font-size: 14.5px; line-height: 1.45;
         color: #15171A; }
.rs li:last-child { border-bottom: none; }
.rs .d { flex: none; width: 8px; height: 8px; border-radius: 50%; margin-top: 7px; background: var(--c); }
.rs .src { margin-left: auto; flex: none; color: #9AA0A8; font-size: 12.5px; padding-left: 14px; }

.iss { padding: 14px 0 16px; border-bottom: 1px solid #F0F1F3; }
.iss:last-child { border-bottom: none; }
.iss-h { display: flex; align-items: center; flex-wrap: wrap; gap: 10px; font-weight: 600; font-size: 15px; color: #15171A; }
.sev { font-size: 12px; font-weight: 600; padding: 2px 8px; border-radius: 5px; background: var(--tint); color: var(--ink); }
.iss-q { margin: 10px 0 8px; padding: 9px 14px; border-left: 2px solid #CDD1D6; background: #F8F9FA;
         border-radius: 0 8px 8px 0; font-size: 14.5px; color: #2A2E35; line-height: 1.5; }
.iss-c { font-size: 14px; color: #646A73; line-height: 1.5; }
.unv { color: #BD4B00; font-size: 12px; font-weight: 500; }
.good { margin: 0; padding-left: 18px; font-size: 14.5px; line-height: 1.65; color: #15171A; }

.sc { display: grid; grid-template-columns: minmax(0, 1fr) auto 34px; row-gap: 10px; column-gap: 16px;
      align-items: center; font-size: 14.5px; max-width: 430px; }
.dots { display: inline-flex; gap: 5px; }
.dots i { width: 10px; height: 10px; border-radius: 50%; background: #E1E3E6; display: inline-block; }
.dots i.on { background: #15171A; }
.sc .v { color: #646A73; font-variant-numeric: tabular-nums; font-size: 13px; text-align: right; }

.chat { display: flex; flex-direction: column; gap: 10px; padding: 8px 0 4px; }
.day { align-self: center; font-size: 12px; color: #9AA0A8; padding: 6px 0 0; }
.bub { max-width: 78%; padding: 9px 14px 10px; border-radius: 14px; font-size: 15px; line-height: 1.5; color: #15171A; }
.bub.pl { align-self: flex-start; background: #FFFFFF; border: 1px solid #E3E5E8; border-bottom-left-radius: 4px; }
.bub.mg { align-self: flex-end; background: #F1F2F4; border: 1px solid #F1F2F4; border-bottom-right-radius: 4px; }
.bub.flag { border-color: var(--c); }
.bub .who { font-size: 12px; color: #8A9099; margin-bottom: 3px; }
.bub .tags { margin-top: 8px; display: flex; flex-wrap: wrap; gap: 6px; }

.facts { display: grid; grid-template-columns: minmax(0, 1fr); max-width: 560px; }
.fact { display: flex; justify-content: space-between; gap: 12px; padding: 9px 0; border-bottom: 1px solid #F0F1F3; font-size: 14.5px; }
.fact > span { color: #646A73; }
.fact b { font-weight: 600; font-variant-numeric: tabular-nums; text-align: right; color: #15171A; }
.fact b small { font-weight: 400; color: #9AA0A8; margin-left: 8px; }

/* ---------- панели ---------- */
.st-key-roster, .st-key-coach, .st-key-heat, [class*="st-key-panel_"] {
    background: #FFFFFF; border: 1px solid #E6E8EB; border-radius: 10px; padding: 18px 22px; }
.rhead { display: flex; align-items: center; gap: 10px; font-weight: 600; font-size: 15.5px; color: #15171A;
         margin: 2px 0 8px; letter-spacing: -0.008em; }
.rhead i { width: 9px; height: 9px; border-radius: 50%; background: var(--c); display: inline-block; }
.rhead span { font-weight: 400; color: #8A9099; font-size: 13.5px; }

/* ---------- команда ---------- */
.roster { width: 100%; border-collapse: collapse !important; font-size: 14.5px; border: none !important; margin: 0; }
.roster th, .roster td { border: none !important; background: transparent !important; }
.roster th { text-align: left; font-weight: 500; color: #8A9099; font-size: 12.5px; padding: 4px 12px 10px !important;
             border-bottom: 1px solid #E6E8EB !important; line-height: 1.3; vertical-align: bottom; }
.roster td { padding: 13px 12px !important; border-bottom: 1px solid #F0F1F3 !important; vertical-align: middle; color: #15171A; }
.roster tr:last-child td { border-bottom: none !important; }
.roster td:first-child { min-width: 200px; }
.roster tr:hover td { background: #FAFAFB !important; }
.roster .r { text-align: right; font-variant-numeric: tabular-nums; }
.mgr { display: flex; align-items: center; gap: 12px; }
.av { width: 34px; height: 34px; border-radius: 50%; background: #EEF0F2; color: #3A3F47; display: inline-flex;
      align-items: center; justify-content: center; font-weight: 600; font-size: 14px; flex: none; }
.mgr small { display: block; color: #8A9099; font-size: 12.5px; margin-top: 1px; white-space: nowrap; }
.score { display: flex; align-items: center; gap: 10px; }
.score b { font-variant-numeric: tabular-nums; min-width: 30px; font-weight: 600; }
.bar { display: flex; gap: 2px; height: 8px; width: 170px; }
.bar i { display: block; height: 100%; border-radius: 3px; background: var(--c); }
.legend { display: flex; flex-wrap: wrap; gap: 16px; font-size: 12.5px; color: #646A73; margin: 0 0 8px; }
.legend i { width: 8px; height: 8px; border-radius: 50%; display: inline-block; margin-right: 6px; background: var(--c); }
.crit { color: #CD2B31; font-weight: 600; }
.zero { color: #C4C8CE; }
.coach-item { padding: 13px 0 15px; border-bottom: 1px solid #F0F1F3; }
.coach-item:last-child { border-bottom: none; }

/* ---------- каналы ---------- */
.ch { display: inline-flex; align-items: center; gap: 7px; font-size: 14px; color: #15171A; white-space: nowrap; }
.ch i { width: 8px; height: 8px; border-radius: 50%; display: inline-block; }
.ch.ready i { background: #30A46C; }
.ch.missing { color: #946200; } .ch.missing i { background: #F5A524; }
.ch.off { color: #9AA0A8; } .ch.off i { background: #D3D7DC; }
.sync-big { font-size: 24px; font-weight: 650; color: #15171A; line-height: 1.2; letter-spacing: -0.02em; }
.sync-facts { display: flex; flex-wrap: wrap; gap: 6px 28px; margin-top: 10px; font-size: 14px; color: #646A73; }
.sync-facts b { color: #15171A; font-weight: 600; }
.cmd { font-size: 14px; color: #3A3F47; margin-top: 10px; }

/* ---------- правила ---------- */
.rule { display: grid; grid-template-columns: 250px minmax(0, 1fr); gap: 20px; padding: 12px 0; border-bottom: 1px solid #F0F1F3;
        font-size: 14.5px; }
.rule:last-child { border-bottom: none; }
.rule b { font-weight: 600; color: #15171A; display: block; }
.rule code { font-size: 12px; color: #9AA0A8; background: none; padding: 0; }
.rule p { margin: 0; color: #3A3F47; line-height: 1.55; }

/* ---------- элементы Streamlit ---------- */
[data-baseweb="tab-list"] { gap: 22px; }
[data-baseweb="tab"] { font-size: 14.5px; font-weight: 500; }
.stButton button p { font-weight: 500; }
[data-testid="stExpander"] details { border-radius: 10px; }

@media (max-width: 1180px) {
  [data-testid="stHorizontalBlock"]:has(.st-key-queue) { flex-wrap: wrap; }
  [data-testid="stHorizontalBlock"]:has(.st-key-queue) > [data-testid="stColumn"] { width: 100% !important; flex: 1 1 100% !important; }
  [data-testid="stLayoutWrapper"]:has(> .st-key-queue) { position: static; max-height: 460px; }
  .st-key-queue { max-height: 460px; }
  .st-key-dossier { padding: 0; }
}
@media (max-width: 1100px) {
  [data-testid="stMainBlockContainer"] { padding: 1.4rem 1rem 2rem; }
  .rule { grid-template-columns: 1fr; gap: 4px; }
  .st-key-ptabs { gap: 16px !important; }
}
@media (prefers-reduced-motion: reduce) { * { transition: none !important; } }
</style>
"""
