[English](README.md) | [Bahasa Indonesia](README.id.md)

# BeatCut (Auto Beat-Sync & Velocity Cutter)

BeatCut is an AI Agent Skill and CLI toolkit for syncing video edits to music. It detects musical beats and onsets directly from audio with `librosa`, quantizes cuts to exact constant-frame-rate (CFR) boundaries, renders hard-cut or velocity speed-ramp videos via FFmpeg, and exports editable timelines for Remotion (TSX + JSON) and Adobe After Effects (ES3 JSX).

For coding agent instructions and modular command specs, read [SKILL.md](./SKILL.md).

## What It Does

- **Real acoustic beat and onset tracking**: Uses `librosa.beat.beat_track` with HPSS percussive separation and sub-hop parabolic peak snapping (`beats`, `onsets`, and `hybrid` modes), not fixed second intervals.
- **Zero cumulative A/V drift**: Quantizes every beat timestamp directly to an integer output frame (`round(t * fps)`) and locks per-segment frame counts in FFmpeg (`-fps_mode cfr`), keeping video and audio durations matched.
- **Hard cuts and velocity speed-ramps**: Supports multi-clip cycling (`round_robin`, `shuffle`, `energy_sorted`), single-clip chapter jumps, continuous single-clip velocity ramps (`--continuous`), optional beat flash (`--beat-flash`), and optional optical-flow slow-mo (`--optical-flow`).
- **Remotion and After Effects exports**: Generates a typed Remotion composition (`BeatSyncComposition.tsx` + `beatTimeline.json`) and an ES3-compatible After Effects ExtendScript (`.jsx`) with beat markers and Time Remap `KeyframeEase` curves.
- **Programmatic sync verification**: Checks rendered `.mp4` files with `ffprobe`, measures frame-level visual cut alignment against detected beats, and verifies velocity impact-to-slowmo motion ratios.

## Requirements

- Python 3.10+
- `ffmpeg` and `ffprobe` available on `PATH`

Install Python dependencies:

```bash
pip install -r requirements.txt
```

## Quick Start

### 1. Hard-Cut Beat Montage (MP4)

```bash
python scripts/beat_sync.py \
  --audio tests/fixtures/beat_120bpm.wav \
  --clips tests/fixtures/clip_a.mp4 tests/fixtures/clip_b.mp4 tests/fixtures/clip_c.mp4 \
  --mode hard_cut \
  --fps 30 \
  --out output/hard_cut.mp4 \
  --verify
```

### 2. Velocity Speed-Ramp Render + Remotion & After Effects Export

```bash
python scripts/beat_sync.py \
  --audio tests/fixtures/beat_120bpm.wav \
  --clips tests/fixtures/clip_a.mp4 tests/fixtures/clip_b.mp4 tests/fixtures/clip_c.mp4 \
  --mode velocity \
  --velocity-preset dramatic \
  --fps 30 \
  --beat-flash \
  --out output/velocity.mp4 \
  --remotion-dir output/remotion \
  --ae-jsx output/beat_sync.jsx \
  --verify
```

### 3. Export Timeline Scripts Only (Skip FFmpeg Render)

```bash
python scripts/beat_sync.py \
  --audio tests/fixtures/beat_120bpm.wav \
  --clips tests/fixtures/clip_a.mp4 tests/fixtures/clip_b.mp4 \
  --mode velocity \
  --fps 30 \
  --skip-render \
  --remotion-dir output/remotion \
  --ae-jsx output/beat_sync.jsx
```

## Velocity Presets

Velocity segments follow a continuous raised-cosine speed curve (`g(x) = x - (A / 2*pi) * sin(2*pi*x)`), bursting fast on the beat hit, slowing down in the middle, and ramping back up into the next beat:

| Preset | Curve Depth (`A`) | Avg Speed | Peak Speed (Beat Hit) | Slow-Mo Speed (Mid-Beat) |
| :--- | :---: | :---: | :---: | :---: |
| `smooth` | `0.50` | `1.00x` | `2.00x` | `0.67x` |
| `punchy` (default) | `0.68` | `1.00x` | `3.13x` | `0.60x` |
| `dramatic` | `0.78` | `0.90x` | `4.09x` | `0.51x` |
| `flash` | `0.82` | `1.10x` | `6.11x` | `0.60x` |

You can override any preset with `--velocity-depth` (`0.0` to `0.88`) and `--avg-speed`.

## Modular Scripts

Run each stage independently when you want to inspect or edit intermediate JSON manifests:

```bash
# 1. Detect beats -> beats.json
python scripts/beat_detect.py --audio song.mp3 --out work/beats.json --mode beats --every-n-beats 1

# 2. Plan frame-quantized timeline -> timeline.json
python scripts/timeline_planner.py --beats work/beats.json --clips clip1.mp4 clip2.mp4 --out work/timeline.json --mode velocity --fps 30

# 3. Render MP4 via FFmpeg
python scripts/ffmpeg_render.py --timeline work/timeline.json --out output/edit.mp4 --crf 18 --preset medium

# 4. Export Remotion composition
python scripts/export_remotion.py --timeline work/timeline.json --out-dir output/remotion

# 5. Export After Effects ExtendScript (.jsx)
python scripts/export_ae.py --timeline work/timeline.json --out output/beat_sync.jsx

# 6. Verify A/V sync, visual cut frames, and velocity motion ratio
python scripts/verify_sync.py --video output/edit.mp4 --timeline work/timeline.json --check-velocity
```

## Project Structure

```text
BeatCut/
├── SKILL.md                  # Agent skill runbook (English)
├── README.md                 # English documentation
├── README.id.md              # Indonesian documentation
├── requirements.txt          # Python dependencies
├── scripts/
│   ├── beat_detect.py        # librosa beat/onset detector (HPSS + peak snapping)
│   ├── timeline_planner.py   # Frame-quantized timeline and velocity curve planner
│   ├── ffmpeg_render.py      # CFR FFmpeg renderer with script file and batch chunking
│   ├── export_remotion.py    # Remotion TSX + JSON exporter
│   ├── export_ae.py          # Adobe After Effects ES3 JSX exporter
│   ├── verify_sync.py        # ffprobe + frame-level cut and velocity verifier
│   └── beat_sync.py          # Unified end-to-end CLI
├── examples/
│   ├── run_examples.ps1      # Example PowerShell commands
│   ├── remotion_sample/      # Generated Remotion TSX + JSON sample
│   └── ae_sample/            # Generated After Effects JSX sample
└── tests/
    ├── generate_fixtures.py  # Synthetic 120 BPM audio + frame-numbered clip generator
    ├── test_e2e.py           # End-to-end unittest suite
    └── fixtures/             # Generated test audio and video clips
```

## Install as an AI Agent Skill

Copy this repository into your agent's skill directory:

- Project scope: `.agents/skills/auto-beat-sync/`
- Global scope: `~/.gemini/config/skills/auto-beat-sync/`

Coding agents read [SKILL.md](./SKILL.md) automatically when a task involves beat-synced video editing, velocity speed-ramps, or Remotion/After Effects beat timelines.

## End-to-End Tests

Regenerate the synthetic 120 BPM fixtures and run the full test suite:

```bash
python tests/generate_fixtures.py
python -m unittest tests/test_e2e.py -v
```

What the suite checks:
- Beat detector locks onto the synthetic 120 BPM track within `+/- 2.5 BPM` and `<= 25 ms` per interior beat.
- Hard-cut and velocity MP4 renders match exact CFR frame counts with `av_duration_diff <= 0.06s`.
- Visual scene cuts in rendered MP4 files match 100% of interior beat frames within `+/- 1` frame.
- Velocity renders show measurably faster motion on beat impact frames than mid-beat slow-mo frames (`ratio >= 1.25x`).
- Remotion `beatTimeline.json` sub-phase frame counts sum strictly to `durationInFrames`, and After Effects `.jsx` parses cleanly as ES3 JavaScript.
