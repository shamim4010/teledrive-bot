"""Search, Starred and Recent views."""
from pyrogram import filters
from pyrogram.types import InlineKeyboardButton, InlineKeyboardMarkup

import db
from . import state
from .common import back_home_row, file_button


def _list_keyboard(rows):
    buttons = [[file_button(r)] for r in rows]
    buttons.append(back_home_row())
    return InlineKeyboardMarkup(buttons)


async def show_results(message_or_query, title, rows, empty_text):
    text = f"{title}\n" if rows else f"{title}\n\n{empty_text}"
    kb = _list_keyboard(rows)
    if hasattr(message_or_query, "message") and message_or_query.message is not None and hasattr(message_or_query, "answer"):
        await message_or_query.message.edit_text(text, reply_markup=kb)
        await message_or_query.answer()
    else:
        await message_or_query.reply_text(text, reply_markup=kb)


def register(app):

    @app.on_callback_query(filters.regex("^search$"))
    async def search_cb(client, query):
        state.pending_input[query.from_user.id] = {"action": "search"}
        await query.message.edit_text("🔍 Type part of a file name to search for:")
        await query.answer()

    @app.on_message(filters.command("search") & filters.private)
    async def search_cmd(client, message):
        parts = (message.text or "").split(maxsplit=1)
        if len(parts) < 2:
            await message.reply_text("Usage: `/search <part of file name>`")
            return
        rows = await db.search_files(message.from_user.id, parts[1])
        await show_results(message, f"🔍 Results for “{parts[1]}”", rows,
                           "No files match that name.")

    @app.on_callback_query(filters.regex("^starred$"))
    async def starred_cb(client, query):
        rows = await db.starred_files(query.from_user.id)
        await show_results(query, "⭐ **Starred files**", rows,
                           "No starred files yet. Open a file and tap ⭐ Star.")

    @app.on_callback_query(filters.regex("^recent$"))
    async def recent_cb(client, query):
        rows = await db.recent_files(query.from_user.id, limit=10)
        await show_results(query, "🕑 **Recently added**", rows,
                           "Nothing here yet — send me a file first.")
