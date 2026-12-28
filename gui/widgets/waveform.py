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
Virtualized, multi-resolution waveform display.

Works for tracks with quintillions of samples:
  * Sparse pyramid: only chunks overlapping the viewport are built.
  * Each chunk is one StorageEngine.read(..., absolute=True,
    chunk_stride=..., chunk_stripe=True) call.
  * Level 0 (exact samples) is read on demand for deep zoom.

The widget asks the cache for `width` (min, max) pairs over
[view_start, view_end); the cache answers from the cheapest level.
"""
import math
from concurrent.futures import Future, ThreadPoolExecutor
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Tuple

import dearpygui.dearpygui as dpg
import numpy as np

from ..state import GUIState
from .waveform_cache import WaveformCache

# ----------------------------------------------------------------------
# DPG widget
# ----------------------------------------------------------------------
@dataclass
class WaveformView:
    dpg_id: str
    state: GUIState
    cache_key: tuple
    view_start: int = 0
    view_end: int = 0
    _peak: float = 1.0
    _series_max: Optional[str] = None
    _series_min: Optional[str] = None
    _x_axis: Optional[str] = None
    _redraw_scheduled: bool = False

    def _cache(self) -> WaveformCache:
        return self.state.get_or_create_cache(self.cache_key)

    def set_range(self, start: int, end: int) -> None:
        self.view_start = max(0, int(start))
        self.view_end = max(self.view_start + 1, int(end))
        self.redraw()

    def _ensure_series(self) -> None:
        if self._series_max is not None:
            return
        with dpg.plot(no_title=True, no_menus=True, height=-1, width=-1,
                      parent=self.dpg_id, tag=f"{self.dpg_id}_plot"):
            dpg.add_plot_axis(dpg.mvXAxis, tag=f"{self.dpg_id}_x")
            y_axis = dpg.add_plot_axis(dpg.mvYAxis, tag=f"{self.dpg_id}_y", no_gridlines=True)
            dpg.set_axis_limits(f"{self.dpg_id}_y", -1.05, 1.05)
            self._series_max = dpg.add_line_series([], [], parent=y_axis, tag=f"{self.dpg_id}_max")
            self._series_min = dpg.add_line_series([], [], parent=y_axis, tag=f"{self.dpg_id}_min")
        self._x_axis = f"{self.dpg_id}_x"

    def redraw(self) -> None:
        cache = self._cache()
        if not cache.built:
            return
        self._ensure_series()

        n = cache.n_samples
        if n <= 0:
            return
        self.view_start = max(0, min(self.view_start, n))
        self.view_end = max(self.view_start + 1, min(self.view_end, n))

        plot_width = max(64, dpg.get_item_width(self.dpg_id) or 1024)
        mins, maxs = cache.get_envelope(self.view_start, self.view_end, plot_width)

        # Auto-scale using the cache's running peak.
        peak = max(1e-6, cache.peek_abs)
        self._peak = peak

        xs = np.linspace(self.view_start, self.view_end, plot_width)
        dpg.set_value(self._series_max, [xs.tolist(), (maxs / peak).tolist()])
        dpg.set_value(self._series_min, [xs.tolist(), (mins / peak).tolist()])
        dpg.set_axis_limits(self._x_axis, self.view_start, self.view_end)

# ----------------------------------------------------------------------
# Panel factory
# ----------------------------------------------------------------------
_current_view: Optional[WaveformView] = None


def create_waveform_panel(parent: int, state: GUIState) -> int:
    with dpg.group(parent=parent, tag="waveform_panel"):
        dpg.add_text("select a track to preview", tag="waveform_hint")
        dpg.add_child_window(tag="waveform_host", autosize_x=True, height=-1)
    return "waveform_panel"

def render_waveform_for_track(state, collection, engine, obj_idx, track_name):
    global _current_view
    key = GUIState.wave_key(collection, engine, obj_idx, track_name)
    dpg.configure_item("waveform_hint", show=False)
    dpg.delete_item("waveform_host", children_only=True)

    plot_id = f"wave_{abs(hash(key))}"
    with dpg.group(parent="waveform_host"):
        dpg.add_text(f"{engine} / {obj_idx} / {track_name}")
        dpg.add_plot(no_title=True, no_menus=True, height=-1, width=-1, tag=plot_id)

    cache = state.get_or_create_cache(key)
    view = WaveformView(dpg_id=plot_id, state=state, cache_key=key)
    _current_view = view

    # Redraw whenever a chunk finishes building.
    cache.add_chunk_ready_callback(view.redraw)

    def _done():
        view.view_start = 0
        view.view_end = cache.n_samples
        view.redraw()

    cache.build(on_done=_done, executor=getattr(state, "_wave_executor", None))
