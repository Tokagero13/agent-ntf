import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "firmware"))
from netcfg import MAX_NETWORKS, add_network, parse_wifi, pick, render  # noqa: E402


class NetworksTest(unittest.TestCase):
    def test_add_puts_new_network_first(self):
        self.assertEqual(add_network([("Home", "pw-home-1")], "Office", "pw-office"),
                         [("Office", "pw-office"), ("Home", "pw-home-1")])

    def test_add_existing_ssid_replaces_password_and_moves_first(self):
        nets = [("A", "aaaaaaaa"), ("B", "bbbbbbbb")]
        self.assertEqual(add_network(nets, "B", "new-pass"), [("B", "new-pass"), ("A", "aaaaaaaa")])

    def test_add_caps_list(self):
        nets = []
        for i in range(MAX_NETWORKS + 2):
            nets = add_network(nets, "n%d" % i, "password")
        self.assertEqual(len(nets), MAX_NETWORKS)
        self.assertEqual(nets[0][0], "n%d" % (MAX_NETWORKS + 1))

    def test_pick_prefers_list_order_among_visible(self):
        nets = [("Office", "o"), ("Home", "h"), ("Cafe", "c")]
        self.assertEqual(pick(nets, ["Cafe", "Home"]), ("Home", "h"))

    def test_pick_falls_back_to_first_when_none_visible(self):
        # scans miss hidden networks: still try the most recent one
        self.assertEqual(pick([("Hidden", "x"), ("Home", "h")], ["Other"]), ("Hidden", "x"))

    def test_pick_empty(self):
        self.assertIsNone(pick([], ["Home"]))

    def test_render_round_trips(self):
        nets = [("Café \"5\"", "p'w\\d!"), ("Home", "")]
        ns = {}
        exec(render(nets), ns)
        self.assertEqual(ns["NETWORKS"], nets)


class ParseWifiTest(unittest.TestCase):
    def test_valid(self):
        self.assertEqual(parse_wifi('{"ssid": "Office", "password": "secret123"}'), ("Office", "secret123"))

    def test_open_network_empty_password(self):
        self.assertEqual(parse_wifi('{"ssid": "Guest", "password": ""}'), ("Guest", ""))

    def test_rejects_bad_input(self):
        for bad in ("not json", "[]", '{"password": "secret123"}', '{"ssid": "", "password": "secret123"}',
                    '{"ssid": "' + "x" * 33 + '", "password": "secret123"}',
                    '{"ssid": "A", "password": "short"}',
                    '{"ssid": "A", "password": "' + "p" * 64 + '"}',
                    '{"ssid": 5, "password": "secret123"}'):
            self.assertIsNone(parse_wifi(bad), bad)


if __name__ == "__main__":
    unittest.main()
