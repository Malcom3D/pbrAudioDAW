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
Virtualized waveform display.

Renders a large audio track by drawing a per-pixel min/max envelope.
Zoom/pan only re-blits from the WaveformCache; no re-read of the file.
"""

from dataclasses import dataclass
from typing import Optional

import dearpygui.dearpygui as dpg
import numpy as np

from ..state import GUIState, WaveformCache


@dataclass
class WaveformView:
    """
    Owns DPG ids for a waveform widget and its interaction state.
    """
    dpg_id: str            # plot id
    state: GUIState
    cache_key: tuple
    view_start: int = 0
    view_end: int = 0
    _peak: float = 1.0
    _series_max: Optional[str] = None
    _series_min: Optional[str] = None
    _x_axis: Optional[str] = None

    # ------------------------------------------------------------------
    def _cache(self) -> WaveformCache:
        return self.state.get_or_create_cache(self.cache_key)

    # ------------------------------------------------------------------
    def set_range(self, start: int, end: int) -> None:
        """Set visible sample range and request a redraw."""
        self.view_start = max(0, int(start))
        self.view_end = max(self.view_start + 1, int(end))
        self.redraw()

    # ------------------------------------------------------------------
    def _ensure_series(self):
        if self._series_max is not None:
            return
        with dpg.plot(no_title=True, no_menus=True, height=-1, width=-1, parent=self.dpg_id, tag=f"{self.dpg_id}_plot"):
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

        self.view_start = max(0, min(self.view_start, cache.n_samples))
        self.view_end = max(self.view_start + 1, min(self.view_end, cache.n_samples))

        # Determine how many pixels we have to fill.
#        plot_width = dpg.get_item_width(self.dpg_id)
#        if plot_width is None:
#            plot_width = 1024
#        plot_width = max(64, plot_width)

        plot_width = max(64, dpg.get_item_width(self.dpg_id) or 1024)
        mins, maxs = cache.get_envelope(self.view_start, self.view_end, plot_width)

#        # Auto-scale
#        peak = max(float(np.max(np.abs(maxs))), float(np.max(np.abs(mins))), 1e-6)
#        # smooth: keep overall peak if we're zoomed out
#        self._peak = max(self._peak * 0.98, peak)  # slow decay

        xs = np.linspace(self.view_start, self.view_end, plot_width)
        dpg.set_value(self._series_max, [xs.tolist(), (maxs / self._peak).tolist()])
        dpg.set_value(self._series_min, [xs.tolist(), (mins / self._peak).tolist()])
        dpg.set_axis_limits(self._x_axis, self.view_start, self.view_end)

#        # y shape: for each x we have two ys — min and max — giving the fill.
#        top = maxs / self._peak
#        bot = mins / self._peak
#
#        # Clear previous
#        dpg.delete_item(self.dpg_id, children_only=True)
#        with dpg.plot(no_title=True, no_menus=True, height=-1, width=-1, parent=self.dpg_id, tag=f"{self.dpg_id}_plot"):
#            dpg.add_plot_axis(dpg.mvXAxis, tag=f"{self.dpg_id}_x")
#            y_axis = dpg.add_plot_axis(dpg.mvYAxis, tag=f"{self.dpg_id}_y", no_gridlines=True)
#            dpg.set_axis_limits(self.dpg_id + "_y", -1.05, 1.05)
#
#            # One polyline for "max"
#            dpg.add_line_series(xs.tolist(), top.tolist(), parent=y_axis, label="", tag=f"{self.dpg_id}_series_max")
#            dpg.add_line_series(xs.tolist(), bot.tolist(), parent=y_axis, label="", tag=f"{self.dpg_id}_series_min")
#
#        # X axis labels in samples (positional, so still meaningful when huge)
#        dpg.set_axis_limits(self.dpg_id + "_x", self.view_start, self.view_end)


def create_waveform_panel(parent: int, state: GUIState) -> int:
    """
    Create an empty waveform panel inside `parent`. Returns the plot group id.
    Call `render_waveform_for_track(panel_id, state, key)` when a track is selected.
    """
    with dpg.group(parent=parent, tag="waveform_panel"):
        dpg.add_text("select a track to preview", tag="waveform_hint")
        dpg.add_child_window(tag="waveform_host", autosize_x=True, height=-1)
    return "waveform_panel"


_current_view: Optional[WaveformView] = None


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

    def _done():
        view.view_start = 0
        view.view_end = cache.n_samples
        view.redraw()

    cache.build(on_done=_done, executor=getattr(state, "_wave_executor", None))

def _noop():
    pass


# Small dpg convenience: need this to add_line_series where the plot is dpg.add_plot return value
# (dpg.add_plot returns the plot id directly).

