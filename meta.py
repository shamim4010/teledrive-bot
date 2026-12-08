"""Machine-readable metadata blocks stored inside the storage channel.

Data-safety layer 2: the channel is its own backup. Every file the bot
stores gets a compact metadata record written into the storage channel:

- media kinds that support captions (document/photo/video/audio/animation)
  carry it as the stored message's CAPTION;
- voice notes and video notes cannot have captions, so the bot posts a
  small text message with the same record right after the stored message,
  with "r" pointing at the stored message's id.

Format: the literal prefix ``TD1|`` followed by compact JSON, e.g.
``TD1|{"o":111,"u":"AgAD…","n":"cat.jpg","s":2048,"k":"photo","f":"Photos","t":1700000000}``

Keys: o=owner id, u=file_unique_id, n=name, s=size, k=kind,
f=folder NAME ("" = root; names survive a rebuild, ids may not),
t=unix timestamp, r=storage message id (index-text records only).

The owner-only /rebuild command scans the channel, parses these records
and recreates any DB rows that are missing — so even a total database
loss is recoverable from Telegram itself.

Kept free of Telegram imports so it can be unit-tested offline.
"""
import json
import time

PREFIX = "TD1|"
MAX_NAME = 180  # keep the whole block well under Telegram's caption limit

# Kinds whose stored message can carry a caption. Everything else
# (voice, video_note) gets a separate index text message instead.
CAPTIONABLE_KINDS = {"document", "photo", "video", "audio", "animation"}


def encode_meta(owner_id: int, file_unique_id: str, name: str, size: int,
                kind: str, folder_name: str = "", ts: float = None,
                ref: int = None) -> str:
    """Build the TD1| metadata string for one stored file."""
    payload = {
        "o": int(owner_id),
        "u": file_unique_id,
        "n": (name or "")[:MAX_NAME],
        "s": int(size or 0),
        "k": kind,
        "f": folder_name or "",
        "t": int(ts if ts is not None else time.time()),
    }
    if ref is not None:
        payload["r"] = int(ref)
    return PREFIX + json.dumps(payload, separators=(",", ":"), ensure_ascii=False)


def parse_meta(text):
    """Parse a TD1| metadata string back into a normal dict, or None.

    Accepts the caption/text of a channel message; anything that does not
    start with the prefix, or whose JSON is broken/incomplete, yields None.
    Returned keys: owner_id, file_unique_id, name, size, kind, folder,
    ts, ref (ref is None for caption records).
    """
    if not text:
        return None
    text = text.strip()
    if not text.startswith(PREFIX):
        return None
    try:
        data = json.loads(text[len(PREFIX):])
        return {
            "owner_id": int(data["o"]),
            "file_unique_id": str(data["u"]),
            "name": str(data.get("n") or ""),
            "size": int(data.get("s") or 0),
            "kind": str(data.get("k") or "document"),
            "folder": str(data.get("f") or ""),
            "ts": data.get("t"),
            "ref": int(data["r"]) if data.get("r") is not None else None,
        }
    except (ValueError, KeyError, TypeError):
        return None
