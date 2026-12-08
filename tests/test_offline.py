"""Offline tests: DB layer + share token / password / expiry logic.

No Telegram credentials and no network needed. Run:

    python tests/test_offline.py
"""
import asyncio
import os
import sys
import tempfile
import time

# Point the DB at a throwaway file BEFORE importing the project modules.
_tmp = tempfile.mkdtemp(prefix="teledrive-test-")
os.environ["TELEDIVE_DB"] = os.path.join(_tmp, "test.db")
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

import db          # noqa: E402
import meta        # noqa: E402
import utils       # noqa: E402

PASS = []
FAIL = []


def check(name, condition):
    (PASS if condition else FAIL).append(name)
    print(("PASS " if condition else "FAIL ") + name)


async def run_db_tests():
    await db.init_db()
    await db.ensure_user(111, "alice", "Alice")
    await db.ensure_user(222, "bob", "Bob")

    # Folders
    f1 = await db.create_folder(111, "Photos")
    f2 = await db.create_folder(111, "Docs")
    check("folder created", f1 > 0 and f2 > 0 and f1 != f2)
    folders = await db.list_folders(111, 0)
    check("folders listed", {f["name"] for f in folders} == {"Photos", "Docs"})
    check("folder ownership enforced", await db.get_folder(222, f1) is None)
    check("rename folder", await db.rename_folder(111, f2, "Documents"))
    check("rename others' folder blocked", not await db.rename_folder(222, f1, "Hacked"))

    # Files + duplicate detection
    a = await db.add_file(111, f1, "FILEID_A", "UNIQ_A", 9001, "cat.jpg", "photo", 2048, "image/jpeg")
    b = await db.add_file(111, 0, "FILEID_B", "UNIQ_B", 9002, "report.pdf", "document", 10_000_000)
    check("files added", a > 0 and b > 0)
    dup = await db.find_by_unique(111, "UNIQ_A")
    check("duplicate detection by file_unique_id", dup is not None and dup["id"] == a)
    check("no false duplicate for other user", await db.find_by_unique(222, "UNIQ_A") is None)

    # Listing / search / starred / recent
    check("list files in folder", len(await db.list_files(111, f1, 10, 0)) == 1)
    check("count files", await db.count_files(111) == 2)
    hits = await db.search_files(111, "cat")
    check("search partial match", len(hits) == 1 and hits[0]["name"] == "cat.jpg")
    check("search is per-user", len(await db.search_files(222, "cat")) == 0)
    await db.set_starred(111, a, True)
    check("starred view", [r["id"] for r in await db.starred_files(111)] == [a])
    check("recent view newest first", (await db.recent_files(111, 10))[0]["id"] in (a, b))

    # Ownership on actions
    check("rename other's file blocked", not await db.rename_file(222, a, "stolen.jpg"))
    check("move other's file blocked", not await db.move_file(222, a, 0))
    check("star other's file blocked", not await db.set_starred(222, a, False))
    check("move file", await db.move_file(111, b, f1))
    check("file landed in folder", (await db.get_file(b))["folder_id"] == f1)

    # Stats
    st = await db.user_stats(111)
    check("user stats count/size", st["count"] == 2 and st["total_size"] == 2048 + 10_000_000)
    check("user stats by kind", {r["kind"] for r in st["by_kind"]} == {"photo", "document"})
    g = await db.global_stats()
    check("global stats", g["users"] == 2 and g["count"] == 2)

    # Shares (file + folder), via db layer
    tok1 = utils.new_token()
    await db.create_share(token=tok1, owner_id=111, file_id=a)
    s1 = await db.get_share(tok1)
    check("file share stored", s1 is not None and s1["file_id"] == a and s1["folder_id"] is None)
    check("share by id lookup", (await db.get_share_by_id(s1["id"]))["token"] == tok1)
    tok2 = utils.new_token()
    await db.create_share(token=tok2, owner_id=111, folder_id=f1)
    s2 = await db.get_share(tok2)
    check("folder share stored", s2 is not None and s2["folder_id"] == f1)
    folder_files = await db.files_in_folder_any_owner(f1, 111)
    check("folder share file list", {r["id"] for r in folder_files} == {a, b})

    # Delete folder: files move out, folder share removed, files survive
    check("delete folder", await db.delete_folder(111, f1))
    check("files moved to root on folder delete",
          (await db.get_file(a))["folder_id"] == 0 and (await db.get_file(b))["folder_id"] == 0)
    check("folder share removed with folder", await db.get_share(tok2) is None)
    check("file share survives folder delete", await db.get_share(tok1) is not None)

    # Delete file: row + its shares go away
    deleted = await db.delete_file(111, a)
    check("delete file returns row", deleted is not None and deleted["storage_msg_id"] == 9001)
    check("file gone", await db.get_file(a) is None)
    check("file share removed with file", await db.get_share(tok1) is None)
    check("delete other's file blocked", await db.delete_file(222, b) is None)


