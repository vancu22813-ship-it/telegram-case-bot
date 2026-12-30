import os
import json
import hmac
import hashlib
import sqlite3
import threading
import time
from urllib.parse import parse_qsl

from flask import Flask, request, jsonify
from waitress import serve

from telegram import (
    Update,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    WebAppInfo,
)
from telegram.ext import (
    Application,
    CommandHandler,
    ContextTypes,
)

# =========================
# ОСНОВНЫЕ НАСТРОЙКИ
# =========================

TOKEN = os.getenv("BOT_TOKEN")
ADMIN_IDS = {8956416314}

APP_URL = "https://vancu22813-ship-it.github.io/telegram-case-bot/"
DB = os.getenv("DB_PATH", "bot.db")

if not TOKEN:
    raise RuntimeError("Не задан BOT_TOKEN в Railway Variables")

GIFTS = {
    "bear": {"name": "Мишка", "emoji": "🧸", "price": 15},
    "heart": {"name": "Сердечко", "emoji": "❤️", "price": 15},
    "gift": {"name": "Подарок", "emoji": "🎁", "price": 25},
    "rose": {"name": "Роза", "emoji": "🌹", "price": 25},
    "cake": {"name": "Торт", "emoji": "🎂", "price": 50},
    "rocket": {"name": "Ракета", "emoji": "🚀", "price": 50},
    "trophy": {"name": "Кубок", "emoji": "🏆", "price": 100},
    "ring": {"name": "Колечко", "emoji": "💍", "price": 100},
}

web = Flask(__name__)


# =========================
# БАЗА ДАННЫХ
# =========================

def connect_db():
    con = sqlite3.connect(DB, timeout=30)
    con.row_factory = sqlite3.Row
    return con


def setup_db():
    with connect_db() as con:
        con.execute("""
            CREATE TABLE IF NOT EXISTS users (
                id INTEGER PRIMARY KEY,
                username TEXT,
                first_name TEXT,
                stars INTEGER DEFAULT 0,
                level INTEGER DEFAULT 1,
                invited_by INTEGER,
                created_at INTEGER
            )
        """)

        con.execute("""
            CREATE TABLE IF NOT EXISTS gifts (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id INTEGER NOT NULL,
                gift_key TEXT NOT NULL,
                created_at INTEGER NOT NULL
            )
        """)

        con.execute("""
            CREATE TABLE IF NOT EXISTS tasks (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                title TEXT NOT NULL,
                description TEXT DEFAULT '',
                reward INTEGER DEFAULT 2,
                link TEXT DEFAULT '',
                active INTEGER DEFAULT 1
            )
        """)

        con.execute("""
            CREATE TABLE IF NOT EXISTS task_submissions (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id INTEGER NOT NULL,
                task_id INTEGER NOT NULL,
                status TEXT DEFAULT 'pending',
                created_at INTEGER NOT NULL,
                UNIQUE(user_id, task_id)
            )
        """)

        con.execute("""
            CREATE TABLE IF NOT EXISTS daily_bonus (
                user_id INTEGER PRIMARY KEY,
                last_claim INTEGER NOT NULL
            )
        """)

        con.execute("""
            CREATE TABLE IF NOT EXISTS referral_rewards (
                invited_user INTEGER PRIMARY KEY,
                inviter_user INTEGER NOT NULL,
                created_at INTEGER NOT NULL
            )
        """)


def register_user(user_id, username="", first_name="", inviter=None):
    with connect_db() as con:
        cur = con.execute("""
            INSERT OR IGNORE INTO users
            (id, username, first_name, stars, level, invited_by, created_at)
            VALUES (?, ?, ?, 0, 1, ?, ?)
        """, (
            user_id,
            username or "",
            first_name or "",
            inviter if inviter and inviter != user_id else None,
            int(time.time()),
        ))

        if cur.rowcount == 1 and inviter and inviter != user_id:
            inviter_exists = con.execute(
                "SELECT id FROM users WHERE id = ?", (inviter,)
            ).fetchone()

            if inviter_exists:
                con.execute(
                    "UPDATE users SET stars = stars + 2 WHERE id = ?",
                    (inviter,),
                )
                con.execute("""
                    INSERT OR IGNORE INTO referral_rewards
                    (invited_user, inviter_user, created_at)
                    VALUES (?, ?, ?)
                """, (user_id, inviter, int(time.time())))

        con.execute("""
            UPDATE users SET username = ?, first_name = ?
            WHERE id = ?
        """, (username or "", first_name or "", user_id))


