# AgentBoard: desk notifier for AI agent sessions

## Intent
The user runs several AI coding-agent sessions at once (Claude Code, Codex, omp, Antigravity `agy`) on one Windows PC.
A Waveshare ESP32-C6-LCD-1.47 on the desk shows every live session and flashes when one needs the user, so they
stop checking terminals.

- **Red flashing**: a session is **blocked waiting for the user** (permission prompt, or the agent asked a question through its ask tool).
- **Green flashing**: a session **finished its turn** and waits for the next message.
- Red beats green when both are present.
- The session itself turns its alert off: any new event from it (the user typed, approved or answered) clears the flashing. The BOOT button stays as an optional manual override; the user does not rely on it.
- An unattended alert flashes (row, screen border, LED) for at most **5 minutes**, then goes quiet; its row stays dark red/green until the session moves on.

## Goals / non-goals / anti-goals
- Goal: every session of the four agents appears on the board within ~1 s of a state change, without slowing any agent.
- Non-goals: controlling agents from the board, history/logging, touch, audio, a phone app, authentication.
- Anti-goals (failure even if it "works"): an agent turn delayed by the board being off or unreachable; the Wi-Fi password in git or on screen; stale red/green that never clears.

## Constraints (measured 2026-12-19)
- Board: ESP32-C6FH8, 8 MB flash, no PSRAM, MicroPython v1.29.0 already flashed, ~120 KB heap free after a full 172×320 RGB565 framebuffer.
- Pins: LCD ST7789 SCK 7, MOSI 6, CS 14, DC 15, RST 21, BL 22, column offset 34, inversion on; SD CS 4 (keep high); WS2812 LED GPIO8 with **RGB** byte order (verified on hardware; ESPHome's GRB is wrong for this unit); BOOT button GPIO9 (active low).
- Network: board joins SSID `MyWiFi` (2.4 GHz; board cannot do 5 GHz) with the password of the Windows profile `MyWiFi 5G`. PC is on `MyWiFi 5G`, same subnet 192.168.x.0/24, no client isolation. `agentboard.local` resolves via MicroPython mDNS from Windows (verified). Wi-Fi power save must be off (`PM_NONE`): ~610 ms → ~10 ms round trip.
- PC: Windows 11 arm64, CPython 3.15 (`python`), `curl.exe`, Git Bash. Agents: Claude Code 2.1.352, Codex 0.166.0, omp 19.8.4, agy 1.6.0.
- Factory firmware backup: `%USERPROFILE%\esp32c6_backup\factory_full_8MB.bin` (restore = `esptool write-flash 0` that file).

## Approaches considered
1. **Board runs an HTTP endpoint; each agent's hook pushes state (chosen).** Hooks are built into all four agents; nothing new runs on the PC.
2. PC daemon watches sessions and pushes to the board: an extra always-on process with no benefit over 1.
3. USB serial instead of Wi-Fi: user asked for Wi-Fi; would also tie the board to this PC's USB port.

## Design

### Event protocol (PC → board)
`GET http://agentboard.local/e?a=<agent>&s=<state>&id=<session>&p=<project>&t=<ms>` → `204`.
- `a`: `claude` | `codex` | `omp` | `agy`; `s`: `working` | `blocked` | `done` | `idle` | `end`.
- `idle` = user interrupted the turn (no alert; the user is evidently at the keyboard).
- `id`: the agent's session id; `p`: basename of the session's working directory (display label); `t`: PC epoch milliseconds.
- Board drops an event whose `t` is older than the last accepted `t` for that session (senders are detached, so events can arrive out of order).
- `GET /` → JSON list of sessions (for debugging and verification).
- No token: worst case on the home LAN is someone else blinking the lights (user's call can revisit).

### Agent → state mapping
| Agent | working (clears alert) | blocked (red) | done (green) | end (remove row) |
|---|---|---|---|---|
| Claude Code (`~/.claude/settings.json`) | `UserPromptSubmit`, `PostToolUse` | `PermissionRequest`, `PreToolUse` matcher `AskUserQuestion` | `Stop` | `SessionEnd` |
| Codex (`~/.codex/hooks.json`; user must trust new hooks once via `/hooks`) | `UserPromptSubmit`, `PostToolUse` | `PermissionRequest` | `Stop` | `SessionEnd` |
| omp (extension `~/.omp/agent/extensions/agentboard/index.ts`, main agent only via `ctx.agent.kind === "main"`) | `agent_start`, `tool_result`, `tool_approval_resolved` once no approval is pending | `tool_call` with `toolName === "ask"`, `tool_approval_requested` (pending set keyed by `approvalId`) | `agent_end` | `session_shutdown`, `session_switch` (old id) |
| agy (`~/.gemini/config/hooks.json`, new file) | `PreInvocation`, `PostToolUse` | `PreToolUse` matcher `ask_question` | `Stop` only when `terminationReason == "NO_TOOL_CALL"` | none exists |

`Interrupt` (Claude Code, Codex) → `idle`. omp: `agent_end` after an abort is still `done` (acceptable).

omp approval prompts can overlap; the extension keeps a set of pending `approvalId`s and sends `working` on `tool_approval_resolved` only when that set becomes empty (and suppresses `tool_result` → `working` while it is non-empty).

Known gaps, accepted: agy permission prompts have no event, so they do not turn red; agy has no session-end event (rows age out, see board).

### PC notifier `notify.py <agent> <state>` (Claude, Codex, agy)
Invoked by **absolute path** `<python.exe> -I` (measured ~41 ms start; the `python` alias costs ~200 ms, unacceptable for agy's synchronous per-tool hooks). Stdlib only. Reads the hook's JSON from stdin, extracts session id (`session_id` | `conversationId`), project (`cwd` | `workspacePaths[0]`, basename), applies the agy `Stop` filter, then starts a **detached** child process that sends the GET (timeout 3 s, all errors swallowed) and exits immediately, so no agent ever waits on the network. Hooks are `async: true` where supported (Claude, Codex). Always exits 0 and prints nothing (Codex `Stop` and agy treat stdout as JSON).

### Board firmware (MicroPython)
- `sessions.py` (pure Python, runs on CPython for tests): session table keyed by `agent:id`; apply event with ordering rule; max 8 sessions, evict least recently updated non-blocked; `ack()` silences all current alerts; `clear()` removes every acknowledged row plus all `done`/`idle` rows (manual cleanup for killed terminals that never sent `end`); rows with no event for 12 h are dropped (covers agy and crashed sessions); `alert(now)` → `"blocked"` | `"done"` | `None` from "hot" rows (alerting, unacknowledged, entered that state ≤ 300 s ago); `rows(now)` marks each row `hot`. A new event for a session clears its ack and restarts its 5-minute window.
- `lcd.py`: the ST7789 driver proven by the demo (framebuf RGB565, byte-swapped colours).
- `main.py`: Wi-Fi connect + reconnect (hostname `agentboard`, `PM_NONE`); asyncio HTTP server on port 80; render loop ~4 Hz: header, one row per session (agent tag, project, state word), blinking row background + screen border in red/green at ~2 Hz while alerting; footer with IP or `NO WIFI`; WS2812 pulses red/green matching `alert()`, off otherwise; BOOT short press = `ack()`, long press (≥1.5 s) = `clear()`.
- Project labels are rendered with the built-in 8×8 ASCII font: non-ASCII characters become `?`.
- Wi-Fi credentials in `wifi_secret.py` on the board only, generated at deploy time from the Windows profile `MyWiFi 5G` via `netsh wlan show profile name="MyWiFi 5G" key=clear` (verified to work without elevation); never committed, never printed.

### Wired mode and Wi-Fi switching (user request, 2026-12-20)
- **USB bridge** `pc/bridge.py` (run with `uv run`, needs `pyserial`): the only owner of the board's serial port
  (a COM port allows one opener, so per-hook senders cannot use it). Serves `127.0.0.1:8765`: `GET /e?…` → one line
  on the cable → `204` (`503` without board); `GET /` → `STATE` round trip; `POST /wifi {"ssid","password"}` →
  `WIFI {json}` line, waits ≤ 3 s for the board's `OK WIFI` / `ERR WIFI`. Sends `PING` every 5 s; reopens the port
  every 2 s after unplug/reboot. Logs never contain passwords. Every route requires a `Host` of
  `127.0.0.1:<port>`/`localhost:<port>` (DNS rebinding); `/wifi` also rejects any `Origin` header and non-JSON
  bodies (cross-site pages cannot send JSON without a CORS preflight, which the bridge never answers).
- **Both paths, always**: `notify.py` and the omp extension send each event to the board (Wi-Fi) and the bridge,
  **in parallel** (a closed localhost port takes ~2 s to fail on Windows). The board's timestamp rule drops the
  duplicate. `AGENTBOARD_BRIDGE` overrides the bridge URL; empty disables it.
- **Board**: `usb_task` reads stdin lines (`/e?…`, `WIFI {…}`, `STATE`, `PING`); replies with `print`. Footer
  shows `USB` if a line arrived in the last 12 s.
- **Networks**: `wifi_secret.NETWORKS` = up to 5 `(ssid, password)`, most recent first (`firmware/netcfg.py`).
  Boot/reconnect picks the first known network seen in a scan (scan skipped when only one is known: it blocks
  ~2 s), else the most recent. A `WIFI` line validates (SSID 1–32 bytes, password empty or 8–63), saves the
  list and reconnects without reboot. Old single `SSID`/`PASSWORD` files still load.
- **Deploy**: `--ssid` optional; without it only code is copied and the saved networks stay. `--port` defaults to
  mpremote's `auto`; deploy stops a running bridge first (`POST /quit`) and restarts it after if it is installed.
- **Autostart (user request, 2026-12-21)**: `bridge.py install` creates the shortcut
  `%APPDATA%\Microsoft\Windows\Start Menu\Programs\Startup\AgentBoard Bridge.lnk` → `uvw` with arguments
  `run --gui-script bridge.py --log %LOCALAPPDATA%\agentboard\bridge.log` (`pythonw`, no console) and opens it now
  (`os.startfile`, the same shell launch sign-in uses); `uninstall` deletes it and stops the bridge. Not a sign-in
  scheduled task (needs admin, verified) and not a `HKCU\…\Run` value (its command line is capped at 260
  characters; the full `uvw` path plus arguments measured 261). The bridge runs from sign-in and waits: `--port auto` (default) looks up the board
  by USB ID `303A:1001` on every 2 s retry, so it connects when plugged into any socket. A literal plug-in trigger
  was rejected: Windows logs per-device arrival only in an off-by-default channel that needs admin to enable.
  `POST /quit` (same `Host`/`Origin`/JSON checks as `/wifi`) closes the serial port (never mid-write, never
  reopened) and then the HTTP socket, so the port is free when `stop_running` returns; used by deploy, install,
  uninstall; deploy reopens the shortcut afterwards when it exists. The HTTP server binds without `SO_REUSEADDR`:
  on Windows it let a second bridge share port 8765, and `/quit` then stopped only one of them (observed).
  Known: with no known Wi-Fi in range, about 1 in 4 deploys right after stopping the bridge still hit mpremote's
  "could not enter raw repl"; running deploy again works (cause unproven: blocking scan/connect suspected).
- Changing Wi-Fi is not offered on the board's network API (anyone on the LAN could repoint the board).
- Verified 2026-12-20 at a new location whose router isolates Wi-Fi clients: events delivered over USB
  with no Wi-Fi, `bridge.py wifi` joined the new network in ~9 s, list survived a code-only redeploy + reboot.

### Screensaver (user request, 2026-12-19)
Shown only while there are **no sessions**; the first event switches straight to the list. `saver.py` loops three scenes at ~11 fps:
walking Clawd 15 s (blinks, hops; a speech bubble of made-up pixel glyphs pops up at random moments, ~⅓ of the time),
DVD-logo bounce 45 s (small Clawd bouncing off all edges, colour changes per bounce, exact corner hit every 18 s),
sleeping Clawd 15 s (closed eyes, rising z's). Clawd's pixels are unpacked from Claude Code's half-block banner art.

### Layout sketch (172×320 portrait)
```
 AGENTS            3
 CLD xpsrc   working
█CDX ragger  BLOCKED█  ← red bar blinking
█OMP board   DONE   █  ← green bar blinking
 AGY gadeon  working
 ...
 192.168.x.y
```
Exact fonts/colours/spacing: builder's call.

## Left to the builder
Code layout inside each file, render details, exact blink timing, test framework (stdlib `unittest`), deploy script language.
