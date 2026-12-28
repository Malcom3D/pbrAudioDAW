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

        self.chain_path = None
        self.chain = None
        self.nodes = []
        self.link_ids = []
        self._param_target_idx = None

        with dpg.group(parent=parent):
            with dpg.group(horizontal=True):
                dpg.add_button(label="Apply", callback=self._apply)
                dpg.add_button(label="Revert", callback=self._revert)
                dpg.add_button(label="+ Add Processor", callback=self._show_add_menu)
            with dpg.group(horizontal=True):
                with dpg.child_window(tag="chain_node_area", width=-350, height=-1):
                    dpg.add_node_editor(tag="chain_node_editor", minimap=True, callback=self._link_cb, delink_callback=self._delink_cb)
                with dpg.child_window(tag="chain_param_area", width=350, height=-1):
                    dpg.add_text("Select a node to edit parameters", tag="chain_param_hint")

    def load(self, collection, engine, obj_idx, track_name, chains: dict):
        self.chain_path = (collection, engine, obj_idx, track_name)
        self.chain = copy.deepcopy(chains) if chains else {}
        self._rebuild()

    def _rebuild(self):
        dpg.delete_item("chain_node_editor", children_only=True)
        self.nodes.clear()
        self.link_ids.clear()

        # Input node
        with dpg.node(label="Input", parent="chain_node_editor", pos=[50, 100]):
            with dpg.node_attribute(attribute_type=dpg.mvNode_Attr_Output, tag="chain_in_attr"):
                dpg.add_text("signal in")

        prev_attr = "chain_in_attr"
        for i, (name, params) in enumerate(self.chain.items()):
            node_tag = f"chain_node_{i}"
            with dpg.node(label=name, parent="chain_node_editor", pos=[50 + i * 180, 100], tag=node_tag):
                in_attr = dpg.add_node_attribute(attribute_type=dpg.mvNode_Attr_Input)
                out_attr = dpg.add_node_attribute(attribute_type=dpg.mvNode_Attr_Output)
                dpg.add_node_link(prev_attr, in_attr, parent="chain_node_editor")
                dpg.set_item_user_data(node_tag, {"step_idx": i, "name": name, "params": params})
                dpg.add_item_clicked_handler(parent=node_tag, callback=self._on_node_click)
            prev_attr = out_attr

        # Output node
        with dpg.node(label="Output", parent="chain_node_editor", pos=[50 + len(self.chain) * 180, 100]):
            with dpg.node_attribute(attribute_type=dpg.mvNode_Attr_Input, tag="chain_out_attr"):
                dpg.add_text("signal out")
        dpg.add_node_link(prev_attr, "chain_out_attr", parent="chain_node_editor")

    def _link_cb(self, sender, app_data):
        dpg.add_node_link(app_data[0], app_data[1], parent=sender)

    def _delink_cb(self, sender, app_data):
        dpg.delete_item(app_data)

    def _on_node_click(self, sender, app_data, user_data):
        ud = dpg.get_item_user_data(sender)
        if not ud:
            return
        self._param_target_idx = ud["step_idx"]
        self._show_params(ud["name"], ud["params"])

    def _show_params(self, name, params):
        dpg.delete_item("chain_param_area", children_only=True)
        dpg.add_text(f"Parameters: {name}", parent="chain_param_area")
        for k, v in params.items():
            dpg.add_input_text(label=k, default_value=str(v), parent="chain_param_area", tag=f"param_{k}", callback=lambda s, a, u: self._on_param_change(u, a), user_data=k)

    def _on_param_change(self, key, value):
        if self._param_target_idx is None:
            return
        # Try to parse as number
        try:
            parsed = float(value) if "." in value else int(value)
        except ValueError:
            parsed = value
        self.chain[list(self.chain.keys())[self._param_target_idx]][key] = parsed

    def _apply(self):
        if self.chain_path and self.on_apply:
            self.on_apply(*self.chain_path, self.chain)

    def _revert(self):
        # Reload from state
        pass

    def _show_add_menu(self):
        # Popup listing available processor types
        pass
