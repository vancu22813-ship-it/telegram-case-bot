
import os
import json
import hmac
import hashlib
import sqlite3
import random
import threading
from datetime import datetime, timezone
from urllib.parse import parse_qsl

from flask import Flask, request, jsonify
from flask_cors import CORS
from waitress import serve
from telegram import Update, WebAppInfo, InlineKeyboardButton, InlineKeyboardMarkup
from telegram.ext import Application, CommandHandler, ContextTypes

# ---------------- CONFIG ----------------

TOKEN = os.getenv("BOT_TOKEN")
DB = os.getenv("DB_PATH", "bot.db")
ADMIN_ID = 8956416314
APP_URL = "https://vancu22813-ship-it.github.io/telegram-case-bot/"

app = Flask(__name__)
CORS(app, origins=[APP_URL])

# Все звёзды и предметы здесь виртуальные.
CATALOG = {
    "pepe": ("Плюш Пепа", 14000000),
    "hat": ("Новогодняя шапка", 2000),
    "gloves": ("Новогодние перчатки", 5000),
    "torch": ("Факел", 500),
    "button_b": ("Клавиша B", 50000),
    "bear": ("Мишка", 15),
    "heart": ("Сердечко", 15),
    "gift": ("Подарок", 25),
    "rose": ("Роза", 25),
    "cake": ("Тортик", 50),
    "rocket": ("Ракета", 50),
    "trophy": ("Кубок", 100),
    "ring": ("Колечко", 100),
}

# Бесплатный ежедневный кейс.
DAILY_REWARDS = [
    ("stars", 1, 35),
    ("stars", 10, 25),
    ("stars", 25, 15),
    ("stars", 100, 5),
    ("item", "torch", 15),
    ("item", "hat", 4),
    ("item", "gloves", 0.9),
    ("item", "button_b", 0.0999999),
    ("item", "pepe", 0.0000001),
]

# Фиксированные обмены: никаких случайных проигрышей.
RECIPES = {
    ("torch", "hat", "regular"): 1500,
    ("hat", "gloves", "regular"): 3000,
    ("gloves", "button_b", "regular"): 40000,
    ("torch", "hat", "newyear"): 1500,
    ("hat", "gloves", "newyear"): 3000,
}

# ---------------- DATABASE ----------------

def connect():
    con = sqlite3.connect(DB, timeout=20)
    con.row_factory = sqlite3.Row
    return con


def setup_db():
    with connect() as con:
        con.executescript("""
        CREATE TABLE IF NOT EXISTS users (
            id INTEGER PRIMARY KEY,
            username TEXT DEFAULT '',
            first_name TEXT DEFAULT '',
            stars REAL DEFAULT 0,
            created_at TEXT DEFAULT CURRENT_TIMESTAMP
        );

        CREATE TABLE IF NOT EXISTS inventory (
            user_id INTEGER NOT NULL,
            gift_id TEXT NOT NULL,
            amount INTEGER DEFAULT 0,
            PRIMARY KEY (user_id, gift_id)
        );

        CREATE TABLE IF NOT EXISTS daily_bonus (
            user_id INTEGER PRIMARY KEY,
            claimed_at TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS tasks (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            title TEXT NOT NULL,
            reward INTEGER DEFAULT 0,
            active INTEGER DEFAULT 1
        );

        CREATE TABLE IF NOT EXISTS task_submissions (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER NOT NULL,
            task_id INTEGER NOT NULL,
            proof TEXT DEFAULT '',
            status TEXT DEFAULT 'pending',
            UNIQUE(user_id, task_id)
        );

        CREATE TABLE IF NOT EXISTS drops (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER NOT NULL,
            username TEXT DEFAULT '',
            reward TEXT NOT NULL,
            created_at TEXT DEFAULT CURRENT_TIMESTAMP
        );

        CREATE TABLE IF NOT EXISTS activity (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER NOT NULL,
            description TEXT NOT NULL,
            created_at TEXT DEFAULT CURRENT_TIMESTAMP
        );
        """)

        # Миграция старой таблицы users.
        columns = {
            row["name"]
            for row in con.execute("PRAGMA table_info(users)").fetchall()
        }
        for name, definition in [
            ("username", "TEXT DEFAULT ''"),
            ("first_name", "TEXT DEFAULT ''"),
            ("stars", "REAL DEFAULT 0"),
            ("created_at", "TEXT"),
        ]:
            if name not in columns:
                con.execute(
                    f"ALTER TABLE users ADD COLUMN {name} {definition}"
                )


