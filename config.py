"""Configuration for TeleDrive Bot.

All settings come from environment variables (see .env.example).
Copy .env.example to .env and fill in your values.
"""
import os

from dotenv import load_dotenv

load_dotenv()

# From https://my.telegram.org  (API_ID / API_HASH)
API_ID = int(os.environ.get("API_ID", "0") or "0")
API_HASH = os.environ.get("API_HASH", "")

# From @BotFather
BOT_TOKEN = os.environ.get("BOT_TOKEN", "")

# Private channel where the bot stores every file (bot must be admin there).
# Example: -1001234567890
STORAGE_CHANNEL_ID = int(os.environ.get("STORAGE_CHANNEL_ID", "0") or "0")

# Your own Telegram user id (only you can use the global /stats command).
OWNER_ID = int(os.environ.get("OWNER_ID", "0") or "0")

# Where the SQLite database lives. Override with TELEDIVE_DB for tests.
DB_PATH = os.environ.get("TELEDIVE_DB", os.path.join(os.path.dirname(__file__), "teledrive.db"))

# Durable database (PRODUCTION): when MONGO_URI is set, the metadata index
# lives in MongoDB instead of the local SQLite file. Render's free disk is
# ephemeral, so without this every redeploy/restart would wipe the index.
# Get a free cluster at https://www.mongodb.com/atlas — the connection
# string looks like: mongodb+srv://<user>:<pass>@<cluster>.mongodb.net/…
MONGO_URI = os.environ.get("MONGO_URI", "")
MONGO_DB = os.environ.get("MONGO_DB", "teledrive")


def check_config() -> list:
    """Return a list of human-readable problems with the current config."""
    problems = []
    if not API_ID:
        problems.append("API_ID is missing (get it from https://my.telegram.org)")
    if not API_HASH:
        problems.append("API_HASH is missing (get it from https://my.telegram.org)")
    if not BOT_TOKEN:
        problems.append("BOT_TOKEN is missing (get it from @BotFather)")
    if not STORAGE_CHANNEL_ID:
        problems.append("STORAGE_CHANNEL_ID is missing (private channel id, bot must be admin)")
    if not OWNER_ID:
        problems.append("OWNER_ID is missing (your Telegram user id, ask @userinfobot)")
    return problems
