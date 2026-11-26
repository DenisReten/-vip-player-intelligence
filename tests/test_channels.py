"""Тесты каналов без сети: парсеры WhatsApp/почты/Telegram и синхронизация через демо-канал."""
import hashlib
import hmac
import json
from datetime import datetime, timedelta, timezone
from email.message import EmailMessage
from types import SimpleNamespace

import pytest

from vip.channels.config import channel_status, env_slug, load_config
from vip.channels.email_imap import parse_email, strip_quoted
from vip.channels.telegram import convert
from vip.channels.whatsapp import WhatsAppConnector, parse_webhook
from vip.channels.whatsapp_webhook import valid_signature


@pytest.fixture
def tmp_env(tmp_path, monkeypatch):
    monkeypatch.setenv("VIP_STORE_DIR", str(tmp_path / "store"))
    monkeypatch.setenv("VIP_CONFIG", str(tmp_path / "channels.json"))
    return tmp_path


WA_PAYLOAD = {"object": "whatsapp_business_account", "entry": [{"id": "WABA", "changes": [{"field": "messages", "value": {
    "messaging_product": "whatsapp", "metadata": {"display_phone_number": "15550000000", "phone_number_id": "PN-TOM"},
    "contacts": [{"profile": {"name": "Mark"}, "wa_id": "15550001002"}],
    "messages": [{"from": "15550001002", "id": "wamid.1", "timestamp": "1763300000", "type": "text",
                  "text": {"body": "My Interac deposit keeps failing"}}]}}]}]}


def test_env_slug():
    assert env_slug("Алина") == "ALINA"
    assert env_slug("Максим") == "MAKSIM"
    assert env_slug("Tom") == "TOM"


def test_channel_status_requires_secrets(tmp_env, monkeypatch):
    cfg = load_config(["Алина"])
    assert channel_status(cfg, "Алина", "telegram")[0] == "off"
    cfg["managers"]["Алина"]["telegram"]["enabled"] = True
    state, note = channel_status(cfg, "Алина", "telegram")
    assert state == "missing" and "TG_SESSION_ALINA" in note
    for k in ("TG_API_ID", "TG_API_HASH", "TG_SESSION_ALINA"):
        monkeypatch.setenv(k, "x")
    assert channel_status(cfg, "Алина", "telegram")[0] == "ready"


def test_whatsapp_webhook_parsing(tmp_env):
    ev = parse_webhook(WA_PAYLOAD)
    assert ev[0]["wa_id"] == "15550001002" and ev[0]["sender"] == "player"
    inbox = tmp_env / "store" / "whatsapp_inbox.jsonl"
    inbox.parent.mkdir(parents=True)
    inbox.write_text(json.dumps({"payload": WA_PAYLOAD}) + "\n")
    conn = WhatsAppConnector("Tom", {"phone_number_id": "PN-TOM"}, {"P1002": "15550001002"})
    res = conn.fetch(None)
    assert [m.player_id for m in res.messages] == ["P1002"] and res.cursor == "1"
    assert conn.fetch(res.cursor).messages == []  # курсор: повторно не читаем
    other = WhatsAppConnector("Emily", {"phone_number_id": "PN-EMILY"}, {"P1002": "15550001002"})
    assert other.fetch(None).messages == []  # чужой номер — не наше


def test_whatsapp_signature():
    body = b'{"a":1}'
    sig = "sha256=" + hmac.new(b"secret", body, hashlib.sha256).hexdigest()
    assert valid_signature(body, sig, "secret")
    assert not valid_signature(body, "sha256=bad", "secret")


def test_email_parsing_and_quote_stripping():
    msg = EmailMessage()
    msg["From"] = "Grace <p1027@example.com>"
    msg["To"] = "emily@koala.example"
    msg["Date"] = "Mon, 16 Nov 2026 09:00:00 +1000"
    msg["Message-ID"] = "<abc@example.com>"
    msg.set_content("Hi Emily, is my weekly cashback coming today?\n\nOn Sun, Nov 15 Emily wrote:\n> old text")
    m = parse_email(bytes(msg), "Emily", "emily@koala.example", {"p1027@example.com": "P1027"})
    assert m.player_id == "P1027" and m.sender == "player"
    assert m.text == "Hi Emily, is my weekly cashback coming today?"
    assert m.sent_at == datetime(2026, 11, 15, 23, 0)  # переведено в UTC
    assert strip_quoted("Ок\n-- \nПодпись") == "Ок"


def test_email_from_manager_and_unknown():
    msg = EmailMessage()
    msg["From"] = "emily@koala.example"
    msg["To"] = "p1027@example.com"
    msg["Date"] = "Mon, 16 Nov 2026 09:45:00 +0000"
    msg.set_content("Yes, cashback at 12:00 AEST")
    m = parse_email(bytes(msg), "Emily", "emily@koala.example", {"p1027@example.com": "P1027"})
    assert m.sender == "manager" and m.player_id == "P1027"
    msg.replace_header("To", "friend@example.com")
    assert parse_email(bytes(msg), "Emily", "emily@koala.example", {"p1027@example.com": "P1027"}) is None


def test_telegram_convert():
    msg = SimpleNamespace(id=7, chat_id=42, out=True, message="Привет!",
                          date=datetime(2026, 11, 17, 18, 0, tzinfo=timezone.utc))
    m = convert(msg, "Алина", "P1001", "vip_p1001")
    assert m.sender == "manager" and m.sent_at == datetime(2026, 11, 17, 18, 0) and m.uid == "tg:Алина:42:7"
    assert convert(SimpleNamespace(id=8, chat_id=42, out=False, message="", date=msg.date), "Алина", "P1001", "x") is None


def test_demo_sync_and_test_message(tmp_env):
    from vip.analyze import build_contexts
    from vip.channels.demo import send_test_message
    from vip.sync import run_sync

    first = run_sync(log=lambda *a: None)
    assert first["new_messages"] > 0 and not first["errors"]
    assert run_sync(log=lambda *a: None)["new_messages"] == 0  # повторный запуск ничего не дублирует
    ctx, as_of = build_contexts()
    assert ctx["P1010"].dialog["dialog_id"] == "D010"
    send_test_message("P1045", "Emily", "player", "Please close my account", "whatsapp", as_of + timedelta(minutes=5))
    rep = run_sync(log=lambda *a: None)
    assert rep["changed_players"] == ["P1045"]
    ctx, _ = build_contexts()
    assert ctx["P1045"].dialog["messages"][-1]["text"] == "Please close my account"
