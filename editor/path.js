// Camera path math, shared by the editor preview.  render.py contains an exact Python port
// (build / evaluate): keep the two in sync.
//
// A keyframe is {x, y, w, hold, dur}:
//   x, y  view centre in full-resolution image pixels
//   w     view width in image pixels (height = w * 9/16)
//   hold  seconds to pause on this view
//   dur   seconds to travel from this view to the next (the last keyframe's dur is the trip back to
//         the first one when looping, otherwise unused)
// Options: {timescale: multiplies every hold and travel time, loop: return smoothly to keyframe 1}
//
// Motion rules
//   * Every segment is a degree-7 polynomial in time, matched at the keyframes in position,
//     velocity, acceleration AND jerk, so the motion is smooth through the 3rd derivative
//     everywhere: starts, stops, and pass-through keyframes.
//   * The camera comes to a full stop (velocity = acceleration = jerk = 0) at keyframes with
//     hold > 0, and at the first and last keyframes unless looping. It glides through all others.
//   * Zoom is splined in log(width), so it feels constant-speed. Where the zoom reverses direction
//     at a keyframe (in, then out) it turns around smoothly instead of hesitating.
//   * While a segment zooms a lot, its centre path follows the zoom (the target stays put on
//     screen), then a smooth correction term blends the corners between segments.

