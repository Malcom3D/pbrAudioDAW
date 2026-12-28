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

import dearpygui.dearpygui as dpg
from ..state import GUIState

class Inspector:
    def __init__(self, parent, state: GUIState):
        self.state = state
        self.parent = parent
        with dpg.group(parent=parent):
            dpg.add_text("Inspector", tag="inspector_title")
            dpg.add_separator()
            dpg.add_text("No selection", tag="inspector_body")

    def show_track(self, meta):
        dpg.delete_item("inspector_body")
        with dpg.group(parent=self.parent, tag="inspector_body"):
            dpg.add_text(f"Sample rate: {meta.sample_rate}")
            dpg.add_text(f"Channels: {getattr(meta, 'channels', '?')}")
            dpg.add_text(f"Chains: {len(getattr(meta, 'chains', {}))}")
