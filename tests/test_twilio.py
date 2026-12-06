import os
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

os.environ["TWILIO_AUTH_TOKEN"] = "tok123"
os.environ["PUBLIC_BASE_URL"] = "https://nana.example.com"
os.environ["TELEGRAM_CHAT_ID"] = "999"
os.environ.setdefault("DATA_DIR", tempfile.mkdtemp())

from loads_store import LoadsStore  # noqa: E402
from twilio_ivr import twilio_signature  # noqa: E402
from webhook_server import create_app  # noqa: E402


class FakeTelegram:
    def __init__(self):
        self.sent = []

    def send_message(self, chat_id, text):
        self.sent.append((chat_id, text))
        return True


class FakeBroker:
    def lookup(self, mc):
        return {"name": "ACME", "emails": ["ops@acme.com"], "phones": ["555-111-2222"]}


def run_now(func, *args):
    func(*args)


class TwilioTests(unittest.TestCase):
    def setUp(self):
        self.store = LoadsStore(Path(tempfile.mkdtemp()) / "t.db")
        self.tg = FakeTelegram()
        self.client = create_app(self.store, self.tg, FakeBroker(), run_async=run_now).test_client()

    def post(self, path, form=None, sign=True, token="tok123"):
        form = form or {}
        headers = {}
        if sign:
            url = "https://nana.example.com" + path
            headers["X-Twilio-Signature"] = twilio_signature(token, url, form)
        return self.client.post(path, data=form, headers=headers)

    def test_unsigned_and_bad_signature_rejected(self):
        self.assertEqual(self.post("/twilio/voice", sign=False).status_code, 403)
        self.assertEqual(self.post("/twilio/voice", token="wrong").status_code, 403)

    def test_greeting_asks_for_load(self):
        r = self.post("/twilio/voice", {"CallSid": "CA1", "From": "+15550001111"})
        body = r.get_data(as_text=True)
        self.assertEqual(r.status_code, 200)
        self.assertIn('input="dtmf"', body)
        self.assertIn("load number", body)
        self.assertIn('action="/twilio/load?try=1"', body)

    def test_load_then_mc_asks_mc_with_load_in_url(self):
        r = self.post("/twilio/load?try=1", {"Digits": "12345"})
        body = r.get_data(as_text=True)
        self.assertIn("M C number", body)
        self.assertIn("/twilio/mc?load=12345&amp;try=1", body)

    def test_empty_load_retries_then_gives_up(self):
        body = self.post("/twilio/load?try=1", {"Digits": ""}).get_data(as_text=True)
        self.assertIn("did not get that", body)
        self.assertIn("/twilio/load?try=2", body)
        body = self.post("/twilio/load?try=3", {"Digits": ""}).get_data(as_text=True)
        self.assertIn("<Hangup/>", body)

    def test_full_call_sends_to_registered_group(self):
        self.store.register("12345", -100, "Group A", {
            "pickup_city": "Destin", "pickup_state": "FL",
            "delivery_city": "Paris", "delivery_state": "VA",
        })
        r = self.post("/twilio/mc?load=12345&try=1", {"Digits": "987654", "From": "+15551234567"})
        body = r.get_data(as_text=True)
        self.assertIn("will contact you", body)
        self.assertIn("<Hangup/>", body)
        chat_id, text = self.tg.sent[0]
        self.assertEqual(chat_id, -100)
        for expected in ("Load #: 12345", "MC #: 987654", "+15551234567",
                         "Destin, FL → Paris, VA", "ACME", "ops@acme.com"):
            self.assertIn(expected, text)

    def test_empty_mc_retries_keeping_load(self):
        body = self.post("/twilio/mc?load=777&try=1", {"Digits": ""}).get_data(as_text=True)
        self.assertIn("/twilio/mc?load=777&amp;try=2", body)
        self.assertEqual(self.tg.sent, [])

    def test_unregistered_load_goes_to_default_chat(self):
        self.post("/twilio/mc?load=404&try=1", {"Digits": "1"})
        self.assertEqual(str(self.tg.sent[0][0]), "999")

    def test_signature_matches_official_library(self):
        try:
            from twilio.request_validator import RequestValidator
        except ImportError:
            self.skipTest("twilio library not installed")
        params = {"Digits": "123", "From": "+1555", "CallSid": "CA9"}
        url = "https://nana.example.com/twilio/mc?load=1&try=1"
        expected = RequestValidator("tok123").compute_signature(url, params)
        self.assertEqual(twilio_signature("tok123", url, params), expected)


if __name__ == "__main__":
    unittest.main()
