"""Copy the firmware to the board.

Usage: python deploy.py --ssid "MyWiFi" [--profile "MyWiFi 5G"] [--port auto|COM5]

The board joins --ssid (2.4 GHz). The password is read from the saved Windows Wi-Fi profile --profile
(default: the SSID itself) and written only to a temp file that is deleted after upload. It is never printed.
"""
import argparse
import os
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path[:0] = [os.path.join(HERE, "pc"), os.path.join(HERE, "firmware")]
from bridge import start_installed, stop_running  # noqa: E402
from netcfg import render  # noqa: E402
from winwifi import wifi_key  # noqa: E402

FILES = ("sessions.py", "netcfg.py", "lcd.py", "saver.py", "main.py")


def main():
    ap = argparse.ArgumentParser(description="Deploy AgentBoard firmware")
    ap.add_argument("--ssid", help="2.4 GHz network the board joins; replaces its saved networks "
                                   "(omit to keep them, e.g. networks added with bridge.py wifi)")
    ap.add_argument("--profile", help="saved Windows Wi-Fi profile holding the password (default: --ssid)")
    ap.add_argument("--port", default="auto", help="board serial port (auto: the first USB serial device)")
    args = ap.parse_args()
    port = args.port
    bridge_was_running = stop_running(8765)  # the bridge holds the port; it comes back after the deploy
    if bridge_was_running:
        print("deploy: stopped the USB bridge")
    tmp = tempfile.mkdtemp()
    secret = os.path.join(tmp, "wifi_secret.py")
    try:
        cmd = ["uvx", "mpremote", "connect", port]
        if args.ssid:
            password = wifi_key(args.profile or args.ssid)
            if password is None:
                sys.exit("deploy: no saved Wi-Fi key for profile %r" % (args.profile or args.ssid))
            with open(secret, "w", encoding="utf-8") as f:
                f.write(render([(args.ssid, password)]))
            cmd += ["cp", secret, ":wifi_secret.py", "+"]
        for name in FILES:
            cmd += ["cp", os.path.join(HERE, "firmware", name), ":" + name, "+"]
        cmd += ["reset"]
        print("deploy: " + ("wifi_secret.py " if args.ssid else "") + " ".join(FILES) + " -> " + port)
        rc = subprocess.run(cmd, stdout=subprocess.DEVNULL).returncode
        if rc:
            sys.exit("deploy: mpremote failed (exit %d). Board busy (e.g. searching for Wi-Fi)? Run deploy again. "
                     "Still failing: is it plugged in, or is another serial tool open?" % rc)
        print("deploy: done, board rebooting")
    finally:
        if os.path.exists(secret):
            os.remove(secret)
        os.rmdir(tmp)
        if start_installed():
            print("deploy: restarted the USB bridge")
        elif bridge_was_running:
            print("deploy: the USB bridge was stopped; start it again with: uv run pc/bridge.py")


if __name__ == "__main__":
    main()
