"""Agent hook -> AgentBoard.

Usage (hook JSON on stdin):  python.exe -I notify.py <claude|codex|agy> <working|blocked|done|idle|end>
Never prints, always exits 0; the HTTP call runs in a detached child so the agent never waits on the network.
"""
import time

T0 = int(time.time() * 1000)  # stamped before the other imports: two hooks fired ms apart must keep their order

import io  # noqa: E402
import json  # noqa: E402
import os  # noqa: E402
import re  # noqa: E402
import subprocess  # noqa: E402
import sys  # noqa: E402
from urllib.parse import urlencode, urlsplit, urlunsplit  # noqa: E402

BASE = "http://agentboard.local"
BRIDGE = "http://127.0.0.1:8765"  # pc/bridge.py: forwards events over the USB cable
_DETACH = (
    getattr(subprocess, "DETACHED_PROCESS", 0)
    | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
    | getattr(subprocess, "CREATE_NO_WINDOW", 0)
)


def _basename(path):
    return re.split(r"[\\/]+", path.rstrip("\\/"))[-1]


def build_url(agent, state, payload, now_ms, base=BASE):
    # agy fires Stop for cancels/errors too; only a normal end of turn is "done"
    if agent == "agy" and state == "done" and payload.get("terminationReason", "NO_TOOL_CALL") != "NO_TOOL_CALL":
        return None
    params = {"a": agent, "s": state, "id": payload.get("session_id") or payload.get("conversationId") or agent}
    project = _basename(payload.get("cwd") or (payload.get("workspacePaths") or [""])[0] or "")
    if payload.get("agent_id"):  # Claude subagent: own row, so its events never clear a sibling's prompt
        params["id"] += "/" + payload["agent_id"]
        project += "/" + (payload.get("agent_type") or "sub")
    if project:
        params["p"] = project
    params["t"] = now_ms
    return base.rstrip("/") + "/e?" + urlencode(params)


def ipv4_url(url):
    # agentboard.local answers mDNS A queries only: a dual-stack lookup waits ~2.7 s for an AAAA reply that never comes
    import socket  # only the detached sender pays for network imports

    p = urlsplit(url)
    ip = socket.gethostbyname(p.hostname)
    return urlunsplit(p._replace(netloc=ip + (":%d" % p.port if p.port else "")))


def targets(env):
    # Wi-Fi and USB bridge both get every event; the board drops the duplicate (same timestamp)
    bridge = env.get("AGENTBOARD_BRIDGE", BRIDGE)
    return ([bridge] if bridge else []) + [env.get("AGENTBOARD_URL", BASE)]


def send(*urls):
    # in parallel: a dead path (closed localhost port fails only after ~2 s on Windows) must not delay the other
    import threading
    import urllib.request

    def one(url):
        try:
            urllib.request.urlopen(ipv4_url(url), timeout=3).close()
        except Exception:
            pass  # that path is down: nothing to do

    workers = [threading.Thread(target=one, args=(u,)) for u in urls]
    for w in workers:
        w.start()
    for w in workers:
        w.join()


def main(argv, stdin):
    try:
        if argv[:1] == ["--send"]:
            send(*argv[1:])
            return 0
        agent, state = argv[0], argv[1]
        try:
            payload = json.loads(stdin.read() or "{}")
        except ValueError:
            payload = {}
        if not isinstance(payload, dict):
            payload = {}
        urls = [build_url(agent, state, payload, T0, base) for base in targets(os.environ)]
        if urls[0]:
            subprocess.Popen(
                [sys.executable, "-I", os.path.abspath(__file__), "--send"] + urls,
                creationflags=_DETACH,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                close_fds=True,
            )
    except Exception:
        pass  # a notifier must never break or slow the agent
    return 0


if __name__ == "__main__":
    stdin = io.TextIOWrapper(sys.stdin.buffer, encoding="utf-8", errors="replace") if sys.stdin else io.StringIO()
    sys.exit(main(sys.argv[1:], stdin))
