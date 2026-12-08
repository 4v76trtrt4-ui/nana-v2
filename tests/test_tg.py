import os
import sys
import threading
import time
import unittest
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

import tg  # noqa: E402


class FakeResponse:
    def __init__(self, status_code=200, text="ok"):
        self.status_code = status_code
        self.text = text
        self.ok = 200 <= status_code < 300


class SendMessageTests(unittest.TestCase):
    def setUp(self):
        self.client = tg.Telegram(token="test-token")
        self.patch_deadline = mock.patch.object(tg, "SEND_DEADLINE_SECONDS", 0.2)
        self.patch_deadline.start()

    def tearDown(self):
        self.patch_deadline.stop()

    def test_success_returns_true(self):
        with mock.patch.object(self.client, "_post_once", return_value=FakeResponse(200)) as post:
            self.assertTrue(self.client.send_message(-100, "hello"))
        self.assertEqual(post.call_count, 1)

    def test_hanging_request_is_retried_and_gives_up(self):
        release = threading.Event()

        def hang(chat_id, text):
            release.wait(5)  # имитирует зависший DNS или сокет
            return FakeResponse(200)

        with mock.patch.object(self.client, "_post_once", side_effect=hang) as post:
            started = time.monotonic()
            result = self.client.send_message(-100, "hello")
            elapsed = time.monotonic() - started
            release.set()
        self.assertFalse(result)
        self.assertEqual(post.call_count, tg.SEND_ATTEMPTS)
        self.assertLess(elapsed, tg.SEND_DEADLINE_SECONDS * tg.SEND_ATTEMPTS + 2)

    def test_hang_then_success_returns_true(self):
        release = threading.Event()
        calls = []

        def flaky(chat_id, text):
            calls.append(1)
            if len(calls) == 1:
                release.wait(5)
            return FakeResponse(200)

        with mock.patch.object(self.client, "_post_once", side_effect=flaky):
            result = self.client.send_message(-100, "hello")
            release.set()
        self.assertTrue(result)
        self.assertEqual(len(calls), 2)

    def test_network_error_is_retried(self):
        with mock.patch.object(self.client, "_post_once",
                               side_effect=[OSError("dns"), FakeResponse(200)]) as post:
            self.assertTrue(self.client.send_message(-100, "hello"))
        self.assertEqual(post.call_count, 2)

    def test_http_error_is_not_retried(self):
        with mock.patch.object(self.client, "_post_once",
                               return_value=FakeResponse(400, "chat not found")) as post:
            self.assertFalse(self.client.send_message(-100, "hello"))
        self.assertEqual(post.call_count, 1)

    def test_no_token_returns_false_without_request(self):
        client = tg.Telegram(token="")
        with mock.patch.object(client, "_post_once") as post:
            self.assertFalse(client.send_message(-100, "hello"))
        post.assert_not_called()


class CurlTransportTests(unittest.TestCase):
    def test_parses_status_and_body(self):
        fake = mock.Mock(returncode=0, stdout=b'{"ok":true}\n200', stderr=b"")
        with mock.patch.object(tg.subprocess, "run", return_value=fake) as run:
            reply = tg._post_with_curl("https://example.test/x", '{"a":1}')
        self.assertTrue(reply.ok)
        self.assertEqual(reply.status_code, 200)
        self.assertEqual(reply.text, '{"ok":true}')
        self.assertIn("-4", run.call_args[0][0])

    def test_curl_failure_raises_so_send_retries(self):
        fake = mock.Mock(returncode=28, stdout=b"", stderr=b"timeout")
        with mock.patch.object(tg.subprocess, "run", return_value=fake):
            with self.assertRaises(OSError):
                tg._post_with_curl("https://example.test/x", "{}")

    def test_http_error_status_is_not_ok(self):
        fake = mock.Mock(returncode=0, stdout=b'{"ok":false}\n400', stderr=b"")
        with mock.patch.object(tg.subprocess, "run", return_value=fake):
            reply = tg._post_with_curl("https://example.test/x", "{}")
        self.assertFalse(reply.ok)
        self.assertEqual(reply.status_code, 400)


if __name__ == "__main__":
    unittest.main()
