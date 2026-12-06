"""Автоответчик Twilio: клиент набирает load number и MC number на клавиатуре телефона."""

import base64
import hashlib
import hmac
import re
import threading
from urllib.parse import urlencode
from xml.sax.saxutils import escape, quoteattr

from flask import Response, request

from settings import env

MAX_TRIES = 3

VOICE = "Polly.Joanna"
LANG = "en-US"

PROMPT_LOAD = "Thank you for calling. Please enter the load number from the posting, then press the pound key."
PROMPT_MC = "Now please enter your M C number, then press the pound key."
PROMPT_RETRY = "Sorry, we did not get that."
PROMPT_THANKS = "Thank you. We have received your information and will contact you shortly. Goodbye."
PROMPT_GIVE_UP = "We did not receive your entry. Please call again. Goodbye."


def twilio_signature(auth_token, url, params):
    """Подпись Twilio: HMAC-SHA1 от URL + отсортированных POST-параметров, в base64."""
    data = url + "".join(f"{key}{params[key]}" for key in sorted(params))
    digest = hmac.new(auth_token.encode(), data.encode(), hashlib.sha1).digest()
    return base64.b64encode(digest).decode()


def _public_url():
    """Точный адрес, по которому Twilio вызвал программу (с учётом прокси Render)."""
    base = env("PUBLIC_BASE_URL").rstrip("/")
    path = request.full_path.rstrip("?")

    if base:
        return base + path

    proto = request.headers.get("X-Forwarded-Proto", request.scheme)
    host = request.headers.get("X-Forwarded-Host", request.host)
    return f"{proto}://{host}{path}"


def _valid_request():
    token = env("TWILIO_AUTH_TOKEN")
    given = request.headers.get("X-Twilio-Signature", "")

    if not token or not given:
        return False

    expected = twilio_signature(token, _public_url(), request.form.to_dict())
    return hmac.compare_digest(expected, given)


def _say(text):
    return f'<Say voice="{VOICE}" language="{LANG}">{escape(text)}</Say>'


def _gather(action, prompt, before=""):
    return (
        f'<Gather input="dtmf" finishOnKey="#" timeout="8" '
        f'actionOnEmptyResult="true" method="POST" action={quoteattr(action)}>'
        f"{before}{_say(prompt)}</Gather>"
    )


def _twiml(body):
    xml = f'<?xml version="1.0" encoding="UTF-8"?><Response>{body}</Response>'
    return Response(xml, mimetype="text/xml")


def _url(path, **params):
    params = {key: value for key, value in params.items() if value not in (None, "")}
    return path + ("?" + urlencode(params) if params else "")


def _tries():
    try:
        return max(1, int(request.args.get("try", "1")))
    except ValueError:
        return 1


def _digits(value):
    return re.sub(r"\D", "", str(value or ""))[:20]


def _start_thread(func, *args):
    threading.Thread(target=func, args=args, daemon=True).start()


def register_twilio(app, handle_call, run_async=None):
    run_async = run_async or _start_thread

    def forbidden():
        return Response("forbidden", status=403)

    def ask_load(tries):
        before = _say(PROMPT_RETRY) if tries > 1 else ""
        return _twiml(_gather(_url("/twilio/load", **{"try": tries}), PROMPT_LOAD, before))

    def ask_mc(load_number, tries):
        before = _say(PROMPT_RETRY) if tries > 1 else ""
        action = _url("/twilio/mc", load=load_number, **{"try": tries})
        return _twiml(_gather(action, PROMPT_MC, before))

    def give_up():
        return _twiml(_say(PROMPT_GIVE_UP) + "<Hangup/>")

    @app.post("/twilio/voice")
    def twilio_voice():
        if not _valid_request():
            return forbidden()
        return ask_load(1)

    @app.post("/twilio/load")
    def twilio_load():
        if not _valid_request():
            return forbidden()

        load_number = _digits(request.form.get("Digits"))

        if not load_number:
            tries = _tries() + 1
            return give_up() if tries > MAX_TRIES else ask_load(tries)

        return ask_mc(load_number, 1)

    @app.post("/twilio/mc")
    def twilio_mc():
        if not _valid_request():
            return forbidden()

        load_number = _digits(request.args.get("load"))
        mc_number = _digits(request.form.get("Digits"))

        if not load_number:
            return ask_load(1)

        if not mc_number:
            tries = _tries() + 1
            return give_up() if tries > MAX_TRIES else ask_mc(load_number, tries)

        caller = str(request.form.get("From", "")).strip()[:40]

        # Поиск контактов может занять до 15 секунд, а Twilio ждёт ответа не дольше.
        # Поэтому клиенту сразу отвечаем, а отправку в Telegram делаем в фоне.
        run_async(handle_call, load_number, mc_number, caller)

        return _twiml(_say(PROMPT_THANKS) + "<Hangup/>")
