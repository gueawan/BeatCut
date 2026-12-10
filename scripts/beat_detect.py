#!/usr/bin/env python3
"""Real audio beat and onset detector powered by librosa."""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any

import librosa
import numpy as np


def _decode_via_ffmpeg(audio_path: Path, sr: int, start: float, duration: float | None) -> np.ndarray:
    """Decode any FFmpeg-supported media container to mono float32 samples."""
    with tempfile.TemporaryDirectory(prefix="beat_sync_decode_") as tmp_dir:
        wav_path = Path(tmp_dir) / "decoded.wav"
        cmd = ["ffmpeg", "-hide_banner", "-loglevel", "error", "-y"]
        if start > 0:
            cmd.extend(["-ss", f"{start:.6f}"])
        cmd.extend(["-i", str(audio_path)])
        if duration is not None and duration > 0:
            cmd.extend(["-t", f"{duration:.6f}"])
        cmd.extend(["-vn", "-ac", "1", "-ar", str(sr), "-c:a", "pcm_f32le", str(wav_path)])
        proc = subprocess.run(cmd, capture_output=True, text=True)
        if proc.returncode != 0:
            raise RuntimeError(f"FFmpeg audio decode failed: {proc.stderr.strip()}")
        y, _ = librosa.load(str(wav_path), sr=sr, mono=True)
        return y


def load_audio_mono(
    audio_path: Path,
    sr: int = 22050,
    start: float = 0.0,
    end: float | None = None,
) -> tuple[np.ndarray, float]:
    """Load mono audio array and return (samples, duration_sec)."""
    if not audio_path.exists():
        raise FileNotFoundError(f"Audio file not found: {audio_path}")

    duration: float | None = None
    if end is not None:
        if end <= start:
            raise ValueError(f"--end ({end}) must be greater than --start ({start})")
        duration = end - start

    # Direct soundfile/librosa load handles WAV/FLAC/OGG fast; fall back to FFmpeg for MP4/M4A/AAC.
    try:
        y, _ = librosa.load(
            str(audio_path),
            sr=sr,
            mono=True,
            offset=max(0.0, start),
            duration=duration,
        )
    except Exception:
        y = _decode_via_ffmpeg(audio_path, sr=sr, start=max(0.0, start), duration=duration)

    if y.size == 0:
        raise ValueError(f"Decoded audio is empty for {audio_path}")

    return y.astype(np.float32, copy=False), float(len(y) / sr)


def _compute_onset_envelope(
    y: np.ndarray,
    sr: int,
    hop_length: int,
    use_percussive: bool,
) -> np.ndarray:
    """Compute onset strength envelope, isolating percussive transients when present."""
    target = y
    if use_percussive:
        _, y_perc = librosa.effects.hpss(y)
        full_rms = float(np.sqrt(np.mean(y ** 2))) + 1e-12
        perc_rms = float(np.sqrt(np.mean(y_perc ** 2)))
        # Fall back to full signal on pure melodic or tonal tracks with minimal percussive energy.
        if perc_rms / full_rms >= 0.02:
            target = y_perc

    env = librosa.onset.onset_strength(y=target, sr=sr, hop_length=hop_length, aggregate=np.median)
    return env


def _parabolic_peak_frame(env: np.ndarray, idx: int) -> float:
    """Sub-hop parabolic refinement around a local peak index."""
    if idx <= 0 or idx >= len(env) - 1:
        return float(idx)
    left, center, right = float(env[idx - 1]), float(env[idx]), float(env[idx + 1])
    denom = left - 2.0 * center + right
    if abs(denom) < 1e-12 or center < left or center < right:
        return float(idx)
    delta = 0.5 * (left - right) / denom
    delta = max(-0.5, min(0.5, delta))
    return float(idx) + delta


def _snap_to_onset_peak(
    beat_frames: np.ndarray,
    onset_env: np.ndarray,
    sr: int,
    hop_length: int,
    snap_ms: float,
) -> np.ndarray:
    """Snap DP-tracked beat frames onto the nearest local transient peak within snap_ms."""
    if beat_frames.size == 0:
        return np.array([], dtype=np.float64)

    max_val = float(np.max(onset_env)) if onset_env.size else 1.0
    norm_env = onset_env / max_val if max_val > 1e-12 else onset_env
    radius = max(0, int(round((snap_ms / 1000.0) * sr / hop_length)))
    n_frames = len(onset_env)

    snapped_times: list[float] = []
    for bf in beat_frames:
        idx = int(bf)
        if radius > 0 and n_frames > 0:
            lo = max(0, idx - radius)
            hi = min(n_frames - 1, idx + radius)
            window = norm_env[lo : hi + 1]
            local_offset = int(np.argmax(window))
            peak_idx = lo + local_offset
            if norm_env[peak_idx] >= 0.15:
                refined = _parabolic_peak_frame(onset_env, peak_idx)
                snapped_times.append(float(refined * hop_length / sr))
                continue
        snapped_times.append(float(idx * hop_length / sr))

    return np.asarray(snapped_times, dtype=np.float64)


