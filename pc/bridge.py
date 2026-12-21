# /// script
# requires-python = ">=3.10"
# dependencies = ["pyserial"]
# ///
"""AgentBoard USB bridge: delivers events to the board over its USB cable.

  uv run pc/bridge.py [--port auto|COM5] [--listen 8765]    run it here (deploy.py stops and restarts it itself)
  uv run pc/bridge.py install | uninstall                    start it at every Windows sign-in, no console window
  uv run pc/bridge.py wifi --ssid NAME [--profile PROFILE]   give the board a new Wi-Fi network (bridge must be running)

HTTP API, 127.0.0.1 only:  GET /e?...  (same as the board) -> 204 | GET / -> board state |
                           POST /wifi {"ssid","password"} | POST /quit (frees the serial port)
"""
import argparse
import http.server
import json
import os
import queue
import shutil
import socket
import subprocess
import sys
import threading
import time
import urllib.request

REPLY_PREFIXES = ("OK ", "ERR ", "STATE ")
BOARD_USB_ID = (0x303A, 0x1001)  # Espressif USB-Serial/JTAG
STARTUP_LINK = os.path.join(os.environ.get("APPDATA", ""), r"Microsoft\Windows\Start Menu\Programs\Startup",
                            "AgentBoard Bridge.lnk")


def log(msg):
    print(time.strftime("%H:%M:%S ") + msg, file=sys.stderr, flush=True)


class Link:
    """The serial port to the board: command lines out, reply lines (OK/ERR/STATE) back."""

    def __init__(self):
        self._port = None
        self.released = False
        self._write = threading.Lock()
        self._asking = threading.Lock()  # one question at a time, so answers cannot cross
        self._replies = queue.Queue()

    def attach(self, port):
        with self._write:
            if self.released:
                return False
            self._port = port
            return True

    def detach(self):
        self._port = None

    def release(self):
        """Close the port for good, never mid-write: another program is about to open it."""
        with self._write:
            self.released = True
            port, self._port = self._port, None
            if port is not None:
                port.cancel_read()  # wakes serve_serial's readline
                port.close()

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
            if self.path not in ("/wifi", "/quit"):
                return self._reply(404)
            if self.headers.get("Origin"):  # a web page in your browser, not a local tool
                return self._reply(403, {"ok": False, "error": "browser requests not allowed"})
            if not (self.headers.get("Content-Type") or "").startswith("application/json"):
                # cross-site pages can only send form/text bodies without a CORS preflight, which we never answer
                return self._reply(415, {"ok": False, "error": "Content-Type must be application/json"})
            if self.path == "/quit":
                log("stopping: asked by a local tool")
                self._reply(200, {"ok": True})

                def stop():
                    link.release()
                    self.server.shutdown()
                    self.server.server_close()  # stop_running() watches for the listening socket to go away

                return threading.Thread(target=stop, daemon=True).start()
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

    class Server(http.server.ThreadingHTTPServer):
        # on Windows SO_REUSEADDR lets a second bridge share the port, and /quit would stop only one of them
        allow_reuse_address = allow_reuse_port = False

    srv = Server(("127.0.0.1", port), Handler)
    bound = srv.server_address[1]
    srv.local_hosts = {"127.0.0.1:%d" % bound, "localhost:%d" % bound}
    return srv


def pick_port(ports):
    """Serial device name of the plugged-in board, found by its USB ID, or None."""
    for p in ports:
        if (p.vid, p.pid) == BOARD_USB_ID:
            return p.device
    return None


def stop_running(listen):
    """Ask a bridge on this PC to quit and wait until it is gone. False if none was running."""
    req = urllib.request.Request("http://127.0.0.1:%d/quit" % listen, data=b"{}",
                                 headers={"Content-Type": "application/json"})
    try:
        urllib.request.urlopen(req, timeout=3).close()
    except OSError:
        return False
    for _ in range(50):
        try:
            socket.create_connection(("127.0.0.1", listen), 0.2).close()
        except OSError:
            return True
        time.sleep(0.1)
    return True


