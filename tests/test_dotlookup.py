import os
import sys
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

os.environ["WEBHOOK_SECRET"] = "s3cret"
os.environ["TELEGRAM_CHAT_ID"] = "999"
os.environ["DOTLOOKUP_ENABLED"] = "1"

import dotlookup_lookup  # noqa: E402
import requests  # noqa: E402
import webhook_server  # noqa: E402


def response(payload, status=200):
    r = mock.Mock(ok=status < 400, status_code=status)
    r.json.return_value = payload
    return r


SEARCH_HIT = {"data": [{"dot_number": "3495676", "mc_number": "1151989",
                        "legal_name": "DELTA PRIME LLC"}]}
PROFILE = {
    "dot_number": "3495676", "mc_number": "1151989", "legal_name": "DELTA PRIME LLC",
    "dba_name": None,
    "contact": {"phone": "7086300440", "cell": "7086300440", "email": "admin@deltaprimellc.com"},
}


class DotLookupTests(unittest.TestCase):
    def setUp(self):
        self.client = dotlookup_lookup.DotLookup(base_url="https://api.test/v1")

    def test_found_returns_contacts(self):
        with mock.patch.object(dotlookup_lookup.requests, "get",
                               side_effect=[response(SEARCH_HIT), response(PROFILE)]) as get:
            out = self.client.lookup("1151989")
        self.assertEqual(out["name"], "DELTA PRIME LLC")
        self.assertEqual(out["emails"], ["admin@deltaprimellc.com"])
        self.assertEqual(out["phones"], ["+17086300440"])
        self.assertEqual(out["dot_number"], "3495676")
        self.assertEqual(get.call_args_list[0].kwargs["params"]["mc_number"], "1151989")
        self.assertEqual(get.call_args_list[1].args[0], "https://api.test/v1/carriers/3495676")

    def test_leading_zeros_and_exact_mc_match(self):
        other = {"data": [{"dot_number": "1", "mc_number": "9999999"}]}
        with mock.patch.object(dotlookup_lookup.requests, "get",
                               return_value=response(other)) as get:
            out = self.client.lookup("00000456")
        self.assertEqual(out, {"found": False})
        self.assertEqual(get.call_args.kwargs["params"]["mc_number"], "456")

    def test_not_found(self):
        with mock.patch.object(dotlookup_lookup.requests, "get",
                               return_value=response({"data": []})):
            self.assertEqual(self.client.lookup("166960"), {"found": False})

    def test_http_error_is_reported_not_raised(self):
        with mock.patch.object(dotlookup_lookup.requests, "get", return_value=response({}, 500)):
            out = self.client.lookup("1151989")
        self.assertEqual(out, {"error": "HTTP 500"})

    def test_network_error_is_reported_not_raised(self):
        with mock.patch.object(dotlookup_lookup.requests, "get",
                               side_effect=requests.RequestException("boom")):
            out = self.client.lookup("1151989")
        self.assertIn("error", out)

    def test_result_is_cached(self):
        with mock.patch.object(dotlookup_lookup.requests, "get",
                               side_effect=[response(SEARCH_HIT), response(PROFILE)]) as get:
            self.client.lookup("1151989")
            self.client.lookup("1151989")
        self.assertEqual(get.call_count, 2)

    def test_disabled_returns_none_without_network(self):
        with mock.patch.dict(os.environ, {"DOTLOOKUP_ENABLED": "0"}):
            with mock.patch.object(dotlookup_lookup.requests, "get") as get:
                self.assertIsNone(self.client.lookup("1151989"))
        get.assert_not_called()

    def test_hanging_lookup_returns_error_at_deadline(self):
        import time as _time
        client = dotlookup_lookup.DotLookup(base_url="https://api.test/v1", deadline=0.2)
        with mock.patch.object(client, "_fetch", side_effect=lambda mc: _time.sleep(3)):
            started = _time.time()
            out = client.lookup("1151989")
            elapsed = _time.time() - started
        self.assertIn("error", out)
        self.assertLess(elapsed, 1.5)
        # зависший результат не кешируется: следующий вызов снова идёт в сеть
        with mock.patch.object(client, "_fetch", return_value={"found": False}) as fetch:
            self.assertEqual(client.lookup("1151989"), {"found": False})
        fetch.assert_called_once()

    def test_empty_mc_returns_none(self):
        with mock.patch.object(dotlookup_lookup.requests, "get") as get:
            self.assertIsNone(self.client.lookup("0000"))
        get.assert_not_called()