setup_db()


def log_activity(user_id, description):
    with connect() as con:
        con.execute(
            "INSERT INTO activity(user_id, description) VALUES (?, ?)",
            (user_id, description)
        )


def ensure_user(user_id, username="", first_name=""):
    with connect() as con:
        con.execute("""
            INSERT INTO users(id, username, first_name)
            VALUES (?, ?, ?)
            ON CONFLICT(id) DO UPDATE SET
                username=excluded.username,
                first_name=excluded.first_name
        """, (user_id, username or "", first_name or ""))


# ---------------- TELEGRAM AUTH ----------------

def telegram_user():
    init_data = request.headers.get("X-Telegram-Init-Data", "")
    if not TOKEN or not init_data:
        return None

    try:
        values = dict(parse_qsl(init_data, keep_blank_values=True))
        received_hash = values.pop("hash", "")
        if not received_hash:
            return None

        data_check = "\n".join(
            f"{key}={value}" for key, value in sorted(values.items())
        )

        secret = hmac.new(
            b"WebAppData",
            TOKEN.encode(),
            hashlib.sha256
        ).digest()

        calculated = hmac.new(
            secret,
            data_check.encode(),
            hashlib.sha256
        ).hexdigest()

        if not hmac.compare_digest(calculated, received_hash):
            return None

        import time
        auth_date = int(values.get("auth_date", "0"))
        if time.time() - auth_date > 86400:
            return None

        user = json.loads(values.get("user", "{}"))
        user_id = int(user["id"])
        ensure_user(
            user_id,
            user.get("username", ""),
            user.get("first_name", "")
        )
        return user

    except Exception:
        return None


def require_user():
    user = telegram_user()
    if not user:
        return None, (jsonify({"error": "Открой сайт через Telegram-бота"}), 401)
    return user, None


def require_admin(user):
    return bool(user and int(user.get("id", 0)) == ADMIN_ID)


# ---------------- BASIC API ----------------

@app.get("/health")
def health():
    return jsonify({"status": "ok", "message": "бот активен"})


@app.get("/api/data")
def api_data():
    user, error = require_user()
    if error:
        return error

    uid = int(user["id"])

    with connect() as con:
        account = con.execute(
            "SELECT * FROM users WHERE id=?", (uid,)
        ).fetchone()

        items = con.execute(
            "SELECT gift_id, amount FROM inventory WHERE user_id=? AND amount>0",
            (uid,)
        ).fetchall()

        tasks = con.execute(
            "SELECT id, title, reward FROM tasks WHERE active=1"
        ).fetchall()

    collection = [
        {"id": row["gift_id"], "amount": row["amount"]}
        for row in items
    ]

    gifts = [
        {"id": key, "name": value[0], "price": value[1]}
        for key, value in CATALOG.items()
    ]

    return jsonify({
        "balance": account["stars"],
        "user": {
            "id": uid,
            "username": user.get("username", ""),
            "first_name": user.get("first_name", "")
        },
        "collection": collection,
        "gifts": gifts,
        "tasks": [dict(row) for row in tasks],
        "is_admin": require_admin(user)
    })


@app.get("/api/balance")
def api_balance():
    user, error = require_user()
    if error:
        return error

    with connect() as con:
        row = con.execute(
            "SELECT stars FROM users WHERE id=?", (user["id"],)
        ).fetchone()

    return jsonify({"balance": row["stars"] if row else 0})


# ---------------- SHOP ----------------

@app.post("/api/gift/redeem")
def redeem_gift():
    user, error = require_user()
    if error:
        return error

    data = request.get_json(silent=True) or {}
    gift_id = str(data.get("gift_id", ""))

    if gift_id not in CATALOG:
        return jsonify({"error": "Такого предмета нет"}), 400

    name, price = CATALOG[gift_id]
    uid = int(user["id"])

    try:
        with connect() as con:
            con.execute("BEGIN IMMEDIATE")
            account = con.execute(
                "SELECT stars FROM users WHERE id=?", (uid,)
            ).fetchone()

            if not account or account["stars"] < price:
                return jsonify({"error": "Недостаточно виртуальных звёзд"}), 400

            con.execute(
                "UPDATE users SET stars=stars-? WHERE id=?",
                (price, uid)
            )
            con.execute("""
                INSERT INTO inventory(user_id, gift_id, amount)
                VALUES (?, ?, 1)
                ON CONFLICT(user_id, gift_id)
                DO UPDATE SET amount=amount+1
            """, (uid, gift_id))

            con.execute(
                "INSERT INTO drops(user_id, username, reward) VALUES (?, ?, ?)",
                (uid, user.get("username", ""), name)
            )

        log_activity(uid, f"Куплен предмет: {name}")
        return jsonify({"ok": True, "message": "Предмет добавлен в коллекцию"})

    except Exception:
        return jsonify({"error": "Не удалось выполнить покупку"}), 500


