# ☁️ TeleDrive Bot

**Your unlimited cloud drive, inside Telegram — as a bot.**

Send any file to the bot and it keeps it forever: folders, search, a photo
gallery feel, starred files, and share links anyone can open. Files are
stored in a private Telegram channel and re-sent by `file_id`, so the bot
**never downloads a single byte** — files up to **2 GB** work and hosting
stays completely free.

Think "Telefy Cloud / Google Drive", but as a Telegram bot: no app to
install, works on every device, and much easier to run.

---

## What it can do

- 📁 **Folders** — create, rename, delete; browse with pagination; move files between folders
- ⬆️ **Upload anything** — documents, photos, videos, music, voice notes (up to 2 GB each)
- ♻️ **Duplicate detection** — the same file is never stored twice
- 🔗 **Share links** — `https://t.me/<bot>?start=share_<token>`; optional **password**, optional **expiry** (24 h / 7 days / never); whole **folders** can be shared with one link
- 🔍 **Search** by file name, ⭐ **Starred**, 🕑 **Recent**, 📊 **Stats**
- 👑 **Owner tools** — `/stats` shows total users / files; `/backup` exports the whole metadata index as JSON; `/rebuild` reconstructs the index from the storage channel (owner only)
- 🛟 **Data safety (3 layers)** — durable MongoDB index, rebuild records inside the storage channel itself, and one-tap JSON backups (see below)
- 🔒 Only a file's owner can manage it; every button press is ownership-checked

---

## Step 1 — Create the bot (BotFather)

1. Open Telegram and talk to **@BotFather**
2. Send `/newbot`, pick a name (e.g. *My TeleDrive*) and a username (e.g. `myteledrivebot`)
3. BotFather gives you a **BOT_TOKEN** — keep it secret, you will paste it into `.env`

## Step 2 — Get API_ID and API_HASH

1. Go to **https://my.telegram.org** and log in with your phone number
2. Open **API development tools** → create an app (any name/platform)
3. Copy the **API_ID** (a number) and **API_HASH** (a long string)

## Step 3 — Create the storage channel

1. In Telegram, create a **new private channel** (e.g. *TeleDrive Storage*)
2. Add your bot to the channel as an **Administrator** (it needs permission to post & delete messages)
3. Get the channel's id: forward any message from the channel to **@userinfobot**
   (or post in the channel and use @RawDataBot). It looks like `-1001234567890` —
   that is your **STORAGE_CHANNEL_ID**

> ⚠️ Never post in this channel yourself and never remove the bot from admin.
> It is the hard disk of your drive.

## Step 4 — Your user id

Message **@userinfobot** — the number it shows is your **OWNER_ID**.

## Step 5 — Configure

```bash
cp .env.example .env
```

Open `.env` and fill in `API_ID`, `API_HASH`, `BOT_TOKEN`, `STORAGE_CHANNEL_ID`, `OWNER_ID`.
(Optionally add `MONGO_URI` — see Step 7. Without it the bot uses a local
SQLite file, which is fine on your own computer.)

## Step 6 — Run locally

```bash
python3 -m venv venv
source venv/bin/activate        # Windows: venv\Scripts\activate
pip install -r requirements.txt
python bot.py
```

Open your bot in Telegram and send `/start`. Send it a file — done, it's in your drive. 🎉

## Step 7 — Create the free MongoDB Atlas database (important!)

Render's free disk is **temporary**: files on it are wiped on every
redeploy/restart. The bot's metadata index must therefore NOT live in the
local SQLite file in production — it lives in MongoDB Atlas (free forever):

1. Go to **https://www.mongodb.com/atlas** → sign up → **Create** a cluster
   → choose the **M0 FREE** tier (any region near you, e.g. Mumbai/Singapore)
2. **Database Access** → add a database user (username + password — save them)
3. **Network Access** → **Add IP Address** → **Allow access from anywhere**
   (`0.0.0.0/0`) — Render's IPs change, so this is required
