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

"""GUI entry point for pbrAudioDAW.

Usage:
    python -m pbrAudioDAW.gui.main <scene_config.json>
        [--backend blosc2|zarr] [--urlpath PATH] [--device N]

Or from a Python console:
    >>> from pbrAudioDAW.gui.main import main
    >>> main()                       # uses sys.argv
    >>> main(["scene.json"])         # explicit argv
"""

import argparse
import sys

import dearpygui.dearpygui as dpg

from pbrAudioCommon import EntityManager
from pbrAudioStorage import StorageEngine

from .app import App


def _parse_args(argv=None):
    p = argparse.ArgumentParser(description="pbrAudioDAW GUI")
    p.add_argument("config", help="path to the pbrAudio scene config (json)")
    p.add_argument("--backend", default=None, help="storage backend ('blosc2' or 'zarr')")
    p.add_argument("--urlpath", default=None, help="storage urlpath (falls back to config)")
    p.add_argument("--device", type=int, default=None, help="sounddevice output device index (not yet implemented in GUI)")
    p.add_argument("--blocksize", type=int, default=1024, help="sounddevice stream blocksize (not yet implemented in GUI)")
    p.add_argument("--server", action="store_true", help="start the socket server (not yet implemented in GUI)")
    p.add_argument("--host", default="127.0.0.1", help="socket bind host for the 3D-platform bridge (not yet implemented in GUI)")
    p.add_argument("--port", type=int, default=8765, help="socket bind port for the 3D-platform bridge (not yet implemented in GUI)")
    return p.parse_args(argv)


def main(argv=None) -> int:
    args = _parse_args(argv)

    # --- build storage ------------------------
    entity_manager = EntityManager(args.config)
    config = entity_manager.get("config")
    storage = StorageEngine(entity_manager=entity_manager, backend=args.backend or "blosc2", urlpath=args.urlpath)

    # --- bring up DearPyGui ---------------------------------------------
    dpg.create_context()

    app = App(storage)
    app.build()

    dpg.create_viewport(title="pbrAudioDAW", width=1600, height=900)
    dpg.setup_dearpygui()
    dpg.show_viewport()
    dpg.set_primary_window("main_window", True)

    # If you later wire a PlaybackEngine into the GUI, pass it here.
    try:
        dpg.start_dearpygui()
    finally:
        dpg.destroy_context()

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
