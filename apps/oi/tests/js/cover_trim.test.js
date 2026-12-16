// Tests of static/js/oi/cover_trim.js on synthetic images:
// node --test apps/oi/tests/js/cover_trim.test.js
'use strict';
const test = require('node:test');
const assert = require('node:assert');
const T = require('../../../../static/js/oi/cover_trim.js');

/** A seeded pseudo-random generator in [0, 1). */
function random(seed) {
  let s = seed >>> 0;
  return () => (s = (s * 1664525 + 1013904223) >>> 0) / 2 ** 32;
}
/** Image of width x height with colour(x, y) -> [r, g, b] per pixel. */
function image(width, height, colour) {
  const data = new Uint8ClampedArray(width * height * 4);
  for (let y = 0, o = 0; y < height; y++) {
    for (let x = 0; x < width; x++, o += 4) {
      data.set([...colour(x + 0.5, y + 0.5), 255], o);
    }
  }
  return {width, height, data};
}
/** Whether point (x, y) is inside the clockwise quad. */
function inside(quad, x, y) {
  return quad.every((a, i, q, b = q[(i + 1) % 4]) =>
    (b[0] - a[0]) * (y - a[1]) - (b[1] - a[1]) * (x - a[0]) >= 0);
}
/** Cover art: colour waves that change at every pixel, fixed by seed. */
function art(seed) {
  const [a, b, c] = [5, 7, 11].map((n) => n + seed);
  return (x, y) => [128 + 100 * Math.sin(x / a) * Math.cos(y / b),
                    128 + 100 * Math.sin((x + y) / c),
                    128 + 100 * Math.cos(x / b - y / a)];
}
/** A scene: background, the cover quad with its art, extra paint. */
function scene(width, height, quad, back, extra) {
  const noise = random(7), cover = art(3);
  return image(width, height, (x, y) => {
    const n = (noise() - 0.5) * 4;
    const base = (extra && extra(x, y)) ||
      (inside(quad, x, y) ? cover(x, y) : back(x, y));
    return base.map((v) => v + n);
  });
}
/** Largest corner distance between two quads, any starting corner. */
function cornerError(found, truth) {
  let best = Infinity;
  for (let k = 0; k < 4; k++) {
    best = Math.min(best, Math.max(...truth.map((p, i) => Math.hypot(
      p[0] - found[(i + k) % 4][0], p[1] - found[(i + k) % 4][1]))));
  }
  return best;
}
/** A rectangle w x h tilted by angles about x and y, seen by a camera. */
function project(w, h, tiltX, tiltY, focal, size) {
  const [cx, sx, cy, sy] = [Math.cos(tiltX), Math.sin(tiltX),
                            Math.cos(tiltY), Math.sin(tiltY)];
  return [[-w, -h], [w, -h], [w, h], [-w, h]].map(([x, y]) => {
    const y1 = y * cx, z1 = y * sx;
    const x2 = x * cy + z1 * sy, z2 = -x * sy + z1 * cy + 3 * size;
    return [size / 2 + focal * x2 / z2, size / 2 + focal * y1 / z2];
  });
}

// Proves Heckbert's closed form sends the square's corners to the quad's.
test('squareToQuad maps the unit square exactly', () => {
  const r = random(1);
  for (let n = 0; n < 50; n++) {
    const quad = [[0, 0], [1, 0], [1, 1], [0, 1]].map(([u, v]) =>
      [u * 600 + r() * 400, v * 600 + r() * 400]);
    const [a, b, c, d, e, f, g, h] = T.squareToQuad(quad);
    [[0, 0], [1, 0], [1, 1], [0, 1]].forEach(([u, v], i) => {
      const w = g * u + h * v + 1;
      assert.ok(Math.abs((a * u + b * v + c) / w - quad[i][0]) < 1e-9);
      assert.ok(Math.abs((d * u + e * v + f) / w - quad[i][1]) < 1e-9);
    });
  }
});
/** Width / height from the mean of the quad's opposite sides. */
function meanOfSides(quad) {
  const side = (i, j) => Math.hypot(quad[j][0] - quad[i][0],
                                    quad[j][1] - quad[i][1]);
  return (side(0, 1) + side(3, 2)) / (side(0, 3) + side(1, 2));
}

// Proves Zhang and He recover the true ratio where side lengths cannot.
test('aspect within 0.2% up to 35 degrees; mean of sides fails', () => {
  for (const degrees of [0, 5, 15, 25, 35]) {
    for (const [ax, ay] of [[0.8, 0.6], [0.6, 0.8], [0.7, 0.7]]) {
      const t = degrees * Math.PI / 180;
      const quad = project(375, 500, ax * t, ay * t, 4000, 4000);
      const ratio = T.aspect(quad, 4000, 4000);
      assert.ok(Math.abs(ratio / 0.75 - 1) < 0.002, `${degrees} ${ratio}`);
    }
  }
  const mean = meanOfSides(project(375, 500, Math.PI / 6, 0, 4000, 4000));
  assert.ok(Math.abs(mean / 0.75 - 1) > 0.05, `${mean}`);
});

// Proves the fallback: a tilted quad whose focal is 5 x the long side.
test('aspect falls back to the mean of sides for a far focal', () => {
  const quad = project(375, 500, 0.3, 0.2, 20000, 4000);
  assert.ok(Math.abs(T.aspect(quad, 4000, 4000) - meanOfSides(quad)) < 1e-12);
});

// Proves the output size: no direction magnified, long side <= 3000.
test('plan never magnifies; long side <= 3000', () => {
  const r = random(2);
  for (let n = 0; n < 200; n++) {
    const s = 500 + r() * 6000;
    const quad = [[0, 0], [1, 0], [1, 1], [0, 1]].map(([u, v]) =>
      [u * s + (1 - 2 * u) * r() * s / 3, v * s + (1 - 2 * v) * r() * s / 3]);
    const {map, size} = T.plan(quad, 0, s, s);
    assert.ok(T.spread(map, size.width, size.height).low >= 1 - 1e-9);
    assert.ok(Math.max(size.width, size.height) <= 3000);
  }
});

// Proves the same with finite differences, without spread: one output
// pixel step in any direction covers at least one source pixel.
test('finite differences agree: no output direction is magnified', () => {
  const quad = project(375, 500, 0.6, 0.4, 3000, 1300);
  const {map, size} = T.plan(quad, 0, 1300, 1300);
  const [a, b, c, d, e, f, g, h] = map;
  const at = (u, v) => {
    const s = u / size.width, t = v / size.height, w = g * s + h * t + 1;
    return [(a * s + b * t + c) / w, (d * s + e * t + f) / w];
  };
  let low = Infinity;
  for (let i = 0; i <= 40; i++) {
    for (let j = 0; j <= 40; j++) {
      const u = i * size.width / 40, v = j * size.height / 40, step = 1e-3;
      const du = at(u + step, v).map((x, n) => (x - at(u, v)[n]) / step);
      const dv = at(u, v + step).map((x, n) => (x - at(u, v)[n]) / step);
      for (let k = 0; k < 360; k++) { // the shortest image of a unit step
        const r = k * Math.PI / 180, cs = Math.cos(r), sn = Math.sin(r);
        low = Math.min(low, Math.hypot(du[0] * cs + dv[0] * sn,
                                       du[1] * cs + dv[1] * sn));
      }
    }
  }
  assert.ok(low >= 1 - 1e-3, `${low}`);
});

