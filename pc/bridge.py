# /// script
# requires-python = ">=3.10"
# dependencies = ["pyserial"]
# ///
"""AgentBoard USB bridge: delivers events to the board over its USB cable.

  uv run pc/bridge.py [--port COM5] [--listen 8765]         keep it running (stop it before deploy.py: both need the port)
  uv run pc/bridge.py wifi --ssid NAME [--profile PROFILE]   give the board a new Wi-Fi network (bridge must be running)

HTTP API, 127.0.0.1 only:  GET /e?...  (same as the board) -> 204 | GET / -> board state | POST /wifi {"ssid","password"}
"""
import argparse
import http.server
import json
import os
import queue
import sys
import threading
import time

REPLY_PREFIXES = ("OK ", "ERR ", "STATE ")


def log(msg):
    print(time.strftime("%H:%M:%S ") + msg, file=sys.stderr, flush=True)


class Link:
    """The serial port to the board: command lines out, reply lines (OK/ERR/STATE) back."""

    def __init__(self):
        self._port = None
        self._write = threading.Lock()
        self._asking = threading.Lock()  # one question at a time, so answers cannot cross
        self._replies = queue.Queue()

    def attach(self, port):
        self._port = port

    def detach(self):
        self._port = None

    @property
    def up(self):
        return self._port is not None

    def send(self, line):
        port = self._port
        if port is None:
            return False
        try:
            with self._write:
                port.write(line.encode() + b"\n")
            return True
        except Exception:
            return False

    def feed(self, raw):
        line = raw.decode("utf-8", "replace").strip()
        if line.startswith(REPLY_PREFIXES):  # everything else is board noise (tracebacks, prints)
            self._replies.put(line)

    def ask(self, line, prefixes, timeout):
        with self._asking:
            while not self._replies.empty():
                self._replies.get_nowait()  # drop stale answers
            if not self.send(line):
                return None
            end = time.monotonic() + timeout
            while True:
                left = end - time.monotonic()
                if left <= 0:
                    return None
                try:
                    reply = self._replies.get(timeout=left)
                except queue.Empty:
                    return None
                if reply.startswith(prefixes):
                    return reply


def make_server(link, port, timeout=3.0):
    class Handler(http.server.BaseHTTPRequestHandler):
        def _reply(self, code, body=None):
            data = json.dumps(body).encode() if body is not None else b""
            self.send_response(code)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def _local(self):
            # binding to 127.0.0.1 is not enough: DNS rebinding reaches it under a foreign Host name
            if (self.headers.get("Host") or "").lower() in self.server.local_hosts:
                return True
            self._reply(403, {"error": "local requests only"})
            return False

        def do_GET(self):
            if not self._local():
                return
            if self.path.startswith("/e?") and len(self.path) < 1024:
                return self._reply(204 if link.send(self.path) else 503)
            if self.path == "/":
                if not link.up:
                    return self._reply(503, {"error": "board not connected"})
                reply = link.ask("STATE", ("STATE ",), timeout)
                if reply is None:
                    return self._reply(504, {"error": "board did not answer"})
                try:
                    return self._reply(200, json.loads(reply[6:]))
                except ValueError:
                    return self._reply(502, {"error": "bad state from board"})
            self._reply(404)

        def do_POST(self):
            # read the body before any reply: closing with unread data resets the connection instead of answering
            raw = self.rfile.read(min(int(self.headers.get("Content-Length") or 0), 65536))
            if not self._local():
                return
            if self.path != "/wifi":
                return self._reply(404)
            if self.headers.get("Origin"):  # a web page in your browser, not a local tool
                return self._reply(403, {"ok": False, "error": "browser requests not allowed"})
            if not (self.headers.get("Content-Type") or "").startswith("application/json"):
                # cross-site pages can only send form/text bodies without a CORS preflight, which we never answer
                return self._reply(415, {"ok": False, "error": "Content-Type must be application/json"})
            try:
                if len(raw) > 1024:
                    raise ValueError
                body = json.loads(raw)
                ssid, password = body["ssid"], body.get("password", "")
                if not isinstance(ssid, str) or not isinstance(password, str):
                    raise ValueError
            except Exception:
                return self._reply(400, {"ok": False, "error": 'expected {"ssid": str, "password": str}'})
            if not link.up:
                return self._reply(503, {"ok": False, "error": "board not connected"})
            reply = link.ask("WIFI " + json.dumps({"ssid": ssid, "password": password}), ("OK WIFI", "ERR WIFI"), timeout)
            if reply is None:
                return self._reply(504, {"ok": False, "error": "board did not answer"})
            ok = reply.startswith("OK")
            log("wifi: board %s network %r" % ("saved" if ok else "rejected", ssid))  # never the password
            self._reply(200 if ok else 400, {"ok": ok, "board": reply})

        def log_message(self, *args):
            pass

    srv = http.server.ThreadingHTTPServer(("127.0.0.1", port), Handler)
    bound = srv.server_address[1]
    srv.local_hosts = {"127.0.0.1:%d" % bound, "localhost:%d" % bound}
    return srv


