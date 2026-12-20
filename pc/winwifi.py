"""Read the password of a saved Windows Wi-Fi profile (netsh). Callers must never print it."""
import re
import subprocess


def wifi_key(profile):
    out = subprocess.run(["netsh", "wlan", "show", "profile", "name=" + profile, "key=clear"],
                         capture_output=True).stdout.decode("oem", "replace")
    m = re.search(r"Key Content\s*:\s*(.+)", out)
    return m.group(1).strip() if m else None
