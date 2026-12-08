"""Owner-only data-safety commands.

/backup  — export the whole metadata index (users/folders/files/shares)
           as a JSON file, sent to the owner in Telegram.
/rebuild — scan the storage channel, parse the TD1 metadata records the
           bot writes on every upload (see meta.py), and recreate any
           file/folder rows missing from the database. This makes even a
           total database loss recoverable from Telegram itself.
"""
import io
import json
import time

from pyrogram import filters

import config
import db
import meta
from .common import extract_media


def _is_owner(message) -> bool:
    return (message.from_user is not None
            and config.OWNER_ID != 0
            and message.from_user.id == config.OWNER_ID)


async def _folder_id_for(owner_id: int, folder_name: str, cache: dict) -> int:
    """Resolve a folder NAME from a rebuild record to a folder id,
    reusing an existing root folder of that name or creating it."""
    if not folder_name:
        return 0
    key = (owner_id, folder_name)
    if key in cache:
        return cache[key]
    folder_id = 0
    for folder in await db.list_folders(owner_id, 0):
        if folder["name"] == folder_name:
            folder_id = folder["id"]
            break
    if not folder_id:
        folder_id = await db.create_folder(owner_id, folder_name)
    cache[key] = folder_id
    return folder_id


def register(app):

    @app.on_message(filters.command("backup") & filters.private)
    async def backup_cmd(client, message):
        if not _is_owner(message):
            await message.reply_text("🔒 This command is for the bot owner only.")
            return
        data = await db.export_all()
        payload = {
            "app": "TeleDrive",
            "backend": db.BACKEND,
            "exported_at": time.time(),
            **data,
        }
        raw = json.dumps(payload, indent=2, ensure_ascii=False, default=str).encode("utf-8")
        stamp = time.strftime("%Y%m%d-%H%M%S")
        bio = io.BytesIO(raw)
        bio.name = f"teledrive-backup-{stamp}.json"
        await message.reply_document(
            bio,
            caption=(
                "🛟 **TeleDrive metadata backup**\n"
                f"👥 Users: {len(data['users'])} · 📁 Folders: {len(data['folders'])} · "
                f"🗂 Files: {len(data['files'])} · 🔗 Shares: {len(data['shares'])}\n"
                f"Backend: {db.BACKEND}"
            ),
        )

    @app.on_message(filters.command("rebuild") & filters.private)
    async def rebuild_cmd(client, message):
        if not _is_owner(message):
            await message.reply_text("🔒 This command is for the bot owner only.")
            return
        status = await message.reply_text("🧱 Scanning the storage channel…")

        # Pass 1: walk the whole channel history. TD1 records live either
        # in a media message's caption (pointing at that same message) or
        # in a small index text message (its "r" points at the media one).
        media_by_id = {}   # storage msg id -> extract_media() tuple
        records = {}       # storage msg id -> parsed TD1 record
        scanned = 0
        async for msg in client.get_chat_history(config.STORAGE_CHANNEL_ID):
            scanned += 1
            parsed = meta.parse_meta(msg.caption or msg.text)
            if parsed is not None:
                target = parsed["ref"] if parsed["ref"] is not None else msg.id
                records[target] = parsed
                if parsed["ref"] is None:
                    media = extract_media(msg)
                    if media is not None:
                        media_by_id[msg.id] = media
                continue
            media = extract_media(msg)
            if media is not None:
                media_by_id[msg.id] = media

        # Pass 2: recreate whatever the DB is missing.
        restored = already = orphaned = 0
        folder_cache = {}
        for target_id, rec in records.items():
            media = media_by_id.get(target_id)
            if media is None:
                # The record outlived its file message (file was deleted):
                # nothing to restore.
                orphaned += 1
                continue
            kind, file_id, unique_id, name, size, mime = media
            owner_id = rec["owner_id"]
            if await db.find_by_unique(owner_id, unique_id) is not None:
                already += 1
                continue
            await db.ensure_user(owner_id)
            folder_id = await _folder_id_for(owner_id, rec["folder"], folder_cache)
            await db.add_file(
                owner_id, folder_id, file_id, unique_id, target_id,
                rec["name"] or name, rec["kind"] or kind,
                rec["size"] or size, mime,
                created_at=rec["ts"] or None,
            )
            restored += 1

        no_meta = len(media_by_id) - sum(
            1 for target_id in records if target_id in media_by_id)
        await status.edit_text(
            "🧱 **Rebuild complete**\n"
            f"📨 Channel messages scanned: {scanned}\n"
            f"🗂 Stored files found: {len(media_by_id)}\n"
            f"✅ Already in the database: {already}\n"
            f"♻️ Restored from the channel: {restored}\n"
            f"👻 Records whose file was deleted: {orphaned}\n"
            f"❔ Files without a rebuild record (stored before this "
            f"feature existed): {no_meta}"
        )