// Proves the reads stay small on a 50 MP photo and cover the output once.
test('tiles: every source box <= 4 MP, the output covered exactly', () => {
  for (const degrees of [0, 20, 45]) {
    const t = degrees * Math.PI / 180, [cs, sn] = [Math.cos(t), Math.sin(t)];
    const quad = [[-1500, -2000], [1500, -2000], [1500, 2000], [-1500, 2000]]
      .map(([x, y]) => [4080 + x * cs - y * sn, 3060 + x * sn + y * cs]);
    const job = T.plan(quad, 0, 8160, 6120);
    const {width, height} = job.size;
    const seen = new Uint8Array(width * height);
    for (const {rect, box} of T.tiles(job, 8160, 6120)) {
      assert.ok(box[2] * box[3] <= 4 * 1024 * 1024, `${degrees} ${box}`);
      assert.ok(rect[3] <= 128);
      for (let v = rect[1]; v < rect[1] + rect[3]; v++) {
        for (let u = rect[0]; u < rect[0] + rect[2]; u++) {
          seen[v * width + u]++;
        }
      }
    }
    assert.ok(seen.every((n) => n === 1), `${degrees}`);
  }
});
/** Renders corners and turns of source with the pure core of render. */
function warpAll(source, corners, turns) {
  const job = T.plan(corners, turns, source.width, source.height);
  const {width, height} = job.size;
  const out = {width, height, data: new Uint8ClampedArray(width * height * 4)};
  T.warp(source, job, [0, 0, width, height], out);
  return out;
}
const r3 = random(3);
const noisy = image(37, 23, () => [r3() * 255, r3() * 255, r3() * 255]);
const whole = [[0, 0], [37, 0], [37, 23], [0, 23]];
// Proves an untouched image is resampled to the very same bytes.
test('corners on the whole image give the same pixels', () => {
  const out = warpAll(noisy, whole, 0);
  assert.deepStrictEqual([out.width, out.height], [37, 23]);
  assert.deepStrictEqual(out.data, noisy.data);
});

// Proves a quarter turn only moves pixels, clockwise, with no blur.
test('turns 1 to 3 move the pixels exactly, clockwise', () => {
  for (let turns = 1; turns < 4; turns++) {
    const out = warpAll(noisy, whole, turns);
    let expected = noisy;
    for (let t = 0; t < turns; t++) {
      const {width, height, data} = expected;
      expected = image(height, width, (x, y) => {
        const i = ((height - 1 - Math.floor(x)) * width + Math.floor(y)) * 4;
        return [data[i], data[i + 1], data[i + 2]];
      });
    }
    assert.deepStrictEqual(out.data, expected.data, `turns ${turns}`);
  }
});

// Proves the k x k area samples average fine detail instead of aliasing.
test('a 1 px checkerboard reduced to 0.4 has no moire', () => {
  const board = image(200, 200, (x, y) =>
    Array(3).fill((Math.floor(x) + Math.floor(y)) % 2 ? 255 : 0));
  const map = T.squareToQuad([[0, 0], [200, 0], [200, 200], [0, 200]]);
  const k = Math.min(4, Math.ceil(T.spread(map, 80, 80).high));
  const out = {width: 80, height: 80, data: new Uint8ClampedArray(25600)};
  T.warp(board, {map, size: out, k}, [0, 0, 80, 80], out);
  const greys = out.data.filter((v, i) => i % 4 === 0);
  assert.ok(Math.min(...greys) > 100 && Math.max(...greys) < 155,
            `${Math.min(...greys)} ${Math.max(...greys)}`);
});
/** detect on image, then the corner error against truth in pixels. */
async function detected(picture, truth) {
  const result = await T.detect(picture);
  assert.ok(result.found, 'found');
  return cornerError(result.corners, truth);
}

// Proves a white page edge beside the cover is kept, not the cover cut:
// the cover's outline inside the corners, the strip at most its width. A
// strip that runs straight on with the cover's sides shows no turn, so it
// cannot be told from a white band printed along the cover's edge.
test('detect: a turned scan with a white strip beside the cover', async () => {
  const t = 8 * Math.PI / 180, [c, s] = [Math.cos(t), Math.sin(t)];
  const turn = (x, y) => [512 + x * c - y * s, 640 + x * s + y * c];
  const quad = [[-300, -400], [300, -400], [300, 400], [-300, 400]]
    .map(([x, y]) => turn(x, y));
  const strip = [[300, -400], [308, -400], [308, 400], [300, 400]]
    .map(([x, y]) => turn(x, y));
  const picture = scene(1024, 1280, quad, () => [180, 182, 178],
                        (x, y) => inside(strip, x, y) && [250, 250, 250]);
  const result = await T.detect(picture);
  assert.ok(result.found, 'found');
  assert.ok(cutDepth(result.corners, quad) <= 1);
  assert.ok(cornerError(result.corners, quad) <= 8 + 1);
});

// Proves a thin shadow does not pull the corners off the cover.
test('detect: a light cover with a 1 px shadow', async () => {
  const quad = [[150, 120], [850, 140], [840, 1100], [140, 1080]];
  const shadow = [[850, 141], [852, 141], [842, 1102], [840, 1102]];
  const picture = scene(1024, 1280, quad, () => [236, 236, 236],
                        (x, y) => inside(shadow, x, y) && [150, 150, 150]);
  assert.ok(await detected(picture, quad) < 0.005 * Math.hypot(1024, 1280));
});

// Proves a dark object on two sides of the frame is not taken for it.
test('detect: a photo in perspective with a keyboard near it', async () => {
  const quad = project(300, 400, 0.5, 0.2, 3600, 1300)
    .map(([x, y]) => [x - 140, y + 60]);
  const keys = [[0, 0], [700, 0], [700, 160], [0, 160]];
  const picture = scene(1024, 1280, quad, (x, y) => [220 - y / 40, 218, 210],
                        (x, y) => inside(keys, x, y) && [30, 30, 35]);
  assert.ok(await detected(picture, quad) < 0.015 * Math.hypot(1024, 1280));
});

// Proves short stretches of the frame do not break the flood: a thumb on
// the frame, and table seen in a narrow gap between two dark objects.
test('detect: a thumb and a narrow gap at the frame', async () => {
  const quad = [[200, 250], [800, 260], [790, 1150], [210, 1140]];
  const dark = [[[0, 0], [300, 0], [300, 100], [0, 100]],
                [[320, 0], [1024, 0], [1024, 100], [320, 100]],
                [[480, 1220], [540, 1220], [540, 1280], [480, 1280]]];
  const picture = scene(1024, 1280, quad, () => [220, 218, 210], (x, y) =>
    dark.some((box) => inside(box, x, y)) && [40, 35, 30]);
  assert.ok(await detected(picture, quad) < 0.005 * Math.hypot(1024, 1280));
});

// Proves the corners lie on the cover's edge: no fixed inset, since the
// user's Trim Edges (default 0 px) cuts the edges at render.
test('detect: the corners lie on the cover\'s edge', async () => {
  const quad = [[180, 200], [830, 230], [800, 1110], [150, 1080]];
  const picture = scene(1024, 1280, quad, () => [35, 35, 40]);
  const result = await T.detect(picture);
  assert.ok(result.found, 'found');
  // distance of each found corner from the two cover sides through it
  const depths = result.corners.flatMap((p, i) => [i, (i + 3) % 4].map(
    (k, j, sides, a = quad[k], b = quad[(k + 1) % 4]) =>
      ((b[0] - a[0]) * (p[1] - a[1]) - (b[1] - a[1]) * (p[0] - a[0])) /
      Math.hypot(b[0] - a[0], b[1] - a[1])));
  assert.ok(Math.max(...depths.map(Math.abs)) < 1, depths.join(' '));
});

