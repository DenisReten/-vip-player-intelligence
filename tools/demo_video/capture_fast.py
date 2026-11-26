"""
Кадры для динамичного ролика: только интерфейс, больше игроков и действий.
Координаты всех видимых строк очереди пишутся в каждый кадр — курсор всегда знает, куда кликать.
"""
import json
import sys
from pathlib import Path

from playwright.sync_api import sync_playwright

VIEW = {"width": 1600, "height": 900}
SCALE = 2


def capture_fast(url: str, out: Path, executable: str | None = None) -> dict:
    out.mkdir(parents=True, exist_ok=True)
    shots: dict[str, dict] = {}
    info: dict = {}

    with sync_playwright() as p:
        b = p.chromium.launch(executable_path=executable, args=["--no-sandbox"]) if executable else p.chromium.launch()
        pg = b.new_page(viewport=VIEW, device_scale_factor=SCALE)

        def bb(loc):
            if not loc.count():
                return None
            r = loc.first.bounding_box()
            return [r["x"], r["y"], r["width"], r["height"]] if r else None

        def css(sel, nth=0):
            loc = pg.locator(sel)
            return bb(loc.nth(nth)) if loc.count() > nth else None

        def role(r, name):
            return bb(pg.get_by_role(r, name=name))

        def rows():
            """Строки очереди, которые сейчас видны внутри списка."""
            q = css(".st-key-queue")
            out_ = {}
            if not q:
                return out_
            for loc in pg.locator('[class*="st-key-qrow_"]').all():
                cls = loc.get_attribute("class") or ""
                pid = next((c.split("_", 1)[1] for c in cls.split() if c.startswith("st-key-qrow_")), None)
                r = loc.bounding_box()
                if pid and r and r["y"] >= q[1] and r["y"] + r["height"] <= q[1] + q[3] and r["height"] > 20:
                    out_[f"row_{pid}"] = [r["x"], r["y"], r["width"], r["height"]]
            return out_

        def settle(ms=2200):
            pg.wait_for_load_state("networkidle")
            pg.wait_for_timeout(ms)

        def shot(name, **t):
            pg.screenshot(path=str(out / f"{name}.jpg"), type="jpeg", quality=92)
            data = {k: v for k, v in t.items() if v}
            if pg.locator(".st-key-queue").count():
                data.update(rows())
            for nm in ("Очередь", "Команда", "Проверить переписку", "Каналы менеджеров", "Правила оценки"):
                v = role("link", nm)
                if v:
                    data[f"nav_{nm}"] = v
            data["status"] = css(".sb-status")
            shots[name] = data
            print("кадр:", name, file=sys.stderr)

        def top():
            pg.evaluate("document.querySelector('[data-testid=stMain]').scrollTo(0, 0)")
            pg.wait_for_timeout(400)

        def scroll_to(sel, block="center"):
            pg.locator(sel).first.evaluate(f"e => e.scrollIntoView({{block: '{block}'}})")
            pg.wait_for_timeout(600)

        def row_click(pid):
            pg.locator(f".st-key-qbtn_{pid} button").click(force=True)
            settle()

        def dossier(**extra):
            return dict(act=css(".act"), dh=css(".dh"), draft=css(".st-key-draft"),
                        tab_chat=role("tab", "Переписка"), tab_facts=role("tab", "Цифры игрока"),
                        tab_an=role("tab", "Разбор"), **extra)

        # ---------- очередь
        pg.goto(url, wait_until="networkidle")
        settle(5000)
        info["p0"] = pg.locator(".st-key-seg_P0 .ptab b").inner_text()
        info["status"] = pg.locator(".sb-status").inner_text()
        segs = {f"seg_{k}": css(f".st-key-seg_{k}") for k in ("all", "P0", "P1", "P2", "P3")}
        shot("q_all", tabs=css(".st-key-ptabs"), facts=css(".facts-line"), queue=css(".st-key-queue"),
             mgr=css('[data-testid=stSelectbox]'), **segs, **dossier())
        pg.locator(".st-key-segbtn_P1 button").click(force=True)
        settle()
        shot("q_p1", queue=css(".st-key-queue"), **segs, **dossier())
        pg.locator(".st-key-segbtn_P0 button").click(force=True)
        settle()
        shot("q_crit", queue=css(".st-key-queue"), **segs, **dossier())
        row_click("P1010")
        shot("q_p1010", **dossier())
        pg.get_by_role("tab", name="Переписка").click()
        pg.wait_for_timeout(1000)
        scroll_to(".chat", "start")
        shot("q_p1010_chat", chat=css(".chat"), flag1=css(".bub.flag", 0), flag2=css(".bub.flag", 1),
             flag3=css(".bub.flag", 2))
        top()
        pg.get_by_role("tab", name="Разбор").click()
        pg.wait_for_timeout(600)
        row_click("P1003")
        shot("q_p1003", **dossier())
        pg.get_by_role("tab", name="Цифры игрока").click()
        pg.wait_for_timeout(800)
        scroll_to(".facts", "center")
        shot("q_p1003_facts", facts_tab=css(".facts"))
        top()
        pg.get_by_role("tab", name="Разбор").click()
        pg.wait_for_timeout(600)
        for pid in ("P1005", "P1032", "P1023", "P1033"):
            row_click(pid)
            shot(f"q_{pid.lower()}", seg_all=css(".st-key-seg_all"), **dossier())
        # прокручиваем список ниже — к остальным критичным
        pg.locator(".st-key-queue").evaluate("e => e.scrollTop = 330")
        pg.wait_for_timeout(700)
        shot("q_p1033s", **dossier())
        for pid in ("P1040", "P1020"):
            row_click(pid)
            shot(f"q_{pid.lower()}", seg_all=css(".st-key-seg_all"), **dossier())
        pg.locator(".st-key-segbtn_all button").click(force=True)
        settle()
        row_click("P1009")
        shot("q_p1009", mgr=css('[data-testid=stSelectbox]'), **dossier())
        sel = pg.locator('[data-testid=stSelectbox]').first
        r = sel.bounding_box()
        pg.mouse.click(r["x"] + r["width"] / 2, r["y"] + r["height"] - 18)
        pg.wait_for_timeout(600)
        pg.keyboard.type("Максим")
        pg.keyboard.press("Enter")
        settle()
        shot("q_maxim", queue=css(".st-key-queue"), **dossier())

        # ---------- команда
        pg.get_by_role("link", name="Команда").click()
        settle(4000)
        shot("team", roster=css(".st-key-roster"), note=css(".load-note"), crit_col=css(".roster th", 3))
        scroll_to(".st-key-coach", "start")
        shot("team_coach", coach=css(".st-key-coach"), heat=css(".st-key-heat"),
             opt_alina=bb(pg.locator(".st-key-coach").get_by_text("Алина", exact=True)))
        pg.locator(".st-key-coach").get_by_text("Алина", exact=True).first.click()
        settle()
        scroll_to(".st-key-coach", "start")
        shot("team_alina", coach=css(".st-key-coach"), heat=css(".st-key-heat"), item=css(".coach-item"))

        # ---------- каналы
        pg.get_by_role("link", name="Каналы менеджеров").click()
        settle(4000)
        shot("ch", sync=role("button", "Синхронизировать сейчас"), sync_panel=css(".st-key-panel_sync"),
             roster=css(".st-key-roster"))
        pg.get_by_role("button", name="Синхронизировать сейчас").click()
        settle(6000)
        shot("ch_synced", sync_panel=css(".st-key-panel_sync"), roster=css(".st-key-roster"))
        scroll_to(".st-key-panel_test", "center")
        s = pg.locator(".st-key-panel_test [data-testid=stSelectbox]").first.bounding_box()
        pg.mouse.click(s["x"] + s["width"] / 2, s["y"] + s["height"] - 18)
        pg.wait_for_timeout(600)
        pg.keyboard.type("P1045")
        pg.keyboard.press("Enter")
        pg.wait_for_timeout(1200)
        ta = pg.locator(".st-key-panel_test textarea")
        ta.fill("Здравствуйте. Заблокируйте мне аккаунт, пожалуйста, я проиграл деньги на аренду")
        ta.press("Control+Enter")
        pg.wait_for_timeout(1200)
        shot("ch_test", panel=css(".st-key-panel_test"), text=css(".st-key-panel_test textarea"),
             send=role("button", "Отправить и синхронизировать"))
        pg.get_by_role("button", name="Отправить и синхронизировать").click()
        pg.wait_for_selector("text=Открыть игрока в очереди", timeout=180000)
        settle(1500)
        scroll_to(".st-key-panel_test", "center")
        shot("ch_test_sent", panel=css(".st-key-panel_test"), open=role("button", "Открыть игрока в очереди"))
        pg.get_by_role("button", name="Открыть игрока в очереди").click()
        settle(4000)
        top()
        info["after_prio"] = pg.locator(".dh .pill").first.inner_text() if pg.locator(".dh .pill").count() else ""
        shot("q_after", **dossier())

        # ---------- живая проверка переписки
        pg.get_by_role("link", name="Проверить переписку").click()
        settle(3500)
        shot("check", btn=role("button", "Разобрать переписку"), text=css("textarea"),
             result=css(".st-key-panel_result"))
        pg.get_by_role("button", name="Разобрать переписку").click()
        try:
            pg.wait_for_selector(".st-key-panel_result .summary", timeout=120000)
            settle(1500)
            info["live_llm"] = True
            shot("check_result", result=css(".st-key-panel_result"), act=css(".st-key-panel_result .act"),
                 iss=css(".st-key-panel_result .iss"))
        except Exception:
            info["live_llm"] = False

        # ---------- правила и финал
        pg.get_by_role("link", name="Правила оценки").click()
        settle(3500)
        shot("rules", panel=css(".st-key-panel_critical"))
        pg.get_by_role("link", name="Очередь").click()
        settle(4000)
        shot("q_end", tabs=css(".st-key-ptabs"), **dossier())
        b.close()

    meta = {"view": VIEW, "scale": SCALE, "shots": shots, "info": info}
    (out / "shots.json").write_text(json.dumps(meta, ensure_ascii=False, indent=1), encoding="utf-8")
    return meta


if __name__ == "__main__":
    capture_fast(sys.argv[1], Path(sys.argv[2]), sys.argv[3] if len(sys.argv) > 3 else None)
