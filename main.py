import os
import re
import sqlite3
import logging
import zipfile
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
DATA_DIR = Path(os.getenv("DATA_DIR", "data"))
UPLOAD_DIR = DATA_DIR / "uploads"
DB_PATH = DATA_DIR / "saim_script_host.db"
MAX_UPLOAD_BYTES = 20 * 1024 * 1024
MAX_ZIP_FILES = 500
MAX_ZIP_UNPACKED = 100 * 1024 * 1024
ALLOWED = {".py", ".js", ".zip"}

logging.basicConfig(
    format="%(asctime)s | %(levelname)s | %(name)s | %(message)s",
    level=logging.INFO
)
log = logging.getLogger("saim-script-host")


def db():
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(DB_PATH)
    con.row_factory = sqlite3.Row
    return con


def init_db():
    UPLOAD_DIR.mkdir(parents=True, exist_ok=True)
    with db() as con:
        con.execute("""
            CREATE TABLE IF NOT EXISTS projects (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id INTEGER NOT NULL,
                username TEXT,
                file_name TEXT NOT NULL,
                stored_name TEXT NOT NULL,
                file_size INTEGER NOT NULL,
                status TEXT NOT NULL DEFAULT 'PENDING',
                created_at TEXT NOT NULL
            )
        """)
        con.execute("""
            CREATE TABLE IF NOT EXISTS users (
                user_id INTEGER PRIMARY KEY,
                username TEXT,
                first_seen TEXT NOT NULL,
                banned INTEGER NOT NULL DEFAULT 0
            )
        """)


def is_admin(user_id: int) -> bool:
    return user_id in ADMIN_IDS


def safe_filename(name: str) -> str:
    name = Path(name or "upload.bin").name
    name = re.sub(r"[^A-Za-z0-9._-]", "_", name)
    return name[:100] or "upload.bin"


def zip_is_reasonable(path: Path):
    try:
        with zipfile.ZipFile(path) as zf:
            infos = zf.infolist()
            if len(infos) > MAX_ZIP_FILES:
                return False, "ZIP-এ অনেক বেশি ফাইল আছে।"
            total = 0
            for info in infos:
                # Reject absolute paths, parent traversal and symlinks.
                p = Path(info.filename)
                if p.is_absolute() or ".." in p.parts:
                    return False, "ZIP-এর ভেতরে অনিরাপদ path পাওয়া গেছে।"
                mode = (info.external_attr >> 16) & 0o170000
                if mode == 0o120000:
                    return False, "ZIP-এ symlink রাখা যাবে না।"
                total += info.file_size
                if total > MAX_ZIP_UNPACKED:
                    return False, "ZIP extract size সীমা অতিক্রম করেছে।"
            return True, "OK"
    except zipfile.BadZipFile:
        return False, "এটি সঠিক ZIP ফাইল নয়।"


async def start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user = update.effective_user
    with db() as con:
        con.execute("""
            INSERT INTO users(user_id, username, first_seen)
            VALUES (?, ?, ?)
            ON CONFLICT(user_id) DO UPDATE SET username=excluded.username
        """, (user.id, user.username or "", datetime.now(timezone.utc).isoformat()))
        row = con.execute("SELECT banned FROM users WHERE user_id=?", (user.id,)).fetchone()
    if row and row["banned"]:
        await update.message.reply_text("আপনার অ্যাকাউন্টটি বর্তমানে বন্ধ আছে।")
        return

    keyboard = [
        [InlineKeyboardButton("📤 Upload Script", callback_data="help_upload"),
         InlineKeyboardButton("📁 My Projects", callback_data="my_projects")],
        [InlineKeyboardButton("📊 Hosting Info", callback_data="hosting_info")],
    ]
    if is_admin(user.id):
        keyboard.append([InlineKeyboardButton("🛡 Admin Panel", callback_data="admin_panel")])

    await update.message.reply_text(
        "🚀 SAIM SCRIPT HOST\n\n"
        "Python (.py), JavaScript (.js) অথবা ZIP প্রজেক্ট জমা দিন।\n"
        "আপলোড করা ফাইল প্রথমে Admin Review-তে যাবে।\n\n"
        "⚠️ এই সংস্করণ ফাইল সংরক্ষণ ও পরিচালনা করে; "
        "ব্যবহারকারীর আপলোড করা কোড সরাসরি চালায় না।",
        reply_markup=InlineKeyboardMarkup(keyboard)
    )


