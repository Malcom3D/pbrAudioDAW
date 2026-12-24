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
Node editor for pbrAudioSignals chains attached to a track's signals.

We render the track's chains as a linear node graph:

    [ input ] -> [ proc 1 ] -> [ proc 2 ] -> ... -> [ output ]

Editing:
  * double-click a node → parameter panel on the right
  * right-click a node → "delete this processor"
  * "add processor" button → pick from a list of available types

"Apply" writes chains back via StorageEngine.set_chains().
"Revert" reloads from meta (drops edits).
"""

from __future__ import annotations

import copy
from dataclasses import dataclass
from typing import Any, Dict, List, Optional, Tuple

import dearpygui.dearpygui as dpg

from pbrAudioStorage.lib.audio_data_type import AudioDataType

from ..state import GUIState


@dataclass
class NodeRef:
    node_id: int
    step_idx: Optional[int]  # None for the fixed input/output nodes
    attrs: List[int]         # input/output attribute ids


class ChainEditor:
    def __init__(self, parent: int, state: GUIState, on_apply):
        self.parent = parent
        self.state = state
        self.on_apply = on_apply

        self.chain_path: Optional[Tuple[str, str, int, str]] = None
        self.chain: Optional[Dict[str, Any]] = None
        self.nodes: List[NodeRef] = []
        self.link_ids: List[int] = []
        self._param_target_idx: Optional[int] = None

        self.editor_table = dpg.add_table(parent=parent, header_row=True, resizable=True, policy=dpg.mvTable_SizingStretchProp, tag="chain_editor_table")
        dpg.add_table_column(parent=self.editor_table, label="Chain")
        dpg.add_table_column(parent=self.editor_table, label="Params")

        with dpg.table_row(parent=self.editor_table):
            with dpg.child_window(tag="chain_node_area", width=-350, height=-1):
                dpg.add_node_editor(tag="chain_node_editor", callback=None, minimap=True, delink_callback=self._
