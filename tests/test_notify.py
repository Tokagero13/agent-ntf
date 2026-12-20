import contextlib
import http.server
import io
import os
import sys
import threading
import time
import unittest
from urllib.parse import parse_qs, urlsplit

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "pc"))
import notify  # noqa: E402


def q(url):
    parts = urlsplit(url)
    return parts.scheme + "://" + parts.netloc + parts.path, {k: v[0] for k, v in parse_qs(parts.query).items()}


class BuildUrlTest(unittest.TestCase):
    def test_claude_payload(self):
        base, p = q(notify.build_url("claude", "blocked", {"session_id": "abc", "cwd": "C:\\Users\\me\\xpsrc"}, 123))
        self.assertEqual(base, "http://agentboard.local/e")
        self.assertEqual(p, {"a": "claude", "s": "blocked", "id": "abc", "p": "xpsrc", "t": "123"})

    def test_forward_slash_cwd_with_trailing_slash(self):
        _, p = q(notify.build_url("codex", "done", {"session_id": "s", "cwd": "C:/work/ragger/"}, 1))
        self.assertEqual(p["p"], "ragger")

    def test_claude_subagent_gets_own_row(self):
        # a subagent's PostToolUse must not clear another subagent's permission prompt on the shared session row
        _, p = q(notify.build_url("claude", "working",
                                  {"session_id": "s", "cwd": "C:/p/demo", "agent_id": "a1", "agent_type": "Explore"}, 1))
        self.assertEqual((p["id"], p["p"]), ("s/a1", "demo/Explore"))

    def test_agy_payload_uses_conversation_id_and_workspace(self):
        _, p = q(notify.build_url("agy", "working", {"conversationId": "conv1", "workspacePaths": ["C:\\code\\gadeon"]}, 1))
        self.assertEqual((p["id"], p["p"]), ("conv1", "gadeon"))

    def test_agy_stop_cancelled_skipped(self):
        self.assertIsNone(notify.build_url("agy", "done", {"terminationReason": "USER_CANCELED"}, 1))
        self.assertIsNotNone(notify.build_url("agy", "done", {"terminationReason": "NO_TOOL_CALL"}, 1))

    def test_empty_payload_uses_agent_as_id(self):
        _, p = q(notify.build_url("codex", "done", {}, 1))
        self.assertEqual(p["id"], "codex")
        self.assertNotIn("p", p)

    def test_base_override(self):
        base, _ = q(notify.build_url("omp", "done", {}, 1, base="http://10.0.0.5"))
        self.assertEqual(base, "http://10.0.0.5/e")


def capture_server():
    got, seen = [], threading.Event()

    class Board(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            got.append(self.path)
            self.send_response(204)
            self.end_headers()
            seen.set()

        def log_message(self, *a):
            pass

    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Board)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv, "http://127.0.0.1:%d" % srv.server_address[1], got, seen


class TargetsTest(unittest.TestCase):
    def test_default_targets_are_bridge_and_board(self):
        self.assertEqual(notify.targets({}), ["http://127.0.0.1:8765", "http://agentboard.local"])

    def test_overrides_and_disabled_bridge(self):
        self.assertEqual(notify.targets({"AGENTBOARD_URL": "http://10.0.0.5", "AGENTBOARD_BRIDGE": ""}),
                         ["http://10.0.0.5"])


class MainTest(unittest.TestCase):
    def setUp(self):
        os.environ["AGENTBOARD_URL"] = "http://10.255.255.1"  # unroutable: the board is "off"
        os.environ["AGENTBOARD_BRIDGE"] = ""  # never reach a real bridge from tests

    def tearDown(self):
        os.environ.pop("AGENTBOARD_URL", None)
        os.environ.pop("AGENTBOARD_BRIDGE", None)

    def test_main_returns_without_network(self):
        out = io.StringIO()
        start = time.monotonic()
        with contextlib.redirect_stdout(out):
            rc = notify.main(["claude", "done"], io.StringIO('{"session_id":"x","cwd":"C:/p/demo"}'))
        self.assertEqual(rc, 0)
        self.assertLess(time.monotonic() - start, 0.5)
        self.assertEqual(out.getvalue(), "")

    def test_invalid_stdin_still_returns_zero(self):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            self.assertEqual(notify.main(["claude", "done"], io.StringIO("not json")), 0)
        self.assertEqual(out.getvalue(), "")

    def test_bad_args_return_zero_silently(self):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            self.assertEqual(notify.main([], io.StringIO("")), 0)
        self.assertEqual(out.getvalue(), "")

    def test_main_delivers_event_to_board(self):
        srv, url, got, seen = capture_server()
        try:
            os.environ["AGENTBOARD_URL"] = url
            notify.main(["claude", "done"], io.StringIO("not json"))
            self.assertTrue(seen.wait(5), "no request reached the board")
        finally:
            srv.shutdown()
        _, p = q("http://x" + got[0])
        self.assertEqual((p["a"], p["s"], p["id"]), ("claude", "done", "claude"))

    def test_main_delivers_to_board_and_bridge(self):
        board, board_url, board_got, board_seen = capture_server()
        bridge, bridge_url, bridge_got, bridge_seen = capture_server()
        try:
            os.environ["AGENTBOARD_URL"], os.environ["AGENTBOARD_BRIDGE"] = board_url, bridge_url
            notify.main(["codex", "blocked"], io.StringIO('{"session_id": "s1"}'))
            self.assertTrue(board_seen.wait(5) and bridge_seen.wait(5), "both paths must get the event")
        finally:
            board.shutdown()
            bridge.shutdown()
        self.assertEqual(board_got, bridge_got)  # identical event, the board drops the duplicate by timestamp

    def test_dead_bridge_does_not_delay_board(self):
        # Windows takes ~2 s to fail a connect to a closed localhost port: the sends must run in parallel
        board, board_url, _, board_seen = capture_server()
        try:
            os.environ["AGENTBOARD_URL"], os.environ["AGENTBOARD_BRIDGE"] = board_url, "http://127.0.0.1:9"
            start = time.monotonic()
            notify.main(["omp", "done"], io.StringIO("{}"))
            self.assertTrue(board_seen.wait(5))
            self.assertLess(time.monotonic() - start, 1.5)
        finally:
            board.shutdown()

    def test_ipv4_url_resolves_host_to_ipv4_only(self):
        # agentboard.local answers mDNS A queries only; a dual-stack lookup stalls ~2.7 s waiting for AAAA
        self.assertEqual(notify.ipv4_url("http://localhost:8765/e?a=x&t=1"), "http://127.0.0.1:8765/e?a=x&t=1")
        self.assertEqual(notify.ipv4_url("http://10.0.0.5/e?a=x"), "http://10.0.0.5/e?a=x")

    def test_send_swallows_errors(self):
        self.assertIsNone(notify.send("http://127.0.0.1:9/e?a=claude"))


if __name__ == "__main__":
    unittest.main()
