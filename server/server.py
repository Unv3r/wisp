"""Wisp signaling server.

Pairs viewers with agents and relays the WebRTC handshake between them.
Screen video and input never pass through this server: once the handshake
is done, the two computers talk to each other directly (DTLS-encrypted).

It also serves the browser viewer at http://<host>:<port>/.
"""

from __future__ import annotations

import argparse
import json
import logging
import os
import re
import secrets
import sys
import time
from pathlib import Path

from aiohttp import WSMsgType, web

# In a PyInstaller build the files are unpacked under sys._MEIPASS.
STATIC_DIR = Path(getattr(sys, "_MEIPASS", Path(__file__).parent)) / "static"

MAX_FAILED_ATTEMPTS = 5      # wrong passwords before an agent ID is locked
LOCK_SECONDS = 60            # how long the lock lasts
MAX_PENDING_PER_AGENT = 3    # password checks waiting on one agent at once
ID_PATTERN = re.compile(r"^\d{9}$")

log = logging.getLogger("wisp.server")


def default_ice_servers() -> list[dict]:
    """ICE servers handed to both sides. Override with WISP_ICE_SERVERS (JSON)."""
    raw = os.environ.get("WISP_ICE_SERVERS")
    if raw:
        return json.loads(raw)
    return [{"urls": ["stun:stun.l.google.com:19302"]}]


class Viewer:
    def __init__(self, ws: web.WebSocketResponse) -> None:
        self.ws = ws
        self.sid = secrets.token_hex(8)
        self.agent_id: str | None = None
        self.pending = False   # waiting for the agent to check the password
        self.authed = False


class Hub:
    def __init__(self, ice_servers: list[dict]) -> None:
        self.ice_servers = ice_servers
        self.agents: dict[str, web.WebSocketResponse] = {}
        self.viewers: dict[str, Viewer] = {}
        self.failures: dict[str, tuple[int, float]] = {}  # agent id -> (count, locked_until)

    # -- helpers -----------------------------------------------------------

    @staticmethod
    async def send(ws: web.WebSocketResponse | None, payload: dict) -> None:
        if ws is not None and not ws.closed:
            try:
                await ws.send_json(payload)
            except ConnectionResetError:
                pass

    def viewers_of(self, agent_id: str) -> list[Viewer]:
        return [v for v in self.viewers.values() if v.agent_id == agent_id]

    def lock_remaining(self, agent_id: str) -> int:
        _, until = self.failures.get(agent_id, (0, 0.0))
        return max(0, int(until - time.monotonic() + 0.999))

    def record_result(self, agent_id: str, ok: bool) -> None:
        if ok:
            self.failures.pop(agent_id, None)
            return
        count, _ = self.failures.get(agent_id, (0, 0.0))
        count += 1
        if count >= MAX_FAILED_ATTEMPTS:
            log.warning("Agent %s locked for %ss after %s wrong passwords", agent_id, LOCK_SECONDS, count)
            self.failures[agent_id] = (0, time.monotonic() + LOCK_SECONDS)
        else:
            self.failures[agent_id] = (count, 0.0)

    # -- agent side ----------------------------------------------------------

    async def on_agent_message(self, agent_id: str, data: dict) -> None:
        kind = data.get("type")
        viewer = self.viewers.get(str(data.get("to", "")))
        if viewer is None or viewer.agent_id != agent_id:
            return

        if kind == "auth" and viewer.pending:
            ok = bool(data.get("ok"))
            viewer.pending = False
            viewer.authed = ok
            self.record_result(agent_id, ok)
            await self.send(viewer.ws, {"type": "auth", "ok": ok})
        elif kind == "offer" and viewer.authed:
            await self.send(viewer.ws, {"type": "offer", "sdp": str(data.get("sdp", ""))})
        elif kind == "bye":
            viewer.authed = False
            await self.send(viewer.ws, {"type": "bye"})

    async def agent_gone(self, agent_id: str) -> None:
        self.agents.pop(agent_id, None)
        for viewer in self.viewers_of(agent_id):
            viewer.authed = viewer.pending = False
            viewer.agent_id = None
            await self.send(viewer.ws, {"type": "bye"})
        log.info("Agent %s went offline", agent_id)

    # -- viewer side ---------------------------------------------------------

    async def on_viewer_message(self, viewer: Viewer, data: dict) -> None:
        kind = data.get("type")

        if kind == "connect":
            agent_id = re.sub(r"\D", "", str(data.get("id", "")))
            password = str(data.get("password", ""))[:128]
            if viewer.pending:
                return
            if viewer.authed and viewer.agent_id:
                await self.end_viewer_session(viewer)
            if not ID_PATTERN.match(agent_id):
                await self.send(viewer.ws, {"type": "error", "message": "The ID has 9 digits."})
                return
            agent_ws = self.agents.get(agent_id)
            if agent_ws is None:
                await self.send(viewer.ws, {"type": "error", "message": "That computer is not online."})
                return
            wait = self.lock_remaining(agent_id)
            if wait:
                await self.send(viewer.ws, {"type": "error",
                                            "message": f"Too many wrong passwords. Try again in {wait} s."})
                return
            if sum(v.pending for v in self.viewers_of(agent_id)) >= MAX_PENDING_PER_AGENT:
                await self.send(viewer.ws, {"type": "error", "message": "That computer is busy. Try again."})
                return
            viewer.agent_id = agent_id
            viewer.pending = True
            await self.send(agent_ws, {"type": "connect", "from": viewer.sid, "password": password})

        elif kind == "answer" and viewer.authed and viewer.agent_id:
            await self.send(self.agents.get(viewer.agent_id),
                            {"type": "answer", "from": viewer.sid, "sdp": str(data.get("sdp", ""))})

        elif kind == "bye":
            await self.end_viewer_session(viewer)

    async def end_viewer_session(self, viewer: Viewer) -> None:
        if viewer.agent_id:
            await self.send(self.agents.get(viewer.agent_id), {"type": "bye", "from": viewer.sid})
        viewer.agent_id = None
        viewer.authed = viewer.pending = False


