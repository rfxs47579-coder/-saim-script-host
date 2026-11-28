import os
import re
import json
import time
import sqlite3
import logging
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from datetime import datetime, timezone

from telegram import Update, InlineKeyboardButton, InlineKeyboardMarkup
from telegram.ext import (
    Application, CommandHandler, MessageHandler, CallbackQueryHandler,
    ContextTypes, filters
)

BOT_TOKEN = os.getenv("BOT_TOKEN", "").strip()
ADMIN_IDS = {
    int(x.strip()) for x in os.getenv("ADMIN_IDS", "").split(",")
    if x.strip().isdigit()
}
DATA_DIR = Path(os.getenv("DATA_DIR", "./data"))
UPLOAD_DIR = DATA_DIR / "uploads"
DB_PATH = DATA_DIR / "saim_script_host.sqlite3"
MAX_UPLOAD_BYTES = 20 * 1024 * 1024
MAX_ZIP_FILES = 500
MAX_ZIP_EXPANDED_BYTES = 100 * 1024 * 1024

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s | %(levelname)s | %(name)s | %(message)s"
)
log = logging.getLogger("saim-script-host")


def db():
    con = sqlite3.connect(DB_PATH)
    con.row_factory = sqlite3.Row
    return con


def init_storage():
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    UPLOAD_DIR.mkdir(parents=True, exist_ok=True)
    with db() as con:
        con.execute("""
            CREATE TABLE IF NOT EXISTS users (
                user_id INTEGER PRIMARY KEY,
                username TEXT,
                first_name TEXT,
                joined_at TEXT NOT NULL
            )
        """)
        con.execute("""
            CREATE TABLE IF NOT EXISTS projects (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id INTEGER NOT NULL,
                filename TEXT NOT NULL,
                stored_name TEXT NOT NULL,
                size INTEGER NOT NULL,
                status TEXT NOT NULL DEFAULT 'pending',
                uploaded_at TEXT NOT NULL,
                FOREIGN KEY(user_id) REFERENCES users(user_id)
            )
        """)


def safe_filename(name: str) -> str:
    name = Path(name or "upload").name
    name = re.sub(r"[^A-Za-z0-9._-]", "_", name)
    return name[:120] or "upload"


def check_zip(path: Path):
    import zipfile
    with zipfile.ZipFile(path) as zf:
        infos = zf.infolist()
        if len(infos) > MAX_ZIP_FILES:
            raise ValueError("ZIP-এ অনেক বেশি ফাইল আছে।")
        total = 0
        for info in infos:
            # Reject absolute paths, parent traversal, and symlinks.
            p = Path(info.filename)
            if p.is_absolute() or ".." in p.parts:
                raise ValueError("ZIP-এ নিরাপদ নয় এমন path পাওয়া গেছে।")
            mode = (info.external_attr >> 16) & 0o170000
            if mode == 0o120000:
                raise ValueError("ZIP-এ symbolic link অনুমোদিত নয়।")
            total += info.file_size
            if total > MAX_ZIP_EXPANDED_BYTES:
                raise ValueError("ZIP extract size সীমা অতিক্রম করেছে।")


def save_user(update: Update):
    u = update.effective_user
    if not u:
        return
    with db() as con:
        con.execute("""
            INSERT INTO users(user_id, username, first_name, joined_at)
            VALUES(?,?,?,?)
            ON CONFLICT(user_id) DO UPDATE SET
              username=excluded.username,
              first_name=excluded.first_name
        """, (u.id, u.username or "", u.first_name or "",
              datetime.now(timezone.utc).isoformat()))


async def start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    save_user(update)
    await update.message.reply_text(
        "👋 Welcome to SAIM SCRIPT HOST!\n\n"
        "এখানে .py, .js অথবা .zip project জমা দিতে পারবে।\n"
        "তোমার ফাইল review-এর জন্য সংরক্ষণ করা হবে।\n\n"
        "📤 ফাইল পাঠাও upload করতে।\n"
        "/myprojects — তোমার জমা দেওয়া project\n"
        "/help — সাহায্য"
    )


async def help_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await update.message.reply_text(
        "সমর্থিত ফাইল: .py, .js, .zip\n"
        "সর্বোচ্চ ফাইল সাইজ: 20 MB\n\n"
        "ফাইল পাঠালে সেটি review queue-তে যাবে। "
        "এই সংস্করণে user-uploaded script execute বা run করা হয় না।"
    )


async def myprojects(update: Update, context: ContextTypes.DEFAULT_TYPE):
    save_user(update)
    with db() as con:
        rows = con.execute(
            "SELECT id, filename, status, uploaded_at FROM projects "
            "WHERE user_id=? ORDER BY id DESC LIMIT 20",
            (update.effective_user.id,)
        ).fetchall()
    if not rows:
        await update.message.reply_text("এখনো কোনো project জমা দাওনি।")
        return
    lines = ["📁 তোমার Projects:"]
    for r in rows:
        lines.append(f"#{r['id']} • {r['filename']} — {r['status']}")
    await update.message.reply_text("\n".join(lines))


