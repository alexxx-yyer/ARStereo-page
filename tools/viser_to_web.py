#!/usr/bin/env python3
"""Pack point-cloud .viser recordings for the web (about 30-40x smaller, ~2 MB per scene).

Usage
-----
    pip install numpy zstandard msgspec pillow

    python tools/viser_to_web.py --output-dir assets/pointcloud/scenes raw/*.viser

Input: full-resolution recordings from ply_to_viser.py. Each one becomes two files,
which assets/js/pointcloud.js turns back into a .viser recording in the browser:

    <id>.bin    gzip: metadata, viser message header, valid-pixel mask, disparity
    <id>.webp   colors, one tile per frame

Why it is small
---------------
The points are back-projected pixels of 1100x1100 images, sampled every 4th column and
every row. So a frame is really a depth map, and x, y, z follow from one number per pixel.

1. Recover the camera center (recordings are recentered) and the pixel of every point.
2. Keep one point per 4x3 px cell. Points are drawn as wide as their spacing at the
   median depth, so surfaces look solid.
3. Store disparity (1/z), which is linear on planes, as integer residuals of the
   median-edge predictor used by JPEG-LS. One step is 1/4 of the point spacing in depth.
4. Store colors as a WebP atlas.

Frame count and timing are untouched, so the 2D overlay stays in sync.
"""
from __future__ import annotations

import argparse
import gzip
import json
import struct
import sys
from pathlib import Path

import msgspec
import numpy as np
import zstandard
from PIL import Image

