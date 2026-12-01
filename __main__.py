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

    python3 -m pbrAudioDAW <scene_config.json> [--server [--port N] [--host H]]
"""

import argparse
import sys

from pbrAudioCommon import EntityManager
from pbrAudioStorage import StorageEngine

from .core.browser_state import BrowserState
from .core.playback import PlaybackEngine
from .core.server_controller import ServerController
from .tui.repl import Repl

def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="pbrAudioDAW TUI")
    parser.add_argument("config", help="path to the pbrAudio scene config (json)")
    parser.add_argument("--backend", default=None, help="override storage backend ('blosc2' or 'zarr')")
    parser.add_argument("--urlpath", default=None, help="override storage urlpath (falls back to config)")
    parser.add_argument("--device", type=int, default=None, help="sounddevice output device index")
    parser.add_argument("--blocksize", type=int, default=1024, help="sounddevice stream blocksize")
    parser.add_argument("--server", action="store_true", help="start the socket server")
    parser.add_argument("--host", default="127.0.0.1", help="socket bind host for the 3D-platform bridge")
    parser.add_argument("--port", type=int, default=8765, help="socket bind port for the 3D-platform bridge")

    args = parser.parse_args(argv)

    entity_manager = EntityManager(args.config)
    config = entity_manager.get('config')
    storage = StorageEngine(entity_manager=entity_manager, backend=args.backend or "blosc2", urlpath=args.urlpath)

    browser = BrowserState(storage)
    playback = PlaybackEngine(storage=storage, device=args.device, blocksize=args.blocksize, sample_rate=config.system.sample_rate)
    controller = ServerController(browser=browser, playback=playback, storage=storage)

#    server = None
#    if args.server:
#        bus = EventBus()
#        server = Server(config=ServerConfig(host=args.host, port=args.port), browser=browser, playback=playback, storage=storage, bus=bus)
#        host, port = server.start()
#        print(f"[pbrAudioDAW] server listening on {host}:{port}", flush=True)

    if args.server:
        try:
            host, port = controller.start(f"{args.host}:{args.port}")
            print(f"[pbrAudioDAW] server listening on {host}:{port}", flush=True)
        except RuntimeError as e:
            print(f"[pbrAudioDAW] could not start server: {e}", file=sys.stderr, flush=True)
            return 2

    try:
        Repl(browser=browser, playback=playback, bus=controller.bus, server_controller=controller).run()
    finally:
        playback.stop()
        controller.close()

    return 0

if __name__ == "__main__":
    raise SystemExit(main())

