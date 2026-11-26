"""Конекторы каналов: Telegram, WhatsApp, почта и демо-канал."""
from .config import CHANNEL_TITLES, CHANNELS, channel_status, load_config, save_config  # noqa: F401
from .contacts import load_contacts, players_for

__all__ = ["CHANNELS", "CHANNEL_TITLES", "channel_status", "load_config", "save_config", "make_connector"]


def make_connector(channel: str, manager: str, cfg: dict, player_ids: list[str], contacts: dict | None = None):
    """Создать конектор канала для менеджера. player_ids — его игроки: только их чаты и читаем."""
    contacts = contacts if contacts is not None else load_contacts()
    mcfg = cfg["managers"][manager][channel]
    window = cfg["sync"]["window_days"]
    if channel == "demo":
        from .demo import DemoConnector
        return DemoConnector(manager)
    if channel == "telegram":
        from .telegram import TelegramConnector
        return TelegramConnector(manager, mcfg, cfg["telegram_app"], players_for("telegram", player_ids, contacts), window)
    if channel == "whatsapp":
        from .whatsapp import WhatsAppConnector
        return WhatsAppConnector(manager, mcfg, players_for("whatsapp", player_ids, contacts))
    if channel == "email":
        from .email_imap import EmailConnector
        return EmailConnector(manager, mcfg, players_for("email", player_ids, contacts), window)
    raise ValueError(f"Неизвестный канал: {channel}")
