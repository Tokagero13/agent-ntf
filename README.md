# AgentBoard

Desk notifier for AI agent sessions on a Waveshare ESP32-C6-LCD-1.47 (MicroPython 1.29).
Each Claude Code / Codex / omp / agy session is a row; the board flashes **red** when a session is blocked on you
(permission prompt, ask/question tool) and **green** when it finished its turn. Going back to the session clears it;
an unattended alert stops flashing after 5 minutes. With no sessions the screen shows a Clawd screensaver.

Design: `docs/specs/2026-12-19-agentboard-design.md`.

## Deploy firmware
```
python deploy.py --ssid "MyWiFi" [--profile "MyWiFi 5G"] [--port COM5]
```
Needs MicroPython on the board (`ESP32_GENERIC_C6`) and `uv` on the PC. Copies `firmware/*.py` plus a generated
`wifi_secret.py` and reboots. The board joins `--ssid` (2.4 GHz only); the password is read from the saved Windows
Wi-Fi profile `--profile` (default: same as the SSID), never printed or committed. The board serves `http://agentboard.local`
(`GET /` lists sessions as JSON).

BOOT button (optional): short press silences alerts, long press (≥1.5 s) removes finished/silenced rows.

## Agent hooks
All CLI hooks run `<python.exe> -I <repo>/pc/notify.py <agent> <state>`, where `<python.exe>` is the full path of a
CPython 3 interpreter (the Windows `python` alias adds ~150 ms per call) and `<repo>` is this checkout.

| Agent | Config | Events |
|---|---|---|
| Claude Code | `~/.claude/settings.json` (`hooks`) | UserPromptSubmit/PostToolUse → working, PermissionRequest + PreToolUse[AskUserQuestion] → blocked, Stop → done, Interrupt → idle, SessionEnd → end (sync, so it leaves before exit; the rest `async`). Subagents get their own row (`<session>/<agent_id>`), removed by SubagentStop |
| Codex | `~/.codex/hooks.json` | same minus AskUserQuestion/subagents; Interrupt and SessionEnd sync (Codex caps them at 3 s). **Trust them once: run `codex`, `/hooks`** — untrusted hooks are skipped |
| agy | `~/.gemini/config/hooks.json` | PreInvocation/PostToolUse → working, PreToolUse[ask_question] → blocked, Stop (normal end only) → done |
| omp | `~/.omp/agent/extensions/agentboard/index.ts` (copy of `omp/index.ts`) | agent_start/tool_result → working, ask tool + tool approvals → blocked, agent_end → done, session_shutdown and /new or /resume (session_switch) → end |

Set `AGENTBOARD_URL` to point hooks elsewhere (e.g. a local capture server for testing).

Known gaps: agy permission prompts have no event (no red); after you approve a long-running Claude/Codex tool the row stays red until the tool finishes (no event in between); agy has no session-end event and a terminal closed
without exiting (or omp quit with Ctrl+C) leaves its row until 12 h pass or a long BOOT press.

## Tests
```
python -I -m unittest discover -s tests
```

## Restore the factory firmware
`%USERPROFILE%\esp32c6_backup\factory_full_8MB.bin`: `uvx esptool --port COM5 write-flash 0 factory_full_8MB.bin`
