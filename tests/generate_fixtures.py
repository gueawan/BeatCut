#!/usr/bin/env python3
"""Generate deterministic synthetic audio (120 BPM kicks/clicks) and frame-numbered test videos."""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
from pathlib import Path

import numpy as np
import soundfile as sf


def generate_beat_audio(
    out_wav: Path,
    bpm: float = 120.0,
    duration_sec: float = 6.0,
    sr: int = 44100,
) -> list[float]:
    """Synthesize a punchy kick + high-frequency transient click track on exact musical beats."""
    n_samples = int(round(duration_sec * sr))
    y = np.zeros(n_samples, dtype=np.float32)

    beat_interval = 60.0 / bpm
    beat_times: list[float] = []
    idx = 0
    while True:
        t_beat = idx * beat_interval
        if t_beat >= duration_sec - 0.05:
            break
        beat_times.append(round(t_beat, 6))
        start_s = int(round(t_beat * sr))

        # 90ms pitch-swept kick drum (160Hz -> 48Hz) + 8ms crisp percussive click.
        kick_len = min(int(0.090 * sr), n_samples - start_s)
        if kick_len > 0:
            t = np.arange(kick_len, dtype=np.float32) / sr
            phase = 2.0 * np.pi * (48.0 * t + (112.0 / 28.0) * (1.0 - np.exp(-28.0 * t)))
            env = np.exp(-32.0 * t)
            is_downbeat = (idx % 4 == 0)
            amp = 0.85 if is_downbeat else 0.65
            y[start_s : start_s + kick_len] += amp * np.sin(phase) * env

        click_len = min(int(0.008 * sr), n_samples - start_s)
        if click_len > 0:
            tc = np.arange(click_len, dtype=np.float32) / sr
            freq = 3200.0 if (idx % 4 == 0) else 2200.0
            y[start_s : start_s + click_len] += 0.35 * np.sin(2.0 * np.pi * freq * tc) * np.exp(-420.0 * tc)

        idx += 1

    peak = float(np.max(np.abs(y)))
    if peak > 0.95:
        y = y * (0.95 / peak)

    out_wav.parent.mkdir(parents=True, exist_ok=True)
    sf.write(str(out_wav), y, sr, subtype="PCM_16")
    return beat_times


def generate_test_video(
    out_mp4: Path,
    label: str,
    bg_color: str,
    bar_color: str,
    duration_sec: float = 8.0,
    fps: int = 30,
    width: int = 640,
    height: int = 360,
) -> None:
    """Create a synthetic CFR MP4 with burned-in frame numbers, timestamps, and a sweeping motion bar."""
    out_mp4.parent.mkdir(parents=True, exist_ok=True)

    # Escape Windows drive colon for FFmpeg drawtext fontfile option.
    font_candidates = [
        Path("C:/Windows/Fonts/consola.ttf"),
        Path("C:/Windows/Fonts/arial.ttf"),
        Path("/usr/share/fonts/truetype/dejavu/DejaVuSansMono.ttf"),
    ]
    font_opt = ""
    for candidate in font_candidates:
        if candidate.exists():
            escaped = candidate.as_posix().replace(":", "\\:")
            font_opt = f"fontfile='{escaped}':"
            break

    # Constant-velocity overlaid bar makes speed ramps measurable from frame-to-frame pixel diffs.
    text_label = (
        f"drawtext={font_opt}text='{label}':x=28:y=28:fontsize=34:fontcolor=white:"
        "box=1:boxcolor=black@0.65:boxborderw=8"
    )
    text_frame = (
        f"drawtext={font_opt}text='FRAME\\: %{{n}}   TIME\\: %{{pts\\:hms}}':"
        "x=28:y=h-76:fontsize=28:fontcolor=yellow:box=1:boxcolor=black@0.75:boxborderw=8"
    )

    filter_complex = (
        f"[0:v][1:v]overlay=x='mod(t*{width / 1.4:.2f},W-w)':y=24:shortest=1,"
        f"{text_label},{text_frame},format=yuv420p[vout]"
    )
    cmd = [
        "ffmpeg",
        "-hide_banner",
        "-loglevel",
        "error",
        "-y",
        "-f",
        "lavfi",
        "-i",
        f"color=c={bg_color}:s={width}x{height}:r={fps}:d={duration_sec:.3f}",
        "-f",
        "lavfi",
        "-i",
        f"color=c={bar_color}:s=44x{height - 48}:r={fps}:d={duration_sec:.3f}",
        "-filter_complex",
        filter_complex,
        "-map",
        "[vout]",
        "-c:v",
        "libx264",
        "-preset",
        "fast",
        "-crf",
        "18",
        "-r",
        str(fps),
        "-fps_mode",
        "cfr",
        "-an",
        str(out_mp4),
    ]
    proc = subprocess.run(cmd, capture_output=True, text=True)
    if proc.returncode != 0:
        raise RuntimeError(f"Failed to generate fixture video {out_mp4}: {proc.stderr.strip()}")


def build_all_fixtures(fixtures_dir: Path) -> dict[str, object]:
    """Generate the standard 120 BPM audio fixture and 3 visually distinct video clips."""
    fixtures_dir.mkdir(parents=True, exist_ok=True)
    audio_path = fixtures_dir / "beat_120bpm.wav"
    beat_times = generate_beat_audio(audio_path, bpm=120.0, duration_sec=6.0, sr=44100)

    specs = [
        ("clip_a.mp4", "CLIP A", "0x1d3557", "0xf1faee"),
        ("clip_b.mp4", "CLIP B", "0x9b2226", "0xee9b00"),
        ("clip_c.mp4", "CLIP C", "0x2d6a4f", "0xd8f3dc"),
    ]
    clip_paths: list[str] = []
    for fname, label, bg, bar in specs:
        out_mp4 = fixtures_dir / fname
        generate_test_video(out_mp4, label=label, bg_color=bg, bar_color=bar, duration_sec=8.0, fps=30)
        clip_paths.append(str(out_mp4.resolve()))

    meta = {
        "audio_path": str(audio_path.resolve()),
        "bpm": 120.0,
        "duration_sec": 6.0,
        "expected_beat_times_sec": beat_times,
        "clips": clip_paths,
    }
    meta_path = fixtures_dir / "fixtures_meta.json"
    meta_path.write_text(json.dumps(meta, indent=2), encoding="utf-8")
    return meta


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Generate synthetic audio and video test fixtures.")
    parser.add_argument(
        "--out-dir",
        type=Path,
        default=Path(__file__).resolve().parent / "fixtures",
        help="Output fixtures directory.",
    )
    args = parser.parse_args(argv)
    meta = build_all_fixtures(args.out_dir)
    print(
        f"[generate_fixtures] created {meta['audio_path']} ({len(meta['expected_beat_times_sec'])} beats @ 120 BPM) "
        f"and {len(meta['clips'])} test clips in {args.out_dir}"
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
