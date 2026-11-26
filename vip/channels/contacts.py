"""
Контакты игроков в мессенджерах: по ним сообщение из канала привязывается к player_id.

В MVP — data/contacts.csv (синтетика). В продакшене те же поля приходят из CRM.
Сообщения от контактов, которых нет в базе, не сохраняются: инструмент не читает
посторонние чаты менеджера.
"""
import re
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parent.parent.parent
CONTACTS_CSV = ROOT / "data" / "contacts.csv"


def norm(channel: str, value) -> str:
    if value is None or (isinstance(value, float) and pd.isna(value)):
        return ""
    v = str(value).strip()
    if channel == "telegram":
        return v.lower().lstrip("@")
    if channel == "whatsapp":
        return re.sub(r"\D", "", v)
    if channel == "email":
        return v.lower()
    return v


def load_contacts(path: Path = CONTACTS_CSV) -> dict[str, dict[str, str]]:
    """{player_id: {"telegram": ..., "whatsapp": ..., "email": ...}} — значения нормализованы."""
    if not path.exists():
        return {}
    df = pd.read_csv(path, dtype=str)
    return {r.player_id: {ch: norm(ch, getattr(r, ch, None)) for ch in ("telegram", "whatsapp", "email")}
            for r in df.itertuples()}


def players_for(channel: str, player_ids: list[str], contacts: dict) -> dict[str, str]:
    """Контакты указанных игроков в одном канале: {player_id: контакт}."""
    return {pid: contacts[pid][channel] for pid in player_ids if contacts.get(pid, {}).get(channel)}