def _enforce_min_gap(
    times: np.ndarray,
    strengths: np.ndarray,
    min_gap: float,
) -> tuple[np.ndarray, np.ndarray]:
    """Drop weaker events when two detections fall closer than min_gap seconds."""
    if times.size <= 1 or min_gap <= 0:
        return times, strengths

    kept_t: list[float] = [float(times[0])]
    kept_s: list[float] = [float(strengths[0])]

    for t, s in zip(times[1:], strengths[1:]):
        if float(t) - kept_t[-1] >= min_gap:
            kept_t.append(float(t))
            kept_s.append(float(s))
        elif float(s) > kept_s[-1]:
            kept_t[-1] = float(t)
            kept_s[-1] = float(s)

    return np.asarray(kept_t, dtype=np.float64), np.asarray(kept_s, dtype=np.float64)


def _sample_strengths(times: np.ndarray, onset_env: np.ndarray, sr: int, hop_length: int) -> np.ndarray:
    """Sample normalized onset strength (0..1) at each timestamp."""
    if times.size == 0:
        return np.array([], dtype=np.float64)
    max_val = float(np.max(onset_env)) if onset_env.size else 1.0
    norm_env = onset_env / max_val if max_val > 1e-12 else np.zeros_like(onset_env)
    frames = np.clip(np.round(times * sr / hop_length).astype(int), 0, max(0, len(norm_env) - 1))
    return norm_env[frames].astype(np.float64)


