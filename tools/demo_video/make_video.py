"""
Демо-видео в одну команду:

    python tools/demo_video/make_video.py              # → demo.mp4 в корне проекта

Что происходит:
1. Приложение запускается на копии данных (ваши data/analysis.json и data/store не меняются).
2. capture.py проходит по приложению как пользователь и снимает кадры.
3. render_fast.py собирает динамичный ролик ~3 минуты только по интерфейсу (по умолчанию),
   или render.py — версию с титрами и схемой (--style explainer).

Если в кадре ещё ручная разметка (LLM не запускался), в углу видео будет пометка «Черновик».
Нужно: pip install playwright fonttools brotli && playwright install chromium, плюс ffmpeg.
"""
import argparse
import json
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import time
import urllib.request
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(ROOT))


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def wait_up(url: str, timeout=60):
    t0 = time.time()
    while time.time() - t0 < timeout:
        try:
            urllib.request.urlopen(url + "/_stcore/health", timeout=2)
            return
        except Exception:
            time.sleep(1)
    raise RuntimeError("приложение не запустилось")


def quality_numbers(env: dict) -> dict | None:
    """Цифры eval — только если разбор сделан моделью, а не ручной разметкой."""
    cache = json.loads(Path(env["VIP_ANALYSIS_JSON"]).read_text(encoding="utf-8"))
    if any(m.startswith("seed") for m in cache.get("meta", {}).get("models", [])):
        return None
    out = subprocess.run([sys.executable, "-m", "eval.run_eval"], cwd=ROOT, env=env, capture_output=True, text=True).stdout
    crit = next((ln.split(":")[1].strip() for ln in out.splitlines() if ln.startswith("Recall критичных")), None)
    fa = next((ln.split(":")[1].split(" ")[1] for ln in out.splitlines() if ln.startswith("Ложные тревоги")), None)
    return {"crit": crit, "fa": fa} if crit and fa else None


def main():
    ap = argparse.ArgumentParser(description="Собрать демо-видео")
    ap.add_argument("--out", default=str(ROOT / "demo.mp4"))
    ap.add_argument("--chrome", help="путь к Chrome/Chromium, если не установлен playwright install chromium")
    ap.add_argument("--style", choices=["fast", "explainer"], default="fast",
                    help="fast — динамичный ролик только по интерфейсу (~3 мин); explainer — с титрами и схемой (~4,5 мин)")
    a = ap.parse_args()

    work = Path(tempfile.mkdtemp(prefix="vip_demo_"))
    env = dict(os.environ, VIP_STORE_DIR=str(work / "store"), VIP_ANALYSIS_JSON=str(work / "analysis.json"))
    shutil.copy(ROOT / "data" / "analysis.json", work / "analysis.json")
    cache = json.loads((work / "analysis.json").read_text(encoding="utf-8"))
    draft = any(m.startswith("seed") for m in cache.get("meta", {}).get("models", []))

    port = free_port()
    url = f"http://localhost:{port}"
    app = subprocess.Popen([sys.executable, "-m", "streamlit", "run", "app.py", "--server.port", str(port),
                            "--server.headless", "true"], cwd=ROOT, env=env,
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        wait_up(url)
        print("Снимаю кадры…")
        if a.style == "fast":
            from capture_fast import capture_fast
            capture_fast(url, work / "frames", a.chrome)
        else:
            from capture import capture
            capture(url, work / "frames", a.chrome)
    finally:
        app.terminate()

    print("Собираю видео…")
    if a.style == "fast":
        from render_fast import render_fast
        render_fast(work / "frames", Path(a.out), draft=draft)
    else:
        from render import render
        render(work / "frames", Path(a.out), quality=quality_numbers(env), draft=draft)
    shutil.rmtree(work, ignore_errors=True)
    print(f"Готово: {a.out}" + ("  (черновик: в кадре ручная разметка)" if draft else ""))


if __name__ == "__main__":
    main()