SIZE = 1100     # px, width and height of the source images
FOCAL = 762.6   # px
CENTER = 549.5  # px, principal point
STEP_X, STEP_Y = 4, 3  # px, cell size (the recordings hold every 4th column)
COLS, ROWS = SIZE // STEP_X, -(-SIZE // STEP_Y)
TILE_W, TILE_H = -(-COLS // 16) * 16, -(-ROWS // 16) * 16  # whole WebP blocks
ATLAS_COLS = 10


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


def point_frames(header, buffers):
    """Return (PointCloudMessage props, [points per frame], [colors per frame])."""
    props, index = None, []
    for _, msg in header["messages"]:
        if msg["type"] == "PointCloudMessage":
            if props is not None:
                sys.exit("Only recordings with a single point cloud are supported")
            props = fields = msg["props"]
        elif msg["type"] == "SceneNodeUpdateMessage":
            fields = msg["updates"]
        else:
            continue
        index += [fields[key]["__binary_index"] for key in ("points", "colors") if key in fields]
    if props is None or props["precision"] != "float16" or index != list(range(len(buffers))):
        sys.exit("Expected one float16 point cloud with points and colors in every frame")
    points = [np.frombuffer(b, "<f2").reshape(-1, 3).astype(np.float64) for b in buffers[::2]]
    colors = [np.frombuffer(b, np.uint8).reshape(-1, 3) for b in buffers[1::2]]
    return props, points, colors


def camera_center(points):
    """Solve the offset c such that points + c are in camera coordinates."""
    # Within an image row (y + cy) / (z + cz) is constant, so y = k*z + b with
    # b = k*cz - cy. Fit k, b per run of neighboring points, then solve for cy, cz
    # over all runs with robust least squares.
    runs = []
    for p in points[::7]:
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

    # cx: the image borders bound it to about a pixel, the pixel grid pins it down.
    p = np.concatenate([q[::3] for q in points[::10]])
    x, z = p[:, 0], p[:, 2] + cz
    low = np.percentile(-x - CENTER * z / FOCAL, 99.9)
    high = np.percentile(CENTER * z / FOCAL - x, 0.1)
    near = z < np.median(z)
    x, z = x[near][::5], z[near][::5]
    px = np.median(z) / FOCAL
    grid = np.arange((low + high) / 2 - 2.5 * px, (low + high) / 2 + 2.5 * px, 0.04 * px)

    def score(cx):
        u = FOCAL * (x + cx) / z + CENTER
        return np.cos(2 * np.pi * u).mean() + np.cos(2 * np.pi * u / STEP_X).mean()

    return np.array([max(grid, key=score), cy, cz])


def to_grid(points, colors, center):
    """Resample one frame to (depth ROWSxCOLS with 0 = empty, colors ROWSxCOLSx3).

    Some recordings have rows whose columns are shifted by 1-3 px, so samples are
    interpolated along the row. Snapping them to the grid would make frames jitter.
    """
    q = points + center
    u = FOCAL * q[:, 0] / q[:, 2] + CENTER
    v = np.rint(FOCAL * q[:, 1] / q[:, 2] + CENTER).astype(int)
    order = np.lexsort((u, v))
    u, v, d, rgb_in = u[order], v[order], 1 / q[order, 2], colors[order].astype(np.float64)
    key = v * 4.0 * SIZE + u

    disparity, rgb = np.zeros((ROWS, COLS)), np.zeros((ROWS, COLS, 3))
    target_u = np.tile(STEP_X * np.arange(COLS), (ROWS, 1))
    for dy in (1, 0, 2):  # middle row of each cell first, the others fill holes
        target_v = np.tile(STEP_Y * np.arange(ROWS)[:, None] + dy, (1, COLS))
        right = np.searchsorted(key, target_v * 4.0 * SIZE + target_u).clip(1, len(key) - 1)
        left = right - 1
        gap_l = np.where(v[left] == target_v, np.abs(target_u - u[left]), np.inf)
        gap_r = np.where(v[right] == target_v, np.abs(target_u - u[right]), np.inf)
        smooth = np.abs(d[left] - d[right]) < 0.02 * d[left]  # do not blend across edges
        blend = smooth & (gap_l + gap_r < STEP_X + 1)
        nearest = np.where(gap_l < gap_r, 0.0, 1.0)
        t = np.where(blend, gap_l / np.where(blend, gap_l + gap_r, 1), nearest)
        use = (disparity == 0) & (blend | (np.minimum(gap_l, gap_r) <= STEP_X / 2 + 0.5))
        t = t[use]
        disparity[use] = (1 - t) * d[left[use]] + t * d[right[use]]
        rgb[use] = (1 - t)[:, None] * rgb_in[left[use]] + t[:, None] * rgb_in[right[use]]
    depth = np.divide(1, disparity, out=np.zeros_like(disparity), where=disparity > 0)
    return depth, np.rint(rgb).astype(np.uint8)


def residuals(disparity, valid):
    """Median-edge prediction residuals, zigzag-coded. Empty pixels copy their left neighbor."""
    a = disparity.copy()
    for x in range(1, COLS):
        a[:, :, x] = np.where(valid[:, :, x], a[:, :, x], a[:, :, x - 1])
    p = np.pad(a, ((0, 0), (1, 0), (1, 0)))
    left, up, corner = p[:, 1:, :-1], p[:, :-1, 1:], p[:, :-1, :-1]
    lo, hi = np.minimum(left, up), np.maximum(left, up)
    pred = np.where(corner >= hi, lo, np.where(corner <= lo, hi, left + up - corner))
    r = np.where(valid, a - pred, 0)
    return np.where(r >= 0, 2 * r, -2 * r - 1).astype(np.uint16)


def color_atlas(rgb, valid):
    """Tile frames into one image. Empty pixels are filled so they do not cost bits."""
    c = rgb.copy()
    for xs, dx in ((range(1, COLS), -1), (range(COLS - 2, -1, -1), 1)):
        seen = valid.copy()
        for x in xs:
            hole = ~seen[:, :, x]
            c[:, :, x][hole] = c[:, :, x + dx][hole]
            seen[:, :, x] |= seen[:, :, x + dx]
        valid = seen
    c = np.pad(c, ((0, 0), (0, TILE_H - ROWS), (0, TILE_W - COLS), (0, 0)), mode="edge")
    n = -(-len(c) // ATLAS_COLS)
    c = np.pad(c, ((0, n * ATLAS_COLS - len(c)), (0, 0), (0, 0), (0, 0)), mode="edge")
    c = c.reshape(n, ATLAS_COLS, TILE_H, TILE_W, 3).transpose(0, 2, 1, 3, 4)
    return Image.fromarray(c.reshape(n * TILE_H, ATLAS_COLS * TILE_W, 3))


def convert(src: Path, out: Path, quality: int):
    header, buffers = read_viser(src)
    props, points, colors = point_frames(header, buffers)
    center = camera_center(points)
    depth, rgb = map(np.stack, zip(*(to_grid(p, c, center) for p, c in zip(points, colors))))
    valid = depth > 0

    median = np.median(depth[valid])
    spacing = median * STEP_X / FOCAL
    unit = spacing / 4 / median ** 2  # one disparity step moves a median-depth point by spacing/4
    disparity = np.rint(1 / np.where(valid, depth, np.inf) / unit).astype(int)
    if disparity[valid].min() < 1 or disparity.max() >= 1 << 15:
        sys.exit(f"{src}: depth range too large")

    # viser's point_size is a half-width: points are drawn 2 * point_size wide.
    props["point_size"] = max(props["point_size"], float(spacing) / 2)
    header["binaryBufferLengths"] = [int(n) * b for n in valid.sum((1, 2)) for b in (6, 3)]
    viser_header = msgspec.msgpack.encode(header)
    meta = json.dumps({
        "frames": len(depth), "rows": ROWS, "cols": COLS, "unit": unit,
        "focal": FOCAL, "center": center.tolist(),
        "x0": -CENTER, "dx": STEP_X, "y0": (STEP_Y - 1) / 2 - CENTER, "dy": STEP_Y,
        "tileWidth": TILE_W, "tileHeight": TILE_H, "atlasCols": ATLAS_COLS,
        "headerBytes": len(viser_header),
    }).encode()
    r = residuals(disparity, valid)
    payload = b"".join([
        struct.pack("<I", len(meta)), meta, viser_header,
        np.packbits(valid, bitorder="little").tobytes(),
        (r & 255).astype(np.uint8).tobytes(), (r >> 8).astype(np.uint8).tobytes(),
    ])
    out.mkdir(parents=True, exist_ok=True)
    data, image = out / f"{src.stem}.bin", out / f"{src.stem}.webp"
    data.write_bytes(gzip.compress(payload, 9, mtime=0))
    color_atlas(rgb, valid).save(image, quality=quality, method=6)
    new = data.stat().st_size + image.stat().st_size
    print(f"{src.stem}: {src.stat().st_size / 1e6:.1f} -> {new / 1e6:.2f} MB "
          f"(depth {data.stat().st_size / 1e6:.2f}, color {image.stat().st_size / 1e6:.2f}), "
          f"{len(depth)} frames, {valid.sum() // len(depth)} points/frame, "
          f"point size {props['point_size']:.4f}", flush=True)


def main():
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("inputs", nargs="+", type=Path, help="Full-resolution .viser recordings.")
    ap.add_argument("--output-dir", required=True, type=Path)
    ap.add_argument("--quality", type=int, default=80, help="WebP quality of the colors.")
    args = ap.parse_args()
    for src in args.inputs:
        convert(src, args.output_dir, args.quality)


if __name__ == "__main__":
    main()
