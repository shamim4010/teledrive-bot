"""Data layer for TeleDrive Bot — backend dispatcher.

Two interchangeable backends expose the exact same async API:

- **MongoDB Atlas** (db_mongo.py, motor) — used when the MONGO_URI env var
  is set. This is the production choice: Render's free disk is ephemeral,
  so a local SQLite file would be wiped on every redeploy/restart. Atlas'
  free M0 cluster keeps the metadata index durable.
- **SQLite** (db_sqlite.py, aiosqlite) — the fallback when MONGO_URI is
  not set: local development and the offline test suite.

Handlers only ever `import db`; everything Telegram-related lives in the
handlers, and no handler knows (or cares) which backend is active.
"""
import config

ROOT = 0  # folder_id used for "no folder" / drive root

if config.MONGO_URI:
    from db_mongo import (  # noqa: F401
        ROOT,
        add_file,
        count_files,
        create_folder,
        create_share,
        delete_file,
        delete_folder,
        delete_share,
        ensure_user,
        export_all,
        files_in_folder_any_owner,
        find_by_unique,
        get_file,
        get_folder,
        get_owned_file,
        get_share,
        get_share_by_id,
        global_stats,
        init_db,
        list_files,
        list_folders,
        move_file,
        recent_files,
        rename_file,
        rename_folder,
        search_files,
        set_starred,
        starred_files,
        user_stats,
    )
    BACKEND = "mongodb"
else:
    from db_sqlite import (  # noqa: F401
        ROOT,
        add_file,
        count_files,
        create_folder,
        create_share,
        delete_file,
        delete_folder,
        delete_share,
        ensure_user,
        export_all,
        files_in_folder_any_owner,
        find_by_unique,
        get_file,
        get_folder,
        get_owned_file,
        get_share,
        get_share_by_id,
        global_stats,
        init_db,
        list_files,
        list_folders,
        move_file,
        recent_files,
        rename_file,
        rename_folder,
        search_files,
        set_starred,
        starred_files,
        user_stats,
    )
    BACKEND = "sqlite"
