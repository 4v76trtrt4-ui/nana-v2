import hmac
import re
import sys
import threading

from flask import Flask, jsonify, request

from bot import format_route
from carrier_archive import archive as carrier_archive
from dotlookup_lookup import dotlookup as dotlookup_client
from settings import env

# Обработка звонка не должна держать Anveo дольше этого срока. Если первая попытка
# не закончилась, звонок отправляется повторно без поиска контактов.
FIRST_ATTEMPT_SECONDS = 12
FALLBACK_SECONDS = 10


def clean_digits(value):
    return re.sub(r"\D", "", str(value or ""))


def build_message(load_number, mc_number, caller, route, broker, unregistered,
                  archive_info=None, external_info=None):
    lines = ["📞 Incoming call", f"Load #: {load_number or 'not provided'}"]

    if route:
        lines.append(f"Route: {route}")

    lines.append(f"MC #: {mc_number or 'not provided'}")

    if caller:
        lines.append(f"Caller: {caller}")

    if unregistered and load_number:
        lines += ["", f"⚠️ Load #{load_number} is not registered in any group."]
    elif unregistered:
        lines += ["", "⚠️ Load # was not provided in the call."]

    lines.append("")

    if not mc_number:
        lines.append("ℹ️ MC не указан, контакты не искались.")
        return "\n".join(lines)

    if broker is None:
        lines.append("ℹ️ Broker lookup is not configured.")
    elif "error" in broker:
        lines.append(f"⚠️ Broker lookup failed: {broker['error']}")
    else:
        lines.append(f"🏢 {broker.get('name') or 'Company name not found'}")

        emails = broker.get("emails", [])[:10]
        phones = broker.get("phones", [])[:10]

        lines.append("✉️ " + (", ".join(emails) if emails else "no emails found"))
        lines.append("☎️ " + (", ".join(phones) if phones else "no phones found"))

    if archive_info:
        lines += ["", "🗂 Из архива (не проверено):"]
        if archive_info.get("name"):
            lines.append(f"🏢 {archive_info['name']}")
        emails = archive_info.get("emails", [])[:10]
        phones = archive_info.get("phones", [])[:10]
        if emails:
            lines.append("✉️ " + ", ".join(emails))
        if phones:
            lines.append("☎️ " + ", ".join(phones))

    if external_info is not None:
        lines += ["", "🌐 DotLookup (внешний источник, не проверено):"]
        if "error" in external_info:
            lines.append(f"⚠️ DotLookup недоступен: {external_info['error']}")
        elif external_info.get("found") is False:
            lines.append("нет данных по этому MC")
        else:
            if external_info.get("name"):
                lines.append(f"🏢 {external_info['name']}")
            emails = external_info.get("emails", [])[:10]
            phones = external_info.get("phones", [])[:10]
            lines.append("✉️ " + (", ".join(emails) if emails else "no emails found"))
            lines.append("☎️ " + (", ".join(phones) if phones else "no phones found"))

    return "\n".join(lines)


def run_with_deadline(function, seconds):
    """Запускает функцию в потоке. Возвращает (результат, None), ("timeout", None) или (None, ошибка)."""
    outcome = {}

    def worker():
        try:
            outcome["result"] = function()
        except Exception as error:
            outcome["error"] = error

    thread = threading.Thread(target=worker, daemon=True)
    thread.start()
    thread.join(seconds)
    if thread.is_alive():
        return None, "timeout"
    if "error" in outcome:
        return None, f"error: {outcome['error']}"
    return outcome["result"], None


def process_call(store, telegram, broker, load_number, mc_number, caller, lookups=True):
    """Ищет группы по load, контакты по MC и отправляет в Telegram.
    lookups=False: без поиска контактов (повторная отправка).
    Возвращает (сколько групп получили сообщение, текст ошибки или None)."""
    print(f"[CALL] start load={load_number} mc={mc_number} lookups={lookups}", flush=True)
    groups = store.groups_for_load(load_number) if load_number else []
    print(f"[CALL] groups={len(groups)}", flush=True)

    broker_result = None
    archive_result = None
    external_result = None
    if lookups:
        broker_result = broker.lookup(mc_number) if mc_number else None
        print("[CALL] broker done", flush=True)
        try:
            archive_result = carrier_archive.lookup(mc_number)
        except Exception as error:  # архив не должен ломать звонок
            print(f"[ARCHIVE] lookup failed: {error}", flush=True)
        print("[CALL] archive done", flush=True)
        try:
            external_result = dotlookup_client.lookup(mc_number)  # всегда, даже если в архиве есть
        except Exception as error:  # внешний источник не должен ломать звонок
            print(f"[DOTLOOKUP] lookup crashed: {error}", flush=True)
            external_result = {"error": "внутренняя ошибка"}
        print("[CALL] dotlookup done", flush=True)

    if groups:
        targets = [(group["chat_id"], format_route(group)) for group in groups]
    else:
        default_chat = env("TELEGRAM_CHAT_ID")
        targets = [(default_chat, "")] if default_chat else []

    if not targets:
        store.log_call(load_number, mc_number, caller, 0)
        return 0, "load not registered and no default chat set"

    sent = 0
    for chat_id, route in targets:
        text = build_message(
            load_number, mc_number, caller, route, broker_result, unregistered=not groups,
            archive_info=archive_result, external_info=external_result,
        )
        if not lookups:
            text = "⚠️ Повторная отправка: контакты не искались\n\n" + text
        print(f"[CALL] sending to chat={chat_id}", flush=True)
        if telegram.send_message(chat_id, text):
            sent += 1
        print(f"[CALL] send returned, sent={sent}", flush=True)

    store.log_call(load_number, mc_number, caller, sent)

    if sent == 0:
        return 0, "telegram failed"

    return sent, None


