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

from concurrent.futures import ThreadPoolExecutor
import dearpygui.dearpygui as dpg

from .state import GUIState
from .widgets.tree_browser import TreeBrowser
from .widgets.waveform import render_waveform_for_track
from .widgets.chain_editor import ChainEditor
from .widgets.transport import TransportBar
from .widgets.inspector import Inspector

class App:
    def __init__(self, storage):
        self.state = GUIState(storage)
        self.state._wave_executor = ThreadPoolExecutor(max_workers=4)
        self.tree = None
        self.chain_editor = None

    def build(self):
        with dpg.window(tag="main_window", label="pbrAudioDAW", no_title_bar=True):
            with dpg.group(horizontal=True):
                self.transport = TransportBar("main_window", self.state)
            dpg.add_separator()

            with dpg.group(horizontal=True):
                # Left: Tree browser
                with dpg.child_window(width=350, height=-1, tag="tree_panel"):
                    self.tree = TreeBrowser("tree_panel", self.state, self._on_select_track)
                # Center: Waveform + Chain editor
                with dpg.child_window(width=-700, height=-1):
                    with dpg.group(tag="waveform_panel"):
                        dpg.add_text("select a track", tag="waveform_hint")
                        dpg.add_child_window(tag="waveform_host", autosize_x=True, height=300)
                    with dpg.group(tag="chain_panel"):
                        self.chain_editor = ChainEditor("chain_panel", self.state, self._on_apply_chains)
                # Right: Inspector
                with dpg.child_window(width=350, height=-1, tag="inspector_panel"):
                    self.inspector = Inspector("inspector_panel", self.state)

    def _on_select_track(self, collection, engine, obj_idx, track_name, signal_name):
        render_waveform_for_track(self.state, collection, engine, obj_idx, track_name)
        # Load chains for this track
        try:
            meta = self.state.storage.get_track_meta(collection, engine, obj_idx, track_name)
            chains = meta.chains if hasattr(meta, "chains") else {}
            self.chain_editor.load(collection, engine, obj_idx, track_name, chains)
        except Exception:
            pass

    def _on_apply_chains(self, collection, engine, obj_idx, track_name, chains):
        try:
            self.state.storage.set_chains(collection, engine, obj_idx, track_name, chains)
        except Exception as e:
            print(f"set_chains failed: {e}")