def get_user(user_id):
    with connect_db() as con:
        return con.execute(
            "SELECT * FROM users WHERE id = ?", (user_id,)
        ).fetchone()


def get_collection(user_id):
    with connect_db() as con:
        rows = con.execute("""
            SELECT gift_key, COUNT(*) AS quantity
            FROM gifts
            WHERE user_id = ?
            GROUP BY gift_key
        """, (user_id,)).fetchall()

    result = []
    for row in rows:
        gift = GIFTS.get(row["gift_key"])
        if gift:
            result.append({
                "key": row["gift_key"],
                "name": gift["name"],
                "emoji": gift["emoji"],
                "quantity": row["quantity"],
            })
    return result


def get_referral_count(user_id):
    with connect_db() as con:
        row = con.execute("""
            SELECT COUNT(*) AS total
            FROM referral_rewards WHERE inviter_user = ?
        """, (user_id,)).fetchone()
    return row["total"]


# =========================
# ПРОВЕРКА TELEGRAM MINI APP
# =========================

def validate_telegram_data(init_data):
    if not init_data:
        return None

    try:
        data = dict(parse_qsl(init_data, keep_blank_values=True))
        received_hash = data.pop("hash", None)

        if not received_hash:
            return None

        auth_date = int(data.get("auth_date", "0"))
        if time.time() - auth_date > 86400 or auth_date > time.time() + 60:
            return None

        data_check_string = "\n".join(
            f"{key}={value}" for key, value in sorted(data.items())
        )

        secret_key = hmac.new(
            b"WebAppData",
            TOKEN.encode(),
            hashlib.sha256,
        ).digest()

        calculated_hash = hmac.new(
            secret_key,
            data_check_string.encode(),
            hashlib.sha256,
        ).hexdigest()

        if not hmac.compare_digest(calculated_hash, received_hash):
            return None

        user_data = json.loads(data["user"])
        return user_data

    except Exception:
        return None


def authorized_user():
    body = request.get_json(silent=True) or {}
    init_data = body.get("initData", "")
    telegram_user = validate_telegram_data(init_data)

    if not telegram_user:
        return None

    user_id = int(telegram_user["id"])
    register_user(
        user_id,
        telegram_user.get("username", ""),
        telegram_user.get("first_name", ""),
    )
    return user_id


def admin_required(user_id):
    return user_id in ADMIN_IDS


# =========================
# CORS
# =========================

@web.after_request
def add_cors(response):
    response.headers["Access-Control-Allow-Origin"] = (
        "https://vancu22813-ship-it.github.io"
    )
    response.headers["Access-Control-Allow-Headers"] = "Content-Type"
    response.headers["Access-Control-Allow-Methods"] = "GET, POST, OPTIONS"
    return response


@web.route("/health", methods=["GET"])
def health():
    return jsonify({"status": "ok", "message": "STARS UPGRADER работает"})


# =========================
# ДАННЫЕ ПОЛЬЗОВАТЕЛЯ
# =========================

@web.route("/api/data", methods=["POST", "OPTIONS"])
@web.route("/api/balance", methods=["POST", "OPTIONS"])
def api_data():
    if request.method == "OPTIONS":
        return "", 204

    user_id = authorized_user()
    if not user_id:
        return jsonify({"error": "Не удалось проверить Telegram"}), 401

    user = get_user(user_id)

    return jsonify({
        "id": user["id"],
        "username": user["username"],
        "first_name": user["first_name"],
        "stars": user["stars"],
        "level": user["level"],
        "gifts": get_collection(user_id),
        "referrals": get_referral_count(user_id),
        "gift_catalog": GIFTS,
    })


# =========================
# ПОКУПКА ВИРТУАЛЬНОГО ПОДАРКА
# =========================

