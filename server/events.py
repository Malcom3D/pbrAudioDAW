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
Thread-safe event fan-out.

The audio callback and REPL are producers of events.  Sockets are
consumers.  Neither can block the other, so the flow is::

    producer -> EventBus.publish(event)   (queue, non-blocking)
                    |
                    v
         writer thread drains queue -> per-subscriber write queues
                    |
                    v
         per-connection thread flushes to socket
"""

from __future__ import annotations

import logging
import queue
import threading
from dataclasses import dataclass, field
from typing import Any, Callable, Dict, List, Optional, Set

from .protocol import Event

log = logging.getLogger(__name__)

@dataclass
class Subscription:
    """One connected client's interest filter."""
    events: Set[str] = field(default_factory=set)
    # Optional predicate over the event; broadcast() also checks ``events``.
    predicate: Optional[Callable[[Event], bool]] = None

    def matches(self, event: Event) -> bool:
        if self.events and event.name not in self.events and "*" not in self.events:
            return False
        if self.predicate is not None:
            try:
                return bool(self.predicate(event))
            except Exception:
                return False
        return True

class EventBus:
    """
    Thread-safe publish/subscribe hub.

    ``publish`` never blocks: it appends to an internal queue that a
    background thread drains.  Each subscriber has its own bounded queue;
    slow subscribers drop events (we do NOT let a stalled Blender freeze
    the audio engine).
    """

    def __init__(self, max_queue: int = 4096):
        self._queue: "queue.Queue[Callable[[], None]]" = queue.Queue(maxsize=max_queue)
        self._subs_lock = threading.Lock()
        self._subs_out: Dict[int, "queue.Queue[Event]"] = {}
        self._subs_meta: Dict[int, Subscription] = {}
        self._next_sub_id = 0
        self._stop = threading.Event()
        self._thread = threading.Thread(
            target=self._run, name="EventBusDispatcher", daemon=True
        )
        self._thread.start()

    # -- subscriptions ---------------------------------------------------
    def subscribe(self, events: Optional[Set[str]] = None, predicate: Optional[Callable[[Event], bool]] = None, out_queue: Optional["queue.Queue[Event]"] = None) -> int:
        """
        Register a subscriber.  Returns a subscription id.

        The caller owns ``out_queue`` (e.g. a socket's write queue).  When
        ``out_queue`` is ``None`` we allocate one and the caller must drain
        it manually via ``drain(sub_id)``.
        """
        if out_queue is None:
            out_queue = queue.Queue(maxsize=1024)
        sub_id = self._alloc_id()
        with self._subs_lock:
            self._subs_out[sub_id] = out_queue
            self._subs_meta[sub_id] = Subscription(events=set(events or set()), predicate=predicate)
        return sub_id

    def unsubscribe(self, sub_id: int) -> None:
        with self._subs_lock:
            self._subs_out.pop(sub_id, None)
            self._subs_meta.pop(sub_id, None)

    def drain(self, sub_id: int) -> "queue.Queue[Event]":
        """Return the queue associated with a subscription."""
        with self._subs_lock:
            return self._subs_out[sub_id]

    # -- publishing ------------------------------------------------------
    def publish(self, event: Event) -> None:
        """Enqueue an event.  Never blocks; drops if backlog is full."""
        try:
            self._queue.put_nowait(lambda: self._broadcast(event))
        except queue.Full:
            log.warning("EventBus backlog full, dropping event %s", event.name)

    def _broadcast(self, event: Event) -> None:
        with self._subs_lock:
            items = list(self._subs_out.items())
            meta = dict(self._subs_meta)

        for sub_id, q in items:
            sub = meta.get(sub_id)
            if sub is None or not sub.matches(event):
                continue
            try:
                q.put_nowait(event)
            except queue.Full:
                log.debug("subscriber %d queue full; dropping %s", sub_id, event.name)

    # -- lifecycle -------------------------------------------------------
    def _run(self) -> None:
        while not self._stop.is_set():
            try:
                fn = self._queue.get(timeout=0.25)
            except queue.Empty:
                continue
            try:
                fn()
            except Exception:
                log.exception("EventBus task failed")

    def close(self) -> None:
        self._stop.set()
               self._thread.join(timeout=2.0)

    def _alloc_id(self) -> int:
        with self._subs_lock:
            self._next_sub_id += 1
            return self._next_sub_id
