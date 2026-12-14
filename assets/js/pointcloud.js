/* Rebuilds .viser recordings from the compact files written by tools/viser_to_web.py. */
(function (root) {
  "use strict";

  /* float -> IEEE half. Values here are small, so overflow is not handled. */
  const f32 = new Float32Array(1);
  const u32 = new Uint32Array(f32.buffer);
  function half(v) {
    f32[0] = v;
    const b = u32[0], sign = (b >>> 16) & 0x8000, exp = (b >>> 23) & 255;
    if (exp < 113) return sign | Math.round(Math.abs(v) * 16777216); // subnormal
    return (sign | ((exp - 112) << 10) | ((b >>> 13) & 1023)) + ((b >>> 12) & 1);
  }

  /* Wrap bytes as a zstd frame of raw blocks: the viser client only reads zstd. */
  function zstdStore(bytes) {
    const MAX = 1 << 17;
    const head = new Uint8Array(17), view = new DataView(head.buffer);
    view.setBigUint64(0, BigInt(bytes.length), true); // viser: decompressed size
    view.setUint32(8, 0xfd2fb528, true);              // zstd magic
    head[12] = 0xa0;                                  // single segment, 4-byte content size
    view.setUint32(13, bytes.length, true);
    const parts = [head];
    for (let i = 0; i < bytes.length; i += MAX) {
      const n = Math.min(MAX, bytes.length - i);
      const h = (n << 3) | (i + n === bytes.length ? 1 : 0);
      parts.push(new Uint8Array([h & 255, (h >> 8) & 255, h >> 16]), bytes.subarray(i, i + n));
    }
    return parts;
  }

  /* data: unzipped .bin. getPixels(width, height): RGBA bytes of the color atlas.
   * pause(): awaited between frames so that the page stays responsive. */
  async function decode(data, getPixels, pause) {
    const metaBytes = new DataView(data.buffer, data.byteOffset).getUint32(0, true);
    let pos = 4 + metaBytes;
    const m = JSON.parse(new TextDecoder().decode(data.subarray(4, pos)));
    const header = data.subarray(pos, pos += m.headerBytes);
    const size = m.rows * m.cols, total = m.frames * size;
    const mask = data.subarray(pos, pos += Math.ceil(total / 8));
    const low = data.subarray(pos, pos += total);
    const high = data.subarray(pos, pos += total);

    const atlasWidth = m.atlasCols * m.tileWidth;
    const rgba = await getPixels(atlasWidth, Math.ceil(m.frames / m.atlasCols) * m.tileHeight);

    const counts = new Array(m.frames).fill(0);
    const isValid = (i) => (mask[i >> 3] >> (i & 7)) & 1;
    for (let i = 0; i < total; i++) counts[(i / size) | 0] += isValid(i);

    // Layout: u64 header size, header, then 8-byte aligned buffers (points, colors, points, ...).
    const align = (n) => (n + 7) & ~7;
    let end = 8 + header.length;
    const offsets = counts.map((n) => {
      const points = align(end), colors = align(points + n * 6);
      end = colors + n * 3;
      return [points, colors];
    });
    const out = new Uint8Array(end);
    new DataView(out.buffer).setBigUint64(0, BigInt(header.length), true);
    out.set(header, 8);

    const [cx, cy, cz] = m.center;
    const rayX = Float64Array.from({ length: m.cols }, (_, x) => (m.x0 + m.dx * x) / m.focal);
    const line = new Int32Array(m.cols + 1); // disparities of the row above, shifted by one
    for (let f = 0, i = 0; f < m.frames; f++) {
      const points = new Uint16Array(out.buffer, offsets[f][0], counts[f] * 3);
      let p = 0, c = offsets[f][1];
      const tile = (Math.floor(f / m.atlasCols) * m.tileHeight * atlasWidth + (f % m.atlasCols) * m.tileWidth) * 4;
      line.fill(0);
      for (let y = 0; y < m.rows; y++) {
        const rayY = (m.y0 + m.dy * y) / m.focal;
        let left = 0, corner = 0;
        for (let x = 0; x < m.cols; x++, i++) {
          const up = line[x + 1];
          if (isValid(i)) {
            const lo = left < up ? left : up, hi = left < up ? up : left;
            const pred = corner >= hi ? lo : corner <= lo ? hi : left + up - corner;
            const r = low[i] | (high[i] << 8);
            left = pred + (r & 1 ? -((r + 1) >> 1) : r >> 1);
            const z = 1 / (left * m.unit);
            points[p++] = half(rayX[x] * z - cx);
            points[p++] = half(rayY * z - cy);
            points[p++] = half(z - cz);
            const s = tile + (y * atlasWidth + x) * 4;
            out[c++] = rgba[s];
            out[c++] = rgba[s + 1];
            out[c++] = rgba[s + 2];
          }
          corner = up;
          line[x + 1] = left;
        }
      }
      if (pause) await pause();
    }
    return out;
  }

  async function imagePixels(blob, width, height) {
    const bitmap = await createImageBitmap(blob);
    const canvas = document.createElement("canvas");
    canvas.width = width;
    canvas.height = height;
    const ctx = canvas.getContext("2d", { willReadFrequently: true });
    ctx.drawImage(bitmap, 0, 0);
    bitmap.close();
    return ctx.getImageData(0, 0, width, height).data;
  }

  /* Download a scene and return it as a .viser Blob. */
  async function load(base, signal) {
    const get = async (url, read) => {
      for (let tries = 1; ; tries++) {
        try {
          // A retry must not get the same broken response back from the browser cache.
          const res = await fetch(url, { signal, cache: tries > 1 ? "reload" : "default" });
          if (!res.ok) throw new Error(`${url}: HTTP ${res.status}`);
          return await read(res);
        } catch (e) {
          if (signal.aborted || tries === 3) throw e;
          await new Promise((resolve) => setTimeout(resolve, 1000 * tries));
        }
      }
    };
    const [bin, image] = await Promise.all([
      get(`${base}.bin`, (r) => new Response(r.body.pipeThrough(new DecompressionStream("gzip"))).arrayBuffer()),
      get(`${base}.webp`, (r) => r.blob()),
    ]);
    const pause = async () => {
      await new Promise((resolve) => setTimeout(resolve));
      signal.throwIfAborted();
    };
    const bytes = await decode(new Uint8Array(bin), (w, h) => imagePixels(image, w, h), pause);
    return new Blob(zstdStore(bytes));
  }

  root.PointCloud = { load, decode, zstdStore };
})(globalThis);
