#!/usr/bin/env python3
"""Build a frame-quantized, drift-free beat-sync timeline JSON from beats + source clips."""

from __future__ import annotations

import argparse
import json
import math
import random
import subprocess
import sys
from fractions import Fraction
from pathlib import Path
from typing import Any

VELOCITY_PRESETS: dict[str, dict[str, float]] = {
    "smooth": {"depth": 0.50, "avg_speed": 1.00},
    "punchy": {"depth": 0.68, "avg_speed": 1.00},
    "dramatic": {"depth": 0.78, "avg_speed": 0.90},
    "flash": {"depth": 0.82, "avg_speed": 1.10},
}

VIDEO_EXTENSIONS = {".mp4", ".mov", ".mkv", ".webm", ".avi", ".m4v"}


def parse_fps(fps_value: str) -> tuple[float, str]:
    """Parse an integer, decimal, or rational FPS string into (float_fps, canonical_str)."""
    text = fps_value.strip()
    if "/" in text:
        frac = Fraction(text)
        if frac <= 0:
            raise ValueError(f"Invalid FPS: {fps_value}")
        return float(frac), f"{frac.numerator}/{frac.denominator}"
    val = float(text)
    if val <= 0:
        raise ValueError(f"Invalid FPS: {fps_value}")
    if abs(val - round(val)) < 1e-6:
        return float(round(val)), str(int(round(val)))
    return val, f"{val:.6f}".rstrip("0").rstrip(".")


def probe_video_clip(clip_path: Path) -> dict[str, Any]:
    """Inspect a video clip via ffprobe and return dimensions, duration, and fps."""
    if not clip_path.exists():
        raise FileNotFoundError(f"Video clip not found: {clip_path}")

    cmd = [
        "ffprobe",
        "-v",
        "error",
        "-select_streams",
        "v:0",
        "-show_entries",
        "stream=width,height,r_frame_rate,avg_frame_rate,duration,nb_frames",
        "-show_entries",
        "format=duration",
        "-of",
        "json",
        str(clip_path),
    ]
    proc = subprocess.run(cmd, capture_output=True, text=True)
    if proc.returncode != 0:
        raise RuntimeError(f"ffprobe failed on {clip_path}: {proc.stderr.strip()}")

    data = json.loads(proc.stdout)
    streams = data.get("streams") or []
    if not streams:
        raise ValueError(f"No video stream found in {clip_path}")

    stream = streams[0]
    width = int(stream["width"])
    height = int(stream["height"])

    dur_raw = stream.get("duration") or (data.get("format") or {}).get("duration")
    if dur_raw is None:
        raise ValueError(f"Could not determine duration for {clip_path}")
    duration_sec = float(dur_raw)

    fps_raw = stream.get("avg_frame_rate") or stream.get("r_frame_rate") or "30/1"
    if fps_raw in {"0/0", "0/1"}:
        fps_raw = stream.get("r_frame_rate") or "30/1"
    fps_float, fps_str = parse_fps(fps_raw)

    return {
        "path": str(clip_path.resolve()),
        "name": clip_path.name,
        "width": width,
        "height": height,
        "duration_sec": round(duration_sec, 6),
        "fps": round(fps_float, 6),
        "fps_str": fps_str,
    }


def resolve_clip_paths(inputs: list[Path]) -> list[Path]:
    """Expand files and directories into an ordered list of video clip paths."""
    resolved: list[Path] = []
    for item in inputs:
        if item.is_dir():
            dir_clips = sorted(
                p for p in item.iterdir() if p.is_file() and p.suffix.lower() in VIDEO_EXTENSIONS
            )
            resolved.extend(dir_clips)
        else:
            resolved.append(item)
    if not resolved:
        raise ValueError("No video clips provided or found.")
    return resolved


def invert_velocity_curve(u_target: float, depth: float) -> float:
    """Invert g(x) = x - (depth / (2*pi)) * sin(2*pi*x) = u_target on [0, 1]."""
    if u_target <= 0.0:
        return 0.0
    if u_target >= 1.0:
        return 1.0
    if depth <= 1e-9:
        return u_target

    x = u_target
    two_pi = 2.0 * math.pi
    for _ in range(20):
        fx = x - (depth / two_pi) * math.sin(two_pi * x) - u_target
        dfx = 1.0 - depth * math.cos(two_pi * x)
        step = fx / max(1e-9, dfx)
        x = max(0.0, min(1.0, x - step))
        if abs(step) < 1e-11:
            break
    return x


