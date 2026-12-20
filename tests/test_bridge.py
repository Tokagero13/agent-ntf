import contextlib
import io
import json
import os
import sys
import threading
import unittest
import urllib.error
import urllib.request

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "pc"))
import bridge  # noqa: E402


class FakePort:
    """Stands in for the serial port; `reply` maps a written command prefix to the board's answer line."""

    def __init__(self, link, reply=None):
        self.link, self.reply, self.written = link, reply or {}, []

    def write(self, data):
        self.written.append(data)
        for prefix, answer in self.reply.items():
            if data.startswith(prefix):
                threading.Timer(0.05, self.link.feed, args=(answer,)).start()


class BridgeTest(unittest.TestCase):
    def setUp(self):
        self.link = bridge.Link()
        self.srv = bridge.make_server(self.link, 0, timeout=0.5)
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()
        self.base = "http://127.0.0.1:%d" % self.srv.server_address[1]

    def tearDown(self):
        self.srv.shutdown()
        self.srv.server_close()

    def call(self, path, body=None):
        req = urllib.request.Request(self.base + path, data=body and json.dumps(body).encode())
        try:
            with urllib.request.urlopen(req, timeout=3) as r:
                return r.status, r.read()
        except urllib.error.HTTPError as e:
            return e.code, e.read()

    def test_event_forwarded_as_one_line(self):
        port = FakePort(self.link)
        self.link.attach(port)
        self.assertEqual(self.call("/e?a=claude&s=done&id=x&t=5")[0], 204)
        self.assertEqual(port.written, [b"/e?a=claude&s=done&id=x&t=5\n"])

    def test_event_without_board_is_503(self):
        self.assertEqual(self.call("/e?a=claude&s=done&t=5")[0], 503)

    def test_unknown_path_is_404(self):
        self.link.attach(FakePort(self.link))
        self.assertEqual(self.call("/nope")[0], 404)

    def test_wifi_sends_command_and_returns_board_ack(self):
        port = FakePort(self.link, {b"WIFI ": b"OK WIFI Office\r\n"})
        self.link.attach(port)
        status, body = self.call("/wifi", {"ssid": "Office", "password": "secret123"})
        self.assertEqual((status, json.loads(body)), (200, {"ok": True, "board": "OK WIFI Office"}))
        line = port.written[0].decode()
        self.assertTrue(line.startswith("WIFI ") and line.endswith("\n"))
        self.assertEqual(json.loads(line[5:]), {"ssid": "Office", "password": "secret123"})

    def test_wifi_board_rejection_is_reported(self):
        self.link.attach(FakePort(self.link, {b"WIFI ": b"ERR WIFI invalid\n"}))
        status, body = self.call("/wifi", {"ssid": "Office", "password": "short"})
        self.assertEqual((status, json.loads(body)["ok"]), (400, False))

    def test_wifi_no_answer_is_504(self):
        self.link.attach(FakePort(self.link))
        self.assertEqual(self.call("/wifi", {"ssid": "Office", "password": "secret123"})[0], 504)

    def test_wifi_rejects_malformed_body(self):
        self.link.attach(FakePort(self.link))
        self.assertEqual(self.call("/wifi", {"ssid": 5})[0], 400)

    def test_state_returns_board_json(self):
        self.link.attach(FakePort(self.link, {b"STATE": b'STATE {"rows": [], "ip": null}\n'}))
        status, body = self.call("/")
        self.assertEqual((status, json.loads(body)), (200, {"rows": [], "ip": None}))

    def test_board_noise_lines_are_ignored(self):
        port = FakePort(self.link, {b"STATE": b'STATE {"rows": []}\n'})
        self.link.attach(port)
        self.link.feed(b"Traceback (most recent call last):\n")
        self.assertEqual(self.call("/")[0], 200)

    def test_password_never_logged(self):
        self.link.attach(FakePort(self.link, {b"WIFI ": b"OK WIFI Office\n"}))
        err = io.StringIO()
        with contextlib.redirect_stderr(err), contextlib.redirect_stdout(err):
            self.call("/wifi", {"ssid": "Office", "password": "topsecret99"})
        self.assertNotIn("topsecret99", err.getvalue())


if __name__ == "__main__":
    unittest.main()