# ---------------- DAILY CASE ----------------

@app.post("/api/daily")
def daily_case():
    user, error = require_user()
    if error:
        return error

    uid = int(user["id"])
    now = datetime.now(timezone.utc)

    with connect() as con:
        con.execute("BEGIN IMMEDIATE")
        previous = con.execute(
            "SELECT claimed_at FROM daily_bonus WHERE user_id=?",
            (uid,)
        ).fetchone()

        if previous:
            try:
                last = datetime.fromisoformat(
                    previous["claimed_at"].replace("Z", "+00:00")
                )
                seconds_left = 86400 - (now - last).total_seconds()
                if seconds_left > 0:
                    return jsonify({
                        "error": "Кейс уже открыт",
                        "seconds_left": int(seconds_left)
                    }), 400
            except Exception:
                pass

        kind, reward, _ = random.choices(
            DAILY_REWARDS,
            weights=[item[2] for item in DAILY_REWARDS],
            k=1
        )[0]

        con.execute("""
            INSERT INTO daily_bonus(user_id, claimed_at)
            VALUES (?, ?)
            ON CONFLICT(user_id)
            DO UPDATE SET claimed_at=excluded.claimed_at
        """, (uid, now.isoformat()))

        if kind == "stars":
            con.execute(
                "UPDATE users SET stars=stars+? WHERE id=?",
                (reward, uid)
            )
            reward_text = f"{reward} виртуальных ⭐"
        else:
            con.execute("""
                INSERT INTO inventory(user_id, gift_id, amount)
                VALUES (?, ?, 1)
                ON CONFLICT(user_id, gift_id)
                DO UPDATE SET amount=amount+1
            """, (uid, reward))
            reward_text = CATALOG[reward][0]

        con.execute(
            "INSERT INTO drops(user_id, username, reward) VALUES (?, ?, ?)",
            (uid, user.get("username", ""), reward_text)
        )

    log_activity(uid, f"Открыт бесплатный кейс: {reward_text}")
    return jsonify({
        "ok": True,
        "reward": reward_text,
        "type": kind,
        "gift_id": reward if kind == "item" else None,
        "stars": reward if kind == "stars" else 0
    })


# ---------------- FIXED UPGRADES ----------------

@app.post("/api/upgrade/exchange")
def upgrade_exchange():
    user, error = require_user()
    if error:
        return error

    data = request.get_json(silent=True) or {}
    source = str(data.get("source_id", ""))
    target = str(data.get("target_id", ""))
    upgrade_type = str(data.get("upgrade_type", "regular"))

    if source not in CATALOG or target not in CATALOG:
        return jsonify({"error": "Неизвестный предмет"}), 400

    recipe = RECIPES.get((source, target, upgrade_type))
    if recipe is None:
        return jsonify({"error": "Такой обмен не предусмотрен"}), 400

    uid = int(user["id"])

    try:
        with connect() as con:
            con.execute("BEGIN IMMEDIATE")

            owned = con.execute("""
                SELECT amount FROM inventory
                WHERE user_id=? AND gift_id=?
            """, (uid, source)).fetchone()

            account = con.execute(
                "SELECT stars FROM users WHERE id=?", (uid,)
            ).fetchone()

            if not owned or owned["amount"] < 1:
                return jsonify({"error": "У тебя нет исходного предмета"}), 400

            if not account or account["stars"] < recipe:
                return jsonify({"error": "Недостаточно виртуальных звёзд"}), 400

            con.execute("""
                UPDATE inventory SET amount=amount-1
                WHERE user_id=? AND gift_id=?
            """, (uid, source))

            con.execute(
                "UPDATE users SET stars=stars-? WHERE id=?",
                (recipe, uid)
            )

            con.execute("""
                INSERT INTO inventory(user_id, gift_id, amount)
                VALUES (?, ?, 1)
                ON CONFLICT(user_id, gift_id)
                DO UPDATE SET amount=amount+1
            """, (uid, target))

        log_activity(
            uid,
            f"Обмен: {CATALOG[source][0]} → {CATALOG[target][0]}"
        )
        return jsonify({
            "ok": True,
            "message": "Обмен выполнен",
            "source": source,
            "target": target,
            "cost": recipe
        })

    except Exception:
        return jsonify({"error": "Ошибка обмена"}), 500


