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
Minimal threaded TCP server that receives notifications from pbrAudioBlender.

The only message we care about in the first iteration is:

    "Select object: <blender_object_name>"

(see ``pbrAudioBlender/handlers/__init__.py::socket_object_selection_handler``).

The server replies with a fixed ack, as required by the Blender side
(`SocketServerManager.send` just fires and forgets, so the ack is only
for eventual debugging / protocol completeness).
"""

import socket
import threading
from enum import Enum
from typing import Callable, Optional, Tuple


class SocketServerStatus(str, Enum):
    DISABLED = "disabled"
    RUNNING = "running"
    ERROR = "error"


class SocketServer:
    """
    Thread-safe, single-client-at-a-time TCP server.

    The public surface is designed to be driven from the REPL:
        server.start(host, port)
        server.stop()
        server.get_status()
        server.get_client_address()
    """

    _ACK = b"Thank you for connecting"
    _RECV_SIZE = 4096

    def __init__(self, on_select_object: Optional[Callable[[str], None]] = None):
        # User callback: invoked with the bare Blender object name.
        self._on_select_object = on_select_object

        self._lock = threading.RLock()
        self._thread: Optional[threading.Thread] = None
        self._server_socket: Optional[socket.socket] = None
        self._client_socket: Optional[socket.socket] = None
        self._client_address: Optional[Tuple[str, int]] = None
        self._status: SocketServerStatus = SocketServerStatus.DISABLED
        self._running = False
        self._address: Optional[Tuple[str, int]] = None
        self._last_error: str = ""

    # ------------------------------------------------------------------ #
    # Status helpers
    # ------------------------------------------------------------------ #
    def get_status(self) -> SocketServerStatus:
        return self._status

    def get_address(self) -> str:
        if self._address is not None:
            return f"{self._address[0]}:{self._address[1]}"
        return ""

    def get_client_address(self) -> str:
        if self._client_address is not None:
            return f"{self._client_address[0]}:{self._client_address[1]}"
        return ""

    def get_last_error(self) -> str:
        return self._last_error

    def is_client_connected(self) -> bool:
        with self._lock:
            return self._client_socket is not None

    # ------------------------------------------------------------------ #
    # Lifecycle
    # ------------------------------------------------------------------ #
    def start(self, host: str = "localhost", port: int = 55555) -> Tuple[bool, str]:
        with self._lock:
            if self._running:
                return False, "Socket server already running"

            try:
                sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
                sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
                sock.bind((host, port))
                sock.listen(20)
                sock.settimeout(0.5)  # so we can poll `_running` on stop()
            except OSError as e:
                self._status = SocketServerStatus.ERROR
                self._last_error = str(e)
                return False, f"Could not bind {host}:{port} ({e})"

            self._server_socket = sock
            self._address = (host, port)
            self._running = True
            self._status = SocketServerStatus.RUNNING
            self._last_error = ""
            self._thread = threading.Thread(target=self._accept_loop, daemon=True, name="pbrAudioDAW-socket")
            self._thread.start()

            return True, f"Listening on {host}:{port}"

    def stop(self) -> None:
        with self._lock:
            self._running = False
            self._close_client_locked()
            if self._server_socket is not None:
                try:
                    self._server_socket.close()
                except OSError:
                    pass
                self._server_socket = None
            thread = self._thread
            self._thread = None
            self._status = SocketServerStatus.DISABLED
            self._client_address = None

        # Join outside of the lock to avoid deadlocks.
        if thread is not None and thread.is_alive():
            thread.join(timeout=2.0)

    # ------------------------------------------------------------------ #
    # Background worker
    # ------------------------------------------------------------------ #
    def _accept_loop(self) -> None:
        while self._running:
            server_socket = self._server_socket
            if server_socket is None:
                break

            try:
                client_socket, addr = server_socket.accept()
            except socket.timeout:
                continue
            except OSError:
                # Socket was closed on stop().
                break

            with self._lock:
                self._client_s_socket = client_socket
                self._client_address = addr

            try:
                self._handle_client(client_socket)
            except Exception as e:
                self._last_error = str(e)
            finally:
                self._close_client_locked()

        # Mark as stopped if we exited because the server was shut down.
        with self._lock:
            if self._status == SocketServerStatus.RUNNING:
                self._status = SocketServerStatus.DISABLED

    def _handle_client(self, client_socket: socket.socket) -> None:
        client_socket.settimeout(0.5)
        while self._running:
            try:
                data = client_socket.recv(self._RECV_SIZE)
            except socket.timeout:
                continue
            except OSError:
                break

            if not data:
                break

            message = data.decode(errors="replace").strip()
            if not message:
                continue

            for line in message.splitlines():
                self._dispatch(line.strip())
                try:
                    client_socket.sendall(self._ACK)
                except OSError:
                    pass

    # ------------------------------------------------------------------ #
    # Message handling
    # ------------------------------------------------------------------ #
    def _dispatch(self, line: str) -> None:
        # Protocol from pbrAudioBlender:
        #   "Select object: <name>"
        if line.startswith("Select object:"):
            _, _, name = line.partition(":")
            name = name.strip()
            if name and self._on_select_object is not None:
                try:
                    self._on_select_object(name)
                except Exception as e:
                    self._last_error = f"callback failed: {e}"

    # ------------------------------------------------------------------ #
    def _close_client_locked(self) -> None:
        sock = self._client_socket
        self._client_socket = None
        if sock is not None:
            try:
                sock.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass
            try:
                sock.close()
            except OSError:
                pass
