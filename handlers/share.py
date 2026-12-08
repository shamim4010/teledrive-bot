"""Share links: creation, opening, password unlock, folder shares.

A share link is a Telegram deep link:  https://t.me/<bot>?start=share_<token>
The token is generated with the `secrets` module (unguessable). Opening the
link delivers the file straight from the bot - the receiver never touches
the storage channel.
"""
import time

from pyrogram import filters
from pyrogram.types import InlineKeyboardButton, InlineKeyboardMarkup

import db
import utils
from . import state
from .common import deliver_file, file_button, icon_for

EXPIRY_LABELS = {"never": "never expires", "24h": "expires in 24 hours", "7d": "expires in 7 days"}


# ------------------------------------------------------------------ creation

def share_menu_keyboard(file_row_id: int) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup([
        [InlineKeyboardButton("🔗 Link — never expires", callback_data=f"shnew:{file_row_id}:never")],
        [InlineKeyboardButton("⏰ Link — 24 hours", callback_data=f"shnew:{file_row_id}:24h"),
         InlineKeyboardButton("⏰ Link — 7 days", callback_data=f"shnew:{file_row_id}:7d")],
        [InlineKeyboardButton("🔐 Password-protected link", callback_data=f"shpw:{file_row_id}")],
        [InlineKeyboardButton("🔙 Back to file", callback_data=f"file:{file_row_id}")],
    ])


async def _bot_username(client) -> str:
    me = await client.get_me()
    return me.username


async def create_file_share(client, query_or_message, owner_id: int, file_row_id: int,
                            expiry: str = "never", password: str = None):
    """Create a share row for a file and show the link. Works from both a
    callback query and a plain message (password flow ends in a message)."""
    row = await db.get_owned_file(owner_id, file_row_id)
    if row is None:
        return
    pw_hash = salt = None
    if password:
        pw_hash, salt = utils.hash_password(password)
    token = utils.new_token()
    await db.create_share(
        token=token, owner_id=owner_id, file_id=file_row_id,
        password_hash=pw_hash, salt=salt,
        expires_at=utils.expiry_timestamp(expiry),
    )
    username = await _bot_username(client)
    link = f"https://t.me/{username}?start=share_{token}"
    lock = "🔐 Password-protected. " if password else ""
    text = (f"🔗 **Share link ready** for {icon_for(row['kind'])} {row['name']}\n\n"
            f"`{link}`\n\n{lock}⏰ {EXPIRY_LABELS.get(expiry, 'never expires').capitalize()}.\n"
            "Anyone with the link receives the file from this bot.")
    kb = InlineKeyboardMarkup([[InlineKeyboardButton("🔙 Back to file", callback_data=f"file:{file_row_id}")]])
    if hasattr(query_or_message, "message") and query_or_message.message is not None and hasattr(query_or_message, "answer"):
        await query_or_message.message.edit_text(text, reply_markup=kb)
        await query_or_message.answer("Link created")
    else:
        await query_or_message.reply_text(text, reply_markup=kb)


async def create_folder_share(client, query, owner_id: int, folder_id: int, folder_name: str):
    token = utils.new_token()
    await db.create_share(token=token, owner_id=owner_id, folder_id=folder_id)
    username = await _bot_username(client)
    link = f"https://t.me/{username}?start=share_{token}"
    text = (f"🔗 **Folder share link ready** for 📁 {folder_name}\n\n`{link}`\n\n"
            "Anyone with the link sees the files in this folder and can download any of them.")
    kb = InlineKeyboardMarkup([[InlineKeyboardButton("🔙 Back to folder", callback_data=f"browse:{folder_id}:0")]])
    await query.message.edit_text(text, reply_markup=kb)
    await query.answer("Link created")


# ------------------------------------------------------------------ opening

async def handle_share_open(client, message, token: str):
    """Called from /start when someone opens a share deep link."""
    user_id = message.from_user.id
    share = await db.get_share(token)
    if share is None:
        await message.reply_text("❌ This share link is invalid or was deleted.")
        return
    if utils.is_expired(share["expires_at"]):
        await message.reply_text("⏰ This share link has expired.")
        return
    if share["password_hash"] and (user_id, token) not in state.unlocked_shares:
        state.pending_input[user_id] = {"action": "share_unlock", "token": token}
        await message.reply_text("🔐 This file is password-protected.\nPlease type the password:")
        return
    await _deliver_share(client, message, share)