4. On the cluster page → **Connect** → **Drivers** → copy the connection
   string. It looks like:
   `mongodb+srv://<username>:<password>@cluster0.xxxxx.mongodb.net/?retryWrites=true&w=majority`
5. Replace `<username>` / `<password>` with the database user from step 2.
   This full string is your **MONGO_URI**.

> Locally you can skip this — without `MONGO_URI` the bot falls back to a
> local SQLite file (`teledrive.db`).

## Step 8 — Deploy free on Render (24/7)

1. Push this folder to a GitHub repo
2. On **render.com** → **New +** → **Web Service** → connect the repo
3. Settings:
   - **Build command:** `pip install -r requirements.txt`
   - **Start command:** `python bot.py`
   - **Instance type:** Free
4. In the **Environment** tab, add the variables from your `.env`:
   `API_ID`, `API_HASH`, `BOT_TOKEN`, `STORAGE_CHANNEL_ID`, `OWNER_ID`
   **and `MONGO_URI`** (from Step 7)
5. Deploy. The startup log should say `[db] backend: mongodb (durable, …)`.
   The bot includes a tiny keep-alive web server, so the free web service
   stays happy. To stop Render's free tier from sleeping, point a free
   uptime pinger (e.g. UptimeRobot) at your service URL every 5 minutes.

---

## Project layout

```
teledrive-bot/
├── bot.py              # entry point (+ Render keep-alive server)
├── config.py           # all settings from .env
├── db.py               # data layer dispatcher (picks the backend)
├── db_mongo.py         # MongoDB Atlas backend (production, durable)
├── db_sqlite.py        # SQLite backend (local dev / tests)
├── meta.py             # TD1 rebuild records stored in the channel
├── utils.py            # share tokens, password hashing, expiry, sizes
├── handlers/
│   ├── start.py        # /start, home screen, help
│   ├── files.py        # browse, upload, file actions (get/star/move/delete…)
│   ├── folders.py      # folder create/rename/delete
│   ├── search.py       # search, starred, recent
│   ├── share.py        # share links: create, open, password unlock, folder shares
│   ├── stats.py        # personal stats + owner /stats
│   ├── admin.py        # owner data-safety commands: /backup, /rebuild
│   ├── inputs.py       # routes typed replies to the current prompt
│   ├── common.py       # keyboards, media extraction, file delivery
│   └── state.py        # per-user session state (in memory)
├── tests/test_offline.py   # offline tests for db + share logic
├── requirements.txt
├── Procfile
└── .env.example
```

## Run the offline tests

```bash
pip install -r requirements.txt
python tests/test_offline.py
```

## How storage works (the trick)

Telegram lets bots re-send any file by its `file_id` forever, for free.
When you send a file, TeleDrive copies the message into your private
storage channel and saves only the metadata (name, size, `file_id`, the
stored message id) in its database. "Downloading" a file = the bot copies
that stored message back to the chat. No file bytes ever pass through the
server, so a free Render instance is plenty — and 2 GB files are fine.

## 🛟 How data safety works (users' data must not be lost)

1. **Durable index** — in production the metadata index lives in a free
   **MongoDB Atlas** cluster (`MONGO_URI`), not on Render's wipeable disk,
   so redeploys and restarts lose nothing.
2. **The channel is its own backup** — every stored file also gets a tiny
   machine-readable record (`TD1|…`) written into the storage channel
   itself: as the stored message's caption, or — for voice notes and
   video notes, which have no captions — as a small index text message.
   It holds the owner, file id, name, size, kind and folder name. If the
   database were ever lost completely, the owner sends **`/rebuild`** and
   the bot scans the channel and recreates every missing row. (Files
   stored before this feature existed have no record and can't be
   rebuilt — everything uploaded after the upgrade can.)
3. **JSON backups** — the owner can send **`/backup`** at any time and
   receives the full index (users, folders, files, shares) as a JSON file
   in Telegram.
