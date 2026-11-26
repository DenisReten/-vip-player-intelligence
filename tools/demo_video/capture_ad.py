"""
Кадры для рекламного ролика: те же экраны, но в 3× разрешении — крупные планы остаются чёткими.
Без запросов к LLM: живые сцены (новое сообщение, проверка переписки) берутся из capture_fast.py.
"""
import json
import sys
from pathlib import Path

from playwright.sync_api import sync_playwright

VIEW = {"width": 1600, "height": 900}
SCALE = 3


def capture_ad(url: str, out: Path, executable: str | None = None) -> dict:
    out.mkdir(parents=True, exist_ok=True)
    shots: dict[str, dict] = {}

    with sync_playwright() as p:
        b = p.chromium.launch(executable_path=executable, args=["--no-sandbox"]) if executable else p.chromium.launch()
        pg = b.new_page(viewport=VIEW, device_scale_factor=SCALE)

        def box(loc):
            r = loc.bounding_box() if loc.count() else None
            return [r["x"], r["y"], r["width"], r["height"]] if r else None

        def css(sel, nth=0):
            loc = pg.locator(sel)
            return box(loc.nth(nth)) if loc.count() > nth else None

        def settle(ms=2200):
            pg.wait_for_load_state("networkidle")
            pg.wait_for_timeout(ms)

        def visible(sel, prefix):
            res = {}
            for i, loc in enumerate(pg.locator(sel).all()):
                r = loc.bounding_box()
                if r and r["y"] > 0 and r["y"] + r["height"] < VIEW["height"]:
                    res[f"{prefix}{i}"] = [r["x"], r["y"], r["width"], r["height"]]
            return res

        def rows():
            q = css(".st-key-queue")
            res = {}
            if not q:
                return res
            for loc in pg.locator('[class*="st-key-qrow_"]').all():
                cls = loc.get_attribute("class") or ""
                pid = next((c.split("_", 1)[1] for c in cls.split() if c.startswith("st-key-qrow_")), None)
                r = loc.bounding_box()
                if pid and r and r["y"] >= q[1] and r["y"] + r["height"] <= q[1] + q[3] and r["height"] > 20:
                    res[f"row_{pid}"] = [r["x"], r["y"], r["width"], r["height"]]
            return res

        def shot(name, **t):
            pg.screenshot(path=str(out / f"{name}.jpg"), type="jpeg", quality=92)
            data = {k: v for k, v in t.items() if v}
            data.update(rows())
            data["brand"] = css(".brand")
            data["sidebar"] = css('[data-testid=stSidebar]')
            shots[name] = data
            print("кадр:", name, file=sys.stderr)

        def top():
            pg.evaluate("document.querySelector('[data-testid=stMain]').scrollTo(0, 0)")
            pg.wait_for_timeout(400)

        def tab(name):
            pg.get_by_role("tab", name=name).click()
            pg.wait_for_timeout(900)

        def dossier():
            return dict(act=css(".act"), dh=css(".dh"), draft=css(".st-key-draft"), queue=css(".st-key-queue"),
                        tabs=css(".st-key-ptabs"), loadbar=css(".loadbar"), facts=css(".facts-line"),
                        **{f"seg_{k}": css(f".st-key-seg_{k}") for k in ("all", "P0", "P1", "P2", "P3")})

        def open_player(pid):
            pg.locator(f".st-key-qbtn_{pid} button").click(force=True)
            settle()

        def chat_shot(pid):
            tab("Переписка")
            pg.locator(".bub.flag").first.evaluate("e => e.scrollIntoView({block: 'center'})")
            pg.wait_for_timeout(700)
            shot(f"chat_{pid.lower()}", **visible(".bub", "bub"), **visible(".bub.flag", "flag"))
            top()
            tab("Разбор")

        pg.goto(url, wait_until="networkidle")
        settle(5000)
        shot("q_all", **dossier())
        pg.locator(".st-key-segbtn_P0 button").click(force=True)
        settle()
        shot("q_crit", **dossier())
        open_player("P1010")
        shot("q_p1010", **dossier())
        chat_shot("P1010")
        for pid in ("P1003", "P1005", "P1032", "P1023", "P1033"):
            open_player(pid)
            shot(f"q_{pid.lower()}", **dossier())
            if pid in ("P1003", "P1005"):
                chat_shot(pid)
        pg.locator(".st-key-queue").evaluate("e => e.scrollTop = 330")
        pg.wait_for_timeout(700)
        for pid in ("P1040", "P1020"):
            open_player(pid)
            shot(f"q_{pid.lower()}", **dossier())
            chat_shot(pid)

        pg.get_by_role("link", name="Команда").click()
        settle(4000)
        shot("team", roster=css(".st-key-roster"), crit_col=css(".roster th", 3))
        pg.locator(".st-key-coach").first.evaluate("e => e.scrollIntoView({block: 'start'})")
        pg.wait_for_timeout(600)
        pg.locator(".st-key-coach").get_by_text("Алина", exact=True).first.click()
        settle()
        pg.locator(".st-key-coach").first.evaluate("e => e.scrollIntoView({block: 'start'})")
        pg.wait_for_timeout(600)
        shot("team_alina", coach=css(".st-key-coach"), heat=css(".st-key-heat"), item=css(".coach-item"))

        pg.get_by_role("link", name="Каналы менеджеров").click()
        settle(4000)
        pg.get_by_role("button", name="Синхронизировать сейчас").click()
        settle(6000)
        shot("ch_synced", sync_panel=css(".st-key-panel_sync"), roster=css(".st-key-roster"))

        pg.get_by_role("link", name="Очередь").click()
        settle(4000)
        shot("q_end", **dossier())
        b.close()

    meta = {"view": VIEW, "scale": SCALE, "shots": shots}
    (out / "shots.json").write_text(json.dumps(meta, ensure_ascii=False, indent=1), encoding="utf-8")
    return meta


if __name__ == "__main__":
    capture_ad(sys.argv[1], Path(sys.argv[2]), sys.argv[3] if len(sys.argv) > 3 else None)
