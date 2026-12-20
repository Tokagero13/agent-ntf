"""Copy the firmware to the board.

Usage: python deploy.py --ssid "MyWiFi" [--profile "MyWiFi 5G"] [--port COM5]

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
from netcfg import render  # noqa: E402
from winwifi import wifi_key  # noqa: E402

FILES = ("sessions.py", "netcfg.py", "lcd.py", "saver.py", "main.py")


def main():
    ap = argparse.ArgumentParser(description="Deploy AgentBoard firmware")
    ap.add_argument("--ssid", help="2.4 GHz network the board joins; replaces its saved networks "
                                   "(omit to keep them, e.g. networks added with bridge.py wifi)")
    ap.add_argument("--profile", help="saved Windows Wi-Fi profile holding the password (default: --ssid)")
    ap.add_argument("--port", default="COM5", help="board serial port")
    args = ap.parse_args()
    port = args.port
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
            sys.exit("deploy: mpremote failed (exit %d); is the USB bridge running? stop it first" % rc)
        print("deploy: done, board rebooting")
    finally:
        if os.path.exists(secret):
            os.remove(secret)
        os.rmdir(tmp)


if __name__ == "__main__":
    main()