/** A cropped cover turned by degrees on white, touching all four sides. */
function turned(degrees) {
  const t = degrees * Math.PI / 180, [c, s] = [Math.cos(t), Math.sin(t)];
  const [w, h] = [300, 400], width = 2 * (w * c + h * s);
  const height = 2 * (w * s + h * c);
  const quad = [[-w, -h], [w, -h], [w, h], [-w, h]].map(([x, y]) =>
    [width / 2 + x * c - y * s, height / 2 + x * s + y * c]);
  const picture = scene(Math.round(width), Math.round(height), quad,
                        () => [250, 250, 250]);
  return {picture, quad, diagonal: Math.hypot(width, height)};
}

// Proves a corner touching a side is no contact: a cropped scan turned.
// The limit: a corner touches a side along about 1 / tan(angle) pixels,
// so below about 3 degrees it counts as an edge and nothing is proposed.
test('detect: a turned cover touching each side with a corner', async () => {
  const six = turned(6);
  assert.ok(await detected(six.picture, six.quad) < 0.005 * six.diagonal);
  assert.strictEqual((await T.detect(turned(2).picture)).found, false);
});

/**
 * A w x h cover lying turned by degrees in the middle of a size desk, as
 * on a phone photo: a pale band along its top with a dark line 12 px
 * inside the edge (a masthead's outline); page (px, 0 for none) is a page
 * block beside its right side whose top edge drops drop px outward.
 */
function lying(size, w, h, degrees, page, drop = 30) {
  const t = degrees * Math.PI / 180, [c, s] = [Math.cos(t), Math.sin(t)];
  const turn = ([x, y]) =>
    [size[0] / 2 + x * c - y * s, size[1] / 2 + x * s + y * c];
  const [u, v] = [w / 2, h / 2];
  const box = (top, low) => [[-u, top], [u, top], [u, low], [-u, low]];
  const [quad, band, line] = [box(-v, v), box(-v, 60 - v),
                              box(12 - v, 16 - v)].map((q) => q.map(turn));
  const block = [[u, -v], [u + page, drop - v], [u + page, v + 10], [u, v]]
    .map(turn);
  const picture = scene(size[0], size[1], quad, () => [200, 198, 190],
                        (x, y) => inside(line, x, y) ? [20, 20, 20] :
                          inside(band, x, y) ? [235, 215, 120] :
                          page > 0 && inside(block, x, y) && [246, 245, 240]);
  return {quad, picture};
}

/** Depth in px of the point of quad's outline deepest outside found. */
function cutDepth(found, quad) {
  let depth = 0;
  quad.forEach((a, i, q, b = q[(i + 1) % 4]) => {
    for (let k = 0; k <= 40; k++) {
      const p = [0, 1].map((n) => a[n] + k / 40 * (b[n] - a[n]));
      depth = Math.max(depth, ...found.map((e, j, f, g = f[(j + 1) % 4]) =>
        ((g[1] - e[1]) * (p[0] - e[0]) - (g[0] - e[0]) * (p[1] - e[1])) /
        Math.hypot(g[0] - e[0], g[1] - e[1])));
    }
  });
  return depth;
}

// Proves a side whose edge is unclear never cuts the cover and a page block
// is left out: a pale page block beside it, its top edge in perspective,
// and a dark line along the top inside a band close to the desk's colour.
test('detect: a page edge and a dark line along the top do not cut the ' +
     'cover', async () => {
  const {quad, picture} = lying([1300, 1400], 600, 800, -38, 30);
  const result = await T.detect(picture);
  assert.ok(result.found, 'found');
  const depth = cutDepth(result.corners, quad);
  assert.ok(depth <= 1, `cover cut by ${depth.toFixed(1)} px`);
  // the page block left out: the corners on the cover's own
  const error = cornerError(result.corners, quad);
  assert.ok(error <= 2, `corners ${error.toFixed(1)} px off`);
});

// Proves a cover lying turned by more than 15 degrees is proposed upright:
// the corners start at its own top left, not at the photo's.
test('detect: a cover lying turned by 50 degrees starts at its top left',
     async () => {
  const {quad, picture} = lying([1400, 1400], 600, 800, -50, 0);
  const result = await T.detect(picture);
  assert.ok(result.found, 'found');
  const start = Math.hypot(result.corners[0][0] - quad[0][0],
                           result.corners[0][1] - quad[0][1]);
  assert.ok(start <= 2, `first corner ${result.corners[0]}`);
  const {size} = T.plan(result.corners, 0, 1400, 1400);
  assert.ok(size.height > size.width, `${size.width} x ${size.height}`);
});

// Proves a landscape cover, a wraparound, photographed within 15 degrees
// keeps the photo's order and stays landscape.
test('detect: a landscape cover turned 10 degrees stays landscape',
     async () => {
  const {quad, picture} = lying([1400, 1400], 800, 600, 10, 0);
  const result = await T.detect(picture);
  assert.ok(result.found, 'found');
  const away = quad.map((p) => Math.hypot(p[0] - result.corners[0][0],
                                          p[1] - result.corners[0][1]));
  assert.strictEqual(away.indexOf(Math.min(...away)), 0, `${away}`);
  const {size} = T.plan(result.corners, 0, 1400, 1400);
  assert.ok(size.width > size.height, `${size.width} x ${size.height}`);
});

// Proves a page block twice as wide, its top edge in stronger perspective,
// is left out and the cover not cut.
test('detect: a wide page block beside a turned cover does not cut it',
     async () => {
  const {quad, picture} = lying([1300, 1400], 600, 800, -20, 60, 90);
  const result = await T.detect(picture);
  assert.ok(result.found, 'found');
  const depth = cutDepth(result.corners, quad);
  assert.ok(depth <= 1, `cover cut by ${depth.toFixed(1)} px`);
  const error = cornerError(result.corners, quad);
  assert.ok(error <= 3, `corners ${error.toFixed(1)} px off`);
});

// Proves a few normals that see the desk are enough to place a side: a
// page block as wide as a thick volume's tilts the start line so far into
// the cover that only a few of its normals reach the desk; the block is
// then left out.
test('detect: a page block as wide as a thick volume\'s does not cut the ' +
     'cover', async () => {
  const {quad, picture} = lying([1300, 1400], 600, 800, -20, 90, 90);
  const result = await T.detect(picture);
  assert.ok(result.found, 'found');
  const depth = cutDepth(result.corners, quad);
  assert.ok(depth <= 1, `cover cut by ${depth.toFixed(1)} px`);
  const error = cornerError(result.corners, quad);
  assert.ok(error <= 3, `corners ${error.toFixed(1)} px off`);
});

// Proves a pale frame printed on all four sides of a cover is the cover's:
// the corners stay on its outer edge, the frame is not taken for a page
// block and cut off.
test('detect: a pale frame printed on every side of the cover stays',
     async () => {
  const t = -20 * Math.PI / 180, [c, s] = [Math.cos(t), Math.sin(t)];
  const turn = ([x, y]) => [650 + x * c - y * s, 700 + x * s + y * c];
  const box = (u, v) => [[-u, -v], [u, -v], [u, v], [-u, v]].map(turn);
  const [quad, art] = [box(300, 400), box(270, 370)];
  const picture = scene(1300, 1400, quad, () => [200, 198, 190],
                        (x, y) => inside(quad, x, y) && !inside(art, x, y) &&
                          [246, 245, 240]);
  const result = await T.detect(picture);
  assert.ok(result.found, 'found');
  const depth = cutDepth(result.corners, quad);
  assert.ok(depth <= 1, `cover cut by ${depth.toFixed(1)} px`);
  const error = cornerError(result.corners, quad);
  assert.ok(error <= 2, `corners ${error.toFixed(1)} px off`);
});