def serve_serial(link, portname):
    import serial  # only the running bridge needs pyserial

    while True:
        try:
            with serial.Serial(portname, 115200, timeout=1) as ser:
                link.attach(ser)
                log("board connected on %s" % portname)
                while True:
                    raw = ser.readline()
                    if raw:
                        link.feed(raw)
        except Exception as e:  # unplugged, board rebooting, port in use
            if link.up:
                log("board link lost (%s), retrying" % type(e).__name__)
            link.detach()
            time.sleep(2)


def heartbeat(link):
    while True:
        link.send("PING")  # the board shows "USB" while these keep arriving
        time.sleep(5)


def run_bridge(args):
    link = Link()
    threading.Thread(target=serve_serial, args=(link, args.port), daemon=True).start()
    threading.Thread(target=heartbeat, args=(link,), daemon=True).start()
    srv = make_server(link, args.listen)
    log("bridge on http://127.0.0.1:%d -> %s (Ctrl+C to stop)" % (args.listen, args.port))
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass


def run_wifi(args):
    import getpass
    import urllib.error
    import urllib.request

    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
    from winwifi import wifi_key

    password = None if args.prompt else wifi_key(args.profile or args.ssid)
    if password is None:
        password = getpass.getpass("Password for %r (empty for an open network): " % args.ssid)
    req = urllib.request.Request("http://127.0.0.1:%d/wifi" % args.listen,
                                 data=json.dumps({"ssid": args.ssid, "password": password}).encode(),
                                 headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=10) as r:
            print("board saved %r and is reconnecting" % args.ssid)
            return 0
    except urllib.error.HTTPError as e:
        print("failed: %s" % (json.loads(e.read() or b"{}").get("error") or "HTTP %d" % e.code), file=sys.stderr)
    except OSError:
        print("failed: bridge not running (start: uv run pc/bridge.py)", file=sys.stderr)
    return 1


def main(argv):
    if argv[:1] == ["wifi"]:
        ap = argparse.ArgumentParser(prog="bridge.py wifi", description="Send a Wi-Fi network to the board")
        ap.add_argument("--ssid", required=True, help="2.4 GHz network for the board")
        ap.add_argument("--profile", help="saved Windows Wi-Fi profile with the password (default: --ssid)")
        ap.add_argument("--prompt", action="store_true", help="type the password instead of reading a profile")
        ap.add_argument("--listen", type=int, default=8765, help="bridge port")
        return run_wifi(ap.parse_args(argv[1:]))
    ap = argparse.ArgumentParser(prog="bridge.py", description="AgentBoard USB bridge")
    ap.add_argument("--port", default="COM5", help="board serial port")
    ap.add_argument("--listen", type=int, default=8765, help="local HTTP port")
    return run_bridge(ap.parse_args(argv))


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
