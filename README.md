# agent-ntf

**A desk light for your AI coding agents.** A small ESP32-C6 board with a 1.47" screen lists every running
Claude Code, Codex, omp and Antigravity session, and flashes when one of them needs you, so you can stop
checking terminals.

<p align="center">
  <img src="docs/img/alert-red.png" width="220" alt="A session is blocked waiting for you: its row and the screen border flash red">
  &nbsp;&nbsp;
  <img src="docs/img/alert-green.png" width="220" alt="A session finished its turn: its row and the screen border flash green">
  &nbsp;&nbsp;
  <img src="docs/img/saver-dvd.png" width="220" alt="Screensaver: Clawd bouncing around like the DVD logo">
</p>
<p align="center"><sub>Real frames captured from the board's display memory.</sub></p>

| Light | Meaning | Clears when |
|---|---|---|
| 🔴 **Red** flashing | A session is **blocked on you**: permission/approval prompt, or the agent asked you a question | you approve or answer |
| 🟢 **Green** flashing | A session **finished its turn** and waits for your next message | you send a message |
| — | Unattended alerts stop flashing after **5 minutes**; the row stays tinted until the session moves on | |

The row, a border around the screen and the board's RGB LED flash together. With no sessions running,
the screen shows Clawd, the Claude Code mascot.

## How it works

```mermaid
flowchart LR
  subgraph PC
    CC[Claude Code] -- hooks --> N[pc/notify.py]
    CX[Codex] -- hooks --> N
    AG[Antigravity agy] -- hooks --> N
    OMP[omp] -- extension --> E[omp/index.ts]
  end
  N -- "Wi-Fi: GET /e?a=…&s=…" --> B[(ESP32-C6 board<br/>agentboard.local)]
  E -- Wi-Fi --> B
  N -- localhost --> BR[pc/bridge.py]
  E -- localhost --> BR
  BR -- USB cable --> B
  B --> L[LCD rows + border]
  B --> R[RGB LED]
```

- Each agent's hook system calls `pc/notify.py <agent> <state>` with the hook's JSON on stdin. The notifier
  extracts the session id and project folder, hands the HTTP request to a **detached** process and exits in
  ~40 ms, so an agent never waits on the network, even when the board is off.
- The board runs MicroPython: an asyncio web server on port 80, a session table (max 8 rows), and a renderer
  at 4 Hz (10 fps for the screensaver).
- Every event goes out **two ways at once**: over Wi-Fi straight to the board, and to the optional USB bridge on
  `127.0.0.1:8765`, which writes it to the board over its USB cable. Whichever path is up delivers it.
- Events carry the PC's timestamp; the board drops anything older than what it already has for that session,
  so the duplicate from the second path, or out-of-order delivery, can't resurrect a stale state.

## Hardware

[Waveshare ESP32-C6-LCD-1.47](https://www.waveshare.com/wiki/ESP32-C6-LCD-1.47): ESP32-C6 (Wi-Fi 6 2.4 GHz,
BLE 5, 802.15.4), 8 MB flash, ST7789 172×320 IPS with rounded corners, WS2812 RGB LED, microSD, BOOT button.
No soldering, just a USB-C cable.

