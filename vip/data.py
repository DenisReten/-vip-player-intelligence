"""Загрузка исходных данных."""
import json
import os
from datetime import datetime
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parent.parent
DATA_DIR = ROOT / "data"
PLAYERS_CSV = DATA_DIR / "players.csv"
DIALOGS_JSON = DATA_DIR / "dialogs.json"
# путь к кешу разбора можно переопределить (например, для записи демо-видео на копии данных)
ANALYSIS_JSON = Path(os.getenv("VIP_ANALYSIS_JSON", DATA_DIR / "analysis.json"))


def load_players(path: Path = PLAYERS_CSV) -> pd.DataFrame:
    df = pd.read_csv(path, dtype={"player_id": str})
    for col in ["vip_since", "last_deposit_at", "last_withdrawal_at", "last_login_at", "birthday"]:
        df[col] = pd.to_datetime(df[col], errors="coerce")
    return df


def dialogs_source() -> dict:
    """Откуда сейчас берутся переписки: хранилище синхронизации или исходный файл."""
    from .store import MessageStore
    store = MessageStore()
    if len(store):
        return {"kind": "store", "messages": len(store), "path": str(store.path)}
    return {"kind": "file", "path": str(DIALOGS_JSON)}


def load_dialogs(path: Path = DIALOGS_JSON) -> tuple[list[dict], datetime]:
    """Возвращает список диалогов и момент среза.

    Если синхронизация уже запускалась, переписки собираются из хранилища
    сообщений (все каналы всех менеджеров). Иначе — из исходного dialogs.json.

    Срез = время последнего сообщения: от него считаем, сколько игрок ждёт
    ответа. Так результат воспроизводим и не зависит от дня запуска демо.
    """
    from .channels.config import load_config
    from .store import MessageStore
    store = MessageStore()
    if len(store):
        dialogs = store.dialogs(window_days=load_config()["sync"]["window_days"])
    else:
        dialogs = json.loads(Path(path).read_text(encoding="utf-8"))["dialogs"]
        for d in dialogs:
            for m in d["messages"]:
                m["sent_at"] = datetime.fromisoformat(m["sent_at"])
    last_ts = max(m["sent_at"] for d in dialogs for m in d["messages"])
    return dialogs, last_ts


def dialogs_by_player(dialogs: list[dict]) -> dict[str, dict]:
    return {d["player_id"]: d for d in dialogs}
