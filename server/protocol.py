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
Wire protocol for the pbrAudioDAW socket server.

Transport
---------
TCP, one JSON object per line (UTF-8, newline-terminated).

Request envelope (client -> server)::

    {"id": <int|str>, "cmd": "<name>", "args": {...}}

Response envelope (server -> client)::

    {"id": <int|str>, "ok": true,  "result": <any>}
    {"id": <int|str>, "ok": false, "error": {"code": "<str>", "message": "<str>"}}

Unsolicited events (server -> client, no `id`)::

    {"event": "<name>", "data": {...}}

All responses to a request echo the request's's ``id`` so clients can
correlate.  Events have no ``id`` field.

Version
-------
The client client should send ``{"cmd": "hello", "args": {"version": 1, "client": "..."}}``
after connecting.  The server replies with its capabilities.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional

PROTOCOL_VERSION = 1

# ---------------------------------------------------------------------------
# Error codes (stable identifiers – clients may branch on them)
# ---------------------------------------------------------------------------
class ErrorCode:
    BAD_REQUEST = "bad_request"
    UNKNOWN_COMMAND = "unknown_command"
    NOT_FOUND = "not_found"
    INVALID_PATH = "invalid_path"
    NOT_A_DIRECTORY = "not_a_directory"
    NO_SIGNAL = "no_signal"
    PLAYBACK = "playback_error"
    INTERNAL = "internal_error"

# ---------------------------------------------------------------------------
# Envelopes
# ---------------------------------------------------------------------------
@dataclass
class Request:
    id: Any = None
    cmd: str = ""
    args: Dict[str, Any] = field(default_factory=dict)

    @classmethod
    def from_json(cls, obj: Dict[str, Any]) -> "Request":
        if not isinstance(obj, dict):
            raise ValueError("request must be a JSON object")
        cmd = obj.get("cmd")
        if not isinstance(cmd, str) or not cmd:
            raise ValueError("request.cmd must be a non-empty string")
        args = obj.get("args") or {}
        if not isinstance(args, dict):
            raise ValueError("request.args must be an object")
        return cls(id=obj.get("id"), cmd=cmd, args=args)

@dataclass
class Response:
    id: Any = None
    ok: bool = True
    result: Any = None
    error: Optional[Dict[str, str]] = None

    def to_json(self) -> Dict[str, Any]:
        base: Dict[str, Any] = {"id": self.id, "ok": self.ok}
        if self.ok:
            base["result"] = self.result
        else:
            base["error"] = self.error or {
                "code": ErrorCode.INTERNAL,
                "message": "unknown error",
            }
        return base

@dataclass
class Event:
    name: str
    data: Dict[str, Any] = field(default_factory=dict)

    def to_json(self) -> Dict[str, Any]:
        return {"event": self.name, "data": self.data}

# ---------------------------------------------------------------------------
# Event names
# ---------------------------------------------------------------------------
class EventName:
    PATH_CHANGED = "path.changed"
    PLAYBACK_STARTED = "playback.started"
    PLAYBACK_STOPPED = "playback.stopped"
    PLAYBACK_PROGRESS = "playback.progress"     # periodic ticks
    SELECTION_CHANGED = "selection.changed"     # 3D -> DAW highlight
    CLIENT_HELLO = "client.hello"
    CLIENT_BYE = "client.bye"

# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------
def encode_line(obj: Dict[str, Any]) -> bytes:
    return (json.dumps(obj, separators=(",", ":"), default=_json_default) + "\n").encode("utf-8")

def decode_line(raw: bytes | str) -> Dict[str, Any]:
    s = raw.decode("utf-8") if isinstance(raw, (bytes, bytearray)) else raw
    obj = json.loads(s)
    if not isinstance(obj, dict):
        raise ValueError("top-level JSON value must be an object")
    return obj

def _json_default(o: Any):
    # numpy scalars sneak in via BrowserEntry.meta sometimes.
    try:
        import numpy as np
        if isinstance(o, np.generic):
            return o.item()
        if isinstance(o, np.ndarray):
            return o.tolist()
    except Exception:
        pass
    if hasattr(o, "to_dict"):
        return o.to_dict()
    return str(o)
