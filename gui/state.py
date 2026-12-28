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
GUI-side observable state. Wraps BrowserState + StorageEngine so that
widgets don't reach into backend internals directly.
"""

import numpy as np
from dataclasses import dataclass, field
from typing import Any, Callable, Dict, List, Optional, Tuple

from pbrAudioStorage import StorageEngine
from pbrAudioStorage.lib.audio_data_type import AudioDataType

from ..core.browser_state import BrowserEntry, BrowserState
from .widgets.waveform_cache import WaveformCache


Path = Tuple[str, ...]

# Bigger than this, and we stream the track through a downsampler instead of
# reading it whole. 16k * 8 = 128k samples per second of audio, so a 1-hour
# track is ~2.7G samples — well over this threshold.
STREAM_THRESHOLD_SAMPLES = 16_000_000


class GUIState:
    """
    Owns the DPG-visible state:
      * current path
      * expanded tree nodes (so we can restore on refresh)
      * per-track waveform pyramid cache
      * selected chain node (for parameter editor)
      * transport state
    """

    def __init__(self, storage: StorageEngine):
        self.storage = storage
        self.backend = storage._backend

        self.browser = BrowserState(storage)

        # --- tree state ---
        self.expanded_paths: Dict[Path, bool] = {(): True}

        # --- waveform cache ---
        # Key: (collection, engine, obj_idx, track_name)
        #   -> WaveformCache
        self.waveforms: Dict[Tuple[str, str, int, str], "WaveformCache"] = {}

        # --- chain editor state ---
        self.current_chains: Optional[Dict[str, Any]] = None
        self.current_chain_path: Optional[Tuple[str, str, int, str]] = None
        self.current_chain_track_meta: Optional[AudioDataType] = None

        # --- transport ---
        self.transport_ready = False
        self.transport_cursor: int = 0  # sample index
        self.transport_total: int = 0
        self.transport_playing: bool = False

        # --- observers ---
        # Path change → tree/list refresh.
        self._on_path_change: List[Callable[[Path], None]] = []
        # Selection → inspector.
        self._on_selection: List[Callable[[Optional[Any]], None]] = []

    # ------------------------------------------------------------------
    # Observers
    # ------------------------------------------------------------------
    def on_path_change(self, fn: Callable[[Path], None]) -> None:
        self._on_path_change.append(fn)

    def on_selection(self, fn: Callable[[Optional[Any]], None]) -> None:
        self._on_selection.append(fn)

    # ------------------------------------------------------------------
    # Path
    # ------------------------------------------------------------------
    @property
    def cwd(self) -> Path:
        return tuple(self.browser.cwd)

    def cd(self, target: str) -> Path:
        new = self.browser.cd(target)
        path = tuple(new)
        self._fire_path_change(path)
        return path

    def _fire_path_change(self, path: Path) -> None:
        for fn in self._on_path_change:
            fn(path)

    # ------------------------------------------------------------------
    # Waveform cache key helpers
    # ------------------------------------------------------------------
    @staticmethod
    def wave_key(collection: str, engine: str, obj_idx: int, track_name: str) -> Tuple[str, str, int, str]:
        return (collection, engine, int(obj_idx), track_name)

    def get_or_create_cache(self, key: Tuple[str, str, int, str]) -> "WaveformCache":
        if key not in self.waveforms:
            self.waveforms[key] = WaveformCache(storage=self.storage, key=key)
        return self.waveforms[key]


# ==========================================================================
# Waveform cache — multi-resolution envelope pyramid
# ==========================================================================

#class WaveformCache:
#    """
#    Multi-resolution peak envelope for one track.
#
#    We build the pyramid lazily in a worker thread. For very large tracks
#    we downsample on the fly rather than materializing everything.
#
#    The cache exposes:
#
#        cache.get_envelope(start, end, width)
#
#    which returns `width` (min, max) pairs covering samples [start, end).
#    This is O(width + pyramid_nodes_visited) regardless of `end - start`,
#    which is what lets us decimate quintillions of samples.
#    """
#
#    # Coarse levels: level L has block_size = 2 ** (L * 4) = 1, 16, 256, 4096...
#    LEVELS = 66
#
#    def __init__(self, storage: StorageEngine, key: Tuple[str, str, int, str]):
#        self.storage = storage
#        self.key = key
#        self.collection, self.engine, self.obj_idx, self.track_name = key
#
#        # Per-level envelope: list of (min, max) numpy arrays, each length n_L.
#        # Level 0 is the raw signal's min/max per single sample — that is just
#        # (x, x) at full resolution. To save memory we keep level 0 as a plain
#        # array, and levels 1..L-1 as enveloped arrays.
#        self.level_min: List[Any] = []
#        self.level_max: List[Any] = []
#        self.n_samples: int = 0
#        self.n_levels: int = 0
#        self.sample_rate: int = 0
#        self.peek_abs: float = 0.0
#
#        self.building: bool = False
#        self.built: bool = False
#        self.error: Optional[str] = None
#
#    # ------------------------------------------------------------------
#    # Build
#    # ------------------------------------------------------------------
#    def build(self, on_done: Optional[Callable[[], None]] = None, executor=None) -> None:
#        """
#        Kick off pyramid construction. If `executor` is None, runs synchronously.
#        """
#        if self.building or self.built:
#            return
#        self.building = True
#
#        if executor is None:
#            self._build_sync()
#            self.building = False
#            self.built = self.error is None
#            if on_done:
#                on_done()
#            return
#
#        fut = executor.submit(self._build_sync)
#        def _finish(f):
#            self.building = False
#            try:
#                f.result()
#                self.built = True
#            except Exception as e:
#                self.error = str(e)
#            if on_done:
#                on_done()
#        fut.add_done_callback(_finish)
#        return fut
#
#    def _build_sync(self) -> None:
#        # Read the track. This is the potentially expensive call.
#        # We DO NOT use unprocessed=True because non-destructive chains are the
#        # whole point of the DAW.
#        try:
#            track_meta = self.storage.get_track_meta(
#                collection=self.collection,
#                engine=self.engine,
#                obj_idx=self.obj_idx,
#                track_name=self.track_name,
#            )
#            self.sample_rate = int(track_meta.sample_rate)
#        except Exception:
#            self.sample_rate = 48000
#
#        # For very long tracks we stream-read. For short ones, single read.
#        # NOTE: StorageEngine.read() with no signal_name concatenates all
#        # signals of the track. That is what we want (the merged single mono).
#        try:
#            data = self.storage.read(
#                collection=self.collection,
#                engine=self.engine,
#                obj_idx=self.obj_idx,
#                track_name=self.track_name,
#                absolute=False,
#                unprocessed=False,
#            )
#        except Exception as e:
#            raise RuntimeError(f"read failed: {e}") from e
#
#        if data is None:
#            raise RuntimeError("empty track")
#
#        import numpy as np
#        sig = np.asarray(data, dtype=np.float32)
#        if sig.ndim > 1:
#            sig = sig.mean(axis=0)
#        self.n_samples = int(sig.shape[0])
#
#        self._build_pyramid(sig)
#
#    def _build_pyramid(self, sig):
#        import numpy as np
#        # Level 0 = raw samples (we don't duplicate: use view)
#        cur_min = sig
#        cur_max = sig
#
#        self.level_min = [cur_min]
#        self.level_max = [cur_max]
#
#        # Level 1..BLOCK size = 16, 256, 4096, ...
#        block = 16
#        for _ in range(self.LEVELS - 1):
#            if cur_min.shape[0] <= 1:
#                break
#            n = cur_min.shape[0] // block
#            if n <= 0:
#                break
#            # split into blocks of `block` elements, pad to n*block
#            m = cur_min[: n * block].reshape(n, block)
#            M = cur_max[: n * block].reshape(n, block)
#            cur_min = m.min(axis=1)
#            cur_max = M.max(axis=1)
#            self.level_min.append(cur_min)
#            self.level_max.append(cur_max)
#            block *= 4  # next level covers 4x more samples per bin?
#
#        # Actually let's make levels: L0=1, L1=16, L2=256, L3=4096, L4=65536,
#        # L5=1048576 samples per bin. Each level is derived from the previous
#        # by downsampling by a factor of 16.
#        # (Simpler and matches a single "diff" walk in get_envelope.)
#        self.n_levels = len(self.level_min)
#
#        # Peak absolute value (for auto scaling)
#        try:
#            self.peek_abs = float(max(np.max(np.abs(cur_max)), np.max(np.abs(cur_min))))
#        except Exception:
#            self.peek_abs = 1.0
#        if self.peek_abs <= 1e-9:
#            self.peek_abs = 1.0
#
#    # ------------------------------------------------------------------
#    # Query
#    # ------------------------------------------------------------------
#    def get_envelope(self, start: int, end: int, width: int) -> Tuple[Any, Any]:
#        """
#        Return (mins, maxs) of length `width` describing the sample range
#        [start, end) of the track. `width` is typically the pixel width of
#        the waveform widget.
#
#        For samples/bin < 16 we return exact values (level 0).
#        For larger bins we return per-bin min/max from the appropriate level.
#        """
#        if not self.built:
#            return np.zeros(width, dtype=np.float32), np.zeros(width, dtype=np.float32)
#
#        n_total = self.n_samples
#        start = max(0, min(int(start), n_total))
#        end = max(start, min(int(end), n_total))
#        span = end - start
#        if span <= 0 or width <= 0:
#            return np.zeros(width, dtype=np.float32), np.zeros(width, dtype=np.float32)
#
#        samples_per_bin = span / width
#
#        # Level 0 (exact samples)
#        if samples_per_bin <= 16.0:
#            idx = np.arange(width) * samples_per_bin
#            j0 = (start + idx).astype(np.int64)
#            j1 = (start + (idx + samples_per_bin).astype(np.int64))
#            j0 = np.clip(j0, 0, n_total - 1)
#            j1 = np.clip(j1, j0 + 1, n_total)
#            lv0 = self.level_min[0]
#            mins = np.array([lv0[a:b].min() if b > a else 0.0 for a, b in zip(j0, j1)])
#            maxs = np.array([lv0[a:b].max() if b > a else 0.0 for a, b in zip(j0, j1)])
#            return mins, maxs
#
#        # Find the coarsest level whose block_size <= samples_per_bin
#        # block sizes: 1, 16, 256, 4096, 65536, 1048576
#        lvl = 0
#        blk = 1.0
#        while lvl + 1 < self.n_levels and blk * 16 <= samples_per_bin:
#            lvl += 1
#            blk *= 16
#
#        mins_arr = self.level_min[lvl]
#        maxs_arr = self.level_max[lvl]
#        n_bins_avail = mins_arr.shape[0]
#
#        # For each pixel bin, compute min/max over its node range
#        out_min = np.empty(width, dtype=np.float32)
#        out_max = np.empty(width, dtype=np.float32)
#        for i in range(width):
#            a_sample = start + int(i * samples_per_bin)
#            b_sample = start + int((i + 1) * samples_per_bin)
#            a_bin = max(0, a_sample // int(blk))
#            b_bin = min(n_bins_avail, max(a_bin + 1, b_sample // int(blk)))
#            if b_bin <= a_bin:
#                out_min[i] = 0.0
#                out_max[i] = 0.0
#            else:
#                out_min[i] = mins_arr[a_bin:b_bin].min()
#                out_max[i] = maxs_arr[a_bin:b_bin].max()
#        return out_min, out_max
