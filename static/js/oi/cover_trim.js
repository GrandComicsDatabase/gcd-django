// Cover trim (templates/oi/edit/upload_cover.html): finds a cover's corners
// and renders it straight; pure functions on RGBA images, window.CoverTrim.
(function () {
  'use strict';

  const WORK = 2048; // the working copy's long side: WORK to 2 x WORK
  const SMALL = 512; // long side of the copy that is flooded
  const NOISE = 4; // a jump above NOISE x the frame noise stops the flood
  const FILL = 0.08; // the region may differ this much from its quad
  const NORMALS = 60; // normals per side in refineSide
  const REACH = [-6, 5]; // a normal's ends, x the flood factor: out, in
  const LEAVE = 24; // a sample this far from the desk colour leaves it
  const SHARE = 0.35; // ... or this share of the normal's largest departure
  const PAGE = [0.15, 0.6]; // a page band: within this share of the short
  // side, on this share of the normals
  const PALE = 40; // paper's channels lie at most this far apart
  const DIM = 0.6; // ... and paper is at least this share of desk's mean
  const WIDE = 1.1; // a quad this much wider than tall lies sideways ...
  const TILT = 15; // ... when its top side tilts more, in degrees
  const LONGEST = 3000; // long side of the output
  const STRIP = 128; // most output rows rendered at once
  const BOX = 4 * 1024 * 1024; // most source pixels read at once
  const CONTACT = 0.06; // a region touches a side along this share of it
  const PREVIEW = 1024; // the kept copy's long side: PREVIEW to 2 x PREVIEW

  /** Mean of factor x factor blocks; read(box) gives the rows of box. */
  async function shrink(read, width, height, factor) {
    const w = Math.floor(width / factor), h = Math.floor(height / factor);
    const step = Math.max(1, Math.floor(BOX / width / factor)); // rows out
    const data = new Uint8ClampedArray(w * h * 4), sum = new Float64Array(4);
    const block = factor * factor;
    for (let y = 0, o = 0, band = null; y < h; y++) {
      const top = y % step * factor, rows = Math.min(step, h - y) * factor;
      // top: this row's first source row in the band; at 0 read the next
      if (!top) band = await read([0, y * factor, width, rows]);
      for (let x = 0; x < w; x++, o += 4) {
        sum.fill(0);
        for (let r = top; r < top + factor; r++) {
          const i = (r * width + x * factor) * 4;
          for (let n = 0; n < factor * 4; n++) sum[n & 3] += band.data[i + n];
        }
        for (let c = 0; c < 4; c++) data[o + c] = sum[c] / block;
      }
    }
    return {width: w, height: h, data, factor};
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
    const {width, height, data} = image, ring = [];
    for (let x = 0; x < width - 1; x++) ring.push(x); // clockwise
    for (let y = 0; y < height - 1; y++) ring.push(y * width + width - 1);
    for (let x = width - 1; x > 0; x--) ring.push((height - 1) * width + x);
    for (let y = height - 1; y > 0; y--) ring.push(y * width);
    const n = ring.length, limit = NOISE * frameNoise(image);
    const at = (i) => ring[(i + n) % n];
    const apart = (i, j) => jump(data, at(i) * 4, at(j) * 4) > limit;
    const short = Math.ceil(CONTACT * Math.min(width, height));
    /** Whether the short frame stretch from i has no jump. */
    const long = function (i) {
      for (let j = i; j < i + short; j++) if (apart(j, j + 1)) return false;
      return true;
    };
    const mask = new Uint8Array(width * height); // 1 = background
    for (const p of ring) mask[p] = 1;
    // a short stretch between alike long runs is a corner of the cover
    for (let a = 0, b = 2; a < n; b = ++a + 2) {
      if (!apart(a, a + 1)) continue;
      while (b <= a + short && apart(a, b)) b++;
      if (b > a + short || !long(a - short) || !long(b)) continue;
      for (let i = a + 1; i < b; i++) mask[at(i)] = 0;
    }
    const seeds = ring.filter((p) => mask[p]);
    const queue = new Int32Array(width * height);
    queue.set(seeds);
    fill(queue, seeds.length, width, height, (p, q) =>
      !mask[q] && jump(data, p * 4, q * 4) <= limit && (mask[q] = 1));
    return mask;
  }

  /** Largest dry region on <= 1 side: {area, points} of its row ends. */
  function pickBlob(image, mask) {
    const {width, height} = image;
    const labels = new Int32Array(width * height), queue = labels.slice();
    let best = 0, area = 0, label = 0, runs = null;
    /** Labels q if it joins; counts q in runs if it is flooded frame. */
    const take = function (p, q) {
      const x = q % width, side = x === 0 ? 0 : x === width - 1 ? 1 :
        q < width ? 2 : q >= width * (height - 1) ? 3 : -1;
      if (mask[q] && side >= 0) runs[side]++; // left, right, top, bottom
      return !mask[q] && !labels[q] && (labels[q] = label) > 0;
    };
    for (let start = 0; start < labels.length; start++) {
      if (mask[start] || labels[start]) continue;
      labels[start] = ++label;
      queue[0] = start;
      runs = [0, 0, 0, 0];
      const size = fill(queue, 1, width, height, take);
      const touched = runs.filter((run, i) => // a corner's run is short
        run > CONTACT * (i < 2 ? height : width)).length;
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
    /**
     * Adds p to the half hull o, first dropping the points of o that
     * would not turn clockwise on screen before p; returns o.
     */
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
    // j, l: farthest from diagonal i-k on each side; both only advance
    const n = poly.length, area = (i, j, k) =>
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

  /**
   * Offset of the cover's edge on a normal, from reach[0] (outside) to [1],
   * for refineSide: the strongest slope near the outermost sample that
   * leaves the desk colour (the mean of the three outermost) and stays
   * away; the strongest slope of all if none does. The outermost, not the
   * strongest: a printed line inside the cover is not taken for its edge.
   */
  function edge(image, x, y, normal, reach) {
    const profile = [];
    for (let s = reach[0] - 1; s <= reach[1] + 1; s++) {
      profile.push(new Float64Array(3));
      sample(image, x + s * normal[0], y + s * normal[1], profile.at(-1));
    }
    const slopes = profile.map((p, i) => i < 1 || i >= profile.length - 1 ?
      0 : [0, 1, 2].reduce((sum, c) =>
        sum + Math.abs(profile[i + 1][c] - profile[i - 1][c]), 0));
    let top = Math.max(1, slopes.indexOf(Math.max(...slopes)));
    const desk = [0, 1, 2].map((c) =>
      (profile[0][c] + profile[1][c] + profile[2][c]) / 3);
    const away = profile.map((p) =>
      Math.max(...desk.map((v, c) => Math.abs(p[c] - v))));
    const limit = Math.max(LEAVE, SHARE * Math.max(...away));
    const out = away.findIndex((v, n) => n > 2 && v > limit &&
      !(away[n + 1] <= limit)); // and the next sample too, if any
    if (out > 0) {
      top = Math.max(1, out - 2);
      for (let n = top + 1; n <= Math.min(out + 1, slopes.length - 2); n++) {
        if (slopes[n] > slopes[top]) top = n;
      }
    }
    const a = slopes[top - 1], b = slopes[top], c = slopes[top + 1];
    const shift = a - 2 * b + c < 0 ? (a - c) / (2 * (a - 2 * b + c)) : 0;
    return top + reach[0] - 1 + Math.max(-0.5, Math.min(0.5, shift));
  }

  /**
   * Side near a-b for detect: edges on normals, trimmed least squares. Only
   * normals whose outer end lies on the desk, desk(x, y), vote while at
   * least NORMALS / 10 do; with fewer, as when no normal of a side reaches
   * the desk, all vote. Near a tilted end of a-b the others lie inside the
   * cover and would vote for a printed line. The line runs from a to b,
   * so that its normal [-dy, dx] points into the cover, as turns needs.
   */
  function refineSide(image, a, b, reach, desk) {
    const length = Math.hypot(b[0] - a[0], b[1] - a[1]);
    const normal = [(a[1] - b[1]) / length, (b[0] - a[0]) / length];
    const points = [], others = [];
    for (let i = 0; i < NORMALS; i++) {
      const t = 0.1 + 0.8 * (i + 0.5) / NORMALS;
      const x = a[0] + t * (b[0] - a[0]), y = a[1] + t * (b[1] - a[1]);
      const s = edge(image, x, y, normal, reach);
      const outer = desk(x + reach[0] * normal[0], y + reach[0] * normal[1]);
      (outer ? points : others).push([x + s * normal[0], y + s * normal[1]]);
    }
    if (points.length < NORMALS / 10) points.push(...others);
    const line = trimmedLine(points);
    const back = line.dx * (b[0] - a[0]) + line.dy * (b[1] - a[1]) < 0;
    return back ? {...line, dx: -line.dx, dy: -line.dy} : line;
  }

  /**
   * Line {x, y, dx, dy} through the edge points of a side, for refineSide
   * and leavePage: total least squares, twice refitted on the 3 / 5 of the
   * points nearest the line, so stray points do not tilt it.
   */
  function trimmedLine(points) {
    /** Total least squares line through points. */
    const fitLine = function (points) {
      const x = points.reduce((s, p) => s + p[0], 0) / points.length;
      const y = points.reduce((s, p) => s + p[1], 0) / points.length;
      const sum = (f) => points.reduce((s, p) => s + f(p[0] - x, p[1] - y), 0);
      const angle = Math.atan2(2 * sum((u, v) => u * v),
                               sum((u, v) => u * u - v * v)) / 2;
      return {x, y, dx: Math.cos(angle), dy: Math.sin(angle)};
    };
    let line = fitLine(points);
    for (let round = 0; round < 2; round++) {
      const off = points.map((p) =>
        Math.abs((p[0] - line.x) * line.dy - (p[1] - line.y) * line.dx));
      const cut = off.slice().sort((p, q) => p - q)[
        Math.floor(points.length * 3 / 5)];
      line = fitLine(points.filter((p, i) => off[i] <= cut));
    }
    return line;
  }

  /**
   * Inner ends of a band of paper inward from side a-b of the found quad,
   * for leavePage; null when fewer than PAGE[1] of the side's normals find
   * one. A band is pale (channels at most PALE apart) and not darker than
   * DIM x the desk just outside the side, so the dark lines between an
   * album's pages pass while a cover's art stops it; it runs inward from
   * 2 px until two samples in a row are not paper and ends, at the edge as
   * edge() finds it, before most px.
   */
  function paperBand(image, a, b, most) {
    const length = Math.hypot(b[0] - a[0], b[1] - a[1]);
    const normal = [(a[1] - b[1]) / length, (b[0] - a[0]) / length];
    const points = [], rgb = new Float64Array(3);
    for (let i = 0; i < NORMALS; i++) {
      const t = 0.1 + 0.8 * (i + 0.5) / NORMALS;
      const x = a[0] + t * (b[0] - a[0]), y = a[1] + t * (b[1] - a[1]);
      /** Mean and spread of the channels at s px inward. */
      const at = function (s) {
        rgb.fill(0);
        sample(image, x + s * normal[0], y + s * normal[1], rgb);
        return [(rgb[0] + rgb[1] + rgb[2]) / 3,
                Math.max(...rgb) - Math.min(...rgb)];
      };
      const floor = DIM * at(-3)[0];
      /** Whether the sample s px inward is paper. */
      const paper = (s, [mean, spread] = at(s)) =>
        spread <= PALE && mean >= floor;
      let end = 2, here = paper(end);
      for (let next; end < most; end++, here = next) {
        next = paper(end + 1);
        if (!here && !next) break; // two samples in a row not paper
      }
      if (end < 5 || end >= most) continue; // no band, or no end to it
      const s = edge(image, x, y, normal, [end - 4, end + 2]);
      points.push([x + s * normal[0], y + s * normal[1]]);
    }
    return points.length < PAGE[1] * NORMALS ? null : points;
  }

  /**
   * Whether the outline turns where it runs past a band, for leavePage: on
   * the normals of line, a side next to the band, between c on the band's
   * inner line and d on its outer one, the median edge of 9 normals
   * 0.55-0.85 of the way to d lies more than one px of the flooded copy
   * and a twentieth of c-d off the median 0.15-0.45 of the way. A page
   * block stands out of the cover's plane, so the outline turns at the
   * cover's corner; a band printed on the cover runs straight on with the
   * side, or bows with it far less. Both spans stay short of d, so a steep
   * turn still lies within the reach of edge. The normal [-dy, dx] of a
   * line of refineSide points into the cover, so that edge takes its desk
   * samples outside it; looked at from inside, a logo in the band would be
   * taken for the outline turning.
   */
  function turns(image, line, c, d, factor) {
    const w = Math.hypot(d[0] - c[0], d[1] - c[1]), reach = Math.ceil(w) + 4;
    /** Median edge offset at 9 points from u to v of the way from c to d. */
    const offset = function (u, v) {
      const s = [0, 1, 2, 3, 4, 5, 6, 7, 8].map((k) => u + (v - u) * k / 8)
        .map((f) => edge(image, c[0] + f * (d[0] - c[0]),
                         c[1] + f * (d[1] - c[1]), [-line.dy, line.dx],
                         [-reach, reach])).sort((p, q) => p - q);
      return s[4];
    };
    return Math.abs(offset(0.55, 0.85) - offset(0.15, 0.45)) >
      Math.max(factor, w / 20);
  }

  /**
   * Lines of detect with a page block left out: a side with a band of
   * paper along it, as the page block of a thick album beside the cover,
   * moves onto the band's inner ends when the outline turns past the band
   * on a side next to it. A band printed on the cover, the same on one
   * side or all four, stays, unless print inside it near a corner makes
   * the outline seem to turn there. A page block the camera sees straight
   * on, with no turn, stays too.
   */
  function leavePage(image, lines, corners, factor) {
    const side = (i) => Math.hypot(corners[(i + 1) % 4][0] - corners[i][0],
                                   corners[(i + 1) % 4][1] - corners[i][1]);
    const most = PAGE[0] * Math.min(side(0) + side(2), side(1) + side(3)) / 2;
    return lines.map(function (line, i) {
      const band = paperBand(image, corners[i], corners[(i + 1) % 4], most);
      const inner = band && trimmedLine(band);
      /** Whether side j's outline turns past the band at corner d. */
      const turned = function (j, d) {
        const c = meet(lines[j], inner);
        return c !== null && turns(image, lines[j], c, d, factor);
      };
      return inner && (turned((i + 3) % 4, corners[i]) ||
        turned((i + 1) % 4, corners[(i + 1) % 4])) ? inner : line;
    });
  }

  /**
   * {found, corners} of the cover, clockwise from the cover's top left, on
   * its edge or outside it where the edge is unclear; the user's Trim
   * Edges cuts into it at render. A page block beside the cover is left
   * out by leavePage, so the corners may lie inside the outline found.
   */
  async function detect(image) {
    const {width, height} = image;
    const none = {found: false,
                  corners: [[0, 0], [width, 0], [width, height], [0, height]]};
    const factor = Math.max(1, Math.ceil(Math.max(width, height) / SMALL));
    const rows = (box) => ({data: image.data.subarray(box[1] * width * 4)});
    const small = await shrink(rows, width, height, factor);
    const mask = backgroundFlood(small);
    const blob = pickBlob(small, mask);
    const quad = blob && maxQuad(hull(blob.points));
    if (!quad) return none;
    // a cover's region fills its quad; a region of cover art does not
    const quadArea = (cross(quad[0], quad[1], quad[2]) +
                      cross(quad[0], quad[2], quad[3])) / 2;
    if (Math.abs(blob.area / quadArea - 1) > FILL) return none;
    /** Whether (x, y) of image is flooded desk; beyond the image it is. */
    const desk = function (x, y) {
      const i = Math.floor(x / factor), j = Math.floor(y / factor);
      return i < 0 || j < 0 || i >= small.width || j >= small.height ||
        mask[j * small.width + i] === 1;
    };
    const big = quad.map((p) => [p[0] * factor, p[1] * factor]);
    const lines = big.map((p, i) => refineSide(image, p, big[(i + 1) % 4],
      REACH.map((n) => n * factor), desk));
    /** Corners where the lines all, clockwise, meet; null where parallel. */
    const met = (all) => all.map((q, i) => meet(all[(i + 3) % 4], q));
    let corners = met(lines);
    if (corners.some((p) => !p)) return none;
    corners = met(leavePage(image, lines, corners, factor));
    if (corners.some((p) => !p)) return none;
    const sums = corners.map((p) => p[0] + p[1]);
    let first = sums.indexOf(Math.min(...sums)); // the photo's top left
    const side = (i) => Math.hypot(...[0, 1].map((n) =>
      corners[(i + 1) % 4][n] - corners[i % 4][n]));
    const [a, b] = [corners[first], corners[(first + 1) % 4]];
    const tilt = Math.abs(Math.atan2(b[1] - a[1], b[0] - a[0])); // radians
    const wide = side(first) + side(first + 2) >
      WIDE * (side(first + 1) + side(first + 3));
    if (wide && tilt > TILT * Math.PI / 180) { // a cover lying turned: upright
      const [next, last] = [(first + 1) % 4, (first + 3) % 4];
      first = sums[next] <= sums[last] ? next : last;
    }
    return {found: true,
            corners: corners.slice(first).concat(corners.slice(0, first))
              .map((p) => [Math.min(Math.max(p[0], 0), width),
                           Math.min(Math.max(p[1], 0), height)])};
  }

  /** Where line q, {x, y, dx, dy}, meets line p; null if parallel. */
  function meet(p, q) {
    const det = p.dx * q.dy - p.dy * q.dx;
    const s = ((q.x - p.x) * q.dy - (q.y - p.y) * q.dx) / det;
    return Math.abs(det) < 1e-9 ? null : [p.x + s * p.dx, p.y + s * p.dy];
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
    const side = (i, j) =>
      Math.hypot(...quad[j].map((v, n) => v - quad[i][n]));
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

  /**
   * {map, size, k}: the largest output with no direction magnified, less
   * trim of its pixels on each side (Trim Edges; it throws when the cover
   * cannot hold them). The proportion is that of the width x height
   * original; map and size are for a copy with factor original pixels per
   * pixel (preview), default 1.
   */
  function plan(corners, turns, width, height, factor = 1, trim = 0) {
    const job = untrimmed(corners, turns, width, height, factor);
    if (!trim) return job;
    const whole = factor === 1 ? job.size :
      untrimmed(corners, turns, width, height, 1).size;
    if (2 * trim >= Math.min(whole.width, whole.height)) {
      throw new Error('cover_trim: Trim Edges is larger than the cover');
    }
    // the kept share of each axis, from x0 and y0 of the unit square
    const x0 = trim / whole.width, y0 = trim / whole.height;
    const kx = 1 - 2 * x0, ky = 1 - 2 * y0;
    const [a, b, c, d, e, f, g, h] = job.map;
    const w = g * x0 + h * y0 + 1; // the map of the kept part, as squareToQuad
    job.map = [a * kx / w, b * ky / w, (a * x0 + b * y0 + c) / w,
               d * kx / w, e * ky / w, (d * x0 + e * y0 + f) / w,
               g * kx / w, h * ky / w];
    job.size = factor === 1 ?
      {width: whole.width - 2 * trim, height: whole.height - 2 * trim} :
      {width: Math.max(1, Math.round(job.size.width * kx)),
       height: Math.max(1, Math.round(job.size.height * ky))};
    return job;
  }

  /** The output of plan before Trim Edges; same arguments. */
  function untrimmed(corners, turns, width, height, factor) {
    const quad = corners.map((p, i) => corners[(i + 4 - turns % 4) % 4]);
    const ratio = aspect(quad, width, height);
    const map = squareToQuad(quad.map((p) => p.map((n) => n / factor)));
    const unit = spread(map, ratio, 1).low; // singular values of 1 x ratio
    const scale = Math.min(unit, LONGEST / Math.max(ratio, 1));
    const size = {width: Math.max(1, Math.floor(scale * ratio + 1e-9)),
                  height: Math.max(1, Math.floor(scale + 1e-9))};
    const high = spread(map, size.width, size.height).high;
    return {map, size, k: Math.min(4, Math.max(1, Math.ceil(high - 1e-6)))};
  }

  /** [left, top, width, height] of a width x height source read by rect. */
  function sourceBox(job, rect, width, height) {
    const [a, b, c, d, e, f, g, h] = job.map, xs = [], ys = [];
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
    /**
     * Halves rect, across its width or else its height, until each part
     * has at most STRIP rows and reads at most BOX pixels of the source.
     */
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
            sample(tile, (a * s + b * t + c) / w, (d * s + e * t + f) / w,
                   acc);
          }
        }
        for (let n = 0; n < 3; n++) out.data[o + n] = acc[n] / (k * k);
        out.data[o + 3] = 255;
      }
    }
  }

  /** Pixels of box [left, top, width, height] of source, after a yield. */
  async function pixels(source, box, canvas) {
    await new Promise((resolve) => setTimeout(resolve, 0)); // page stays live
    const [left, top, width, height] = box;
    Object.assign(canvas, {width, height}); // one canvas, resized: less memory
    const context = canvas.getContext('2d', {willReadFrequently: true});
    context.fillStyle = '#fff'; // transparent parts of a PNG become white
    context.fillRect(0, 0, width, height);
    context.drawImage(source, ...box, 0, 0, width, height);
    const data = context.getImageData(0, 0, width, height).data;
    return {width, height, data, left, top};
  }

  /** Decodes file with its EXIF orientation and finds the cover. */
  async function load(file) {
    const previewUrl = URL.createObjectURL(file);
    let source = null;
    try {
      source = await (typeof createImageBitmap === 'function' ?
        createImageBitmap(file, {imageOrientation: 'from-image'}) :
        Promise.reject(new Error('no createImageBitmap')))
        .catch(function () { // <img> applies EXIF too; decode() rejects junk
          const image = Object.assign(new Image(), {src: previewUrl});
          return image.decode().then(() => image);
        });
      const {width, height} = source; // an <img> outside the page: natural
      const factor = Math.max(1, Math.floor(Math.max(width, height) / WORK));
      const canvas = document.createElement('canvas');
      const read = (box) => pixels(source, box, canvas); // 1:1, scaling varies
      const work = await shrink(read, width, height, factor);
      canvas.width = canvas.height = 0; // frees its pixels at once
      const {found, corners} = await detect(work);
      const less = Math.max(1, Math.floor(
        Math.max(work.width, work.height) / PREVIEW));
      const rows = (box) =>
        ({data: work.data.subarray(box[1] * work.width * 4)});
      const copy = await shrink(rows, work.width, work.height, less);
      copy.scale = factor * less; // original pixels per copy pixel
      work.scale = factor; // kept too: a cover small in a photo needs it
      const whole = [[0, 0], [width, 0], [width, height], [0, height]];
      return {width, height, previewUrl, found, source, copy, work,
              corners: found ?
        corners.map((p) => p.map((n) => n * factor)) : whole};
    } catch (failure) {
      release({source, previewUrl});
      throw failure;
    }
  }

  /**
   * Renders part by part, yielding between them; no EXIF. options: type
   * and quality of canvas.toBlob, PNG by default; trim, the pixels Trim
   * Edges cuts from each side, 0 by default; onProgress(fraction).
   */
  async function render(loaded, corners, turns, options = {}) {
    const {type = 'image/png', quality, trim = 0} = options;
    const progress = options.onProgress || function () {};
    const job = plan(corners, turns, loaded.width, loaded.height, 1, trim);
    const canvas = Object.assign(document.createElement('canvas'), job.size);
    const context = canvas.getContext('2d');
    const reader = document.createElement('canvas');
    let done = 0;
    for (const {rect, box} of tiles(job, loaded.width, loaded.height)) {
      const out = context.createImageData(rect[2], rect[3]);
      warp(await pixels(loaded.source, box, reader), job, rect, out);
      context.putImageData(out, rect[0], rect[1]);
      progress((done += rect[2] * rect[3]) / job.size.width / job.size.height);
    }
    reader.width = reader.height = 0; // frees its pixels at once
    const blob = await new Promise((resolve) =>
      canvas.toBlob(resolve, type, quality));
    if (!blob) throw new Error('cover_trim: encoding as ' + type + ' failed');
    return blob;
  }

  /**
   * The output of render, small, from a copy load keeps: same plan,
   * fitted in box {width, height}, never enlarged; an ImageData. From
   * the small copy, or from the working copy (at most 3 x larger) when
   * the small one fills less than 2/3 of box: it then shrinks < 2 x.
   * trim: the pixels of the output that Trim Edges cuts, as in plan.
   */
  function preview(loaded, corners, turns, box, trim = 0) {
    const on = (from) =>
      plan(corners, turns, loaded.width, loaded.height, from.scale, trim);
    const fits = (size) => Math.min(box.width / size.width,
                                    box.height / size.height);
    let copy = loaded.copy, job = on(copy);
    if (fits(job.size) > 1.5) {
      copy = loaded.work;
      job = on(copy);
    }
    const fit = Math.min(1, fits(job.size));
    const width = Math.max(1, Math.floor(job.size.width * fit));
    const height = Math.max(1, Math.floor(job.size.height * fit));
    job.size = {width, height};
    job.k = 1; // one bilinear sample a pixel, as the docstring allows
    const out = new ImageData(width, height);
    warp(copy, job, [0, 0, width, height], out);
    return out;
  }

  /** Frees what load holds: the decoded image and the preview URL. */
  function release(loaded) {
    if (loaded.source && loaded.source.close) loaded.source.close();
    URL.revokeObjectURL(loaded.previewUrl);
  }

  const api = {shrink, backgroundFlood, pickBlob, hull, maxQuad, detect,
               squareToQuad, aspect, spread, plan, tiles, warp, load, render,
               preview, release};
  if (typeof module !== 'undefined') module.exports = api;
  if (typeof window !== 'undefined') window.CoverTrim = api;
})();
