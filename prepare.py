#!/usr/bin/env python3
"""Turn a huge source image into the two tiled forms the tour tools need.

For each input image NAME this writes work/NAME/:
  pyramid.tif   tiled, multi-resolution TIFF (JPEG q95) that render.py reads
  dz.dzi        Deep Zoom tiles (JPEG q80) that the browser editor displays
  dz_files/
  info.json     width / height / source path

libvips streams the image, so memory use stays small even for multi-gigapixel files.

Usage:  .venv/bin/python prepare.py full_tiff/*.tif
"""
import argparse
import json
import re
import sys
import time
from pathlib import Path

import pyvips

ROOT = Path(__file__).resolve().parent
WORK = ROOT / "work"


def slug(path: Path) -> str:
    return re.sub(r"[^A-Za-z0-9_-]+", "-", path.stem).strip("-").lower()


def progress(label):
    last = [0.0]

    def cb(image, prog):
        now = time.time()
        if now - last[0] > 2 or prog.percent == 100:
            last[0] = now
            print(f"\r  {label}: {prog.percent:3d}%  ({prog.run}s elapsed, ~{prog.eta}s left)   ",
                  end="", flush=True)
    return cb


def run_with_progress(image, label, fn):
    image.set_progress(True)
    image.signal_connect("eval", progress(label))
    fn(image)
    print()


def prepare(src: Path, force: bool, viewer_quality: int, render_quality: int):
    name = slug(src)
    out = WORK / name
    out.mkdir(parents=True, exist_ok=True)
    pyramid = out / "pyramid.tif"
    dzi = out / "dz.dzi"

    img = pyvips.Image.new_from_file(str(src), access="sequential")
    print(f"{src.name}: {img.width} x {img.height}, {img.bands} bands, {img.format}")

    if img.bands == 4:          # drop alpha
        img = img[:3]
    elif img.bands == 1:
        img = img.colourspace("srgb")
    if img.format != "uchar":   # 16-bit sources: scale to 8-bit
        img = img.cast("float").linear(255.0 / (65535 if img.format == "ushort" else img.max()), 0).cast("uchar")

    if force or not pyramid.exists():
        tmp = pyramid.with_suffix(".tmp.tif")
        run_with_progress(img, "pyramid.tif", lambda im: im.tiffsave(
            str(tmp), tile=True, tile_width=512, tile_height=512, pyramid=True,
            compression="jpeg", Q=render_quality, bigtiff=True, strip=True))
        tmp.rename(pyramid)
    else:
        print("  pyramid.tif exists, skipping (use --force to rebuild)")

    if force or not dzi.exists():
        # read from the tiled pyramid: much faster than the strip-compressed source
        pim = pyvips.Image.new_from_file(str(pyramid), access="sequential")
        run_with_progress(pim, "deep-zoom tiles", lambda im: im.dzsave(
            str(out / "dz"), tile_size=510, overlap=1, suffix=f".jpg[Q={viewer_quality}]",
            depth="onepixel"))
    else:
        print("  deep-zoom tiles exist, skipping")

    (out / "info.json").write_text(json.dumps(
        {"name": name, "width": img.width, "height": img.height, "source": str(src.resolve())}, indent=2))
    return name


def write_index():
    names = sorted(p.parent.name for p in WORK.glob("*/info.json"))
    (WORK / "index.json").write_text(json.dumps(names, indent=2))


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("images", nargs="+", type=Path)
    ap.add_argument("--force", action="store_true", help="rebuild even if outputs exist")
    ap.add_argument("--viewer-quality", type=int, default=80)
    ap.add_argument("--render-quality", type=int, default=95)
    args = ap.parse_args()
    for src in args.images:
        if not src.is_file():
            sys.exit(f"not a file: {src}")
        t = time.time()
        name = prepare(src, args.force, args.viewer_quality, args.render_quality)
        print(f"  done: work/{name}/ in {time.time() - t:.0f}s")
    write_index()


if __name__ == "__main__":
    main()
