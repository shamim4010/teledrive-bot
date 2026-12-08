"""Shared helpers: keyboards, icons, media extraction, file delivery."""
from pyrogram.types import InlineKeyboardButton, InlineKeyboardMarkup

import config
import meta

PAGE_SIZE = 8

KIND_ICONS = {
    "document": "📄",
    "photo": "🖼️",
    "video": "🎬",
    "audio": "🎵",
    "voice": "🎤",
    "animation": "🎞️",
    "video_note": "📹",
    "sticker": "🌟",
}


def icon_for(kind: str) -> str:
    return KIND_ICONS.get(kind, "📁")


def home_keyboard() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup([
        [InlineKeyboardButton("📁 My Files", callback_data="browse:0:0"),
         InlineKeyboardButton("⬆️ Upload", callback_data="upload_hint")],
        [InlineKeyboardButton("🔍 Search", callback_data="search"),
         InlineKeyboardButton("⭐ Starred", callback_data="starred")],
        [InlineKeyboardButton("🕑 Recent", callback_data="recent"),
         InlineKeyboardButton("📊 Stats", callback_data="stats")],
        [InlineKeyboardButton("❓ Help", callback_data="help")],
    ])


def back_home_row():
    return [InlineKeyboardButton("🏠 Home", callback_data="home")]


def file_button(row) -> InlineKeyboardButton:
    star = "⭐ " if row["starred"] else ""
    return InlineKeyboardButton(
        f"{star}{icon_for(row['kind'])} {row['name']}"[:60],
        callback_data=f"file:{row['id']}",
    )


def extract_media(message):
    """Return (kind, file_id, file_unique_id, name, size, mime) or None.

    Works for document / photo / video / audio / voice / animation /
    video_note messages. Telegram already gives us a file_id for each, so
    the bot never downloads a single byte.
    """
    doc = message.document
    if doc:
        return ("document", doc.file_id, doc.file_unique_id,
                doc.file_name or "document", doc.file_size or 0, doc.mime_type)
    if message.photo:
        p = message.photo
        return ("photo", p.file_id, p.file_unique_id,
                f"photo_{message.id}.jpg", p.file_size or 0, "image/jpeg")
    if message.video:
        v = message.video
        return ("video", v.file_id, v.file_unique_id,
                v.file_name or f"video_{message.id}.mp4", v.file_size or 0, v.mime_type)
    if message.audio:
        a = message.audio
        name = a.file_name or (f"{a.performer} - {a.title}" if a.title else f"audio_{message.id}.mp3")
        return ("audio", a.file_id, a.file_unique_id, name, a.file_size or 0, a.mime_type)
    if message.voice:
        v = message.voice
        return ("voice", v.file_id, v.file_unique_id,
                f"voice_{message.id}.ogg", v.file_size or 0, v.mime_type)
    if message.animation:
        a = message.animation
        return ("animation", a.file_id, a.file_unique_id,
                a.file_name or f"animation_{message.id}.mp4", a.file_size or 0, a.mime_type)
    if message.video_note:
        v = message.video_note
        return ("video_note", v.file_id, v.file_unique_id,
                f"video_note_{message.id}.mp4", v.file_size or 0, None)
    return None


_SEND_METHODS = {
    "document": ("send_document", "document"),
    "photo": ("send_photo", "photo"),
    "video": ("send_video", "video"),
    "audio": ("send_audio", "audio"),
    "voice": ("send_voice", "voice"),
    "animation": ("send_animation", "animation"),
    "video_note": ("send_video_note", "video_note"),
}


async def attach_metadata(client, storage_msg_id: int, kind: str, owner_id: int,
                          file_unique_id: str, name: str, size: int, folder_name: str):
    """Write the TD1 rebuild record for a freshly stored message.

    Captionable media gets the record as the stored message's caption;
    voice notes / video notes (no captions) get a small index text
    message instead. Returns the index message id, or None when the
    caption route was used (or every attempt failed — the file still
    works, it just cannot be rebuilt from the channel).
    """
    if kind in meta.CAPTIONABLE_KINDS:
        try:
            await client.edit_message_caption(
                config.STORAGE_CHANNEL_ID, storage_msg_id,
                meta.encode_meta(owner_id, file_unique_id, name, size, kind, folder_name),
            )
            return None
        except Exception:
            pass  # fall through to the index-message route
    try:
        sent = await client.send_message(
            config.STORAGE_CHANNEL_ID,
            meta.encode_meta(owner_id, file_unique_id, name, size, kind,
                             folder_name, ref=storage_msg_id),
        )
        return sent.id
    except Exception:
        return None


async def refresh_metadata(client, row, folder_name: str):
    """Re-write a stored file's TD1 record after a rename/move, so a
    later /rebuild restores the current name and folder. Best-effort."""
    if not row["storage_msg_id"]:
        return
    try:
        index_msg_id = row["index_msg_id"]
    except (KeyError, IndexError):
        index_msg_id = None
    try:
        if row["kind"] in meta.CAPTIONABLE_KINDS:
            await client.edit_message_caption(
                config.STORAGE_CHANNEL_ID, row["storage_msg_id"],
                meta.encode_meta(row["user_id"], row["file_unique_id"], row["name"],
                                 row["size"], row["kind"], folder_name,
                                 ts=row["created_at"]),
            )
        elif index_msg_id:
            await client.edit_message_text(
                config.STORAGE_CHANNEL_ID, index_msg_id,
                meta.encode_meta(row["user_id"], row["file_unique_id"], row["name"],
                                 row["size"], row["kind"], folder_name,
                                 ts=row["created_at"], ref=row["storage_msg_id"]),
            )
    except Exception:
        pass  # a stale record only affects rebuild fidelity, never the file


async def deliver_file(client, chat_id: int, row) -> bool:
    """Send a stored file to a chat.

    First choice: copy the stored message straight out of the storage
    channel (works for every type). The stored caption is the TD1 rebuild
    record, so it is replaced with the file's name — users never see the
    machine-readable block. Fallback: re-send by file_id.
    Returns True on success.
    """
    if row["storage_msg_id"]:
        try:
            kwargs = {}
            if row["kind"] in meta.CAPTIONABLE_KINDS:
                kwargs["caption"] = row["name"]
            await client.copy_message(
                chat_id=chat_id,
                from_chat_id=config.STORAGE_CHANNEL_ID,
                message_id=row["storage_msg_id"],
                **kwargs,
            )
            return True
        except Exception:
            pass  # fall through to the file_id route
    method = _SEND_METHODS.get(row["kind"])
    if method is None:
        return False
    func_name, kwarg = method
    try:
        await getattr(client, func_name)(chat_id, **{kwarg: row["file_id"]})
        return True
    except Exception:
        return False
