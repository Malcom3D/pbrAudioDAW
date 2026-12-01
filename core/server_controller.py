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
Server lifecycle controller for the pbrAudioDAW REPL.

Owns an optional `Server` instance and manages its lifecycle with a
thread-safe start/stop/status API. The REPL's `server` command drives
this controller; `__main__.py` may also use it so that the "-–server"
CLI flag and the in-app `server start` command share one code path.
"""

from __future__ import annotations

import threading
from dataclasses import dataclass, field
from typing import Optional, Tuple

from ..server.events import EventBus
from ..server.server import Server, ServerConfig


def parse_address(address: str, default_host: str = "127.0.0.1") -> Tuple[str, int]:
    """
    Parse an "address:port" string into (host, port).

    Accepts:
        "127.0.0.1:8765"
        "0.0.0.0:0"        (0 = ephemeral, useful for tests)
        ":8765"            (host defaults to `default_host`)
        "8765"             (port only, host defaults to `default_host`)
    """
    if not isinstance isinstance(address, str) or not address.strip():
        raise ValueError("address must be a non-empty 'host:port' string")

    address = address.strip()

    # Port-only form
    if ":" not in address:
        try:
            port = int(address)
        except ValueError as e:
            raise ValueError(f"invalid port {address!r}") from e
        return default_host, port

    host, port_str = address.rsplit(":", 1)
    host = host.strip() or default_host
    try:
        port = int(port_str)
    except ValueError as e:
        raise ValueError(f"invalid port {port_str!r}") from e

    if not (0 <= port <= 65535):
        raise ValueError(f"port {port} out of range 0..65535")
    return host, port


@dataclass
class ServerController:
    """
    Owns at most one Server instance and serialises its lifecycle.

    Not thread-safe by default for concurrent `start` calls from different
    threads — but the REPL is single-threaded, and `start`/`stop` are
    guarded by an internal lock so the audio callback path can be safe.
    """
    browser: object
    playback: object
    storage: object

    bus: EventBus = field(default_factory=EventBus, init=False)
    _server: Optional[Server] = field(default=None, init=False, repr=False)
    _host: Optional[str] = field(default=None, init=False, repr=False)
    _port: Optional[int] = field(default=None, init=False, repr=False)
    _lock: threading.RLock = field(default_factory=threading.RLock, init=False, repr=False)

    # ------------------------------------------------------------------
    # Introspection
    # ------------------------------------------------------------------
    @property
    def running(self) -> bool:
        with self._lock:
            return self._server is not None

    @property
    def address(self) -> Optional[Tuple[str, int]]:
        with self._lock:
            if self._server is None:
                return None
            return (self._host, self._port)

    def status(self) -> dict:
        with self._lock:
            running = self._server is not None
            return {
                "running": running,
                "host": self._host if running else None,
                "port": self._port if running else None,
                "address": f"{self._host}:{self._port}" if running else None,
            }

    # ------------------------------------------------------------------
    # Lifecycle
    # ------------------------------------------------------------------
    def start(self, address: str) -> Tuple[str, int]:
        """
        Start a server on the given 'host:port'. If one is already
        running on the same address, that's a no-op; on a different
        address it raises (stop it first).
        """
        host, port = parse_address(address)

        with self._lock:
            if self._server is not None:
                if (self._host, self._port) == (host, port):
                    return (self._host, self._port)
                raise RuntimeError(
                    f"a server is already running on {self._host}:{self._port}; "
                    f"run `server stop` first"
                )

            server = Server(
                config=ServerConfig(host=host, port=port),
                browser=self.browser,
                playback=self.playback,
                storage=self.storage,
                bus=self.bus,
            )
            actual_host, actual_port = server.start()

            self._server = server
            self._host = actual_host
            self._port = int(actual_port)
            return (actual_host, int(actual_port))

    def stop(self) -> bool:
        """
        Stop the running server. Returns True if one was stopped.
        """
        with self._lock:
            server = self._server
            self._server = None
            self._host = None
            self._port = None

        if server is None:
            return False

        try:
            server.stop()
        except Exception:
            # Stop is best-effort; never crash the REPL on a socket error.
            pass
        return True

    # ------------------------------------------------------------------
    def close(self) -> None:
        """Alias for stop(), so this object can be used as a resource."""
        self.stop()