/**
 * A 600 x 800 cover turned -20 degrees on a 1300 x 1400 desk of colour
 * desk; paint(p, q) -> colour or false paints in the cover's own frame,
 * p and q from its centre, x along its top side.
 */
function framed(desk, paint) {
  const t = -20 * Math.PI / 180, [c, s] = [Math.cos(t), Math.sin(t)];
  const turn = ([x, y]) => [650 + x * c - y * s, 700 + x * s + y * c];
  const quad = [[-300, -400], [300, -400], [300, 400], [-300, 400]]
    .map(turn);
  const picture = scene(1300, 1400, quad, () => desk, (x, y) =>
    paint((x - 650) * c + (y - 700) * s, -(x - 650) * s + (y - 700) * c));
  return {quad, picture};
}

// Proves a page block with the lines between its pages is left out, as on
// a phone photo of a thick album: in every 6 px of the block, 2 px of a
// line darker than the desk and 1 px darker still, on a light and on a
// dark desk, its top edge dropping outward or rising.
for (const [desk, paper, drop] of [
  [[200, 198, 190], [246, 245, 240], -15],
  [[120, 118, 112], [236, 228, 214], 30]]) {
  test(`detect: a page block with lines between its pages, desk ${desk}, ` +
       `is left out`, async () => {
    const mean = (desk[0] + desk[1] + desk[2]) / 3;
    const {quad, picture} = framed(desk, (p, q) => {
      if (p < 300 || p > 360 || q > 410 ||
          q < -400 + drop * (p - 300) / 60) {
        return false;
      }
      const d = (p - 300) % 6;
      return d < 2 ? desk.map((n) => n * 0.75) :
        d >= 3 && d < 4 ? [0.3 * mean, 0.3 * mean, 0.3 * mean] : paper;
    });
    const result = await T.detect(picture);
    assert.ok(result.found, 'found');
    const depth = cutDepth(result.corners, quad);
    assert.ok(depth <= 1, `cover cut by ${depth.toFixed(1)} px`);
    const error = cornerError(result.corners, quad);
    assert.ok(error <= 3, `corners ${error.toFixed(1)} px off`);
  });
}

// Proves bands printed along two sides of a cover on a dark desk stay the
// cover's: one dark grey, darker than the desk, one warm, far from grey.
test('detect: bands printed along two sides on a dark desk stay',
     async () => {
  const {quad, picture} = framed([90, 88, 84], (p, q) =>
    Math.abs(p) <= 300 && Math.abs(q) <= 400 &&
      (q > 330 ? [35, 35, 38] : p < -230 && [150, 110, 80]));
  const result = await T.detect(picture);
  assert.ok(result.found, 'found');
  const depth = cutDepth(result.corners, quad);
  assert.ok(depth <= 1, `cover cut by ${depth.toFixed(1)} px`);
  const error = cornerError(result.corners, quad);
  assert.ok(error <= 2, `corners ${error.toFixed(1)} px off`);
});

// Proves a pale band printed along one side only is the cover's, not a
// page block, and is not cut off: a title band, a pale sky, a grey strip
// of the art, a white band of a page block's colour; the cover's outline
// runs straight past the band, where a page block's would turn.
for (const [name, desk, colour, side, width] of [
  ['a cream title band along the top', [200, 198, 190], [240, 235, 215],
   'top', 50],
  ['a cream band along the bottom', [200, 198, 190], [240, 235, 215],
   'bottom', 50],
  ['a cream band along the top on a dark desk', [60, 60, 60],
   [240, 235, 215], 'top', 30],
  ['a grey strip along the bottom', [200, 198, 190], [150, 150, 155],
   'bottom', 60],
  ['a pale sky along the top', [200, 198, 190], [215, 225, 235], 'top', 60],
  ['a white band along the right side', [200, 198, 190], [246, 245, 240],
   'right', 40]]) {
  test(`detect: ${name}, printed, stays`, async () => {
    const band = {top: (p, q) => q < width - 400,
                  bottom: (p, q) => q > 400 - width,
                  right: (p, q) => p > 300 - width}[side];
    const {quad, picture} = framed(desk, (p, q) =>
      Math.abs(p) <= 300 && Math.abs(q) <= 400 && band(p, q) && colour);
    const result = await T.detect(picture);
    assert.ok(result.found, 'found');
    const depth = cutDepth(result.corners, quad);
    assert.ok(depth <= 1, `cover cut by ${depth.toFixed(1)} px`);
    const error = cornerError(result.corners, quad);
    assert.ok(error <= 2, `corners ${error.toFixed(1)} px off`);
  });
}

/**
 * Whether (p, q) of framed lies on a page block wide px (30) beside the
 * cover's right side, its top or bottom edge, as end says, turning in by
 * slope px (1) for each px away from the cover.
 */
function pageBlock(p, q, end, wide = 30, slope = 1) {
  const turn = (p - 300) * slope;
  const [top, low] = end === 'top' ? [turn - 400, 400] : [-400, 400 - turn];
  return p > 300 && p <= 300 + wide && q >= top && q <= low;
}

// Proves a page block is left out whichever of its ends shows the turn:
// the top edge or the bottom one.
for (const end of ['top', 'bottom']) {
  test(`detect: a page block whose ${end} edge turns is left out`,
       async () => {
    const {quad, picture} = framed([200, 198, 190], (p, q) =>
      pageBlock(p, q, end) && [246, 245, 240]);
    const result = await T.detect(picture);
    assert.ok(result.found, 'found');
    const depth = cutDepth(result.corners, quad);
    assert.ok(depth <= 1, `cover cut by ${depth.toFixed(1)} px`);
    const error = cornerError(result.corners, quad);
    assert.ok(error <= 3, `corners ${error.toFixed(1)} px off`);
  });
}

/**
 * Whether (p, q) of framed lies on a page block wide px (30) beside the
 * cover's side ('top', 'right', 'bottom' or 'left'), turning in by one px
 * for each px away from the cover at the end where the side starts,
 * clockwise.
 */
function blockBeside(side, p, q, wide = 30) {
  const [out, along, half] = {top: [-400 - q, p, 300],
                              right: [p - 300, q, 400],
                              bottom: [q - 400, -p, 300],
                              left: [-300 - p, -q, 400]}[side];
  return out > 0 && out <= wide && along >= out - half && along <= half;
}

// Proves a page block is left out beside whichever side of the cover it
// lies: the outline is looked at the same way on all four.
for (const side of ['top', 'right', 'bottom', 'left']) {
  test(`detect: a page block beside the ${side} side is left out`,
       async () => {
    const {quad, picture} = framed([200, 198, 190], (p, q) =>
      blockBeside(side, p, q) && [246, 245, 240]);
    const result = await T.detect(picture);
    assert.ok(result.found, 'found');
    const depth = cutDepth(result.corners, quad);
    assert.ok(depth <= 1, `cover cut by ${depth.toFixed(1)} px`);
    const error = cornerError(result.corners, quad);
    assert.ok(error <= 3, `corners ${error.toFixed(1)} px off`);
  });
}

// Proves a page block with a hand over a quarter of it is still left out:
// most of the block's length shows paper.
test('detect: a page block partly under a hand is left out', async () => {
  const {quad, picture} = framed([200, 198, 190], (p, q) =>
    pageBlock(p, q, 'top') &&
      (Math.abs(q) <= 100 ? [205, 150, 120] : [246, 245, 240]));
  const result = await T.detect(picture);
  assert.ok(result.found, 'found');
  const depth = cutDepth(result.corners, quad);
  assert.ok(depth <= 1, `cover cut by ${depth.toFixed(1)} px`);
  const error = cornerError(result.corners, quad);
  assert.ok(error <= 3, `corners ${error.toFixed(1)} px off`);
});

