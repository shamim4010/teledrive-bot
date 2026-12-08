""" /start, home screen and help. Also the entry point for share links:
     t.me/<bot>?start=share_<token> arrives here as a /start parameter. """
from pyrogram import filters
from pyrogram.types import InlineKeyboardButton, InlineKeyboardMarkup

import db
from . import share as share_logic
from .common import home_keyboard

WELCOME = (
    "☁️ **TeleDrive** — your unlimited cloud drive inside Telegram.\n\n"
    "Send me any file (up to 2 GB) and I will keep it safe forever. "
    "Organise files into folders, star the important ones, and share them "
    "with a link — no app, no sign-up, no storage bill.\n\n"
    "Tap **⬆️ Upload** or just send a file to begin."
)

HELP = (
    "❓ **How TeleDrive works**\n\n"
    "⬆️ **Upload** — send any file to this chat. It is saved to the folder "
    "you are currently browsing (📁 My Files shows where). Photos, videos, "
    "documents, music, voice notes — everything works, up to 2 GB per file.\n\n"
    "📁 **Folders** — create folders inside 📁 My Files, move files between "
    "them, rename or delete them (deleting a folder moves its files out, "
    "nothing is lost).\n\n"
    "🔗 **Share** — open a file and tap Share to get a link like "
    "`t.me/thisbot?start=share_...`. Anyone who opens it receives the file "
    "from the bot. Links can have a **password** and an **expiry** "
    "(24 hours / 7 days / never). Whole folders can be shared too.\n\n"
    "🔍 **Search** — find any file by part of its name.\n"
    "⭐ **Starred** — star important files to find them fast.\n"
    "📊 **Stats** — see how much you have stored.\n\n"
    "Your files are stored in a private Telegram channel and are only ever "
    "sent to you — or to people you give a share link to."
)


def register(app):

    @app.on_message(filters.command("start") & filters.private)
    async def start_cmd(client, message):
        user = message.from_user
        await db.ensure_user(user.id, user.username, user.first_name)
        parts = (message.text or "").split(maxsplit=1)
        if len(parts) == 2 and parts[1].startswith("share_"):
            token = parts[1][len("share_"):]
            await share_logic.handle_share_open(client, message, token)
            return
        await message.reply_text(WELCOME, reply_markup=home_keyboard())

    @app.on_callback_query(filters.regex("^home$"))
    async def home_cb(client, query):
        await query.message.edit_text(WELCOME, reply_markup=home_keyboard())
        await query.answer()

    @app.on_callback_query(filters.regex("^help$"))
    async def help_cb(client, query):
        kb = InlineKeyboardMarkup([[InlineKeyboardButton("🏠 Home", callback_data="home")]])
        await query.message.edit_text(HELP, reply_markup=kb)
        await query.answer()

    @app.on_callback_query(filters.regex("^upload_hint$"))
    async def upload_hint_cb(client, query):
        await query.answer(
            "Just send any file to this chat 📎 — I will save it to your current folder.",
            show_alert=True,
        )
