#!/usr/bin/env python3
"""Programmatically verify rendered MP4 integrity, A/V sync, beat-cut alignment, and velocity curves."""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
from fractions import Fraction
from pathlib import Path
from typing import Any

import numpy as np


def probe_media(video_path: Path) -> dict[str, Any]:
    """Run ffprobe and return structured video, audio, and container metadata."""
    if not video_path.exists():
        raise FileNotFoundError(f"Output video not found: {video_path}")
    file_size = video_path.stat().st_size
    if file_size <= 0:
        raise ValueError(f"Output video is empty (0 bytes): {video_path}")

    cmd = [
        "ffprobe",
        "-v",
        "error",
        "-show_format",
        "-show_streams",
        "-of",
        "json",
        str(video_path),
    ]
    proc = subprocess.run(cmd, capture_output=True, text=True)
    if proc.returncode != 0:
        raise RuntimeError(f"ffprobe failed on {video_path}: {proc.stderr.strip()}")

    raw = json.loads(proc.stdout)
    streams = raw.get("streams") or []
    v_stream = next((s for s in streams if s.get("codec_type") == "video"), None)
    a_stream = next((s for s in streams if s.get("codec_type") == "audio"), None)
    if v_stream is None:
        raise ValueError(f"No video stream in {video_path}")
    if a_stream is None:
        raise ValueError(f"No audio stream in {video_path}")

    avg_fps_str = v_stream.get("avg_frame_rate") or v_stream.get("r_frame_rate") or "0/1"
    actual_fps = float(Fraction(avg_fps_str))
    v_dur = float(v_stream.get("duration") or raw["format"]["duration"])
    a_dur = float(a_stream.get("duration") or raw["format"]["duration"])
    nb_frames = int(v_stream["nb_frames"]) if v_stream.get("nb_frames") else int(round(v_dur * actual_fps))

    return {
        "file_path": str(video_path.resolve()),
        "file_size_bytes": file_size,
        "video": {
            "codec": v_stream.get("codec_name"),
            "width": int(v_stream["width"]),
            "height": int(v_stream["height"]),
            "fps": round(actual_fps, 6),
            "avg_frame_rate": avg_fps_str,
            "nb_frames": nb_frames,
            "duration_sec": round(v_dur, 6),
        },
        "audio": {
            "codec": a_stream.get("codec_name"),
            "sample_rate": int(a_stream.get("sample_rate", 0)),
            "channels": int(a_stream.get("channels", 0)),
            "duration_sec": round(a_dur, 6),
        },
        "av_duration_diff_sec": round(abs(v_dur - a_dur), 6),
    }


def extract_frame_diffs(video_path: Path, sample_w: int = 96, sample_h: int = 54) -> np.ndarray:
    """Decode video to compact RGB frames and return per-frame mean L1 delta array."""
    cmd = [
        "ffmpeg",
        "-hide_banner",
        "-loglevel",
        "error",
        "-i",
        str(video_path),
        "-vf",
        f"scale={sample_w}:{sample_h}",
        "-f",
        "rawvideo",
        "-pix_fmt",
        "rgb24",
        "-",
    ]
    proc = subprocess.run(cmd, capture_output=True)
    if proc.returncode != 0:
        raise RuntimeError(f"FFmpeg frame decode failed: {proc.stderr.decode('utf-8', errors='replace')}")

    frame_bytes = sample_w * sample_h * 3
    raw = proc.stdout
    n_frames = len(raw) // frame_bytes
    if n_frames < 2:
        return np.zeros((max(1, n_frames),), dtype=np.float32)

    frames = np.frombuffer(raw[: n_frames * frame_bytes], dtype=np.uint8).reshape(
        (n_frames, sample_h, sample_w, 3)
    )
    diffs = np.zeros((n_frames,), dtype=np.float32)
    # Use float32 subtraction to avoid uint8 wrap-around.
    deltas = np.abs(frames[1:].astype(np.float32) - frames[:-1].astype(np.float32))
    diffs[1:] = np.mean(deltas, axis=(1, 2, 3))
    return diffs


def detect_visual_cut_frames(diffs: np.ndarray, threshold: float | None = None) -> list[int]:
    """Identify frame indices where a visual scene cut occurs."""
    if diffs.size < 3:
        return []
    cut_frames: list[int] = []
    n = len(diffs)
    for f in range(1, n):
        # Compare against local neighboring frames so fast camera/bar motion does not mask real cuts.
        neighbors = [float(diffs[k]) for k in (f - 2, f - 1, f + 1, f + 2) if 1 <= k < n]
        local_base = float(np.median(neighbors)) if neighbors else 0.0
        cut_thresh = threshold if threshold is not None else max(12.0, local_base * 2.5)
        if diffs[f] >= cut_thresh:
            prev_val = float(diffs[f - 1]) if f > 1 else 0.0
            next_val = float(diffs[f + 1]) if f + 1 < n else 0.0
            if diffs[f] >= prev_val and diffs[f] > next_val * 1.2:
                cut_frames.append(f)
    return cut_frames