class CallMessageTests(unittest.TestCase):
    def test_external_block_is_separate_from_our_base(self):
        text = webhook_server.build_message(
            "123", "1151989", "+1555", "", None, False,
            archive_info={"name": "OUR CO", "emails": ["a@ours.com"], "phones": []},
            external_info={"name": "DELTA PRIME LLC", "emails": ["admin@d.com"],
                           "phones": ["+17086300440"]},
        )
        archive_at = text.index("Из архива")
        external_at = text.index("DotLookup")
        self.assertLess(archive_at, external_at)
        self.assertIn("a@ours.com", text[archive_at:external_at])
        self.assertIn("admin@d.com", text[external_at:])
        self.assertIn("+17086300440", text[external_at:])

    def test_external_not_found_and_error_text(self):
        text = webhook_server.build_message(
            "", "1", "", "", None, True, external_info={"found": False})
        self.assertIn("нет данных по этому MC", text)
        self.assertIn("Load # was not provided", text)
        text = webhook_server.build_message(
            "", "1", "", "", None, True, external_info={"error": "HTTP 503"})
        self.assertIn("DotLookup недоступен: HTTP 503", text)

    def test_no_external_block_when_disabled(self):
        text = webhook_server.build_message("1", "2", "", "", None, False, external_info=None)
        self.assertNotIn("DotLookup", text)

    def test_process_call_sends_both_sources_even_if_archive_has_contacts(self):
        class Store:
            def groups_for_load(self, load):
                return []

            def log_call(self, *args):
                pass

        class Telegram:
            def __init__(self):
                self.sent = []

            def send_message(self, chat_id, text):
                self.sent.append(text)
                return True

        class Broker:
            def lookup(self, mc):
                return None

        telegram = Telegram()
        external = {"name": "EXT CO", "emails": ["e@ext.com"], "phones": []}
        archive = {"name": "OUR CO", "emails": ["o@ours.com"], "phones": []}
        with mock.patch.object(webhook_server.dotlookup_client, "lookup", return_value=external) as ext, \
                mock.patch.object(webhook_server.carrier_archive, "lookup", return_value=archive):
            sent, error = webhook_server.process_call(Store(), telegram, Broker(), "", "1151989", "")
        self.assertEqual((sent, error), (1, None))
        ext.assert_called_once_with("1151989")
        self.assertIn("o@ours.com", telegram.sent[0])
        self.assertIn("e@ext.com", telegram.sent[0])

    def test_process_call_survives_external_crash(self):
        class Store:
            def groups_for_load(self, load):
                return []

            def log_call(self, *args):
                pass

        class Telegram:
            def __init__(self):
                self.sent = []

            def send_message(self, chat_id, text):
                self.sent.append(text)
                return True

        class Broker:
            def lookup(self, mc):
                return None

        telegram = Telegram()
        with mock.patch.object(webhook_server.dotlookup_client, "lookup",
                               side_effect=RuntimeError("kaput")), \
                mock.patch.object(webhook_server.carrier_archive, "lookup", return_value=None):
            sent, error = webhook_server.process_call(Store(), telegram, Broker(), "", "1", "")
        self.assertEqual((sent, error), (1, None))
        self.assertIn("DotLookup недоступен", telegram.sent[0])


if __name__ == "__main__":
    unittest.main()
