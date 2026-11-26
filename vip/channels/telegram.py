"""
Telegram: чтение рабочего аккаунта менеджера через официальный API (MTProto, библиотека Telethon).

Что нужно:
1. Один раз на компанию — приложение на my.telegram.org → TG_API_ID и TG_API_HASH.
2. Один раз на менеджера — вход в его рабочий аккаунт:
       python -m vip.channels.telegram login
   Команда спросит телефон и код из Telegram и выведет строку сессии.
   Её кладём в секрет с именем из настроек (по умолчанию TG_SESSION_<ИМЯ>).

Что делает конектор:
- открывает только чаты с игроками из базы (контакт @username или числовой id из contacts.csv);
- забирает текстовые сообщения после курсора (дата последней синхронизации);
- ничего не отправляет и не помечает прочитанным.

Важно: строка сессии даёт полный доступ к аккаунту — храним только в секретах,
подключаем с согласия менеджера и по политике компании. Альтернатива без сессии —
Telegram Business с подключённым ботом (бот получает сообщения бизнес-чатов),
но для этого у менеджера должен быть Telegram Premium.
"""
import asyncio
import os
from datetime import datetime, timedelta, timezone

from ..store import Message
from .base import Fetched


def to_utc_naive(dt: datetime) -> datetime:
    return dt.astimezone(timezone.utc).replace(tzinfo=None) if dt.tzinfo else dt


def convert(msg, manager: str, player_id: str, contact: str) -> Message | None:
    """Сообщение Telethon → наш формат. Медиа без подписи и служебные сообщения пропускаем."""
    text = (getattr(msg, "message", None) or "").strip()
    if not text:
        return None
    return Message(
        uid=f"tg:{manager}:{getattr(msg, 'chat_id', contact)}:{msg.id}", source="telegram", channel="telegram",
        manager=manager, player_id=player_id, sender="manager" if msg.out else "player",
        sent_at=to_utc_naive(msg.date), text=text, contact=contact)


class TelegramConnector:
    channel = "telegram"

    def __init__(self, manager: str, cfg: dict, app_cfg: dict, players: dict[str, str], window_days: int = 30):
        self.manager, self.cfg, self.app_cfg = manager, cfg, app_cfg
        self.players = players          # {player_id: @username или id}
        self.window_days = window_days

    def _client(self):
        from telethon import TelegramClient
        from telethon.sessions import StringSession
        return TelegramClient(StringSession(os.environ[self.cfg["session_env"]]),
                              int(os.environ[self.app_cfg["api_id_env"]]), os.environ[self.app_cfg["api_hash_env"]])

    async def _fetch(self, since: datetime) -> Fetched:
        client = self._client()
        await client.connect()
        try:
            if not await client.is_user_authorized():
                raise RuntimeError("сессия Telegram недействительна — выполните вход заново: "
                                   "python -m vip.channels.telegram login")
            res, newest = Fetched(), since
            for pid, contact in self.players.items():
                try:
                    entity = await client.get_entity(int(contact) if contact.isdigit() else contact)
                except Exception:
                    res.skipped_unknown += 1  # контакт не найден в аккаунте менеджера
                    continue
                async for msg in client.iter_messages(entity, offset_date=since.replace(tzinfo=timezone.utc),
                                                      reverse=True):
                    m = convert(msg, self.manager, pid, contact)
                    if m:
                        res.messages.append(m)
                        newest = max(newest, m.sent_at)
            res.cursor = newest.isoformat()
            return res
        finally:
            await client.disconnect()

    def fetch(self, cursor: str | None) -> Fetched:
        since = datetime.fromisoformat(cursor) if cursor else datetime.now(timezone.utc).replace(tzinfo=None) - timedelta(days=self.window_days)
        return asyncio.run(self._fetch(since))

    def check(self) -> tuple[bool, str]:
        async def _check():
            client = self._client()
            await client.connect()
            try:
                if not await client.is_user_authorized():
                    return False, "Сессия недействительна, нужен повторный вход"
                me = await client.get_me()
                return True, f"Подключён как @{me.username or me.id}, игроков с Telegram: {len(self.players)}"
            finally:
                await client.disconnect()
        try:
            return asyncio.run(_check())
        except Exception as e:
            return False, f"Не удалось подключиться: {e}"


def login() -> None:
    """Интерактивный вход в аккаунт менеджера. Выводит строку сессии для секретов."""
    from telethon import TelegramClient
    from telethon.sessions import StringSession

    async def _run():
        client = TelegramClient(StringSession(), int(os.environ["TG_API_ID"]), os.environ["TG_API_HASH"])
        await client.start()  # спросит телефон, код и пароль 2FA
        print("\nСтрока сессии (сохраните в секрет TG_SESSION_<ИМЯ> и никому не передавайте):\n")
        print(client.session.save())
        await client.disconnect()

    asyncio.run(_run())


if __name__ == "__main__":
    import sys

    try:
        from dotenv import load_dotenv
        load_dotenv()
    except ImportError:
        pass
    if len(sys.argv) > 1 and sys.argv[1] == "login":
        login()
    else:
        print("Использование: python -m vip.channels.telegram login")
