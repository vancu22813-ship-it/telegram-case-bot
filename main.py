import os
from telegram import Update
from telegram.ext import Application, CommandHandler, ContextTypes

users = {}

async def start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user_id = update.effective_user.id
    if user_id not in users:
        users[user_id] = 100
    await update.message.reply_text(
        "🎮 Добро пожаловать в Telegram Case Bot!\n"
        "💰 Твой баланс: 100 монет\n"
        "Используй /balance."
    )

async def balance(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user_id = update.effective_user.id
    coins = users.get(user_id, 100)
    await update.message.reply_text(f"💰 Твой баланс: {coins} монет")

def main():
    token = os.getenv("BOT_TOKEN")
    if not token:
        raise RuntimeError("BOT_TOKEN не найден!")

    app = Application.builder().token(token).build()
    app.add_handler(CommandHandler("start", start))
    app.add_handler(CommandHandler("balance", balance))
    app.run_polling()

if __name__ == "__main__":
    main()
