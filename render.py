#!/usr/bin/env python3
"""Render a camera path over a huge image into a video.

Each frame reads only the tiles it needs from work/NAME/pyramid.tif, at the pyramid level just
finer than the output needs.  It renders at 2x and averages down for clean, alias-free stars, then
streams raw frames into ffmpeg.

Usage:
  .venv/bin/python render.py paths/NAME.json                    # 4K, H.265 10-bit -> out/NAME.mp4
  .venv/bin/python render.py paths/NAME.json --preview          # quick 960x540 draft
  .venv/bin/python render.py paths/NAME.json --still 12.5       # one PNG at t = 12.5 s
"""
import argparse
import json
import math
import os
import subprocess
import sys
import time
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

ROOT = Path(__file__).resolve().parent


# ----------------------------------------------------------------------------------------------
# Path math: an exact port of editor/path.js
# ----------------------------------------------------------------------------------------------
def _septic(p0, v0, a0, j0, p1, v1, a1, j1, u):
    """Degree-7 Hermite: value at u in [0,1] from value and 1st-3rd u-derivatives at both ends."""
    c0, c1, c2, c3 = p0, v0, a0 / 2, j0 / 6
    r0 = p1 - (c0 + c1 + c2 + c3)
    r1 = v1 - (c1 + 2 * c2 + 3 * c3)
    r2 = a1 - (2 * c2 + 6 * c3)
    r3 = j1 - 6 * c3
    c4 = 35 * r0 - 15 * r1 + 2.5 * r2 - r3 / 6
    c5 = -84 * r0 + 39 * r1 - 7 * r2 + r3 / 2
    c6 = 70 * r0 - 34 * r1 + 6.5 * r2 - r3 / 2
    c7 = -20 * r0 + 10 * r1 - 2 * r2 + r3 / 6
    return c0 + u * (c1 + u * (c2 + u * (c3 + u * (c4 + u * (c5 + u * (c6 + u * c7))))))


def _clamp(v, a, b):
    return min(b, max(a, v))


SLOPE_LIMIT = 1.75   # end-slope / mean-slope ratio that keeps a septic segment monotone
ACCEL_LIMIT = 6      # the same for the end acceleration at a zoom reversal


