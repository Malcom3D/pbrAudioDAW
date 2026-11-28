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
CLI entry point:

    python3 -m pbrAudioDAW <scene_config.json>
"""

import argparse
import sys
from typing import Dict, Tuple

from pbrAudioCommon import EntityManager
from pbrAudioStorage import StorageEngine

from .core.browser_state import BrowserState
from .core.playback import PlaybackEngine
from .core.blender_bridge import BlenderBridge
from .core.commands import CommandContext, build_default_registry
from .net.socket_server import SocketServer
from .tui.repl import Repl


def _build_blender_object_lookup(entity_manager: EntityManager) -> Dict[str, Tuple[str, str, int]]:
    """
    Build a ``{blender_object_name: (collection, engine, obj_idx)}`` map

    from the pbrAudio scene config + the storage layout.

    In the current storage schema the collection name is
    ``config.system.collection``; the engines are one of
    ``"rigidbody"`` / ``"particles"`` / etc. (whatever the storage layer
    exposes). For each object in ``config.objects`` we produce an entry
    under the *rigidbody* engine (the only one that currently holds
    objects). Particle systems would be added here later the same way.
    """
    config = entity_manager.get('config')
    collection = getattr(config.system, "collection", None) or "default"
    lookup: Dict[str, Tuple[str, str, int]] = {}

    # Rigid-body objects
    for obj in getattr(config, "objects", []) or []:
        lookup[obj.name] = (collection, "rigidbody", int(obj.idx))

    # Particles (if the storage ever maps them by object name)
    for p in getattr(config, "particles", []) or []:
        # Particles use their own idx namespace; we still forward the
        # name so the DAW can navigate to the collection, but DO NOT
        # shadow a rigid-body object of the same name.
        lookup.setdefault(p.name, (collection, "particles", int(p.idx)))

    return lookup


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="pbrAudioDAW TUI")
    parser.add_argument("config", help="path to the pbrAudio scene config (json)")
    parser.add_argument("--backend", default=None, help="override storage backend ('blosc2' or 'zarr')")
    parser.add_argument("--urlpath", default=None, help="override storage urlpath (falls back to config)")
    parser.add_argument("--device", type=int, default=None, help="sounddevice output device index")
    parser.add_argument("--blocksize", type=int, default=1024, help="sounddevice stream blocksize")
    parser.add_argument("--bridge", action="store_true", help="start the Blender bridge socket server")
    parser.add_argument("--bridge-host", default="localhost", help="host to listen on for the Blender bridge (default: localhost)")
    parser.add_argument("--bridge-port", type=int, default=55555, help="port to listen on for the Blender bridge (default: 55555)")
    args = parser.parse_args(argv)

    entity_manager = EntityManager(args.config)
    config = entity_manager.get('config')
    storage = StorageEngine(entity_manager=entity_manager, backend=args.backend or "blosc2", urlpath=args.urlpath)

#    # --- Blender bridge ----------------------------------------------------
#    bridge: BlenderBridge | None = None
#    server: SocketServer | None = SocketServer()
#    if args.bridge:
#        bridge = BlenderBridge()
#        server = SocketServer(on_select_object=bridge._handle_select_object)  # noqa: SLF001
#        bridge.attach(server)
#        bridge.set_object_lookup(_build_blender_object_lookup(entity_manager))
    # --- Blender bridge (always built, only auto-started with --bridge) ----
    bridge = BlenderBridge()
    server = SocketServer(on_select_object=bridge._handle_select_object)
    bridge.attach(server)
    bridge.set_object_lookup(_build_blender_object_lookup(entity_manager))

    # --- Playback ---------------------------------------------------------
    playback = PlaybackEngine(
        storage=storage,
        device=args.device,
        blocksize=args.blocksize,
        sample_rate=config.system.sample_rate,
        bridge=bridge,  # will be None if not --bridge
    )

    # --- Browser ----------------------------------------------------------
    browser = BrowserState(storage)

    # --- Wire the selection callback to the browser -----------------------
    # Wire selection -> browser
    def _on_blender_selection(name: str) -> None:
        try:
            path = browser.select_object_by_name(name, bridge._object_lookup)
            if path is None:
                print(f"[blender] unknown object: {name}", file=sys.stderr)
            else:
                print(f"[blender] selected {name} -> /{'/'.join(path)}", file=sys.stderr)
        except Exception as e:
            print(f"[blender] selection failed: {e}", file=sys.stderr)
    bridge._on_selection = _on_blender_selection

    if args.bridge:
        ok, msg = server.start(args.bridge_host, args.bridge_port)
        print(f"[bridge] {msg}", file=sys.stderr)

#    if bridge is not None:
#        def _on_blender_selection(name: str) -> None:
#            try:
#                path = browser.select_object_by_name(name, bridge._object_lookup)  # noqa: SLF001
#                if path is None:
#                    print(f"[blender] unknown object: {name}", file=sys.stderr)
#                else:
#                    print(f"[blender] selected {name} -> /{'/'.join(path)}", file=sys.stderr)
#            except Exception as e:  # pragma: no cover
#                print(f"[blender] selection failed: {e}", file=sys.stderr)
#        bridge._on_selection = _on_blender_selection  # noqa: SLF001
#
#        # Start the server eagerly so Blender can connect before the user
#        # types anything. Startup failures are reported but not fatal.
#        ok, msg = server.start(args.bridge_host, args.bridge_port)  # type: ignore[union-attr]
#        print(f"[bridge] {msg}", file=sys.stderr)

    # --- REPL -------------------------------------------------------------
    registry = build_default_registry()
    repl = Repl(browser=browser, playback=playback, registry=registry, server=server, bridge=bridge)

    try:
        repl.run()
    finally:
        playback.stop()
        if server is not None:
            server.stop()

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
