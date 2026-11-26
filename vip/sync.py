"""
Синхронизация: забрать новые сообщения из каналов всех менеджеров и,
по желанию, сразу разобрать изменившиеся переписки через LLM.

    python -m vip.sync                       # один проход
    python -m vip.sync --analyze             # + LLM-разбор только изменившихся игроков
    python -m vip.sync --watch 15 --analyze  # повторять каждые 15 минут

Для продакшена тот же вызов ставится в cron / systemd timer / планировщик задач.
"""
import argparse
import json
import time
from datetime import datetime

from .channels import CHANNELS, channel_status, load_config, make_connector
from .channels.contacts import load_contacts
from .data import load_players
from .store import MessageStore, store_dir


def state_path():
    return store_dir() / "sync_state.json"


def load_state() -> dict:
    p = state_path()
    return json.loads(p.read_text(encoding="utf-8")) if p.exists() else {"cursors": {}, "runs": []}


def save_state(state: dict) -> None:
    state_path().parent.mkdir(parents=True, exist_ok=True)
    state_path().write_text(json.dumps(state, ensure_ascii=False, indent=1), encoding="utf-8")


def run_sync(analyze: bool = False, log=print) -> dict:
    players = load_players()
    managers = sorted(players.manager.unique())
    own = {m: players.loc[players.manager == m, "player_id"].tolist() for m in managers}
    cfg = load_config(managers)
    contacts = load_contacts()
    store = MessageStore()
    state = load_state()
    report = {"at": datetime.now().isoformat(timespec="seconds"), "channels": [], "new_messages": 0,
              "changed_players": [], "skipped_unknown": 0, "errors": [], "analysis": None}
    changed: set[str] = set()

    for mgr in managers:
        for ch in CHANNELS:
            status, note = channel_status(cfg, mgr, ch)
            if status == "off":
                continue
            row = {"manager": mgr, "channel": ch, "fetched": 0, "added": 0, "note": note}
            if status != "ready":
                row["note"] = f"пропущен: {note.lower()}"
                report["channels"].append(row)
                continue
            key = f"{mgr}:{ch}"
            try:
                res = make_connector(ch, mgr, cfg, own[mgr], contacts).fetch(state["cursors"].get(key))
            except Exception as e:  # один сломанный канал не должен останавливать остальные
                row["note"] = f"ошибка: {e}"
                report["errors"].append(f"{mgr}, {ch}: {e}")
                report["channels"].append(row)
                log(f"{mgr} · {ch}: ошибка {e}")
                continue
            for m in res.messages:
                if store.add(m):
                    row["added"] += 1
                    changed.add(m.player_id)
            row["fetched"] = len(res.messages)
            row["note"] = "ок"
            report["skipped_unknown"] += res.skipped_unknown
            state["cursors"][key] = res.cursor
            report["channels"].append(row)
            log(f"{mgr} · {ch}: получено {row['fetched']}, новых {row['added']}")

    store.save()
    report["new_messages"] = sum(r["added"] for r in report["channels"])
    report["changed_players"] = sorted(changed)
    log(f"Новых сообщений: {report['new_messages']}, изменились переписки игроков: {len(changed)}")

    if analyze and changed:
        from .analyze import run
        from .llm import LLMNotConfigured
        try:
            r = run(only=sorted(changed)).get("run", {})
            report["analysis"] = (f"разобраны через LLM: {r.get('done', 0)}"
                                  + (f", ошибок: {r['errors']}" if r.get("errors") else "")
                                  + (f", без изменений: {len(changed) - r['todo']}" if len(changed) > r.get("todo", 0) else ""))
        except LLMNotConfigured as e:
            report["analysis"] = f"LLM не подключён ({e}), разбор не запускался"
        log(report["analysis"])

    state["last_run"] = report["at"]
    state["runs"] = [report] + state.get("runs", [])[:19]
    save_state(state)
    return report


def main():
    try:
        from dotenv import load_dotenv
        load_dotenv()
    except ImportError:
        pass
    ap = argparse.ArgumentParser(description="Синхронизация каналов менеджеров")
    ap.add_argument("--analyze", action="store_true", help="сразу разобрать изменившиеся переписки через LLM")
    ap.add_argument("--watch", type=int, metavar="МИНУТ", help="повторять каждые N минут")
    a = ap.parse_args()
    while True:
        run_sync(analyze=a.analyze)
        if not a.watch:
            break
        time.sleep(a.watch * 60)


if __name__ == "__main__":
    main()
