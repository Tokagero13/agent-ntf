# AgentBoard: shows AI-agent sessions; flashes red (blocked on user) / green (turn done).
import asyncio
import json
import sys
import time

import neopixel
import network
import machine
from machine import Pin

import lcd
import netcfg
import saver
import wifi_secret
from sessions import Sessions, parse_event


class RGBPixel(neopixel.NeoPixel):
    ORDER = (0, 1, 2, 3)  # this board's LED takes RGB, not the library's default GRB (verified on hardware)


S = Sessions()
D = lcd.LCD()  # allocate the 110 KB framebuffer before Wi-Fi fragments the heap
NP = RGBPixel(Pin(8), 1)
BTN = Pin(9, Pin.IN, Pin.PULL_UP)
WLAN = network.WLAN(network.STA_IF)
NET = {"ip": None, "ssid": None}
# known networks, most recent first; older deploys wrote a single SSID/PASSWORD
NETS = list(wifi_secret.NETWORKS) if hasattr(wifi_secret, "NETWORKS") else [(wifi_secret.SSID, wifi_secret.PASSWORD)]
RECONNECT = asyncio.Event()  # set when the bridge delivers a new network
USB = {"seen": None}  # ticks_ms of the last line from the USB bridge

BLACK = lcd.rgb(0, 0, 0)
WHITE = lcd.rgb(255, 255, 255)
GREY = lcd.rgb(120, 120, 120)
RED = lcd.rgb(220, 0, 0)
DARK_RED = lcd.rgb(70, 0, 0)
GREEN = lcd.rgb(0, 190, 0)
DARK_GREEN = lcd.rgb(0, 60, 0)
TAG = {"claude": ("CLD", lcd.rgb(255, 140, 60)), "codex": ("CDX", lcd.rgb(90, 170, 255)),
       "omp": ("OMP", lcd.rgb(200, 120, 255)), "agy": ("AGY", lcd.rgb(80, 220, 200))}
WORD = {"working": "working", "blocked": "NEEDS YOU", "done": "DONE - your turn", "idle": "idle"}
ROW_H = 32
TOP = 34


def _visible():
    if len(NETS) < 2:
        return []  # nothing to choose between: skip the ~2 s blocking scan
    names = []
    try:
        for n in WLAN.scan():
            try:
                names.append(n[0].decode())
            except UnicodeError:
                pass
    except OSError:
        pass
    return names


async def wifi_task():
    network.hostname("agentboard")
    WLAN.active(True)
    WLAN.config(pm=WLAN.PM_NONE)  # power save adds ~600 ms to every request
    while True:
        if RECONNECT.is_set():
            RECONNECT.clear()
            WLAN.disconnect()
            await asyncio.sleep_ms(500)
        if not WLAN.isconnected():
            NET["ip"] = NET["ssid"] = None
            net = netcfg.pick(NETS, _visible())
            if net:
                try:
                    WLAN.connect(net[0], net[1])
                except OSError:
                    pass
                for _ in range(30):
                    if WLAN.isconnected():
                        break
                    await asyncio.sleep_ms(500)
        if WLAN.isconnected():
            NET["ip"], NET["ssid"] = WLAN.ipconfig("addr4")[0], WLAN.config("ssid")
        try:
            await asyncio.wait_for(RECONNECT.wait(), 5)  # re-check every 5 s, or at once for a new network
        except asyncio.TimeoutError:
            pass


def usb_line(line):
    # one command from pc/bridge.py; replies go back on the same cable
    if line.startswith("/e?"):
        ev = parse_event(line)
        if ev:
            S.apply(ev, time.time())
    elif line.startswith("WIFI "):
        net = netcfg.parse_wifi(line[5:])
        if net is None:
            print("ERR WIFI invalid ssid or password")
            return
        NETS[:] = netcfg.add_network(NETS, net[0], net[1])
        with open("wifi_secret.py", "w") as f:
            f.write(netcfg.render(NETS))
        print("OK WIFI", net[0])
        RECONNECT.set()
    elif line == "STATE":
        print("STATE", json.dumps({"rows": S.rows(time.time()), "ip": NET["ip"], "ssid": NET["ssid"]}))


async def usb_task():
    reader = asyncio.StreamReader(sys.stdin)
    while True:
        line = await reader.readline()
        try:
            line = (line.decode() if isinstance(line, bytes) else line).strip()
            USB["seen"] = time.ticks_ms()
            if len(line) < 1024:
                usb_line(line)
        except Exception as e:
            sys.print_exception(e)