// Proves a dark grey edge of the cover's art beside a page block is the
// cover's: the block alone is left out, the grey stays.
test('detect: a page block beside a dark grey edge of the cover is left ' +
     'out, the grey stays', async () => {
  const {quad, picture} = framed([200, 198, 190], (p, q) =>
    pageBlock(p, q, 'top') ? [246, 245, 240] :
      p > 200 && p <= 300 && Math.abs(q) <= 400 && [70, 70, 72]);
  const result = await T.detect(picture);
  assert.ok(result.found, 'found');
  const depth = cutDepth(result.corners, quad);
  assert.ok(depth <= 1, `cover cut by ${depth.toFixed(1)} px`);
  const error = cornerError(result.corners, quad);
  assert.ok(error <= 3, `corners ${error.toFixed(1)} px off`);
});

// Proves a white area of the cover beside a page block is not cut off with
// it: block and white run on deeper than a page block would, so the block
// is kept, at most its width, and the cover is whole.
test('detect: a page block beside a white area of the cover does not cut ' +
     'it', async () => {
  const {quad, picture} = framed([200, 198, 190], (p, q) =>
    (pageBlock(p, q, 'top') || p > 150 && p <= 300 && Math.abs(q) <= 400) &&
      [246, 245, 240]);
  const result = await T.detect(picture);
  assert.ok(result.found, 'found');
  const depth = cutDepth(result.corners, quad);
  assert.ok(depth <= 1, `cover cut by ${depth.toFixed(1)} px`);
  const error = cornerError(result.corners, quad);
  assert.ok(error <= 30 + 1, `corners ${error.toFixed(1)} px off`);
});

// Proves a pale box printed in the cover's top right corner, 50 px deep
// along 40 % of the top side, is the cover's and stays, while the page
// block beside the right side, whose top edge turns past the box, is left
// out: a page block runs along its whole side, a box in a corner does not.
test('detect: a pale box printed in a corner beside a page block stays',
     async () => {
  const {quad, picture} = framed([200, 198, 190], (p, q) =>
    pageBlock(p, q, 'top') ? [246, 245, 240] :
      p >= 60 && p <= 300 && q >= -400 && q < -350 && [240, 235, 215]);
  const result = await T.detect(picture);
  assert.ok(result.found, 'found');
  const depth = cutDepth(result.corners, quad);
  assert.ok(depth <= 1, `cover cut by ${depth.toFixed(1)} px`);
  const error = cornerError(result.corners, quad);
  assert.ok(error <= 3, `corners ${error.toFixed(1)} px off`);
});


// Proves turns() looks from the desk side on every side of the cover: with
// a printed band along the top on a dark desk and a dark logo in its upper
// part near the left corner, the left side's outline runs straight past
// the band and the band stays. Looked at from inside the cover, the logo
// would be taken for the outline turning, and the band cut as a page block.
test('detect: a title band with a logo near its corner on a dark desk stays',
     async () => {
  const {quad, picture} = framed([40, 40, 45], (p, q) =>
    Math.abs(p) <= 300 && q >= -400 && q < -350 &&
      (p >= -270 && p <= -230 && q >= -392 && q <= -374 ? [180, 30, 40] :
        [240, 235, 215]));
  const result = await T.detect(picture);
  assert.ok(result.found, 'found');
  const depth = cutDepth(result.corners, quad);
  assert.ok(depth <= 1, `cover cut by ${depth.toFixed(1)} px`);
  const error = cornerError(result.corners, quad);
  assert.ok(error <= 2, `corners ${error.toFixed(1)} px off`);
});

// Proves the same title band with a logo near a corner stays on whichever
// side of the cover it is printed: turns() reads each side's outline from
// the desk, whatever way the side runs in the picture.
for (const side of ['top', 'right', 'bottom', 'left']) {
  test(`detect: a title band with a logo near a corner along the ${side} ` +
       'side stays', async () => {
    const {quad, picture} = framed([40, 40, 45], (p, q) => {
      const [inner, along, half] = {top: [q + 400, p, 300],
                                    right: [300 - p, q, 400],
                                    bottom: [400 - q, -p, 300],
                                    left: [p + 300, -q, 400]}[side];
      if (inner < 0 || inner >= 50 || Math.abs(along) > half) return false;
      const logo = along >= 30 - half && along <= 70 - half &&
        inner >= 8 && inner <= 26;
      return logo ? [180, 30, 40] : [240, 235, 215];
    });
    const result = await T.detect(picture);
    assert.ok(result.found, 'found');
    const depth = cutDepth(result.corners, quad);
    assert.ok(depth <= 1, `cover cut by ${depth.toFixed(1)} px`);
    const error = cornerError(result.corners, quad);
    assert.ok(error <= 2, `corners ${error.toFixed(1)} px off`);
  });
}

// Proves a page block seen at a slight angle is left out: its top edge
// turns in by a quarter px for each px away from the cover.
test('detect: a page block turning gently is left out', async () => {
  const {quad, picture} = framed([200, 198, 190], (p, q) =>
    pageBlock(p, q, 'top', 60, 0.25) && [246, 245, 240]);
  const result = await T.detect(picture);
  assert.ok(result.found, 'found');
  const depth = cutDepth(result.corners, quad);
  assert.ok(depth <= 1, `cover cut by ${depth.toFixed(1)} px`);
  const error = cornerError(result.corners, quad);
  assert.ok(error <= 3, `corners ${error.toFixed(1)} px off`);
});

// Proves a white margin printed along the cover beside a page block is not
// cut off with it: block and margin together run deeper than a page block
// does, 100 px, a sixth of the cover's short side, so both are kept.
test('detect: a white margin beside a page block is not cut', async () => {
  const {quad, picture} = framed([200, 198, 190], (p, q) =>
    (pageBlock(p, q, 'top', 40) || p > 240 && p <= 300 &&
      Math.abs(q) <= 400) && [246, 245, 240]);
  const result = await T.detect(picture);
  assert.ok(result.found, 'found');
  const depth = cutDepth(result.corners, quad);
  assert.ok(depth <= 1, `cover cut by ${depth.toFixed(1)} px`);
  const error = cornerError(result.corners, quad);
  assert.ok(error <= 40 + 1, `corners ${error.toFixed(1)} px off`);
});

// Proves a page block on a wooden desk, its colour far from grey, is left
// out: the band starts inside the found outline, past the desk.
test('detect: a page block on a wooden desk is left out', async () => {
  const {quad, picture} = framed([150, 100, 60], (p, q) =>
    pageBlock(p, q, 'top') && [246, 245, 240]);
  const result = await T.detect(picture);
  assert.ok(result.found, 'found');
  const depth = cutDepth(result.corners, quad);
  assert.ok(depth <= 1, `cover cut by ${depth.toFixed(1)} px`);
  const error = cornerError(result.corners, quad);
  assert.ok(error <= 3, `corners ${error.toFixed(1)} px off`);
});