def build(keys, timescale=1.0, loop=False):
    ts = float(timescale) if timescale and float(timescale) > 0 else 1.0
    n = len(keys)
    loop = bool(loop) and n >= 2
    k = [dict(x=float(q["x"]), y=float(q["y"]), w=float(q["w"]),
              hold=max(0.0, float(q.get("hold") or 0)) * ts,
              dur=max(0.01, float(q.get("dur") or 0) * ts)) for q in keys]
    nseg = 0 if n < 2 else n if loop else n - 1
    nx = lambda i: (i + 1) % n
    pv = lambda i: (i - 1 + n) % n
    stop = [q["hold"] > 0 or (not loop and (i == 0 or i == n - 1)) for i, q in enumerate(k)]
    s = [math.log(q["w"]) for q in k]

    arrive, depart, t = [], [], 0.0
    for i in range(n):
        arrive.append(t)
        t += k[i]["hold"]
        depart.append(t)
        if i < nseg:
            t += k[i]["dur"]
    total = t

    ms = []
    for i in range(n):
        if stop[i]:
            ms.append(0.0)
            continue
        d0 = (s[i] - s[pv(i)]) / k[pv(i)]["dur"]
        d1 = (s[nx(i)] - s[i]) / k[i]["dur"]
        if d0 * d1 <= 0:
            ms.append(0.0)
            continue
        m = (s[nx(i)] - s[pv(i)]) / (k[pv(i)]["dur"] + k[i]["dur"])
        ms.append(math.copysign(min(abs(m), SLOPE_LIMIT * min(abs(d0), abs(d1))), m))

    acc = []
    for i in range(n):
        D0, D1 = k[pv(i)]["dur"], k[i]["dur"]
        e0, e1 = s[i] - s[pv(i)], s[nx(i)] - s[i]
        if stop[i] or e0 * e1 >= 0:
            acc.append(0.0)
            continue
        a = 2 * (e1 / D1 - e0 / D0) / (D0 + D1)
        lim = ACCEL_LIMIT * min(abs(e0) / (D0 * D0), abs(e1) / (D1 * D1))
        acc.append(math.copysign(min(abs(a), lim), a))

    length = [math.hypot(k[nx(i)]["x"] - k[i]["x"], k[nx(i)]["y"] - k[i]["y"]) for i in range(nseg)]
    speed = [0.0 if stop[i] or not nseg else
             0.5 * (length[pv(i)] / k[pv(i)]["dur"] + length[i] / k[i]["dur"]) for i in range(n)]

    seg = []
    for i in range(nseg):
        j = nx(i)
        A, B = k[i], k[j]
        D, L = A["dur"], length[i]
        a0 = _clamp(speed[i] * D / L, 0, SLOPE_LIMIT) if L > 1e-9 else 0.0
        a1 = _clamp(speed[j] * D / L, 0, SLOPE_LIMIT) if L > 1e-9 else 0.0
        r = B["w"] / A["w"]
        lr = math.log(r)
        lam = _clamp(abs(lr) / math.log(4), 0, 1) if abs(lr) > 1e-6 else 0.0

        def phi_der(aT, m, ac, w):
            wd = (w * m, w * (ac + m * m), w * (3 * m * ac + m ** 3))   # derivatives of w = exp(s)
            out = []
            for q in range(3):
                pt = aT / D if q == 0 else 0.0
                pz = -wd[q] / (A["w"] * (1 - r)) if lam else 0.0
                out.append(lam * pz + (1 - lam) * pt)
            return out

        dx, dy = B["x"] - A["x"], B["y"] - A["y"]
        seg.append(dict(i=i, j=j, D=D, a0=a0, a1=a1, r=r, lam=lam,
                        start=[(dx * p, dy * p) for p in phi_der(a0, ms[i], acc[i], A["w"])],
                        end=[(dx * p, dy * p) for p in phi_der(a1, ms[j], acc[j], B["w"])]))

    target = []
    for i in range(n):
        if stop[i] or not nseg:
            target.append([(0.0, 0.0)] * 3)
            continue
        Ld, Rd = seg[pv(i)]["end"], seg[i]["start"]
        target.append([((Ld[q][0] + Rd[q][0]) / 2, (Ld[q][1] + Rd[q][1]) / 2) for q in range(3)])
    for g in seg:
        g["cs"] = [(target[g["i"]][q][0] - g["start"][q][0], target[g["i"]][q][1] - g["start"][q][1]) for q in range(3)]
        g["ce"] = [(target[g["j"]][q][0] - g["end"][q][0], target[g["j"]][q][1] - g["end"][q][1]) for q in range(3)]

    return dict(keys=k, loop=loop, stop=stop, s=s, ms=ms, acc=acc, arrive=arrive, depart=depart, total=total, seg=seg)


def evaluate(P, t):
    k = P["keys"]
    n = len(k)
    if not P["seg"] or t <= 0:
        return k[0]["x"], k[0]["y"], k[0]["w"]
    if t >= P["total"]:
        e = k[0] if P["loop"] else k[-1]
        return e["x"], e["y"], e["w"]
    i = 0
    while i < n - 1 and t >= P["arrive"][i + 1]:
        i += 1
    if t <= P["depart"][i]:
        return k[i]["x"], k[i]["y"], k[i]["w"]

    g = P["seg"][i]
    A, B, D = k[g["i"]], k[g["j"]], g["D"]
    u = _clamp((t - P["depart"][i]) / D, 0, 1)
    w = math.exp(_septic(P["s"][g["i"]], P["ms"][g["i"]] * D, P["acc"][g["i"]] * D * D, 0,
                         P["s"][g["j"]], P["ms"][g["j"]] * D, P["acc"][g["j"]] * D * D, 0, u))
    phi = _septic(0, g["a0"], 0, 0, 1, g["a1"], 0, 0, u)
    if g["lam"]:
        phi = g["lam"] * ((1 - w / A["w"]) / (1 - g["r"])) + (1 - g["lam"]) * phi

    D2, D3 = D * D, D * D * D
    cs, ce = g["cs"], g["ce"]

    def corr(c):
        return _septic(0, cs[0][c] * D, cs[1][c] * D2, cs[2][c] * D3,
                       0, ce[0][c] * D, ce[1][c] * D2, ce[2][c] * D3, u)
    return (A["x"] + (B["x"] - A["x"]) * phi + corr(0),
            A["y"] + (B["y"] - A["y"]) * phi + corr(1), w)


