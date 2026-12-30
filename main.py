
import os
import sqlite3
from datetime import date

from telegram import (
    Update,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    WebAppInfo
)

from telegram.ext import (
    Application,
    CommandHandler,
    CallbackQueryHandler,
    ContextTypes
)

TOKEN = os.getenv("BOT_TOKEN")
DB = "bot.db"

APP_URL = "https://vancu22813-ship-it.github.io/telegram-case-bot/"


def setup():
    with sqlite3.connect(DB) as con:
        con.execute("""
            CREATE TABLE IF NOT EXISTS users (
                id INTEGER PRIMARY KEY,
                stars REAL DEFAULT 0,
                level INTEGER DEFAULT 1,
                task_done INTEGER DEFAULT 0,
                last_case TEXT DEFAULT '',
                invited_by INTEGER DEFAULT 0
            )
        """)


def add_user(uid):
    with sqlite3.connect(DB) as con:
        con.execute(
            "INSERT OR IGNORE INTO users (id) VALUES (?)",
            (uid,)
        )


def get_user(uid):
    add_user(uid)
    with sqlite3.connect(DB) as con:
        return con.execute(
            "SELECT stars, level, task_done, last_case "
            "FROM users WHERE id=?",
            (uid,)
        ).fetchone()


def change_stars(uid, amount):
    with sqlite3.connect(DB) as con:
        con.execute(
            "UPDATE users SET stars=stars+? WHERE id=?",
            (amount, uid)
        )


def menu():
    return InlineKeyboardMarkup([
        [InlineKeyboardButton(
            "🚀 Открыть STARS UPGRADER",
            web_app=WebAppInfo(url=APP_URL)
        )],
        [InlineKeyboardButton("⭐ Баланс", callback_data="balance")],
        [InlineKeyboardButton("🎁 Бесплатный кейс", callback_data="case")],
        [InlineKeyboardButton("📋 Задание", callback_data="task")],
        [InlineKeyboardButton("👥 Пригласить друга", callback_data="ref")],
        [InlineKeyboardButton("🚀 Улучшение", callback_data="upgrade")]
    ])


async def start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    uid = update.effective_user.id
    add_user(uid)

    if context.args:
        try:
            inviter = int(context.args[0])

            if inviter != uid:
                with sqlite3.connect(DB) as con:
                    cur = con.execute(
                        "UPDATE users SET invited_by=? "
                        "WHERE id=? AND invited_by=0",
                        (inviter, uid)
                    )

                    if cur.rowcount:
                        add_user(inviter)
                        change_stars(inviter, 2)

        except ValueError:
            pass

    await update.message.reply_text(
        "🎮 Добро пожаловать в STARS UPGRADER!\n"
        "Здесь ты можешь зарабатывать виртуальные звёзды.",
        reply_markup=menu()
    )


async def buttons(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    await query.answer()

    uid = query.from_user.id
    stars, level, task_done, last_case = get_user(uid)

    if query.data == "balance":
        await query.edit_message_text(
            f"⭐ Твой баланс: {stars} виртуальных очков\n"
            f"🚀 Уровень: {level}",
            reply_markup=menu()
        )

    elif query.data == "case":
        today = date.today().isoformat()

        if last_case == today:
            msg = "🎁 Бесплатный кейс сегодня уже получен."
        else:
            with sqlite3.connect(DB) as con:
                con.execute(
                    "UPDATE users SET stars=stars+1, last_case=? "
                    "WHERE id=?",
                    (today, uid)
                )

            msg = "🎉 Ты получил 1 виртуальное очко!"

        await query.edit_message_text(msg, reply_markup=menu())

    elif query.data == "task":
        if task_done:
            msg = "✅ Задание уже выполнено."
        else:
            with sqlite3.connect(DB) as con:
                con.execute(
                    "UPDATE users SET stars=stars+0.5, task_done=1 "
                    "WHERE id=?",
                    (uid,)
                )

            msg = "✅ Начислено 0.5 виртуального очка."

        await query.edit_message_text(msg, reply_markup=menu())

    elif query.data == "ref":
        me = await context.bot.get_me()
        link = f"https://t.me/{me.username}?start={uid}"

        await query.edit_message_text(
            f"👥 Твоя ссылка для приглашения:\n{link}\n\n"
            "За нового приглашённого участника начисляется "
            "2 виртуальных очка.",
            reply_markup=menu()
        )

    elif query.data == "upgrade":
        if stars >= 5:
            with sqlite3.connect(DB) as con:
                con.execute(
                    "UPDATE users SET stars=stars-5, level=level+1 "
                    "WHERE id=?",
                    (uid,)
                )

            msg = "🚀 Улучшение куплено! Уровень повышен."
        else:
            msg = "Не хватает очков. Нужно 5."

        await query.edit_message_text(msg, reply_markup=menu())


def main():
    if not TOKEN:
        raise RuntimeError("BOT_TOKEN не найден!")

    setup()

    app = Application.builder().token(TOKEN).build()

    app.add_handler(CommandHandler("start", start))
    app.add_handler(CallbackQueryHandler(buttons))

    print("STARS UPGRADER запущен!")

    app.run_polling()


if __name__ == "__main__":
    main()
