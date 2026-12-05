// Cover trim (templates/oi/edit/upload_cover.html): finds the corners of a
// cover in a scan or photo and renders it straight. Pure functions on
// {width, height, data} RGBA images; the browser layer is window.CoverTrim.
(function () {
  'use strict';

  const WORK = 2048; // long side of the working copy
  const SMALL = 512; // long side of the copy that is flooded
  const NOISE = 4; // a jump above NOISE x the frame noise stops the flood
  const FILL = 0.08; // the region may differ this much from its quad
  const NORMALS = 60; // normals per side in refineSide
  const LONGEST = 3000; // long side of the output
  const STRIP = 128; // most output rows rendered at once
  const BOX = 4 * 1024 * 1024; // most source pixels read at once

  /** Box-shrinks by an integer factor: a warp sampling each pixel once. */
  function shrink(image, factor) {
    const width = Math.floor(image.width / factor);
    const height = Math.floor(image.height / factor);
    const [w, h] = [width * factor, height * factor];
    const map = squareToQuad([[0, 0], [w, 0], [w, h], [0, h]]);
    const data = new Uint8ClampedArray(width * height * 4);
    warp(image, {map, size: {width, height}, k: factor},
         [0, 0, width, height], {data});
    return {width, height, data};
  }

  /** The largest channel difference of the pixels at byte offsets i, j. */
  function jump(data, i, j) {
    const step = (c) => Math.abs(data[i + c] - data[j + c]);
    return Math.max(step(0), step(1), step(2));
  }

  /** Median neighbour jump of the quietest band along a side, >= 1. */
  function frameNoise(image) {
    const w = image.width - 1, h = image.height - 1, row = image.width * 4;
    const n = Math.max(2, Math.round(0.02 * Math.min(w, h)));
    const boxes = [[0, 0, w, n], [0, h - n, w, h], [0, 0, n, h],
                   [w - n, 0, w, h]];
    return Math.max(1, Math.min(...boxes.map(function ([x0, y0, x1, y1]) {
      const jumps = [];
      for (let y = y0; y < y1; y++) {
        for (let x = x0, p = (y * w + y + x) * 4; x < x1; x++, p += 4) {
          jumps.push(jump(image.data, p, p + 4), jump(image.data, p, p + row));
        }
      }
      return jumps.sort((a, b) => a - b)[jumps.length >> 1]; // median
    })));
  }

  /** BFS over 4-neighbours; take(p, q) marks q and says if it joins. */
  function fill(queue, tail, width, height, take) {
    for (let head = 0; head < tail; head++) {
      const p = queue[head], x = p % width;
      if (x > 0 && take(p, p - 1)) queue[tail++] = p - 1;
      if (x < width - 1 && take(p, p + 1)) queue[tail++] = p + 1;
      if (p >= width && take(p, p - width)) queue[tail++] = p - width;
      const below = p + width;
      if (below < width * height && take(p, below)) queue[tail++] = below;
    }
    return tail;
  }

  /** Flood from the frame, stopped by jumps over NOISE x frame noise. */
  function backgroundFlood(image) {
    const {width, height, data} = image;
    const limit = NOISE * frameNoise(image);
    const mask = new Uint8Array(width * height); // 1 = background
    const queue = new Int32Array(width * height);
    let tail = 0;
    for (let p = 0; p < width * height; p++) {
      const x = p % width, y = (p - x) / width;
      if (x === 0 || x === width - 1 || y === 0 || y === height - 1) {
        mask[p] = 1;
        queue[tail++] = p;
      }
    }
    const joins = (p, q) => !mask[q] && jump(data, p * 4, q * 4) <= limit;
    fill(queue, tail, width, height, (p, q) => joins(p, q) && (mask[q] = 1));
    return mask;
  }

  /** Largest dry region on <= 1 side: {area, points} of its row ends. */
  function pickBlob(image, mask) {
    const {width, height} = image;
    const labels = new Int32Array(width * height), queue = labels.slice();
    let best = 0, area = 0, label = 0;
    const dry = (q) => !mask[q] && !labels[q];
    const take = (p, q) => dry(q) && (labels[q] = label) > 0; // label it
    for (let start = 0; start < labels.length; start++) {
      if (mask[start] || labels[start]) continue;
      labels[start] = ++label;
      queue[0] = start;
      const size = fill(queue, 1, width, height, take);
      let sides = 0; // bits 1, 2, 4, 8: touches left, right, top, bottom
      for (let i = 0; i < size; i++) {
        const x = queue[i] % width, y = (queue[i] - x) / width;
        sides |= (x <= 1) | (x >= width - 2) << 1 | (y <= 1) << 2 |
          (y >= height - 2) << 3;
      }
      const touched = [1, 2, 4, 8].filter((bit) => sides & bit).length;
      if (size > area && touched <= 1) [best, area] = [label, size];
    }
    if (area < 0.05 * width * height) return null;
    const points = [];
    for (let y = 0; y < height; y++) {
      const row = labels.subarray(y * width, (y + 1) * width);
      const a = row.indexOf(best), b = row.lastIndexOf(best) + 1;
      if (a >= 0) points.push([a, y], [a, y + 1], [b, y], [b, y + 1]);
    }
    return {area, points};
  }

  /** Cross product of b - a and c - a. */
  function cross(a, b, c) {
    return (b[0] - a[0]) * (c[1] - a[1]) - (b[1] - a[1]) * (c[0] - a[0]);
  }

  /** Convex hull, Andrew's monotone chain; clockwise on screen (y down). */
  function hull(points) {
    const sorted = points.slice().sort((p, q) => p[0] - q[0] || p[1] - q[1]);
    const chain = function (o, p) {
      while (o.length > 1 && cross(o.at(-2), o.at(-1), p) <= 0) o.pop();
      o.push(p);
      return o;
    };
    const lower = sorted.reduce(chain, []).slice(0, -1);
    return lower.concat(sorted.reverse().reduce(chain, []).slice(0, -1));
  }

  /** The largest quad with its corners on a convex polygon, in order. */
  function maxQuad(poly) {
    // for each diagonal i-k, j is the vertex farthest from it on one side
    // and l on the other; both only move forward as k grows: O(n^2)
    const n = poly.length;
    const area = (i, j, k) =>
      Math.abs(cross(poly[i % n], poly[j % n], poly[k % n]));
    let best = null, most = -1;
    for (let i = 0; i < n; i++) {
      let j = i + 1, l = i + 3;
      for (let k = i + 2; k < i + n - 1; k++) {
        while (j + 1 < k && area(i, j + 1, k) >= area(i, j, k)) j++;
        l = Math.max(l, k + 1);
        while (l + 1 < i + n && area(k, l + 1, i) >= area(k, l, i)) l++;
        const quad = area(i, j, k) + area(k, l, i);
        if (quad > most) [most, best] = [quad, [i, j, k, l]];
      }
    }
    return best && best.map((m) => poly[m % n]);
  }

  /** Adds the bilinear RGB at (x, y) to acc; pixel i spans [i, i + 1). */
  function sample(tile, x, y, acc) {
    const w = tile.width, h = tile.height, data = tile.data;
    const fx = Math.min(Math.max(x - 0.5 - (tile.left || 0), 0), w - 1);
    const fy = Math.min(Math.max(y - 0.5 - (tile.top || 0), 0), h - 1);
    const x0 = Math.min(Math.floor(fx), Math.max(w - 2, 0));
    const y0 = Math.min(Math.floor(fy), Math.max(h - 2, 0));
    const ax = fx - x0, ay = fy - y0, i = (y0 * w + x0) * 4;
    const rt = x0 + 1 < w ? 4 : 0, dn = y0 + 1 < h ? w * 4 : 0;
    for (let c = i; c < i + 3; c++) {
      const top = data[c] + ax * (data[c + rt] - data[c]);
      const low = data[c + dn] + ax * (data[c + dn + rt] - data[c + dn]);
      acc[c - i] += top + ay * (low - top);
    }
  }

  /** Offset of the strongest edge on a normal, from reach[0] to [1]. */
  function strongest(image, x, y, normal, reach) {
    const profile = [];
    for (let s = reach[0] - 1; s <= reach[1] + 1; s++) {
      profile.push(new Float64Array(3));
      sample(image, x + s * normal[0], y + s * normal[1], profile.at(-1));
    }
    const slopes = profile.map((p, i) => i < 1 || i >= profile.length - 1 ?
      0 : [0, 1, 2].reduce((sum, c) =>
        sum + Math.abs(profile[i + 1][c] - profile[i - 1][c]), 0));
    const top = Math.max(1, slopes.indexOf(Math.max(...slopes)));
    const a = slopes[top - 1], b = slopes[top], c = slopes[top + 1];
    const shift = a - 2 * b + c < 0 ? (a - c) / (2 * (a - 2 * b + c)) : 0;
    return top + reach[0] - 1 + Math.max(-0.5, Math.min(0.5, shift));
  }

  /** Total least squares line {x, y, dx, dy} through points. */
  function fitLine(points) {
    const x = points.reduce((s, p) => s + p[0], 0) / points.length;
    const y = points.reduce((s, p) => s + p[1], 0) / points.length;
    const sum = (f) => points.reduce((s, p) => s + f(p[0] - x, p[1] - y), 0);
    const angle = Math.atan2(2 * sum((u, v) => u * v),
                             sum((u, v) => u * u - v * v)) / 2;
    return {x, y, dx: Math.cos(angle), dy: Math.sin(angle)};
  }

  /** Side near a-b: strongest edges on normals, trimmed least squares. */
  function refineSide(image, a, b, reach) {
    const length = Math.hypot(b[0] - a[0], b[1] - a[1]);
    const normal = [(a[1] - b[1]) / length, (b[0] - a[0]) / length];
    const points = [];
    for (let i = 0; i < NORMALS; i++) {
      const t = 0.1 + 0.8 * (i + 0.5) / NORMALS;
      const x = a[0] + t * (b[0] - a[0]), y = a[1] + t * (b[1] - a[1]);
      const s = strongest(image, x, y, normal, reach);
      points.push([x + s * normal[0], y + s * normal[1]]);
    }
    let line = fitLine(points);
    for (let round = 0; round < 2; round++) {
      const off = points.map((p) =>
        Math.abs((p[0] - line.x) * line.dy - (p[1] - line.y) * line.dx));
      const cut = off.slice().sort((p, q) => p - q)[NORMALS * 3 / 5];
      line = fitLine(points.filter((p, i) => off[i] <= cut));
    }
    return line;
  }

  /** Where lines p and q meet, or null if they are parallel. */
  function meet(p, q) {
    const det = p.dx * q.dy - p.dy * q.dx;
    if (Math.abs(det) < 1e-9) return null;
    const s = ((q.x - p.x) * q.dy - (q.y - p.y) * q.dx) / det;
    return [p.x + s * p.dx, p.y + s * p.dy];
  }

  /** {found, corners} of the cover, clockwise from the top left. */
  function detect(image) {
    const {width, height} = image;
    const none = {found: false,
                  corners: [[0, 0], [width, 0], [width, height], [0, height]]};
    const factor = Math.max(1, Math.ceil(Math.max(width, height) / SMALL));
    const small = shrink(image, factor);
    const blob = pickBlob(small, backgroundFlood(small));
    const quad = blob && maxQuad(hull(blob.points));
    if (!quad) return none;
    // a cover's region fills its quad; a region of cover art does not
    const quadArea = (cross(quad[0], quad[1], quad[2]) +
                      cross(quad[0], quad[2], quad[3])) / 2;
    if (Math.abs(blob.area / quadArea - 1) > FILL) return none;
    const big = quad.map((p) => [p[0] * factor, p[1] * factor]);
    const lines = big.map((p, i) =>
      refineSide(image, p, big[(i + 1) % 4], [-2 * factor, 5 * factor]));
    const corners = lines.map((line, i) => meet(lines[(i + 3) % 4], line));
    if (corners.some((p) => !p)) return none;
    const sums = corners.map((p) => p[0] + p[1]);
    const first = sums.indexOf(Math.min(...sums)); // the top left corner
    const found = corners.slice(first).concat(corners.slice(0, first))
      .map((p) => [Math.min(Math.max(p[0], 0), width),
                   Math.min(Math.max(p[1], 0), height)]);
    return {found: true, corners: found};
  }

  /** Heckbert 1989: x = (a u + b v + c) / (g u + h v + 1), y alike. */
  function squareToQuad(quad) {
    const [[x0, y0], [x1, y1], [x2, y2], [x3, y3]] = quad;
    const dx1 = x1 - x2, dx2 = x3 - x2, dx3 = x0 - x1 + x2 - x3;
    const dy1 = y1 - y2, dy2 = y3 - y2, dy3 = y0 - y1 + y2 - y3;
    const den = dx1 * dy2 - dx2 * dy1;
    const g = (dx3 * dy2 - dx2 * dy3) / den, h = (dx1 * dy3 - dx3 * dy1) / den;
    return [x1 - x0 + g * x1, x3 - x0 + h * x3, x0,
            y1 - y0 + g * y1, y3 - y0 + h * y3, y0, g, h];
  }

  /** Zhang and He 2007: width / height of the rectangle seen as quad. */
  function aspect(quad, width, height) {
    const m = [quad[0], quad[1], quad[3], quad[2]].map((p) =>
      [p[0] - width / 2, p[1] - height / 2, 1]);
    const cut = (p, q, r) => (p[1] * q[2] - p[2] * q[1]) * r[0] +
      (p[2] * q[0] - p[0] * q[2]) * r[1] + (p[0] * q[1] - p[1] * q[0]) * r[2];
    const k2 = cut(m[0], m[3], m[2]) / cut(m[1], m[3], m[2]);
    const k3 = cut(m[0], m[3], m[1]) / cut(m[2], m[3], m[1]);
    const n2 = m[1].map((x, i) => k2 * x - m[0][i]);
    const n3 = m[2].map((x, i) => k3 * x - m[0][i]);
    const f2 = -(n2[0] * n3[0] + n2[1] * n3[1]) / (n2[2] * n3[2]);
    const long = Math.max(width, height);
    if (f2 > (0.3 * long) ** 2 && f2 < (3 * long) ** 2) {
      return Math.sqrt((n2[0] ** 2 + n2[1] ** 2 + f2 * n2[2] ** 2) /
                       (n3[0] ** 2 + n3[1] ** 2 + f2 * n3[2] ** 2));
    }
    // no perspective, or a focal length beyond 0.3-3 x the long side
    const side = (i, j) => Math.hypot(quad[j][0] - quad[i][0],
                                      quad[j][1] - quad[i][1]);
    return (side(0, 1) + side(3, 2)) / (side(0, 3) + side(1, 2));
  }

  /** {low, high} singular values of the output Jacobian, 33 x 33 grid. */
  function spread(map, width, height) {
    const [a, b, c, d, e, f, g, h] = map;
    let low = Infinity, high = 0;
    for (let i = 0; i <= 32; i++) {
      for (let j = 0; j <= 32; j++) {
        const u = i / 32, v = j / 32, w = g * u + h * v + 1;
        const x = (a * u + b * v + c) / w, y = (d * u + e * v + f) / w;
        const p = (a - g * x) / w / width, q = (b - h * x) / w / height;
        const r = (d - g * y) / w / width, s = (e - h * y) / w / height;
        const mean = (p * p + q * q + r * r + s * s) / 2;
        const root = Math.sqrt(Math.max(0, mean ** 2 - (p * s - q * r) ** 2));
        low = Math.min(low, Math.sqrt(Math.max(0, mean - root)));
        high = Math.max(high, Math.sqrt(mean + root));
      }
    }
    return {low, high};
  }

  /** {map, size, k}: the largest output with no direction magnified. */
  function plan(corners, turns, width, height) {
    const quad = corners.map((p, i) => corners[(i + 4 - turns % 4) % 4]);
    const ratio = aspect(quad, width, height), map = squareToQuad(quad);
    const unit = spread(map, ratio, 1).low; // singular values of 1 x ratio
    const scale = Math.min(unit, LONGEST / Math.max(ratio, 1));
    const size = {width: Math.max(1, Math.floor(scale * ratio + 1e-9)),
                  height: Math.max(1, Math.floor(scale + 1e-9))};
    const high = spread(map, size.width, size.height).high;
    return {map, size, k: Math.min(4, Math.max(1, Math.ceil(high - 1e-6)))};
  }

  /** [left, top, width, height] of a width x height source read by rect. */
  function sourceBox(job, rect, width, height) {
    const [a, b, c, d, e, f, g, h] = job.map;
    const xs = [], ys = [];
    for (const [u, v] of [[0, 0], [1, 0], [0, 1], [1, 1]]) {
      const s = (rect[0] + u * rect[2]) / job.size.width;
      const t = (rect[1] + v * rect[3]) / job.size.height;
      const w = g * s + h * t + 1;
      xs.push((a * s + b * t + c) / w);
      ys.push((d * s + e * t + f) / w);
    }
    const x0 = Math.max(0, Math.floor(Math.min(...xs)) - 2);
    const y0 = Math.max(0, Math.floor(Math.min(...ys)) - 2);
    const x1 = Math.min(width, Math.ceil(Math.max(...xs)) + 2);
    const y1 = Math.min(height, Math.ceil(Math.max(...ys)) + 2);
    return [x0, y0, Math.max(1, x1 - x0), Math.max(1, y1 - y0)];
  }

  /** The output as {rect, box} parts of <= STRIP rows and <= BOX read. */
  function tiles(job, width, height) {
    const split = function (rect) {
      const box = sourceBox(job, rect, width, height);
      const [x, y, w, h] = rect;
      const small = box[2] * box[3] <= BOX && h <= STRIP;
      if (small || w * h === 1) return [{rect, box}];
      const columns = h <= STRIP && w >= h; // halve the width, else height
      const halves = columns ?
        [[x, y, w >> 1, h], [x + (w >> 1), y, w - (w >> 1), h]] :
        [[x, y, w, h >> 1], [x, y + (h >> 1), w, h - (h >> 1)]];
      return halves.flatMap(split);
    };
    return split([0, 0, job.size.width, job.size.height]);
  }

  /** Fills out, output rect [left, top, w, h]: k x k samples per pixel. */
  function warp(tile, job, rect, out) {
    const [a, b, c, d, e, f, g, h] = job.map, {k, size} = job;
    const acc = new Float64Array(3);
    for (let v = rect[1], o = 0; v < rect[1] + rect[3]; v++) {
      for (let u = rect[0]; u < rect[0] + rect[2]; u++, o += 4) {
        acc.fill(0);
        for (let j = 0; j < k; j++) {
          const t = (v + (j + 0.5) / k) / size.height;
          for (let i = 0; i < k; i++) {
            const s = (u + (i + 0.5) / k) / size.width;
            const w = g * s + h * t + 1;
            sample(tile, (a * s + b * t + c) / w, (d * s + e * t + f) / w, acc);
          }
        }
        for (let n = 0; n < 3; n++) out.data[o + n] = acc[n] / (k * k);
        out.data[o + 3] = 255;
      }
    }
  }

  /** Pixels of box [left, top, width, height] of source, drawn w x h. */
  function pixels(source, box, w, h) {
    const canvas = Object.assign(document.createElement('canvas'),
                                 {width: w, height: h});
    const context = canvas.getContext('2d', {willReadFrequently: true});
    context.imageSmoothingQuality = 'high';
    context.fillStyle = '#fff'; // transparent parts of a PNG become white
    context.fillRect(0, 0, w, h);
    context.drawImage(source, ...box, 0, 0, w, h);
    const data = context.getImageData(0, 0, w, h).data;
    return {width: w, height: h, data, left: box[0], top: box[1]};
  }

  /** Decodes file with its EXIF orientation and finds the cover. */
  async function load(file) {
    const previewUrl = URL.createObjectURL(file);
    let source = null;
    try {
      source = await createImageBitmap(file, {imageOrientation: 'from-image'})
        .catch(async function () {
          // <img> applies EXIF too; its decode() rejects a broken file
          const image = Object.assign(new Image(), {src: previewUrl});
          await image.decode();
          return image;
        });
      const {width, height} = source; // an <img> outside the page: natural
      const scale = Math.min(1, WORK / Math.max(width, height));
      const [w, h] = [width, height].map((n) => Math.round(n * scale));
      const work = pixels(source, [0, 0, width, height], w, h);
      const result = detect(work);
      const corners = result.corners.map((p) =>
        [p[0] * width / work.width, p[1] * height / work.height]);
      return {width, height, previewUrl, corners, found: result.found, source};
    } catch (failure) {
      release({source, previewUrl});
      throw failure;
    }
  }

  /** Renders part by part, yielding between them; JPEG 0.8, no EXIF. */
  async function render(loaded, corners, turns, options) {
    const progress = (options && options.onProgress) || function () {};
    const job = plan(corners, turns, loaded.width, loaded.height);
    const canvas = Object.assign(document.createElement('canvas'), job.size);
    const context = canvas.getContext('2d');
    let done = 0;
    for (const {rect, box} of tiles(job, loaded.width, loaded.height)) {
      const out = context.createImageData(rect[2], rect[3]);
      warp(pixels(loaded.source, box, box[2], box[3]), job, rect, out);
      context.putImageData(out, rect[0], rect[1]);
      done += rect[2] * rect[3];
      progress(done / (job.size.width * job.size.height));
      await new Promise((resolve) => setTimeout(resolve, 0));
    }
    const blob = await new Promise((resolve) =>
      canvas.toBlob(resolve, 'image/jpeg', 0.8));
    if (!blob) throw new Error('cover_trim: JPEG encoding failed');
    return blob;
  }

  /** Frees what load holds: the decoded image and the preview URL. */
  function release(loaded) {
    if (loaded.source && loaded.source.close) loaded.source.close();
    URL.revokeObjectURL(loaded.previewUrl);
  }

  const api = {shrink, backgroundFlood, pickBlob, hull, maxQuad, refineSide,
               meet, detect, squareToQuad, aspect, spread, plan,
               sourceBox, tiles, warp, load, render, release};
  if (typeof module !== 'undefined') module.exports = api;
  if (typeof window !== 'undefined') window.CoverTrim = api;
})();