def serve_serial(link, portname):
    import serial  # only the running bridge needs pyserial
    from serial.tools import list_ports

    while not link.released:
        name = pick_port(list_ports.comports()) if portname == "auto" else portname
        try:
            if name is None:
                raise OSError("board not plugged in")
            with serial.Serial(name, 115200, timeout=1) as ser:
                if not link.attach(ser):
                    return
                log("board connected on %s" % name)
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
    if args.log:  # started at sign-in with no console: keep the log in a file
        os.makedirs(os.path.dirname(args.log), exist_ok=True)
        sys.stderr = open(args.log, "w", encoding="utf-8")
    link = Link()
    threading.Thread(target=serve_serial, args=(link, args.port), daemon=True).start()
    threading.Thread(target=heartbeat, args=(link,), daemon=True).start()
    srv = make_server(link, args.listen)
    log("bridge on http://127.0.0.1:%d -> %s (Ctrl+C to stop)" % (args.listen, args.port))
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass


def start_installed():
    """Open the Startup shortcut the way Windows does at sign-in. False if the bridge isn't installed."""
    if not os.path.exists(STARTUP_LINK):
        return False
    os.startfile(STARTUP_LINK)
    return True


def run_install():
    uvw = shutil.which("uvw")
    if not uvw:
        print("install: uvw not found (it ships with uv for Windows)", file=sys.stderr)
        return 1
    logfile = os.path.join(os.environ["LOCALAPPDATA"], "agentboard", "bridge.log")
    # a Startup-folder shortcut: no admin, and target/arguments are stored apart (a Run key caps the command at 260)
    script = ("$s = (New-Object -ComObject WScript.Shell).CreateShortcut($env:AB_LINK); $s.TargetPath = $env:AB_TARGET;"
              " $s.Arguments = $env:AB_ARGS; $s.WorkingDirectory = $env:AB_DIR; $s.Save()")
    env = dict(os.environ, AB_LINK=STARTUP_LINK, AB_TARGET=uvw, AB_DIR=os.path.dirname(os.path.abspath(__file__)),
               AB_ARGS='run --gui-script "%s" --log "%s"' % (os.path.abspath(__file__), logfile))
    if subprocess.run(["powershell", "-NoProfile", "-Command", script], env=env).returncode:
        print("install: could not create %s" % STARTUP_LINK, file=sys.stderr)
        return 1
    stop_running(8765)  # a bridge started by hand would hold the port
    start_installed()
    print("installed: the bridge starts at every sign-in and is starting now (log: %s)" % logfile)
    return 0


def run_uninstall():
    if os.path.exists(STARTUP_LINK):
        os.remove(STARTUP_LINK)
    print("uninstalled: no longer starts at sign-in" + ("; stopped the running bridge" if stop_running(8765) else ""))
    return 0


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
    if argv[:1] == ["install"]:
        return run_install()
    if argv[:1] == ["uninstall"]:
        return run_uninstall()
    if argv[:1] == ["wifi"]:
        ap = argparse.ArgumentParser(prog="bridge.py wifi", description="Send a Wi-Fi network to the board")
        ap.add_argument("--ssid", required=True, help="2.4 GHz network for the board")
        ap.add_argument("--profile", help="saved Windows Wi-Fi profile with the password (default: --ssid)")
        ap.add_argument("--prompt", action="store_true", help="type the password instead of reading a profile")
        ap.add_argument("--listen", type=int, default=8765, help="bridge port")
        return run_wifi(ap.parse_args(argv[1:]))
    ap = argparse.ArgumentParser(prog="bridge.py", description="AgentBoard USB bridge")
    ap.add_argument("--port", default="auto", help="board serial port (auto: find the board by its USB ID)")
    ap.add_argument("--listen", type=int, default=8765, help="local HTTP port")
    ap.add_argument("--log", help="write the log to this file instead of the console")
    return run_bridge(ap.parse_args(argv))


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