async def upload_help(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await update.message.reply_text(
        "একটি .py, .js অথবা .zip ফাইল Telegram-এ Document হিসেবে পাঠান।\n"
        "সর্বোচ্চ ফাইল সাইজ: 20 MB।\n"
        "ফাইল Admin Review-এর পর Project list-এ দেখা যাবে।"
    )


async def receive_document(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user = update.effective_user
    message = update.message
    with db() as con:
        row = con.execute("SELECT banned FROM users WHERE user_id=?", (user.id,)).fetchone()
        if row and row["banned"]:
            await message.reply_text("আপনার অ্যাকাউন্টটি বর্তমানে বন্ধ আছে।")
            return

    doc = message.document
    if not doc:
        return
    name = safe_filename(doc.file_name or "upload")
    ext = Path(name).suffix.lower()
    if ext not in ALLOWED:
        await message.reply_text("শুধু .py, .js ও .zip ফাইল গ্রহণ করা হয়।")
        return
    if doc.file_size and doc.file_size > MAX_UPLOAD_BYTES:
        await message.reply_text("ফাইল 20 MB-এর বেশি। ছোট ফাইল পাঠান।")
        return

    UPLOAD_DIR.mkdir(parents=True, exist_ok=True)
    stored = f"{user.id}_{datetime.now(timezone.utc).strftime('%Y%m%d%H%M%S%f')}_{name}"
    target = UPLOAD_DIR / stored
    tg_file = await context.bot.get_file(doc.file_id)
    await tg_file.download_to_drive(custom_path=target)

    if target.stat().st_size > MAX_UPLOAD_BYTES:
        target.unlink(missing_ok=True)
        await message.reply_text("ফাইল 20 MB-এর বেশি হওয়ায় গ্রহণ করা হয়নি।")
        return

    if ext == ".zip":
        ok, reason = zip_is_reasonable(target)
        if not ok:
            target.unlink(missing_ok=True)
            await message.reply_text(f"ZIP গ্রহণ করা হয়নি: {reason}")
            return

    with db() as con:
        cur = con.execute("""
            INSERT INTO projects(user_id, username, file_name, stored_name,
                                 file_size, status, created_at)
            VALUES (?, ?, ?, ?, ?, 'PENDING', ?)
        """, (user.id, user.username or "", name, stored,
              target.stat().st_size, datetime.now(timezone.utc).isoformat()))
        project_id = cur.lastrowid

    await message.reply_text(
        f"✅ ফাইল জমা হয়েছে!\nProject ID: #{project_id}\n"
        "Status: PENDING REVIEW\nAdmin অনুমোদনের পর এটি আপনার Project list-এ আসবে।"
    )

    for admin_id in ADMIN_IDS:
        try:
            kb = InlineKeyboardMarkup([[
                InlineKeyboardButton("✅ Approve", callback_data=f"approve:{project_id}"),
                InlineKeyboardButton("❌ Reject", callback_data=f"reject:{project_id}")
            ]])
            await context.bot.send_message(
                admin_id,
                f"📥 New project #{project_id}\n"
                f"User: {user.id} (@{user.username or 'no_username'})\n"
                f"File: {name}\nSize: {target.stat().st_size} bytes\n"
                "ফাইলটি চালানোর আগে নিজে নিরাপত্তা যাচাই করুন।",
                reply_markup=kb
            )
        except Exception:
            log.exception("Could not notify admin %s", admin_id)


async def projects(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user_id = update.effective_user.id
    with db() as con:
        rows = con.execute(
            "SELECT id, file_name, status, file_size, created_at FROM projects "
            "WHERE user_id=? ORDER BY id DESC LIMIT 20", (user_id,)
        ).fetchall()
    if not rows:
        await update.message.reply_text("এখনো কোনো Project নেই। একটি .py, .js বা .zip ফাইল পাঠান।")
        return
    lines = ["📁 আপনার সাম্প্রতিক Projects:"]
    for r in rows:
        lines.append(
            f"\n#{r['id']} — {r['file_name']}\n"
            f"Status: {r['status']} | Size: {r['file_size']} bytes"
        )
    await update.message.reply_text("\n".join(lines))


async def admin_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not is_admin(update.effective_user.id):
        await update.message.reply_text("এই কমান্ড শুধু Admin-এর জন্য।")
        return
    with db() as con:
        users = con.execute("SELECT COUNT(*) n FROM users").fetchone()["n"]
        total = con.execute("SELECT COUNT(*) n FROM projects").fetchone()["n"]
        pending = con.execute("SELECT COUNT(*) n FROM projects WHERE status='PENDING'").fetchone()["n"]
    await update.message.reply_text(
        f"🛡 SAIM SCRIPT HOST Admin\n\nUsers: {users}\n"
        f"Projects: {total}\nPending review: {pending}\n\n"
        "/pending — Pending projects\n/stats — Statistics"
    )


async def pending(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not is_admin(update.effective_user.id):
        return
    with db() as con:
        rows = con.execute(
            "SELECT id,user_id,file_name,status FROM projects "
            "WHERE status='PENDING' ORDER BY id ASC LIMIT 30"
        ).fetchall()
    if not rows:
        await update.message.reply_text("কোনো pending project নেই।")
        return
    for r in rows:
        kb = InlineKeyboardMarkup([[
            InlineKeyboardButton("✅ Approve", callback_data=f"approve:{r['id']}"),
            InlineKeyboardButton("❌ Reject", callback_data=f"reject:{r['id']}")
        ]])
        await update.message.reply_text(
            f"Project #{r['id']}\nUser: {r['user_id']}\nFile: {r['file_name']}",
            reply_markup=kb
        )


async def stats(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not is_admin(update.effective_user.id):
        return
    with db() as con:
        users = con.execute("SELECT COUNT(*) n FROM users").fetchone()["n"]
        projects_count = con.execute("SELECT COUNT(*) n FROM projects").fetchone()["n"]
        pending_count = con.execute("SELECT COUNT(*) n FROM projects WHERE status='PENDING'").fetchone()["n"]
        approved = con.execute("SELECT COUNT(*) n FROM projects WHERE status='APPROVED'").fetchone()["n"]
    await update.message.reply_text(
        f"📊 Statistics\nUsers: {users}\nProjects: {projects_count}\n"
        f"Pending: {pending_count}\nApproved: {approved}"
    )


async def callback(update: Update, context: ContextTypes.DEFAULT_TYPE):
    q = update.callback_query
    await q.answer()
    user_id = q.from_user.id
    data = q.data

    if data == "help_upload":
        await q.message.reply_text("একটি .py, .js অথবা .zip ফাইল Document হিসেবে পাঠান।")
    elif data == "my_projects":
        with db() as con:
            rows = con.execute(
                "SELECT id,file_name,status,file_size FROM projects "
                "WHERE user_id=? ORDER BY id DESC LIMIT 15", (user_id,)
            ).fetchall()
        if not rows:
            await q.message.reply_text("আপনার কোনো Project নেই।")
        else:
            msg = "\n\n".join(
                f"#{r['id']} {r['file_name']}\n{r['status']} • {r['file_size']} bytes"
                for r in rows
            )
            await q.message.reply_text("📁 My Projects\n\n" + msg)
    elif data == "hosting_info":
        await q.message.reply_text(
            "Hosting Info\n\n"
            "এই bot ফাইল গ্রহণ, সংরক্ষণ ও review করে। "
            "এখনো কোনো user script execute করে না।\n"
            "সার্বক্ষণিক hosting-এর জন্য আলাদা sandbox runner ও persistent storage দরকার।"
        )
    elif data == "admin_panel":
        if not is_admin(user_id):
            await q.message.reply_text("Admin access নেই।")
            return
        await q.message.reply_text("Admin commands:\n/admin\n/pending\n/stats")
    elif data.startswith(("approve:", "reject:")):
        if not is_admin(user_id):
            await q.message.reply_text("Admin access নেই।")
            return
        action, raw_id = data.split(":", 1)
        if not raw_id.isdigit():
            return
        project_id = int(raw_id)
        new_status = "APPROVED" if action == "approve" else "REJECTED"
        with db() as con:
            row = con.execute(
                "SELECT user_id,file_name FROM projects WHERE id=?", (project_id,)
            ).fetchone()
            if not row:
                await q.message.reply_text("Project পাওয়া যায়নি।")
                return
            con.execute("UPDATE projects SET status=? WHERE id=?", (new_status, project_id))
        await q.message.reply_text(f"Project #{project_id}: {new_status}")
        try:
            await context.bot.send_message(
                row["user_id"],
                f"আপনার Project #{project_id} ({row['file_name']}) {new_status} হয়েছে।"
            )
        except Exception:
            pass


async def error_handler(update: object, context: ContextTypes.DEFAULT_TYPE):
    log.exception("Unhandled bot error", exc_info=context.error)


def main():
    if not BOT_TOKEN:
        raise SystemExit("BOT_TOKEN environment variable সেট করুন।")
    if not ADMIN_IDS:
        raise SystemExit("ADMIN_IDS environment variable-এ অন্তত একটি Telegram numeric ID দিন।")
    init_db()
    app = Application.builder().token(BOT_TOKEN).build()
    app.add_handler(CommandHandler("start", start))
    app.add_handler(CommandHandler("upload", upload_help))
    app.add_handler(CommandHandler("projects", projects))
    app.add_handler(CommandHandler("admin", admin_command))
    app.add_handler(CommandHandler("pending", pending))
    app.add_handler(CommandHandler("stats", stats))
    app.add_handler(CallbackQueryHandler(callback))
    app.add_handler(MessageHandler(filters.Document.ALL, receive_document))
    app.add_error_handler(error_handler)
    log.info("SAIM SCRIPT HOST started")
    app.run_polling(allowed_updates=Update.ALL_TYPES)


if __name__ == "__main__":
    main()
