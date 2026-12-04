#!/usr/bin/env python3
"""Convert a folder of per-frame .ply point clouds into a single .viser recording.

The .viser file can then be played back (draggable 3D, looping over time) in the
embedded viser client on the demo page — same mechanism as the CUT3R interactive page.

Usage
-----
    pip install viser plyfile numpy

    # one scene: a directory containing frame_0000.ply, frame_0001.ply, ...
    python tools/ply_to_viser.py \
        --input  /path/to/scene_frames \
        --output assets/pointcloud/recordings/scene01.viser \
        --fps 10 --point-size 0.004

    # batch: each subdirectory of --input becomes one <name>.viser in --output-dir
    python tools/ply_to_viser.py \
        --input  /path/to/all_scenes \
        --output-dir assets/pointcloud/recordings \
        --batch --fps 10

A single .ply (not a sequence) also works — it just produces a 1-frame recording.

After exporting, build the client once and commit it:
    viser-build-client --output-dir viser-client/
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

import numpy as np


def load_ply(path: Path):
    """Return (points Nx3 float32, colors Nx3 uint8 | None)."""
    try:
        from plyfile import PlyData
    except ImportError:
        sys.exit("Missing dependency: pip install plyfile")

    ply = PlyData.read(str(path))
    v = ply["vertex"].data
    names = v.dtype.names
    pts = np.stack([v["x"], v["y"], v["z"]], axis=-1).astype(np.float32)

    colors = None
    if {"red", "green", "blue"}.issubset(names):
        colors = np.stack([v["red"], v["green"], v["blue"]], axis=-1)
    elif {"r", "g", "b"}.issubset(names):
        colors = np.stack([v["r"], v["g"], v["b"]], axis=-1)
    if colors is not None:
        colors = colors.astype(np.float32)
        if colors.max() <= 1.0 + 1e-6:  # normalized floats -> 0..255
            colors = colors * 255.0
        colors = colors.clip(0, 255).astype(np.uint8)
    return pts, colors


def statistical_outlier_mask(pts, k=16, std_ratio=2.0):
    """Statistical outlier removal: drop points whose mean distance to their k
    nearest neighbors is far above the global average (removes stereo flying pixels)."""
    from scipy.spatial import cKDTree
    if len(pts) <= k:
        return np.ones(len(pts), dtype=bool)
    tree = cKDTree(pts)
    d, _ = tree.query(pts, k=k + 1, workers=-1)  # col 0 is the point itself
    mean_d = d[:, 1:].mean(axis=1)
    thresh = mean_d.mean() + std_ratio * mean_d.std()
    return mean_d < thresh


def frame_files(scene_dir: Path):
    files = sorted(
        [p for p in scene_dir.iterdir() if p.suffix.lower() == ".ply"],
        key=lambda p: p.name,
    )
    if not files:
        raise FileNotFoundError(f"No .ply files found in {scene_dir}")
    return files


def export_scene(input_path: Path, output: Path, fps: float, point_size: float,
                 downsample: int, center: bool, denoise: bool, sor_k: int, sor_std: float):
    import viser

    files = [input_path] if input_path.is_file() else frame_files(input_path)
    print(f"  {len(files)} frame(s) -> {output.name}")

    server = viser.ViserServer()
    serializer = server.get_scene_serializer()

    handle = None
    offset = None
    for i, f in enumerate(files):
        pts, cols = load_ply(f)
        if downsample > 1:
            pts, cols = pts[::downsample], (cols[::downsample] if cols is not None else None)
        if cols is None:
            cols = np.full_like(pts, 200, dtype=np.uint8)
        if denoise:
            m = statistical_outlier_mask(pts, k=sor_k, std_ratio=sor_std)
            pts, cols = pts[m], cols[m]
        if center:
            if offset is None:
                offset = pts.mean(axis=0)
            pts = pts - offset

        if handle is None:
            handle = server.scene.add_point_cloud(
                "/points", points=pts, colors=cols, point_size=point_size
            )
        else:
            handle.points = pts
            handle.colors = cols
        serializer.insert_sleep(1.0 / fps)

    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_bytes(serializer.serialize())
    server.stop()
    print(f"  wrote {output} ({output.stat().st_size/1e6:.1f} MB)")


def main():
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--input", required=True, type=Path,
                    help="A .ply file, a scene dir of frames, or (with --batch) a parent dir of scene dirs.")
    ap.add_argument("--output", type=Path, help="Output .viser path (single scene).")
    ap.add_argument("--output-dir", type=Path, help="Output dir (with --batch).")
    ap.add_argument("--batch", action="store_true",
                    help="Treat each subdirectory of --input as its own scene.")
    ap.add_argument("--fps", type=float, default=10.0,
                    help="Playback rate. Must match the source capture rate so the "
                         "point cloud stays in sync with the 2D overlay video (10 fps here).")
    ap.add_argument("--point-size", type=float, default=0.004)
    ap.add_argument("--downsample", type=int, default=1,
                    help="Keep every Nth point (1 = all).")
    ap.add_argument("--no-center", action="store_true",
                    help="Do not recenter the cloud at the origin.")
    ap.add_argument("--denoise", action="store_true",
                    help="Statistical outlier removal to drop stereo flying pixels.")
    ap.add_argument("--sor-k", type=int, default=16, help="Neighbors for outlier removal.")
    ap.add_argument("--sor-std", type=float, default=2.0,
                    help="Std-dev multiplier; lower = more aggressive denoising.")
    args = ap.parse_args()

    center = not args.no_center
    if args.batch:
        if not args.output_dir:
            sys.exit("--batch requires --output-dir")
        scenes = sorted([d for d in args.input.iterdir() if d.is_dir()])
        if not scenes:
            sys.exit(f"No scene subdirectories in {args.input}")
        for d in scenes:
            print(f"Scene: {d.name}")
            export_scene(d, args.output_dir / f"{d.name}.viser",
                         args.fps, args.point_size, args.downsample, center,
                         args.denoise, args.sor_k, args.sor_std)
    else:
        if not args.output:
            sys.exit("Provide --output (or use --batch with --output-dir)")
        export_scene(args.input, args.output,
                     args.fps, args.point_size, args.downsample, center,
                     args.denoise, args.sor_k, args.sor_std)


if __name__ == "__main__":
    main()