// Proves a band printed along a cover that bows stays, wide or narrow: the
// cover's top side sags 20 px at its middle, as a cover lying curled, and
// its outline bends where it runs past the band, far less than a page
// block's turns.
for (const width of [80, 20]) {
  test(`detect: a band of ${width} px printed along a curled cover stays`,
       async () => {
    /** The curled cover, with the band when band is true. */
    const curled = (band) => framed([200, 198, 190], (p, q) =>
      Math.abs(p) <= 300 && Math.abs(q) <= 400 &&
        (q < 20 * (1 - (p / 300) ** 2) - 400 ? [200, 198, 190] :
          band && p > 300 - width && [246, 245, 240])).picture;
    const [bare, result] = await Promise.all(
      [false, true].map((band) => T.detect(curled(band))));
    assert.ok(bare.found && result.found, 'found');
    const error = cornerError(result.corners, bare.corners);
    assert.ok(error <= 1,
              `corners ${error.toFixed(1)} px off the bare cover's`);
  });
}

// Proves a page block whose edge is soft over 4 or 8 px, as in a photo, on
// a wooden desk is left out: the band is looked for past the outer part of
// the blur, which is too far from grey to be paper.
for (const blur of [4, 8]) {
  test(`detect: a page block with an edge soft over ${blur} px on a ` +
       'wooden desk is left out', async () => {
    const desk = [150, 100, 60], paper = [246, 245, 240];
    const {quad, picture} = framed(desk, (p, q) => {
      if (!pageBlock(p, q, 'top')) return false;
      const a = Math.min(1, (330 - p) / blur);
      return paper.map((n, c) => a * n + (1 - a) * desk[c]);
    });
    const result = await T.detect(picture);
    assert.ok(result.found, 'found');
    const depth = cutDepth(result.corners, quad);
    assert.ok(depth <= 1, `cover cut by ${depth.toFixed(1)} px`);
    const error = cornerError(result.corners, quad);
    assert.ok(error <= 3, `corners ${error.toFixed(1)} px off`);
  });
}

// Proves a page block seen from low, its top edge turning in steeply, by
// 1.5 px for each px away from the cover, is left out.
test('detect: a page block turning steeply is left out', async () => {
  const {quad, picture} = framed([200, 198, 190], (p, q) =>
    pageBlock(p, q, 'top', 30, 1.5) && [246, 245, 240]);
  const result = await T.detect(picture);
  assert.ok(result.found, 'found');
  const depth = cutDepth(result.corners, quad);
  assert.ok(depth <= 1, `cover cut by ${depth.toFixed(1)} px`);
  const error = cornerError(result.corners, quad);
  assert.ok(error <= 3, `corners ${error.toFixed(1)} px off`);
});

// Proves a pen lying on the desk along the cover's top, 40 px away, does
// not keep a page block beside the cover: the turn is looked for near the
// cover, not out on the desk.
test('detect: a page block with a pen lying near the cover is left out',
     async () => {
  const {quad, picture} = framed([200, 198, 190], (p, q) =>
    pageBlock(p, q, 'top') ? [246, 245, 240] :
      p > 150 && p < 400 && q > -446 && q < -440 && [30, 30, 90]);
  const result = await T.detect(picture);
  assert.ok(result.found, 'found');
  const depth = cutDepth(result.corners, quad);
  assert.ok(depth <= 1, `cover cut by ${depth.toFixed(1)} px`);
  const error = cornerError(result.corners, quad);
  assert.ok(error <= 3, `corners ${error.toFixed(1)} px off`);
});

// Proves a coin lying on the desk beside a band printed along the cover's
// right side does not make the band look like a page block: the outline is
// read on many points, and a few of them on the coin do not count.
test('detect: a printed band with a coin on the desk beside it stays',
     async () => {
  const {quad, picture} = framed([200, 198, 190], (p, q) =>
    Math.abs(p) <= 300 && Math.abs(q) <= 400 ? p > 240 && [246, 245, 240] :
      p > 280 && p < 288 && q > -430 && q < -422 && [40, 40, 40]);
  const result = await T.detect(picture);
  assert.ok(result.found, 'found');
  const depth = cutDepth(result.corners, quad);
  assert.ok(depth <= 1, `cover cut by ${depth.toFixed(1)} px`);
  const error = cornerError(result.corners, quad);
  assert.ok(error <= 2, `corners ${error.toFixed(1)} px off`);
});

// Proves a small nick in the cover's top edge, 4 px wide and 6 px deep,
// beside a band printed along its right side does not make the band look
// like a page block: the few points on the nick lie inside the outline and
// do not count.
test('detect: a printed band with a nick in the edge beside it stays',
     async () => {
  const desk = [200, 198, 190];
  const {quad, picture} = framed(desk, (p, q) =>
    Math.abs(p) <= 300 && Math.abs(q) <= 400 &&
      (p > 282 && p < 286 && q < -394 ? desk : p > 240 && [246, 245, 240]));
  const result = await T.detect(picture);
  assert.ok(result.found, 'found');
  const depth = cutDepth(result.corners, quad);
  assert.ok(depth <= 1, `cover cut by ${depth.toFixed(1)} px`);
  const error = cornerError(result.corners, quad);
  assert.ok(error <= 2, `corners ${error.toFixed(1)} px off`);
});

// Proves a side with no normal reaching the desk still gets its edge: a
// dark object lying close beside it keeps the gap, the cover is not cut.
test('detect: a dark object close beside a side keeps the gap, not the ' +
     'cover cut', async () => {
  const t = -20 * Math.PI / 180, [c, s] = [Math.cos(t), Math.sin(t)];
  const turn = ([x, y]) => [650 + x * c - y * s, 700 + x * s + y * c];
  const quad = [[-300, -400], [300, -400], [300, 400], [-300, 400]]
    .map(turn);
  const object = [[308, -440], [368, -440], [368, 440], [308, 440]]
    .map(turn);
  const picture = scene(1300, 1400, quad, () => [200, 198, 190],
                        (x, y) => inside(object, x, y) && [40, 35, 30]);
  const result = await T.detect(picture);
  assert.ok(result.found, 'found');
  assert.ok(cutDepth(result.corners, quad) <= 1);
  assert.ok(cornerError(result.corners, quad) <= 8 + 1);
});

// Proves the upright rule leaves a portrait cover alone and turns one
// lying past 15 degrees sideways: at 30 degrees it already starts at its
// top left; at 70 degrees its first side tilts 20 degrees.
test('detect: a portrait cover turned 30 or 70 degrees starts at its top ' +
     'left', async () => {
  for (const degrees of [-30, -70]) {
    const {quad, picture} = lying([1400, 1400], 600, 800, degrees, 0);
    const result = await T.detect(picture);
    assert.ok(result.found, 'found');
    const away = quad.map((p) => Math.hypot(p[0] - result.corners[0][0],
                                            p[1] - result.corners[0][1]));
    assert.strictEqual(away.indexOf(Math.min(...away)), 0, `${degrees}`);
    const {size} = T.plan(result.corners, 0, 1400, 1400);
    assert.ok(size.height > size.width,
              `${degrees}: ${size.width} x ${size.height}`);
  }
});