# ----------------------------------------------------------------------------------------------
# Frame rendering
# ----------------------------------------------------------------------------------------------
_R = {}   # per-process renderer state


def _init_worker(pyramid, out_w, out_h, supersample, threads):
    os.environ.setdefault("VIPS_CONCURRENCY", str(threads))
    import pyvips
    pyvips.cache_set_max_mem(256 * 1024 * 1024)
    levels = []
    page = 0
    while True:
        try:
            im = pyvips.Image.new_from_file(pyramid, page=page)
        except pyvips.Error:
            break
        levels.append(im)
        page += 1
        if im.width < 2 or im.height < 2:
            break
    interp = pyvips.Interpolate.new("bicubic")
    _R.update(pyvips=pyvips, interp=interp, levels=levels, full_w=levels[0].width, out_w=out_w, out_h=out_h, ss=supersample)


def render_frame(view):
    """view = (x, y, w) in full-res pixels -> bytes of an out_w x out_h RGB frame."""
    x, y, w = view
    levels, W, H, ss = _R["levels"], _R["out_w"], _R["out_h"], _R["ss"]
    RW, RH = W * ss, H * ss                       # intermediate render size

    # choose the coarsest level that still has at least one source pixel per intermediate pixel
    want = RW / w                                 # intermediate pixels per full-res pixel
    li = 0
    while li + 1 < len(levels) and levels[li + 1].width / _R["full_w"] >= want:
        li += 1
    lvl = levels[li]
    f = lvl.width / _R["full_w"]                  # level pixels per full-res pixel
    s = RW / (w * f)                              # intermediate px per level px (>= 1 unless at max zoom-out)

    # top-left of the view, in intermediate-pixel coordinates
    X0 = (x - w / 2) * f * s
    Y0 = (y - w * H / W / 2) * f * s
    ox, oy = math.floor(X0), math.floor(Y0)
    img = lvl.affine([s, 0, 0, s], oarea=[ox, oy, RW, RH], odx=ox - X0, ody=oy - Y0,
                     interpolate=_R["interp"], extend="black")
    if ss > 1:
        img = img.shrink(ss, ss)
    return bytes(img.write_to_memory())


