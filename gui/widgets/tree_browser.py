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
Lazy-loading tree view of the storage.

The tree only materializes a node when the user expands it (or when
`rebuild_path` is called). Objects are the potential problem child: an
engine can contain millions of objects. We page them:

    engine
      object 0
      ...
      object 499
      [load next 500…]

Waveform selection is triggered when a signal (leaf) is clicked.
"""

from __future__ import annotations

from typing import Dict, List, Optional, Tuple

import dearpygui.dearpygui as dpg

from ..state import GUIState


class TreeBrowser:
    def __init__(self, panel_parent: int, state: GUIState, on_select_track):
        self.parent = panel_parent
        self.state = state
        self.on_select_track = on_select_track

        # path -> dpg item
        self._node_map: Dict[Tuple[str, ...], int] = {}
        # path -> next page start (for paging object lists)
        self._page_offset: Dict[Tuple[str, ...], int] = {}

        self.root_id = dpg.add_group(parent=panel_parent)
        self._build_root()

    # ------------------------------------------------------------------
    def _build_root(self) -> None:
        dpg.delete_item(self.root_id, children_only=True)
        self._node_map.clear()
        self._page_offset.clear()
        self.root_id = dpg.add_group(parent=self.parent, tag="tree_root")
        self._add_node_for_path((), depth=0, parent=self.root_id, force_expand=True)

    # ------------------------------------------------------------------
    def refresh(self) -> None:
        self._build_root()

    def reveal(self, path: Tuple[str, ...]) -> None:
        """Expand everything up to `path` and scroll to it."""
        acc: Tuple[str, ...] = ()
        for seg in path:
            acc = acc + (seg,)
            if acc in self._node_map:
                dpg.set_value(self._node_map[acc], True)  # expand
        # For no-side-effects, also mark the expanded set
        self._mark_expanded(path)

    def _mark_expanded(self, path: Tuple[str, ...]) -> None:
        acc: Tuple[str, ...] = ()
        for seg in path:
            acc = acc + (seg,)
            self.state.expanded_paths[acc] = True

    # ------------------------------------------------------------------
    def _add_node_for_path(
        self,
        path: Tuple[str, ...],
        depth: int,
        parent: int,
        force_expand: bool = False,
    ) -> None:
        """
        Recursively add tree nodes, lazily loading children when expanded.
        Only called for paths already expanded, or from _build_root.
        """
        children = self.state.browser._children(list(path))
        for child in children:
            child_path = tuple(child.path)
            label = child.name
            suffix = {
                "collection": "/",
                "engine": "/",
                "object": "/",
                "track": "/",
                "signal": "",
            }.get(child.kind, "")
            node_id = dpg.add_tree_node(
                label=f"{label}{suffix}",
                parent=parent,
                tag=f"tree_{abs(hash(child_path))}",
                leaf=not self._has_children(child.kind),
                default_open=self.state.expanded_paths.get(child_path, force_expand),
            )
            self._node_map[child_path] = node_id

            dpg.set_item_user_data(
                node_id,
                {"path": child_path, "kind": child.kind, "meta": child.meta},
            )
            dpg.add_item_clicked_handler(
                user_data={"path": child_path, "kind": child.kind, "meta": child.meta},
                parent=node_id,
                callback=self._on_click,
            )
            dpg.add_item_toggled_open_handler(
                user_data={"path": child_path, "kind": child.kind},
                parent=node_id,
                callback=self._on_open,
            )

    # ------------------------------------------------------------------
    @staticmethod
    def _has_children(kind: str) -> bool:
        # Some engines may have tracks after materialization; we don't know
        # until we try, so assume containers are expandable.
        return kind in ("root", "collection", "engine", "object", "track")

    # ------------------------------------------------------------------
    def _on_click(self, sender, app_data, user_data) -> None:
        path: Tuple[str, ...] = tuple(user_data["path"])
        kind = user_data["kind"]
        self.state.expanded_paths[path] = True

        if kind in ("collection", "engine", "object", "track"):
            self._expand_node(path)
        elif kind == "signal":
            # Trigger waveform preview
            if len(path) >= 5:
                self.on_select_track(path[0], path[1], int(path[2]), path[3], path[4])
            self.state._fire_path_change(path)

    def _on_open(self, sender, app_data, user_data) -> None:
        path = tuple(user_data["path"])
        self.state.expanded_paths[path] = bool(app_data)
        if app_data:
            self._expand_node(path)

    # ------------------------------------------------------------------
    def _expand_node(self, path: Tuple[str, ...]) -> None:
        """
        Add children of `path` if not already added.
        """
        node = self._node_map.get(path)
        if node is None:
            return
        # Were children already added?
        children = dpg.get_item_children(node, slot=1)
        if children:
            return

        kind = self._kind_of(path)
        if kind in ("root", "collection", "engine"):
            # Full enumeration (bounded by collection size)
            self._add_node_for_path(path, depth=len(path), parent=node)
        elif kind == "object":
                       self._add_object_children_paged(path, node)
        elif kind == "track":
            self._add_node_for_path(path, depth=len(path), parent=node)

    def _kind_of(self, path: Tuple[str, ...]) -> str:
        n = len(path)
        if n == 0: return "root"
        if n == 1: return "collection"
        if n == 2: return "engine"
        if n == 3: return "object"
        if n == 4: return "track"
        return "signal"

    # ------------------------------------------------------------------
    # Paged object list (needed since scenes can have millions of objects)
    # ------------------------------------------------------------------
    PAGE_SIZE = 500

    def _add_object_children_paged(self, path: Tuple[str, ...], parent: int) -> None:
        """
        Object containers are potentially unbounded. We list in pages, and
        provide a "[load next N …]" pseudo-node.
        """
        start = self._page_offset.get(path, 0)
        entries = self._page_children(path, start, self.PAGE_SIZE)
        for child in entries:
            child_path = tuple(child.path)
            label = child.name + "/"
            node_id = dpg.add_tree_node(
                label=labellabel,
                parent=parent,
                tag=f"tree_{abs(hash(child_path))}",
                leaf=not self._has_children(child.kind),
                default_open=self.state.expanded_paths.get(child_path, False),
            )
            self._node_map[child_path] = node_id
            dpg.set_item_user_data(
                node_id,
                {"path": child_path, "kind": child.kind, "meta": child.meta},
            )
            dpg.add_item_clicked_handler(
                user_data={"path": child_path, "kind": child.kind, "meta": child.meta},
                parent=node_id,
                callback=self._on_click,
            )
            dpg.add_item_toggled_open_handler(
                user_data={"path": child_path, "kind": child.kind},
                parent=node_id,
                callback=self._on_open,
            )

        # If there might be more, add a "load next page" node.
        # We don't know the total, so add a pseudo-loader every page.
        self._page_offset[path] = start + len(entries)
        if entries:
            more_label = f"⤓ [load next {self.PAGE_SIZE}…]"
            btn = dpg.add_tree_node(label=more_label, parent=parent, leaf=True)
            dpg.add_item_clicked_handler(
                user_data={"path": path, "parent_node": parent},
                parent=btn,
                callback=self._on_load_more,
            )
            self._node_map[child_path + ("__LOAD_MORE__",)] = btn

    def _page_children(self, path: Tuple[str, ...], start: int, count: int):
        """
        Return a page of children of `path`, skipping `start` entries.
        BrowserState._children() materializes everything; we only use it if
        the collection is small (<= 10_000). For larger, we should query the
        backend directly with pagination. For simplicity now, we slice.
        """
        all_children = self.state.browser._children(list(path))
        return all_children[start:start + count]

    def _on_load_more(self, sender, app_data, user_data) -> None:
        path = tuple(user_data["path"])
        parent_node = user_data["parent_node"]
        # Remove the pseudo-loader if present
        loader = self._node_map.pop(path + ("__LOAD_MORE__",), None None)
        if loader is not None:
            dpg.delete_item(loader)

        self._add_object_children_paged(path, parent_node)
        # Re-open the parent so the newly added nodes are visible
        dpg.set_value(parent_node, True)
