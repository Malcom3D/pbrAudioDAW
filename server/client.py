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
Reference TCP client for the pbrAudioDAW socket server.

Usage from Blender::

    from pbrAudioDAW.server.client import PbrAudioClient

    cli = PbrAudioClient("127.0.0.1", 8765)
    cli.hello(client="blender")
    cli.on_event = lambda ev: print("event:", ev)

    print(cli.cd("objects/rigidbody/3"))
    print(cli.ls())

    # # Push selection from the 3D viewport into the DAW
    cli.select("objects/rigidbody/3", source="3d",
               metadata={"vertex_id": 42, "world_pos": [0.1, 0.2, 0.3]})

    # React to playback events asynchronously while staying in the main loop
    cli.start_listener()          # spawns a background reader thread
    ...
    cli.stop_listener()
    cli.close()
"""

from __future__ import annotations

import json
import logging
import queue
import socket
import threading
import uuid
from dataclasses import dataclass, field
from typing import Any, Callable, Dict, List, Optional, Union

log = logging.getLogger(__name__)


@dataclass
class RemoteError(Exception):
    code: str
    message: str

    def __str__(self) -> str:
        return f"{self.code}: {self.message}"


class PbrAudioClient:
    """
    Blocking send / background-receive TCP client.

    - Request/response is synchronous by default; the caller blocks on
      ``send`` until the matching reply comes back.
    - ``start_listener`` spawns a thread that consumes events and
      dispatches them to ``on_event`` and to any registered subscribers
      via ``subscribe(callback, events=[...])``.
    """

    def __init__(self, host: str = "127.0.0.1", port: int = 8765,
                 timeout: float = 10.0):
        self._sock = socket.create_connection((host, port), timeout=timeout)
        self._sock.settimeout(None)  # we manage timeouts ourselves
        self._send_lock = threading.Lock()
        self._recv_thread: Optional[threading.Thread] = None
        self._stop = threading.Event()

        # request correlation: id -> (event, response)
        self._pending: Dict[str, threading.Event] = {}
        self._responses: Dict[str, Dict[str, Any]] = {}
        self._pending_lock = threading.Lock()
        self._next_id = 0

        # subscriber registry
        self._subs: List[tuple[Callable[[Dict[str, Any]], None], Optional[set]]] = []
        self._subs_lock = threading.Lock()

        # inbound event queue (when start_listener isn't running)
        self._events_q: "queue.Queue[Dict[str, Any]]" = queue.Queue(maxsize=4096)

        # user override
        self.on_event: Optional[Callable[[Dict[str, Any]], None]] = None

        # kick off the reader immediately; it dispatches replies.
        self._spawn_reader()

    # -- lifecycle -------------------------------------------------------
    def _spawn_reader(self) -> None:
        self._recv_thread = threading.Thread(
            target=self._reader_loop, name="PbrAudioClient-Rx", daemon=True
        )
        self._recv_thread.start()

    def start_listener(self) -> None:
        """Begin dispatching incoming events to subscribers."""
        # The reader already runs; a flag switch is enough for the
        # callback plumbing, so simply mark a boolean.
        self._dispatching = True
        if not hasattr(self, "_dispatch_thread") or not self._dispatch_thread.is_alive():
            self._dispatching = True
            self._dispatch_thread = threading.Thread(
                target=self._dispatch_loop, name="PbrAudioClient-Tx", daemon=True
            )
            self._dispatch_thread.start()

    # -- helpers ---------------------------------------------------------
    def _alloc_id(self) -> str:
        with self._pending_lock:
            self._next_id += 1
            return f"c-{uuid.uuid4().hex[:8]}-{self._next_id}"

    # -- reader / dispatcher --------------------------------------------
    def _reader_loop(self) -> None:
        buf = b""
        while not self._stop.is_set():
            try:
                chunk = self._sock.recv(65536)
            except OSError:
                break
            if not chunk:
                break
            buf += chunk
            while b"\n" in buf:
                raw, buf = buf.split(b"\n", 1)
                if not raw.strip():
                    continue
                try:
                    obj = json.loads(raw.decode("utf-8"))
                except Exception:
                    log.warning("bad payload: %r", raw[:64])
                    continue

                if "event" in obj:
                    self._enqueue_event(obj)
                elif "id" in obj:
                    self._complete_request(obj)
                else:
                    log.debug("stray message: %r", obj)

        # Unblock any outstanding waiters on shutdown.
        with self._pending_lock:
            for ev in self._pending.values():
                ev.set()

    def _complete_request(self, obj: Dict[str, Any]) -> None:
        rid = obj.get("id")
        if rid is None:
            return
        with self._pending_lock:
            waiter = self._pending.pop(rid, None)
            if waiter is not None:
                self._responses[rid] = obj
                waiter.set()

    def _enqueue_event(self, obj: Dict[str, Any]) -> None:
        try:
            self._events_q.put_nowait(obj)
        except queue.Full:
            log.warning("inbound event queue full; dropping")

    def _dispatch_loop(self) -> None:
        while self._stop.is_set() is False:
            try:
                ev = self._events_q.get(timeout=0.25)
            except queue.Empty:
                continue

            # 1) user-supplied single-callback override
            if self.on_event is not None:
                try:
                    self.on_event(ev)
                except Exception:
                    log.exception("on_event raised")

            # 2) registered subscriptions
            name = ev.get("event")
            with self._subs_lock:
                subs = list(self._subs)
            for cb, filt in subs:
                if filt is not None and name not in filt and "*" not in filt:
                    continue
                try:
                    cb(ev)
                except Exception:
                    log.exception("subscriber raised")

    # -- rpc -------------------------------------------------------------
    def send(self, cmd: str, args: Optional[Dict[str, Any]] = None,
             timeout: float = 10.0) -> Any:
        rid = self._alloc_id()
        waiter = threading.Event()
        with self._pending_lock:
            self._pending[rid] = waiter

        payload = {"id": rid, "cmd": cmd, "args": args or {}}
        line = (json.dumps(payload, separators=(",", ":")) + "\n").encode("utf-8")

        with self._send_lock:
            try:
                self._sock.sendall(line)
            except OSError as e:
                with self._pending_lock:
                    self._pending.pop(rid, None)
                raise RuntimeError(f"send failed: {e}")

        if not waiter.wait(timeout=timeout):
            with self._pending_lock:
                self._pending.pop(rid, None)
            raise TimeoutError(f"no reply to {cmd!r} within {timeout}s")

        with self._pending_lock:
            reply = self._responses.pop(rid, None)
        if reply is None:
            raise RuntimeError("connection closed while awaiting reply")
        if not reply.get("ok", False):
            err = reply.get("error") or {}
            raise RemoteError(err.get("code", "internal"),
                              err.get("message", "unknown error"))
        return reply.get("result")

    # -- convenience wrappers -------------------------------------------
    def hello(self, client: str = "python") -> Dict[str, Any]:
        return self.send("hello", {"version": 1, "client": client})

    def ping(self, echo: Any = None) -> Dict[str, Any]:
        return self.send("ping", {"echo": echo})

    def pwd(self) -> Dict[str, Any]:
        return self.send("pwd")

    def cd(self, path: Optional[str]) -> Dict[str, Any]:
        return self.send("cd", {"path": path})

    def ls(self, path: Optional[str] = None) -> Dict[str, Any]:
        return self.send("ls", {"path": path})

    def tree(self, path: Optional[str] = None,
             max_depth: int = 3) -> Dict[str, Any]:
        return self.send("tree", {"path": path, "max_depth": max_depth})

    def play(self, path: str, unprocessed: bool = False) -> Dict[str, Any]:
        return self.send("play", {"path": path, "unprocessed": unprocessed})

    def stop(self) -> Dict[str, Any]:
        return self.send("stop")

    def playback_status(self) -> Dict[str, Any]:
        return self.send("playback.status")

    def select(self, path: str, source: str = "3d",
               metadata: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        return self.send("select", {
            "path": path, "source": source, "metadata": metadata or {},
        })

    def text(self, line: str) -> Dict[str, Any]:
        return self.send("text", {"line": line})

    def subscribe(self, events: List[str]) -> Dict[str, Any]:
        return self.send("subscribe", {"events": events})

    def unsubscribe(self) -> Dict[str, Any]:
        return self.send("unsubscribe")

    # -- pub/sub from caller side ---------------------------------------
    def subscribe_callback(self,
                           callback: Callable[[Dict[str, Any]], None],
                           events: Optional[List[str]] = None) -> None:
        filt = set(events) if events else None
        with self._subs_lock:
            self._subs.append((callback, filt))

    # -- close -----------------------------------------------------------
    def close(self) -> None:
        self._stop.set()
        try:
            self._sock.shutdown(socket.SHUT_RDWR)
        except Exception:
            pass
        try:
            self._sock.close()
        except Exception:
            pass

    def __enter__(self) -> "PbrAudioClient":
        return self

    def __exit__(self, *exc) -> None:
        self.close()
