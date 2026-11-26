"""
Хранилище сообщений из всех каналов.

Все конекторы (Telegram, WhatsApp, почта, демо) складывают сюда сообщения
в одном формате. Из хранилища собираются переписки в том же виде, что и
dialogs.json, — поэтому сигналы, LLM-разбор и интерфейс ничего не знают
о том, откуда пришло сообщение.

MVP хранит всё в JSONL-файле; для продакшена тот же интерфейс ложится на Postgres.
"""
import json
import os
from dataclasses import asdict, dataclass
from datetime import datetime, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def store_dir() -> Path:
    """Папку можно переопределить переменной VIP_STORE_DIR (используется в тестах)."""
    return Path(os.getenv("VIP_STORE_DIR", ROOT / "data" / "store"))


@dataclass
class Message:
    uid: str                 # уникальный ключ "<источник>:<внешний id>" — защита от дублей
    source: str              # demo | telegram | whatsapp | email
    channel: str             # канал, в котором шла переписка: telegram | whatsapp | email
    manager: str             # чей аккаунт
    player_id: str
    sender: str              # player | manager
    sent_at: datetime
    text: str
    dialog_id: str | None = None
    contact: str | None = None

    def to_json(self) -> str:
        d = asdict(self)
        d["sent_at"] = self.sent_at.isoformat()
        return json.dumps(d, ensure_ascii=False)

    @classmethod
    def from_json(cls, line: str) -> "Message":
        d = json.loads(line)
        d["sent_at"] = datetime.fromisoformat(d["sent_at"])
        return cls(**d)


class MessageStore:
    def __init__(self, path: Path | None = None):
        self.path = path or store_dir() / "messages.jsonl"
        self.items: dict[str, Message] = {}
        if self.path.exists():
            for line in self.path.read_text(encoding="utf-8").splitlines():
                if line.strip():
                    m = Message.from_json(line)
                    self.items[m.uid] = m

    def __len__(self) -> int:
        return len(self.items)

    def add(self, m: Message) -> bool:
        """True — сообщение новое; False — уже было (повторная синхронизация безопасна)."""
        if m.uid in self.items:
            return False
        self.items[m.uid] = m
        return True

    def save(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        lines = sorted(self.items.values(), key=lambda m: (m.player_id, m.sent_at, m.uid))
        self.path.write_text("\n".join(m.to_json() for m in lines) + "\n", encoding="utf-8")

    def last_message_at(self) -> datetime | None:
        return max((m.sent_at for m in self.items.values()), default=None)

    def dialogs(self, window_days: int | None = None) -> list[dict]:
        """Собирает переписки по игрокам в формате dialogs.json.

        window_days — сколько последних дней переписки отдавать в анализ
        (старые сообщения остаются в хранилище, но не раздувают промпт).
        """
        last = self.last_message_at()
        since = last - timedelta(days=window_days) if last and window_days else None
        by_player: dict[str, list[Message]] = {}
        for m in self.items.values():
            if since and m.sent_at < since:
                continue
            by_player.setdefault(m.player_id, []).append(m)
        out = []
        for pid, msgs in sorted(by_player.items()):
            msgs.sort(key=lambda m: (m.sent_at, m.uid))
            channels = sorted({m.channel for m in msgs})
            out.append({
                "dialog_id": next((m.dialog_id for m in msgs if m.dialog_id), f"L-{pid}"),
                "player_id": pid,
                "manager": msgs[-1].manager,
                "channel": msgs[-1].channel,
                "channels": channels,
                "messages": [{"from": m.sender, "sent_at": m.sent_at, "text": m.text, "channel": m.channel}
                             for m in msgs],
            })
        return out