def detect_beats(
    audio_path: Path,
    mode: str = "beats",
    sr: int = 22050,
    hop_length: int = 256,
    start: float = 0.0,
    end: float | None = None,
    use_percussive: bool = True,
    snap_ms: float = 35.0,
    min_gap: float = 0.20,
    every_n_beats: int = 1,
    beats_per_bar: int = 4,
    start_bpm: float = 120.0,
    tightness: float = 100.0,
    onset_delta: float = 0.07,
    hybrid_threshold: float = 0.72,
) -> dict[str, Any]:
    """Run real acoustic beat/onset detection and return a structured manifest dict."""
    if mode not in {"beats", "onsets", "hybrid"}:
        raise ValueError(f"Unsupported mode: {mode}. Choose from 'beats', 'onsets', 'hybrid'.")
    if every_n_beats < 1:
        raise ValueError("--every-n-beats must be >= 1")

    y, duration_sec = load_audio_mono(audio_path, sr=sr, start=start, end=end)
    onset_env = _compute_onset_envelope(y, sr=sr, hop_length=hop_length, use_percussive=use_percussive)

    tempo_raw, beat_frames = librosa.beat.beat_track(
        onset_envelope=onset_env,
        sr=sr,
        hop_length=hop_length,
        start_bpm=start_bpm,
        tightness=tightness,
        units="frames",
    )
    tempo_bpm = float(np.atleast_1d(tempo_raw)[0])

    if mode == "beats":
        times = _snap_to_onset_peak(beat_frames, onset_env, sr, hop_length, snap_ms=snap_ms)
    elif mode == "onsets":
        wait_frames = max(1, int(round(min_gap * sr / hop_length)))
        onset_frames = librosa.onset.onset_detect(
            onset_envelope=onset_env,
            sr=sr,
            hop_length=hop_length,
            wait=wait_frames,
            delta=onset_delta,
            backtrack=False,
            units="frames",
        )
        times = np.asarray(
            [_parabolic_peak_frame(onset_env, int(f)) * hop_length / sr for f in onset_frames],
            dtype=np.float64,
        )
    else:
        base_times = _snap_to_onset_peak(beat_frames, onset_env, sr, hop_length, snap_ms=snap_ms)
        wait_frames = max(1, int(round(min_gap * sr / hop_length)))
        onset_frames = librosa.onset.onset_detect(
            onset_envelope=onset_env,
            sr=sr,
            hop_length=hop_length,
            wait=wait_frames,
            delta=onset_delta,
            backtrack=False,
            units="frames",
        )
        onset_times = np.asarray(
            [_parabolic_peak_frame(onset_env, int(f)) * hop_length / sr for f in onset_frames],
            dtype=np.float64,
        )
        onset_strengths = _sample_strengths(onset_times, onset_env, sr, hop_length)
        merged = list(base_times)
        for ot, os_val in zip(onset_times, onset_strengths):
            if os_val >= hybrid_threshold:
                if not merged or min(abs(float(ot) - bt) for bt in merged) >= min_gap:
                    merged.append(float(ot))
        times = np.sort(np.asarray(merged, dtype=np.float64))

    times = times[(times >= 0.0) & (times < duration_sec)]
    times = np.sort(times)
    strengths = _sample_strengths(times, onset_env, sr, hop_length)
    times, strengths = _enforce_min_gap(times, strengths, min_gap=min_gap)

    if every_n_beats > 1 and times.size > 0:
        times = times[::every_n_beats]
        strengths = strengths[::every_n_beats]

    # Pick downbeat phase by highest mean onset strength across bar positions.
    downbeat_phase = 0
    if beats_per_bar > 1 and len(strengths) >= beats_per_bar:
        phase_scores = [
            float(np.mean(strengths[p::beats_per_bar])) if len(strengths[p::beats_per_bar]) else 0.0
            for p in range(beats_per_bar)
        ]
        downbeat_phase = int(np.argmax(phase_scores))

    beat_entries: list[dict[str, Any]] = []
    for idx, (t, s) in enumerate(zip(times, strengths)):
        next_t = float(times[idx + 1]) if idx + 1 < len(times) else duration_sec
        beat_entries.append(
            {
                "index": idx,
                "time_sec": round(float(t), 6),
                "strength": round(float(s), 4),
                "is_downbeat": bool(beats_per_bar > 0 and (idx % beats_per_bar == downbeat_phase)),
                "interval_sec": round(max(0.0, next_t - float(t)), 6),
            }
        )

    return {
        "schema_version": "1.0",
        "audio_path": str(audio_path.resolve()),
        "source_offset_sec": round(max(0.0, start), 6),
        "duration_sec": round(duration_sec, 6),
        "sample_rate": sr,
        "hop_length": hop_length,
        "mode": mode,
        "percussive_hpss": use_percussive,
        "tempo_bpm": round(tempo_bpm, 3),
        "beats_per_bar": beats_per_bar,
        "downbeat_phase": downbeat_phase,
        "beat_count": len(beat_entries),
        "beats": beat_entries,
    }


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Detect musical beats and onsets from an audio/video file using librosa."
    )
    parser.add_argument("--audio", required=True, type=Path, help="Input audio or video file.")
    parser.add_argument("--out", required=True, type=Path, help="Output beat manifest JSON path.")
    parser.add_argument(
        "--mode",
        choices=["beats", "onsets", "hybrid"],
        default="beats",
        help="Detection mode: DP beat tracker, transient onsets, or hybrid (default: beats).",
    )
    parser.add_argument("--sr", type=int, default=22050, help="Analysis sample rate in Hz (default: 22050).")
    parser.add_argument("--hop-length", type=int, default=256, help="STFT hop length in samples (default: 256).")
    parser.add_argument("--start", type=float, default=0.0, help="Start offset in seconds.")
    parser.add_argument("--end", type=float, default=None, help="End timestamp in seconds.")
    parser.add_argument(
        "--no-percussive",
        action="store_true",
        help="Disable HPSS percussive separation and analyze full audio mix.",
    )
    parser.add_argument(
        "--snap-ms",
        type=float,
        default=35.0,
        help="Snap DP beat estimates to local onset peak within +/- milliseconds (default: 35).",
    )
    parser.add_argument(
        "--min-gap",
        type=float,
        default=0.20,
        help="Minimum spacing between kept beat events in seconds (default: 0.20).",
    )
    parser.add_argument(
        "--every-n-beats",
        type=int,
        default=1,
        help="Keep every Nth detected beat (e.g. 2 for half-time, 4 for bars).",
    )
    parser.add_argument("--beats-per-bar", type=int, default=4, help="Beats per bar for downbeat tagging.")
    parser.add_argument("--start-bpm", type=float, default=120.0, help="Initial tempo prior in BPM.")
    parser.add_argument("--tightness", type=float, default=100.0, help="librosa beat_track tightness.")
    parser.add_argument("--onset-delta", type=float, default=0.07, help="Onset peak threshold delta.")
    parser.add_argument(
        "--hybrid-threshold",
        type=float,
        default=0.72,
        help="Normalized onset strength (0..1) required to inject off-beat hits in hybrid mode.",
    )
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    manifest = detect_beats(
        audio_path=args.audio,
        mode=args.mode,
        sr=args.sr,
        hop_length=args.hop_length,
        start=args.start,
        end=args.end,
        use_percussive=not args.no_percussive,
        snap_ms=args.snap_ms,
        min_gap=args.min_gap,
        every_n_beats=args.every_n_beats,
        beats_per_bar=args.beats_per_bar,
        start_bpm=args.start_bpm,
        tightness=args.tightness,
        onset_delta=args.onset_delta,
        hybrid_threshold=args.hybrid_threshold,
    )
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(manifest, indent=2), encoding="utf-8")
    print(
        f"[beat_detect] mode={manifest['mode']} bpm={manifest['tempo_bpm']:.2f} "
        f"beats={manifest['beat_count']} duration={manifest['duration_sec']:.3f}s -> {args.out}"
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
