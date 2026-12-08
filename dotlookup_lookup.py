"""Внешний источник контактов: DotLookup (публичный поиск по MC, без ключа).

Используется рядом с нашей базой (broker_lookup и архив), но результат выводится отдельно
и помечается как внешний, не проверенный источник.

Настройка (необязательно):
  DOTLOOKUP_ENABLED   по умолчанию включено; 0 / false / no / off отключает
  DOTLOOKUP_API_URL   по умолчанию https://api.dotlookup.dev/v1

Ответы:
  None                       источник отключён или MC пустой
  {"found": False}           по MC ничего не найдено
  {"error": "..."}           сеть/HTTP/разбор ответа не удались
  {"name", "emails", "phones", "dot_number"}  найденная компания
"""

import json
import re
import shutil
import subprocess
import sys
import threading
import time
from urllib.parse import urlencode

import requests

from settings import env

# В работающем процессе приложения HTTP-запросы из фоновых потоков не отвечали
# (то же было с Telegram). Поэтому запрос идёт через curl в отдельном процессе.
# Если curl нет, используется requests.
USE_CURL = shutil.which("curl") is not None


def _curl_get_json(url, params, timeout):
    full_url = url + ("?" + urlencode(params) if params else "")
    result = subprocess.run(
        ["curl", "-4", "-sS", "--max-time", str(max(1, int(timeout))),
         "-H", "Accept: application/json", "-w", "\n%{http_code}", full_url],
        capture_output=True,
        timeout=timeout + 5,
    )
    if result.returncode != 0:
        raise RuntimeError(f"curl exit {result.returncode}")
    body, _, status = result.stdout.decode("utf-8", errors="replace").rpartition("\n")
    status_code = int(status.strip() or 0)
    if not 200 <= status_code < 300:
        raise RuntimeError(f"HTTP {status_code}")
    return json.loads(body)

DEFAULT_API_URL = "https://api.dotlookup.dev/v1"
TIMEOUT_SECONDS = 6
# Жёсткий дедлайн на весь поиск: requests-таймаут не ограничивает DNS-поиск,
# из-за которого звонки раньше зависали до отправки в Telegram.
DEADLINE_SECONDS = 5
CACHE_TTL_SECONDS = 3600
EMAIL_RE = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")


def _digits(value):
    return re.sub(r"\D", "", str(value or ""))


def normalize_mc(value):
    return _digits(value).lstrip("0")


def _format_phone(value):
    digits = _digits(value)
    if len(digits) == 10:
        return "+1" + digits
    if len(digits) == 11 and digits.startswith("1"):
        return "+" + digits
    return str(value).strip()


def _unique(items):
    seen, result = set(), []
    for item in items:
        key = item.strip().lower()
        if key and key not in seen:
            seen.add(key)
            result.append(item.strip())
    return result


class DotLookup:
    def __init__(self, base_url=None, timeout=TIMEOUT_SECONDS, deadline=DEADLINE_SECONDS):
        self._base_url = base_url
        self._timeout = timeout
        self._deadline = deadline
        self._cache = {}

    def configured(self):
        return env("DOTLOOKUP_ENABLED", "1").lower() not in ("0", "false", "no", "off")

    def _api(self):
        return (self._base_url or env("DOTLOOKUP_API_URL") or DEFAULT_API_URL).rstrip("/")

    def _get_json(self, url, params=None):
        if USE_CURL:
            return _curl_get_json(url, params, self._timeout)
        response = requests.get(url, params=params, timeout=self._timeout,
                                headers={"Accept": "application/json"})
        if not response.ok:
            raise RuntimeError(f"HTTP {response.status_code}")
        return response.json()

    def _find_row(self, mc):
        data = self._get_json(
            f"{self._api()}/carriers/search",
            params={"mc_number": mc, "status": "ALL", "page": "1", "per_page": "100"},
        )
        if isinstance(data, dict):
            rows = data.get("data") or []
        else:
            rows = data if isinstance(data, list) else []
        for row in rows:
            if normalize_mc(row.get("mc_number")) == mc:
                return row
        return None

    def _fetch(self, mc):
        row = self._find_row(mc)
        if row is None:
            return {"found": False}

        dot = _digits(row.get("dot_number"))
        profile = self._get_json(f"{self._api()}/carriers/{dot}") if dot else {}
        if isinstance(profile, dict) and profile.get("data") and not profile.get("dot_number"):
            profile = profile["data"]
        profile = profile if isinstance(profile, dict) else {}

        contact = profile.get("contact") or {}
        emails = [contact.get("email"), profile.get("email")]
        phones = [contact.get("phone"), contact.get("cell"), profile.get("phone")]
        emails = _unique(e for e in emails if e and EMAIL_RE.fullmatch(str(e).strip()))
        phones = _unique(_format_phone(p) for p in phones if p and _digits(p))
        name = profile.get("legal_name") or row.get("legal_name")
        dba = profile.get("dba_name")
        if dba and dba != name:
            name = f"{name} (DBA: {dba})" if name else dba

        return {
            "name": name or None,
            "emails": emails,
            "phones": phones,
            "dot_number": dot or None,
        }

    def lookup(self, mc_number):
        if not self.configured():
            return None
        mc = normalize_mc(mc_number)
        if not mc:
            return None

        cached = self._cache.get(mc)
        if cached and time.time() - cached[0] < CACHE_TTL_SECONDS:
            return dict(cached[1])

        outcome = {}

        def worker():
            try:
                outcome["result"] = self._fetch(mc)
            except Exception as error:  # любая ошибка -> отчёт, а не падение звонка
                outcome["error"] = error

        # Поток daemon: если DNS или сокет зависли, звонок не ждёт их дольше дедлайна.
        thread = threading.Thread(target=worker, daemon=True)
        thread.start()
        thread.join(self._deadline)

        if thread.is_alive():
            print(f"[DOTLOOKUP] no answer within {self._deadline}s for mc={mc}",
                  file=sys.stderr, flush=True)
            return {"error": f"нет ответа за {self._deadline} с"}

        if "error" in outcome:
            error = outcome["error"]
            print(f"[DOTLOOKUP] lookup failed for mc={mc}: {error}", file=sys.stderr, flush=True)
            return {"error": str(error)[:200]}

        result = outcome["result"]
        self._cache[mc] = (time.time(), result)
        return dict(result)


dotlookup = DotLookup()
