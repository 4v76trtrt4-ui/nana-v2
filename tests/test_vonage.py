import os
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

os.environ["WEBHOOK_SECRET"] = "s3cret"
os.environ["PUBLIC_BASE_URL"] = "https://nana.example.com"
os.environ["TELEGRAM_CHAT_ID"] = "999"
os.environ.setdefault("DATA_DIR", tempfile.mkdtemp())

from loads_store import LoadsStore  # noqa: E402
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


class VonageTests(unittest.TestCase):
    def setUp(self):
        self.store = LoadsStore(Path(tempfile.mkdtemp()) / "t.db")
        self.tg = FakeTelegram()
        self.client = create_app(self.store, self.tg, FakeBroker(), run_async=run_now).test_client()

    def test_requires_key(self):
        self.assertEqual(self.client.get("/vonage/answer?from=1555").status_code, 401)
        self.assertEqual(self.client.post("/vonage/load?key=bad", json={}).status_code, 401)

    def test_answer_asks_for_3_digit_load(self):
        ncco = self.client.get("/vonage/answer?key=s3cret&from=15550001111&to=1999").get_json()
        self.assertIn("load number", ncco[0]["text"])
        inp = ncco[1]
        self.assertEqual(inp["action"], "input")
        self.assertEqual(inp["dtmf"]["maxDigits"], 3)
        self.assertTrue(inp["eventUrl"][0].startswith("https://nana.example.com/vonage/load?"))
        self.assertIn("key=s3cret", inp["eventUrl"][0])
        self.assertIn("from=15550001111", inp["eventUrl"][0])

    def test_load_then_asks_mc_with_hash(self):
        ncco = self.client.post(
            "/vonage/load?key=s3cret&try=1&from=1555", json={"dtmf": {"digits": "123", "timed_out": True}}
        ).get_json()
        self.assertIn("M C number", ncco[0]["text"])
        self.assertEqual(ncco[1]["dtmf"]["maxDigits"], 8)
        self.assertTrue(ncco[1]["dtmf"]["submitOnHash"])
        self.assertIn("load=123", ncco[1]["eventUrl"][0])

    def test_wrong_load_retries_then_gives_up(self):
        ncco = self.client.post("/vonage/load?key=s3cret&try=1", json={"dtmf": {"digits": "12"}}).get_json()
        self.assertIn("did not get that", ncco[0]["text"])
        self.assertIn("try=2", ncco[2]["eventUrl"][0])
        ncco = self.client.post("/vonage/load?key=s3cret&try=3", json={"dtmf": {"digits": ""}}).get_json()
        self.assertEqual(len(ncco), 1)
        self.assertIn("call again", ncco[0]["text"])

    def test_full_call_sends_to_group(self):
        self.store.register("123", -100, "Group A", {
            "pickup_city": "Destin", "pickup_state": "FL",
            "delivery_city": "Paris", "delivery_state": "VA",
        })
        ncco = self.client.post(
            "/vonage/mc?key=s3cret&load=123&try=1&from=15551234567", json={"dtmf": {"digits": "987654"}}
        ).get_json()
        self.assertIn("will contact you", ncco[0]["text"])
        chat_id, text = self.tg.sent[0]
        self.assertEqual(chat_id, -100)
        for expected in ("Load #: 123", "MC #: 987654", "15551234567", "Destin, FL → Paris, VA", "ACME"):
            self.assertIn(expected, text)

    def test_short_mc_retries(self):
        ncco = self.client.post("/vonage/mc?key=s3cret&load=123&try=1", json={"dtmf": {"digits": "12"}}).get_json()
        self.assertIn("load=123", ncco[2]["eventUrl"][0])
        self.assertEqual(self.tg.sent, [])

    def test_event_endpoint_ok(self):
        self.assertEqual(self.client.post("/vonage/event", json={"status": "answered"}).status_code, 204)


if __name__ == "__main__":
    unittest.main()