async def handle_upload(update: Update, context: ContextTypes.DEFAULT_TYPE):
    save_user(update)
    msg = update.message
    doc = msg.document
    if not doc:
        return
    filename = safe_filename(doc.file_name or "upload")
    ext = Path(filename).suffix.lower()
    if ext not in {".py", ".js", ".zip"}:
        await msg.reply_text("শুধু .py, .js অথবা .zip ফাইল পাঠাতে পারবে।")
        return
    if doc.file_size and doc.file_size > MAX_UPLOAD_BYTES:
        await msg.reply_text("ফাইলটি 20 MB সীমার চেয়ে বড়।")
        return

    stamp = str(int(time.time() * 1000))
    stored_name = f"{update.effective_user.id}_{stamp}_{filename}"
    target = UPLOAD_DIR / stored_name
    try:
        tg_file = await context.bot.get_file(doc.file_id)
        await tg_file.download_to_drive(custom_path=str(target))
        if target.stat().st_size > MAX_UPLOAD_BYTES:
            target.unlink(missing_ok=True)
            await msg.reply_text("ফাইলটি 20 MB সীমার চেয়ে বড়।")
            return
        if ext == ".zip":
            check_zip(target)
    except Exception as exc:
        target.unlink(missing_ok=True)
        log.exception("Upload validation failed")
        await msg.reply_text(f"ফাইল যাচাই করা যায়নি: {exc}")
        return

    with db() as con:
        cur = con.execute(
            "INSERT INTO projects(user_id, filename, stored_name, size, status, uploaded_at) "
            "VALUES(?,?,?,?,?,?)",
            (update.effective_user.id, filename, stored_name, target.stat().st_size,
             "pending", datetime.now(timezone.utc).isoformat())
        )
        project_id = cur.lastrowid

    await msg.reply_text(
        f"✅ Project জমা হয়েছে!\nProject ID: #{project_id}\nStatus: Pending review"
    )

    if ADMIN_IDS:
        user = update.effective_user
        caption = (
            f"📥 New project #{project_id}\n"
            f"File: {filename}\n"
            f"User: {user.full_name} ({user.id})"
        )
        keyboard = InlineKeyboardMarkup([[
            InlineKeyboardButton("Approve", callback_data=f"approve:{project_id}"),
            InlineKeyboardButton("Reject", callback_data=f"reject:{project_id}")
        ]])
        for admin_id in ADMIN_IDS:
            try:
                await context.bot.send_document(
                    chat_id=admin_id, document=target.open("rb"),
                    filename=filename, caption=caption, reply_markup=keyboard
                )
            except Exception:
                log.exception("Could not notify admin %s", admin_id)


async def admin_action(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    await query.answer()
    if query.from_user.id not in ADMIN_IDS:
        await query.edit_message_caption("এই action করার অনুমতি নেই।")
        return
    try:
        action, raw_id = query.data.split(":", 1)
        project_id = int(raw_id)
        status = "approved" if action == "approve" else "rejected"
        if action not in {"approve", "reject"}:
            raise ValueError("invalid action")
        with db() as con:
            row = con.execute(
                "SELECT user_id, filename FROM projects WHERE id=?", (project_id,)
            ).fetchone()
            if not row:
                await query.edit_message_caption("Project পাওয়া যায়নি।")
                return
            con.execute("UPDATE projects SET status=? WHERE id=?", (status, project_id))
        await query.edit_message_caption(
            f"Project #{project_id} — {row['filename']}\nStatus: {status}"
        )
        try:
            await context.bot.send_message(
                row["user_id"], f"তোমার project #{project_id} {status} হয়েছে।"
            )
        except Exception:
            pass
    except Exception:
        log.exception("Admin callback failed")
        await query.edit_message_caption("Action সম্পন্ন করা যায়নি।")


async def stats(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if update.effective_user.id not in ADMIN_IDS:
        await update.message.reply_text("অনুমতি নেই।")
        return
    with db() as con:
        users = con.execute("SELECT COUNT(*) n FROM users").fetchone()["n"]
        projects = con.execute("SELECT COUNT(*) n FROM projects").fetchone()["n"]
        pending = con.execute(
            "SELECT COUNT(*) n FROM projects WHERE status='pending'"
        ).fetchone()["n"]
    await update.message.reply_text(
        f"📊 Stats\nUsers: {users}\nProjects: {projects}\nPending: {pending}"
    )


class HealthHandler(BaseHTTPRequestHandler):
    def do_GET(self):
        if self.path in ("/", "/health", "/healthz"):
            body = b'{"status":"ok","service":"saim-script-host"}'
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
        else:
            self.send_response(404)
            self.end_headers()

    def log_message(self, fmt, *args):
        log.info("HTTP %s - %s", self.address_string(), fmt % args)


def start_health_server():
    port = int(os.getenv("PORT", "8080"))
    server = ThreadingHTTPServer(("0.0.0.0", port), HealthHandler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    log.info("Health server listening on 0.0.0.0:%s", port)
    return server


def main():
    if not BOT_TOKEN:
        raise SystemExit("BOT_TOKEN is required in EthioDeploy Env Vars.")
    if not ADMIN_IDS:
        raise SystemExit("ADMIN_IDS is required in EthioDeploy Env Vars.")

    init_storage()
    start_health_server()

    application = Application.builder().token(BOT_TOKEN).build()
    application.add_handler(CommandHandler("start", start))
    application.add_handler(CommandHandler("help", help_cmd))
    application.add_handler(CommandHandler("myprojects", myprojects))
    application.add_handler(CommandHandler("stats", stats))
    application.add_handler(CallbackQueryHandler(admin_action, pattern=r"^(approve|reject):\d+$"))
    application.add_handler(MessageHandler(filters.Document.ALL, handle_upload))

    log.info("SAIM SCRIPT HOST started")
    application.run_polling(drop_pending_updates=True)


if __name__ == "__main__":
    main()
