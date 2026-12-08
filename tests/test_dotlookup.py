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

# Большинство тестов ниже мокают requests.get; путь через curl проверяется отдельно.
dotlookup_lookup.USE_CURL = False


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


class RoutingTests(unittest.TestCase):
    """Куда уходит звонок: только по load. Архив и DotLookup на маршрут не влияют."""

    class Store:
        def __init__(self, groups):
            self.groups = groups

        def groups_for_load(self, load):
            return self.groups.get(load, [])

        def log_call(self, *args):
            pass

    class Telegram:
        def __init__(self):
            self.sent = []

        def send_message(self, chat_id, text):
            self.sent.append((chat_id, text))
            return True

    class Broker:
        def lookup(self, mc):
            return None

    def run_call(self, load, archive, external, groups):
        telegram = self.Telegram()
        with mock.patch.object(webhook_server.carrier_archive, "lookup", return_value=archive), \
                mock.patch.object(webhook_server.dotlookup_client, "lookup", return_value=external), \
                mock.patch.dict(os.environ, {"TELEGRAM_CHAT_ID": "569458347"}):
            result = webhook_server.process_call(
                self.Store(groups), telegram, self.Broker(), load, "1151989", "")
        return result, telegram.sent

    def test_registered_load_goes_to_group_even_without_any_info(self):
        groups = {"104": [{"chat_id": -100123, "pickup_city": "", "delivery_city": ""}]}
        result, sent = self.run_call("104", None, {"found": False}, groups)
        self.assertEqual(result, (1, None))
        self.assertEqual([chat for chat, _ in sent], [-100123])

    def test_registered_load_goes_to_group_with_archive_and_dotlookup(self):
        groups = {"104": [{"chat_id": -100123, "pickup_city": "", "delivery_city": ""}]}
        archive = {"name": "OUR", "emails": ["o@x.com"], "phones": []}
        external = {"name": "EXT", "emails": ["e@x.com"], "phones": []}
        result, sent = self.run_call("104", archive, external, groups)
        self.assertEqual(result, (1, None))
        self.assertEqual([chat for chat, _ in sent], [-100123])

    def test_no_load_goes_to_personal_chat_without_any_info(self):
        result, sent = self.run_call("", None, {"found": False}, {})
        self.assertEqual(result, (1, None))
        self.assertEqual([chat for chat, _ in sent], ["569458347"])
        self.assertIn("Load # was not provided", sent[0][1])

    def test_unregistered_load_goes_to_personal_chat(self):
        result, sent = self.run_call("455", None, {"error": "HTTP 500"}, {})
        self.assertEqual(result, (1, None))
        self.assertEqual([chat for chat, _ in sent], ["569458347"])
        self.assertIn("Load #455 is not registered", sent[0][1])


class HttpRoutingTests(unittest.TestCase):
    """Правила маршрута через HTTP: группа по load, иначе личка через бота."""

    class Store:
        def __init__(self, groups):
            self.groups = groups

        def groups_for_load(self, load):
            return self.groups.get(load, [])

        def log_call(self, *args):
            pass

    class Telegram:
        def __init__(self):
            self.sent = []

        def send_message(self, chat_id, text):
            self.sent.append((chat_id, text))
            return True

    class Broker:
        def __init__(self):
            self.calls = []

        def lookup(self, mc):
            self.calls.append(mc)
            return None

    def setUp(self):
        self.tg = self.Telegram()
        self.broker = self.Broker()
        self.groups = {"104": [{"chat_id": -100555, "pickup_city": "", "delivery_city": ""}]}
        app = webhook_server.create_app(self.Store(self.groups), self.tg, self.broker, run_async=lambda func, *args: func(*args))
        self.client = app.test_client()
        self.patches = [
            mock.patch.object(webhook_server.carrier_archive, "lookup", return_value=None),
            mock.patch.object(webhook_server.dotlookup_client, "lookup", return_value=None),
            mock.patch.dict(os.environ, {"TELEGRAM_CHAT_ID": "569458347"}),
        ]
        for patch in self.patches:
            patch.start()

    def tearDown(self):
        for patch in self.patches:
            patch.stop()

    def get(self, query):
        return self.client.get(f"/anveo/call?key=s3cret&{query}")

    def test_registered_load_without_mc_goes_to_group(self):
        response = self.get("load_number=104&mc_number=&caller_number=15551230000")
        self.assertEqual(response.status_code, 200)
        self.assertEqual([chat for chat, _ in self.tg.sent], [-100555])
        self.assertIn("MC #: not provided", self.tg.sent[0][1])
        self.assertEqual(self.broker.calls, [])

    def test_load_without_number_goes_to_personal_chat(self):
        response = self.get("mc_number=1151989&caller_number=15551230000")
        self.assertEqual(response.status_code, 200)
        self.assertEqual([chat for chat, _ in self.tg.sent], ["569458347"])
        self.assertIn("Load # was not provided", self.tg.sent[0][1])

    def test_nothing_but_caller_goes_to_personal_chat(self):
        response = self.get("load_number=UNDEFINED+VARIABLE&mc_number=UNDEFINED+VARIABLE&caller_number=15551230000")
        self.assertEqual(response.status_code, 200)
        self.assertEqual([chat for chat, _ in self.tg.sent], ["569458347"])
        text = self.tg.sent[0][1]
        self.assertIn("Load # was not provided", text)
        self.assertIn("MC #: not provided", text)
        self.assertIn("Caller: 15551230000", text)
        self.assertEqual(self.broker.calls, [])

    def test_mc_without_load_and_unregistered_load_go_to_personal_chat(self):
        self.assertEqual(self.get("load_number=999&mc_number=1151989").status_code, 200)
        self.assertEqual([chat for chat, _ in self.tg.sent], ["569458347"])
        self.assertIn("Load #999 is not registered", self.tg.sent[0][1])

