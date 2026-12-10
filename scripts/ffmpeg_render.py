#!/usr/bin/env python3
"""Render a frame-quantized beat-sync timeline JSON to an MP4 video via FFmpeg."""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any

MAX_SINGLE_PASS_SEGMENTS = 48


def _build_segment_filter(
    input_idx: int,
    seg: dict[str, Any],
    width: int,
    height: int,
    fps_str: str,
    trim_in: float,
    trim_out: float,
    optical_flow: bool,
    beat_flash: bool,
) -> str:
    """Build the FFmpeg filter chain for one frame-locked timeline segment."""
    out_frames = int(seg["duration_frames"])
    out_dur = float(seg["duration_sec"])
    src_dur = max(1e-4, float(seg["src_duration_sec"]))
    vel = seg.get("velocity") or {}
    depth = float(vel.get("depth", 0.0))
    avg_speed = float(vel.get("avg_speed", 1.0))

    filters: list[str] = [
        f"trim=start={trim_in:.6f}:end={trim_out:.6f}",
        "setpts=PTS-STARTPTS",
        f"scale={width}:{height}:force_original_aspect_ratio=increase",
        f"crop={width}:{height}",
        "setsar=1",
        "format=yuv420p",
    ]

    # Switch to a 90 kHz timebase (settb rescales PTS internally) so speed ramps stay sub-ms accurate.
    if seg.get("mode") == "velocity" and depth > 1e-6:
        filters.append("settb=1/90000")
        x_expr = f"min(1\\,max(0\\,(PTS*TB)/{src_dur:.6f}))"
        pts_expr = (
            f"({out_dur:.6f}/TB)*({x_expr}-({depth:.6f}/(2*PI))*sin(2*PI*{x_expr}))"
        )
        filters.append(f"setpts='{pts_expr}'")
        if optical_flow:
            filters.append(f"minterpolate=fps={fps_str}:mi_mode=mci:mc_mode=aobmc:vsbmc=1")
    elif abs(avg_speed - 1.0) > 1e-4:
        filters.append(f"setpts=PTS/{avg_speed:.6f}")

    # Clone tail briefly before exact frame trim so rounding never drops the final frame.
    filters.append("tpad=stop_mode=clone:stop_duration=0.15")
    filters.append(f"fps={fps_str}:round=near")
    filters.append(f"trim=start_frame=0:end_frame={out_frames}")
    filters.append("setpts=PTS-STARTPTS")

    if beat_flash and seg["index"] > 0:
        peak = 0.25 if seg.get("is_downbeat") else 0.14
        filters.append(f"eq=brightness='if(lt(n\\,3)\\,{peak:.3f}*(1-n/3)\\,0)':eval=frame")

    out_label = f"v{seg['index']}"
    return f"[{input_idx}:v]" + ",".join(filters) + f"[{out_label}]"


def _run_ffmpeg(cmd: list[str]) -> None:
    proc = subprocess.run(cmd, capture_output=True, text=True)
    if proc.returncode != 0:
        tail = "\n".join(proc.stderr.strip().splitlines()[-25:])
        raise RuntimeError(f"FFmpeg render failed (exit {proc.returncode}):\n{tail}")


def _render_video_batch(
    segments: list[dict[str, Any]],
    width: int,
    height: int,
    fps_str: str,
    out_path: Path,
    optical_flow: bool,
    beat_flash: bool,
    crf: int,
    preset: str,
    audio_path: Path | None = None,
    audio_offset_sec: float = 0.0,
    exact_duration_sec: float = 0.0,
    audio_bitrate: str = "192k",
) -> None:
    """Render a batch of segments (optionally with muxed audio) in one FFmpeg invocation."""
    with tempfile.TemporaryDirectory(prefix="beat_sync_ff_") as tmp_dir:
        script_path = Path(tmp_dir) / "filtergraph.ffscript"
        cmd: list[str] = ["ffmpeg", "-hide_banner", "-loglevel", "error", "-y"]

        input_offset = 0
        if audio_path is not None:
            cmd.extend(["-i", str(audio_path)])
            input_offset = 1

        filter_lines: list[str] = []
        concat_labels: list[str] = []

        for local_idx, seg in enumerate(segments):
            src_in = float(seg["src_in_sec"])
            src_out = float(seg["src_out_sec"])
            # Pre-seek 0.5s early for fast demuxing, then frame-accurately trim inside the filtergraph.
            pre_seek = max(0.0, src_in - 0.5)
            read_dur = (src_out - pre_seek) + 0.5
            cmd.extend(["-ss", f"{pre_seek:.6f}", "-t", f"{read_dur:.6f}", "-i", seg["clip_path"]])

            trim_in = src_in - pre_seek
            trim_out = src_out - pre_seek
            filter_lines.append(
                _build_segment_filter(
                    input_idx=input_offset + local_idx,
                    seg=seg,
                    width=width,
                    height=height,
                    fps_str=fps_str,
                    trim_in=trim_in,
                    trim_out=trim_out,
                    optical_flow=optical_flow,
                    beat_flash=beat_flash,
                )
            )
            concat_labels.append(f"[v{seg['index']}]")

        concat_line = (
            "".join(concat_labels)
            + f"concat=n={len(segments)}:v=1:a=0,fps={fps_str}:round=near,format=yuv420p[vout]"
        )
        filter_lines.append(concat_line)

        if audio_path is not None:
            audio_line = (
                f"[0:a]atrim=start={audio_offset_sec:.6f}:duration={exact_duration_sec:.6f},"
                "asetpts=PTS-STARTPTS[aout]"
            )
            filter_lines.append(audio_line)

        script_path.write_text(";\n".join(filter_lines), encoding="utf-8")
        cmd.extend(["-filter_complex_script", str(script_path), "-map", "[vout]"])

        if audio_path is not None:
            cmd.extend(["-map", "[aout]"])
        else:
            cmd.append("-an")

        cmd.extend(
            [
                "-c:v",
                "libx264",
                "-preset",
                preset,
                "-crf",
                str(crf),
                "-pix_fmt",
                "yuv420p",
                "-r",
                fps_str,
                "-fps_mode",
                "cfr",
            ]
        )

        if audio_path is not None:
            cmd.extend(["-c:a", "aac", "-b:a", audio_bitrate, "-movflags", "+faststart"])

        cmd.append(str(out_path))
        _run_ffmpeg(cmd)