@web.route("/api/gift/redeem", methods=["POST", "OPTIONS"])
def redeem_gift():
    if request.method == "OPTIONS":
        return "", 204

    user_id = authorized_user()
    if not user_id:
        return jsonify({"error": "Ошибка авторизации"}), 401

    body = request.get_json(silent=True) or {}
    gift_key = body.get("gift")

    if gift_key not in GIFTS:
        return jsonify({"error": "Такого подарка нет"}), 400

    gift = GIFTS[gift_key]
    price = gift["price"]

    with connect_db() as con:
        con.execute("BEGIN IMMEDIATE")
        user = con.execute(
            "SELECT stars FROM users WHERE id = ?", (user_id,)
        ).fetchone()

        if not user or user["stars"] < price:
            return jsonify({"error": "Недостаточно звёзд"}), 400

        con.execute(
            "UPDATE users SET stars = stars - ? WHERE id = ?",
            (price, user_id),
        )
        con.execute("""
            INSERT INTO gifts (user_id, gift_key, created_at)
            VALUES (?, ?, ?)
        """, (user_id, gift_key, int(time.time())))

        new_balance = user["stars"] - price

    return jsonify({
        "success": True,
        "message": "Подарок добавлен в коллекцию",
        "stars": new_balance,
        "gift": gift,
    })


# =========================
# ЕЖЕДНЕВНЫЙ БОНУС
# =========================

@web.route("/api/daily", methods=["POST", "OPTIONS"])
def daily_bonus_api():
    if request.method == "OPTIONS":
        return "", 204

    user_id = authorized_user()
    if not user_id:
        return jsonify({"error": "Ошибка авторизации"}), 401

    now = int(time.time())
    with connect_db() as con:
        row = con.execute(
            "SELECT last_claim FROM daily_bonus WHERE user_id = ?",
            (user_id,),
        ).fetchone()

        if row and now - row["last_claim"] < 86400:
            return jsonify({"error": "Бонус уже получен сегодня"}), 400

        con.execute("""
            INSERT INTO daily_bonus (user_id, last_claim)
            VALUES (?, ?)
            ON CONFLICT(user_id) DO UPDATE SET last_claim = excluded.last_claim
        """, (user_id, now))

        con.execute(
            "UPDATE users SET stars = stars + 1 WHERE id = ?",
            (user_id,),
        )
        user = con.execute(
            "SELECT stars FROM users WHERE id = ?", (user_id,)
        ).fetchone()

    return jsonify({"success": True, "stars": user["stars"]})


# =========================
# ЗАДАНИЯ
# =========================

@web.route("/api/tasks", methods=["POST", "OPTIONS"])
def tasks_api():
    if request.method == "OPTIONS":
        return "", 204

    user_id = authorized_user()
    if not user_id:
        return jsonify({"error": "Ошибка авторизации"}), 401

    with connect_db() as con:
        rows = con.execute("""
            SELECT t.id, t.title, t.description, t.reward, t.link,
                   s.status
            FROM tasks t
            LEFT JOIN task_submissions s
              ON s.task_id = t.id AND s.user_id = ?
            WHERE t.active = 1
            ORDER BY t.id DESC
        """, (user_id,)).fetchall()

    return jsonify({"tasks": [dict(row) for row in rows]})


@web.route("/api/task/submit", methods=["POST", "OPTIONS"])
def submit_task():
    if request.method == "OPTIONS":
        return "", 204

    user_id = authorized_user()
    if not user_id:
        return jsonify({"error": "Ошибка авторизации"}), 401

    body = request.get_json(silent=True) or {}
    task_id = body.get("task_id")

    try:
        task_id = int(task_id)
    except (ValueError, TypeError):
        return jsonify({"error": "Неверное задание"}), 400

    with connect_db() as con:
        task = con.execute(
            "SELECT id FROM tasks WHERE id = ? AND active = 1",
            (task_id,),
        ).fetchone()

        if not task:
            return jsonify({"error": "Задание не найдено"}), 404

        try:
            con.execute("""
                INSERT INTO task_submissions
                (user_id, task_id, status, created_at)
                VALUES (?, ?, 'pending', ?)
            """, (user_id, task_id, int(time.time())))
        except sqlite3.IntegrityError:
            return jsonify({"error": "Заявка уже отправлена"}), 400

    return jsonify({
        "success": True,
        "message": "Заявка отправлена администратору на проверку",
    })


# =========================
# АДМИН: СПИСОК ПОЛЬЗОВАТЕЛЕЙ
# =========================

