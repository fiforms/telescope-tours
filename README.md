# Telescope Tours

Turn gigapixel space telescope images into slow, smooth 4K pan-and-zoom videos, even on a modest
laptop.

Images like those from the Nancy Grace Roman, Webb and Hubble telescopes are often far too big to open
in an ordinary image viewer (a 45,680 × 28,406 pixel TIFF is about 4 GB once decoded). Telescope Tours
never loads the whole image. Instead it:

1. **Prepares** the image once, cutting it into tiles at several resolutions (an image pyramid).
2. Lets you **trace a camera path** in your web browser: pan and zoom through the image and drop
   keyframes, then play the path back to check it.
3. **Renders** the path to a 4K video, reading only the tiles each frame needs and handing the
   frames to ffmpeg.

Features:

- **Smooth, jerk-free motion.** Speed, acceleration and jerk all stay continuous, so the camera
  never lurches. It eases to rest at the keyframes you mark with a pause and glides through the
  others, and zoom runs at a constant perceived speed.
- **Clean stars.** Each frame is rendered at twice the output size and then scaled down, so stars
  don't flicker while the camera pans.
- **Time stretch.** Speed up or slow down the whole tour at once, or set a total length.
- **Seamless loops.** The path can return smoothly to its first view, and the video repeats without
  a visible jump.
- **True-to-video preview.** The browser preview uses the same motion math as the renderer.

## Requirements

| What | Why | How to get it |
|---|---|---|
| **Python 3.9 or newer** | runs the tools | usually preinstalled on Linux/macOS; otherwise [python.org](https://www.python.org/downloads/) |
| **ffmpeg** with libx265 / libx264 | encodes the video | Ubuntu/Debian: `sudo apt install ffmpeg` · macOS: `brew install ffmpeg` · Windows: [ffmpeg.org](https://ffmpeg.org/download.html) |
| **pyvips** + **pyvips-binary** | reads and tiles huge images (bundles libvips, nothing else to install) | `pip install -r requirements.txt` (below) |
| **A modern web browser** | the path editor | Chrome, Firefox, Edge or Safari |
| **Disk space** | tiles for each image | about 1.5× the size of the source TIFF |

Memory needs are small (a few hundred MB), because images are streamed and never loaded whole.

## Installation

```bash
git clone https://github.com/fiforms/telescope-tours.git
cd telescope-tours
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
```

On Windows, use `.venv\Scripts\python` and `.venv\Scripts\pip` wherever this guide says
`.venv/bin/python`.

## Usage

### 1. Build the tiles

Put your downloaded images (TIFF, PNG, JPEG or anything else libvips reads) in `full_tiff/`, then run:

```bash
.venv/bin/python prepare.py full_tiff/*.tif
```

This writes `work/<image-name>/`, which holds a multi-resolution pyramid for rendering and tiles for
the browser. It takes a couple of minutes per gigapixel image, and images that are already prepared
are skipped (`--force` rebuilds them).

### 2. Trace a camera path

```bash
.venv/bin/python serve.py
```

Open <http://localhost:8800/>, choose an image and click **+ new path…**.

- The **yellow box** is exactly what the video will show. Pan and zoom with the mouse, scroll wheel
  or arrow keys.
- Press **K** to add a keyframe for the current view. Each keyframe has a **hold** time (how long
  to pause there) and a **travel** time (how long to reach the next keyframe).
- **Space** plays the path, and the slider scrubs through it. Click a thumbnail to jump to that
  keyframe; **⟳ set** replaces it with the current view, and ↑ ↓ ✕ reorder or delete keyframes.
- **Time stretch ×** scales every hold and travel time at once (2 = twice as slow). You can also
  type a total **length** in seconds and let it work out the stretch.
- **Loop back smoothly to #1** adds a final trip from the last keyframe back to the first, so the
  video loops seamlessly.
- The readout in the lower left turns **red** when you zoom past the image's full detail, where the
  video would look soft.

Paths save automatically to `paths/<path-name>.json`. You can keep several paths per image.

### 3. Render the video

```bash
.venv/bin/python render.py paths/<path-name>.json --preview    # quick 960×540 draft
.venv/bin/python render.py paths/<path-name>.json --still 12   # one 4K PNG at 12 seconds in
.venv/bin/python render.py paths/<path-name>.json              # final 4K video
```

Videos are saved to `out/`. A full 4K render is CPU-heavy: on a modest laptop it runs at about one
frame per second, so allow roughly 30–40 minutes per minute of video. Make a `--preview` first.

Useful options:

| Option | Default | Description |
|---|---|---|
| `--preview` | off | fast 960×540 draft |
| `--still SECONDS` | | save a single PNG frame instead of a video |
| `--start` / `--end` | whole path | render only part of the path (seconds) |
| `--size` | `3840x2160` | output resolution |
| `--fps` | `30` | frame rate |
| `--codec` | `h265` | `h265` (10-bit, best quality) or `h264` (plays everywhere) |
| `--crf` | `16` | quality: lower is better and bigger. Star fields need high bitrates (≈80 Mbit/s at 16); try 20 for smaller files |
| `--preset` | `medium` | encoder speed; `slow` gives smaller files at the same quality |
| `--timescale` | from path | override the path's time stretch |
| `--loop` / `--no-loop` | from path | override the path's loop setting |
| `--workers` | `2` | frames rendered in parallel; lower it if memory is tight |
| `-o FILE` | `out/<path-name>.mp4` | output file |

## How it works

- **Tiling:** `prepare.py` uses [libvips](https://www.libvips.org/) to stream the source image into a
  tiled, multi-resolution TIFF, plus [Deep Zoom](https://en.wikipedia.org/wiki/Deep_Zoom) tiles for
  the browser viewer ([OpenSeadragon](https://openseadragon.github.io/)).
- **Rendering:** for each frame, `render.py` picks the pyramid level just finer than the output
  needs and reads only the tiles in view. It resamples them at 2× with sub-pixel accuracy, averages
  down to the output size, and streams the raw frames to ffmpeg.
- **Motion:** each stretch of the camera path between keyframes is a degree-7 polynomial whose
  position, velocity, acceleration and jerk match its neighbours at the keyframes. Zoom is
  interpolated on a logarithmic scale. During large zooms the pan follows the zoom, so the target
  stays steady on screen.
- **Shared math:** the motion code lives in `editor/path.js` and is ported exactly into
  `render.py`, so the editor's preview and the final video match.

## Project layout

```
prepare.py        build tiles from source images
serve.py          local web server for the editor (localhost only)
render.py         render a path to video
editor/           the browser path editor
full_tiff/        your source images          (not in git)
work/             generated tiles             (not in git)
paths/            saved camera paths          (not in git by default)
out/              rendered videos and stills  (not in git)
```

## License

MIT; see [LICENSE](LICENSE). The bundled OpenSeadragon (`editor/vendor/`) is under its own
[BSD 3-Clause license](https://openseadragon.github.io/license/).

Images you tour keep their own terms. For example, STScI and NASA images carry credit and usage
requirements (see <https://stsci.edu/copyright/>), so credit the image creators in your videos.
