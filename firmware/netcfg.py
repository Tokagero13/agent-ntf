# Known Wi-Fi networks. Pure Python: runs on MicroPython (board) and CPython (tests).
import json

MAX_NETWORKS = 5


def add_network(nets, ssid, password):
    # most recent first; re-adding a network updates its password
    return ([(ssid, password)] + [n for n in nets if n[0] != ssid])[:MAX_NETWORKS]


def pick(nets, visible):
    for n in nets:
        if n[0] in visible:
            return n
    return nets[0] if nets else None  # nothing seen (hidden SSID, missed scan): try the latest anyway


def render(nets):
    return "NETWORKS = %r\n" % (list(nets),)


def parse_wifi(text):
    # payload of a "WIFI {...}" line from the USB bridge; WPA2 passwords are 8-63 chars, open networks use ""
    try:
        d = json.loads(text)
    except ValueError:
        return None
    if not isinstance(d, dict):
        return None
    ssid, pw = d.get("ssid"), d.get("password", "")
    if not isinstance(ssid, str) or not isinstance(pw, str):
        return None
    if not 1 <= len(ssid.encode()) <= 32 or not (pw == "" or 8 <= len(pw) <= 63):
        return None
    return (ssid, pw)