def run_utils_tests():
    # Tokens are unguessable & unique & URL-safe
    tokens = {utils.new_token() for _ in range(500)}
    check("tokens unique", len(tokens) == 500)
    check("tokens url-safe", all(t.replace("-", "").replace("_", "").isalnum() for t in tokens))
    check("token length >= 16", all(len(t) >= 16 for t in tokens))

    # Password hashing
    h, salt = utils.hash_password("s3cret-password")
    check("password verifies", utils.verify_password("s3cret-password", h, salt))
    check("wrong password rejected", not utils.verify_password("nope", h, salt))
    h2, salt2 = utils.hash_password("s3cret-password")
    check("salts differ per hash", salt != salt2 and h != h2)

    # Expiry logic
    now = time.time()
    check("never -> None", utils.expiry_timestamp("never", now) is None)
    check("24h timestamp", utils.expiry_timestamp("24h", now) == now + 86400)
    check("7d timestamp", utils.expiry_timestamp("7d", now) == now + 7 * 86400)
    check("not expired (None)", not utils.is_expired(None, now))
    check("not expired (future)", not utils.is_expired(now + 60, now))
    check("expired (past)", utils.is_expired(now - 1, now))

    # Size formatting
    check("format_size", utils.format_size(0) == "0 B"
          and utils.format_size(2048) == "2.00 KB"
          and utils.format_size(2 * 1024 ** 3) == "2.00 GB")


def run_meta_tests():
    # Caption record: encode -> parse round-trip
    s = meta.encode_meta(111, "AgADxyz", "cat.jpg", 2048, "photo",
                         folder_name="Photos", ts=1700000000)
    check("meta string has prefix", s.startswith(meta.PREFIX))
    rec = meta.parse_meta(s)
    check("meta round-trip", rec == {
        "owner_id": 111, "file_unique_id": "AgADxyz", "name": "cat.jpg",
        "size": 2048, "kind": "photo", "folder": "Photos",
        "ts": 1700000000, "ref": None,
    })

    # Index-text record (voice / video_note route): carries the ref
    s2 = meta.encode_meta(222, "UNIQ_V", "voice_5.ogg", 999, "voice", ref=4242)
    rec2 = meta.parse_meta(s2)
    check("meta index round-trip", rec2 is not None and rec2["ref"] == 4242
          and rec2["folder"] == "" and rec2["owner_id"] == 222)

    # Unicode names + folder names survive (Bangla text)
    s3 = meta.encode_meta(7, "U1", "আমার ছবি.png", 10, "photo", folder_name="ঈদের ছবি")
    rec3 = meta.parse_meta(s3)
    check("meta unicode round-trip", rec3 is not None
          and rec3["name"] == "আমার ছবি.png" and rec3["folder"] == "ঈদের ছবি")

    # Long names are truncated so the block stays caption-sized
    s4 = meta.encode_meta(7, "U2", "x" * 500, 1, "document")
    rec4 = meta.parse_meta(s4)
    check("meta long name truncated", rec4 is not None
          and len(rec4["name"]) == meta.MAX_NAME and len(s4) < 1024)

    # Non-records and broken records parse to None
    check("meta plain caption rejected", meta.parse_meta("a normal caption") is None)
    check("meta empty rejected", meta.parse_meta("") is None
          and meta.parse_meta(None) is None)
    check("meta broken json rejected", meta.parse_meta(meta.PREFIX + "{nope") is None)
    check("meta missing key rejected", meta.parse_meta(meta.PREFIX + '{"o":1}') is None)

    # Captionable routing matches the kinds Telegram lets us caption
    check("captionable kinds", meta.CAPTIONABLE_KINDS
          == {"document", "photo", "video", "audio", "animation"})


async def run_export_tests():
    data = await db.export_all()
    check("export has all tables", set(data) == {"users", "folders", "files", "shares"})
    check("export rows are plain dicts",
          all(isinstance(r, dict) for rows in data.values() for r in rows))
    check("export content matches db",
          len(data["users"]) == 2 and len(data["files"]) == 1
          and data["files"][0]["name"] == "report.pdf")


async def main():
    await run_db_tests()
    run_utils_tests()
    run_meta_tests()
    await run_export_tests()
    print(f"\n{len(PASS)} passed, {len(FAIL)} failed")
    if FAIL:
        print("FAILED:", FAIL)
        sys.exit(1)


if __name__ == "__main__":
    asyncio.run(main())
