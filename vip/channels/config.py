"""
Настройки каналов по менеджерам: config/channels.json.

В файле лежат только несекретные параметры и НАЗВАНИЯ переменных окружения,
в которых хранятся секреты (сессия Telegram, пароль почты и т. п.).
Сами секреты — в .env локально или в секретах Streamlit на сервере.
"""
import copy
import json
import os
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent.parent
CHANNELS = ["telegram", "whatsapp", "email", "demo"]
CHANNEL_TITLES = {"telegram": "Telegram", "whatsapp": "WhatsApp", "email": "Почта", "demo": "Демо-канал"}

_TRANSLIT = dict(zip("абвгдеёжзийклмнопрстуфхцчшщъыьэюя",
                     ["a", "b", "v", "g", "d", "e", "e", "zh", "z", "i", "i", "k", "l", "m", "n", "o", "p", "r", "s",
                      "t", "u", "f", "h", "ts", "ch", "sh", "sch", "", "y", "", "e", "yu", "ya"]))

APP_DEFAULTS = {
    "sync": {"window_days": 30, "interval_minutes": 15, "analyze_after_sync": True},
    "telegram_app": {"api_id_env": "TG_API_ID", "api_hash_env": "TG_API_HASH"},
    "whatsapp_app": {"verify_token_env": "WA_VERIFY_TOKEN", "app_secret_env": "WA_APP_SECRET"},
}


def config_path() -> Path:
    return Path(os.getenv("VIP_CONFIG", ROOT / "config" / "channels.json"))


def env_slug(name: str) -> str:
    """Алина → ALINA: из имени менеджера делаем суффикс для переменных окружения."""
    s = "".join(_TRANSLIT.get(ch, ch) for ch in name.lower())
    return re.sub(r"[^a-z0-9]+", "_", s).strip("_").upper() or "MANAGER"


def manager_defaults(name: str) -> dict:
    slug = env_slug(name)
    return {
        "telegram": {"enabled": False, "account": "", "session_env": f"TG_SESSION_{slug}"},
        "whatsapp": {"enabled": False, "phone_number_id": "", "display_number": ""},
        "email": {"enabled": False, "address": "", "imap_host": "", "imap_port": 993,
                  "folders": ["INBOX", "Sent"], "password_env": f"IMAP_PASSWORD_{slug}"},
        # демо-канал: переписки из dialogs.json + тестовые сообщения со страницы «Каналы»
        "demo": {"enabled": True},
    }


def _merge(base: dict, extra: dict) -> dict:
    out = copy.deepcopy(base)
    for k, v in (extra or {}).items():
        out[k] = _merge(out[k], v) if isinstance(v, dict) and isinstance(out.get(k), dict) else v
    return out


def load_config(managers: list[str] | None = None) -> dict:
    raw = json.loads(config_path().read_text(encoding="utf-8")) if config_path().exists() else {}
    cfg = _merge(APP_DEFAULTS, {k: v for k, v in raw.items() if k != "managers"})
    cfg["managers"] = {}
    names = list(dict.fromkeys((managers or []) + list(raw.get("managers", {}))))
    for name in names:
        cfg["managers"][name] = _merge(manager_defaults(name), raw.get("managers", {}).get(name, {}))
    return cfg


def save_config(cfg: dict) -> None:
    config_path().parent.mkdir(parents=True, exist_ok=True)
    config_path().write_text(json.dumps(cfg, ensure_ascii=False, indent=2), encoding="utf-8")


def secret_set(env_name: str | None) -> bool:
    return bool(env_name and os.getenv(env_name))


def channel_status(cfg: dict, manager: str, channel: str) -> tuple[str, str]:
    """Состояние канала: off — выключен, missing — включён, но чего-то не хватает, ready — можно синхронизировать."""
    c = cfg["managers"][manager][channel]
    if not c.get("enabled"):
        return "off", "Выключен"
    missing = []
    if channel == "telegram":
        app = cfg["telegram_app"]
        missing += [e for e in (app["api_id_env"], app["api_hash_env"], c["session_env"]) if not secret_set(e)]
    elif channel == "whatsapp":
        if not c.get("phone_number_id"):
            missing.append("Phone number ID")
    elif channel == "email":
        missing += [label for label, val in (("адрес", c.get("address")), ("IMAP-сервер", c.get("imap_host"))) if not val]
        if not secret_set(c.get("password_env")):
            missing.append(c.get("password_env") or "пароль")
    if missing:
        return "missing", "Не хватает: " + ", ".join(missing)
    return "ready", "Подключён"
