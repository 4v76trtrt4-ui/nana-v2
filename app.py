from bot import BotHandler, start_polling_thread
from broker_lookup import BrokerLookup
from loads_store import LoadsStore
from settings import data_dir, env
from tg import Telegram
from webhook_server import create_app

import sys
print("[APP] NANA V2 starting up with new Procfile (-w 1)...", file=sys.stdout, flush=True)

store = LoadsStore(data_dir() / "nana.db")
telegram = Telegram()
app = create_app(store, telegram, BrokerLookup())

# Бот (приём команд /load) и приём звонков от Zoom работают в одном сервисе
if env("START_BOT", "1") == "1":
    print("[APP] Starting bot polling thread...", file=sys.stdout, flush=True)
    start_polling_thread(telegram, BotHandler(store))


if __name__ == "__main__":
    import os

    app.run(host="0.0.0.0", port=int(os.environ.get("PORT", 8080)))
