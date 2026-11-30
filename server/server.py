# Copyright (C) 2025 Malcom3D <malcom3d.gpl@gmail.com>
#
# This file is part of pbrAudio.
#
# pbrAudio is free software: you can redistribute it and/or modify
# it under the terms of the GNU General Public License as published by
# the Free Software Foundation, either version 3 of the License, or
# (at your option) any later version.
#
# pbrAudio is distributed in the hope that it will be useful,
# but WITHOUT ANY WARRANTY; without even the implied warranty of
# MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE.  See the
# GNU General Public License for more details.
#
# You should have received a copy of the GNU General Public License
# along with pbrAudio.  If not, see <https://www.gnu.org/licenses/>.
# SPDX-License-Identifier: GPL-3.0-or-later

"""
TCP server: one JSON object per line.

Threading model
---------------
- ``accept`` loop on the server thread.
- One reader thread per connection (blocking ``readline``).
- One writer thread per connection (drains socket write queue).
- Playback start/stop happen on the reader thread (sounddevice streams
  are thread-safe to create/stop, and blocking playback is handled with
  a timeout on the writer path).

The server NEVER blocks in the audio callback: events are published to
the EventBus, which is drained by its own thread.
"""

from __future__ import annotations

import logging
import queue
import socket
import threading
import time
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Tuple

from .commands import StructuredCommands
from .events import EventBus
from .protocol import (
    PROTOCOL_VERSION,
    ErrorCode,
    Event,
    EventName,
    Request,
    Response,
    decode_line,
    encode_line,
)

log = logging.getLogger(__name__)


@dataclass
class ServerConfig:
    host: str = "127.0.0.1"
    port: int = 8765
    backlog: int = 16
    read_timeout: float = 30.0            # seconds; 0 disables
    max_line_bytes: int = 4 * 1024 * 1024 # JSON-line cap (fits big param dumps)


class ClientConnection:
    """One peer.  Owns its socket, reader thread, writer thread, subscription."""

    def __init__(self, sock: socket.socket, addr: Tuple[str, int],
                 bus: EventBus, commands: StructuredCommands, cfg: ServerConfig):
        self.sock = sock
        self.addr = addr
        self._bus = bus
        self._commands = commands
        self._cfg = cfg
        self._write_q: "queue.Queue[Dict[str, Any]]" = queue.Queue(maxsize=4096)
        self._close = threading.Event()
        self._events_out: "queue.Queue[Event]" = queue.Queue(maxsize=1024)
        self._sub_id: Optional[int] = None

    # -- lifecycle -------------------------------------------------------
    def start(self) -> None:
        self._sub_id = self._bus.subscribe(
            events={"*"}, out_queue=self._events_out
        )
        threading.Thread(target=self._reader, name=f"Conn-{self.addr[1]}-r", daemon=True).start()
        threading.Thread(target=self._writer, name=f"Conn-{self.addr[1]}-w", daemon=True).start()

    def stop(self) -> None:
        self._close.set()
        if self._sub_id is not None:
            self._bus.unsubscribe(self._sub_id)
            self._sub_id = None
        try:
            self.sock.shutdown(socket.SHUT_RDWR)
        except Exception:
            pass
        try:
            self.sock.close()
        except Exception:
            pass

    # -- writer ----------------------------------------------------------
    def _writer(self) -> None:
        while not self._close.is_set():
            # Priority: request replies first, then events.
            payload = None
            try:
                payload = self._write_q.get(timeout=0.05)
            except queue.Empty:
                pass
            if payload is None:
                # Drain event queue
                try:
                    ev = self._events_out.get_nowait()
                    payload = ev.to_json()
                except queue.Empty:
                    continue
            try:
                self.sock.sendall(encode_line(payload))
            except OSError:
                self._close.set()
                return

    def _send(self, obj: Dict[str, Any]) -> None:
        try:
            self._write_q.put_nowait(obj)
        except queue.Full:
            log.warning("write queue full for %s, dropping reply", self.addr)

    # -- reader ----------------------------------------------------------
    def _reader(self) -> None:
        try:
            self.sock.settimeout(self._cfg.read_timeout if self._cfg.read_timeout > 0 else None)
        except OSError:
            return

        buffer = b""
        try:
            while not self._close.is_set():
                try:
                    chunk = self.sock.recv(65536)
                except socket.timeout:
                    log.info("client %s idle, closing", self.addr)
                    break
                except OSError:
                    break
                if not chunk:
                    break
                buffer += chunk
                if len(buffer) > self._cfg.max_line_bytes:
                    log.warning("client %s exceeded line cap", self.addr)
                    break
                while b"\n" in buffer:
                    raw, buffer = buffer.split(b"\n", 1)
                    if not raw.strip():
                        continue
                    self._handle_line(raw)
        finally:
            self._close.set()
            try:
                self.sock.shutdown(socket.SHUT_RDWR)
            except Exception:
                pass

    # -- dispatch --------------------------------------------------------
    def _handle_line(self, raw: bytes) -> None:
        req_id = None
        try:
            obj = decode_line(raw)
            req = Request.from_json(obj)
            req_id = req.id
            result = self._commands.dispatch(req, client=self)
            self._send(Response(id=req.id, ok=True, result=result).to_json())
        except Exception as e:
            log.debug("dispatch error", exc_info=True)
            code = getattr(e, "code", ErrorCode.INTERNAL)
            self._send(Response(id=req_id, ok=False, error={
                "code": code, "message": str(e),
            }).to_json())


