"""In-memory per-user session state.

Deliberately simple (plain dicts): good enough for v1 on a single worker.
If the bot is restarted, users just land back on the root folder and any
half-typed prompt is forgotten - nothing in the database is affected.
"""

# user_id -> folder_id the user is currently browsing / uploading into
current_folder = {}

# user_id -> dict describing a pending text input, e.g.
#   {"action": "rename_file", "file_id": 12}
#   {"action": "share_unlock", "token": "abc..."}
pending_input = {}

# (user_id, token) pairs that already passed a share-link password check
unlocked_shares = set()


def get_folder(user_id: int) -> int:
    return current_folder.get(user_id, 0)


def set_folder(user_id: int, folder_id: int):
    current_folder[user_id] = folder_id
