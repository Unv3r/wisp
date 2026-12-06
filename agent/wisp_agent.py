"""Wisp agent: shares this computer's screen and accepts remote input.

Run it on the computer you want to reach. It prints an ID and a password;
enter both in the Wisp viewer on another device.
"""

from __future__ import annotations

import argparse
import asyncio
import ctypes
import hmac
import json
import logging
import os
import secrets
import sys
from pathlib import Path
from urllib.parse import urlsplit, urlunsplit

# Physical-pixel coordinates for capture and input, even with display scaling on.
if sys.platform == "win32":
    try:
        ctypes.windll.user32.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4))  # per-monitor v2
    except (AttributeError, OSError):
        pass

import aiohttp
from aiortc import RTCConfiguration, RTCIceServer, RTCPeerConnection, RTCSessionDescription
from aiortc.contrib.media import MediaRelay

from capture import ScreenTrack, tune_encoders

log = logging.getLogger("wisp.agent")

PASSWORD_ALPHABET = "abcdefghjkmnpqrstuvwxyz23456789"  # no look-alikes such as l/1, o/0
CONFIG_DIR = Path(os.environ.get("APPDATA", Path.home())) / "Wisp"
CONFIG_FILE = CONFIG_DIR / "agent.json"


def load_or_create_id() -> str:
    try:
        agent_id = json.loads(CONFIG_FILE.read_text("utf-8"))["id"]
        if len(agent_id) == 9 and agent_id.isdigit():
            return agent_id
    except (OSError, ValueError, KeyError, TypeError):
        pass
    agent_id = str(100_000_000 + secrets.randbelow(900_000_000))
    CONFIG_DIR.mkdir(parents=True, exist_ok=True)
    CONFIG_FILE.write_text(json.dumps({"id": agent_id}, indent=2), "utf-8")
    return agent_id


def random_password(length: int = 6) -> str:
    return "".join(secrets.choice(PASSWORD_ALPHABET) for _ in range(length))


def viewer_url(server: str) -> str:
    parts = urlsplit(server)
    scheme = {"ws": "http", "wss": "https"}.get(parts.scheme, parts.scheme)
    path = parts.path[:-3] if parts.path.endswith("/ws") else parts.path
    return urlunsplit((scheme, parts.netloc, path or "/", "", ""))


def to_ice_servers(raw: list[dict]) -> list[RTCIceServer]:
    servers = []
    for item in raw:
        try:
            servers.append(RTCIceServer(urls=item["urls"], username=item.get("username"),
                                        credential=item.get("credential")))
        except (KeyError, TypeError):
            log.warning("Ignoring malformed ICE server entry: %r", item)
    return servers