class AsyncAnveoResponseTests(unittest.TestCase):
    """Anveo получает ответ сразу; Telegram и контакты обрабатываются в фоне."""

    def test_response_before_background_work(self):
        tg = HttpRoutingTests.Telegram()
        pending = []
        app = webhook_server.create_app(
            HttpRoutingTests.Store({"104": [{"chat_id": -100555, "pickup_city": "", "delivery_city": ""}]}),
            tg, HttpRoutingTests.Broker(),
            run_async=lambda func, *args: pending.append((func, args)))
        with mock.patch.dict(os.environ, {"WEBHOOK_SECRET": "s3cret", "TELEGRAM_CHAT_ID": "569458347"}), \
             mock.patch.object(webhook_server.carrier_archive, "lookup", return_value=None), \
             mock.patch.object(webhook_server.dotlookup_client, "lookup", return_value=None):
            response = app.test_client().get("/anveo/call?key=s3cret&load_number=104&mc_number=123&caller_number=1")
            self.assertEqual(response.status_code, 200)
            self.assertEqual(response.get_json(), {"status": "accepted"})
            self.assertEqual(tg.sent, [])  # до фоновой работы в Telegram ничего не ушло
            self.assertEqual(len(pending), 1)
            func, args = pending[0]
            func(*args)
        self.assertEqual([chat for chat, _ in tg.sent], [-100555])


class RunWithDeadlineTests(unittest.TestCase):
    def test_returns_result(self):
        self.assertEqual(webhook_server.run_with_deadline(lambda: 42, 2), (42, None))

    def test_reports_exception(self):
        def boom():
            raise ValueError("bad")
        result, problem = webhook_server.run_with_deadline(boom, 2)
        self.assertIsNone(result)
        self.assertIn("bad", problem)

    def test_times_out_on_hang(self):
        import threading
        release = threading.Event()
        self.addCleanup(release.set)
        result, problem = webhook_server.run_with_deadline(lambda: release.wait(5), 0.2)
        self.assertEqual((result, problem), (None, "timeout"))


class FallbackResendTests(unittest.TestCase):
    """Если первая попытка звонка зависла, отправляется повторное сообщение без поиска контактов."""

    def test_lookups_false_skips_lookups_and_marks_message(self):
        store = mock.Mock()
        store.groups_for_load.return_value = []
        telegram = mock.Mock()
        telegram.send_message.return_value = True
        broker = mock.Mock()
        with mock.patch.object(webhook_server.carrier_archive, "lookup") as archive, \
             mock.patch.object(webhook_server.dotlookup_client, "lookup") as external:
            sent, error = webhook_server.process_call(
                store, telegram, broker, "123", "456", "+1555", lookups=False)
        self.assertEqual((sent, error), (1, None))
        broker.lookup.assert_not_called()
        archive.assert_not_called()
        external.assert_not_called()
        text = telegram.send_message.call_args[0][1]
        self.assertIn("Повторная отправка: контакты не искались", text)




class CurlPathTests(unittest.TestCase):
    def test_curl_get_parses_json_and_builds_url(self):
        fake = mock.Mock(returncode=0, stdout=b'{"data": []}\n200', stderr=b"")
        with mock.patch.object(dotlookup_lookup.subprocess, "run", return_value=fake) as run:
            data = dotlookup_lookup._curl_get_json(
                "https://api.example.test/v1/carriers/search", {"mc_number": "123"}, 6)
        self.assertEqual(data, {"data": []})
        args = run.call_args[0][0]
        self.assertIn("-4", args)
        self.assertEqual(args[-1], "https://api.example.test/v1/carriers/search?mc_number=123")

    def test_curl_http_error_raises(self):
        fake = mock.Mock(returncode=0, stdout=b"oops\n500", stderr=b"")
        with mock.patch.object(dotlookup_lookup.subprocess, "run", return_value=fake):
            with self.assertRaises(RuntimeError):
                dotlookup_lookup._curl_get_json("https://api.example.test/x", None, 6)

    def test_curl_failure_raises(self):
        fake = mock.Mock(returncode=28, stdout=b"", stderr=b"timeout")
        with mock.patch.object(dotlookup_lookup.subprocess, "run", return_value=fake):
            with self.assertRaises(RuntimeError):
                dotlookup_lookup._curl_get_json("https://api.example.test/x", None, 6)

    def test_get_json_uses_curl_when_enabled(self):
        client = dotlookup_lookup.DotLookup(base_url="https://api.example.test/v1")
        with mock.patch.object(dotlookup_lookup, "USE_CURL", True), \
                mock.patch.object(dotlookup_lookup, "_curl_get_json", return_value={"ok": 1}) as curl, \
                mock.patch.object(dotlookup_lookup.requests, "get") as get:
            self.assertEqual(client._get_json("https://api.example.test/v1/x", {"a": "b"}), {"ok": 1})
        curl.assert_called_once()
        get.assert_not_called()


if __name__ == "__main__":
    unittest.main()
