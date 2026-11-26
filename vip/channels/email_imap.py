"""
Почта: рабочий ящик менеджера по IMAP.

Что нужно: адрес, IMAP-сервер и пароль приложения в секрете (по умолчанию IMAP_PASSWORD_<ИМЯ>).
Конектор читает папки из настроек (входящие и отправленные), берёт письма,
где второй стороной выступает игрок из базы, и отрезает цитату предыдущего письма.
"""
import email
import hashlib
import imaplib
import os
import re
from datetime import datetime, timedelta, timezone
from email import policy
from email.utils import getaddresses, parseaddr, parsedate_to_datetime

from ..store import Message
from .base import Fetched

_QUOTE_START = re.compile(
    r"^(>|On .+ wrote:|-----Original Message-----|From: .+|.*\d{1,2}[./]\d{1,2}[./]\d{2,4}.*(пишет|написал|написала).*:)",
    re.I)


def strip_quoted(text: str) -> str:
    """Оставляет только новое сообщение: всё после цитаты или подписи «-- » отбрасывается."""
    out = []
    for line in text.replace("\r\n", "\n").split("\n"):
        if _QUOTE_START.match(line.strip()) or line.rstrip() == "--":
            break
        out.append(line)
    return re.sub(r"\n{3,}", "\n\n", "\n".join(out)).strip()


def _body(msg) -> str:
    part = msg.get_body(preferencelist=("plain", "html"))
    if part is None:
        return ""
    text = part.get_content()
    if part.get_content_type() == "text/html":
        text = re.sub(r"<br\s*/?>|</p>", "\n", text, flags=re.I)
        text = re.sub(r"<[^>]+>", "", text)
    return text


def parse_email(raw: bytes, manager: str, manager_addr: str, addr_to_pid: dict[str, str]) -> Message | None:
    msg = email.message_from_bytes(raw, policy=policy.default)
    frm = parseaddr(str(msg.get("From", "")))[1].lower()
    rcpt = [a.lower() for _, a in getaddresses([str(x) for x in msg.get_all("To", []) + msg.get_all("Cc", [])])]
    if frm == manager_addr.lower():
        pid = next((addr_to_pid[a] for a in rcpt if a in addr_to_pid), None)
        sender, contact = "manager", next((a for a in rcpt if a in addr_to_pid), None)
    else:
        pid, sender, contact = addr_to_pid.get(frm), "player", frm
    if not pid:
        return None
    text = strip_quoted(_body(msg))
    if not text:
        return None
    sent = parsedate_to_datetime(str(msg["Date"])) if msg["Date"] else datetime.now(timezone.utc)
    sent = sent.astimezone(timezone.utc).replace(tzinfo=None) if sent.tzinfo else sent
    mid = str(msg.get("Message-ID") or hashlib.sha1(raw).hexdigest())
    return Message(uid=f"email:{mid}", source="email", channel="email", manager=manager, player_id=pid,
                   sender=sender, sent_at=sent, text=text, contact=contact)


class EmailConnector:
    channel = "email"

    def __init__(self, manager: str, cfg: dict, players: dict[str, str], window_days: int = 30):
        self.manager, self.cfg = manager, cfg
        self.addr_to_pid = {addr: pid for pid, addr in players.items()}
        self.window_days = window_days

    def _connect(self):
        m = imaplib.IMAP4_SSL(self.cfg["imap_host"], int(self.cfg.get("imap_port") or 993))
        m.login(self.cfg["address"], os.environ[self.cfg["password_env"]])
        return m

    def fetch(self, cursor: str | None) -> Fetched:
        now = datetime.now(timezone.utc).replace(tzinfo=None)
        since = datetime.fromisoformat(cursor) if cursor else now - timedelta(days=self.window_days)
        res = Fetched()
        imap = self._connect()
        try:
            for folder in self.cfg.get("folders") or ["INBOX"]:
                typ, _ = imap.select(f'"{folder}"', readonly=True)
                if typ != "OK":
                    continue
                # IMAP ищет по дню, поэтому берём на день раньше; дубли отсечёт хранилище
                typ, data = imap.search(None, "SINCE", (since - timedelta(days=1)).strftime("%d-%b-%Y"))
                for num in (data[0].split() if typ == "OK" else []):
                    typ, parts = imap.fetch(num, "(BODY.PEEK[])")  # PEEK — письмо не помечается прочитанным
                    raw = next((p[1] for p in parts if isinstance(p, tuple)), None)
                    m = parse_email(raw, self.manager, self.cfg["address"], self.addr_to_pid) if raw else None
                    if m:
                        res.messages.append(m)
                    elif raw:
                        res.skipped_unknown += 1
        finally:
            imap.logout()
        res.cursor = now.isoformat()
        return res

    def check(self) -> tuple[bool, str]:
        try:
            imap = self._connect()
            typ, folders = imap.list()
            imap.logout()
            return True, f"Вход выполнен, папок в ящике: {len(folders or [])}"
        except Exception as e:
            return False, f"Не удалось войти: {e}"
