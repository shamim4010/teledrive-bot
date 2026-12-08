"""SQLite backend for the TeleDrive data layer (via aiosqlite).

This is the default backend, used when MONGO_URI is not set (local dev and
the offline tests). db.py picks the backend; handlers only ever import db.
See db_mongo.py for the durable production backend with the same API.

Schema
------
users   : one row per Telegram user who started the bot
folders : one level of folders is all the UI needs, but parent_id is stored
          anyway so subfolders work if you want them later (0 = root)
files   : metadata for every stored file. The actual bytes never touch this
          server - the file lives in the storage channel and is re-sent by
          copying the stored message / using its file_id.
shares  : public share links (deep links). A share points at ONE file
          (file_id set) or ONE folder (folder_id set).
"""
import time

import aiosqlite

import config

ROOT = 0  # folder_id used for "no folder" / drive root

SCHEMA = """
CREATE TABLE IF NOT EXISTS users (
    user_id    INTEGER PRIMARY KEY,
    username   TEXT,
    first_name TEXT,
    joined_at  REAL
);
CREATE TABLE IF NOT EXISTS folders (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id    INTEGER NOT NULL,
    name       TEXT NOT NULL,
    parent_id  INTEGER NOT NULL DEFAULT 0,
    created_at REAL
);
CREATE TABLE IF NOT EXISTS files (
    id             INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id        INTEGER NOT NULL,
    folder_id      INTEGER NOT NULL DEFAULT 0,
    file_id        TEXT NOT NULL,
    file_unique_id TEXT NOT NULL,
    storage_msg_id INTEGER,
    index_msg_id   INTEGER,
    name           TEXT NOT NULL,
    kind           TEXT NOT NULL,
    size           INTEGER NOT NULL DEFAULT 0,
    mime           TEXT,
    starred        INTEGER NOT NULL DEFAULT 0,
    created_at     REAL
);
CREATE INDEX IF NOT EXISTS idx_files_user_folder ON files(user_id, folder_id);
CREATE INDEX IF NOT EXISTS idx_files_unique ON files(user_id, file_unique_id);
CREATE TABLE IF NOT EXISTS shares (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    token         TEXT UNIQUE NOT NULL,
    owner_id      INTEGER NOT NULL,
    file_id       INTEGER,
    folder_id     INTEGER,
    password_hash TEXT,
    salt          TEXT,
    expires_at    REAL,
    created_at    REAL
);
"""


from contextlib import asynccontextmanager


@asynccontextmanager
async def _db():
    """Yield a fresh connection with row_factory set.

    A new connection per call keeps things simple and race-free at v1
    scale. NOTE: aiosqlite only allows row_factory to be set once the
    connection is open, hence it happens inside the `async with` here -
    always use `async with _db() as db:`.
    """
    async with aiosqlite.connect(config.DB_PATH) as db:
        db.row_factory = aiosqlite.Row
        yield db


async def init_db():
    async with _db() as db:
        await db.executescript(SCHEMA)
        # Migration for databases created before index_msg_id existed.
        cur = await db.execute("PRAGMA table_info(files)")
        cols = {row["name"] for row in await cur.fetchall()}
        if "index_msg_id" not in cols:
            await db.execute("ALTER TABLE files ADD COLUMN index_msg_id INTEGER")
        await db.commit()


# ------------------------------------------------------------------ users

async def ensure_user(user_id: int, username: str = None, first_name: str = None):
    async with _db() as db:
        await db.execute(
            "INSERT INTO users(user_id, username, first_name, joined_at) VALUES(?,?,?,?) "
            "ON CONFLICT(user_id) DO UPDATE SET username=excluded.username, first_name=excluded.first_name",
            (user_id, username, first_name, time.time()),
        )
        await db.commit()


# ------------------------------------------------------------------ folders

async def create_folder(user_id: int, name: str, parent_id: int = ROOT) -> int:
    async with _db() as db:
        cur = await db.execute(
            "INSERT INTO folders(user_id, name, parent_id, created_at) VALUES(?,?,?,?)",
            (user_id, name.strip(), parent_id, time.time()),
        )
        await db.commit()
        return cur.lastrowid


async def list_folders(user_id: int, parent_id: int = ROOT):
    async with _db() as db:
        cur = await db.execute(
            "SELECT * FROM folders WHERE user_id=? AND parent_id=? ORDER BY name COLLATE NOCASE",
            (user_id, parent_id),
        )
        return await cur.fetchall()


async def get_folder(user_id: int, folder_id: int):
    if folder_id == ROOT:
        return None
    async with _db() as db:
        cur = await db.execute(
            "SELECT * FROM folders WHERE id=? AND user_id=?", (folder_id, user_id)
        )
        return await cur.fetchone()


