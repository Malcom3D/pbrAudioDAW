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

import math
from concurrent.futures import Future, ThreadPoolExecutor
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Tuple

import dearpygui.dearpygui as dpg
import numpy as np

from ..state import GUIState
from .waveform_pyramid import PyramidLevel

class WaveformCache:
    """
    Sparse multi-resolution pyramid for one track.

    Levels are built in chunks on demand; chunk builds use
    StorageEngine.read(..., absolute=True, chunk_stride=..., chunk_stripe=True).
    """

    def __init__(self, storage, key: Tuple[str, str, int, str]):
        self.storage = storage
        self.key = key
        self.collection, self.engine, self.obj_idx, self.track_name = key

        self.n_samples: int = 0
        self.sample_rate: int = 0
        self.absolute_sample_idx: int = 0
        self.peek_abs: float = 1.0

        self.levels: List[PyramidLevel] = [PyramidLevel(self, L) for L in range(len(LEVEL_BLOCK))]

        self.building: bool = False
        self.built: bool = False
        self.error: Optional[str] = None

        self._executor: Optional[ThreadPoolExecutor] = None
        self._on_chunk_ready: List[Any] = []

    # ------------------------------------------------------------------
    # Lifecycle
    # ------------------------------------------------------------------
    def build(self, on_done=None, executor: Optional[ThreadPoolExecutor] = None) -> None:
        if self.building or self.built:
            return
        self.building = True
        self._executor = executor

        if executor is None:
            self._init_meta()
            self.building = False
            self.built = self.error is None
            if on_done:
                on_done()
            return

        fut = executor.submit(self._init_meta)

        def _finish(f):
            self.building = False
            try:
                f.result()
                self.built = True
            except Exception as e:
                self.error = str(e)
            if on_done:
                on_done()

        fut.add_done_callback(_finish)

    def _init_meta(self) -> None:
        """Read only metadata — cheap, no audio."""
        try:
            meta = self.storage.get_track_meta(
                collection=self.collection,
                engine=self.engine,
                obj_idx=self.obj_idx,
                track_name=self.track_name,
            )
            self.sample_rate = int(meta.sample_rate)
            self.absolute_sample_idx = int(meta.absolute_sample_idx)
        except Exception:
            self.sample_rate = 48000
            self.absolute_sample_idx = 0

        # n_samples comes from the schema / timeline, not a full read.
        try:
            schema = self.storage._backend.get_schema(self.collection, self.engine)
            self.n_samples = int(schema.total_samples)
        except Exception:
            self.n_samples = 0

    # ------------------------------------------------------------------
    # Low-level read helper
    # ------------------------------------------------------------------
    def _read_slice(self, start: int, end: int, stride: Optional[int]) -> np.ndarray:
        """
        One chunk_stripe read. `start`/`end` are absolute samples.
        Returns a 1-D float32 array.
        """
        data = self.storage.read(
            collection=self.collection,
            engine=self.engine,
            obj_idx=self.obj_idx,
            track_name=self.track_name,
            signal_name=None,       # track-level read (merges signals)
            absolute=True,
            chunk_start=int(start),
            chunk_stop=int(end),
            chunk_stride=stride,
            unprocessed=False,
            chunk_stripe=True,       # low-latency, no chain processing
        )
        return data

    # ------------------------------------------------------------------
    # Envelope query
    # ------------------------------------------------------------------
    def get_envelope(self, start: int, end: int, width: int) -> Tuple[np.ndarray, np.ndarray]:
        """
        Return (mins, maxs) of length `width` over [start, end).

        Picks the coarsest level with block <= samples_per_bin, ensures
        the overlapping chunks are built (async if an executor is set),
        and reduces. Falls back to level 0 for deep zoom.
        """
        if not self.built or self.n_samples == 0 or width <= 0:
            return np.zeros(width, dtype=np.float32), np.zeros(width, dtype=np.float32)

        start = max(0, min(int(start), self.n_samples))
        end = max(start + 1, min(int(end), self.n_samples))
        span = end - start
        samples_per_bin = span / width

        # Pick level.
        lvl = 0
        for L in range(1, len(LEVEL_BLOCK)):
            if LEVEL_BLOCK[L] <= samples_per_bin:
                lvl = L
            else:
                break
        level = self.levels[lvl]

        # Ensure chunks overlapping [start, end).
        c0 = level.chunk_of(start)
        c1 = level.chunk_of(end - 1)
        ready = True
        for c in range(c0, c1 + 1):
            if not level.ensure_chunk(c, self._executor):
                ready = False

        if not ready:
            # Still building — return what we have so the UI can show
            # partial data. Redraw is triggered when chunks land.
            self._schedule_redraw()
            return np.zeros(width, dtype=np.float32), np.zeros(width, dtype=np.float32)

        mins, maxs = level.reduce(start, end, width)

        # Update peak for auto-scaling.
        try:
            peak = max(float(np.max(np.abs(maxs))), float(np.max(np.abs(mins))))
            if peak > self.peek_abs:
                self.peek_abs = peak
        except Exception:
            pass

        return mins, maxs

    # ------------------------------------------------------------------
    # Redraw signalling
    # ------------------------------------------------------------------
    def add_chunk_ready_callback(self, fn) -> None:
        self._on_chunk_ready.append(fn)

    def _schedule_redraw(self) -> None:
        for fn in self._on_chunk_ready:
            try:
                fn()
            except Exception:
                pass
