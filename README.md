# ARStereo — Project Page

Project page for **ARStereo: Rethinking Monocular Geometry Priors for Zero-Shot Non-Lambertian Stereo Matching** (AAAI 2027).
Code: <https://github.com/alexxx-yyer/ARStereo>

Static site, no build step: `index.html` + `assets/`.

## Preview locally

```bash
python3 -m http.server 8000
# open http://localhost:8000
```

Opening `index.html` directly works for everything except the 3D viewer, which needs `http://` to fetch its scenes.

## Layout

| Path | Contents |
|---|---|
| `index.html` | Page content (hero, abstract, method, dataset, results, 3D viewer, BibTeX) |
| `assets/css/style.css` | All styles |
| `assets/js/main.js` | Clip / scene lists and interactions |
| `assets/js/tables.js` | Result tables, generated from the paper source (do not edit by hand) |
| `assets/images/` | Figures exported from the paper (WebP) and `og.jpg` social preview |
| `assets/dynamic/` | Apple Vision Pro comparison clips + thumbnails |
| `assets/js/pointcloud.js` | Rebuilds the compact 3D scenes into viser recordings in the browser |
| `assets/pointcloud/` | Compact 3D scenes, synced input overlays, thumbnails |
| `viser-client/` | Prebuilt [viser](https://viser.studio) web client, plus a one-line script that reads options from the URL hash (keep it when rebuilding) |
| `tools/` | `tex_to_tables_js.py`, `ply_to_viser.py`, `viser_to_web.py` |

## Common edits

- **Paper / arXiv / dataset links**: in `index.html`, replace the `<span class="btn" aria-disabled="true">` button with `<a class="btn" href="...">` and remove the "Soon" badge.
- **Author homepages**: wrap a name in the `.authors` block with `<a href="...">`.
- **Numbers changed in the paper**: `python3 tools/tex_to_tables_js.py path/to/CameraReady2027.tex > assets/js/tables.js`. The headline tiles in Results are computed from the same data.
- **Showcase clips**: `SHOWCASE` array in `assets/js/main.js`.
- **Point-cloud scenes**: `SCENES` array in `assets/js/main.js`. New recordings:
  `python tools/ply_to_viser.py --input <frames_dir> --output raw/<id>.viser --fps 10`, then
  `python tools/viser_to_web.py --output-dir assets/pointcloud/scenes raw/<id>.viser` (about 2 MB per scene).
  Needs `pip install viser plyfile numpy zstandard msgspec pillow`. `raw/` is git-ignored; the full-resolution
  recordings of the current scenes are in commit `cb4e6f7` under `assets/pointcloud/recordings/`.
- **Repository renamed**: update the absolute `og:image` URL in `index.html`.

## Deploy

Settings → Pages → *Deploy from a branch* → `main` / `(root)`.

- Do not use Git LFS: GitHub Pages does not serve LFS files.
- `.nojekyll` makes Pages publish the files as they are. If files come back empty after a deploy, push again to republish.
- Keep every file under 100 MB.