async def rename_folder(user_id: int, folder_id: int, name: str) -> bool:
    async with _db() as db:
        cur = await db.execute(
            "UPDATE folders SET name=? WHERE id=? AND user_id=?",
            (name.strip(), folder_id, user_id),
        )
        await db.commit()
        return cur.rowcount > 0


async def delete_folder(user_id: int, folder_id: int) -> bool:
    """Delete a folder. Its files and subfolders move to the parent folder
    (nothing is lost), and share links pointing at the folder are removed."""
    folder = await get_folder(user_id, folder_id)
    if folder is None:
        return False
    parent_id = folder["parent_id"]
    async with _db() as db:
        await db.execute(
            "UPDATE files SET folder_id=? WHERE user_id=? AND folder_id=?",
            (parent_id, user_id, folder_id),
        )
        await db.execute(
            "UPDATE folders SET parent_id=? WHERE user_id=? AND parent_id=?",
            (parent_id, user_id, folder_id),
        )
        await db.execute(
            "DELETE FROM shares WHERE owner_id=? AND folder_id=?", (user_id, folder_id)
        )
        cur = await db.execute(
            "DELETE FROM folders WHERE id=? AND user_id=?", (folder_id, user_id)
        )
        await db.commit()
        return cur.rowcount > 0


# ------------------------------------------------------------------ files

async def find_by_unique(user_id: int, file_unique_id: str):
    async with _db() as db:
        cur = await db.execute(
            "SELECT * FROM files WHERE user_id=? AND file_unique_id=?",
            (user_id, file_unique_id),
        )
        return await cur.fetchone()


async def add_file(user_id: int, folder_id: int, file_id: str, file_unique_id: str,
                   storage_msg_id: int, name: str, kind: str, size: int, mime: str = None,
                   index_msg_id: int = None, created_at: float = None) -> int:
    async with _db() as db:
        cur = await db.execute(
            "INSERT INTO files(user_id, folder_id, file_id, file_unique_id, storage_msg_id,"
            " index_msg_id, name, kind, size, mime, starred, created_at)"
            " VALUES(?,?,?,?,?,?,?,?,?,?,0,?)",
            (user_id, folder_id, file_id, file_unique_id, storage_msg_id, index_msg_id,
             name, kind, int(size or 0), mime,
             created_at if created_at is not None else time.time()),
        )
        await db.commit()
        return cur.lastrowid


async def get_file(file_row_id: int):
    async with _db() as db:
        cur = await db.execute("SELECT * FROM files WHERE id=?", (file_row_id,))
        return await cur.fetchone()


async def get_owned_file(user_id: int, file_row_id: int):
    async with _db() as db:
        cur = await db.execute(
            "SELECT * FROM files WHERE id=? AND user_id=?", (file_row_id, user_id)
        )
        return await cur.fetchone()


async def list_files(user_id: int, folder_id: int, limit: int, offset: int):
    async with _db() as db:
        cur = await db.execute(
            "SELECT * FROM files WHERE user_id=? AND folder_id=? ORDER BY created_at DESC LIMIT ? OFFSET ?",
            (user_id, folder_id, limit, offset),
        )
        return await cur.fetchall()


async def count_files(user_id: int, folder_id: int = None) -> int:
    async with _db() as db:
        if folder_id is None:
            cur = await db.execute("SELECT COUNT(*) AS c FROM files WHERE user_id=?", (user_id,))
        else:
            cur = await db.execute(
                "SELECT COUNT(*) AS c FROM files WHERE user_id=? AND folder_id=?",
                (user_id, folder_id),
            )
        row = await cur.fetchone()
        return row["c"]


async def search_files(user_id: int, query: str, limit: int = 20):
    async with _db() as db:
        cur = await db.execute(
            "SELECT * FROM files WHERE user_id=? AND name LIKE ? ORDER BY created_at DESC LIMIT ?",
            (user_id, f"%{query}%", limit),
        )
        return await cur.fetchall()


async def starred_files(user_id: int, limit: int = 50):
    async with _db() as db:
        cur = await db.execute(
            "SELECT * FROM files WHERE user_id=? AND starred=1 ORDER BY created_at DESC LIMIT ?",
            (user_id, limit),
        )
        return await cur.fetchall()


async def recent_files(user_id: int, limit: int = 10):
    async with _db() as db:
        cur = await db.execute(
            "SELECT * FROM files WHERE user_id=? ORDER BY created_at DESC LIMIT ?",
            (user_id, limit),
        )
        return await cur.fetchall()


