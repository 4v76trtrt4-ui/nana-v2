import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

os.environ["WEBHOOK_SECRET"] = "s3cret"
os.environ["TELEGRAM_CHAT_ID"] = "999"
os.environ["DATA_DIR"] = tempfile.mkdtemp()
os.environ["DOTLOOKUP_ENABLED"] = "0"  # тестам не нужна сеть; см. tests/test_dotlookup.py

import broker_lookup  # noqa: E402
from bot import BotHandler  # noqa: E402
from loads_store import LoadsStore  # noqa: E402
from webhook_server import create_app  # noqa: E402


class FakeTelegram:
    def __init__(self):
        self.sent = []

    def send_message(self, chat_id, text):
        self.sent.append((chat_id, text))
        return True


class FakeBroker:
    def __init__(self, result):
        self.result = result

    def lookup(self, mc):
        return self.result


def update(text, chat_id=-100, reply_text=None):
    message = {"text": text, "chat": {"id": chat_id, "title": "Group A"}}
    if reply_text:
        message["reply_to_message"] = {"text": reply_text, "message_id": 5}
    return {"message": message}


class BotTests(unittest.TestCase):
    def setUp(self):
        self.store = LoadsStore(Path(tempfile.mkdtemp()) / "t.db")
        self.tg = FakeTelegram()
        self.bot = BotHandler(self.store)

    def test_load_with_route(self):
        self.bot.handle_update(self.tg, update("/load 12345 Destin FL Paris VA"))
        groups = self.store.groups_for_load("12345")
        self.assertEqual(len(groups), 1)
        self.assertEqual(groups[0]["pickup_state"], "FL")
        self.assertIn("registered", self.tg.sent[-1][1])
        self.assertIn("Destin, FL", self.tg.sent[-1][1])

    def test_load_by_reply(self):
        self.bot.handle_update(
            self.tg,
            update("/load 777", reply_text="Pickup today Destin, FL Delivery Paris, VA"),
        )
        group = self.store.groups_for_load("777")[0]
        self.assertEqual(group["delivery_city"], "paris")

    def test_load_without_route_still_saved(self):
        self.bot.handle_update(self.tg, update("/load 55"))
        self.assertEqual(len(self.store.groups_for_load("55")), 1)

    def test_bad_route_warns_but_saves(self):
        self.bot.handle_update(self.tg, update("/load 56 blah"))
        self.assertEqual(len(self.store.groups_for_load("56")), 1)
        self.assertIn("Could not read the route", self.tg.sent[-1][1])

    def test_usage_without_number(self):
        self.bot.handle_update(self.tg, update("/load"))
        self.assertIn("Use:", self.tg.sent[-1][1])

    def test_update_and_unload_and_list(self):
        self.bot.handle_update(self.tg, update("/load 1 A FL B VA"))
        self.bot.handle_update(self.tg, update("/load 1 C GA D TX"))
        self.assertIn("updated", self.tg.sent[-1][1])
        self.assertEqual(len(self.store.groups_for_load("1")), 1)
        self.bot.handle_update(self.tg, update("/loads"))
        self.assertIn("#1", self.tg.sent[-1][1])
        self.bot.handle_update(self.tg, update("/unload 1"))
        self.assertEqual(self.store.groups_for_load("1"), [])

    def test_same_load_in_two_groups(self):
        self.bot.handle_update(self.tg, update("/load 9 A FL B VA", chat_id=-1))
        self.bot.handle_update(self.tg, update("/load 9 A FL B VA", chat_id=-2))
        self.assertEqual(len(self.store.groups_for_load("9")), 2)

    def test_other_commands_ignored(self):
        self.bot.handle_update(self.tg, update("/route Destin FL Paris VA"))
        self.bot.handle_update(self.tg, update("hello"))
        self.assertEqual(self.tg.sent, [])