@dataclass
class Server:
    """
    Public entry point.

    Usage::

        srv = Server(config=srv_cfg, browser=browser, playback=playback,
                     storage=storage)
        srv.start()        # non-blocking
        ...
        srv.stop()
    """
    config: ServerConfig
    browser: Any
    playback: Any
    storage: Any
    bus: EventBus = field(default_factory=EventBus)

    _sock: Optional[socket.socket] = field(default=None, init=False, repr=False)
    _clients: List[ClientConnection] = field(default_factory=list, init=False, repr=False)
    _clients_lock: threading.Lock = field(default_factory=threading.Lock, init=False, repr=False)
    _stop: threading.Event = field(default_factory=threading.Event, init=False, repr=False)
    _thread: Optional[threading.Thread] = field(default=None, init=False, repr=False)

    def __post_init__(self):
        self._commands = StructuredCommands(
            browser=self.browser,
            playback=self.playback,
            storage=self.storage,
            bus=self.bus,
        )

    # -- public ----------------------------------------------------------
    def start(self) -> Tuple[str, int]:
        self._sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self._sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self._sock.bind((self.config.host, self.config.port))
        self._sock.listen(self.config.backlog)
        # Discover actual port if we bound to 0 (useful for tests).
        actual_host, actual_port = self._sock.getsockname()
        log.info("pbrAudioDAW server listening on %s:%d", actual_host, actual_port)
        self._thread = threading.Thread(target=self._accept_loop,
                                        name="TLSServer", daemon=True)
        self._thread.start()
        return actual_host, actual_port

    def stop(self) -> None:
        self._stop.set()
        try:
            if self._sock is not None:
                self._sock.close()
        except Exception:
            pass
        with self._clients_lock:
            clients = list(self._clients)
            self._clients.clear()
        for c in clients:
            c.stop()
        self.bus.close()
        if self._thread is not None:
            self._thread.join(timeout=2.0)

    # -- alias so it drops in like a thread ------------------------------
    def join(self) -> None:
        if self._thread is not None:
            self._thread.join()

    # -- internal --------------------------------------------------------
    def _accept_loop(self) -> None:
        while not self._stop.is_set():
            try:
                sock, addr = self._sock.accept()
            except OSError:
                break
            log.info("client connected: %s", addr)
            client = ClientConnection(sock, addr, self.bus, self._commands, self.config)
            with self._clients_lock:
                self._clients.append(client)
            client.start()

    # -- push from the DAW side -----------------------------------------
    def publish_event(self, event: Event) -> None:
        """Called by the TUI / PlaybackEngine to broadcast."""
        self.bus.publish(event)