def build_velocity_subphases(
    duration_frames: int,
    fps: float,
    src_in_sec: float,
    src_duration_sec: float,
    depth: float,
) -> list[dict[str, Any]]:
    """Compute exact frame-summed sub-phases (impact, slowmo, leadin) for Remotion/AE."""
    seg_dur_sec = duration_frames / fps
    if duration_frames < 4 or depth <= 1e-6:
        speed = src_duration_sec / max(1e-9, seg_dur_sec)
        return [
            {
                "phase": "constant",
                "offset_frames": 0,
                "duration_frames": duration_frames,
                "src_in_sec": round(src_in_sec, 6),
                "src_out_sec": round(src_in_sec + src_duration_sec, 6),
                "playback_rate": round(speed, 4),
            }
        ]

    f1 = max(1, int(round(0.22 * duration_frames)))
    f2_end = max(f1 + 1, min(duration_frames - 1, int(round(0.78 * duration_frames))))
    f2 = f2_end - f1
    f3 = duration_frames - f2_end

    u1 = f1 / duration_frames
    u2 = f2_end / duration_frames
    x1 = invert_velocity_curve(u1, depth)
    x2 = invert_velocity_curve(u2, depth)

    s0 = src_in_sec
    s1 = src_in_sec + src_duration_sec * x1
    s2 = src_in_sec + src_duration_sec * x2
    s3 = src_in_sec + src_duration_sec

    phases = [
        ("impact", 0, f1, s0, s1),
        ("slowmo", f1, f2, s1, s2),
        ("leadin", f2_end, f3, s2, s3),
    ]
    result: list[dict[str, Any]] = []
    for name, off, frames, sa, sb in phases:
        dur_out = frames / fps
        rate = (sb - sa) / max(1e-9, dur_out)
        result.append(
            {
                "phase": name,
                "offset_frames": off,
                "duration_frames": frames,
                "src_in_sec": round(sa, 6),
                "src_out_sec": round(sb, 6),
                "playback_rate": round(rate, 4),
            }
        )
    return result


