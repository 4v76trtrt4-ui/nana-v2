"""Поиск по личному архиву перевозчиков (CSV, только чтение).

Архив: data/carriers_archive.csv (или путь из CARRIER_ARCHIVE_PATH).
Колонки: тип, номер, название, email, телефоны. Учитываются только строки тип=MC.

Контакты из архива не проверены: их выводят в Telegram с пометкой.
Если файла нет или он не читается, lookup() возвращает None и звонок
обрабатывается как раньше.
"""

import csv
import os
import re
import sys
from pathlib import Path

DEFAULT_PATH = Path(__file__).resolve().parent / "data" / "carriers_archive.csv"


def _normalize_mc(value):
    return re.sub(r"\D", "", str(value or "")).lstrip("0")


class CarrierArchive:
    def __init__(self, path=None):
        env_path = os.environ.get("CARRIER_ARCHIVE_PATH", "").strip()
        self._path = Path(path or env_path or DEFAULT_PATH)
        self._mtime = None
        self._index = {}

    def _load(self):
        try:
            mtime = self._path.stat().st_mtime
        except OSError:
            self._index, self._mtime = {}, None
            return
        if mtime == self._mtime:
            return
        index = {}
        try:
            with self._path.open(newline="", encoding="utf-8-sig") as f:
                for row in csv.DictReader(f):
                    if (row.get("тип") or "").strip() != "MC":
                        continue
                    key = _normalize_mc(row.get("номер"))
                    if key:
                        index[key] = row
        except Exception as error:
            print(f"[ARCHIVE] load failed: {error}", file=sys.stderr, flush=True)
            index = {}
        self._index, self._mtime = index, mtime

    def lookup(self, mc_number):
        """Возвращает {name, emails, phones} по MC или None, если в архиве нет контактов."""
        key = _normalize_mc(mc_number)
        if not key:
            return None
        self._load()
        row = self._index.get(key)
        if not row:
            return None
        emails = [e.strip() for e in (row.get("email") or "").split(";") if e.strip()]
        phones = [p.strip() for p in (row.get("телефоны") or "").split(";") if p.strip()]
        if not emails and not phones:
            return None
        return {"name": (row.get("название") or "").strip(), "emails": emails, "phones": phones}


archive = CarrierArchive()
