import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "firmware"))
from sessions import Sessions, parse_event  # noqa: E402


def ev(s="done", id="x", t=1, a="claude", p="proj"):
    return {"a": a, "s": s, "id": id, "p": p, "t": t}


class ParseEventTest(unittest.TestCase):
    def test_parse_event_basic(self):
        self.assertEqual(
            parse_event("/e?a=claude&s=done&id=abc&p=xpsrc&t=5"),
            {"a": "claude", "s": "done", "id": "abc", "p": "xpsrc", "t": 5},
        )

    def test_parse_event_rejects_unknown_state(self):
        self.assertIsNone(parse_event("/e?a=claude&s=sleeping&id=a&t=1"))

    def test_parse_event_rejects_unknown_agent(self):
        self.assertIsNone(parse_event("/e?a=gpt&s=done&id=a&t=1"))

    def test_parse_event_rejects_bad_t(self):
        self.assertIsNone(parse_event("/e?a=claude&s=done&id=a&t=soon"))
        self.assertIsNone(parse_event("/e?a=claude&s=done&id=a"))

    def test_parse_event_rejects_garbage(self):
        self.assertIsNone(parse_event("/e"))
        self.assertIsNone(parse_event("/e?%%%&&=="))

    def test_parse_event_decodes_percent(self):
        self.assertEqual(parse_event("/e?a=omp&s=done&id=1&p=my%20proj&t=1")["p"], "my proj")
        self.assertEqual(parse_event("/e?a=omp&s=done&id=1&p=my+proj&t=1")["p"], "my proj")

    def test_project_sanitized(self):
        self.assertEqual(parse_event("/e?a=omp&s=done&id=1&p=%D0%BF%D1%80&t=1")["p"], "??")
        self.assertEqual(len(parse_event("/e?a=omp&s=done&id=1&p=" + "x" * 40 + "&t=1")["p"]), 14)

    def test_defaults_for_missing_id_and_project(self):
        e = parse_event("/e?a=agy&s=working&t=3")
        self.assertEqual((e["id"], e["p"]), ("agy", "?"))

    def test_id_capped(self):
        self.assertEqual(len(parse_event("/e?a=omp&s=done&id=" + "i" * 200 + "&t=1")["id"]), 64)


