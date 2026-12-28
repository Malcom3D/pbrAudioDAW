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

class TransportBar:
    def __init__(self, parent, state: GUIState):
        self.state = state
        with dpg.group(parent=parent, horizontal=True):
            dpg.add_button(label="▶ Play", callback=self._play)
            dpg.add_button(label="■ Stop", callback=self._stop)
            dpg.add_text("00:00.000", tag="transport_time")
            dpg.add_slider_int(tag="transport_pos", width=400, callback=self._seek)

    def _play(self):
        pass

    def _stop(self):
        pass

    def _seek(self, sender, app_data):
        self.state.transport_cursor = app_data
