"""Routes plain text messages to whatever prompt the user is answering
(new folder name, rename, search query, share passwords...).

Registered in handler group -1 so it runs before the other message
handlers. When a user has a pending prompt and sends plain text (not a
command), the text is consumed here and propagation is stopped.
"""
from pyrogram import filters

import db
import utils
from . import share as share_logic
from . import state
from .common import refresh_metadata
from .files import render_folder  # noqa: F401  (re-exported convenience)
from .search import show_results


async def _handle(client, message, pending):
    user_id = message.from_user.id
    text = (message.text or "").strip()
    action = pending.get("action")

    if action == "new_folder":
        if not text:
            await message.reply_text("Please type a folder name.")
            return
        folder_id = await db.create_folder(user_id, text[:60], pending.get("parent_id", 0))
        state.pending_input.pop(user_id, None)
        await message.reply_text(f"📁 Folder **{text[:60]}** created.")
        state.set_folder(user_id, folder_id)
        return

    if action == "rename_folder":
        folder = await db.get_folder(user_id, pending["folder_id"])
        if folder is None:
            state.pending_input.pop(user_id, None)
            await message.reply_text("That folder no longer exists.")
            return
        await db.rename_folder(user_id, folder["id"], text[:60])
        state.pending_input.pop(user_id, None)
        # Keep the rebuild records of every file inside in sync.
        for row in await db.files_in_folder_any_owner(folder["id"], user_id, limit=1000):
            await refresh_metadata(client, row, text[:60])
        await message.reply_text(f"✏️ Folder renamed to **{text[:60]}**.")
        return

    if action == "rename_file":
        row = await db.get_owned_file(user_id, pending["file_id"])
        if row is None:
            state.pending_input.pop(user_id, None)
            await message.reply_text("That file no longer exists.")
            return
        await db.rename_file(user_id, row["id"], text[:120])
        state.pending_input.pop(user_id, None)
        row = await db.get_owned_file(user_id, row["id"])
        if row is not None:
            folder = await db.get_folder(user_id, row["folder_id"]) if row["folder_id"] else None
            await refresh_metadata(client, row, folder["name"] if folder else "")
        await message.reply_text(f"✏️ Renamed to **{text[:120]}**.")
        return

    if action == "search":
        state.pending_input.pop(user_id, None)
        rows = await db.search_files(user_id, text)
        await show_results(message, f"🔍 Results for “{text}”", rows,
                           "No files match that name.")
        return

    if action == "share_password":
        # The user is creating a password-protected share link.
        state.pending_input.pop(user_id, None)
        if len(text) < 4:
            await message.reply_text("⚠️ Password too short (min 4 characters). Tap Share again to retry.")
            return
        await share_logic.create_file_share(
            client, message, user_id, pending["file_id"], expiry="never", password=text
        )
        return

    if action == "share_unlock":
        share = await db.get_share(pending["token"])
        if share is None:
            state.pending_input.pop(user_id, None)
            await message.reply_text("❌ This share link is invalid or was deleted.")
            return
        if utils.verify_password(text, share["password_hash"], share["salt"]):
            state.pending_input.pop(user_id, None)
            state.unlocked_shares.add((user_id, pending["token"]))
            await message.reply_text("🔓 Password accepted.")
            await share_logic._deliver_share(client, message, share)
        else:
            await message.reply_text("❌ Wrong password, try again (or send /start to cancel):")
        return

    # Unknown action: clear it so the user is never stuck.
    state.pending_input.pop(user_id, None)


def register(app):

    @app.on_message(filters.text & filters.private, group=-1)
    async def pending_input_handler(client, message):
        user_id = message.from_user.id
        pending = state.pending_input.get(user_id)
        if pending is None:
            return  # nothing pending: let other handlers see the message
        if (message.text or "").startswith("/"):
            # A command cancels the pending prompt.
            state.pending_input.pop(user_id, None)
            return
        await _handle(client, message, pending)
        message.stop_propagation()
