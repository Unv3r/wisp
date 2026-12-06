# Wisp

**Free, open-source remote desktop.** Lightweight, no accounts, no subscriptions.

Run the agent on the computer you want to reach. Open the viewer in any browser, enter the
ID and password the agent shows, and you are in.

```
  Wisp agent is online
  --------------------------------------
  ID:        394 774 450
  Password:  k7m2qp
  Viewer:    http://localhost:8080/
  --------------------------------------
```

## How it works

```
 ┌──────────────┐   handshake only   ┌──────────────────┐   handshake only   ┌──────────────┐
 │  Wisp agent  │ ◄────────────────► │ signaling server │ ◄────────────────► │ viewer (any  │
 │ (shared PC)  │     WebSocket      │  + web viewer    │     WebSocket      │   browser)   │
 └──────┬───────┘                    └──────────────────┘                    └──────┬───────┘
        │                                                                           │
        └──────────── screen video + mouse/keyboard, peer-to-peer WebRTC ───────────┘
                         (DTLS-SRTP encrypted, never touches the server)
```

- **Agent** (`agent/`, Python): captures the screen with DXGI Desktop Duplication (GDI fallback),
  streams it over WebRTC, and injects the viewer's mouse and keyboard with `SendInput`.
  Keys are sent as physical scan codes, so the remote keyboard layout (e.g. Turkish Q) is respected.
- **Server** (`server/`, Python): pairs viewers with agents, relays the WebRTC handshake,
  rate-limits password guesses, and serves the browser viewer. It is tiny and stateless.
- **Viewer** (`server/static/`): plain HTML/JS. No install; works on desktop and mobile browsers,
  with an on-screen keyboard mode and Ctrl/Alt/Win/Esc/Tab/arrow keys for phones.

## Quick start (Windows)

Requires Python 3.10+.

```powershell
python -m venv .venv
.venv\Scripts\pip install -r agent\requirements.txt -r server\requirements.txt
```

Start the server (once, anywhere both computers can reach):

```powershell
.venv\Scripts\python server\server.py
```

Start the agent on the computer to share:

```powershell
.venv\Scripts\python agent\wisp_agent.py --server ws://SERVER-ADDRESS:8080/ws
```

Then open `http://SERVER-ADDRESS:8080` on any device and connect.

### Agent options

| Option | Default | |
|---|---|---|
| `--server URL` | `ws://localhost:8080/ws` | signaling server (or `WISP_SERVER` env var) |
| `--password PW` | random each start | fixed password for unattended access (min. 6 chars) |
| `--monitor N` | `1` | which screen to share |
| `--fps N` | `30` | frame rate |
| `--max-width PX` | `1920` | wider screens are downscaled |
| `--max-bitrate MBPS` | `8` | video bitrate cap |
| `--view-only` | off | share the screen, ignore remote input |

The agent's ID is stored in `%APPDATA%\Wisp\agent.json` and stays the same across restarts.

## Connecting over the internet

- Put the server on a machine with a public address (a small VPS is plenty) and **serve it over
  HTTPS** (e.g. behind Caddy or nginx), so the password travels inside TLS: `wss://your.domain/ws`.
- Most connections go direct thanks to STUN. Behind strict (symmetric) NATs a TURN relay is needed:
  run [coturn](https://github.com/coturn/coturn) and point both sides at it:

  ```powershell
  $env:WISP_ICE_SERVERS = '[{"urls":["stun:stun.l.google.com:19302"]},{"urls":["turn:your.domain:3478"],"username":"wisp","credential":"secret"}]'
  ```

## Security

- Video and input are end-to-end encrypted between the two computers (WebRTC DTLS-SRTP).
- Random 6-character password per agent start, compared in constant time.
- The server locks an ID for 60 s after 5 wrong passwords.
- Known limits of this early version: the signaling server sees the password in transit
  (use HTTPS and run your own server); agents are not yet authenticated with keys, so a
  malicious server could impersonate one.

## Current limitations / roadmap

- [ ] Windows service mode, so UAC prompts, the lock screen and elevated windows can be controlled
- [ ] Tray app with ID/password window, single `.exe` installer
- [ ] Clipboard sync and file transfer
- [ ] Multi-monitor switching from the viewer
- [ ] Touch drag and two-finger scroll on phones
- [ ] Hardware video encoding (NVENC / AMF / Quick Sync)
- [ ] Agent key pairs and a PAKE login so the server never sees the password
- [ ] macOS and Linux input (screen sharing already works with `--view-only`)

## License

MIT. See [LICENSE](LICENSE).
