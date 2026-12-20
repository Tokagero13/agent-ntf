# Session table + event parsing. Pure Python: runs on MicroPython (board) and CPython (tests).

AGENTS = ("claude", "codex", "omp", "agy")
STATES = ("working", "blocked", "done", "idle", "end")
ALERTING = ("blocked", "done")


def _unquote(s):
    s = s.replace("+", " ")
    out = bytearray()
    i, n = 0, len(s)
    while i < n:
        c = s[i]
        if c == "%" and i + 3 <= n:
            try:
                out.append(int(s[i + 1:i + 3], 16))
                i += 3
                continue
            except ValueError:
                pass
        out.extend(c.encode())
        i += 1
    return bytes(out)


def _ascii(b, cap):
    # The board font is 8x8 ASCII: one '?' per non-ASCII character.
    r = []
    for x in b:
        if 32 <= x < 127:
            r.append(chr(x))
        elif x >= 0xC0 or x < 0x80:
            r.append("?")
        # 0x80-0xBF: UTF-8 continuation byte of a character already marked
        if len(r) >= cap:
            break
    return "".join(r)


def parse_event(path):
    q = {}
    for part in path.partition("?")[2].split("&"):
        k, _, v = part.partition("=")
        q[k] = _unquote(v)
    a = _ascii(q.get("a", b""), 8)
    s = _ascii(q.get("s", b""), 8)
    if a not in AGENTS or s not in STATES:
        return None
    try:
        t = int(_ascii(q.get("t", b""), 20))
    except ValueError:
        return None
    return {
        "a": a,
        "s": s,
        "id": _ascii(q.get("id", b""), 64) or a,
        "p": _ascii(q.get("p", b""), 14) or "?",
        "t": t,
    }


class Sessions:
    def __init__(self, max_rows=8, ttl=43200, flash=300):
        self.max_rows = max_rows
        self.ttl = ttl
        self.flash = flash  # an unattended alert flashes this long (s), then goes quiet
        self._s = {}
        self._n = 0

    def apply(self, ev, now):
        key = ev["a"] + ":" + ev["id"]
        r = self._s.get(key)
        if r is not None and (ev["t"] < r["t"] or (ev["t"], ev["s"], ev["p"]) == (r["t"], r["state"], r["project"])):
            return False  # older, or the second copy of the same event (sent over Wi-Fi and USB)
        if r is None:
            if len(self._s) >= self.max_rows:
                self._evict()
            self._n += 1
            r = self._s[key] = {"order": self._n}
        # "end" stays as a hidden tombstone so a late, older event cannot resurrect the row
        r["agent"] = ev["a"]
        r["id"] = ev["id"]
        r["project"] = ev["p"]
        r["state"] = ev["s"]
        r["t"] = ev["t"]
        r["seen"] = now
        r["acked"] = False
        return True

    def _evict(self):
        cands = [(r["state"] != "end", r["state"] == "blocked", r["seen"], k) for k, r in self._s.items()]
        del self._s[min(cands)[3]]

    def ack(self):
        for r in self._s.values():
            if r["state"] in ALERTING:
                r["acked"] = True

    def clear(self):
        for k in [k for k, r in self._s.items() if r["acked"] or r["state"] in ("done", "idle", "end")]:
            del self._s[k]

    def expire(self, now):
        for k in [k for k, r in self._s.items() if now - r["seen"] > self.ttl]:
            del self._s[k]

    def _hot(self, r, now):
        return r["state"] in ALERTING and not r["acked"] and now - r["seen"] <= self.flash

    def alert(self, now):
        live = [r["state"] for r in self._s.values() if self._hot(r, now)]
        if "blocked" in live:
            return "blocked"
        if "done" in live:
            return "done"
        return None

    def rows(self, now):
        vis = sorted((r for r in self._s.values() if r["state"] != "end"), key=lambda r: r["order"])
        return [{"agent": r["agent"], "id": r["id"], "project": r["project"], "state": r["state"],
                 "acked": r["acked"], "hot": self._hot(r, now)} for r in vis]
