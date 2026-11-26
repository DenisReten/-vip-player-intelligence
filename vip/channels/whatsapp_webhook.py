"""
Вебхук для WhatsApp Cloud API. Без внешних зависимостей.

    python -m vip.channels.whatsapp_webhook --port 8080

В настройках приложения Meta укажите URL https://<ваш-домен>/webhook,
Verify token = значение WA_VERIFY_TOKEN и подпишитесь на поле messages.
Если задан WA_APP_SECRET, подпись X-Hub-Signature-256 проверяется,
неподписанные запросы отклоняются.
"""
import argparse
import hashlib
import hmac
import json
import os
from datetime import datetime
from http.server import BaseHTTPRequestHandler, HTTPServer
from urllib.parse import parse_qs, urlparse

from .whatsapp import inbox_path


def valid_signature(body: bytes, header: str | None, secret: str) -> bool:
    expected = "sha256=" + hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()
    return bool(header) and hmac.compare_digest(expected, header)


class Handler(BaseHTTPRequestHandler):
    def _send(self, code: int, body: str = "") -> None:
        self.send_response(code)
        self.send_header("Content-Type", "text/plain; charset=utf-8")
        self.end_headers()
        self.wfile.write(body.encode())

    def do_GET(self):  # проверка вебхука при подключении в Meta
        q = {k: v[0] for k, v in parse_qs(urlparse(self.path).query).items()}
        token = os.getenv("WA_VERIFY_TOKEN", "")
        if q.get("hub.mode") == "subscribe" and token and q.get("hub.verify_token") == token:
            return self._send(200, q.get("hub.challenge", ""))
        self._send(403, "forbidden")

    def do_POST(self):
        body = self.rfile.read(int(self.headers.get("Content-Length", 0)))
        secret = os.getenv("WA_APP_SECRET")
        if secret and not valid_signature(body, self.headers.get("X-Hub-Signature-256"), secret):
            return self._send(401, "bad signature")
        try:
            payload = json.loads(body)
        except json.JSONDecodeError:
            return self._send(400, "bad json")
        inbox_path().parent.mkdir(parents=True, exist_ok=True)
        with inbox_path().open("a", encoding="utf-8") as f:
            f.write(json.dumps({"received_at": datetime.now().isoformat(timespec="seconds"), "payload": payload},
                               ensure_ascii=False) + "\n")
        self._send(200, "ok")  # Meta ждёт быстрый 200, разбор — при синхронизации


def main():
    try:
        from dotenv import load_dotenv
        load_dotenv()
    except ImportError:
        pass
    ap = argparse.ArgumentParser(description="Вебхук WhatsApp Cloud API")
    ap.add_argument("--host", default="0.0.0.0")
    ap.add_argument("--port", type=int, default=8080)
    a = ap.parse_args()
    print(f"Вебхук слушает http://{a.host}:{a.port}/webhook, события пишутся в {inbox_path()}")
    HTTPServer((a.host, a.port), Handler).serve_forever()


if __name__ == "__main__":
    main()