async def ws_handler(request: web.Request) -> web.WebSocketResponse:
    hub: Hub = request.app["hub"]
    ws = web.WebSocketResponse(heartbeat=20, max_msg_size=256 * 1024)
    await ws.prepare(request)
    await hub.send(ws, {"type": "hello", "iceServers": hub.ice_servers})

    agent_id: str | None = None
    viewer: Viewer | None = None
    try:
        async for msg in ws:
            if msg.type != WSMsgType.TEXT:
                continue
            try:
                data = json.loads(msg.data)
            except ValueError:
                continue
            if not isinstance(data, dict):
                continue

            if agent_id is not None:
                await hub.on_agent_message(agent_id, data)
            elif viewer is not None:
                await hub.on_viewer_message(viewer, data)
            elif data.get("type") == "register":
                wanted = str(data.get("id", ""))
                if not ID_PATTERN.match(wanted):
                    await hub.send(ws, {"type": "error", "code": "bad_id", "message": "Invalid agent ID."})
                elif wanted in hub.agents:
                    await hub.send(ws, {"type": "error", "code": "id_taken",
                                        "message": "An agent with this ID is already online."})
                else:
                    agent_id = wanted
                    hub.agents[agent_id] = ws
                    await hub.send(ws, {"type": "registered", "id": agent_id})
                    log.info("Agent %s is online", agent_id)
            else:
                viewer = Viewer(ws)
                hub.viewers[viewer.sid] = viewer
                await hub.on_viewer_message(viewer, data)
    finally:
        if agent_id is not None:
            await hub.agent_gone(agent_id)
        if viewer is not None:
            hub.viewers.pop(viewer.sid, None)
            await hub.end_viewer_session(viewer)
    return ws


async def index(_request: web.Request) -> web.FileResponse:
    return web.FileResponse(STATIC_DIR / "index.html", headers={"Cache-Control": "no-cache"})


def create_app() -> web.Application:
    app = web.Application()
    app["hub"] = Hub(default_ice_servers())
    app.router.add_get("/", index)
    app.router.add_get("/ws", ws_handler)
    app.router.add_static("/static", STATIC_DIR)
    return app


def main() -> None:
    parser = argparse.ArgumentParser(description="Wisp signaling server")
    parser.add_argument("--host", default="0.0.0.0")
    parser.add_argument("--port", type=int, default=int(os.environ.get("PORT", 8080)))
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    log.info("Viewer at http://localhost:%s", args.port)
    web.run_app(create_app(), host=args.host, port=args.port, print=None)


if __name__ == "__main__":
    main()