def _start_background(func, *args):
    threading.Thread(target=func, args=args, daemon=True).start()


def create_app(store, telegram, broker, run_async=None):
    app = Flask(__name__)
    start_background = run_async or _start_background

    def handle_call(load_number, mc_number, caller):
        return process_call(store, telegram, broker, load_number, mc_number, caller)

    from twilio_ivr import register_twilio

    register_twilio(app, handle_call, run_async)

    from vonage_ivr import register_vonage

    register_vonage(app, handle_call, run_async)

    def authorized():
        secret = env("WEBHOOK_SECRET")
        given = request.headers.get("X-Webhook-Secret") or request.args.get("key", "")
        return bool(secret) and hmac.compare_digest(given, secret)

    @app.get("/health")
    def health():
        return jsonify(status="ok")

    def handle_call_with_fallback(load_number, mc_number, caller):
        """Работает в фоне: поиск контактов и отправка с дедлайном и повтором без поиска."""
        import sys
        result, problem = run_with_deadline(
            lambda: handle_call(load_number, mc_number, caller), FIRST_ATTEMPT_SECONDS)
        if problem == "timeout":
            print(f"[ANVEO] FIRST ATTEMPT TIMEOUT after {FIRST_ATTEMPT_SECONDS}s, "
                  f"resending without lookups", file=sys.stdout, flush=True)
            result, problem = run_with_deadline(
                lambda: process_call(store, telegram, broker, load_number, mc_number,
                                     caller, lookups=False),
                FALLBACK_SECONDS)
            if problem:
                print(f"[ANVEO] FALLBACK FAILED: {problem}", file=sys.stdout, flush=True)
                return
        elif problem:
            print(f"[ANVEO] FAILED: {problem}", file=sys.stdout, flush=True)
            return

        sent, error = result
        print(f"[ANVEO] Result: sent={sent}, error={error}", file=sys.stdout, flush=True)
        if error:
            print(f"[ANVEO] FAILED: {error}", file=sys.stdout, flush=True)
            return
        print(f"[ANVEO] SUCCESS: Sent to {sent} groups", file=sys.stdout, flush=True)

    @app.route("/zoom/call", methods=["GET", "POST"])
    @app.route("/anveo/call", methods=["GET", "POST"])
    def zoom_call():
        import sys
        print(f"[ANVEO] Request received: method={request.method}, args={dict(request.args)}",
              file=sys.stdout, flush=True)

        if not authorized():
            print(f"[ANVEO] REJECTED: Authorization failed", file=sys.stdout, flush=True)
            return jsonify(error="unauthorized"), 401

        data = (
            request.get_json(silent=True)
            or request.form.to_dict()
            or {k: v for k, v in request.args.items() if k != "key"}
        )

        load_number = clean_digits(data.get("load_number"))
        mc_raw = data.get("mc_number", "")

        # Anveo может отправить 4-8 цифр. Убираем нули спереди, но проверяем что не пусто.
        if mc_raw and "$[" not in str(mc_raw):  # Игнорируем буквальные $[MC]$ переменные
            mc_number = clean_digits(mc_raw).lstrip("0")  # пусто = MC не указан (UNDEFINED, 0000)
        else:
            mc_number = ""

        caller = str(data.get("caller_number", "")).strip()[:40]

        # Логируем все звонки явно в stdout для Render логов
        print(f"[ANVEO] CALL: load={load_number} mc={mc_number} caller={caller} raw_mc={mc_raw}",
              file=sys.stdout, flush=True)

        # Ни load, ни MC не обязательны: любой звонок уходит в группу (если load
        # зарегистрирован) или в личку через бота. Без MC контакты не ищутся.
        if not mc_number:
            print(f"[ANVEO] NO MC: load={load_number} caller={caller}",
                  file=sys.stdout, flush=True)

        print(f"[ANVEO] Processing: load={load_number}, mc={mc_number}, caller={caller}",
              file=sys.stdout, flush=True)

        # Ответ Anveo отдаём сразу: звонок не должен ждать Telegram или DotLookup.
        start_background(handle_call_with_fallback, load_number, mc_number, caller)
        return jsonify(status="accepted")

    return app
