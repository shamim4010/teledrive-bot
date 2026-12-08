"""TeleDrive Bot — entry point.

Run:  python bot.py

On Render (free web service) a tiny HTTP server answers health checks on
$PORT so the service stays awake; locally it is skipped unless PORT is set.
"""
import asyncio
import os
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer

import config
import db
from handlers import register_all


def _keep_alive():
    port = os.environ.get("PORT")
    if not port:
        return

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            self.send_response(200)
            self.end_headers()
            self.wfile.write(b"TeleDrive bot is running.")

        def log_message(self, *args):  # keep logs quiet
            pass

    server = HTTPServer(("0.0.0.0", int(port)), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    print(f"[keep-alive] HTTP server on port {port}")


def _proxy_from_env():
    """MTProto proxy from the standard *_PROXY env vars, when present.

    Some hosts (this VM) can only reach the internet through an HTTP
    egress proxy; Telegram's MTProto sockets must then go through it too.
    On hosts without a proxy configured (e.g. Render) this returns None
    and the client connects directly, exactly as before.
    """
    raw = (os.environ.get("HTTPS_PROXY") or os.environ.get("https_proxy")
           or os.environ.get("ALL_PROXY") or os.environ.get("all_proxy"))
    if not raw:
        return None
    from urllib.parse import urlparse
    u = urlparse(raw)
    if not u.hostname or not u.port:
        return None
    proxy = {"scheme": u.scheme or "http", "hostname": u.hostname, "port": u.port}
    if u.username:
        proxy["username"] = u.username
    if u.password:
        proxy["password"] = u.password
    return proxy


def main():
    problems = config.check_config()
    if problems:
        print("❌ Configuration problems:")
        for p in problems:
            print(f"   - {p}")
        print("Copy .env.example to .env and fill in the values. See README.md.")
        raise SystemExit(1)

    _keep_alive()
    asyncio.get_event_loop().run_until_complete(db.init_db())
    print(f"[db] backend: {db.BACKEND}"
          + (" (durable, survives redeploys)" if db.BACKEND == "mongodb"
             else " (local file — set MONGO_URI for a durable setup)"))

    from pyrogram import Client

    proxy = _proxy_from_env()
    if proxy:
        print(f"[proxy] MTProto via {proxy['scheme']}://{proxy['hostname']}:{proxy['port']}")
    app = Client(
        "teledrive",
        api_id=config.API_ID,
        api_hash=config.API_HASH,
        bot_token=config.BOT_TOKEN,
        proxy=proxy,
    )
    register_all(app)
    print("☁️ TeleDrive bot is starting…")
    app.run()


if __name__ == "__main__":
    main()
