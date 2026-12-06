import re

import requests

from settings import env

EMAIL_RE = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")
PHONE_RE = re.compile(r"(?:\+?1[\s.-]?)?\(?\d{3}\)?[\s.-]?\d{3}[\s.-]?\d{4}")

NAME_KEYS = ("legal_name", "legalname", "company_name", "companyname", "dba_name", "dba", "name")
PHONE_KEY_PARTS = ("phone", "tel", "mobile", "cell", "fax")


def _unique(items):
    seen = set()
    result = []
    for item in items:
        key = item.strip().lower()
        if key and key not in seen:
            seen.add(key)
            result.append(item.strip())
    return result


def _walk(obj, emails, phones, names):
    if isinstance(obj, dict):
        for key, value in obj.items():
            key_l = str(key).lower()

            if isinstance(value, str):
                if "email" in key_l:
                    emails.extend(EMAIL_RE.findall(value))
                elif any(part in key_l for part in PHONE_KEY_PARTS):
                    found = PHONE_RE.findall(value)
                    if found:
                        phones.extend(found)
                    elif len(re.sub(r"\D", "", value)) >= 7:
                        phones.append(value)
                elif key_l in NAME_KEYS and value.strip():
                    names.append((NAME_KEYS.index(key_l), value.strip()))
            else:
                _walk(value, emails, phones, names)

    elif isinstance(obj, list):
        for item in obj:
            _walk(item, emails, phones, names)


def extract_contacts(data, raw_text=""):
    """Достаёт название, email-ы и телефоны из ответа сервиса (JSON или текст)."""
    emails, phones, names = [], [], []

    if data is not None:
        _walk(data, emails, phones, names)

    if not emails and not phones:
        emails = EMAIL_RE.findall(raw_text)
        phones = PHONE_RE.findall(raw_text)

    name = min(names)[1] if names else None

    return {
        "name": name,
        "emails": _unique(emails),
        "phones": _unique(phones),
    }


class BrokerLookup:
    """Ищет контакты компании по MC number.

    Адрес сервиса задаётся переменной BROKER_API_URL, где {mc} заменяется на номер,
    например: https://example.com/api/brokers?mc={mc}
    Ключ (если нужен): BROKER_API_KEY, имя заголовка: BROKER_API_KEY_HEADER.
    """

    def configured(self):
        return bool(env("BROKER_API_URL"))

    def lookup(self, mc_number):
        if not self.configured():
            return None

        mc = re.sub(r"\D", "", str(mc_number))
        url = env("BROKER_API_URL").replace("{mc}", mc)

        headers = {}
        api_key = env("BROKER_API_KEY")
        if api_key:
            headers[env("BROKER_API_KEY_HEADER", "X-API-Key")] = api_key

        try:
            response = requests.get(url, headers=headers, timeout=15)
        except requests.RequestException as error:
            return {"error": str(error)[:200]}

        if not response.ok:
            return {"error": f"HTTP {response.status_code}"}

        try:
            data = response.json()
        except ValueError:
            data = None

        return extract_contacts(data, response.text)