class SessionsTest(unittest.TestCase):
    def test_out_of_order_event_dropped(self):
        s = Sessions()
        self.assertTrue(s.apply(ev("done", t=200), 0))
        self.assertFalse(s.apply(ev("working", t=100), 0))
        self.assertEqual(s.rows(0)[0]["state"], "done")

    def test_blocked_beats_done(self):
        s = Sessions()
        s.apply(ev("done", id="a"), 0)
        s.apply(ev("blocked", id="b"), 0)
        self.assertEqual(s.alert(0), "blocked")

    def test_ack_silences_until_new_event(self):
        s = Sessions()
        s.apply(ev("done", id="a", t=1), 0)
        s.apply(ev("blocked", id="b", t=1), 0)
        s.ack()
        self.assertIsNone(s.alert(0))
        s.apply(ev("done", id="a", t=2), 0)
        self.assertEqual(s.alert(0), "done")

    def test_idle_and_working_do_not_alert(self):
        s = Sessions()
        s.apply(ev("idle", id="a"), 0)
        s.apply(ev("working", id="b"), 0)
        self.assertIsNone(s.alert(0))

    def test_end_removes_row(self):
        s = Sessions()
        s.apply(ev("done", t=1), 0)
        s.apply(ev("end", t=2), 0)
        self.assertEqual(s.rows(0), [])

    def test_duplicate_copy_after_ack_is_ignored(self):
        # every event arrives twice (Wi-Fi + USB bridge): the late copy must not un-ack or restart the flash window
        s = Sessions(flash=300)
        s.apply(ev("done", t=7), 0)
        s.ack()
        self.assertFalse(s.apply(ev("done", t=7), 200))
        self.assertTrue(s.rows(250)[0]["acked"])
        self.assertIsNone(s.alert(250))
        self.assertIsNone(s.alert(400))  # window still counts from the first copy

    def test_distinct_event_in_same_millisecond_applies(self):
        s = Sessions()
        s.apply(ev("working", t=7), 0)
        self.assertTrue(s.apply(ev("blocked", t=7), 0))
        self.assertEqual(s.rows(0)[0]["state"], "blocked")

    def test_end_then_older_event_stays_removed(self):
        s = Sessions()
        s.apply(ev("done", t=1), 0)
        s.apply(ev("end", t=3), 0)
        self.assertFalse(s.apply(ev("done", t=2), 0))
        self.assertEqual(s.rows(0), [])
        self.assertIsNone(s.alert(0))

    def test_ack_then_clear_keeps_working(self):
        s = Sessions()
        s.apply(ev("working", id="live"), 0)
        s.apply(ev("done", id="fin"), 0)
        s.ack()
        s.clear()
        self.assertEqual([r["id"] for r in s.rows(0)], ["live"])

    def test_alert_quiet_after_flash_window(self):
        s = Sessions(flash=300)
        s.apply(ev("blocked"), 0)
        self.assertEqual(s.alert(300), "blocked")
        self.assertIsNone(s.alert(301))
        self.assertEqual(s.rows(301)[0]["state"], "blocked")  # row stays visible, just quiet

    def test_rows_hot_flag(self):
        s = Sessions(flash=300)
        s.apply(ev("blocked", id="acked"), 0)
        s.ack()
        s.apply(ev("done", id="d"), 0)
        s.apply(ev("working", id="w"), 0)
        s.apply(ev("blocked", id="old"), -400)
        hot = {r["id"]: r["hot"] for r in s.rows(10)}
        self.assertEqual(hot, {"acked": False, "d": True, "w": False, "old": False})

    def test_new_event_restarts_flash_window(self):
        s = Sessions(flash=300)
        s.apply(ev("done", t=1), 0)
        s.apply(ev("done", t=2), 400)
        self.assertEqual(s.alert(450), "done")

    def test_same_id_different_agents_are_separate_rows(self):
        s = Sessions()
        s.apply(ev("done", a="claude"), 0)
        s.apply(ev("done", a="codex"), 0)
        self.assertEqual(len(s.rows(0)), 2)

    def test_eviction_keeps_blocked(self):
        s = Sessions(max_rows=8)
        s.apply(ev("blocked", id="old"), 0)
        for i in range(7):
            s.apply(ev("working", id="w%d" % i), i + 1)
        s.apply(ev("done", id="new"), 100)
        ids = [r["id"] for r in s.rows(0)]
        self.assertEqual(len(ids), 8)
        self.assertIn("old", ids)
        self.assertNotIn("w0", ids)
        self.assertIn("new", ids)

    def test_expire_after_ttl(self):
        s = Sessions(ttl=43200)
        s.apply(ev("done"), 0)
        s.expire(43199)
        self.assertEqual(len(s.rows(0)), 1)
        s.expire(43201)
        self.assertEqual(s.rows(0), [])

    def test_clear_removes_acked_done_idle_keeps_unacked_blocked_and_working(self):
        s = Sessions()
        s.apply(ev("blocked", id="acked_blocked", t=1), 0)
        s.ack()
        s.apply(ev("blocked", id="blocked", t=1), 0)
        s.apply(ev("working", id="working", t=1), 0)
        s.apply(ev("done", id="done", t=1), 0)
        s.apply(ev("idle", id="idle", t=1), 0)
        s.clear()
        self.assertEqual([r["id"] for r in s.rows(0)], ["blocked", "working"])

    def test_rows_keep_first_appearance_order(self):
        s = Sessions()
        s.apply(ev("working", id="a", t=1), 0)
        s.apply(ev("working", id="b", t=1), 0)
        s.apply(ev("done", id="a", t=2), 5)
        self.assertEqual([r["id"] for r in s.rows(0)], ["a", "b"])
        self.assertEqual(
            set(s.rows(0)[0]), {"agent", "id", "project", "state", "acked", "hot"}
        )


if __name__ == "__main__":
    unittest.main()
