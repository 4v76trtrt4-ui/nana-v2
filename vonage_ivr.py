"""Автоответчик Vonage: клиент набирает load number (3 цифры) и MC number (4-8 цифр + #)."""

import hmac
import re
import threading
from urllib.parse import urlencode

from flask import jsonify, request

from settings import env

MAX_TRIES = 3
VOICE_STYLE = 0  # стандартный голос en-US

PROMPT_LOAD = "Thank you for calling. Please enter the 3 digit load number from the posting."
PROMPT_MC = "Now please enter your M C number, then press the pound key."
PROMPT_RETRY = "Sorry, we did not get that."
PROMPT_THANKS = "Thank you. We have received your information and will contact you shortly. Goodbye."
PROMPT_GIVE_UP = "We did not receive your entry. Please call again. Goodbye."


def _digits(value):
    return re.sub(r"\D", "", str(value or ""))[:20]


def _authorized():
    secret = env("WEBHOOK_SECRET")
    given = request.args.get("key", "")
    return bool(secret) and hmac.compare_digest(given, secret)


def _base_url():
    base = env("PUBLIC_BASE_URL").rstrip("/")
    if base:
        return base
    proto = request.headers.get("X-Forwarded-Proto", request.scheme)
    host = request.headers.get("X-Forwarded-Host", request.host)
    return f"{proto}://{host}"


def _event_url(path, **params):
    params["key"] = env("WEBHOOK_SECRET")
    return f"{_base_url()}{path}?{urlencode(params)}"


def _talk(text):
    return {"action": "talk", "text": text, "language": "en-US", "style": VOICE_STYLE, "bargeIn": True}


def _input(event_url, max_digits, submit_on_hash):
    return {
        "action": "input",
        "type": ["dtmf"],
        "eventUrl": [event_url],
        "eventMethod": "POST",
        "dtmf": {"maxDigits": max_digits, "submitOnHash": submit_on_hash, "timeOut": 10},
    }


def _data():
    return request.get_json(silent=True) or request.form.to_dict() or request.args.to_dict()


def _entered_digits(data):
    dtmf = data.get("dtmf") or {}
    if isinstance(dtmf, dict):
        return _digits(dtmf.get("digits"))
    return _digits(data.get("dtmf"))


def _tries():
    try:
        return max(1, int(request.args.get("try", "1")))
    except ValueError:
        return 1


def _start_thread(func, *args):
    threading.Thread(target=func, args=args, daemon=True).start()


def register_vonage(app, handle_call, run_async=None):
    run_async = run_async or _start_thread

    def unauthorized():
        return jsonify(error="unauthorized"), 401

    def ask_load(tries, caller):
        ncco = [_talk(PROMPT_RETRY)] if tries > 1 else []
        ncco += [
            _talk(PROMPT_LOAD),
            _input(_event_url("/vonage/load", **{"try": tries, "from": caller}), 3, False),
        ]
        return jsonify(ncco)

    def ask_mc(load_number, tries, caller):
        ncco = [_talk(PROMPT_RETRY)] if tries > 1 else []
        ncco += [
            _talk(PROMPT_MC),
            _input(
                _event_url("/vonage/mc", load=load_number, **{"try": tries, "from": caller}), 8, True
            ),
        ]
        return jsonify(ncco)

    def give_up():
        return jsonify([_talk(PROMPT_GIVE_UP)])

    @app.route("/vonage/answer", methods=["GET", "POST"])
    def vonage_answer():
        if not _authorized():
            return unauthorized()
        caller = str(_data().get("from", "")).strip()[:40]
        return ask_load(1, caller)

    @app.route("/vonage/event", methods=["GET", "POST"])
    def vonage_event():
        # Статусы звонка (ringing, answered, completed) — просто подтверждаем получение
        return ("", 204)

    @app.post("/vonage/load")
    def vonage_load():
        if not _authorized():
            return unauthorized()

        caller = request.args.get("from", "")[:40]
        load_number = _entered_digits(_data())

        if len(load_number) != 3:
            tries = _tries() + 1
            return give_up() if tries > MAX_TRIES else ask_load(tries, caller)

        return ask_mc(load_number, 1, caller)

    @app.post("/vonage/mc")
    def vonage_mc():
        if not _authorized():
            return unauthorized()

        caller = request.args.get("from", "")[:40]
        load_number = _digits(request.args.get("load"))
        mc_number = _entered_digits(_data()).lstrip("0")

        if not load_number:
            return ask_load(1, caller)

        if not 4 <= len(mc_number) <= 8:
            tries = _tries() + 1
            return give_up() if tries > MAX_TRIES else ask_mc(load_number, tries, caller)

        # Клиенту отвечаем сразу, поиск контактов и Telegram — в фоне
        run_async(handle_call, load_number, mc_number, caller)

        return jsonify([_talk(PROMPT_THANKS)])
