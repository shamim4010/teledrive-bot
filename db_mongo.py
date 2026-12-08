"""MongoDB backend for the TeleDrive data layer (via motor).

Used when MONGO_URI is set (production): MongoDB Atlas' free M0 cluster
keeps the metadata index durable across Render redeploys/restarts, whose
local disk is ephemeral. db.py picks the backend; handlers only import db.

API parity with db_sqlite.py:
- same async function names and semantics,
- rows are returned as plain dicts (handlers access row["field"]),
- folder/file/share ids are small sequential INTEGERS (from a counters
  collection), exactly like SQLite AUTOINCREMENT, because the bot's
  callback data embeds them (e.g. "file:123").
"""
import re
import time

import config

ROOT = 0  # folder_id used for "no folder" / drive root

_client = None
_db = None


def _database():
    global _client, _db
    if _db is None:
        from motor.motor_asyncio import AsyncIOMotorClient

        _client = AsyncIOMotorClient(config.MONGO_URI)
        _db = _client[config.MONGO_DB]
    return _db


def _clean(doc):
    """Strip Mongo's _id from a fetched document (we expose our own id)."""
    if doc is None:
        return None
    doc = dict(doc)
    doc.pop("_id", None)
    return doc


async def _next_id(counter: str) -> int:
    from pymongo import ReturnDocument

    doc = await _database().counters.find_one_and_update(
        {"_id": counter},
        {"$inc": {"seq": 1}},
        upsert=True,
        return_document=ReturnDocument.AFTER,
    )
    return int(doc["seq"])


async def init_db():
    db = _database()
    await db.shares.create_index("token", unique=True)
    await db.files.create_index([("user_id", 1), ("folder_id", 1)])
    await db.files.create_index([("user_id", 1), ("file_unique_id", 1)])
    await db.folders.create_index([("user_id", 1), ("parent_id", 1)])


# ------------------------------------------------------------------ users

async def ensure_user(user_id: int, username: str = None, first_name: str = None):
    await _database().users.update_one(
        {"user_id": user_id},
        {
            "$set": {"username": username, "first_name": first_name},
            "$setOnInsert": {"user_id": user_id, "joined_at": time.time()},
        },
        upsert=True,
    )


# ------------------------------------------------------------------ folders

async def create_folder(user_id: int, name: str, parent_id: int = ROOT) -> int:
    folder_id = await _next_id("folders")
    await _database().folders.insert_one({
        "id": folder_id,
        "user_id": user_id,
        "name": name.strip(),
        "parent_id": parent_id,
        "created_at": time.time(),
    })
    return folder_id


async def list_folders(user_id: int, parent_id: int = ROOT):
    cur = _database().folders.find({"user_id": user_id, "parent_id": parent_id})
    rows = [_clean(doc) async for doc in cur]
    rows.sort(key=lambda r: (r.get("name") or "").lower())
    return rows


async def get_folder(user_id: int, folder_id: int):
    if folder_id == ROOT:
        return None
    return _clean(await _database().folders.find_one(
        {"id": folder_id, "user_id": user_id}))


async def rename_folder(user_id: int, folder_id: int, name: str) -> bool:
    res = await _database().folders.update_one(
        {"id": folder_id, "user_id": user_id}, {"$set": {"name": name.strip()}}
    )
    return res.matched_count > 0


async def delete_folder(user_id: int, folder_id: int) -> bool:
    """Delete a folder. Its files and subfolders move to the parent folder
    (nothing is lost), and share links pointing at the folder are removed."""
    folder = await get_folder(user_id, folder_id)
    if folder is None:
        return False
    parent_id = folder["parent_id"]
    db = _database()
    await db.files.update_many(
        {"user_id": user_id, "folder_id": folder_id},
        {"$set": {"folder_id": parent_id}},
    )
    await db.folders.update_many(
        {"user_id": user_id, "parent_id": folder_id},
        {"$set": {"parent_id": parent_id}},
    )
    await db.shares.delete_many({"owner_id": user_id, "folder_id": folder_id})
    res = await db.folders.delete_one({"id": folder_id, "user_id": user_id})
    return res.deleted_count > 0


# ------------------------------------------------------------------ files

async def find_by_unique(user_id: int, file_unique_id: str):
    return _clean(await _database().files.find_one(
        {"user_id": user_id, "file_unique_id": file_unique_id}))


async def add_file(user_id: int, folder_id: int, file_id: str, file_unique_id: str,
                   storage_msg_id: int, name: str, kind: str, size: int, mime: str = None,
                   index_msg_id: int = None, created_at: float = None) -> int:
    file_row_id = await _next_id("files")
    await _database().files.insert_one({
        "id": file_row_id,
        "user_id": user_id,
        "folder_id": folder_id,
        "file_id": file_id,
        "file_unique_id": file_unique_id,
        "storage_msg_id": storage_msg_id,
        "index_msg_id": index_msg_id,
        "name": name,
        "kind": kind,
        "size": int(size or 0),
        "mime": mime,
        "starred": 0,
        "created_at": created_at if created_at is not None else time.time(),
    })
    return file_row_id


async def get_file(file_row_id: int):
    return _clean(await _database().files.find_one({"id": file_row_id}))


