"""
Съёмка кадров для демо-видео: проходит по приложению как пользователь
и сохраняет скриншоты состояний + координаты элементов (для курсора и камеры).

Запускается из make_video.py на отдельной копии данных, ваши data/ не меняются.
"""
import json
import sys
from pathlib import Path

from playwright.sync_api import sync_playwright

VIEW = {"width": 1600, "height": 900}
SCALE = 2  # скриншоты в 2x: камера может приближать без потери резкости


def box(page, selector, nth=0):
    loc = page.locator(selector)
    if loc.count() <= nth:
        return None
    b = loc.nth(nth).bounding_box()
    return [round(b["x"], 1), round(b["y"], 1), round(b["width"], 1), round(b["height"], 1)] if b else None


def role_box(page, role, name):
    loc = page.get_by_role(role, name=name)
    if not loc.count():
        return None
    b = loc.first.bounding_box()
    return [b["x"], b["y"], b["width"], b["height"]] if b else None


def capture(url: str, out: Path, executable: str | None = None) -> dict:
    out.mkdir(parents=True, exist_ok=True)
    shots: dict[str, dict] = {}

    with sync_playwright() as p:
        b = p.chromium.launch(executable_path=executable, args=["--no-sandbox"]) if executable else p.chromium.launch()
        pg = b.new_page(viewport=VIEW, device_scale_factor=SCALE)

        def settle(ms=2500):
            pg.wait_for_load_state("networkidle")
            pg.wait_for_timeout(ms)

        def shot(name, **targets):
            pg.screenshot(path=str(out / f"{name}.jpg"), type="jpeg", quality=92)
            shots[name] = {k: v for k, v in targets.items() if v}
            print("кадр:", name, file=sys.stderr)

        def top():
            pg.evaluate("document.querySelector('[data-testid=stMain]').scrollTo(0, 0)")
            pg.wait_for_timeout(500)

        def scroll_to(selector, block="center"):
            pg.locator(selector).first.evaluate(f"e => e.scrollIntoView({{block: '{block}'}})")
            pg.wait_for_timeout(700)

        def nav(name):
            return role_box(pg, "link", name)

        # --- Очередь ---
        pg.goto(url, wait_until="networkidle")
        settle(5000)
        shot("q_all", tabs=box(pg, ".st-key-ptabs"), tab_p0=box(pg, ".st-key-seg_P0"), facts=box(pg, ".facts-line"),
             queue=box(pg, ".st-key-queue"), dossier=box(pg, ".st-key-dossier"), act=box(pg, ".act"),
             status=box(pg, ".sb-status"))
        pg.locator(".st-key-segbtn_P0 button").click(force=True)
        settle()
        shot("q_crit", queue=box(pg, ".st-key-queue"), row_P1010=box(pg, ".st-key-qrow_P1010"),
             row_P1032=box(pg, ".st-key-qrow_P1032"), row_P1023=box(pg, ".st-key-qrow_P1023"))
        pg.locator(".st-key-qbtn_P1010 button").click(force=True)
        settle()
        shot("q_p1010", dh=box(pg, ".dh"), act=box(pg, ".act"), draft=box(pg, ".st-key-draft"),
             tab_chat=role_box(pg, "tab", "Переписка"), row_P1032=box(pg, ".st-key-qrow_P1032"))
        scroll_to(".iss")
        shot("q_p1010_issues", iss=box(pg, ".iss"), reasons=box(pg, ".rs"))
        top()
        pg.get_by_role("tab", name="Переписка").click()
        pg.wait_for_timeout(1200)
        scroll_to(".chat", "start")
        shot("q_p1010_chat", chat=box(pg, ".chat"), flag1=box(pg, ".bub.flag", 0), flag2=box(pg, ".bub.flag", 1),
             flag3=box(pg, ".bub.flag", 2))
        top()
        pg.locator(".st-key-qbtn_P1032 button").click(force=True)
        settle()
        shot("q_p1032", act=box(pg, ".act"), dh=box(pg, ".dh"), row_P1023=box(pg, ".st-key-qrow_P1023"))
        pg.locator(".st-key-qbtn_P1023 button").click(force=True)
        settle()
        shot("q_p1023", act=box(pg, ".act"), dh=box(pg, ".dh"), tab_all=box(pg, ".st-key-seg_all"))
        pg.locator(".st-key-segbtn_all button").click(force=True)
        settle()
        pg.locator(".st-key-qbtn_P1009 button").click(force=True)
        settle()
        shot("q_p1009", act=box(pg, ".act"), dh=box(pg, ".dh"), row=box(pg, ".st-key-qrow_P1009"),
             nav_team=nav("Команда"))

        # --- Команда ---
        pg.get_by_role("link", name="Команда").click()
        settle(4500)
        shot("team", roster=box(pg, ".st-key-roster"), note=box(pg, ".load-note"), row1=box(pg, ".roster tr", 1))
        scroll_to(".st-key-coach", "start")
        shot("team_coach", coach=box(pg, ".st-key-coach"), heat=box(pg, ".st-key-heat"),
             item=box(pg, ".coach-item"), nav_ch=nav("Каналы менеджеров"))

        # --- Каналы ---
        pg.get_by_role("link", name="Каналы менеджеров").click()
        settle(4500)
        shot("ch", sync=role_box(pg, "button", "Синхронизировать сейчас"), sync_panel=box(pg, ".st-key-panel_sync"),
             roster=box(pg, ".st-key-roster"))
        pg.get_by_role("button", name="Синхронизировать сейчас").click()
        settle(6000)
        shot("ch_synced", sync_panel=box(pg, ".st-key-panel_sync"), roster=box(pg, ".st-key-roster"))
        scroll_to(".st-key-panel_test", "center")
        sel = pg.locator(".st-key-panel_test [data-testid=stSelectbox]").first
        sb = sel.bounding_box()
        pg.mouse.click(sb["x"] + sb["width"] / 2, sb["y"] + sb["height"] - 18)
        pg.wait_for_timeout(600)
        pg.keyboard.type("P1045")
        pg.keyboard.press("Enter")
        pg.wait_for_timeout(1500)
        pg.locator(".st-key-panel_test textarea").fill("Здравствуйте. Заблокируйте мне аккаунт, пожалуйста, "
                                                      "я проиграл деньги на аренду")
        pg.locator(".st-key-panel_test textarea").press("Control+Enter")
        pg.wait_for_timeout(1500)
        shot("ch_test", panel=box(pg, ".st-key-panel_test"), text=box(pg, ".st-key-panel_test textarea"),
             send=role_box(pg, "button", "Отправить и синхронизировать"))
        pg.get_by_role("button", name="Отправить и синхронизировать").click()
        settle(8000)
        scroll_to(".st-key-panel_test", "center")
        shot("ch_test_sent", panel=box(pg, ".st-key-panel_test"),
             open=role_box(pg, "button", "Открыть игрока в очереди"))
        pg.get_by_role("button", name="Открыть игрока в очереди").click()
        settle(5000)
        top()
        shot("q_after", act=box(pg, ".act"), dh=box(pg, ".dh"), queue=box(pg, ".st-key-queue"),
             row=box(pg, ".st-key-qrow_P1045"), nav_rules=nav("Правила оценки"))

        # --- Правила ---
        pg.get_by_role("link", name="Правила оценки").click()
        settle(4000)
        shot("rules", panel=box(pg, ".st-key-panel_critical"))
        b.close()

    meta = {"view": VIEW, "scale": SCALE, "shots": shots}
    (out / "shots.json").write_text(json.dumps(meta, ensure_ascii=False, indent=1), encoding="utf-8")
    return meta


if __name__ == "__main__":
    capture(sys.argv[1] if len(sys.argv) > 1 else "http://localhost:8501", Path(sys.argv[2] if len(sys.argv) > 2 else "frames"),
            sys.argv[3] if len(sys.argv) > 3 else None)
