import json
import shutil
import subprocess
import threading
import time
from collections import namedtuple

import requests

from settings import data_dir, env

# Отправка в Telegram не должна зависать: весь запрос идёт в потоке с жёстким дедлайном.
SEND_DEADLINE_SECONDS = 20
SEND_ATTEMPTS = 3

Reply = namedtuple("Reply", "ok status_code text")


def _post_with_curl(url, payload):
    """POST JSON через curl. Таймаут и сеть ограничены самим curl, IPv4 принудительно.
    Тело читаем из stdin, чтобы не светить текст сообщения в списке процессов."""
    result = subprocess.run(
        ["curl", "-4", "-sS", "--max-time", "15",
         "-H", "Content-Type: application/json",
         "--data-binary", "@-", "-w", "\n%{http_code}", url],
        input=payload.encode("utf-8"),
        capture_output=True,
        timeout=20,
    )
    if result.returncode != 0:
        raise OSError(f"curl exit {result.returncode}: {result.stderr.decode(errors='replace')[:200]}")
    body, _, status = result.stdout.decode("utf-8", errors="replace").rpartition("\n")
    status_code = int(status.strip() or 0)
    return Reply(200 <= status_code < 300, status_code, body)


class Telegram:
    def __init__(self, token=None):
        self.token = token or env("TELEGRAM_BOT_TOKEN")
        self.offset_path = data_dir() / "telegram_offset.txt"

    def _url(self, method):
        return f"https://api.telegram.org/bot{self.token}/{method}"

    def _post_once(self, chat_id, text):
        """Один запрос к Telegram. Возвращает Reply(ok, status_code, text).
        Основной путь: curl в отдельном процессе. В работающем процессе приложения
        HTTP-запросы из фоновых потоков зависали без ответа, а curl этого не имеет.
        Если curl нет, используется requests."""
        payload = json.dumps({"chat_id": chat_id, "text": text[:4000]})
        if shutil.which("curl"):
            return _post_with_curl(self._url("sendMessage"), payload)
        response = requests.post(
            self._url("sendMessage"),
            data=payload.encode("utf-8"),
            headers={"Content-Type": "application/json"},
            timeout=15,
        )
        return Reply(response.ok, response.status_code, response.text)

    def send_message(self, chat_id, text):
        """Возвращает True, если Telegram принял сообщение. Не зависает дольше
        SEND_DEADLINE_SECONDS на попытку и делает до SEND_ATTEMPTS попыток при
        таймауте или сетевой ошибке. Ответ HTTP с ошибкой (например, чат не найден)
        повторно не отправляется."""
        if not self.token or not chat_id:
            print("Telegram: no token or chat_id.", flush=True)
            return False

        for attempt in range(1, SEND_ATTEMPTS + 1):
            started = time.monotonic()
            outcome = {}

            def worker():
                try:
                    outcome["response"] = self._post_once(chat_id, text)
                except Exception as error:  # сеть, DNS, таймаут requests
                    outcome["error"] = error

            thread = threading.Thread(target=worker, daemon=True)
            thread.start()
            thread.join(SEND_DEADLINE_SECONDS)
            elapsed = time.monotonic() - started

            if thread.is_alive():
                print(f"[TG] attempt {attempt}/{SEND_ATTEMPTS} chat={chat_id}: "
                      f"no answer after {elapsed:.1f}s", flush=True)
                continue

            if "error" in outcome:
                error = outcome["error"]
                print(f"[TG] attempt {attempt}/{SEND_ATTEMPTS} chat={chat_id}: "
                      f"{type(error).__name__} after {elapsed:.1f}s: {error}", flush=True)
                continue

            response = outcome["response"]
            if response.ok:
                print(f"[TG] attempt {attempt}/{SEND_ATTEMPTS} chat={chat_id}: "
                      f"sent, status={response.status_code} after {elapsed:.2f}s", flush=True)
                return True

            print(f"[TG] chat={chat_id}: rejected, status={response.status_code} "
                  f"after {elapsed:.2f}s: {response.text[:300]}", flush=True)
            return False

        print(f"[TG] chat={chat_id}: NOT SENT after {SEND_ATTEMPTS} attempts", flush=True)
        return False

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