def plan_timeline(
    beat_manifest: dict[str, Any],
    clip_paths: list[Path],
    mode: str = "hard_cut",
    fps_arg: str = "auto",
    width: int | None = None,
    height: int | None = None,
    min_gap: float = 0.20,
    velocity_preset: str = "punchy",
    velocity_depth: float | None = None,
    avg_speed: float | None = None,
    order: str = "round_robin",
    seed: int = 42,
    continuous: bool = False,
    beat_flash: bool = False,
) -> dict[str, Any]:
    """Construct a frame-exact timeline plan with zero cumulative drift."""
    if mode not in {"hard_cut", "velocity"}:
        raise ValueError(f"Unsupported edit mode: {mode}")
    if velocity_preset not in VELOCITY_PRESETS:
        raise ValueError(f"Unknown velocity preset: {velocity_preset}")

    resolved_paths = resolve_clip_paths(clip_paths)
    clips_meta = [probe_video_clip(p) for p in resolved_paths]

    if fps_arg == "auto":
        fps, fps_str = clips_meta[0]["fps"], clips_meta[0]["fps_str"]
    else:
        fps, fps_str = parse_fps(fps_arg)

    out_width = width if width is not None else clips_meta[0]["width"]
    out_height = height if height is not None else clips_meta[0]["height"]
    # H.264 yuv420p requires even dimensions.
    out_width += out_width % 2
    out_height += out_height % 2

    duration_sec = float(beat_manifest["duration_sec"])
    total_frames = max(1, int(round(duration_sec * fps)))
    exact_duration_sec = total_frames / fps
    min_seg_frames = max(2, int(round(min_gap * fps)))

    # Quantize every beat directly to an integer output frame to eliminate drift.
    raw_beats = beat_manifest.get("beats") or []
    cut_frames: list[int] = [0]
    cut_beats: list[dict[str, Any] | None] = [None]

    for b in raw_beats:
        t = float(b["time_sec"])
        f = int(round(t * fps))
        if f < min_seg_frames:
            # Beat near t=0 annotates the opening segment rather than creating a micro-cut.
            if cut_beats[0] is None:
                cut_beats[0] = b
            continue
        if total_frames - f < min_seg_frames:
            continue
        if f - cut_frames[-1] >= min_seg_frames:
            cut_frames.append(f)
            cut_beats.append(b)

    preset_cfg = VELOCITY_PRESETS[velocity_preset]
    depth = preset_cfg["depth"] if velocity_depth is None else float(velocity_depth)
    if not (0.0 <= depth <= 0.88):
        raise ValueError(f"velocity_depth must be between 0.0 and 0.88 (got {depth})")
    base_avg_speed = preset_cfg["avg_speed"] if avg_speed is None else float(avg_speed)
    if base_avg_speed <= 0.05:
        raise ValueError(f"avg_speed must be > 0.05 (got {base_avg_speed})")

    n_clips = len(clips_meta)
    clip_indices = list(range(n_clips))
    rng = random.Random(seed)
    if order == "shuffle" and n_clips > 1:
        rng.shuffle(clip_indices)

    # Track per-clip read cursors so repeated uses advance cleanly across the source footage.
    clip_cursors: list[float] = [0.0 for _ in range(n_clips)]
    single_clip_mode = n_clips == 1
    safety_tail = 0.08
    n_segments = len(cut_frames)

    segments: list[dict[str, Any]] = []
    for seg_idx in range(n_segments):
        start_frame = cut_frames[seg_idx]
        end_frame = cut_frames[seg_idx + 1] if seg_idx + 1 < n_segments else total_frames
        seg_frames = end_frame - start_frame
        seg_out_sec = seg_frames / fps

        beat_info = cut_beats[seg_idx]
        beat_time = float(beat_info["time_sec"]) if beat_info else (start_frame / fps)
        beat_strength = float(beat_info["strength"]) if beat_info else 0.5
        is_downbeat = bool(beat_info["is_downbeat"]) if beat_info else (seg_idx == 0)

        if single_clip_mode:
            clip_id = 0
        elif order == "energy_sorted":
            # Map stronger beats to later clips in the input list while avoiding consecutive repeats.
            target_pos = min(n_clips - 1, int(beat_strength * n_clips))
            clip_id = clip_indices[target_pos]
            if seg_idx > 0 and clip_id == segments[-1]["clip_index"]:
                clip_id = clip_indices[(target_pos + 1) % n_clips]
        else:
            clip_id = clip_indices[seg_idx % n_clips]

        clip = clips_meta[clip_id]
        usable_dur = max(0.05, clip["duration_sec"] - safety_tail)

        seg_depth = depth if mode == "velocity" else 0.0
        seg_avg_speed = base_avg_speed if mode == "velocity" else 1.0
        needed_src_sec = seg_out_sec * seg_avg_speed

        # Clamp source speed down if a clip is shorter than needed_src_sec.
        if needed_src_sec > usable_dur:
            seg_avg_speed = usable_dur / max(1e-9, seg_out_sec)
            needed_src_sec = usable_dur

        if single_clip_mode and not continuous and n_segments > 1:
            # Partition a single clip into evenly spaced chapter jumps so every beat visibly cuts.
            max_start = max(0.0, usable_dur - needed_src_sec)
            if max_start > 0.05:
                # Cycle across distinct temporal slots with golden-ratio offset to guarantee jump contrast.
                slot_frac = ((seg_idx * 0.61803398875) % 1.0)
                src_in = slot_frac * max_start
            else:
                src_in = 0.0
        else:
            cursor = clip_cursors[clip_id]
            if cursor + needed_src_sec > usable_dur:
                cursor = 0.0
            src_in = cursor
            clip_cursors[clip_id] = src_in + needed_src_sec

        src_out = src_in + needed_src_sec

        seg_entry: dict[str, Any] = {
            "index": seg_idx,
            "start_frame": start_frame,
            "end_frame": end_frame,
            "duration_frames": seg_frames,
            "start_sec": round(start_frame / fps, 6),
            "end_sec": round(end_frame / fps, 6),
            "duration_sec": round(seg_out_sec, 6),
            "beat_time_sec": round(beat_time, 6),
            "quantization_error_ms": round(((start_frame / fps) - beat_time) * 1000.0, 3),
            "beat_strength": round(beat_strength, 4),
            "is_downbeat": is_downbeat,
            "clip_index": clip_id,
            "clip_path": clip["path"],
            "src_in_sec": round(src_in, 6),
            "src_out_sec": round(src_out, 6),
            "src_duration_sec": round(needed_src_sec, 6),
            "mode": mode,
            "velocity": {
                "curve": "raised_cosine" if mode == "velocity" else "linear",
                "depth": round(seg_depth, 4),
                "avg_speed": round(seg_avg_speed, 4),
                "peak_speed": round(seg_avg_speed / max(1e-6, 1.0 - seg_depth), 4),
                "min_speed": round(seg_avg_speed / (1.0 + seg_depth), 4),
                "subphases": build_velocity_subphases(
                    duration_frames=seg_frames,
                    fps=fps,
                    src_in_sec=src_in,
                    src_duration_sec=needed_src_sec,
                    depth=seg_depth,
                ),
            },
        }
        segments.append(seg_entry)

    return {
        "schema_version": "1.0",
        "mode": mode,
        "beat_flash": beat_flash,
        "audio_path": beat_manifest["audio_path"],
        "audio_offset_sec": float(beat_manifest.get("source_offset_sec", 0.0)),
        "tempo_bpm": float(beat_manifest.get("tempo_bpm", 0.0)),
        "fps": round(fps, 6),
        "fps_str": fps_str,
        "width": out_width,
        "height": out_height,
        "total_frames": total_frames,
        "duration_sec": round(exact_duration_sec, 6),
        "segment_count": len(segments),
        "clips": clips_meta,
        "segments": segments,
    }


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Plan a frame-quantized beat-sync timeline JSON from beats.json and source clips."
    )
    parser.add_argument("--beats", required=True, type=Path, help="Input beat manifest JSON from beat_detect.py.")
    parser.add_argument(
        "--clips",
        required=True,
        nargs="+",
        type=Path,
        help="One or more video files or directories containing clips.",
    )
    parser.add_argument("--out", required=True, type=Path, help="Output timeline plan JSON path.")
    parser.add_argument("--mode", choices=["hard_cut", "velocity"], default="hard_cut", help="Editing style.")
    parser.add_argument("--fps", default="auto", help="Target CFR fps (e.g. 30, 60, 30000/1001, or 'auto').")
    parser.add_argument("--width", type=int, default=None, help="Output width in pixels (default: first clip).")
    parser.add_argument("--height", type=int, default=None, help="Output height in pixels (default: first clip).")
    parser.add_argument("--min-gap", type=float, default=0.20, help="Minimum segment duration in seconds.")
    parser.add_argument(
        "--velocity-preset",
        choices=sorted(VELOCITY_PRESETS.keys()),
        default="punchy",
        help="Velocity speed-ramp preset (default: punchy).",
    )
    parser.add_argument("--velocity-depth", type=float, default=None, help="Override curve depth A (0.0..0.88).")
    parser.add_argument("--avg-speed", type=float, default=None, help="Override average source speed multiplier.")
    parser.add_argument(
        "--order",
        choices=["round_robin", "shuffle", "energy_sorted"],
        default="round_robin",
        help="Clip selection strategy across beats.",
    )
    parser.add_argument("--seed", type=int, default=42, help="Random seed for shuffle order.")
    parser.add_argument(
        "--continuous",
        action="store_true",
        help="Keep single-clip source playback continuous across beats instead of chapter-jumping.",
    )
    parser.add_argument(
        "--beat-flash",
        action="store_true",
        help="Tag timeline to apply subtle brightness flash on beat hits during render.",
    )
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    beat_manifest = json.loads(args.beats.read_text(encoding="utf-8"))
    timeline = plan_timeline(
        beat_manifest=beat_manifest,
        clip_paths=args.clips,
        mode=args.mode,
        fps_arg=args.fps,
        width=args.width,
        height=args.height,
        min_gap=args.min_gap,
        velocity_preset=args.velocity_preset,
        velocity_depth=args.velocity_depth,
        avg_speed=args.avg_speed,
        order=args.order,
        seed=args.seed,
        continuous=args.continuous,
        beat_flash=args.beat_flash,
    )
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(timeline, indent=2), encoding="utf-8")
    print(
        f"[timeline_planner] mode={timeline['mode']} segments={timeline['segment_count']} "
        f"frames={timeline['total_frames']}@{timeline['fps_str']}fps ({timeline['duration_sec']:.3f}s) -> {args.out}"
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