def _respond(w, status, body=b""):
    w.write(("HTTP/1.0 %s\r\nContent-Type: application/json\r\nContent-Length: %d\r\nConnection: close\r\n\r\n"
             % (status, len(body))).encode() + body)


async def handle(r, w):
    try:
        buf = b""
        while b"\r\n" not in buf and len(buf) < 1024:  # request line only, capped at 1 KB
            chunk = await asyncio.wait_for(r.read(1024 - len(buf)), 3)
            if not chunk:
                break
            buf += chunk
        parts = buf.split(b"\r\n")[0].split(b" ")
        path = parts[1].decode() if len(parts) > 2 else ""
        if path == "/e" or path.startswith("/e?"):
            ev = parse_event(path)
            if ev is None:
                _respond(w, "400 Bad Request")
            else:
                S.apply(ev, time.time())
                _respond(w, "204 No Content")
        elif path == "/":
            _respond(w, "200 OK", json.dumps(S.rows(time.time())).encode())
        else:
            _respond(w, "404 Not Found")
        await w.drain()
    except Exception:
        pass  # malformed or slow client: drop it
    finally:
        try:
            w.close()
            await w.wait_closed()
        except Exception:
            pass


def footer():
    usb = USB["seen"] is not None and time.ticks_diff(time.ticks_ms(), USB["seen"]) < 12000  # bridge pings every 5 s
    ip = NET["ip"]
    text = (ip + " USB" if usb else ip) if ip else ("USB" if usb else "NO WIFI")
    D.fb.text(text, (lcd.W - 8 * len(text)) // 2, lcd.H - 16, GREY if ip or usb else RED)  # centred: rounded corners


def render(rows, alert, on):
    fb = D.fb
    fb.fill(BLACK)
    if not rows:
        saver.draw(fb, time.ticks_ms())
        footer()
        D.show()
        return
    D.text_big("AGENTS", 16, 8, WHITE, 2)
    fb.text(str(len(rows)), 150 - 8 * len(str(len(rows))), 12, GREY)
    fb.hline(0, TOP - 4, lcd.W, GREY)
    for i, r in enumerate(rows):
        y = TOP + i * ROW_H
        st = r["state"]
        if st in ("blocked", "done"):
            hot, dim = (RED, DARK_RED) if st == "blocked" else (GREEN, DARK_GREEN)
            fb.fill_rect(0, y, lcd.W, ROW_H - 2, hot if (on and r["hot"]) else dim)
        tag, tc = TAG[r["agent"]]
        fb.text(tag, 4, y + 5, tc if st not in ("blocked", "done") else WHITE)
        fb.text(r["project"], 36, y + 5, WHITE if st != "idle" else GREY)
        fb.text(WORD[st], 36, y + 17, GREY if st in ("idle", "working") else WHITE)
    if alert and on:
        c = RED if alert == "blocked" else GREEN
        for k in range(4):
            D.round_rect(k, k, lcd.W - 2 * k, lcd.H - 2 * k, lcd.R - k, c)
    footer()
    D.show()


def led(alert, on):
    # blinks in step with the screen border
    NP[0] = (0, 0, 0) if alert is None or not on else (200, 0, 0) if alert == "blocked" else (0, 200, 0)
    NP.write()


async def ui_task():
    tick = 0
    while True:
        delay = 250
        try:
            now = time.time()
            S.expire(now)
            rows = S.rows(now)
            alert = S.alert(now)
            on = tick % 2 == 0
            render(rows, alert, on)
            led(alert, on)
            if not rows:
                delay = 60  # screensaver animates at ~10 fps; the alert list blinks at 2 Hz
        except Exception as e:
            sys.print_exception(e)
        tick += 1
        await asyncio.sleep_ms(delay)


async def button_task():
    while True:
        if BTN.value() == 0:
            t0 = time.ticks_ms()
            while BTN.value() == 0:
                await asyncio.sleep_ms(20)
            held = time.ticks_diff(time.ticks_ms(), t0)
            if held >= 1500:
                S.clear()
            elif held >= 30:
                S.ack()
        await asyncio.sleep_ms(20)


async def main():
    await asyncio.start_server(handle, "0.0.0.0", 80)
    await asyncio.gather(wifi_task(), usb_task(), ui_task(), button_task())


try:
    asyncio.run(main())
except Exception as e:  # a task died: reboot rather than freeze with the LED stuck
    sys.print_exception(e)
    time.sleep(2)
    machine.reset()
