"""Safety checks for the pstack adapter."""

from contextlib import redirect_stderr, redirect_stdout
import importlib.util
import io
import json
from pathlib import Path
import socket
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

import requests


SPEC = importlib.util.spec_from_file_location("verify_gonggo", Path(__file__).with_name("verify.py"))
verify = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(verify)


class GuardTests(unittest.TestCase):
    def setUp(self):
        self.original_send = requests.sessions.Session.send
        self.original_getaddrinfo = socket.getaddrinfo
        self.original_socket = socket.socket
        self.original_popen = subprocess.Popen
        self.attempts = verify.install_network_guard()

    def tearDown(self):
        requests.sessions.Session.send = self.original_send
        socket.getaddrinfo = self.original_getaddrinfo
        socket.socket = self.original_socket
        subprocess.Popen = self.original_popen

    def test_telegram_request_is_blocked_and_counted(self):
        request = requests.Request("GET", "https://api.telegram.org/bot/sendMessage").prepare()
        with self.assertRaisesRegex(RuntimeError, "Unlisted network host blocked"):
            requests.Session().send(request)
        self.assertEqual(self.attempts["telegram"], 1)
        self.assertEqual(self.attempts["blocked_hosts"], 1)

    def test_write_request_is_blocked_and_counted(self):
        request = requests.Request("POST", "https://www.forest.go.kr/submit").prepare()
        with self.assertRaisesRegex(RuntimeError, "Non-read HTTP request blocked"):
            requests.Session().send(request)
        self.assertEqual(self.attempts["writes"], 1)

    def test_telegram_dns_is_blocked_and_counted(self):
        with self.assertRaisesRegex(RuntimeError, "Unlisted network host blocked"):
            socket.getaddrinfo("api.telegram.org", 443)
        self.assertEqual(self.attempts["telegram"], 1)

    def test_unlisted_get_host_is_blocked(self):
        request = requests.Request("GET", "https://example.org/").prepare()
        with self.assertRaisesRegex(RuntimeError, "Unlisted network host blocked"):
            requests.Session().send(request)
        self.assertEqual(self.attempts["blocked_hosts"], 1)

    def test_direct_ip_socket_is_blocked(self):
        with socket.socket() as client:
            with self.assertRaisesRegex(RuntimeError, "Unlisted network host blocked"):
                client.connect(("203.0.113.1", 443))
        self.assertEqual(self.attempts["blocked_hosts"], 1)

    def test_child_process_is_blocked(self):
        with self.assertRaisesRegex(RuntimeError, "Child process blocked"):
            subprocess.Popen(["true"])
        self.assertEqual(self.attempts["subprocess"], 1)


class OutputBoundaryTests(unittest.TestCase):
    def test_repository_output_is_rejected(self):
        with self.assertRaisesRegex(ValueError, "outside the repository"):
            verify.run(verify.ROOT / "tools" / "verify-gonggo" / "artifacts")

    def test_dirty_tree_is_not_verifiable(self):
        with tempfile.TemporaryDirectory() as directory:
            with patch.object(verify, "clean_environment"), patch.object(
                    verify, "tree_identity", return_value=("a" * 40, True, "b" * 64)):
                result = verify.run(Path(directory) / "run")
            self.assertTrue(result["dirty"])
            self.assertFalse(result["verifiable"])
            self.assertFalse(result["pass"])
            self.assertEqual(result["dirty_tree_sha256"], "b" * 64)
            self.assertEqual(json.loads((Path(directory) / "run" / "result.json").read_text()),
                             result)

    def test_stdout_contains_only_json(self):
        stdout, stderr = io.StringIO(), io.StringIO()
        with patch.object(verify, "run", side_effect=lambda _path: (
                print("crawler log"), {"pass": True})[1]), patch.object(
                    sys, "argv", ["verify.py", "--out-dir", "/tmp/unused"]):
            with redirect_stdout(stdout), redirect_stderr(stderr):
                self.assertEqual(verify.main(), 0)
        self.assertEqual(json.loads(stdout.getvalue()), {"pass": True})
        self.assertEqual(stdout.getvalue().count("\n"), 1)
        self.assertIn("crawler log", stderr.getvalue())


if __name__ == "__main__":
    unittest.main()