async def get_owned_file(user_id: int, file_row_id: int):
    return _clean(await _database().files.find_one(
        {"id": file_row_id, "user_id": user_id}))


async def list_files(user_id: int, folder_id: int, limit: int, offset: int):
    cur = (_database().files.find({"user_id": user_id, "folder_id": folder_id})
           .sort("created_at", -1).skip(offset).limit(limit))
    return [_clean(doc) async for doc in cur]


async def count_files(user_id: int, folder_id: int = None) -> int:
    query = {"user_id": user_id}
    if folder_id is not None:
        query["folder_id"] = folder_id
    return await _database().files.count_documents(query)


async def search_files(user_id: int, query: str, limit: int = 20):
    cur = (_database().files.find({
        "user_id": user_id,
        "name": {"$regex": re.escape(query), "$options": "i"},
    }).sort("created_at", -1).limit(limit))
    return [_clean(doc) async for doc in cur]


async def starred_files(user_id: int, limit: int = 50):
    cur = (_database().files.find({"user_id": user_id, "starred": 1})
           .sort("created_at", -1).limit(limit))
    return [_clean(doc) async for doc in cur]


async def recent_files(user_id: int, limit: int = 10):
    cur = (_database().files.find({"user_id": user_id})
           .sort("created_at", -1).limit(limit))
    return [_clean(doc) async for doc in cur]


async def files_in_folder_any_owner(folder_id: int, owner_id: int, limit: int = 100):
    """Files of a folder, used when delivering a folder share link."""
    cur = _database().files.find(
        {"user_id": owner_id, "folder_id": folder_id}).limit(limit)
    rows = [_clean(doc) async for doc in cur]
    rows.sort(key=lambda r: (r.get("name") or "").lower())
    return rows


async def set_starred(user_id: int, file_row_id: int, starred: bool) -> bool:
    res = await _database().files.update_one(
        {"id": file_row_id, "user_id": user_id},
        {"$set": {"starred": 1 if starred else 0}},
    )
    return res.matched_count > 0


async def rename_file(user_id: int, file_row_id: int, name: str) -> bool:
    res = await _database().files.update_one(
        {"id": file_row_id, "user_id": user_id},
        {"$set": {"name": name.strip()}},
    )
    return res.matched_count > 0


async def move_file(user_id: int, file_row_id: int, folder_id: int) -> bool:
    res = await _database().files.update_one(
        {"id": file_row_id, "user_id": user_id},
        {"$set": {"folder_id": folder_id}},
    )
    return res.matched_count > 0


async def delete_file(user_id: int, file_row_id: int):
    """Delete the row (and its share links). Returns the row that was deleted
    so the caller can also delete the message from the storage channel."""
    row = await get_owned_file(user_id, file_row_id)
    if row is None:
        return None
    db = _database()
    await db.shares.delete_many({"file_id": file_row_id})
    await db.files.delete_one({"id": file_row_id, "user_id": user_id})
    return row


# ------------------------------------------------------------------ shares

async def create_share(token: str, owner_id: int, file_id: int = None, folder_id: int = None,
                       password_hash: str = None, salt: str = None, expires_at: float = None) -> int:
    share_id = await _next_id("shares")
    await _database().shares.insert_one({
        "id": share_id,
        "token": token,
        "owner_id": owner_id,
        "file_id": file_id,
        "folder_id": folder_id,
        "password_hash": password_hash,
        "salt": salt,
        "expires_at": expires_at,
        "created_at": time.time(),
    })
    return share_id


async def get_share(token: str):
    return _clean(await _database().shares.find_one({"token": token}))


async def get_share_by_id(share_id: int):
    return _clean(await _database().shares.find_one({"id": share_id}))


async def delete_share(owner_id: int, share_id: int) -> bool:
    res = await _database().shares.delete_one({"id": share_id, "owner_id": owner_id})
    return res.deleted_count > 0


# ------------------------------------------------------------------ stats

async def user_stats(user_id: int):
    db = _database()
    count = await db.files.count_documents({"user_id": user_id})
    total = 0
    by_kind = []
    pipeline = [
        {"$match": {"user_id": user_id}},
        {"$group": {"_id": "$kind", "count": {"$sum": 1}, "total": {"$sum": "$size"}}},
        {"$sort": {"count": -1}},
    ]
    async for doc in db.files.aggregate(pipeline):
        by_kind.append({"kind": doc["_id"], "count": doc["count"], "total": doc["total"]})
        total += doc["total"]
    folders = await db.folders.count_documents({"user_id": user_id})
    return {"count": count, "total_size": total, "by_kind": by_kind, "folders": folders}


async def global_stats():
    db = _database()
    users = await db.users.count_documents({})
    count = await db.files.count_documents({})
    total = 0
    pipeline = [{"$group": {"_id": None, "total": {"$sum": "$size"}}}]
    async for doc in db.files.aggregate(pipeline):
        total = doc["total"]
    shares = await db.shares.count_documents({})
    return {"users": users, "count": count, "total_size": total, "shares": shares}


# ------------------------------------------------------------------ backup

async def export_all() -> dict:
    """Dump every collection as plain dicts (used by the owner /backup)."""
    db = _database()
    out = {}
    for name in ("users", "folders", "files", "shares"):
        out[name] = [_clean(doc) async for doc in db[name].find({})]
    return out
