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
Bridge between pbrAudioDAW and a running pbrAudioBlender instance.

Responsibilities
----------------
- Track connection state of the Blender peer (via ``SocketServer``).
- Translate a Blender object name to ``(collection, engine, obj_idx)``.
- Send playback commands (``animation_play``, ``animation_stop``,
  ``frame <n>``) back over the same TCP connection.
"""

import socket
import threading
from dataclasses import dataclass
from enum import Enum
from typing import Callable, Dict, List, Optional, Tuple

from ..net.socket_server import SocketServer

class BridgeStatus(str, Enum):
    DISCONNECTED = "disconnected"
    CONNECTED = "connected"

@dataclass
class BlenderCommand:
    """A simple command to send to the Blender side."""
    verb: str
    args: Optional[str] = None

    def serialize(self) -> bytes:
        line = self.verb if not self.args else f"{self.verb} {self.args}"
        return (line + "\n").encode("utf-8")


class BlenderBridge:
    """
    High-level façade around ``SocketServer`` plus a reply channel.

    Notes
    -----
    ``SocketServer`` currently only *receives*. To send commands back we
    reuse the still-open client socket. This is exposed via a small
    ``send_command`` method that resolves the live socket under the
    server's lock, so no separate connection is required.

    The bridge is intentionally passive: it does not own the socket
    lifecycle. Call ``attach(server)`` once to bind it.
    """

    def __init__(self,
                 on_selection: Optional[Callable[[str], None]] = None):
        self._server: Optional[SocketServer] = None
        self._status: BridgeStatus = BridgeStatus.DISCONNECTED
        self._lock = threading.RLock()
        self._on_selection = on_selection
        # Populated by ``set_object_lookup``; maps blender name -> path tuple
        self._object_lookup: Dict[str, Tuple[str, str, int]] = {}

    # ------------------------------------------------------------------ #
    # Lifecycle
    # ------------------------------------------------------------------ #
    def attach(self, server: SocketServer) -> None:
        """Bind to a running ``SocketServer`` and register callbacks."""
        with self._lock:
            self._server = server
        # Route incoming messages here.
        server._on_select_object = self._handle_select_object  # noqa: SLF001

    def set_object_lookup(self,
                          mapping: Dict[str, Tuple[str, str, int]]) -> None:
        """
        Populate ``{blender_object_name: (collection, engine, obj_idx)}``.

        ``obj_idx`` is the *pbrAudio* numeric id used by pbrAudioStorage,
        not the Blender object name.
        """
        with self._lock:
            self._object_lookup = dict(mapping)

    def resolve_object(self, name: str) -> Optional[Tuple[str, str, int]]:
        with self._lock:
            return self._object_lookup.get(name)

    # ------------------------------------------------------------------ #
    # Status
    # ------------------------------------------------------------------ #
    def get_status(self) -> BridgeStatus:
        if self._server is None:
            return BridgeStatus.DISCONNECTED
        connected = self._server.is_client_connected()
        self._status = (
            BridgeStatus.CONNECTED if connected
            else BridgeStatus.DISCONNECTED
        )
        return self._status

    def is_connected(self) -> bool:
        return self.get_status() == BridgeStatus.CONNECTED

    # ------------------------------------------------------------------ #
    # Sending commands to Blender
    # ------------------------------------------------------------------ #
    def send_command(self, command: BlenderCommand) -> bool:
        """
        Send a command over the current client socket.

        Returns False if no client is connected or the send failed; the
        caller (usually ``PlaybackEngine``) treats this as a no-op.
        """
        if self._server is None:
            return False

        # Grab the live socket under the server's lock.
        with self._server._lock:  # noqa: SLF001
            client = self._server._client_socket  # noqa: SLF001
            if client is None:
                return False
            try:
                client.sendall(command.serialize())
                return True
            except OSError:
                return False

    def send_play(self) -> bool:
        return self.send_command(BlenderCommand("animation_play"))

    def send_stop(self) -> bool:
        return self.send_command(BlenderCommand("animation_stop"))

    def send_frame(self(self, frame: int) -> bool:
        return self.send_command(BlenderCommand("frame", str(int(frame))))

    # ------------------------------------------------------------------ #
    # Callback from the socket server
    # ------------------------------------------------------------------ #
    def _handle_select_object(self, name: str) -> None:
        if self._on_selection is not None:
            self._on_selection(name)