// Proves the working copy is read in bands <= 4 MP, each row once, and is
// the mean of every factor x factor block, odd sizes included.
test('shrink reads row bands <= 4 MP and averages blocks', async () => {
  const [width, height, factor] = [8161, 6121, 3], boxes = [];
  const colour = (x, y) => [(x + 3 * y) % 256, (7 * x + y) % 253,
                            (x ^ y) & 255, 255];
  /** The rows of box, from the gradients of colour. */
  const read = function (box) {
    boxes.push(box);
    const data = new Uint8ClampedArray(box[2] * box[3] * 4);
    for (let y = 0, o = 0; y < box[3]; y++) {
      for (let x = 0; x < box[2]; x++, o += 4) {
        data.set(colour(x, box[1] + y), o);
      }
    }
    return {data};
  };
  const work = await T.shrink(read, width, height, factor);
  assert.deepStrictEqual([work.width, work.height], [2720, 2040]);
  assert.ok(boxes.every((box) => box[2] * box[3] <= 4 * 1024 * 1024));
  assert.strictEqual(boxes.reduce((rows, box) =>
    rows === box[1] ? rows + box[3] : NaN, 0), 2040 * factor);
  let wrong = 0;
  for (let y = 0, o = 0; y < 2040; y++) {
    for (let x = 0; x < 2720; x++, o += 4) {
      const sum = [0, 0, 0, 0];
      for (let n = 0; n < factor * factor; n++) {
        colour(x * factor + n % 3, y * factor + Math.floor(n / 3))
          .forEach((v, c) => sum[c] += v);
      }
      wrong += sum.some((v, c) => work.data[o + c] !== Math.round(v / 9));
    }
  }
  assert.strictEqual(wrong, 0);
});

// Proves load gives the whole image, not the working copy's frame, when
// nothing is found, on a size the factor does not divide; one canvas.
test('load: nothing found gives the whole odd-sized image', async () => {
  const canvases = [], saved = [global.document, global.createImageBitmap];
  global.document = {createElement: function () {
    const canvas = {getContext: () => ({
      fillRect() {}, drawImage() {},
      getImageData: (x, y, w, h) =>
        ({data: new Uint8ClampedArray(w * h * 4).fill(128)})})};
    canvases.push(canvas);
    return canvas;
  }};
  global.createImageBitmap = async () => ({width: 6145, height: 7001});
  try {
    const loaded = await T.load(new Blob([]));
    assert.strictEqual(loaded.found, false);
    assert.deepStrictEqual(loaded.corners,
                           [[0, 0], [6145, 0], [6145, 7001], [0, 7001]]);
    assert.deepStrictEqual(canvases.map((c) => [c.width, c.height]),
                           [[0, 0]]);
    const {width, height, scale} = loaded.copy; // work 2048 x 2333, then / 2
    assert.deepStrictEqual([width, height, scale], [1024, 1166, 6]);
    const {work} = loaded;
    assert.deepStrictEqual([work.width, work.height, work.scale],
                           [2048, 2333, 3]);
    T.release(loaded);
  } finally {
    [global.document, global.createImageBitmap] = saved;
  }
});

// Proves load decodes the scan with an <img> in a browser that has no
// createImageBitmap, as when that call rejects, so Trim stays usable.
test('load: no createImageBitmap falls back to the <img>', async () => {
  const saved = [global.document, global.createImageBitmap, global.Image];
  global.document = {createElement: () => ({getContext: () => ({
    fillRect() {}, drawImage() {},
    getImageData: (x, y, w, h) =>
      ({data: new Uint8ClampedArray(w * h * 4).fill(128)})})})};
  delete global.createImageBitmap;
  global.Image = function () {
    Object.assign(this, {width: 300, height: 400});
    this.decode = () => Promise.resolve();
  };
  try {
    const loaded = await T.load(new Blob([]));
    assert.ok(loaded.source instanceof global.Image);
    assert.deepStrictEqual([loaded.width, loaded.height], [300, 400]);
    T.release(loaded);
  } finally {
    [global.document, global.createImageBitmap, global.Image] = saved;
  }
});

// Proves the preview is the output of plan, smaller: same proportion,
// inside the box, never above the copy it reads; the small copy when it
// fills 2/3 of the box, else the working copy; turns 1 and 3 swap sides.
test('preview: proportion of plan, fits the box, never enlarged', () => {
  const saved = global.ImageData;
  global.ImageData = function (width, height) {
    Object.assign(this, {width, height,
                         data: new Uint8ClampedArray(width * height * 4)});
  };
  try {
    const copy = Object.assign(image(300, 400, art(2)), {scale: 4});
    const work = Object.assign(image(600, 800, art(2)), {scale: 2});
    const loaded = {width: 1200, height: 1600, copy, work};
    const corners = [[80, 120], [1100, 60], [1150, 1500], [40, 1560]];
    const sizes = [], tight = {width: 120, height: 90};
    const loose = {width: 5000, height: 5000};
    for (let turns = 0; turns < 4; turns++) {
      for (const box of [tight, loose]) {
        const from = box === tight ? copy : work;
        const {size} = T.plan(corners.map((p) => p.map((n) =>
          n / from.scale)), turns, from.width, from.height);
        const out = T.preview(loaded, corners, turns, box);
        assert.ok(out instanceof global.ImageData);
        assert.ok(out.width <= box.width && out.height <= box.height);
        assert.ok(out.width <= size.width && out.height <= size.height);
        const ratio = (out.width / out.height) / (size.width / size.height);
        assert.ok(Math.abs(ratio - 1) < 2 / Math.min(out.width, out.height),
                  `${turns} ${out.width} ${out.height}`);
        if (box === loose) {
          assert.deepStrictEqual([out.width, out.height],
                                 [size.width, size.height]);
          sizes.push([out.width, out.height]);
        }
      }
    }
    assert.deepStrictEqual(sizes[1], [sizes[0][1], sizes[0][0]]);
    assert.deepStrictEqual(sizes[2], sizes[0]);
    assert.deepStrictEqual(sizes[3], sizes[1]);
    // Around 2/3: the small copy stays at 1.4 x its size, not at 1.6 x.
    const {size} = T.plan(corners.map((p) => p.map((n) => n / 4)), 0,
                          300, 400);
    const near = (f) => ({width: Math.ceil(size.width * f),
                          height: Math.ceil(size.height * f)});
    const small = T.preview(loaded, corners, 0, near(1.4));
    assert.deepStrictEqual([small.width, small.height],
                           [size.width, size.height]);
    const large = T.preview(loaded, corners, 0, near(1.6));
    assert.ok(large.width > size.width && large.height > size.height);
  } finally {
    global.ImageData = saved;
  }
});

// Proves the preview has the proportion of the output that render makes
// from the original, also when the copy's rounded size puts the focal of
// a photo on the other side of the 0.3 x long side limit of aspect.
test('preview: proportion of the original plan near the focal limit', () => {
  const saved = global.ImageData;
  global.ImageData = function (width, height) {
    Object.assign(this, {width, height,
                         data: new Uint8ClampedArray(width * height * 4)});
  };
  try {
    // load of a 5002 x 4002 photo: a 2501 x 2001 working copy and a
    // 1250 x 1000 small copy, which a box of 120 x 160 reads
    const blank = (width, height, scale) => ({width, height, scale,
      data: new Uint8ClampedArray(width * height * 4)});
    const loaded = {width: 5002, height: 4002,
                    copy: blank(1250, 1000, 4), work: blank(2501, 2001, 2)};
    const corners = [[2039, 1539], [2835, 1420], [2919, 2419], [2303, 2358]];
    const {size} = T.plan(corners, 0, 5002, 4002);
    const out = T.preview(loaded, corners, 0, {width: 120, height: 160});
    const ratio = (out.width / out.height) / (size.width / size.height);
    assert.ok(Math.abs(ratio - 1) < 2 / Math.min(out.width, out.height),
              `${out.width} ${out.height} ${size.width} ${size.height}`);
  } finally {
    global.ImageData = saved;
  }
});

// Proves nothing is proposed for a cropped cover (a blank image: above).
test('detect: an image that is all cover art is not found', async () => {
  const result = await T.detect(image(800, 1000, art(5)));
  assert.strictEqual(result.found, false);
  assert.deepStrictEqual(result.corners,
                         [[0, 0], [800, 0], [800, 1000], [0, 1000]]);
});

