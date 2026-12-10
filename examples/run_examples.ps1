# Example CLI invocations for Auto Beat-Sync & Velocity Cutter (PowerShell)
$ErrorActionPreference = "Stop"

# 1. Generate synthetic 120 BPM test audio and frame-numbered test video clips
python tests\generate_fixtures.py

# 2. Hard-cut edit synced to every beat (FFmpeg render + ffprobe/cut verification)
python scripts\beat_sync.py `
  --audio tests\fixtures\beat_120bpm.wav `
  --clips tests\fixtures\clip_a.mp4 tests\fixtures\clip_b.mp4 tests\fixtures\clip_c.mp4 `
  --mode hard_cut `
  --fps 30 `
  --out examples\out_hard_cut.mp4 `
  --work-dir examples\hard_cut_work `
  --verify

# 3. Velocity speed-ramp edit + Remotion TSX + After Effects ExtendScript export
python scripts\beat_sync.py `
  --audio tests\fixtures\beat_120bpm.wav `
  --clips tests\fixtures\clip_a.mp4 tests\fixtures\clip_b.mp4 tests\fixtures\clip_c.mp4 `
  --mode velocity `
  --velocity-preset dramatic `
  --fps 30 `
  --beat-flash `
  --out examples\out_velocity.mp4 `
  --work-dir examples\velocity_work `
  --remotion-dir examples\remotion_sample `
  --ae-jsx examples\ae_sample\beat_sync_timeline.jsx `
  --verify
