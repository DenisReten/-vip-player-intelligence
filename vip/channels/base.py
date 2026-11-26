"""Общий интерфейс конекторов."""
from dataclasses import dataclass, field
from typing import Protocol

from ..store import Message


@dataclass
class Fetched:
    messages: list[Message] = field(default_factory=list)
    cursor: str | None = None      # с какого места продолжить в следующий раз
    skipped_unknown: int = 0       # сообщений от контактов, которых нет в базе игроков


class Connector(Protocol):
    channel: str

    def fetch(self, cursor: str | None) -> Fetched:
        """Забрать новые сообщения начиная с cursor."""

    def check(self) -> tuple[bool, str]:
        """Проверить подключение: (успех, текст для интерфейса)."""
