#!/usr/bin/env python3
"""Unified end-to-end CLI for Auto Beat-Sync & Velocity Cutter."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

# Support both `python scripts/beat_sync.py` and `python -m scripts.beat_sync`.
SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR.parent) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR.parent))

from scripts.beat_detect import detect_beats
from scripts.export_ae import export_ae
from scripts.export_remotion import export_remotion
from scripts.ffmpeg_render import render_timeline
from scripts.timeline_planner import VELOCITY_PRESETS, plan_timeline
from scripts.verify_sync import verify_output


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Detect musical beats and render/export a beat-synced hard-cut or velocity video."
    )
    parser.add_argument("--audio", required=True, type=Path, help="Input audio or video file for beat tracking.")
    parser.add_argument(
        "--clips",
        required=True,
        nargs="+",
        type=Path,
        help="One or more video clips or directories containing source clips.",
    )
    parser.add_argument(
        "--out",
        type=Path,
        default=None,
        help="Output MP4 path (required unless --skip-render is set).",
    )
    parser.add_argument(
        "--work-dir",
        type=Path,
        default=None,
        help="Directory for intermediate beats.json and timeline.json (default: alongside --out).",
    )
    parser.add_argument("--mode", choices=["hard_cut", "velocity"], default="hard_cut", help="Editing mode.")
    parser.add_argument(
        "--detect-mode",
        choices=["beats", "onsets", "hybrid"],
        default="beats",
        help="Audio analysis mode (default: beats).",
    )
    parser.add_argument("--start", type=float, default=0.0, help="Audio start time in seconds.")
    parser.add_argument("--end", type=float, default=None, help="Audio end time in seconds.")
    parser.add_argument("--every-n-beats", type=int, default=1, help="Cut on every Nth beat (default: 1).")
    parser.add_argument("--min-gap", type=float, default=0.20, help="Minimum interval between cuts in seconds.")
    parser.add_argument("--no-percussive", action="store_true", help="Disable HPSS percussive separation.")
    parser.add_argument("--fps", default="auto", help="Output CFR frame rate (e.g. 30, 60, 30000/1001, auto).")
    parser.add_argument("--width", type=int, default=None, help="Output width in pixels.")
    parser.add_argument("--height", type=int, default=None, help="Output height in pixels.")
    parser.add_argument(
        "--velocity-preset",
        choices=sorted(VELOCITY_PRESETS.keys()),
        default="punchy",
        help="Velocity speed-ramp preset (default: punchy).",
    )
    parser.add_argument("--velocity-depth", type=float, default=None, help="Override velocity depth A (0.0..0.88).")
    parser.add_argument("--avg-speed", type=float, default=None, help="Override average source speed multiplier.")
    parser.add_argument(
        "--order",
        choices=["round_robin", "shuffle", "energy_sorted"],
        default="round_robin",
        help="Clip assignment strategy across beats.",
    )
    parser.add_argument("--seed", type=int, default=42, help="Random seed for shuffle order.")
    parser.add_argument("--continuous", action="store_true", help="Keep single-clip playback continuous.")
    parser.add_argument("--beat-flash", action="store_true", help="Add subtle brightness flash on beat hits.")
    parser.add_argument("--optical-flow", action="store_true", help="Enable minterpolate smoothing in velocity mode.")
    parser.add_argument("--crf", type=int, default=18, help="libx264 CRF quality (default: 18).")
    parser.add_argument("--preset", default="medium", help="libx264 preset (default: medium).")
    parser.add_argument("--remotion-dir", type=Path, default=None, help="Export Remotion TSX + JSON to this dir.")
    parser.add_argument("--ae-jsx", type=Path, default=None, help="Export After Effects ExtendScript to this .jsx.")
    parser.add_argument("--skip-render", action="store_true", help="Only detect, plan, and export timelines.")
    parser.add_argument("--verify", action="store_true", help="Run ffprobe + sync verification after render.")
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    if not args.skip_render and args.out is None:
        raise SystemExit("Error: --out is required unless --skip-render is specified.")

    work_dir = args.work_dir
    if work_dir is None:
        if args.out is not None:
            work_dir = args.out.parent
        elif args.remotion_dir is not None:
            work_dir = args.remotion_dir
        elif args.ae_jsx is not None:
            work_dir = args.ae_jsx.parent
        else:
            work_dir = Path(".")
    work_dir.mkdir(parents=True, exist_ok=True)

    beats_path = work_dir / "beats.json"
    timeline_path = work_dir / "timeline.json"

    manifest = detect_beats(
        audio_path=args.audio,
        mode=args.detect_mode,
        start=args.start,
        end=args.end,
        use_percussive=not args.no_percussive,
        min_gap=args.min_gap,
        every_n_beats=args.every_n_beats,
    )
    beats_path.write_text(json.dumps(manifest, indent=2), encoding="utf-8")
    print(
        f"[beat_sync] detected {manifest['beat_count']} beats @ {manifest['tempo_bpm']:.2f} BPM "
        f"({manifest['duration_sec']:.3f}s) -> {beats_path}"
    )

    timeline = plan_timeline(
        beat_manifest=manifest,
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
    timeline_path.write_text(json.dumps(timeline, indent=2), encoding="utf-8")
    print(
        f"[beat_sync] planned {timeline['segment_count']} segments "
        f"({timeline['total_frames']} frames @ {timeline['fps_str']}fps) -> {timeline_path}"
    )

    if args.remotion_dir is not None:
        data_p, comp_p = export_remotion(timeline, args.remotion_dir)
        print(f"[beat_sync] exported Remotion -> {comp_p} & {data_p}")

    if args.ae_jsx is not None:
        jsx_p = export_ae(timeline, args.ae_jsx)
        print(f"[beat_sync] exported After Effects JSX -> {jsx_p}")

    if not args.skip_render and args.out is not None:
        out_p = render_timeline(
            timeline=timeline,
            out_path=args.out,
            crf=args.crf,
            preset=args.preset,
            optical_flow=args.optical_flow,
            beat_flash=args.beat_flash,
        )
        print(f"[beat_sync] rendered MP4 -> {out_p} ({out_p.stat().st_size / 1024.0:.1f} KB)")

        if args.verify:
            report = verify_output(
                video_path=out_p,
                timeline=timeline,
                check_visual_cuts=True,
                check_velocity_curve=(args.mode == "velocity"),
            )
            print(f"[beat_sync] verification passed={report['passed']}")
            if not report["passed"]:
                for fail in report["failures"]:
                    print(f"[beat_sync] FAIL: {fail}", file=sys.stderr)
                return 1

    return 0


if __name__ == "__main__":
    sys.exit(main())