// The output settings the user chooses: Quality, default Lossless (PNG),
// so that Trim loses no detail unless asked, and Trim Edges, default 0 px,
// so that nothing of the cover is cut unless asked.

/** The pixels of image less t on every side. */
function crop(picture, t) {
  const {width, height, data} = picture;
  return image(width - 2 * t, height - 2 * t, (x, y) => {
    const i = ((Math.floor(y) + t) * width + Math.floor(x) + t) * 4;
    return [data[i], data[i + 1], data[i + 2]];
  });
}

/**
 * A document whose canvases draw from picture as the browser would:
 * drawImage then getImageData give the pixels of the box; toBlob records
 * its type and quality and the output canvas's pixels. The browser, not
 * the function under test.
 */
function browser(picture) {
  const encoded = [];
  const document = {createElement: function () {
    const canvas = {width: 0, height: 0, pixels: null};
    let box = null;
    const context = {
      fillRect() {},
      drawImage(source, ...args) {
        box = args.slice(0, 4);
      },
      getImageData(x, y, w, h) {
        const data = new Uint8ClampedArray(w * h * 4);
        for (let v = 0; v < h; v++) {
          const from = ((box[1] + v) * picture.width + box[0]) * 4;
          data.set(picture.data.subarray(from, from + w * 4), v * w * 4);
        }
        return {width: w, height: h, data};
      },
      createImageData: (w, h) =>
        ({width: w, height: h, data: new Uint8ClampedArray(w * h * 4)}),
      putImageData(part, x, y) {
        if (!canvas.pixels) {
          canvas.pixels = image(canvas.width, canvas.height, () => [0, 0, 0]);
        }
        for (let v = 0; v < part.height; v++) {
          const to = ((y + v) * canvas.width + x) * 4;
          canvas.pixels.data.set(
            part.data.subarray(v * part.width * 4, (v + 1) * part.width * 4),
            to);
        }
      },
    };
    canvas.getContext = () => context;
    canvas.toBlob = function (done, type, quality) {
      encoded.push({type, quality, pixels: canvas.pixels});
      done(new Blob(['encoded'], {type}));
    };
    return canvas;
  }};
  return {document, encoded};
}

/** Runs render on picture with the browser of browser(picture). */
async function rendered(picture, corners, turns, options) {
  const saved = global.document, fake = browser(picture);
  global.document = fake.document;
  try {
    const loaded = {width: picture.width, height: picture.height,
                    source: picture};
    await T.render(loaded, corners, turns, options);
  } finally {
    global.document = saved;
  }
  return fake.encoded;
}

// Proves the encoder gets what Quality says: PNG with no quality when
// nothing is chosen (Lossless), JPEG at 80% when that is chosen.
test('render: PNG by default, the quality chosen otherwise', async () => {
  const plain = await rendered(noisy, whole, 0);
  assert.deepStrictEqual(plain.map((e) => [e.type, e.quality]),
                         [['image/png', undefined]]);
  const jpeg = await rendered(noisy, whole, 0,
                              {type: 'image/jpeg', quality: 0.8});
  assert.deepStrictEqual(jpeg.map((e) => [e.type, e.quality]),
                         [['image/jpeg', 0.8]]);
});

// Proves Trim Edges takes t output pixels off each side, pixel for
// pixel the output of trim 0 cropped, quarter turns included.
test('plan: trim t is the output of trim 0 less t on each side', () => {
  for (const turns of [0, 1]) {
    const full = T.plan(whole, turns, 37, 23, 1, 0);
    const untrimmed = warpAll(noisy, whole, turns);
    for (const t of [0, 1, 3]) {
      const job = T.plan(whole, turns, 37, 23, 1, t);
      assert.deepStrictEqual(job.size,
                             {width: full.size.width - 2 * t,
                              height: full.size.height - 2 * t},
                             `turns ${turns} trim ${t}`);
      const {width, height} = job.size;
      const out = {width, height,
                   data: new Uint8ClampedArray(width * height * 4)};
      T.warp(noisy, job, [0, 0, width, height], out);
      assert.deepStrictEqual(out.data, crop(untrimmed, t).data,
                             `turns ${turns} trim ${t}`);
    }
  }
});

// Proves the trimmed map keeps the perspective: on a tilted cover (a
// quad no parallelogram) the output of trim t is, pixel for pixel, the
// output of trim 0 less t on each side, quarter turns included.
test('plan: trim t of a tilted cover is the untrimmed output cut', () => {
  const r = random(11);
  const photo = image(120, 160, () => [r() * 255, r() * 255, r() * 255]);
  const tilted = [[12, 8], [108, 20], [100, 152], [4, 136]];
  for (const turns of [0, 1, 2]) {
    const untrimmed = warpAll(photo, tilted, turns);
    for (const t of [1, 5, 20]) {
      const job = T.plan(tilted, turns, 120, 160, 1, t);
      const {width, height} = job.size;
      const out = {width, height,
                   data: new Uint8ClampedArray(width * height * 4)};
      T.warp(photo, job, [0, 0, width, height], out);
      assert.deepStrictEqual(out.data, crop(untrimmed, t).data,
                             `turns ${turns} trim ${t}`);
    }
  }
});

// Proves render keeps every pixel at trim 0 (no hidden edge lost), cuts
// the trim from the encoded image, and refuses a trim the cover cannot
// hold.
test('render: trim 0 keeps the original, trim t cuts it', async () => {
  const [kept] = await rendered(noisy, whole, 0);
  assert.deepStrictEqual([kept.pixels.width, kept.pixels.height], [37, 23]);
  assert.deepStrictEqual(kept.pixels.data, noisy.data);

  const [cut] = await rendered(noisy, whole, 0, {trim: 3});
  assert.deepStrictEqual([cut.pixels.width, cut.pixels.height], [31, 17]);
  assert.deepStrictEqual(cut.pixels.data, crop(noisy, 3).data);

  // 2 x 12 is not less than the 23 px height; 2 x 11 equals the 22 px
  // height of a picture one row shorter: no pixel would be left
  const refused = {message: /Trim Edges is larger than the cover/};
  await assert.rejects(rendered(noisy, whole, 0, {trim: 12}), refused);
  const short = image(37, 22, () => [128, 128, 128]);
  await assert.rejects(rendered(short, [[0, 0], [37, 0], [37, 22], [0, 22]],
                                0, {trim: 11}), refused);
});

// Proves the Result pane shows the cut: the preview has the proportion
// of the output less 2 x trim on each axis, quarter turns included.
test('preview: proportion of the trimmed output', () => {
  const saved = global.ImageData;
  global.ImageData = function (width, height) {
    Object.assign(this, {width, height,
                         data: new Uint8ClampedArray(width * height * 4)});
  };
  try {
    const copy = Object.assign(image(300, 400, art(2)), {scale: 4});
    const work = Object.assign(image(600, 800, art(2)), {scale: 2});
    const loaded = {width: 1200, height: 1600, copy, work};
    const corners = [[80, 120], [1100, 60], [1150, 1500], [40, 1560]];
    const trim = 150;
    for (const turns of [0, 1]) {
      const {size} = T.plan(corners, turns, 1200, 1600);
      const ratio = (size.width - 2 * trim) / (size.height - 2 * trim);
      const out = T.preview(loaded, corners, turns,
                            {width: 160, height: 160}, trim);
      const shown = out.width / out.height;
      assert.ok(Math.abs(shown / ratio - 1) <
                2 / Math.min(out.width, out.height),
                `${turns} ${out.width} x ${out.height}, ${ratio}`);
    }
  } finally {
    global.ImageData = saved;
  }
});