# ---------------- DROPS ----------------

@app.get("/api/drops")
def get_drops():
    user, error = require_user()
    if error:
        return error

    with connect() as con:
        rows = con.execute("""
            SELECT username, reward, created_at
            FROM drops
            ORDER BY id DESC
            LIMIT 30
        """).fetchall()

    return jsonify({"drops": [
        {
            "username": row["username"] or "Игрок",
            "reward": row["reward"],
            "created_at": row["created_at"]
        }
        for row in rows
    ]})


# ---------------- TASKS ----------------

@app.get("/api/tasks")
def get_tasks():
    user, error = require_user()
    if error:
        return error

    with connect() as con:
        rows = con.execute("""
            SELECT id, title, reward FROM tasks WHERE active=1
        """).fetchall()

    return jsonify({"tasks": [dict(row) for row in rows]})


@app.post("/api/task/submit")
def submit_task():
    user, error = require_user()
    if error:
        return error

    data = request.get_json(silent=True) or {}
    try:
        task_id = int(data.get("task_id"))
    except (ValueError, TypeError):
        return jsonify({"error": "Неверное задание"}), 400

    proof = str(data.get("proof", ""))[:1000]
    uid = int(user["id"])

    with connect() as con:
        task = con.execute(
            "SELECT id FROM tasks WHERE id=? AND active=1",
            (task_id,)
        ).fetchone()

        if not task:
            return jsonify({"error": "Задание не найдено"}), 404

        try:
            con.execute("""
                INSERT INTO task_submissions(user_id, task_id, proof)
                VALUES (?, ?, ?)
            """, (uid, task_id, proof))
        except sqlite3.IntegrityError:
            return jsonify({"error": "Заявка уже отправлена"}), 400

    return jsonify({"ok": True, "message": "Отправлено на проверку"})


# ---------------- ADMIN ----------------

@app.get("/api/admin/users")
def admin_users():
    user, error = require_user()
    if error:
        return error
    if not require_admin(user):
        return jsonify({"error": "Нет доступа"}), 403

    with connect() as con:
        rows = con.execute("""
            SELECT id, username, first_name, stars
            FROM users ORDER BY id DESC LIMIT 200
        """).fetchall()

    return jsonify({"users": [dict(row) for row in rows]})


@app.get("/api/admin/user")
def admin_user():
    user, error = require_user()
    if error:
        return error
    if not require_admin(user):
        return jsonify({"error": "Нет доступа"}), 403

    try:
        uid = int(request.args.get("user_id"))
    except (ValueError, TypeError):
        return jsonify({"error": "Неверный ID"}), 400

    with connect() as con:
        row = con.execute(
            "SELECT id, username, first_name, stars FROM users WHERE id=?",
            (uid,)
        ).fetchone()

    if not row:
        return jsonify({"error": "Пользователь не найден"}), 404

    return jsonify({"user": dict(row)})


@app.post("/api/admin/add-stars")
def admin_add_stars():
    user, error = require_user()
    if error:
        return error
    if not require_admin(user):
        return jsonify({"error": "Нет доступа"}), 403

    data = request.get_json(silent=True) or {}

    try:
        uid = int(data.get("user_id"))
        amount = int(data.get("amount"))
    except (ValueError, TypeError):
        return jsonify({"error": "Неверные данные"}), 400

    if amount <= 0 or amount > 1000000000:
        return jsonify({"error": "Недопустимое количество"}), 400

    with connect() as con:
        result = con.execute(
            "UPDATE users SET stars=stars+? WHERE id=?",
            (amount, uid)
        )

        if result.rowcount == 0:
            return jsonify({"error": "Пользователь не найден"}), 404

    log_activity(uid, f"Начислено {amount} виртуальных звёзд администратором")
    return jsonify({"ok": True})


@app.post("/api/admin/task/create")
def admin_create_task():
    user, error = require_user()
    if error:
        return error
    if not require_admin(user):
        return jsonify({"error": "Нет доступа"}), 403

    data = request.get_json(silent=True) or {}
    title = str(data.get("title", "")).strip()[:150]

    try:
        reward = int(data.get("reward", 0))
    except (ValueError, TypeError):
        return jsonify({"error": "Неверная награда"}), 400

    if not title or reward < 0 or reward > 1000000:
        return jsonify({"error": "Проверь название и награду"}), 400

    with connect() as con:
        con.execute(
            "INSERT INTO tasks(title, reward) VALUES (?, ?)",
            (title, reward)
        )

    return jsonify({"ok": True})


