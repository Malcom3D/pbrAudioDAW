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
Structured command dispatcher for the socket server.

Two families of commands:

* **text commands** – any command already registered with
  :func:`pbrAudioDAW.core.commands.build_default_registry` (``cd``, ``ls``,
  ``play``, ...).  Dispatch:

      {"cmd": "cd", "args": {"path": "objects/rigidbody"}}

  The structured server translates ``args`` back into the positional
  form that the text command expects.

* **structured commands** – verbs that make no sense typed at a prompt
  (``hello``, ``get_tree``, ``playback.start``, ``subscribe``, ...).
  Dispatch:

      {"cmd": "playback.start", "args": {"path": "objects/rigidbody/3/body"}}
"""

from __future__ import annotations

import io
import logging
from dataclasses import dataclass
from typing import Any, Callable, Dict, List, Optional, TYPE_CHECKING

from ..core.browser_state import BrowserEntry, BrowserState
from ..core.commands import CommandContext, build_default_registry
from ..core.playback import PlaybackEngine

from .events import EventBus
from .protocol import (
    PROTOCOL_VERSION,
    ErrorCode,
    Event,
    EventName,
    Request,
)

if TYPE_CHECKING:
    from .server import ClientConnection

log = logging.getLogger(__name__)


class CommandError(Exception):
    """Raised by command handlers; carries a stable ``code``."""
    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code

# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------
def _entry_to_dict(e: BrowserEntry) -> Dict[str, Any]:
    meta = e.meta
    return {
        "name": e.name,
        "path": e.path,
        "kind": e.kind,
        "extra": e.extra,
        "meta": ({
            "data_type": meta.data_type,
            "default_behavior": meta.default_behavior,
            "sample_rate": getattr(meta, "sample_rate", None),
            "num_channels": getattr(meta, "num_channels", None),
            "num_samples": getattr(meta, "num_samples", None),
            "child_names": list(getattr(meta, "child_names", []) or []),
        } if meta is not None else None),
    }


# ---------------------------------------------------------------------------
# StructuredCommands
# ---------------------------------------------------------------------------
class StructuredCommands:
    def __init__(self, browser: BrowserState, playback: PlaybackEngine,
                 storage: Any, bus: EventBus):
        self.browser = browser
        self.playback = playback
        self.storage = storage
        self.bus = bus
        self._text_registry = build_default_registry()
        self._handlers: Dict[str, Callable[[Request, Optional["ClientConnection"]], Any]] = {
            "hello":           self._cmd_hello,
            "ping":            self._cmd_ping,
            "pwd":             self._cmd_pwd,
            "cd":              self._cmd_cd,
            "ls":              self._cmd_ls,
            "tree":            self._cmd_tree,
            "play":            self._cmd_play,
            "stop":            self._cmd_st_stop,
            "playback.start":  self._cmd_playback_start,
            "playback.stop":   self._cmd_playback_stop,
            "playback.status": self._cmd_playback_status,
            "select":          self._cmd_select,
            "get_meta":        self._cmd_get_meta,
            "subscribe":       self._cmd_subscribe,
            "unsubscribe":     self._cmd_unsubscribe,
            "text":            self._cmd_text,
        }

    # -- public ----------------------------------------------------------
    def dispatch(self, req: Request, client: Optional["ClientConnection"] = None) -> Any:
        handler = self._handlers.get(req.cmd)
        if handler is None:
            raise CommandError(
                ErrorCode.UNKNOWN_COMMAND,
                f"unknown command {req.cmd!r} (try `hello` or `help`)",
            )
        return handler(req, client)

    # -- text bridge -----------------------------------------------------
    def _cmd_text(self, req: Request, client) -> Dict[str, Any]:
        """``{"cmd":"text","args":{"line":"ls -l /objects"}}`` — passthrough."""
        line = req.args.get("line")
        if not isinstance(line, str) or not line.strip():
            raise CommandError(ErrorCode.BAD_REQUEST, "args.line must be a non-empty string")

        buf = io.StringIO()
        ctx = CommandContext(
            browser=self.browser,
            playback=self.playback,
            registry=self._text_registry,
            out=buf,
        )
        cont = self._text_registry.dispatch(ctx, line)
        return {"output": buf.getvalue(), "still_running": cont}

    # -- core ------------------------------------------------------------
    def _cmd_hello(self, req: Request, client) -> Dict[str, Any]:
        return {
            "version": PROTOCOL_VERSION,
            "server": "pbrAudioDAW",
            "commands": sorted(self._handlers.keys()),
            "events": [
                EventName.PATH_CHANGED,
                EventName.PLAYBACK_STARTED,
                EventName.PLAYBACK_STOPPED,
                EventName.PLAYBACK_PROGRESS,
                EventName.SELECTION_CHANGED,
            ],
        }

    def _cmd_ping(self, req: Request, client) -> Dict[str, Any]:
        return {"pong": True, "echo": req.args.get("echo")}

    def _cmd_pwd(self, req: Request, client) -> Dict[str, Any]:
        return {"path": self.browser.cwd, "pwd": self.browser.pwd()}

    def _cmd_cd(self, req: Request, client) -> Dict[str, Any]:
        target = req.args.get("path")
        try:
            new_path = self.browser.cd(target)
        except FileNotFoundError as e:
            raise CommandError(ErrorCode.NOT_FOUND, str(e))
        except IsADirectoryError as e:
            raise CommandError(ErrorCode.NOT_A_DIRECTORY, str(e))
        except ValueError as e:
            raise CommandError(ErrorCode.INVALID_PATH, str(e))

        self.bus.publish(Event(EventName.PATH_CHANGED,
                               {"path": new_path, "pwd": self.browser.pwd()}))
        return {"path": new_path, "pwd": self.browser.pwd()}

    def _cmd_ls(self, req: Request, client) -> Dict[str, Any]:
        target = req.args.get("path")
        try:
            entries = self.browser.ls(target)
        except FileNotFoundError as e:
            raise CommandError(ErrorCode.NOT_FOUND, str(e))
        return {
            "path": self.browser.cwd if target is None else target,
            "entries": [_entry_to_dict(e) for e in entries],
        }

    def _cmd_tree(self, req: Request, client) -> Dict[str, Any]:
        """Return the whole subtree as nested dicts (bounded depth)."""
        root = req.args.get("path")
        max_depth = int(req.args.get("max_depth", 3))

        def walk(path: List[str], depth: int) -> List[Dict[str, Any]]:
            if depth <= 0:
                return []
            entries = self.browser._children(path)
            out = []
            for e in entries:
                node = _entry_to_dict(e)
                node["children"] = walk(e.path, depth - 1) if e.kind != "signal" else []
                out.append(node)
            return out

        path = self.browser._resolve_arg(root) if root else self.browser.cwd

        if path is None:
            raise CommandError(ErrorCode.NOT_FOUND, f"unknown path {root!r}")
        return {"path": path, "tree": walk(path, max_depth)}

    # -- playback --------------------------------------------------------
    def _cmd_play(self, req: Request, client) -> Dict[str, Any]:
        arg = req.args.get("path")
        unprocessed = bool(req.args.get("unprocessed", False))
        if not arg:
            raise CommandError(ErrorCode.BAD_REQUEST, "args.path required")

        try:
            spec = self.browser.parse_signal_path(arg)
        except FileNotFoundError as e:
            raise CommandError(ErrorCode.NOT_FOUND, str(e))
        except ValueError as e:
            raise CommandError(ErrorCode.INVALID_PATH, str(e))

               try:
            n = self.playback.prepare(spec, unprocessed=unprocessed)
        except Exception as e:
            raise CommandError(ErrorCode.PLAYBACK, f"prepare failed: {e}")

        # Announce start, then block on play_prepared in a worker so we
        # don't hog the reader thread.
        import threading
        def _play_and_notify():
            self.bus.publish(Event(EventName.PLAYBACK_STARTED,
                                   {"path": arg, "samples": int(n)}))
            try:
                self.playback.play_prepared(block=True)
            finally:
                self.bus.publish(Event(EventName.PLAYBACK_STOPPED,
                                       {"path": arg}))
        threading.Thread(target=_play_and_notify, name="PlayWorker", daemon=True).start()
        return {"path": arg, "samples": int(n)}

    def _cmd_playback_start(self, req: Request, client) -> Dict[str, Any]:
        return self._cmd_play(req, client)

    def _cmd_playback_stop(self, req: Request, client) -> Dict[str, Any]:
        self.playback.stop()
        # The PlayWorker will emit PLAYBACK_STOPPED, but also emit here so
        # that a stop without a prior start still produces an event.
        self.bus.publish(Event(EventName.PLAYBACK_STOPPED, {"path": None}))
        return {"stopped": True}

    def _cmd_stop(self, req: Request, client) -> Dict[str, Any]:
        return self._cmd_playback_stop(req, client)

    def _cmd_playback_status(self, req: Request, client) -> Dict[str, Any]:
        buf = getattr(self.playback, "_buffer", None)
        cur = getattr(self.playback, "_cursor", 0)
        total = 0 if buf is None else int(buf.shape[1])
        return {
            "playing": bool(buf is not None),
            "cursor": int(cur),
                       "total_samples": total,
            "progress": (cur / total) if total else 0.0,
        }

    # -- selection -------------------------------------------------------
    def _cmd_select(self, req: Request, client) -> Dict[str, Any]:
        """
        Two-way binding for selection:

          {"cmd":"select","args":{"path":"objects/rigidbody/3","source":"3d"}}

        The ``source`` field lets us distinguish 3D-platform-driven
        selections (we don't echo back to them) from DAW-driven ones.
        A selection may include a ``metadata`` blob (e.g. vertex ids,
        position) that we carry through unchanged to the EventBus.
        """
        path = req.args.get("path")
        source = req.args.get("source", "external")
        metadata = req.args.get("metadata", {})
        if not path:
            raise CommandError(ErrorCode.BAD_REQUEST, "args.path required")

        try:
            resolved = self.browser._resolve_arg(path)
        except Exception as e:
            raise CommandError(ErrorCode.INVALID_PATH, str(e))
        if resolved is None:
            raise CommandError(ErrorCode.NOT_FOUND, f"unknown path {path!r}")

        # If this came from the 3D platform, also move the DAW cursor if
        # the path names a directory and the current path isn't inside it.
        if source == "3d" and resolved != self.browser.cwd:
            try:
                self.browser.cd(path)
            except Exception:
                pass  # signal path; leave cursor

        payload = {
            "path": resolved,
            "pwd": self.browser.pwd(),
            "source": source,
            "metadata": metadata,
        }
        self.bus.publish(Event(EventName.SELECTION_CHANGED, payload))
        return payload

    # -- introspection ---------------------------------------------------
    def _cmd_get_meta(self, req: Request, client) -> Dict[str, Any]:
        path = req.args.get("path")
        if not path:
            raise CommandError(ErrorCode.BAD_REQUEST, "args.path required")
        prefix = "/" + "/".join(str(s) for s in path.strip("/").split("/"))
        try:
            meta = self.storage._backend.get_meta(prefix)
        except Exception as e:
            raise CommandError(ErrorCode.NOT_FOUND, str(e))
        if meta is None:
            raise CommandError(ErrorCode.NOT_FOUND, prefix)
        return {
            "data_type": meta.data_type,
            "default_behavior": meta.default_behavior,
            "sample_rate": getattr(meta, "sample_rate", None),
            "num_channels": getattr(meta, "num_channels", None),
            "num_samples": getattr(meta, "num_samples", None),
            "child_names": list(getattr(meta, "child_names", []) or []),
            "child_indices": list(getattr(meta, "child_indices", []) or []),
        }

    # -- subscriptions ---------------------------------------------------
    def _cmd_subscribe(self, req: Request, client) -> Dict[str, Any]:
        if client is None:
            raise CommandError(ErrorCode.BAD_REQUEST, "subscribe requires a live client")
        events = req.args.get("events") or ["*"]
        if not isinstance(events, list) or not all(isinstance(e, str) for e in events):
            raise CommandError(ErrorCode.BAD_REQUEST, "args.events must be a list of strings")

        # We already stub-subscribe all client events; refine the filter.
        with self.bus._subs_lock:
            sub = self.bus._subs_meta.get(client._sub_id)
            if sub is None:
                raise CommandError(ErrorCode.INTERNAL, "no subscription for client")
            sub.events = set(events)
        return {"subscribed": list(events)}

    def _cmd_unsubscribe(self, req: Request, client) -> Dict[str, Any]:
        if client is None:
            raise CommandError(ErrorCode.BAD_REQUEST, "unsubscribe requires a live client")
        with self.bus._subs_lock:
            sub = self.bus._subs_meta.get(client._sub_id)
            if sub is not None:
                sub.events = set()
        return {"subscribed": []}