@web.route("/api/admin/users", methods=["POST", "OPTIONS"])
def admin_users():
    if request.method == "OPTIONS":
        return "", 204

    user_id = authorized_user()
    if not user_id or not admin_required(user_id):
        return jsonify({"error": "Нет доступа"}), 403

    with connect_db() as con:
        rows = con.execute("""
            SELECT id, username, first_name, stars, level, created_at
            FROM users ORDER BY created_at DESC
        """).fetchall()

    return jsonify({"users": [dict(row) for row in rows]})


# =========================
# АДМИН: ПРОФИЛЬ ПОЛЬЗОВАТЕЛЯ
# =========================

@web.route("/api/admin/user", methods=["POST", "OPTIONS"])
def admin_user_profile():
    if request.method == "OPTIONS":
        return "", 204

    admin_id = authorized_user()
    if not admin_id or not admin_required(admin_id):
        return jsonify({"error": "Нет доступа"}), 403

    body = request.get_json(silent=True) or {}
    try:
        target_id = int(body.get("user_id"))
    except (ValueError, TypeError):
        return jsonify({"error": "Неверный ID"}), 400

    user = get_user(target_id)
    if not user:
        return jsonify({"error": "Пользователь не найден"}), 404

    return jsonify({
        "id": user["id"],
        "username": user["username"],
        "first_name": user["first_name"],
        "stars": user["stars"],
        "level": user["level"],
        "gifts": get_collection(target_id),
        "referrals": get_referral_count(target_id),
    })


# =========================
# АДМИН: НАЧИСЛЕНИЕ ЗВЁЗД
# =========================

@web.route("/api/admin/add-stars", methods=["POST", "OPTIONS"])
def admin_add_stars():
    if request.method == "OPTIONS":
        return "", 204

    admin_id = authorized_user()
    if not admin_id or not admin_required(admin_id):
        return jsonify({"error": "Нет доступа"}), 403

    body = request.get_json(silent=True) or {}

    try:
        target_id = int(body.get("user_id"))
        amount = int(body.get("amount"))
    except (ValueError, TypeError):
        return jsonify({"error": "Проверь ID и количество звёзд"}), 400

    if amount <= 0 or amount > 1000000:
        return jsonify({"error": "Недопустимое количество"}), 400

    with connect_db() as con:
        cur = con.execute(
            "UPDATE users SET stars = stars + ? WHERE id = ?",
            (amount, target_id),
        )
        if cur.rowcount == 0:
            return jsonify({"error": "Пользователь не найден"}), 404

    return jsonify({"success": True, "message": "Звёзды начислены"})


# =========================
# АДМИН: СОЗДАНИЕ ЗАДАНИЯ
# =========================

@web.route("/api/admin/task/create", methods=["POST", "OPTIONS"])
def admin_create_task():
    if request.method == "OPTIONS":
        return "", 204

    admin_id = authorized_user()
    if not admin_id or not admin_required(admin_id):
        return jsonify({"error": "Нет доступа"}), 403

    body = request.get_json(silent=True) or {}
    title = str(body.get("title", "")).strip()
    description = str(body.get("description", "")).strip()
    link = str(body.get("link", "")).strip()

    try:
        reward = int(body.get("reward", 2))
    except (ValueError, TypeError):
        return jsonify({"error": "Неверная награда"}), 400

    if not title or len(title) > 150 or reward < 1 or reward > 10000:
        return jsonify({"error": "Проверь название и награду"}), 400

    with connect_db() as con:
        cur = con.execute("""
            INSERT INTO tasks (title, description, reward, link, active)
            VALUES (?, ?, ?, ?, 1)
        """, (title, description, reward, link))

    return jsonify({"success": True, "task_id": cur.lastrowid})


# =========================
# АДМИН: УДАЛЕНИЕ ЗАДАНИЯ
# =========================

@web.route("/api/admin/task/delete", methods=["POST", "OPTIONS"])
def admin_delete_task():
    if request.method == "OPTIONS":
        return "", 204

    admin_id = authorized_user()
    if not admin_id or not admin_required(admin_id):
        return jsonify({"error": "Нет доступа"}), 403

    body = request.get_json(silent=True) or {}

    try:
        task_id = int(body.get("task_id"))
    except (ValueError, TypeError):
        return jsonify({"error": "Неверный ID задания"}), 400

    with connect_db() as con:
        con.execute(
            "UPDATE tasks SET active = 0 WHERE id = ?", (task_id,)
        )

    return jsonify({"success": True})