class WebhookTests(unittest.TestCase):
    def setUp(self):
        self.store = LoadsStore(Path(tempfile.mkdtemp()) / "t.db")
        self.tg = FakeTelegram()
        self.contacts = {
            "name": "ACME LOGISTICS",
            "emails": ["a@acme.com", "b@acme.com"],
            "phones": ["(555) 123-4567"],
        }
        self.app = create_app(self.store, self.tg, FakeBroker(self.contacts), run_async=lambda func, *args: func(*args))
        self.client = self.app.test_client()

    def call(self, body, key="s3cret"):
        return self.client.post(f"/zoom/call?key={key}", json=body)

    def test_unauthorized(self):
        self.assertEqual(self.call({"load_number": "1", "mc_number": "2"}, key="bad").status_code, 401)
        self.assertEqual(self.tg.sent, [])

    def test_missing_mc_still_sends_message(self):
        self.tg.sent.clear()
        self.assertEqual(self.call({"load_number": "1"}).status_code, 200)
        self.assertEqual(len(self.tg.sent), 1)
        self.assertIn("MC #: not provided", self.tg.sent[0][1])
        self.assertIn("MC не указан", self.tg.sent[0][1])

    def test_goes_to_registered_group_with_contacts(self):
        self.store.register("12345", -100, "Group A", {
            "pickup_city": "Destin", "pickup_state": "FL",
            "delivery_city": "Paris", "delivery_state": "VA",
        })
        response = self.call({"load_number": "12345#", "mc_number": "987654", "caller_number": "+15551234567"})
        self.assertEqual(response.status_code, 200)
        chat_id, text = self.tg.sent[0]
        self.assertEqual(chat_id, -100)
        for expected in ("Load #: 12345", "MC #: 987654", "Destin, FL → Paris, VA",
                         "ACME LOGISTICS", "a@acme.com", "(555) 123-4567"):
            self.assertIn(expected, text)

    def test_two_groups_both_get_message(self):
        self.store.register("5", -1, "A")
        self.store.register("5", -2, "B")
        self.call({"load_number": "5", "mc_number": "1"})
        self.assertEqual(sorted(chat for chat, _ in self.tg.sent), [-2, -1])

    def test_unregistered_load_goes_to_default_chat(self):
        self.call({"load_number": "404", "mc_number": "1"})
        chat_id, text = self.tg.sent[0]
        self.assertEqual(str(chat_id), "999")
        self.assertIn("not registered", text)

    def test_anveo_get_with_query_params(self):
        self.store.register("321", -7, "G")
        r = self.client.get("/anveo/call?key=s3cret&load_number=321&mc_number=55&caller_number=%2B15550001111")
        self.assertEqual(r.status_code, 200)
        chat_id, text = self.tg.sent[0]
        self.assertEqual(chat_id, -7)
        self.assertIn("MC #: 55", text)
        self.assertIn("+15550001111", text)
        self.assertEqual(self.client.get("/anveo/call?key=bad&load_number=1&mc_number=2").status_code, 401)

    def test_mc_leading_zeros_removed(self):
        self.client.get("/anveo/call?key=s3cret&load_number=123&mc_number=00456789")
        self.assertIn("MC #: 456789", self.tg.sent[0][1])
        self.tg.sent.clear()
        self.assertEqual(self.client.get("/anveo/call?key=s3cret&load_number=123&mc_number=00000000").status_code, 200)
        self.assertIn("MC #: not provided", self.tg.sent[0][1])

    def test_broker_not_configured_and_error(self):
        for result, expected in ((None, "not configured"), ({"error": "HTTP 500"}, "HTTP 500")):
            self.tg.sent.clear()
            client = create_app(self.store, self.tg, FakeBroker(result), run_async=lambda func, *args: func(*args)).test_client()
            client.post("/zoom/call?key=s3cret", json={"load_number": "1", "mc_number": "2"})
            self.assertIn(expected, self.tg.sent[0][1])


class BrokerTests(unittest.TestCase):
    def test_extract_from_json(self):
        data = {"result": {"legalName": "FOO LLC", "contacts": [
            {"email": "x@foo.com", "phone": "5551234567"},
            {"emailAddress": "Y@foo.com", "mobilePhone": "(555) 765-4321"},
        ]}}
        out = broker_lookup.extract_contacts(data)
        self.assertEqual(out["name"], "FOO LLC")
        self.assertEqual(out["emails"], ["x@foo.com", "Y@foo.com"])
        self.assertEqual(out["phones"], ["5551234567", "(555) 765-4321"])

    def test_fallback_to_text(self):
        out = broker_lookup.extract_contacts(None, "Contact: hi@bar.com or 555-111-2222")
        self.assertEqual(out["emails"], ["hi@bar.com"])
        self.assertEqual(out["phones"], ["555-111-2222"])

    def test_lookup_not_configured(self):
        os.environ.pop("BROKER_API_URL", None)
        self.assertIsNone(broker_lookup.BrokerLookup().lookup("1"))

    def test_lookup_calls_url_with_mc_and_key(self):
        os.environ["BROKER_API_URL"] = "https://example.test/b?mc={mc}"
        os.environ["BROKER_API_KEY"] = "K"
        response = mock.Mock(ok=True, text="{}")
        response.json.return_value = {"name": "Z", "email": "z@z.com"}
        try:
            with mock.patch.object(broker_lookup.requests, "get", return_value=response) as get:
                out = broker_lookup.BrokerLookup().lookup("MC 123")
            args, kwargs = get.call_args
            self.assertEqual(args[0], "https://example.test/b?mc=123")
            self.assertEqual(kwargs["headers"], {"X-API-Key": "K"})
            self.assertEqual(out["emails"], ["z@z.com"])
        finally:
            os.environ.pop("BROKER_API_URL")
            os.environ.pop("BROKER_API_KEY")

    def test_lookup_network_error(self):
        os.environ["BROKER_API_URL"] = "https://example.test/b?mc={mc}"
        try:
            with mock.patch.object(
                broker_lookup.requests, "get",
                side_effect=broker_lookup.requests.RequestException("boom"),
            ):
                out = broker_lookup.BrokerLookup().lookup("1")
            self.assertIn("error", out)
        finally:
            os.environ.pop("BROKER_API_URL")


if __name__ == "__main__":
    unittest.main()
