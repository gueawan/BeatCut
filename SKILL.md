---
name: auto-beat-sync
description: >-
  Detect musical beats and onsets from an audio or video track using librosa,
  then cut or velocity speed-ramp video clips in exact frame sync via FFmpeg,
  or export timeline scripts for Remotion (TSX + JSON) and Adobe After Effects (JSX).
  Use this skill when the user asks to sync video edits to music beats, create
  velocity speed-ramp edits, generate beat-matched montages, or export beat
  timelines for Remotion or After Effects.
---

# Auto Beat-Sync & Velocity Cutter

This skill automates audio-driven beat detection, frame-quantized timeline planning,
FFmpeg rendering, timeline export (Remotion and After Effects), and programmatic
A/V sync verification.

## Requirements

- Python 3.10+ with packages from `requirements.txt` (`librosa`, `numpy`, `scipy`, `soundfile`)
- `ffmpeg` and `ffprobe` on `PATH`

Install Python dependencies if missing:

```bash
pip install -r requirements.txt
```

## Architecture and Drift Prevention

1. `scripts/beat_detect.py` runs acoustic beat tracking (`librosa.beat.beat_track`
   with HPSS percussive separation and sub-hop parabolic peak snapping) or transient
   onset detection (`librosa.onset.onset_detect`), outputting `beats.json`.
2. `scripts/timeline_planner.py` quantizes every beat timestamp directly to an
   integer output frame boundary (`round(t * fps)`) at constant frame rate (CFR).
   Because segments partition `[0, total_frames)` directly, cumulative frame drift
   is zero across arbitrary clip counts.
3. `scripts/ffmpeg_render.py` renders each segment with exact frame count locking
   (`tpad` + `fps` + `trim=start_frame=0:end_frame=N`) and continuous raised-cosine
   PTS velocity remapping (`g(x) = x - (A / 2*pi) * sin(2*pi*x)`), using
   `-filter_complex_script` to avoid command-line length limits and automatic chunking
   when timelines exceed 48 segments.
4. `scripts/export_remotion.py` writes `beatTimeline.json` and `BeatSyncComposition.tsx`.
5. `scripts/export_ae.py` writes an ES3-compatible ExtendScript (`.jsx`) with beat
   markers and Time Remap Easy Ease curves.
6. `scripts/verify_sync.py` checks container health, exact CFR frame counts, A/V
   duration parity via `ffprobe`, visual cut alignment against beat timestamps, and
   velocity speed-ramp ratios.

## Quick Start (Unified CLI)

Run the entire pipeline with [beat_sync.py](./scripts/beat_sync.py):

### Hard-Cut Beat Montage (MP4)

```bash
python scripts/beat_sync.py \
  --audio path/to/song.mp3 \
  --clips clip1.mp4 clip2.mp4 clip3.mp4 \
  --mode hard_cut \
  --fps 30 \
  --out output/beat_edit.mp4 \
  --verify
```

### Velocity Speed-Ramp Edit + Remotion + After Effects Export

```bash
python scripts/beat_sync.py \
  --audio path/to/song.wav \
  --clips path/to/clips_folder \
  --mode velocity \
  --velocity-preset dramatic \
  --fps 60 \
  --width 1080 --height 1920 \
  --beat-flash \
  --out output/velocity_edit.mp4 \
  --remotion-dir output/remotion \
  --ae-jsx output/beat_sync.jsx \
  --verify
```

### Export Timeline Scripts Only (Skip FFmpeg Render)

```bash
python scripts/beat_sync.py \
  --audio path/to/song.mp3 \
  --clips clip1.mp4 clip2.mp4 \
  --mode velocity \
  --fps 30 \
  --skip-render \
  --remotion-dir output/remotion \
  --ae-jsx output/beat_sync.jsx
```

## Modular Step-by-Step Invocations

Use individual scripts when inspecting or editing intermediate JSON manifests:

1. **Detect beats** with [beat_detect.py](./scripts/beat_detect.py):
   ```bash
   python scripts/beat_detect.py \
     --audio song.mp3 \
     --out work/beats.json \
     --mode beats \
     --start 15.0 --end 45.0 \
     --every-n-beats 1 \
     --min-gap 0.20
   ```
   - `--mode beats`: steady musical beat grid snapped to transient peaks.
   - `--mode onsets`: every sharp acoustic onset (snares, drops, irregular rhythms).
   - `--mode hybrid`: beat grid plus strong off-beat hits above `--hybrid-threshold`.
   - `--every-n-beats 2` or `4`: half-time or per-bar cuts.

2. **Plan frame-quantized timeline** with [timeline_planner.py](./scripts/timeline_planner.py):
   ```bash
   python scripts/timeline_planner.py \
     --beats work/beats.json \
     --clips clip1.mp4 clip2.mp4 \
     --out work/timeline.json \
     --mode velocity \
     --velocity-preset punchy \
     --fps 30
   ```
   - Velocity presets: `smooth` (`A=0.50`), `punchy` (`A=0.68`), `dramatic` (`A=0.78`), `flash` (`A=0.82`).
   - Pass `--continuous` with a single source clip to keep playback continuous across velocity beats instead of chapter-jumping.
   - Pass `--order round_robin | shuffle | energy_sorted` to control clip cycling.

3. **Render via FFmpeg** with [ffmpeg_render.py](./scripts/ffmpeg_render.py):
   ```bash
   python scripts/ffmpeg_render.py \
     --timeline work/timeline.json \
     --out output/edit.mp4 \
     --crf 18 --preset medium
   ```
   - Add `--optical-flow` for `minterpolate` frame synthesis on slow-mo velocity stretches (slower render).

4. **Export to Remotion** with [export_remotion.py](./scripts/export_remotion.py):
   ```bash
   python scripts/export_remotion.py \
     --timeline work/timeline.json \
     --out-dir output/remotion
   ```
   Place the referenced media files inside Remotion's `public/media/` directory (or pass `assetPrefix` prop) and register `BeatSyncComposition` with `BEAT_SYNC_COMPOSITION_CONFIG` in `Root.tsx`.

5. **Export to After Effects** with [export_ae.py](./scripts/export_ae.py):
   ```bash
   python scripts/export_ae.py \
     --timeline work/timeline.json \
     --out output/beat_sync.jsx \
     --comp-name BeatSync_Edit
   ```
   Run via `File > Scripts > Run Script File...` inside Adobe After Effects.

6. **Verify sync and cut accuracy** with [verify_sync.py](./scripts/verify_sync.py):
   ```bash
   python scripts/verify_sync.py \
     --video output/edit.mp4 \
     --timeline work/timeline.json \
     --check-velocity
   ```

## Validation and End-to-End Tests

Run the synthetic fixture generator and E2E verification suite before shipping changes:

```bash
python tests/generate_fixtures.py
python -m unittest tests/test_e2e.py -v
```

Expected pass criteria:
- Detected tempo within `120.0 +/- 2.5 BPM` and every interior beat within `<= 25 ms`.
- Output `.mp4` is non-empty, CFR matches target FPS, and `|video_duration - audio_duration| <= 0.06s`.
- Visual cuts in rendered `.mp4` match 100% of interior beat frames within `+/- 1` frame.
- Velocity output exhibits `impact_to_slowmo_ratio >= 1.25x` measured from rendered frame deltas.
- Remotion JSON sub-phase frame counts sum strictly to `durationInFrames` and After Effects `.jsx` parses as valid ES3.
