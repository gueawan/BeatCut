# BeatCut (Auto Beat-Sync & Velocity Cutter)

An AI Agent Skill and CLI toolkit that detects musical beats and onsets from audio with `librosa`, quantizes cuts to exact constant-frame-rate boundaries, renders hard-cut or raised-cosine velocity speed-ramp videos via FFmpeg, and exports timeline scripts for Remotion (TSX + JSON) and Adobe After Effects (ES3 JSX).

See [SKILL.md](./SKILL.md) for full agent instructions and modular CLI options.

## Requirements

- Python 3.10+
- `ffmpeg` and `ffprobe` on `PATH`

```bash
pip install -r requirements.txt
```

## Quick Start

Hard-cut beat montage:

```bash
python scripts/beat_sync.py \
  --audio tests/fixtures/beat_120bpm.wav \
  --clips tests/fixtures/clip_a.mp4 tests/fixtures/clip_b.mp4 tests/fixtures/clip_c.mp4 \
  --mode hard_cut \
  --fps 30 \
  --out output/hard_cut.mp4 \
  --verify
```

Velocity speed-ramp render with Remotion and After Effects export:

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

## Run Tests

```bash
python tests/generate_fixtures.py
python -m unittest tests/test_e2e.py -v
```