# =========================
# АДМИН: ПРОВЕРКА ЗАДАНИЙ
# =========================

@web.route("/api/admin/task/pending", methods=["POST", "OPTIONS"])
def admin_pending_tasks():
    if request.method == "OPTIONS":
        return "", 204

    admin_id = authorized_user()
    if not admin_id or not admin_required(admin_id):
        return jsonify({"error": "Нет доступа"}), 403

    with connect_db() as con:
        rows = con.execute("""
            SELECT s.id, s.user_id, s.task_id, s.created_at,
                   t.title, t.reward
            FROM task_submissions s
            JOIN tasks t ON t.id = s.task_id
            WHERE s.status = 'pending'
            ORDER BY s.created_at ASC
        """).fetchall()

    return jsonify({"submissions": [dict(row) for row in rows]})


@web.route("/api/admin/task/review", methods=["POST", "OPTIONS"])
def admin_review_task():
    if request.method == "OPTIONS":
        return "", 204

    admin_id = authorized_user()
    if not admin_id or not admin_required(admin_id):
        return jsonify({"error": "Нет доступа"}), 403

    body = request.get_json(silent=True) or {}

    try:
        submission_id = int(body.get("submission_id"))
    except (ValueError, TypeError):
        return jsonify({"error": "Неверная заявка"}), 400

    approve = body.get("approve") is True

    with connect_db() as con:
        con.execute("BEGIN IMMEDIATE")
        submission = con.execute("""
            SELECT s.user_id, s.task_id, s.status, t.reward
            FROM task_submissions s
            JOIN tasks t ON t.id = s.task_id
            WHERE s.id = ?
        """, (submission_id,)).fetchone()

        if not submission or submission["status"] != "pending":
            return jsonify({"error": "Заявка уже обработана или не найдена"}), 400

        status = "approved" if approve else "rejected"
        con.execute(
            "UPDATE task_submissions SET status = ? WHERE id = ?",
            (status, submission_id),
        )

        if approve:
            con.execute(
                "UPDATE users SET stars = stars + ? WHERE id = ?",
                (submission["reward"], submission["user_id"]),
            )

    return jsonify({"success": True, "status": status})


# =========================
# TELEGRAM-БОТ
# =========================

async def start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user = update.effective_user
    inviter = None

    if context.args:
        arg = context.args[0]
        if arg.startswith("ref_"):
            try:
                inviter = int(arg[4:])
            except ValueError:
                inviter = None

    register_user(
        user.id,
        user.username or "",
        user.first_name or "",
        inviter,
    )

    keyboard = [[
        InlineKeyboardButton(
            "⭐ Открыть STARS UPGRADER",
            web_app=WebAppInfo(url=APP_URL),
        )
    ]]

    await update.message.reply_text(
        "Добро пожаловать в STARS UPGRADER! ⭐\n\n"
        "Здесь можно собирать виртуальные звёзды, "
        "выполнять задания и пополнять свою коллекцию подарков.",
        reply_markup=InlineKeyboardMarkup(keyboard),
    )


async def balance_command(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE,
):
    user = get_user(update.effective_user.id)
    if not user:
        register_user(
            update.effective_user.id,
            update.effective_user.username or "",
            update.effective_user.first_name or "",
        )
        user = get_user(update.effective_user.id)

    await update.message.reply_text(
        f"Твой баланс: ⭐ {user['stars']}\n"
        f"Уровень: {user['level']}"
    )


async def admin_command(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE,
):
    if update.effective_user.id not in ADMIN_IDS:
        await update.message.reply_text("У тебя нет доступа.")
        return

    await update.message.reply_text(
        "Администратор подтверждён.\n"
        "Управление пользователями, заданиями и заявками "
        "доступно через административный раздел приложения."
    )


def run_web():
    port = int(os.getenv("PORT", "8080"))
    serve(web, host="0.0.0.0", port=port)


def main():
    setup_db()

    threading.Thread(target=run_web, daemon=True).start()

    application = Application.builder().token(TOKEN).build()
    application.add_handler(CommandHandler("start", start))
    application.add_handler(CommandHandler("balance", balance_command))
    application.add_handler(CommandHandler("admin", admin_command))

    print("STARS UPGRADER запущен")
    application.run_polling()


if __name__ == "__main__":
    main()