def verify_output(
    video_path: Path,
    timeline: dict[str, Any] | None = None,
    av_tolerance_sec: float = 0.06,
    cut_frame_tolerance: int = 1,
    cut_threshold: float | None = None,
    check_visual_cuts: bool = True,
    check_velocity_curve: bool = False,
) -> dict[str, Any]:
    """Run all ffprobe and visual alignment checks and return a verification report."""
    probe = probe_media(video_path)
    failures: list[str] = []

    if probe["av_duration_diff_sec"] > av_tolerance_sec:
        failures.append(
            f"A/V duration mismatch {probe['av_duration_diff_sec']:.4f}s exceeds tolerance {av_tolerance_sec:.4f}s"
        )

    v_meta = probe["video"]
    fps = float(v_meta["fps"])
    cut_report: dict[str, Any] | None = None
    velocity_report: dict[str, Any] | None = None

    if timeline is not None:
        exp_fps = float(timeline["fps"])
        exp_frames = int(timeline["total_frames"])
        exp_dur = float(timeline["duration_sec"])

        if abs(fps - exp_fps) > 0.05:
            failures.append(f"FPS mismatch: actual={fps:.3f}, expected={exp_fps:.3f}")
        if abs(v_meta["nb_frames"] - exp_frames) > 1:
            failures.append(f"Frame count mismatch: actual={v_meta['nb_frames']}, expected={exp_frames}")
        if abs(v_meta["duration_sec"] - exp_dur) > max(0.05, 1.5 / exp_fps):
            failures.append(
                f"Video duration mismatch: actual={v_meta['duration_sec']:.4f}s, expected={exp_dur:.4f}s"
            )

        segments = timeline.get("segments") or []
        if check_visual_cuts or check_velocity_curve:
            diffs = extract_frame_diffs(video_path)

            if check_visual_cuts and len(segments) > 1:
                detected_cuts = detect_visual_cut_frames(diffs, threshold=cut_threshold)
                expected_interior = [seg for seg in segments if int(seg["index"]) > 0]
                matched = 0
                frame_errors: list[int] = []
                beat_errors_ms: list[float] = []
                per_cut: list[dict[str, Any]] = []

                for seg in expected_interior:
                    exp_f = int(seg["start_frame"])
                    beat_t = float(seg["beat_time_sec"])
                    nearest = min(detected_cuts, key=lambda c: abs(c - exp_f)) if detected_cuts else None
                    err_f = abs(nearest - exp_f) if nearest is not None else 999999
                    is_match = nearest is not None and err_f <= cut_frame_tolerance
                    err_ms = abs((nearest / fps) - beat_t) * 1000.0 if nearest is not None else 999999.0

                    if is_match:
                        matched += 1
                        frame_errors.append(err_f)
                        beat_errors_ms.append(err_ms)

                    per_cut.append(
                        {
                            "segment_index": int(seg["index"]),
                            "expected_frame": exp_f,
                            "detected_frame": nearest if is_match else None,
                            "frame_error": err_f if is_match else None,
                            "beat_time_sec": beat_t,
                            "beat_error_ms": round(err_ms, 2) if is_match else None,
                            "matched": is_match,
                        }
                    )

                max_frame_err = max(frame_errors) if frame_errors else None
                max_beat_ms = round(max(beat_errors_ms), 2) if beat_errors_ms else None
                mean_beat_ms = round(float(np.mean(beat_errors_ms)), 2) if beat_errors_ms else None

                cut_report = {
                    "expected_cuts": len(expected_interior),
                    "detected_visual_cuts": len(detected_cuts),
                    "matched_cuts": matched,
                    "max_frame_error": max_frame_err,
                    "max_beat_error_ms": max_beat_ms,
                    "mean_beat_error_ms": mean_beat_ms,
                    "details": per_cut,
                }
                if matched < len(expected_interior):
                    failures.append(
                        f"Only {matched}/{len(expected_interior)} beat cuts matched visually within +/-{cut_frame_tolerance} frame(s)"
                    )

            if check_velocity_curve and timeline.get("mode") == "velocity":
                impact_deltas: list[float] = []
                slowmo_deltas: list[float] = []
                for seg in segments:
                    sf = int(seg["start_frame"])
                    nf = int(seg["duration_frames"])
                    if nf < 10 or sf + nf > len(diffs):
                        continue
                    # Skip frame sf (the cut frame) and compare intra-segment motion speed.
                    imp_lo = sf + 1
                    imp_hi = max(imp_lo + 1, sf + int(round(0.22 * nf)))
                    slow_lo = sf + int(round(0.38 * nf))
                    slow_hi = max(slow_lo + 1, sf + int(round(0.65 * nf)))
                    if imp_hi <= len(diffs) and slow_hi <= len(diffs):
                        impact_deltas.append(float(np.mean(diffs[imp_lo:imp_hi])))
                        slowmo_deltas.append(float(np.mean(diffs[slow_lo:slow_hi])))

                mean_imp = float(np.mean(impact_deltas)) if impact_deltas else 0.0
                mean_slow = float(np.mean(slowmo_deltas)) if slowmo_deltas else 0.0
                ratio = mean_imp / max(1e-6, mean_slow)
                velocity_report = {
                    "segments_measured": len(impact_deltas),
                    "mean_impact_motion": round(mean_imp, 4),
                    "mean_slowmo_motion": round(mean_slow, 4),
                    "impact_to_slowmo_ratio": round(ratio, 3),
                }
                if ratio < 1.25:
                    failures.append(
                        f"Velocity speed-ramp ratio too low: impact/slowmo={ratio:.3f} (expected >= 1.25)"
                    )

    return {
        "passed": len(failures) == 0,
        "failures": failures,
        "probe": probe,
        "cut_alignment": cut_report,
        "velocity_check": velocity_report,
    }


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Verify rendered beat-sync MP4 via ffprobe and frame-level cut alignment."
    )
    parser.add_argument("--video", required=True, type=Path, help="Rendered MP4 path to verify.")
    parser.add_argument("--timeline", type=Path, default=None, help="Timeline JSON for beat-alignment checks.")
    parser.add_argument("--av-tolerance", type=float, default=0.06, help="Max A/V duration delta in seconds.")
    parser.add_argument(
        "--cut-frame-tolerance",
        type=int,
        default=1,
        help="Allowed frame offset for visual cut detection (default: 1).",
    )
    parser.add_argument(
        "--cut-threshold",
        type=float,
        default=None,
        help="Override inter-frame L1 threshold for visual cut detection.",
    )
    parser.add_argument("--skip-visual-cuts", action="store_true", help="Skip frame-diff cut verification.")
    parser.add_argument(
        "--check-velocity",
        action="store_true",
        help="Verify that velocity impact frames exhibit faster motion than slow-mo frames.",
    )
    parser.add_argument("--json-out", type=Path, default=None, help="Optional path to write full report JSON.")
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    timeline = json.loads(args.timeline.read_text(encoding="utf-8")) if args.timeline else None
    report = verify_output(
        video_path=args.video,
        timeline=timeline,
        av_tolerance_sec=args.av_tolerance,
        cut_frame_tolerance=args.cut_frame_tolerance,
        cut_threshold=args.cut_threshold,
        check_visual_cuts=not args.skip_visual_cuts,
        check_velocity_curve=args.check_velocity,
    )
    if args.json_out:
        args.json_out.parent.mkdir(parents=True, exist_ok=True)
        args.json_out.write_text(json.dumps(report, indent=2), encoding="utf-8")

    probe = report["probe"]
    print(
        f"[verify_sync] passed={report['passed']} size={probe['file_size_bytes']}B "
        f"video={probe['video']['duration_sec']:.3f}s ({probe['video']['nb_frames']}f@{probe['video']['fps']}fps) "
        f"audio={probe['audio']['duration_sec']:.3f}s av_diff={probe['av_duration_diff_sec']:.4f}s"
    )
    if report["cut_alignment"]:
        ca = report["cut_alignment"]
        print(
            f"[verify_sync] cuts={ca['matched_cuts']}/{ca['expected_cuts']} "
            f"max_frame_err={ca['max_frame_error']} max_beat_err={ca['max_beat_error_ms']}ms "
            f"mean_beat_err={ca['mean_beat_error_ms']}ms"
        )
    if report["velocity_check"]:
        vc = report["velocity_check"]
        print(
            f"[verify_sync] velocity_ratio={vc['impact_to_slowmo_ratio']:.3f}x "
            f"(impact={vc['mean_impact_motion']}, slowmo={vc['mean_slowmo_motion']})"
        )
    if not report["passed"]:
        for f in report["failures"]:
            print(f"[verify_sync] FAIL: {f}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
