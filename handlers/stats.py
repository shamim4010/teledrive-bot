"""Personal stats (home button) and the owner-only global /stats."""
from pyrogram import filters
from pyrogram.types import InlineKeyboardMarkup

import config
import db
import utils
from .common import back_home_row, icon_for


def _personal_text(stats) -> str:
    lines = [
        "📊 **Your TeleDrive**",
        f"📁 Folders: {stats['folders']}",
        f"🗂 Files: {stats['count']}",
        f"💾 Total stored: {utils.format_size(stats['total_size'])}",
    ]
    if stats["by_kind"]:
        lines.append("\n**By type:**")
        for row in stats["by_kind"]:
            lines.append(f"{icon_for(row['kind'])} {row['kind']}: {row['count']} file(s), "
                         f"{utils.format_size(row['total'])}")
    return "\n".join(lines)


def register(app):

    @app.on_callback_query(filters.regex("^stats$"))
    async def stats_cb(client, query):
        stats = await db.user_stats(query.from_user.id)
        kb = InlineKeyboardMarkup([back_home_row()])
        await query.message.edit_text(_personal_text(stats), reply_markup=kb)
        await query.answer()

    @app.on_message(filters.command("mystats") & filters.private)
    async def mystats_cmd(client, message):
        stats = await db.user_stats(message.from_user.id)
        await message.reply_text(_personal_text(stats))

    @app.on_message(filters.command("stats") & filters.private)
    async def global_stats_cmd(client, message):
        if message.from_user.id != config.OWNER_ID:
            await message.reply_text("🔒 This command is for the bot owner only.")
            return
        g = await db.global_stats()
        await message.reply_text(
            "👑 **TeleDrive — global stats**\n"
            f"👥 Users: {g['users']}\n"
            f"🗂 Files stored: {g['count']}\n"
            f"💾 Total size: {utils.format_size(g['total_size'])}\n"
            f"🔗 Active share links: {g['shares']}"
        )
