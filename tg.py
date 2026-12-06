import requests

from settings import data_dir, env


class Telegram:
    def __init__(self, token=None):
        self.token = token or env("TELEGRAM_BOT_TOKEN")
        self.offset_path = data_dir() / "telegram_offset.txt"

    def _url(self, method):
        return f"https://api.telegram.org/bot{self.token}/{method}"

    def send_message(self, chat_id, text):
        if not self.token or not chat_id:
            print("Telegram: no token or chat_id.")
            return False

        try:
            response = requests.post(
                self._url("sendMessage"),
                json={"chat_id": chat_id, "text": text[:4000]},
                timeout=15,
            )
        except requests.RequestException as error:
            print("Telegram send error:", error)
            return False

        if not response.ok:
            print("Telegram send error:", response.text)
            return False

        return True

    def get_updates(self):
        params = {"timeout": 25}

        if self.offset_path.exists():
            offset = self.offset_path.read_text().strip()
            if offset:
                params["offset"] = int(offset)

        response = requests.get(self._url("getUpdates"), params=params, timeout=40)

        if not response.ok:
            print("Telegram getUpdates error:", response.text)
            return []

        updates = response.json().get("result", [])

        if updates:
            last_update_id = updates[-1]["update_id"]
            self.offset_path.write_text(str(last_update_id + 1), encoding="utf-8")

        return updates
