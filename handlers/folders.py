"""Folder create / rename / delete prompts and confirmations.
(The folder browser itself lives in handlers/files.py.)"""
from pyrogram import filters
from pyrogram.types import InlineKeyboardButton, InlineKeyboardMarkup

import db
from . import state


def register(app):

    @app.on_callback_query(filters.regex("^newfolder$"))
    async def new_folder_cb(client, query):
        state.pending_input[query.from_user.id] = {
            "action": "new_folder",
            "parent_id": state.get_folder(query.from_user.id),
        }
        await query.message.edit_text("📁 Type a name for the new folder:")
        await query.answer()

    @app.on_callback_query(filters.regex(r"^fren:(\d+)$"))
    async def rename_folder_cb(client, query):
        user_id = query.from_user.id
        folder = await db.get_folder(user_id, int(query.matches[0].group(1)))
        if folder is None:
            await query.answer("Folder not found.", show_alert=True)
            return
        state.pending_input[user_id] = {"action": "rename_folder", "folder_id": folder["id"]}
        await query.message.edit_text(f"✏️ Type the new name for 📁 **{folder['name']}**:")
        await query.answer()

    @app.on_callback_query(filters.regex(r"^fdel:(\d+)$"))
    async def delete_folder_cb(client, query):
        user_id = query.from_user.id
        folder = await db.get_folder(user_id, int(query.matches[0].group(1)))
        if folder is None:
            await query.answer("Folder not found.", show_alert=True)
            return
        kb = InlineKeyboardMarkup([
            [InlineKeyboardButton("🗑 Yes, delete folder", callback_data=f"fdelok:{folder['id']}"),
             InlineKeyboardButton("🔙 Cancel", callback_data=f"browse:{folder['id']}:0")],
        ])
        await query.message.edit_text(
            f"🗑 Delete the folder 📁 **{folder['name']}**?\n"
            "Its files are NOT deleted — they move to the parent folder.",
            reply_markup=kb,
        )
        await query.answer()

    @app.on_callback_query(filters.regex(r"^fdelok:(\d+)$"))
    async def delete_folder_ok_cb(client, query):
        user_id = query.from_user.id
        folder_id = int(query.matches[0].group(1))
        folder = await db.get_folder(user_id, folder_id)
        if folder is None:
            await query.answer("Folder not found.", show_alert=True)
            return
        parent_id = folder["parent_id"]
        await db.delete_folder(user_id, folder_id)
        await query.answer("Folder deleted 🗑")
        from .files import render_folder
        await render_folder(client, query, user_id, parent_id, 0)