def render_timeline(
    timeline: dict[str, Any],
    out_path: Path,
    crf: int = 18,
    preset: str = "medium",
    audio_bitrate: str = "192k",
    optical_flow: bool = False,
    beat_flash: bool | None = None,
    batch_size: int = MAX_SINGLE_PASS_SEGMENTS,
) -> Path:
    """Render the full timeline JSON into an A/V-synced CFR MP4."""
    segments = timeline.get("segments") or []
    if not segments:
        raise ValueError("Timeline contains no segments.")

    width = int(timeline["width"])
    height = int(timeline["height"])
    fps_str = str(timeline["fps_str"])
    exact_dur = float(timeline["duration_sec"])
    audio_path = Path(timeline["audio_path"])
    audio_offset = float(timeline.get("audio_offset_sec", 0.0))
    use_flash = bool(timeline.get("beat_flash", False)) if beat_flash is None else beat_flash

    out_path.parent.mkdir(parents=True, exist_ok=True)

    if len(segments) <= batch_size:
        _render_video_batch(
            segments=segments,
            width=width,
            height=height,
            fps_str=fps_str,
            out_path=out_path,
            optical_flow=optical_flow,
            beat_flash=use_flash,
            crf=crf,
            preset=preset,
            audio_path=audio_path,
            audio_offset_sec=audio_offset,
            exact_duration_sec=exact_dur,
            audio_bitrate=audio_bitrate,
        )
        return out_path

    # Chunk long timelines to stay well below OS file-descriptor limits, then concat + mux audio once.
    with tempfile.TemporaryDirectory(prefix="beat_sync_chunks_") as tmp_dir:
        tmp_root = Path(tmp_dir)
        chunk_paths: list[Path] = []
        chunk_size = min(32, batch_size)

        for chunk_idx in range(0, len(segments), chunk_size):
            batch = segments[chunk_idx : chunk_idx + chunk_size]
            chunk_mp4 = tmp_root / f"chunk_{chunk_idx:04d}.mp4"
            _render_video_batch(
                segments=batch,
                width=width,
                height=height,
                fps_str=fps_str,
                out_path=chunk_mp4,
                optical_flow=optical_flow,
                beat_flash=use_flash,
                crf=max(12, crf - 4),
                preset="fast",
                audio_path=None,
            )
            chunk_paths.append(chunk_mp4)

        concat_list = tmp_root / "chunks.txt"
        lines = [f"file '{p.as_posix()}'" for p in chunk_paths]
        concat_list.write_text("\n".join(lines), encoding="utf-8")

        mux_cmd = [
            "ffmpeg",
            "-hide_banner",
            "-loglevel",
            "error",
            "-y",
            "-f",
            "concat",
            "-safe",
            "0",
            "-i",
            str(concat_list),
            "-i",
            str(audio_path),
            "-filter_complex",
            f"[1:a]atrim=start={audio_offset:.6f}:duration={exact_dur:.6f},asetpts=PTS-STARTPTS[aout]",
            "-map",
            "0:v",
            "-map",
            "[aout]",
            "-c:v",
            "libx264",
            "-preset",
            preset,
            "-crf",
            str(crf),
            "-pix_fmt",
            "yuv420p",
            "-r",
            fps_str,
            "-fps_mode",
            "cfr",
            "-c:a",
            "aac",
            "-b:a",
            audio_bitrate,
            "-movflags",
            "+faststart",
            str(out_path),
        ]
        _run_ffmpeg(mux_cmd)

    return out_path


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Render a beat-sync timeline JSON to MP4 using FFmpeg.")
    parser.add_argument("--timeline", required=True, type=Path, help="Timeline JSON from timeline_planner.py.")
    parser.add_argument("--out", required=True, type=Path, help="Output MP4 file path.")
    parser.add_argument("--crf", type=int, default=18, help="libx264 CRF quality (default: 18).")
    parser.add_argument("--preset", default="medium", help="libx264 encoder preset (default: medium).")
    parser.add_argument("--audio-bitrate", default="192k", help="AAC audio bitrate (default: 192k).")
    parser.add_argument(
        "--optical-flow",
        action="store_true",
        help="Enable minterpolate optical-flow smoothing on velocity slow-mo segments (slower).",
    )
    parser.add_argument(
        "--beat-flash",
        action="store_true",
        default=None,
        help="Force beat-hit brightness flash regardless of timeline flag.",
    )
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    timeline = json.loads(args.timeline.read_text(encoding="utf-8"))
    out = render_timeline(
        timeline=timeline,
        out_path=args.out,
        crf=args.crf,
        preset=args.preset,
        audio_bitrate=args.audio_bitrate,
        optical_flow=args.optical_flow,
        beat_flash=args.beat_flash,
    )
    size_kb = out.stat().st_size / 1024.0
    print(f"[ffmpeg_render] rendered {out} ({size_kb:.1f} KB, {timeline['total_frames']} frames @ {timeline['fps_str']}fps)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