@app.post("/api/admin/task/delete")
def admin_delete_task():
    user, error = require_user()
    if error:
        return error
    if not require_admin(user):
        return jsonify({"error": "Нет доступа"}), 403

    data = request.get_json(silent=True) or {}
    try:
        task_id = int(data.get("task_id"))
    except (ValueError, TypeError):
        return jsonify({"error": "Неверное задание"}), 400

    with connect() as con:
        con.execute("UPDATE tasks SET active=0 WHERE id=?", (task_id,))

    return jsonify({"ok": True})


@app.get("/api/admin/task/pending")
def admin_pending_tasks():
    user, error = require_user()
    if error:
        return error
    if not require_admin(user):
        return jsonify({"error": "Нет доступа"}), 403

    with connect() as con:
        rows = con.execute("""
            SELECT s.id, s.user_id, s.task_id, s.proof,
                   t.title, t.reward
            FROM task_submissions s
            JOIN tasks t ON t.id=s.task_id
            WHERE s.status='pending'
            ORDER BY s.id DESC
        """).fetchall()

    return jsonify({"submissions": [dict(row) for row in rows]})


@app.post("/api/admin/task/review")
def admin_review_task():
    user, error = require_user()
    if error:
        return error
    if not require_admin(user):
        return jsonify({"error": "Нет доступа"}), 403

    data = request.get_json(silent=True) or {}

    try:
        submission_id = int(data.get("submission_id"))
    except (ValueError, TypeError):
        return jsonify({"error": "Неверная заявка"}), 400

    approve = bool(data.get("approve"))

    with connect() as con:
        con.execute("BEGIN IMMEDIATE")
        submission = con.execute("""
            SELECT s.user_id, s.task_id, s.status, t.reward
            FROM task_submissions s
            JOIN tasks t ON t.id=s.task_id
            WHERE s.id=?
        """, (submission_id,)).fetchone()

        if not submission or submission["status"] != "pending":
            return jsonify({"error": "Заявка уже обработана или не найдена"}), 404

        status = "approved" if approve else "rejected"
        con.execute(
            "UPDATE task_submissions SET status=? WHERE id=?",
            (status, submission_id)
        )

        if approve:
            con.execute(
                "UPDATE users SET stars=stars+? WHERE id=?",
                (submission["reward"], submission["user_id"])
            )

    return jsonify({"ok": True})


# ---------------- TELEGRAM BOT ----------------

async def start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    tg_user = update.effective_user
    ensure_user(tg_user.id, tg_user.username, tg_user.first_name)

    keyboard = InlineKeyboardMarkup([[
        InlineKeyboardButton(
            "Открыть STARS UPGRADER",
            web_app=WebAppInfo(url=APP_URL)
        )
    ]])

    await update.message.reply_text(
        "Добро пожаловать в STARS UPGRADER!\n"
        "Здесь используются только внутренние виртуальные звёзды "
        "и виртуальные предметы.",
        reply_markup=keyboard
    )


async def balance_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    uid = update.effective_user.id
    ensure_user(
        uid,
        update.effective_user.username,
        update.effective_user.first_name
    )

    with connect() as con:
        row = con.execute(
            "SELECT stars FROM users WHERE id=?", (uid,)
        ).fetchone()

    await update.message.reply_text(
        f"Твой баланс: {row['stars'] if row else 0} виртуальных ⭐"
    )


async def admin_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if update.effective_user.id != ADMIN_ID:
        await update.message.reply_text("Нет доступа.")
        return

    await update.message.reply_text(
        "Админ-панель доступна на сайте STARS UPGRADER."
    )


def run_bot():
    if not TOKEN:
        print("BOT_TOKEN не задан в Railway Variables")
        return

    application = Application.builder().token(TOKEN).build()
    application.add_handler(CommandHandler("start", start))
    application.add_handler(CommandHandler("balance", balance_command))
    application.add_handler(CommandHandler("admin", admin_command))
    application.run_polling()


# ---------------- START SERVER ----------------

if __name__ == "__main__":
    threading.Thread(target=run_bot, daemon=True).start()
    serve(app, host="0.0.0.0", port=int(os.getenv("PORT", 8080)))
