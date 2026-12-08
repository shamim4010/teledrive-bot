"""File browsing, uploading and per-file actions.

Upload flow: the user sends any media -> we copy the message into the
private storage channel (zero bytes pass through this server) -> metadata
goes into the DB. Everything else (get/star/rename/move/share/delete)
works off the DB row id, and every callback re-checks ownership.
"""
from pyrogram import filters
from pyrogram.types import InlineKeyboardButton, InlineKeyboardMarkup

import config
import db
import utils
from . import state
from .common import (PAGE_SIZE, attach_metadata, deliver_file, extract_media,
                     file_button, icon_for, refresh_metadata)
from .share import share_menu_keyboard

MEDIA_FILTER = (filters.document | filters.photo | filters.video | filters.audio
                | filters.voice | filters.animation | filters.video_note)


# ------------------------------------------------------------------ keyboards

def file_menu_keyboard(row) -> InlineKeyboardMarkup:
    star_label = "⭐ Unstar" if row["starred"] else "⭐ Star"
    return InlineKeyboardMarkup([
        [InlineKeyboardButton("📥 Get file", callback_data=f"get:{row['id']}"),
         InlineKeyboardButton(star_label, callback_data=f"star:{row['id']}")],
        [InlineKeyboardButton("✏️ Rename", callback_data=f"ren:{row['id']}"),
         InlineKeyboardButton("📁 Move", callback_data=f"move:{row['id']}")],
        [InlineKeyboardButton("🔗 Share", callback_data=f"sharemenu:{row['id']}"),
         InlineKeyboardButton("🗑 Delete", callback_data=f"del:{row['id']}")],
        [InlineKeyboardButton("🔙 Back to folder", callback_data=f"browse:{row['folder_id']}:0")],
    ])


def upload_done_keyboard(row) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup([
        [InlineKeyboardButton("⭐ Star", callback_data=f"star:{row['id']}"),
         InlineKeyboardButton("📁 Move", callback_data=f"move:{row['id']}")],
        [InlineKeyboardButton("🔗 Share", callback_data=f"sharemenu:{row['id']}"),
         InlineKeyboardButton("🗑 Delete", callback_data=f"del:{row['id']}")],
        [InlineKeyboardButton("📁 Open My Files", callback_data=f"browse:{row['folder_id']}:0")],
    ])


