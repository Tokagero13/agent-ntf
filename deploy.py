"""Copy the firmware to the board.

Usage: python deploy.py --ssid "MyWiFi" [--profile "MyWiFi 5G"] [--port COM5]

The board joins --ssid (2.4 GHz). The password is read from the saved Windows Wi-Fi profile --profile
(default: the SSID itself) and written only to a temp file that is deleted after upload. It is never printed.
"""
import argparse
import os
import re
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
FILES = ("sessions.py", "lcd.py", "saver.py", "main.py")


def wifi_key(profile):
    out = subprocess.run(["netsh", "wlan", "show", "profile", "name=" + profile, "key=clear"],
                         capture_output=True).stdout.decode("oem", "replace")
    m = re.search(r"Key Content\s*:\s*(.+)", out)
    if not m:
        sys.exit("deploy: no saved Wi-Fi key for profile %r" % profile)
    return m.group(1).strip()


def main():
    ap = argparse.ArgumentParser(description="Deploy AgentBoard firmware")
    ap.add_argument("--ssid", required=True, help="2.4 GHz network the board joins")
    ap.add_argument("--profile", help="saved Windows Wi-Fi profile holding the password (default: --ssid)")
    ap.add_argument("--port", default="COM5", help="board serial port")
    args = ap.parse_args()
    port = args.port
    tmp = tempfile.mkdtemp()
    secret = os.path.join(tmp, "wifi_secret.py")
    try:
        with open(secret, "w", encoding="utf-8") as f:
            f.write("SSID = %r\nPASSWORD = %r\n" % (args.ssid, wifi_key(args.profile or args.ssid)))
        cmd = ["uvx", "mpremote", "connect", port, "cp", secret, ":wifi_secret.py"]
        for name in FILES:
            cmd += ["+", "cp", os.path.join(HERE, "firmware", name), ":" + name]
        cmd += ["+", "reset"]
        print("deploy: wifi_secret.py " + " ".join(FILES) + " -> " + port)
        rc = subprocess.run(cmd, stdout=subprocess.DEVNULL).returncode
        if rc:
            sys.exit("deploy: mpremote failed (exit %d)" % rc)
        print("deploy: done, board rebooting")
    finally:
        if os.path.exists(secret):
            os.remove(secret)
        os.rmdir(tmp)


if __name__ == "__main__":
    main()