async def _deliver_share(client, message, share):
    chat_id = message.chat.id
    if share["file_id"] is not None:
        row = await db.get_file(share["file_id"])
        if row is None:
            await message.reply_text("❌ The shared file no longer exists.")
            return
        await message.reply_text(f"📥 Shared with you: {icon_for(row['kind'])} **{row['name']}** ({utils.format_size(row['size'])})")
        if not await deliver_file(client, chat_id, row):
            await message.reply_text("⚠️ Sorry, the file could not be delivered right now.")
        return
    # Folder share: show a pick-list.
    folder_id = share["folder_id"]
    owner_id = share["owner_id"]
    folder = await db.get_folder(owner_id, folder_id) if folder_id else None
    folder_name = folder["name"] if folder else "Shared files"
    rows = await db.files_in_folder_any_owner(folder_id, owner_id)
    if not rows:
        await message.reply_text(f"📁 **{folder_name}** is empty.")
        return
    buttons = [[InlineKeyboardButton(
        f"{icon_for(r['kind'])} {r['name']}"[:60],
        callback_data=f"shget:{share['id']}:{r['id']}",
    )] for r in rows]
    await message.reply_text(
        f"📁 **{folder_name}** — tap a file to receive it:",
        reply_markup=InlineKeyboardMarkup(buttons),
    )


def register(app):

    @app.on_callback_query(filters.regex(r"^shget:(\d+):(\d+)$"))
    async def share_get_cb(client, query):
        share_id, file_row_id = int(query.matches[0].group(1)), int(query.matches[0].group(2))
        # Re-validate the share: it must exist, be unexpired, and the file
        # must actually live in the shared folder of the share owner.
        share = await db.get_share_by_id(share_id)
        if share is None or utils.is_expired(share["expires_at"]) or share["folder_id"] is None:
            await query.answer("This share link is no longer valid.", show_alert=True)
            return
        if share["password_hash"] and (query.from_user.id, share["token"]) not in state.unlocked_shares:
            await query.answer("🔐 Unlock this share with its password first.", show_alert=True)
            return
        row = await db.get_file(file_row_id)
        if row is None or row["user_id"] != share["owner_id"] or row["folder_id"] != share["folder_id"]:
            await query.answer("That file is not part of this share.", show_alert=True)
            return
        await query.answer("Sending…")
        if not await deliver_file(client, query.message.chat.id, row):
            await client.send_message(query.message.chat.id, "⚠️ The file could not be delivered right now.")

    @app.on_callback_query(filters.regex(r"^shnew:(\d+):(never|24h|7d)$"))
    async def share_new_cb(client, query):
        file_row_id, expiry = int(query.matches[0].group(1)), query.matches[0].group(2)
        await create_file_share(client, query, query.from_user.id, file_row_id, expiry=expiry)

    @app.on_callback_query(filters.regex(r"^shpw:(\d+)$"))
    async def share_password_cb(client, query):
        file_row_id = int(query.matches[0].group(1))
        row = await db.get_owned_file(query.from_user.id, file_row_id)
        if row is None:
            await query.answer("Not your file.", show_alert=True)
            return
        state.pending_input[query.from_user.id] = {"action": "share_password", "file_id": file_row_id}
        await query.message.edit_text(
            f"🔐 Type the password for the share link of **{row['name']}**.\n"
            "Anyone opening the link must type this password before getting the file.\n"
            "The link itself will never expire."
        )
        await query.answer()

    @app.on_callback_query(filters.regex(r"^shfolder:(\d+)$"))
    async def share_folder_cb(client, query):
        folder_id = int(query.matches[0].group(1))
        user_id = query.from_user.id
        if folder_id == 0:
            await create_folder_share(client, query, user_id, 0, "Root (all top-level files)")
            return
        folder = await db.get_folder(user_id, folder_id)
        if folder is None:
            await query.answer("Folder not found.", show_alert=True)
            return
        await create_folder_share(client, query, user_id, folder_id, folder["name"])