| Part | GPIO |
|---|---|
| LCD (SPI) | SCK 7, MOSI 6, CS 14, DC 15, RST 21, backlight 22 (column offset 34) |
| RGB LED | 8 (this unit wants **RGB** byte order, not the usual GRB) |
| BOOT button | 9 |
| microSD CS | 4 (held high; shares the LCD's SPI bus) |

## Setup

### 1. Flash MicroPython
```
uvx esptool --port COM5 erase-flash
uvx esptool --port COM5 write-flash 0 ESP32_GENERIC_C6-<date>-v1.29.0.bin
```
Firmware: <https://micropython.org/download/ESP32_GENERIC_C6/>. Back up the factory image first if you want it
back later: `uvx esptool --port COM5 read-flash 0 ALL factory.bin`.

### 2. Deploy the board firmware
```
python deploy.py --ssid "MyWiFi" [--profile "MyWiFi 5G"] [--port COM5]
```
The board joins `--ssid` (2.4 GHz only). The password is read from the saved Windows Wi-Fi profile `--profile`
(default: the SSID), written to a temp file, uploaded as `wifi_secret.py` and deleted. It is never printed or
committed. After a reboot the board answers at `http://agentboard.local` (`GET /` lists sessions as JSON) and
shows its IP at the bottom of the screen.

Later deploys can drop `--ssid`: then only the code is updated and the board keeps the networks it knows.
Passing `--ssid` replaces that list with one network.

### 3. Hook up your agents
Use the **full path** of a CPython 3 interpreter: on Windows the `python` alias adds ~150 ms to every hook.
Below, `<python.exe>` is that path and `<repo>` is this checkout.

<details>
<summary><b>Claude Code</b>: merge into <code>~/.claude/settings.json</code> → <code>hooks</code></summary>

```json
{
  "UserPromptSubmit": [{ "hooks": [{ "type": "command", "command": "<python.exe> -I <repo>/pc/notify.py claude working", "async": true, "timeout": 5 }] }],
  "PostToolUse":      [{ "hooks": [{ "type": "command", "command": "<python.exe> -I <repo>/pc/notify.py claude working", "async": true, "timeout": 5 }] }],
  "PermissionRequest":[{ "hooks": [{ "type": "command", "command": "<python.exe> -I <repo>/pc/notify.py claude blocked", "async": true, "timeout": 5 }] }],
  "PreToolUse":       [{ "matcher": "AskUserQuestion", "hooks": [{ "type": "command", "command": "<python.exe> -I <repo>/pc/notify.py claude blocked", "async": true, "timeout": 5 }] }],
  "Stop":             [{ "hooks": [{ "type": "command", "command": "<python.exe> -I <repo>/pc/notify.py claude done", "async": true, "timeout": 5 }] }],
  "Interrupt":        [{ "hooks": [{ "type": "command", "command": "<python.exe> -I <repo>/pc/notify.py claude idle", "async": true, "timeout": 5 }] }],
  "SubagentStop":     [{ "hooks": [{ "type": "command", "command": "<python.exe> -I <repo>/pc/notify.py claude end", "async": true, "timeout": 5 }] }],
  "SessionEnd":       [{ "hooks": [{ "type": "command", "command": "<python.exe> -I <repo>/pc/notify.py claude end", "async": false, "timeout": 5 }] }]
}
```
Append to existing event arrays instead of replacing them. Subagents get their own row (`<session>/<agent_id>`).
</details>

<details>
<summary><b>Codex</b>: <code>~/.codex/hooks.json</code>, then trust them once with <code>/hooks</code></summary>

```json
{
  "hooks": {
    "UserPromptSubmit": [{ "hooks": [{ "type": "command", "command": "<python.exe> -I <repo>/pc/notify.py codex working", "async": true, "timeout": 3 }] }],
    "PostToolUse":      [{ "hooks": [{ "type": "command", "command": "<python.exe> -I <repo>/pc/notify.py codex working", "async": true, "timeout": 3 }] }],
    "PermissionRequest":[{ "hooks": [{ "type": "command", "command": "<python.exe> -I <repo>/pc/notify.py codex blocked", "async": true, "timeout": 3 }] }],
    "Stop":             [{ "hooks": [{ "type": "command", "command": "<python.exe> -I <repo>/pc/notify.py codex done", "async": true, "timeout": 3 }] }],
    "Interrupt":        [{ "hooks": [{ "type": "command", "command": "<python.exe> -I <repo>/pc/notify.py codex idle", "async": false, "timeout": 3 }] }],
    "SessionEnd":       [{ "hooks": [{ "type": "command", "command": "<python.exe> -I <repo>/pc/notify.py codex end", "async": false, "timeout": 3 }] }]
  }
}
```
Codex skips new or changed hooks until you approve them in the `/hooks` screen.
</details>

<details>
<summary><b>Antigravity (agy)</b>: <code>~/.gemini/config/hooks.json</code></summary>

```json
{
  "agentboard": {
    "enabled": true,
    "PreInvocation": [{ "type": "command", "command": "<python.exe> -I <repo>/pc/notify.py agy working", "timeout": 5 }],
    "PostToolUse":   [{ "matcher": ".*", "hooks": [{ "type": "command", "command": "<python.exe> -I <repo>/pc/notify.py agy working", "timeout": 5 }] }],
    "PreToolUse":    [{ "matcher": "ask_question", "hooks": [{ "type": "command", "command": "<python.exe> -I <repo>/pc/notify.py agy blocked", "timeout": 5 }] }],
    "Stop":          [{ "type": "command", "command": "<python.exe> -I <repo>/pc/notify.py agy done", "timeout": 5 }]
  }
}
```
Non-tool events (`PreInvocation`, `Stop`) use the flat entry form; a nested `hooks` array is silently ignored there.
</details>

<details>
<summary><b>omp</b>: copy the extension</summary>

```
mkdir ~/.omp/agent/extensions/agentboard
cp omp/index.ts ~/.omp/agent/extensions/agentboard/index.ts
```
Covers prompts, `ask` questions, tool approvals (tracked per `approvalId`), end of turn, `/new`/`/resume` and exit.
</details>

Set `AGENTBOARD_URL` (e.g. `http://192.168.1.42`) to point the hooks at another board address, and
`AGENTBOARD_BRIDGE` to move the bridge address (empty disables it), e.g. for a local capture server while testing.

### 4. Optional: wired mode (USB bridge)
When the board is plugged into your PC, it can get events over the cable, which helps when there's no 2.4 GHz
Wi-Fi, or when the router doesn't let devices talk to each other (common on guest and some ISP routers).
```
uv run pc/bridge.py install
```
That's it: the bridge now starts at every Windows sign-in, without a console window and without admin rights
([uv](https://docs.astral.sh/uv/) fetches `pyserial` on first run), and it starts right away. While the board is
unplugged it just waits; plug the board in (any USB socket, it's found by its USB ID) and it connects within about
2 s. The footer shows `USB` while the link is alive (e.g. `192.168.1.42 USB`, or just `USB` without Wi-Fi).
The bridge listens on `127.0.0.1:8765` only, and the hooks already send there too. `deploy.py` stops it for the
flash and restarts it after. Log: `%LOCALAPPDATA%\agentboard\bridge.log`.
`uv run pc/bridge.py uninstall` stops it and removes it from sign-in; `uv run pc/bridge.py [--port COM5]` runs it
in a terminal instead.

### 5. Change Wi-Fi network
With the bridge running and the board plugged in:
```
uv run pc/bridge.py wifi --ssid "Office" [--profile "Office 5G"] [--prompt]
```
The password comes from the saved Windows profile (`--profile`, default: same as the SSID), or you type it
(`--prompt`, or automatically when no profile is saved). The board saves it, reconnects within seconds without a
reboot, and **remembers up to 5 networks**: at boot it joins whichever known network is in range, most recently
added first. The same thing as an API call: `POST http://127.0.0.1:8765/wifi` with
`{"ssid": "...", "password": "..."}` and `Content-Type: application/json`. Changing Wi-Fi deliberately needs the
cable: the board's own Wi-Fi API can't do it, so nobody on your network can repoint your board. The bridge also
refuses requests from web pages in your browser (any `Origin` header, non-JSON bodies, or a `Host` other than
`127.0.0.1`/`localhost`), so a malicious site can't change it through `127.0.0.1` either.

## Screensaver

When no session is running, Clawd keeps the desk company: walking and muttering in an unknown alphabet,
bouncing around like the DVD logo (it does hit the corner, every 18 s), and napping.

<p align="center">
  <img src="docs/img/saver-walk.png" width="200" alt="Clawd walking with a speech bubble of made-up glyphs">
  &nbsp;&nbsp;
  <img src="docs/img/saver-dvd.png" width="200" alt="Clawd bouncing like the DVD logo, changing colour on every bounce">
  &nbsp;&nbsp;
  <img src="docs/img/saver-sleep.png" width="200" alt="Clawd asleep with z's floating up">
</p>

The first event from any session brings the list straight back.

## Details

- **BOOT button** (optional): short press silences all alerts, long press (≥ 1.5 s) removes finished and
  silenced rows.
- **Limits**: 8 rows (the oldest non-blocked row is evicted); a row with no event for 12 h disappears.
- **HTTP API**: `GET /e?a=<claude|codex|omp|agy>&s=<working|blocked|done|idle|end>&id=<session>&p=<label>&t=<epoch ms>`
  → `204` (`400` on bad input); `GET /` → JSON list of rows. No authentication: anyone on your LAN can
  blink your lights.
- **Latency**: hook returns in ~40 ms; the board shows the change ~0.2 s later.
- **Robustness**: request lines are capped at 1 KB, non-ASCII project names render as `?`, Wi-Fi reconnects
  every few seconds (`NO WIFI` in the footer meanwhile), and an unexpected crash reboots the board.

## Known gaps

- agy has no event for its permission prompts (they don't turn red) and no session-end event.
- After you approve a long-running Claude/Codex tool, the row stays red until the tool finishes.
- A terminal closed without exiting (or omp quit with Ctrl+C) leaves its row until a long BOOT press or 12 h.

## Troubleshooting

- **The first event after a quiet spell takes ~3 s**: something is resolving `agentboard.local` dual-stack;
  the board only answers IPv4 (A) mDNS queries. The notifier and the omp extension already resolve IPv4 only.
- **Red and green swapped on the LED**: your LED uses GRB order; drop the `RGBPixel` subclass in `firmware/main.py`.
- **Nothing on the board from Codex**: approve the hooks in Codex's `/hooks` screen.
- **The board shows an IP but the PC can't reach it** (ping fails too): the router isolates Wi-Fi devices from
  each other, often between its 2.4 and 5 GHz networks. Use wired mode.
- **`deploy.py`: mpremote failed / could not enter raw repl**: run it again. While the board searches for a Wi-Fi
  network it can miss mpremote's interrupt now and then. Still failing: the board isn't plugged in, or another
  serial tool (a serial monitor, a bridge started by hand in a terminal) holds the port; close it, or pass
  `--port COM5` if several USB serial devices are attached.

## Development

```
python -I -m unittest discover -s tests
```
`firmware/sessions.py` is pure Python and runs on both MicroPython and CPython, so the session logic is tested
on the PC. Design notes: [`docs/specs/2026-12-19-agentboard-design.md`](docs/specs/2026-12-19-agentboard-design.md).

## License

[MIT](LICENSE). Clawd and Claude are Anthropic's; this is an unofficial fan project.
