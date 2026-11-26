"""
Демо-канал: показывает работу автоматики без реальных аккаунтов.

Источник 1 — data/dialogs.json (выгрузка из тестового задания).
Источник 2 — тестовые сообщения, которые можно «прислать» со страницы «Каналы»:
они попадают в demo_inbox.jsonl и при следующей синхронизации ведут себя
ровно как сообщения из настоящего мессенджера.
"""
import json
import uuid
from datetime import datetime
from pathlib import Path

from ..store import Message, store_dir
from .base import Fetched

ROOT = Path(__file__).resolve().parent.parent.parent
DIALOGS_JSON = ROOT / "data" / "dialogs.json"


def inbox_path() -> Path:
    return store_dir() / "demo_inbox.jsonl"


def send_test_message(player_id: str, manager: str, sender: str, text: str, channel: str, at: datetime) -> dict:
    """Положить тестовое сообщение во «входящие» демо-канала."""
    item = {"id": uuid.uuid4().hex[:12], "player_id": player_id, "manager": manager, "sender": sender,
            "text": text, "channel": channel, "sent_at": at.isoformat(timespec="seconds")}
    inbox_path().parent.mkdir(parents=True, exist_ok=True)
    with inbox_path().open("a", encoding="utf-8") as f:
        f.write(json.dumps(item, ensure_ascii=False) + "\n")
    return item


class DemoConnector:
    channel = "demo"

    def __init__(self, manager: str, dialogs_path: Path = DIALOGS_JSON):
        self.manager = manager
        self.dialogs_path = dialogs_path

    def fetch(self, cursor: str | None) -> Fetched:
        out = []
        raw = json.loads(self.dialogs_path.read_text(encoding="utf-8"))
        for d in raw["dialogs"]:
            if d["manager"] != self.manager:
                continue
            for i, m in enumerate(d["messages"]):
                out.append(Message(
                    uid=f"demo:{d['dialog_id']}:{i}", source="demo", channel=d["channel"], manager=self.manager,
                    player_id=d["player_id"], sender=m["from"], sent_at=datetime.fromisoformat(m["sent_at"]),
                    text=m["text"], dialog_id=d["dialog_id"]))
        if inbox_path().exists():
            for line in inbox_path().read_text(encoding="utf-8").splitlines():
                if not line.strip():
                    continue
                t = json.loads(line)
                if t["manager"] != self.manager:
                    continue
                out.append(Message(
                    uid=f"demo:test:{t['id']}", source="demo", channel=t["channel"], manager=self.manager,
                    player_id=t["player_id"], sender=t["sender"], sent_at=datetime.fromisoformat(t["sent_at"]),
                    text=t["text"]))
        # хранилище само отбрасывает уже известные сообщения, курсор не нужен
        return Fetched(out, cursor=None)

    def check(self) -> tuple[bool, str]:
        n = sum(1 for _ in inbox_path().open(encoding="utf-8")) if inbox_path().exists() else 0
        return True, f"Демо-данные из dialogs.json, тестовых сообщений: {n}"


def clear_test_messages() -> int:
    """Удалить тестовые сообщения из входящих демо-канала и из хранилища. Возвращает, сколько удалено."""
    from ..store import MessageStore
    if inbox_path().exists():
        inbox_path().unlink()
    store = MessageStore()
    test_ids = [uid for uid in store.items if uid.startswith("demo:test:")]
    for uid in test_ids:
        del store.items[uid]
    if test_ids:
        store.save()
    return len(test_ids)