async def files_in_folder_any_owner(folder_id: int, owner_id: int, limit: int = 100):
    """Files of a folder, used when delivering a folder share link."""
    async with _db() as db:
        cur = await db.execute(
            "SELECT * FROM files WHERE user_id=? AND folder_id=? ORDER BY name COLLATE NOCASE LIMIT ?",
            (owner_id, folder_id, limit),
        )
        return await cur.fetchall()


async def set_starred(user_id: int, file_row_id: int, starred: bool) -> bool:
    async with _db() as db:
        cur = await db.execute(
            "UPDATE files SET starred=? WHERE id=? AND user_id=?",
            (1 if starred else 0, file_row_id, user_id),
        )
        await db.commit()
        return cur.rowcount > 0


async def rename_file(user_id: int, file_row_id: int, name: str) -> bool:
    async with _db() as db:
        cur = await db.execute(
            "UPDATE files SET name=? WHERE id=? AND user_id=?",
            (name.strip(), file_row_id, user_id),
        )
        await db.commit()
        return cur.rowcount > 0


async def move_file(user_id: int, file_row_id: int, folder_id: int) -> bool:
    async with _db() as db:
        cur = await db.execute(
            "UPDATE files SET folder_id=? WHERE id=? AND user_id=?",
            (folder_id, file_row_id, user_id),
        )
        await db.commit()
        return cur.rowcount > 0


async def delete_file(user_id: int, file_row_id: int):
    """Delete the row (and its share links). Returns the row that was deleted
    so the caller can also delete the message from the storage channel."""
    row = await get_owned_file(user_id, file_row_id)
    if row is None:
        return None
    async with _db() as db:
        await db.execute("DELETE FROM shares WHERE file_id=?", (file_row_id,))
        await db.execute("DELETE FROM files WHERE id=? AND user_id=?", (file_row_id, user_id))
        await db.commit()
    return row


# ------------------------------------------------------------------ shares

async def create_share(token: str, owner_id: int, file_id: int = None, folder_id: int = None,
                       password_hash: str = None, salt: str = None, expires_at: float = None) -> int:
    async with _db() as db:
        cur = await db.execute(
            "INSERT INTO shares(token, owner_id, file_id, folder_id, password_hash, salt, expires_at, created_at)"
            " VALUES(?,?,?,?,?,?,?,?)",
            (token, owner_id, file_id, folder_id, password_hash, salt, expires_at, time.time()),
        )
        await db.commit()
        return cur.lastrowid


async def get_share(token: str):
    async with _db() as db:
        cur = await db.execute("SELECT * FROM shares WHERE token=?", (token,))
        return await cur.fetchone()


async def get_share_by_id(share_id: int):
    async with _db() as db:
        cur = await db.execute("SELECT * FROM shares WHERE id=?", (share_id,))
        return await cur.fetchone()


async def delete_share(owner_id: int, share_id: int) -> bool:
    async with _db() as db:
        cur = await db.execute(
            "DELETE FROM shares WHERE id=? AND owner_id=?", (share_id, owner_id)
        )
        await db.commit()
        return cur.rowcount > 0


# ------------------------------------------------------------------ stats

async def user_stats(user_id: int):
    async with _db() as db:
        cur = await db.execute(
            "SELECT COUNT(*) AS count, COALESCE(SUM(size),0) AS total FROM files WHERE user_id=?",
            (user_id,),
        )
        totals = await cur.fetchone()
        cur = await db.execute(
            "SELECT kind, COUNT(*) AS count, COALESCE(SUM(size),0) AS total"
            " FROM files WHERE user_id=? GROUP BY kind ORDER BY count DESC",
            (user_id,),
        )
        by_kind = await cur.fetchall()
        cur = await db.execute(
            "SELECT COUNT(*) AS c FROM folders WHERE user_id=?", (user_id,)
        )
        folders = (await cur.fetchone())["c"]
    return {"count": totals["count"], "total_size": totals["total"],
            "by_kind": by_kind, "folders": folders}


async def global_stats():
    async with _db() as db:
        cur = await db.execute("SELECT COUNT(*) AS c FROM users")
        users = (await cur.fetchone())["c"]
        cur = await db.execute(
            "SELECT COUNT(*) AS count, COALESCE(SUM(size),0) AS total FROM files"
        )
        totals = await cur.fetchone()
        cur = await db.execute("SELECT COUNT(*) AS c FROM shares")
        shares = (await cur.fetchone())["c"]
    return {"users": users, "count": totals["count"],
            "total_size": totals["total"], "shares": shares}


# ------------------------------------------------------------------ backup

async def export_all() -> dict:
    """Dump every table as plain dicts (used by the owner /backup command)."""
    out = {}
    async with _db() as db:
        for table in ("users", "folders", "files", "shares"):
            cur = await db.execute(f"SELECT * FROM {table}")
            out[table] = [dict(row) for row in await cur.fetchall()]
    return out