async def render_folder(client, query, user_id: int, folder_id: int, page: int):
    """Edit the current message into the folder browser."""
    state.set_folder(user_id, folder_id)
    folder = await db.get_folder(user_id, folder_id) if folder_id else None
    title = folder["name"] if folder else "Root"
    folders = await db.list_folders(user_id, folder_id)
    total = await db.count_files(user_id, folder_id)
    pages = max(1, (total + PAGE_SIZE - 1) // PAGE_SIZE)
    page = min(page, pages - 1)
    rows = await db.list_files(user_id, folder_id, PAGE_SIZE, page * PAGE_SIZE)

    buttons = []
    for f in folders:
        buttons.append([InlineKeyboardButton(f"📁 {f['name']}"[:60], callback_data=f"browse:{f['id']}:0")])
    for r in rows:
        buttons.append([file_button(r)])

    nav = []
    if page > 0:
        nav.append(InlineKeyboardButton("⬅️ Prev", callback_data=f"browse:{folder_id}:{page - 1}"))
    nav.append(InlineKeyboardButton(f"{page + 1}/{pages}", callback_data="noop"))
    if page < pages - 1:
        nav.append(InlineKeyboardButton("Next ➡️", callback_data=f"browse:{folder_id}:{page + 1}"))
    buttons.append(nav)

    buttons.append([InlineKeyboardButton("➕ New folder", callback_data="newfolder"),
                    InlineKeyboardButton("🔗 Share folder", callback_data=f"shfolder:{folder_id}")])
    if folder_id:
        buttons.append([
            InlineKeyboardButton("✏️ Rename folder", callback_data=f"fren:{folder_id}"),
            InlineKeyboardButton("🗑 Delete folder", callback_data=f"fdel:{folder_id}"),
        ])
        parent = folder["parent_id"] if folder else 0
        buttons.append([InlineKeyboardButton("🔙 Up", callback_data=f"browse:{parent}:0"),
                        InlineKeyboardButton("🏠 Home", callback_data="home")])
    else:
        buttons.append([InlineKeyboardButton("🏠 Home", callback_data="home")])

    empty = "" if (rows or folders) else "\n\nThis folder is empty — send me a file to save it here."
    text = f"📁 **{title}**\n{total} file(s){empty}"
    await query.message.edit_text(text, reply_markup=InlineKeyboardMarkup(buttons))
    await query.answer()


def register(app):

    # -------------------------------------------------------------- browsing
    @app.on_callback_query(filters.regex(r"^browse:(\d+):(\d+)$"))
    async def browse_cb(client, query):
        folder_id, page = int(query.matches[0].group(1)), int(query.matches[0].group(2))
        user_id = query.from_user.id
        if folder_id and await db.get_folder(user_id, folder_id) is None:
            await query.answer("Folder not found.", show_alert=True)
            return
        await render_folder(client, query, user_id, folder_id, page)

    @app.on_callback_query(filters.regex("^noop$"))
    async def noop_cb(client, query):
        await query.answer()

    # -------------------------------------------------------------- upload
    @app.on_message(MEDIA_FILTER & filters.private)
    async def upload_handler(client, message):
        user = message.from_user
        await db.ensure_user(user.id, user.username, user.first_name)
        media = extract_media(message)
        if media is None:
            return
        kind, file_id, unique_id, name, size, mime = media

        existing = await db.find_by_unique(user.id, unique_id)
        if existing is not None:
            kb = InlineKeyboardMarkup([[InlineKeyboardButton(
                "📂 Open the saved copy", callback_data=f"file:{existing['id']}")]])
            await message.reply_text(
                f"♻️ You already saved this exact file: **{existing['name']}**.\n"
                "I skipped storing a second copy.",
                reply_markup=kb,
            )
            return

        try:
            stored = await message.copy(config.STORAGE_CHANNEL_ID)
            storage_msg_id = stored.id
        except Exception:
            storage_msg_id = None  # still usable via file_id, but warn in logs
            print(f"[upload] could not copy message {message.id} to storage channel; "
                  "is the bot an admin there? Falling back to file_id only.")

        folder_id = state.get_folder(user.id)
        folder = await db.get_folder(user.id, folder_id) if folder_id else None
        if folder_id and folder is None:
            folder_id = 0
        folder_name = folder["name"] if folder else ""

        # Data safety: write the TD1 rebuild record into the storage
        # channel (caption or index message) so this file's metadata can
        # be reconstructed from Telegram even if the database is lost.
        index_msg_id = None
        if storage_msg_id:
            index_msg_id = await attach_metadata(
                client, storage_msg_id, kind, user.id, unique_id,
                name, size, folder_name,
            )

        row_id = await db.add_file(user.id, folder_id, file_id, unique_id,
                                   storage_msg_id, name, kind, size, mime,
                                   index_msg_id=index_msg_id)
        row = await db.get_file(row_id)
        await message.reply_text(
            f"✅ Saved **{name}**\n"
            f"📦 Size: {utils.format_size(size)} · Type: {kind}",
            reply_markup=upload_done_keyboard(row),
        )

    # -------------------------------------------------------------- file menu
    @app.on_callback_query(filters.regex(r"^file:(\d+)$"))
    async def file_menu_cb(client, query):
        row = await db.get_owned_file(query.from_user.id, int(query.matches[0].group(1)))
        if row is None:
            await query.answer("File not found (or not yours).", show_alert=True)
            return
        folder = await db.get_folder(query.from_user.id, row["folder_id"]) if row["folder_id"] else None
        where = folder["name"] if folder else "Root"
        star = " ⭐" if row["starred"] else ""
        text = (f"{icon_for(row['kind'])} **{row['name']}**{star}\n\n"
                f"📦 Size: {utils.format_size(row['size'])}\n"
                f"🗂 Type: {row['kind']}\n"
                f"📁 Folder: {where}")
        await query.message.edit_text(text, reply_markup=file_menu_keyboard(row))
        await query.answer()

    @app.on_callback_query(filters.regex(r"^get:(\d+)$"))
    async def get_cb(client, query):
        row = await db.get_owned_file(query.from_user.id, int(query.matches[0].group(1)))
        if row is None:
            await query.answer("File not found (or not yours).", show_alert=True)
            return
        await query.answer("Sending…")
        if not await deliver_file(client, query.message.chat.id, row):
            await client.send_message(query.message.chat.id, "⚠️ The file could not be delivered right now.")

    @app.on_callback_query(filters.regex(r"^star:(\d+)$"))
    async def star_cb(client, query):
        user_id = query.from_user.id
        row = await db.get_owned_file(user_id, int(query.matches[0].group(1)))
        if row is None:
            await query.answer("File not found (or not yours).", show_alert=True)
            return
        new_value = not bool(row["starred"])
        await db.set_starred(user_id, row["id"], new_value)
        row = await db.get_owned_file(user_id, row["id"])
        await query.answer("⭐ Starred" if new_value else "Star removed")
        try:
            await query.message.edit_reply_markup(file_menu_keyboard(row))
        except Exception:
            pass  # message may be the upload confirmation, which has no full menu

    @app.on_callback_query(filters.regex(r"^ren:(\d+)$"))
    async def rename_cb(client, query):
        row = await db.get_owned_file(query.from_user.id, int(query.matches[0].group(1)))
        if row is None:
            await query.answer("File not found (or not yours).", show_alert=True)
            return
        state.pending_input[query.from_user.id] = {"action": "rename_file", "file_id": row["id"]}
        await query.message.edit_text(
            f"✏️ Type the new name for **{row['name']}**:\n"
            "(only the name inside TeleDrive changes — the file itself is untouched)"
        )
        await query.answer()

    # -------------------------------------------------------------- move
    @app.on_callback_query(filters.regex(r"^move:(\d+)$"))
    async def move_cb(client, query):
        user_id = query.from_user.id
        row = await db.get_owned_file(user_id, int(query.matches[0].group(1)))
        if row is None:
            await query.answer("File not found (or not yours).", show_alert=True)
            return
        folders = await db.list_folders(user_id, 0)
        buttons = [[InlineKeyboardButton("🏠 Root", callback_data=f"moveto:{row['id']}:0")]]
        for f in folders:
            if f["id"] != row["folder_id"]:
                buttons.append([InlineKeyboardButton(f"📁 {f['name']}"[:60],
                                                      callback_data=f"moveto:{row['id']}:{f['id']}")])
        buttons.append([InlineKeyboardButton("🔙 Cancel", callback_data=f"file:{row['id']}")])
        await query.message.edit_text(f"📁 Move **{row['name']}** to:",
                                      reply_markup=InlineKeyboardMarkup(buttons))
        await query.answer()

    @app.on_callback_query(filters.regex(r"^moveto:(\d+):(\d+)$"))
    async def moveto_cb(client, query):
        user_id = query.from_user.id
        file_row_id, folder_id = int(query.matches[0].group(1)), int(query.matches[0].group(2))
        row = await db.get_owned_file(user_id, file_row_id)
        if row is None:
            await query.answer("File not found (or not yours).", show_alert=True)
            return
        if folder_id and await db.get_folder(user_id, folder_id) is None:
            await query.answer("Folder not found.", show_alert=True)
            return
        await db.move_file(user_id, file_row_id, folder_id)
        await query.answer("Moved ✅")
        row = await db.get_owned_file(user_id, file_row_id)
        folder = await db.get_folder(user_id, folder_id) if folder_id else None
        where = folder["name"] if folder else "Root"
        await refresh_metadata(client, row, folder["name"] if folder else "")
        text = (f"{icon_for(row['kind'])} **{row['name']}**\n\n"
                f"📦 Size: {utils.format_size(row['size'])}\n📁 Folder: {where}")
        await query.message.edit_text(text, reply_markup=file_menu_keyboard(row))

    # -------------------------------------------------------------- share menu
    @app.on_callback_query(filters.regex(r"^sharemenu:(\d+)$"))
    async def share_menu_cb(client, query):
        row = await db.get_owned_file(query.from_user.id, int(query.matches[0].group(1)))
        if row is None:
            await query.answer("File not found (or not yours).", show_alert=True)
            return
        await query.message.edit_text(
            f"🔗 **Share {row['name']}**\nChoose how the link should work:",
            reply_markup=share_menu_keyboard(row["id"]),
        )
        await query.answer()

    # -------------------------------------------------------------- delete
    @app.on_callback_query(filters.regex(r"^del:(\d+)$"))
    async def delete_cb(client, query):
        row = await db.get_owned_file(query.from_user.id, int(query.matches[0].group(1)))
        if row is None:
            await query.answer("File not found (or not yours).", show_alert=True)
            return
        kb = InlineKeyboardMarkup([
            [InlineKeyboardButton("🗑 Yes, delete it", callback_data=f"delok:{row['id']}"),
             InlineKeyboardButton("🔙 Cancel", callback_data=f"file:{row['id']}")],
        ])
        await query.message.edit_text(
            f"🗑 Delete **{row['name']}** forever?\n"
            "It will be removed from your drive, from the storage channel, "
            "and all its share links will stop working.",
            reply_markup=kb,
        )
        await query.answer()

    @app.on_callback_query(filters.regex(r"^delok:(\d+)$"))
    async def delete_ok_cb(client, query):
        user_id = query.from_user.id
        row = await db.delete_file(user_id, int(query.matches[0].group(1)))
        if row is None:
            await query.answer("File not found (or not yours).", show_alert=True)
            return
        msg_ids = []
        if row["storage_msg_id"]:
            msg_ids.append(row["storage_msg_id"])
        try:
            index_msg_id = row["index_msg_id"]
        except (KeyError, IndexError):
            index_msg_id = None
        if index_msg_id:
            msg_ids.append(index_msg_id)
        if msg_ids:
            try:
                await client.delete_messages(config.STORAGE_CHANNEL_ID, msg_ids)
            except Exception:
                pass  # DB is already clean; a leftover copy is harmless
                # (and /rebuild skips records whose file message is gone)
        await query.answer("Deleted 🗑")
        await render_folder(client, query, user_id, row["folder_id"], 0)
