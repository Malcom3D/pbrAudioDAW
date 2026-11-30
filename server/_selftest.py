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

```python
"""
In-process smoke test:

    python -m pbrAudioDAW.server._selftest

Spins up a Server on port 0 with stubbed browser/playback, then drives
it through a client.
"""

from __future__ import annotations

import threading
import time
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional

from .client import PbrAudioClient
from .events import EventBus
from .protocol import EventName
from .server import Server, ServerConfig

# -- minimal duck-typed stubs ------------------------------------------------
@dataclass
class _Entry:
    name: str
    path: List[str]
    kind: str
    extra: str = ""
    meta: Any = None

class _FakeBrowser:
    def __init__(self):
        self._cwd: List[str] = []

    def cwd_(self):
        return list(self._cwd)

    cwd = property(lambda self: list(self._cwd))
    def pwd(self): return "/" + "/".join(self._cwd) if self._cwd else "/"

    def _resolve_arg(self, arg):
        if arg is None:
            return list(self._cwd)
        if arg.startswith("/"):
            return arg.strip("/").split("/") if arg.strip("/") else []
        return list(self._cwd) + arg.split("/")

    def _children(self, path):
        if len(path) == 0:
            return [_Entry("objects", ["objects"], "collection"), _Entry("sources", ["sources"], "collection")]
        if path == ["objects"]:
            return [_Entry("rigidbody", ["objects", "rigidbody"], "engine")]
        if path == ["objects", "rigidbody"]:
            return [_Entry("0", ["objects", "rigidbody", "0"], "object")]
        if path == ["objects", "rigidbody", "0"]:
            return [_Entry("body", ["objects", "rigidbody", "0", "body"], "track")]
        return []

    def ls(self, path=None):
        return self._children(self._resolve_arg(path))

    def cd(self, target):
        if target is None:
            self._cwd = []
        else:
            self._cwd = self._resolve_arg(target)
        return list(self._cwd)

    def parse_signal_path(self, arg):
        path = self._resolve_arg(arg)
        if len(path) < 4:
            raise ValueError("path must reach a track")
        return (path[0], path[1], int(path[2]),
                path[3], path[4] if len(path) >= 5 else None)

class _FakePlayback:
    def __init__(self):
        self._buffer = None
        self._cursor = 0

    def prepare(self, spec, unprocessed=False):
        import numpy as np
        self._buffer = np.zeros((1, 4800), dtype="float32")
        self._cursor = 0
        return self._buffer.shape[1]

    def play_prepared(self, block=True, duration_seconds=None):
        time.sleep(0.05)
        if self._buffer is not None:
            self._cursor = self._buffer.shape[1]

    def stop(self):
        self._buffer = None
        self._cursor = 0

def _run() -> None:
    bus = EventBus()
    srv = Server(
        config=ServerConfig(host="127.0.0.1", port=0),
        browser=_FakeBrowser(),
        playback=_FakePlayback(),
        storage=type("S", (), {"_backend": None})(),
        bus=bus,
    )
    host, port = srv.start()
    print(f"server up at {host}:{port}")

    c = PbrAudioClient(host, port)
    print("hello:", c.hello())

    c.subscribe_callback(lambda ev: print("EVT:", ev["event"], ev["data"]),
                         events=["*"])

    print("ls /:", c.ls("/"))
    print("cd    :", c.cd("/objects/rigidbody/0"))
    print("ls .  :", c.ls())
    print("play  :", c.play("body"))
    time.sleep(0.15)
    print("status:", c.playback_status())

    c.select("/objects/rigidbody/0", source="3d", metadata={"vertex_id": 12})
    time.sleep(0.1)
    c.close()

    srv.stop()


if __name__ == "__main__":
    _run()
