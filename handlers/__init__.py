"""TeleDrive handler modules. bot.py calls register_all(app)."""
from . import admin, files, folders, inputs, search, share, start, stats


def register_all(app):
    # inputs first: its message handler lives in group -1 and must be
    # registered so pending text prompts win over everything else.
    inputs.register(app)
    start.register(app)
    files.register(app)
    folders.register(app)
    search.register(app)
    share.register(app)
    stats.register(app)
    admin.register(app)
