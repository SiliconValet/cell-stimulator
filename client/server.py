#!/usr/bin/env python3
"""Desktop bridge: USB serial to Pico, web UI for remote control."""

from __future__ import annotations

import argparse
import asyncio
import json
import logging
import threading
from pathlib import Path
from typing import Any

import serial
import serial.tools.list_ports
from fastapi import FastAPI, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

LOG = logging.getLogger("biowell_client")

STATIC_DIR = Path(__file__).resolve().parent / "static"
DEFAULT_BAUD = 115200


def find_pico_port(explicit_port: str | None) -> str:
    if explicit_port:
        return explicit_port

    candidates: list[tuple[int, str]] = []
    for port in serial.tools.list_ports.comports():
        description = (port.description or "").lower()
        manufacturer = (port.manufacturer or "").lower()
        device = port.device
        score = 0
        if "pico" in description or "pico" in manufacturer:
            score += 10
        if "rp2" in description or "rp2040" in description:
            score += 8
        if "micropython" in description:
            score += 6
        if "usb serial" in description:
            score += 2
        if "modem" in description:
            score += 1
        if score > 0:
            candidates.append((score, device))

    if not candidates:
        available = [p.device for p in serial.tools.list_ports.comports()]
        raise RuntimeError(
            "No Pico serial port detected. Connect the Pico over USB or pass --port. "
            f"Available ports: {available or 'none'}"
        )

    candidates.sort(reverse=True)
    return candidates[0][1]


class SerialBridge:
    def __init__(self, port: str, baud: int) -> None:
        self.port = port
        self.baud = baud
        self._serial: serial.Serial | None = None
        self._read_thread: threading.Thread | None = None
        self._stop_event = threading.Event()
        self._loop: asyncio.AbstractEventLoop | None = None
        self._clients: set[WebSocket] = set()
        self._latest: dict[str, Any] | None = None
        self._connected = False

    @property
    def connected(self) -> bool:
        return self._connected

    @property
    def latest(self) -> dict[str, Any] | None:
        return self._latest

    def start(self, loop: asyncio.AbstractEventLoop) -> None:
        self._loop = loop
        self._serial = serial.Serial(self.port, self.baud, timeout=0.1)
        self._stop_event.clear()
        self._read_thread = threading.Thread(target=self._read_loop, daemon=True)
        self._read_thread.start()
        self._connected = True
        LOG.info("Opened serial port %s @ %d baud", self.port, self.baud)

    def stop(self) -> None:
        self._stop_event.set()
        if self._read_thread and self._read_thread.is_alive():
            self._read_thread.join(timeout=1.0)
        if self._serial and self._serial.is_open:
            self._serial.close()
        self._connected = False

    def send_command(self, payload: dict[str, Any]) -> None:
        if not self._serial or not self._serial.is_open:
            raise RuntimeError("Serial port is not open")
        line = json.dumps(payload) + "\n"
        self._serial.write(line.encode("utf-8"))
        self._serial.flush()

    def register_client(self, websocket: WebSocket) -> None:
        self._clients.add(websocket)

    def unregister_client(self, websocket: WebSocket) -> None:
        self._clients.discard(websocket)

    def _read_loop(self) -> None:
        assert self._serial is not None
        buffer = ""
        while not self._stop_event.is_set():
            try:
                chunk = self._serial.read(256)
            except serial.SerialException as exc:
                LOG.error("Serial read failed: %s", exc)
                self._broadcast(
                    {"type": "bridge_error", "message": str(exc), "connected": False}
                )
                self._connected = False
                break

            if not chunk:
                continue

            buffer += chunk.decode("utf-8", errors="ignore")
            while "\n" in buffer:
                line, buffer = buffer.split("\n", 1)
                line = line.strip()
                if not line:
                    continue
                try:
                    payload = json.loads(line)
                except json.JSONDecodeError:
                    LOG.debug("Ignoring non-JSON line: %s", line)
                    continue
                self._latest = payload
                self._broadcast(payload)

    def _broadcast(self, payload: dict[str, Any]) -> None:
        if not self._loop:
            return
        asyncio.run_coroutine_threadsafe(self._async_broadcast(payload), self._loop)

    async def _async_broadcast(self, payload: dict[str, Any]) -> None:
        dead: list[WebSocket] = []
        for client in self._clients:
            try:
                await client.send_json(payload)
            except Exception:
                dead.append(client)
        for client in dead:
            self._clients.discard(client)


def create_app(bridge: SerialBridge) -> FastAPI:
    app = FastAPI(title="Biowell Stimulator Client")
    app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")

    @app.get("/")
    async def index() -> FileResponse:
        return FileResponse(STATIC_DIR / "index.html")

    @app.get("/api/status")
    async def status() -> dict[str, Any]:
        return {
            "serial_connected": bridge.connected,
            "serial_port": bridge.port,
            "latest": bridge.latest,
        }

    @app.websocket("/ws")
    async def websocket_endpoint(websocket: WebSocket) -> None:
        await websocket.accept()
        bridge.register_client(websocket)
        await websocket.send_json(
            {
                "type": "bridge_status",
                "connected": bridge.connected,
                "serial_port": bridge.port,
                "latest": bridge.latest,
            }
        )
        try:
            while True:
                message = await websocket.receive_text()
                try:
                    payload = json.loads(message)
                except json.JSONDecodeError:
                    await websocket.send_json(
                        {"type": "error", "message": "Invalid JSON from client"}
                    )
                    continue
                try:
                    bridge.send_command(payload)
                except Exception as exc:
                    await websocket.send_json(
                        {"type": "error", "message": str(exc)}
                    )
        except WebSocketDisconnect:
            pass
        finally:
            bridge.unregister_client(websocket)

    return app


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Biowell stimulator desktop client")
    parser.add_argument(
        "--host",
        default="0.0.0.0",
        help="Web server bind address (default: 0.0.0.0 for remote access)",
    )
    parser.add_argument("--port", dest="web_port", type=int, default=8080)
    parser.add_argument(
        "--serial-port",
        default=None,
        help="Pico USB serial device (auto-detected if omitted)",
    )
    parser.add_argument("--baud", type=int, default=DEFAULT_BAUD)
    return parser.parse_args()


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    args = parse_args()
    serial_port = find_pico_port(args.serial_port)
    bridge = SerialBridge(serial_port, args.baud)
    app = create_app(bridge)

    import uvicorn

    config = uvicorn.Config(app, host=args.host, port=args.web_port, log_level="info")
    server = uvicorn.Server(config)

    loop = asyncio.new_event_loop()
    asyncio.set_event_loop(loop)
    bridge.start(loop)

    try:
        loop.run_until_complete(server.serve())
    finally:
        bridge.stop()
        loop.close()


if __name__ == "__main__":
    main()