(function (root) {
  "use strict";

  // Septic Hermite: value at u in [0,1] from (value, 1st, 2nd, 3rd derivative) at both ends,
  // derivatives taken with respect to u.
  function septic(p0, v0, a0, j0, p1, v1, a1, j1, u) {
    const c0 = p0, c1 = v0, c2 = a0 / 2, c3 = j0 / 6;
    const r0 = p1 - (c0 + c1 + c2 + c3), r1 = v1 - (c1 + 2 * c2 + 3 * c3), r2 = a1 - (2 * c2 + 6 * c3), r3 = j1 - 6 * c3;
    const c4 = 35 * r0 - 15 * r1 + 2.5 * r2 - r3 / 6;
    const c5 = -84 * r0 + 39 * r1 - 7 * r2 + r3 / 2;
    const c6 = 70 * r0 - 34 * r1 + 6.5 * r2 - r3 / 2;
    const c7 = -20 * r0 + 10 * r1 - 2 * r2 + r3 / 6;
    return c0 + u * (c1 + u * (c2 + u * (c3 + u * (c4 + u * (c5 + u * (c6 + u * c7))))));
  }
  const clamp = (v, a, b) => Math.min(b, Math.max(a, v));
  const SLOPE_LIMIT = 1.75;      // end-slope / mean-slope ratio that keeps a septic segment monotone
  const ACCEL_LIMIT = 6;         // the same for the end acceleration at a zoom reversal

  function build(keys, opts) {
    opts = opts || {};
    const ts = opts.timescale > 0 ? +opts.timescale : 1;
    const n = keys.length;
    const loop = !!opts.loop && n >= 2;
    const k = keys.map((q) => ({ x: +q.x, y: +q.y, w: +q.w, hold: Math.max(0, +q.hold || 0) * ts,
                                 dur: Math.max(0.01, (+q.dur || 0) * ts) }));
    const nseg = n < 2 ? 0 : loop ? n : n - 1;
    const nx = (i) => (i + 1) % n, pv = (i) => (i - 1 + n) % n;
    const stop = k.map((q, i) => q.hold > 0 || (!loop && (i === 0 || i === n - 1)));
    const s = k.map((q) => Math.log(q.w));

    // timeline
    const arrive = [], depart = [];
    let t = 0;
    for (let i = 0; i < n; i++) {
      arrive.push(t); t += k[i].hold; depart.push(t);
      if (i < nseg) t += k[i].dur;
    }
    const total = t;

    // zoom velocity at each keyframe (log-width per second), limited so segments never overshoot
    const ms = k.map((_, i) => {
      if (stop[i]) return 0;
      const d0 = (s[i] - s[pv(i)]) / k[pv(i)].dur, d1 = (s[nx(i)] - s[i]) / k[i].dur;
      if (d0 * d1 <= 0) return 0;
      const m = (s[nx(i)] - s[pv(i)]) / (k[pv(i)].dur + k[i].dur);
      return Math.sign(m) * Math.min(Math.abs(m), SLOPE_LIMIT * Math.min(Math.abs(d0), Math.abs(d1)));
    });
    // zoom acceleration: 0, except where the zoom reverses (zoom in, then out): there the velocity
    // is 0 and a parabola-like turn avoids a long hesitation
    const as = k.map((_, i) => {
      if (stop[i]) return 0;
      const D0 = k[pv(i)].dur, D1 = k[i].dur, e0 = s[i] - s[pv(i)], e1 = s[nx(i)] - s[i];
      if (e0 * e1 >= 0) return 0;
      const a = (2 * (e1 / D1 - e0 / D0)) / (D0 + D1);
      const lim = ACCEL_LIMIT * Math.min(Math.abs(e0) / (D0 * D0), Math.abs(e1) / (D1 * D1));
      return Math.sign(a) * Math.min(Math.abs(a), lim);
    });

    // base path of each segment: straight line A->B, progress phi(t) blended from a time-based
    // curve and a zoom-tied curve; record its derivatives at both ends
    const len = [], speed = [];
    for (let i = 0; i < nseg; i++) len.push(Math.hypot(k[nx(i)].x - k[i].x, k[nx(i)].y - k[i].y));
    for (let i = 0; i < n; i++)
      speed.push(stop[i] || !nseg ? 0 : 0.5 * (len[pv(i)] / k[pv(i)].dur + len[i] / k[i].dur));

    const seg = [];
    for (let i = 0; i < nseg; i++) {
      const j = nx(i), A = k[i], B = k[j], D = A.dur, L = len[i];
      const a0 = L > 1e-9 ? clamp((speed[i] * D) / L, 0, SLOPE_LIMIT) : 0;
      const a1 = L > 1e-9 ? clamp((speed[j] * D) / L, 0, SLOPE_LIMIT) : 0;
      const r = B.w / A.w, lr = Math.log(r);
      const lam = Math.abs(lr) > 1e-6 ? clamp(Math.abs(lr) / Math.log(4), 0, 1) : 0;
      // d^k phi / dt^k at an end, k = 1..3
      const phiDer = (aT, m, acc, w) => {
        // 1st-3rd derivatives of w = exp(s), where s' = m, s'' = acc, s''' = 0 at the keyframe
        const wd = [w * m, w * (acc + m * m), w * (3 * m * acc + m * m * m)];
        return [0, 1, 2].map((q) => {
          const pt = q === 0 ? aT / D : 0;
          const pz = lam ? -wd[q] / (A.w * (1 - r)) : 0;
          return lam * pz + (1 - lam) * pt;
        });
      };
      const p0 = phiDer(a0, ms[i], as[i], A.w), p1 = phiDer(a1, ms[j], as[j], B.w);
      const dx = B.x - A.x, dy = B.y - A.y;
      seg.push({ i, j, D, a0, a1, r, lam,
        start: p0.map((p) => [dx * p, dy * p]), end: p1.map((p) => [dx * p, dy * p]) });
    }

    // target centre derivatives at each keyframe: zero at stops, else the average of both sides
    const target = k.map((_, i) => {
      if (stop[i] || !nseg) return [[0, 0], [0, 0], [0, 0]];
      const L = seg[pv(i)].end, R = seg[i].start;
      return [0, 1, 2].map((q) => [(L[q][0] + R[q][0]) / 2, (L[q][1] + R[q][1]) / 2]);
    });
    // per-segment correction: what the base path is missing at each end
    for (const g of seg) {
      g.cs = [0, 1, 2].map((q) => [target[g.i][q][0] - g.start[q][0], target[g.i][q][1] - g.start[q][1]]);
      g.ce = [0, 1, 2].map((q) => [target[g.j][q][0] - g.end[q][0], target[g.j][q][1] - g.end[q][1]]);
    }

    return { keys: k, loop, stop, s, ms, as, arrive, depart, total, seg };
  }

  function evaluate(P, t) {
    const k = P.keys, n = k.length;
    if (n === 0) return null;
    if (!P.seg.length || t <= 0) return { x: k[0].x, y: k[0].y, w: k[0].w };
    if (t >= P.total) { const e = P.loop ? k[0] : k[n - 1]; return { x: e.x, y: e.y, w: e.w }; }

    let i = 0;
    while (i < n - 1 && t >= P.arrive[i + 1]) i++;
    if (t <= P.depart[i]) return { x: k[i].x, y: k[i].y, w: k[i].w };

    const g = P.seg[i], A = k[g.i], B = k[g.j], D = g.D;
    const u = clamp((t - P.depart[i]) / D, 0, 1);

    const w = Math.exp(septic(P.s[g.i], P.ms[g.i] * D, P.as[g.i] * D * D, 0, P.s[g.j], P.ms[g.j] * D, P.as[g.j] * D * D, 0, u));

    let phi = septic(0, g.a0, 0, 0, 1, g.a1, 0, 0, u);
    if (g.lam) phi = g.lam * ((1 - w / A.w) / (1 - g.r)) + (1 - g.lam) * phi;

    const D2 = D * D, D3 = D2 * D;
    const corr = (c) => septic(0, g.cs[0][c] * D, g.cs[1][c] * D2, g.cs[2][c] * D3,
                               0, g.ce[0][c] * D, g.ce[1][c] * D2, g.ce[2][c] * D3, u);
    return {
      x: A.x + (B.x - A.x) * phi + corr(0),
      y: A.y + (B.y - A.y) * phi + corr(1),
      w,
    };
  }

  const api = { build, evaluate };
  if (typeof module !== "undefined" && module.exports) module.exports = api;
  else root.TourPath = api;
})(this);
