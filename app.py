from bot import BotHandler, start_polling_thread
from broker_lookup import BrokerLookup
from loads_store import LoadsStore
from settings import data_dir, env
from tg import Telegram
from webhook_server import create_app

store = LoadsStore(data_dir() / "nana.db")
telegram = Telegram()
app = create_app(store, telegram, BrokerLookup())

# Бот (приём команд /load) и приём звонков от Zoom работают в одном сервисе
if env("START_BOT", "1") == "1":
    start_polling_thread(telegram, BotHandler(store))


if __name__ == "__main__":
    import os

    app.run(host="0.0.0.0", port=int(os.environ.get("PORT", 8080)))
