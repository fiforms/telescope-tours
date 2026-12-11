# Telescope tours

Make slow 4K pan-and-zoom videos over gigapixel images without ever loading the whole image.

## Setup

Needs Python 3.9+ and ffmpeg (with libx265). libvips comes bundled with `pyvips-binary`.

```bash
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
```

Put the downloaded TIFFs in `full_tiff/`.

## Workflow

```bash
# 1. once per image: build the tile pyramid (~2 min for a 1.3-gigapixel TIFF, ~2 GB disk)
.venv/bin/python prepare.py full_tiff/*.tif

# 2. trace the camera path in the browser
.venv/bin/python serve.py            # open http://localhost:8800/

# 3. draft video (960x540, fast), then the real thing (4K H.265 10-bit)
.venv/bin/python render.py paths/NAME.json --preview
.venv/bin/python render.py paths/NAME.json
```

Videos land in `out/`.

## The editor

- The yellow box is exactly what the video will show. Pan and zoom with mouse, wheel or arrow keys.
- **K** adds a keyframe after the selected one. Each keyframe has a **hold** (pause there) and a **travel**
  time to the next one.
- Motion is smooth through the 3rd derivative: velocity, acceleration and jerk never jump, so
  nothing lurches. The camera comes fully to rest at keyframes with hold > 0 (and at the first and
  last, unless looping) and glides through the others. Zoom runs at a constant perceived speed and
  turns around gently where it reverses (zoom in, then out).
- **Time stretch ×** scales every hold and travel time at once (2 = twice as slow). Or type a total
  **length** and the stretch is worked out for you. The per-keyframe numbers are before stretching.
- **Loop back smoothly to #1** adds a final travel from the last keyframe back to the first (its time
  is the last keyframe's travel box). The rendered video then loops seamlessly.
- **Space** plays the path (round and round when looping); the slider scrubs. `⟳ set` replaces a
  keyframe with the current view.
- The HUD turns red when you're zoomed past the image's native resolution (the video would be soft there).
- Paths autosave to `paths/NAME.json`. Several paths per image are fine — start one from the landing page.

## Render options

| option | default | |
|---|---|---|
| `--still 12.5` | | write one PNG of the frame at 12.5 s, to check framing |
| `--start / --end` | whole path | render just part of it |
| `--fps` | 30 | |
| `--size` | 3840x2160 | |
| `--codec` | h265 | `h264` for wider compatibility |
| `--crf` | 16 | higher = smaller file. Star fields are expensive: crf 16 ≈ 80 Mbit/s |
| `--preset` | medium | `slow` gives a smaller file for the same quality |
| `--workers` | 2 | parallel frame renderers; lower it if memory gets tight |
| `--timescale 1.5` | from path | override the path's time stretch |
| `--loop / --no-loop` | from path | override the path's loop setting |

On this laptop a 4K render runs at about 0.8 frames/s, so a 1-minute video takes roughly 40 minutes.

## How it works

`prepare.py` uses libvips to stream the source into `work/NAME/pyramid.tif` (tiled, multi-resolution,
JPEG q95) and Deep Zoom tiles for the browser viewer (OpenSeadragon). For each frame, `render.py`
picks the pyramid level just finer than needed and reads only the tiles in view. It renders at 2×
with sub-pixel positioning, averages down to 4K so stars don't shimmer while panning, and pipes
the raw frames to ffmpeg. Each segment of the camera path is a degree-7 polynomial whose position,
velocity, acceleration and jerk match its neighbours at the keyframes. The motion math lives in `editor/path.js` and is ported exactly into
`render.py`, so the browser preview matches the video.
