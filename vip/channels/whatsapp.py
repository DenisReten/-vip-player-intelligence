"""
WhatsApp: WhatsApp Business Platform (Cloud API) от Meta.

Как это работает:
1. Вебхук-сервер (vip/channels/whatsapp_webhook.py) принимает события от Meta
   и складывает их как есть в whatsapp_inbox.jsonl.
2. При синхронизации конектор читает новые строки, берёт события номера
   этого менеджера (phone_number_id из настроек) и привязывает их к игроку
   по номеру телефона из contacts.csv.

Что нужно:
- номер менеджера подключён к WhatsApp Business Platform, в настройках указан его Phone number ID;
- вебхук доступен из интернета по HTTPS (WA_VERIFY_TOKEN, WA_APP_SECRET в секретах).

Ограничение: входящие сообщения игрока приходят всегда. Исходящие сообщения менеджера
видны, только если он пишет через API (CRM, общий инбокс) или номер работает в режиме
совместного использования с приложением WhatsApp Business и подписан на эхо-события.
Формат эхо-событий стоит сверить на своём аккаунте — парсер ниже обрабатывает его
по тем же полям, что и входящие.
"""
import json
from datetime import datetime, timezone
from pathlib import Path

from ..store import Message, store_dir
from .base import Fetched
from .contacts import norm


def inbox_path() -> Path:
    return store_dir() / "whatsapp_inbox.jsonl"


def _text(m: dict) -> str:
    t = m.get("type")
    if t == "text":
        return (m.get("text") or {}).get("body", "")
    if t in ("image", "video", "document"):
        cap = (m.get(t) or {}).get("caption")
        return f"[{t}] {cap}" if cap else f"[{t}]"
    if t == "button":
        return (m.get("button") or {}).get("text", "")
    if t == "interactive":
        i = m.get("interactive") or {}
        return (i.get("button_reply") or i.get("list_reply") or {}).get("title", "[interactive]")
    return f"[{t}]" if t else ""


def parse_webhook(payload: dict) -> list[dict]:
    """Событие вебхука Cloud API → список сообщений {phone_number_id, wa_id, id, sent_at, text, sender}."""
    out = []
    for entry in payload.get("entry", []):
        for ch in entry.get("changes", []):
            v = ch.get("value", {}) or {}
            pnid = (v.get("metadata") or {}).get("phone_number_id", "")
            echo = "echo" in (ch.get("field") or "")
            for m in (v.get("messages") or []) + (v.get("message_echoes") or []):
                is_echo = echo or m in (v.get("message_echoes") or [])
                text = _text(m)
                if not text:
                    continue
                ts = datetime.fromtimestamp(int(m.get("timestamp", 0)), tz=timezone.utc).replace(tzinfo=None)
                out.append({"phone_number_id": pnid, "wa_id": norm("whatsapp", m.get("to") if is_echo else m.get("from")),
                            "id": m.get("id"), "sent_at": ts, "text": text,
                            "sender": "manager" if is_echo else "player"})
    return out


class WhatsAppConnector:
    channel = "whatsapp"

    def __init__(self, manager: str, cfg: dict, players: dict[str, str]):
        self.manager, self.cfg = manager, cfg
        self.by_phone = {phone: pid for pid, phone in players.items()}

    def fetch(self, cursor: str | None) -> Fetched:
        res = Fetched(cursor=cursor or "0")
        if not inbox_path().exists():
            return res
        lines = inbox_path().read_text(encoding="utf-8").splitlines()
        start = int(cursor or 0)
        for line in lines[start:]:
            if not line.strip():
                continue
            for ev in parse_webhook(json.loads(line).get("payload", {})):
                if ev["phone_number_id"] != self.cfg.get("phone_number_id"):
                    continue
                pid = self.by_phone.get(ev["wa_id"])
                if not pid:
                    res.skipped_unknown += 1
                    continue
                res.messages.append(Message(
                    uid=f"wa:{ev['id']}", source="whatsapp", channel="whatsapp", manager=self.manager, player_id=pid,
                    sender=ev["sender"], sent_at=ev["sent_at"], text=ev["text"], contact=ev["wa_id"]))
        res.cursor = str(len(lines))
        return res

    def check(self) -> tuple[bool, str]:
        if not self.cfg.get("phone_number_id"):
            return False, "Не указан Phone number ID"
        if not inbox_path().exists():
            return False, "Вебхук ещё не получил ни одного события. Проверьте, что сервер вебхука запущен"
        n = sum(1 for line in inbox_path().read_text(encoding="utf-8").splitlines()
                for ev in parse_webhook(json.loads(line).get("payload", {}))
                if ev["phone_number_id"] == self.cfg["phone_number_id"])
        return True, f"События вебхука приходят, сообщений этого номера: {n}"
