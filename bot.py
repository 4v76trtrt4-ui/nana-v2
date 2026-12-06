import re
import threading
import time

from route_parser import SimpleParser

LOAD_RE = re.compile(r"^/load(?:@\w+)?\s+#?(\d+)(.*)$", re.IGNORECASE | re.DOTALL)
UNLOAD_RE = re.compile(r"^/unload(?:@\w+)?\s+#?(\d+)\s*$", re.IGNORECASE)

LOAD_USAGE = (
    "Use: /load 12345 Destin FL Paris VA\n"
    "or reply to a post with: /load 12345"
)


def format_route(row):
    if row.get("pickup_city") and row.get("delivery_city"):
        return (
            f"{row['pickup_city'].title()}, {row['pickup_state']} → "
            f"{row['delivery_city'].title()}, {row['delivery_state']}"
        )
    return ""


class BotHandler:
    """Команды /load, /unload, /loads для привязки load number к группе."""

    def __init__(self, store):
        self.store = store
        self.parser = SimpleParser()

    def handle_update(self, telegram, update):
        import sys
        message = update.get("message")
        if not message:
            return

        text = (message.get("text") or "").strip()
        chat = message.get("chat", {})
        chat_id = chat.get("id")

        if not text or chat_id is None:
            return

        group_name = chat.get("title") or chat.get("first_name") or "Unknown"
        command = text.split()[0].split("@")[0].lower()

        print(f"[BOT] Update received: chat_id={chat_id}, group={group_name}, command={command}, text={text[:50]}",
              file=sys.stdout, flush=True)

        if command == "/load":
            print(f"[BOT] Processing /load command in group {group_name}", file=sys.stdout, flush=True)
            self._handle_load(telegram, chat_id, group_name, text, message.get("reply_to_message"))
        elif command == "/unload":
            print(f"[BOT] Processing /unload command", file=sys.stdout, flush=True)
            self._handle_unload(telegram, chat_id, text)
        elif command == "/loads":
            print(f"[BOT] Processing /loads command", file=sys.stdout, flush=True)
            self._handle_loads(telegram, chat_id)

    def _handle_load(self, telegram, chat_id, group_name, text, reply):
        match = LOAD_RE.match(text)

        if not match:
            telegram.send_message(chat_id, LOAD_USAGE)
            return

        load_number = match.group(1)
        rest = match.group(2).strip()

        route = None
        route_failed = False

        if rest:
            route = self.parser.parse_route_text("/route " + rest)
            route_failed = route is None

        if route is None and reply:
            source_text = reply.get("text") or reply.get("caption") or ""
            route = self.parser.parse_route_text(source_text)

        result = self.store.register(load_number, chat_id, group_name, route)

        verb = "updated" if result == "updated" else "registered"
        line = f"✅ Load #{load_number} {verb} for this group"

        if route:
            line += f": {route['pickup_city'].title()}, {route['pickup_state']} → " \
                    f"{route['delivery_city'].title()}, {route['delivery_state']}"

        if route_failed and not route:
            line += "\n⚠️ Could not read the route, saved the load number only."

        telegram.send_message(chat_id, line)

    def _handle_unload(self, telegram, chat_id, text):
        match = UNLOAD_RE.match(text)

        if not match:
            telegram.send_message(chat_id, "Use: /unload 12345")
            return

        load_number = match.group(1)

        if self.store.unregister(load_number, chat_id):
            telegram.send_message(chat_id, f"🗑 Load #{load_number} removed.")
        else:
            telegram.send_message(chat_id, f"No active load #{load_number} in this group.")

    def _handle_loads(self, telegram, chat_id):
        rows = self.store.list_for_chat(chat_id)

        if not rows:
            telegram.send_message(chat_id, "No active loads in this group.")
            return

        lines = ["📦 Active loads:", ""]

        for row in rows:
            route = format_route(row)
            lines.append(f"#{row['load_number']}" + (f"  {route}" if route else ""))

        telegram.send_message(chat_id, "\n".join(lines))


def run_polling(telegram, handler):
    print("NANA V2 bot polling started...")

    while True:
        try:
            for update in telegram.get_updates():
                try:
                    handler.handle_update(telegram, update)
                except Exception as error:
                    print("Update handling error:", error)
        except Exception as error:
            print("Polling error:", error)
            time.sleep(5)


def start_polling_thread(telegram, handler):
    thread = threading.Thread(target=run_polling, args=(telegram, handler), daemon=True)
    thread.start()
    return thread
