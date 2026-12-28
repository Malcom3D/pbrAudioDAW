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

from ..state import GUIState, WaveformCache

# ----------------------------------------------------------------------
# Pyramid
# ----------------------------------------------------------------------

#: block size (samples per bin) per level. block[L] = 64 ** L.
LEVEL_BLOCK = [64 ** L for L in range(7)]  # 1, 64, 4096, 262144, ...

#: bins per chunk. One chunk of level L covers CHUNK_BINS * block[L] samples.
CHUNK_BINS = 4096

#: oversampling factor for chunk_stripe reads (stride = block // OVERSAMPLE).
#: We read OVERSAMPLE samples per bin so the backend returns a real
#: envelope per bin rather than a single decimated sample.
OVERSAMPLE = 8

#: never build a chunk larger than this many raw samples per read.
MAX_READ_SAMPLES = 8 << 20  # 8 M samples per backend call


class PyramidLevel:
    """One resolution level. Sparse: chunks are built on demand."""

    def __init__(self, cache: "WaveformCache", level: int):
        self.cache = cache
        self.level = level
        self.block = LEVEL_BLOCK[level]
        self.chunk_span = self.block * CHUNK_BINS

        # chunk_index -> (mins, maxs) as float32 arrays of length <= CHUNK_BINS
        self.chunks: Dict[int, Tuple[np.ndarray, np.ndarray]] = {}
        self._pending: Dict[int, Future] = {}

    # -- chunk addressing ------------------------------------------------
    def chunk_of(self, sample: int) -> int:
        return sample // self.chunk_span

    def chunk_bounds(self, chunk_idx: int) -> Tuple[int, int]:
        a = chunk_idx * self.chunk_span
        b = min(a + self.chunk_span, self.cache.n_samples)
        return a, b

    # -- build -----------------------------------------------------------
    def ensure_chunk(self, chunk_idx: int, executor: Optional[ThreadPoolExecutor]) -> bool:
        """Return True if the chunk is ready (possibly just built)."""
        if chunk_idx in self.chunks:
            return True
        if chunk_idx in self._pending:
            return self._pending[chunk_idx].done()
        if executor is None:
            self._build_chunk(chunk_idx)
            return True
        self._pending[chunk_idx] = executor.submit(self._build_chunk, chunk_idx)
        return False

    def _build_chunk(self, chunk_idx: int) -> None:
        a, b = self.chunk_bounds(chunk_idx)
        if b <= a:
            self.chunks[chunk_idx] = (
                np.zeros(0, dtype=np.float32),
                np.zeros(0, dtype=np.float32),
            )
            return

        # Level 0: exact samples (no stride).
        if self.level == 0:
            mins, maxs = self._read_level0(a, b)
        else:
            mins, maxs = self._read_strided(a, b)

        self.chunks[chunk_idx] = (mins, maxs)
        self._pending.pop(chunk_idx, None)

    def _read_level0(self, a: int, b: int) -> Tuple[np.ndarray, np.ndarray]:
        """Exact samples. Bounded by MAX_READ_SAMPLES."""
        # Chunk span for level 0 is CHUNK_BINS samples, so this is small.
        data = self.cache._read_slice(a, b, stride=None)
        sig = _to_mono(data)
        return sig.astype(np.float32), sig.astype(np.float32)

    def _read_strided(self, a: int, b: int) -> Tuple[np.ndarray, np.ndarray]:
        """
        Build one level-L chunk via a strided, chunk_stripe read.

        We want one (min, max) per `block` samples. We read with
        stride = block // OVERSAMPLE, giving OVERSAMPLE samples per bin,
        then reduce each bin to (min, max).

        The read is split so no single call exceeds MAX_READ_SAMPLES.
        """
        block = self.block
        stride = max(1, block // OVERSAMPLE)
        n_bins = (b - a + block - 1) // block

        mins = np.full(n_bins, np.inf, dtype=np.float32)
        maxs = np.full(n_bins, -np.inf, dtype=np.float32)

        # Samples read per call: n_bins * OVERSAMPLE.
        # Cap at MAX_READ_SAMPLES.
        bins_per_call = max(1, MAX_READ_SAMPLES // (OVERSAMPLE * stride))
        for bin_start in range(0, n_bins, bins_per_call):
            bin_stop = min(n_bins, bin_start + bins_per_call)
            s0 = a + bin_start * block
            s1 = min(b, a + bin_stop * block)
            data = self.cache._read_slice(s0, s1, stride=stride)
            sig = _to_mono(data)

            # Number of samples actually returned.
            n = sig.shape[0]
            # Each bin gets `block // stride` samples (except the last).
            per_bin = max(1, block // stride)
            usable = (n // per_bin) * per_bin
            if usable == 0:
                continue
            reshaped = sig[:usable].reshape(-1, per_bin)
            mins[bin_start:bin_start + reshaped.shape[0]] = reshaped.min(axis=1)
            maxs[bin_start:bin_start + reshaped.shape[0]] = reshaped.max(axis=1)

        # Empty bins -> 0
        mins[~np.isfinite(mins)] = 0.0
        maxs[~np.isfinite(maxs)] = 0.0
        return mins, maxs

    # -- query -----------------------------------------------------------
    def reduce(self, start: int, end: int, width: int) -> Tuple[np.ndarray, np.ndarray]:
        """
        Reduce [start, end) to `width` (min, max) pairs from this level.
        Chunks overlapping the range must already be built.
        """
        out_min = np.zeros(width, dtype=np.float32)
        out_max = np.zeros(width, dtype=np.float32)
        span = end - start
        if span <= 0 or width <= 0:
            return out_min, out_max

        samples_per_bin = span / width
        block = self.block

        for i in range(width):
            a_s = start + int(i * samples_per_bin)
            b_s = start + int((i + 1) * samples_per_bin)
            if b_s <= a_s:
                continue
            a_bin = a_s // block
            b_bin = max(a_bin + 1, (b_s + block - 1) // block)

            c0 = a_bin // CHUNK_BINS
            c1 = (b_bin - 1) // CHUNK_BINS

            mn = np.inf
            mx = -np.inf
            for c in range(c0, c1 + 1):
                chunk = self.chunks.get(c)
                if chunk is None:
                    continue
                cmin, cmax = chunk
                base = c * CHUNK_BINS
                lo = max(0, a_bin - base)
                hi = min(cmin.shape[0], b_bin - base)
                if hi > lo:
                    mn = min(mn, float(cmin[lo:hi].min()))
                    mx = max(mx, float(cmax[lo:hi].max()))
            if np.isfinite(mn):
                out_min[i] = mn
                out_max[i] = mx
        return out_min, out_max

# ----------------------------------------------------------------------
# Helpers
# ----------------------------------------------------------------------
def _to_mono(data: np.ndarray) -> np.ndarray:
    """Collapse (channels, n) or (n,) to 1-D float32."""
    sig = np.asarray(data, dtype=np.float32)
    if sig.ndim > 1:
        sig = sig.mean(axis=0)
    return sig