class Agent:
    def __init__(self, args: argparse.Namespace) -> None:
        self.server = args.server
        self.agent_id = load_or_create_id()
        self.password = args.password or random_password()
        self.view_only = args.view_only

        try:
            self.track = ScreenTrack(args.monitor - 1, fps=args.fps, max_width=args.max_width)
        except ValueError as exc:
            raise SystemExit(f"Cannot share that screen: {exc}") from None
        self.monitor = self.track.monitor
        self.relay = MediaRelay()

        self.injector = None
        if not self.view_only:
            from input_win import Injector
            self.injector = Injector(self.monitor)

        self.ice_servers: list[RTCIceServer] = to_ice_servers(
            [{"urls": ["stun:stun.l.google.com:19302"]}])
        self.ws: aiohttp.ClientWebSocketResponse | None = None
        self.peers: dict[str, RTCPeerConnection] = {}
        self.tasks: set[asyncio.Task] = set()
        self.announced = False

    # ------------------------------------------------------------- signaling

    async def send(self, payload: dict) -> None:
        if self.ws is not None and not self.ws.closed:
            await self.ws.send_json(payload)

    async def run(self) -> None:
        while True:
            try:
                async with aiohttp.ClientSession() as session:
                    async with session.ws_connect(self.server, heartbeat=20) as ws:
                        self.ws = ws
                        await self.send({"type": "register", "id": self.agent_id})
                        async for msg in ws:
                            if msg.type == aiohttp.WSMsgType.TEXT:
                                self.spawn(self.on_signal(json.loads(msg.data)))
                            elif msg.type in (aiohttp.WSMsgType.CLOSED, aiohttp.WSMsgType.ERROR):
                                break
                log.warning("Lost the connection to the server. Reconnecting in 5 s...")
            except (aiohttp.ClientError, OSError) as exc:
                log.warning("Cannot reach %s (%s). Retrying in 5 s...", self.server, exc)
            finally:
                self.ws = None
            await asyncio.sleep(5)

    def spawn(self, coro) -> None:
        task = asyncio.create_task(coro)
        self.tasks.add(task)
        task.add_done_callback(self._task_done)

    def _task_done(self, task: asyncio.Task) -> None:
        self.tasks.discard(task)
        if not task.cancelled() and task.exception():
            log.error("Error handling a message", exc_info=task.exception())

    async def on_signal(self, msg: dict) -> None:
        kind = msg.get("type")
        if kind == "hello":
            if msg.get("iceServers"):
                self.ice_servers = to_ice_servers(msg["iceServers"])
        elif kind == "registered":
            if not self.announced:
                self.announce()
                self.announced = True
            else:
                log.info("Reconnected to the server.")
        elif kind == "error":
            log.error("Server: %s", msg.get("message"))
            if msg.get("code") == "id_taken":
                log.error("Is another Wisp agent already running on this computer?")
                os._exit(1)
        elif kind == "connect":
            await self.on_connect(str(msg.get("from")), str(msg.get("password", "")))
        elif kind == "answer":
            pc = self.peers.get(str(msg.get("from")))
            if pc is not None:
                await pc.setRemoteDescription(RTCSessionDescription(sdp=msg["sdp"], type="answer"))
        elif kind == "bye":
            await self.close_peer(str(msg.get("from")), "viewer left")

    def announce(self) -> None:
        formatted = " ".join(self.agent_id[i:i + 3] for i in range(0, 9, 3))
        mode = "view only" if self.view_only else "full control"
        width, height = self.monitor["width"], self.monitor["height"]
        print(
            "\n"
            "  Wisp agent is online\n"
            "  --------------------------------------\n"
            f"  ID:        {formatted}\n"
            f"  Password:  {self.password}\n"
            f"  Viewer:    {viewer_url(self.server)}\n"
            f"  Screen:    {width}x{height} ({self.track.backend} capture), {mode}\n"
            "  --------------------------------------\n"
            "  Press Ctrl+C to stop sharing.\n",
            flush=True,
        )

    # ------------------------------------------------------------- sessions

    async def on_connect(self, sid: str, password: str) -> None:
        ok = hmac.compare_digest(password.encode(), self.password.encode())
        await self.send({"type": "auth", "to": sid, "ok": ok})
        if not ok:
            log.warning("Rejected a connection attempt with a wrong password.")
            return

        await self.close_peer(sid, "replaced")
        pc = RTCPeerConnection(RTCConfiguration(iceServers=self.ice_servers))
        self.peers[sid] = pc
        pc.addTrack(self.relay.subscribe(self.track, buffered=False))

        channel = pc.createDataChannel("input", ordered=True)

        @channel.on("message")
        def on_input(message) -> None:
            if self.injector is None or not isinstance(message, str):
                return
            try:
                self.injector.handle(json.loads(message))
            except (ValueError, KeyError, TypeError) as exc:
                log.debug("Ignoring bad input event: %s", exc)

        @pc.on("connectionstatechange")
        async def on_state() -> None:
            log.info("Session %s: %s", sid[:6], pc.connectionState)
            if pc.connectionState in ("failed", "closed"):
                await self.close_peer(sid, pc.connectionState)

        await pc.setLocalDescription(await pc.createOffer())
        await self.send({"type": "offer", "to": sid, "sdp": pc.localDescription.sdp})
        log.info("Viewer authenticated; session %s starting.", sid[:6])

    async def close_peer(self, sid: str, reason: str) -> None:
        pc = self.peers.pop(sid, None)
        if pc is None:
            return
        if self.injector is not None:
            self.injector.release_all()
        await pc.close()
        log.info("Session %s ended (%s).", sid[:6], reason)


def main() -> None:
    parser = argparse.ArgumentParser(description="Wisp agent: share this computer's screen.")
    parser.add_argument("--server", default=os.environ.get("WISP_SERVER", "ws://localhost:8080/ws"),
                        help="signaling server WebSocket URL (default: %(default)s)")
    parser.add_argument("--password", help="fixed password instead of a random one (min. 6 characters)")
    parser.add_argument("--monitor", type=int, default=1, help="monitor to share, starting at 1")
    parser.add_argument("--fps", type=int, default=30, help="frames per second (default: %(default)s)")
    parser.add_argument("--max-width", type=int, default=1920, help="downscale wider screens to this width")
    parser.add_argument("--max-bitrate", type=float, default=8, help="video bitrate cap in Mbps")
    parser.add_argument("--view-only", action="store_true", help="share the screen but ignore remote input")
    parser.add_argument("--verbose", action="store_true")
    args = parser.parse_args()

    if args.password is not None and len(args.password) < 6:
        parser.error("--password must be at least 6 characters")
    if sys.platform != "win32" and not args.view_only:
        parser.error("remote input is only implemented for Windows so far; use --view-only")

    logging.basicConfig(level=logging.DEBUG if args.verbose else logging.INFO,
                        format="%(asctime)s %(levelname)s %(message)s", datefmt="%H:%M:%S")
    if not args.verbose:
        for noisy in ("aiortc", "aioice", "aiohttp"):
            logging.getLogger(noisy).setLevel(logging.WARNING)

    tune_encoders(int(args.max_bitrate * 1_000_000))
    agent = Agent(args)
    try:
        asyncio.run(agent.run())
    except KeyboardInterrupt:
        print("\nWisp agent stopped.")


if __name__ == "__main__":
    main()
