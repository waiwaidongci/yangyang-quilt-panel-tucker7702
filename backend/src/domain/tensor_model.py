"""Find low-rank factors on zone, time and compression axes only."""
import numpy as np


SHAPE = (3, 4, 3)
ZONES = ("center_patch", "side_seam", "rim_binding")
MINUTE_MARKS = (0, 2, 4, 6)
PRESS_SETTINGS = ("resting", "gentle_clamp", "firm_clamp")


def build_cover(rows):
    block = np.full(SHAPE, np.nan)
    for row in rows:
        indices = row["zone"], row["time_step"], row["press_level"]
        if np.isfinite(block[indices]):
            raise ValueError(f"Cover {row['cover']} repeats a zone, time and pressure reading.")
        block[indices] = row["rise_c"]
    if np.isnan(block).any():
        raise ValueError(f"Cover {rows[0]['cover']} needs all 36 fixture readings.")
    return block


def fit(cover_blocks, rank):
    factors = []
    for mode in range(len(SHAPE)):
        # Each cover contributes columns to the unfolding; the cover axis is projected onto no factor.
        axis_first = np.moveaxis(cover_blocks, mode + 1, 0).reshape(SHAPE[mode], -1)
        left, _, _ = np.linalg.svd(axis_first, full_matrices=False)
        basis = left[:, :rank]
        anchors = np.argmax(np.abs(basis), axis=0)
        basis *= np.sign(basis[anchors, np.arange(rank)])
        factors.append(basis)
    return factors


def project(block, factors):
    zone, time, pressure = factors
    core = np.einsum("ijk,ia,jb,kc->abc", block, zone, time, pressure, optimize=True)
    reconstructed = np.einsum("abc,ia,jb,kc->ijk", core, zone, time, pressure, optimize=True)
    return core, reconstructed