# ----------------------------------------------------------------------------------------------
def ffmpeg_cmd(out, W, H, fps, args):
    cmd = ["ffmpeg", "-y", "-loglevel", "error", "-stats",
           "-f", "rawvideo", "-pix_fmt", "rgb24", "-s", f"{W}x{H}", "-r", str(fps), "-i", "-"]
    if args.preview:
        cmd += ["-c:v", "libx264", "-preset", "veryfast", "-crf", "23", "-pix_fmt", "yuv420p"]
    elif args.codec == "h264":
        cmd += ["-c:v", "libx264", "-preset", args.preset, "-crf", str(args.crf),
                "-pix_fmt", "yuv420p", "-profile:v", "high"]
    else:  # h265, 10-bit: smoother nebula gradients, less banding
        cmd += ["-c:v", "libx265", "-preset", args.preset, "-crf", str(args.crf),
                "-pix_fmt", "yuv420p10le", "-tag:v", "hvc1", "-x265-params", "log-level=error"]
    cmd += ["-color_primaries", "bt709", "-color_trc", "bt709", "-colorspace", "bt709",
            "-movflags", "+faststart", str(out)]
    return cmd


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("path", type=Path, help="path JSON saved by the editor")
    ap.add_argument("-o", "--out", type=Path)
    ap.add_argument("--size", default="3840x2160")
    ap.add_argument("--fps", type=float, default=30)
    ap.add_argument("--codec", choices=["h265", "h264"], default="h265")
    ap.add_argument("--crf", type=int, default=16, help="lower = better quality, bigger file")
    ap.add_argument("--preset", default="medium", help="x264/x265 preset (slow = smaller, better)")
    ap.add_argument("--preview", action="store_true", help="960x540, no supersampling, fast encode")
    ap.add_argument("--still", type=float, metavar="SECONDS", help="write one PNG at this time instead")
    ap.add_argument("--start", type=float, default=0, help="render from this time (s)")
    ap.add_argument("--end", type=float, help="render up to this time (s)")
    ap.add_argument("--workers", type=int, default=2, help="parallel frame renderers (each holds ~250 MB)")
    ap.add_argument("--threads", type=int, default=3, help="libvips threads per renderer")
    ap.add_argument("--timescale", type=float, help="override the path's time stretch (2 = twice as slow)")
    ap.add_argument("--loop", action=argparse.BooleanOptionalAction, default=None,
                    help="override the path's loop setting")
    args = ap.parse_args()

    spec = json.loads(args.path.read_text())
    name, keys = spec["image"], spec["keyframes"]
    if not keys:
        sys.exit("path has no keyframes")
    pyramid = ROOT / "work" / name / "pyramid.tif"
    if not pyramid.exists():
        sys.exit(f"missing {pyramid}: run prepare.py first")

    W, H = (960, 540) if args.preview else map(int, args.size.lower().split("x"))
    ss = 1 if args.preview else 2
    timescale = args.timescale or spec.get("timescale", 1)
    loop = spec.get("loop", False) if args.loop is None else args.loop
    P = build(keys, timescale, loop)

    if args.still is not None:
        _init_worker(str(pyramid), W, H, ss, args.threads)
        import pyvips
        data = render_frame(evaluate(P, args.still))
        out = args.out or ROOT / "out" / f"{args.path.stem}_{args.still:g}s.png"
        out.parent.mkdir(exist_ok=True)
        pyvips.Image.new_from_memory(data, W, H, 3, "uchar").write_to_file(str(out))
        print(out)
        return

    end = P["total"] if args.end is None else min(args.end, P["total"])
    n0 = round(args.start * args.fps)
    # a looping video stops one frame short: its last frame would repeat the first
    n1 = round(end * args.fps) + (0 if P["loop"] and args.end is None else 1)
    views = [evaluate(P, i / args.fps) for i in range(n0, n1)]
    out = args.out or ROOT / "out" / f"{args.path.stem}{'_preview' if args.preview else ''}.mp4"
    out.parent.mkdir(exist_ok=True)
    print(f"{name}: {len(views)} frames, {len(views) / args.fps:.1f}s at {W}x{H}"
          f"{' (seamless loop)' if P['loop'] else ''}, time x{timescale:g} -> {out}")

    proc = subprocess.Popen(ffmpeg_cmd(out, W, H, args.fps, args), stdin=subprocess.PIPE)
    t0 = time.time()
    with ProcessPoolExecutor(args.workers, initializer=_init_worker,
                             initargs=(str(pyramid), W, H, ss, args.threads)) as pool:
        # map() keeps order; chunks keep memory bounded
        chunk = args.workers * 4
        done = 0
        for c in range(0, len(views), chunk):
            for frame in pool.map(render_frame, views[c:c + chunk]):
                proc.stdin.write(frame)
                done += 1
            el = time.time() - t0
            print(f"\r  rendered {done}/{len(views)}  {done / el:.2f} fps  "
                  f"eta {(len(views) - done) * el / done / 60:.1f} min   ", end="", file=sys.stderr, flush=True)
    proc.stdin.close()
    proc.wait()
    print(f"\nwrote {out} in {(time.time() - t0) / 60:.1f} min")


if __name__ == "__main__":
    main()
