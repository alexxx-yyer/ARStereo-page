#!/usr/bin/env python3
"""Shrink point-cloud .viser recordings for the web (5-9x smaller).

Usage
-----
    pip install numpy zstandard msgspec

    python tools/shrink_viser.py --output-dir assets/pointcloud/recordings raw/*.viser

Run it on full-resolution recordings from ply_to_viser.py, not on files that were
already shrunk. Frame count and timing are untouched, so the 2D overlay stays in sync.

What it does
------------
The points are back-projected pixels in raster order, so each one still belongs to an
image row. Our exports hold every 4th pixel, shifted by 2 px on alternate rows.

1. Recover the camera center (recordings are recentered) and keep every Nth image row.
   N=3 turns the 4x1 px sampling into an even, near-hexagonal 4x3 px lattice, which
   looks much better than dropping every Nth point. Point size is raised to match the
   point spacing at the median depth, so surfaces look solid instead of striped.
2. Snap coordinates to a step below the point spacing, and colors to multiples of 4.
   float16 spends most of its bits on noise near the origin, which does not compress.
3. Recompress with zstd level 19.
"""
from __future__ import annotations

import argparse
import struct
import sys
from pathlib import Path

import msgspec
import numpy as np
import zstandard

FOCAL = 762.6   # px, focal length of the 1100x1100 source images
PIXEL_GAP = 4   # px, horizontal distance between neighboring points in a row


def read_viser(path: Path):
    """Return (header dict, list of binary buffers)."""
    raw = path.read_bytes()
    size = struct.unpack("<Q", raw[:8])[0]
    data = zstandard.ZstdDecompressor().decompress(raw[8:], max_output_size=size)
    n = struct.unpack("<Q", data[:8])[0]
    header = msgspec.msgpack.decode(data[8:8 + n])
    buffers, pos = [], 8 + n
    for length in header["binaryBufferLengths"]:
        pos = (pos + 7) & ~7  # buffers are 8-byte aligned
        buffers.append(data[pos:pos + length])
        pos += length
    return header, buffers


def write_viser(path: Path, header, buffers):
    header["binaryBufferLengths"] = [len(b) for b in buffers]
    meta = msgspec.msgpack.encode(header)
    out = bytearray(struct.pack("<Q", len(meta)) + meta)
    for b in buffers:
        out += b"\0" * (-len(out) % 8)
        out += b
    params = zstandard.ZstdCompressionParameters.from_level(19, window_log=24)
    packed = zstandard.ZstdCompressor(compression_params=params).compress(bytes(out))
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(struct.pack("<Q", len(out)) + packed)


def point_frames(header):
    """Return (PointCloudMessage props, [(points buffer index, colors buffer index), ...])."""
    props, by_time = None, {}
    for t, msg in header["messages"]:
        if msg["type"] == "PointCloudMessage":
            if props is not None:
                sys.exit("Only recordings with a single point cloud are supported")
            props = fields = msg["props"]
        elif msg["type"] == "SceneNodeUpdateMessage":
            fields = msg["updates"]
        else:
            continue
        for key in ("points", "colors"):
            if key in fields:
                by_time.setdefault(t, {})[key] = fields[key]["__binary_index"]
    if props is None or props["precision"] != "float16":
        sys.exit("Expected one float16 point cloud")
    return props, [(f["points"], f["colors"]) for _, f in sorted(by_time.items())]


def camera_center(frames):
    """Solve (cy, cz) so that (y + cy) / (z + cz) is constant along every image row.

    Within a row y = k*z + b, with b = k*cz - cy. Fit k, b per run of neighboring
    points, then solve for the center over all runs with robust least squares.
    """
    runs = []
    for p in frames:
        p = p.astype(np.float64)
        jump = np.linalg.norm(np.diff(p, axis=0), axis=1)
        cuts = np.r_[0, np.where(jump > np.percentile(jump, 97))[0] + 1, len(p)]
        for a, b in zip(cuts[:-1], cuts[1:]):
            y, z = p[a:b, 1], p[a:b, 2]
            if b - a < 40 or z.std() < 0.01:
                continue
            k, c = np.polyfit(z, y, 1)
            err = np.sqrt(np.mean((k * z + c - y) ** 2))
            if err < 0.01:
                runs.append((k, c, z.std() * np.sqrt(b - a) / max(err, 1e-4)))
    if len(runs) < 100:
        sys.exit("Could not recover the camera: points are not in raster order")
    k, c, weight = np.array(runs).T
    A, w = np.c_[k, -np.ones(len(k))], weight
    for _ in range(20):
        (cz, cy), *_ = np.linalg.lstsq(A * w[:, None], c * w, rcond=None)
        r = np.abs(A @ [cz, cy] - c)
        w = weight / (1 + (r / (np.median(r) + 1e-9)) ** 2)
    return cy, cz


def shrink(src: Path, dst: Path, keep_every: int, color_step: int):
    header, buffers = read_viser(src)
    props, index = point_frames(header)
    points = {i: np.frombuffer(buffers[i], "<f2").reshape(-1, 3) for i, _ in index}
    cy, cz = camera_center([points[i] for i, _ in index[::7]])

    spacing = (np.median(points[index[0][0]][:, 2]) + cz) * PIXEL_GAP / FOCAL
    # viser's point_size is a half-width: points are drawn 2 * point_size wide.
    props["point_size"] = max(props["point_size"], float(spacing) / 2)
    # Coordinate step: the power of two nearest to spacing / 4, at most 1/512.
    step = 2.0 ** min(-9, round(np.log2(spacing / 4)))

    before = after = 0
    for pi, ci in index:
        p = points[pi].astype(np.float64)
        colors = np.frombuffer(buffers[ci], np.uint8).reshape(-1, 3)
        row = FOCAL * (p[:, 1] + cy) / (p[:, 2] + cz)
        row -= np.angle(np.exp(2j * np.pi * row).mean()) / (2 * np.pi)  # sub-pixel phase
        keep = np.rint(row).astype(int) % keep_every == 0
        before, after = before + len(p), after + keep.sum()
        p = np.rint(p[keep] / step) * step
        c = np.rint(colors[keep] / color_step) * color_step
        buffers[pi] = p.astype("<f2").tobytes()
        buffers[ci] = c.clip(0, 255).astype(np.uint8).tobytes()

    old = src.stat().st_size
    write_viser(dst, header, buffers)
    print(f"{src.name}: {old / 1e6:.1f} -> {dst.stat().st_size / 1e6:.1f} MB, "
          f"{before // len(index)} -> {after // len(index)} points/frame, "
          f"{len(index)} frames, step 1/{1 / step:.0f}, "
          f"point size {props['point_size']:.4f}", flush=True)


def main():
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("inputs", nargs="+", type=Path, help="Full-resolution .viser recordings.")
    ap.add_argument("--output-dir", required=True, type=Path)
    ap.add_argument("--keep-every", type=int, default=3, help="Keep every Nth image row.")
    ap.add_argument("--color-step", type=int, default=4, help="Round colors to this multiple.")
    args = ap.parse_args()
    for src in args.inputs:
        shrink(src, args.output_dir / src.name, args.keep_every, args.color_step)


if __name__ == "__main__":
    main()
