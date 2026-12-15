"""Safety checks for the pstack adapter."""

import importlib.util
from pathlib import Path
import socket
import unittest

import requests


SPEC = importlib.util.spec_from_file_location("verify_gonggo", Path(__file__).with_name("verify.py"))
verify = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(verify)


class GuardTests(unittest.TestCase):
    def setUp(self):
        self.original_send = requests.sessions.Session.send
        self.original_getaddrinfo = socket.getaddrinfo
        self.attempts = verify.install_network_guard()

    def tearDown(self):
        requests.sessions.Session.send = self.original_send
        socket.getaddrinfo = self.original_getaddrinfo

    def test_telegram_request_is_blocked_and_counted(self):
        request = requests.Request("GET", "https://api.telegram.org/bot/sendMessage").prepare()
        with self.assertRaisesRegex(RuntimeError, "Telegram request blocked"):
            requests.Session().send(request)
        self.assertEqual(self.attempts["telegram"], 1)

    def test_write_request_is_blocked_and_counted(self):
        request = requests.Request("POST", "https://example.org/submit").prepare()
        with self.assertRaisesRegex(RuntimeError, "Non-read HTTP request blocked"):
            requests.Session().send(request)
        self.assertEqual(self.attempts["writes"], 1)

    def test_telegram_dns_is_blocked_and_counted(self):
        with self.assertRaisesRegex(RuntimeError, "Telegram DNS blocked"):
            socket.getaddrinfo("api.telegram.org", 443)
        self.assertEqual(self.attempts["telegram"], 1)


class OutputBoundaryTests(unittest.TestCase):
    def test_repository_output_is_rejected(self):
        with self.assertRaisesRegex(ValueError, "outside the repository"):
            verify.run(verify.ROOT / "tools" / "verify-gonggo" / "artifacts")


if __name__ == "__main__":
    unittest.main()
