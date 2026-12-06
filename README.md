# Wisp

**Free, open-source remote desktop.** Lightweight, no accounts, no subscriptions.

Run Wisp on the computer you want to reach. Open the viewer in any browser, enter the
ID and password Wisp shows, and you are in.

## Download (Windows)

Get both files from the [latest release](../../releases/latest). No Python or installer needed.

- **`Wisp.exe`**: run it on the computer to share. A small window shows its ID and password;
  closing the window keeps Wisp running in the system tray. You can turn remote control off,
  see who is connected and end sessions from there.
- **`WispServer.exe`**: run it once, on any machine both sides can reach (on a home network
  that can be the shared computer itself). Viewers then open `http://<that machine's address>:8080`.

In Wisp's window, set **Server** to the server's address (for example `192.168.1.10:8080`) and
press Apply. Windows Firewall may ask to allow WispServer on private networks.

### Updates

Wisp checks GitHub for a new release about once a day (and when you click **Check for updates**
at the bottom of its window). When one is out, the link turns into **Update to x.y.z**: Wisp
downloads the new `Wisp.exe`, verifies it against the SHA-256 digest GitHub publishes for the
release asset, swaps it in and restarts. The ID and settings stay the same. `Wisp.exe --update`
does the same without asking, for scripted installs.

> The executables are new and unsigned, so Windows SmartScreen may warn on first run
> ("More info" → "Run anyway"). Prefer to build them yourself? See [Building](#building).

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

## Running from source

Requires Python 3.10+.

```powershell
python -m venv .venv
.venv\Scripts\pip install -r agent\requirements.txt -r server\requirements.txt
```

Start the server (once, anywhere both computers can reach):

```powershell
.venv\Scripts\python server\server.py
```

Start the app (window and tray icon) on the computer to share:

```powershell
.venv\Scripts\python agent\wisp_app.py
```

or the console-only agent:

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

The ID and the app's settings are stored in `%APPDATA%\Wisp\agent.json`; the ID stays the same
across restarts. The app logs to `%APPDATA%\Wisp\wisp.log`.

## Building

```powershell
powershell -ExecutionPolicy Bypass -File build.ps1
```

This creates `dist\Wisp.exe` and `dist\WispServer.exe` with PyInstaller.

To release: bump `agent/version.py`, build, and publish a GitHub release tagged `v<version>`
with `Wisp.exe` attached under exactly that name. The self-updater only accepts a `Wisp.exe`
asset from this repository that has a SHA-256 digest.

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
- [x] Tray app with ID/password window, single `.exe`
- [x] Self-update from GitHub Releases
- [ ] Code-signed executables and an installer with auto-start
- [ ] Clipboard sync and file transfer
- [ ] Multi-monitor switching from the viewer
- [ ] Touch drag and two-finger scroll on phones
- [ ] Hardware video encoding (NVENC / AMF / Quick Sync)
- [ ] Agent key pairs and a PAKE login so the server never sees the password
- [ ] macOS and Linux input (screen sharing already works with `--view-only`)

## License

MIT. See [LICENSE](LICENSE).
