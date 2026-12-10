#!/usr/bin/env python3
"""Export a beat-sync timeline JSON into a Remotion composition + data module."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any


REMOTION_COMPONENT_TEMPLATE = """import React from "react";
import {
  AbsoluteFill,
  Audio,
  OffthreadVideo,
  Sequence,
  interpolate,
  spring,
  staticFile,
  useCurrentFrame,
  useVideoConfig,
} from "remotion";
import timelineData from "./beatTimeline.json";

export interface VelocitySubphase {
  phase: string;
  offsetFrames: number;
  durationFrames: number;
  srcInSec: number;
  srcOutSec: number;
  playbackRate: number;
}

export interface BeatSegment {
  index: number;
  startFrame: number;
  durationFrames: number;
  beatTimeSec: number;
  beatStrength: number;
  isDownbeat: boolean;
  clipName: string;
  clipPath: string;
  srcInSec: number;
  srcOutSec: number;
  mode: "hard_cut" | "velocity";
  velocityDepth: number;
  subphases: VelocitySubphase[];
}

export interface BeatTimeline {
  mode: "hard_cut" | "velocity";
  beatFlash: boolean;
  audioName: string;
  audioPath: string;
  audioOffsetSec: number;
  tempoBpm: number;
  fps: number;
  width: number;
  height: number;
  durationInFrames: number;
  segments: BeatSegment[];
}

const TIMELINE = timelineData as BeatTimeline;

export const BEAT_SYNC_COMPOSITION_CONFIG = {
  id: "BeatSyncEdit",
  fps: Math.round(TIMELINE.fps),
  width: TIMELINE.width,
  height: TIMELINE.height,
  durationInFrames: TIMELINE.durationInFrames,
} as const;

export interface BeatSyncCompositionProps {
  assetPrefix?: string;
  enableBeatPunch?: boolean;
  enableBeatFlash?: boolean;
}

const resolveMediaSrc = (name: string, prefix: string): string => {
  const cleanPrefix = prefix.replace(/^\\/+|\\/+$/g, "");
  return staticFile(cleanPrefix ? `${cleanPrefix}/${name}` : name);
};

const BeatSegmentLayer: React.FC<{
  segment: BeatSegment;
  assetPrefix: string;
  enableBeatPunch: boolean;
  enableBeatFlash: boolean;
}> = ({ segment, assetPrefix, enableBeatPunch, enableBeatFlash }) => {
  const frame = useCurrentFrame();
  const { fps } = useVideoConfig();

  const punchSpring =
    enableBeatPunch && segment.index > 0
      ? spring({
          frame,
          fps,
          config: { damping: 14, stiffness: 220, mass: 0.6 },
        })
      : 1;

  const punchAmount = segment.isDownbeat ? 0.05 : 0.025;
  const scale = 1 + (1 - punchSpring) * punchAmount;
  const flashOpacity =
    enableBeatFlash && segment.index > 0
      ? interpolate(frame, [0, 3], [segment.isDownbeat ? 0.28 : 0.14, 0], {
          extrapolateLeft: "clamp",
          extrapolateRight: "clamp",
        })
      : 0;

  const src = resolveMediaSrc(segment.clipName, assetPrefix);
  const useSubphases = segment.mode === "velocity" && segment.subphases.length > 1;

  return (
    <AbsoluteFill style={{ backgroundColor: "#000000", overflow: "hidden" }}>
      <AbsoluteFill style={{ transform: `scale(${scale.toFixed(4)})` }}>
        {useSubphases ? (
          segment.subphases.map((sub, subIdx) => (
            <Sequence
              key={`${segment.index}-${subIdx}`}
              from={sub.offsetFrames}
              durationInFrames={sub.durationFrames}
            >
              <OffthreadVideo
                src={src}
                muted
                startFrom={Math.max(0, Math.round(sub.srcInSec * fps))}
                playbackRate={sub.playbackRate}
                style={{ width: "100%", height: "100%", objectFit: "cover" }}
              />
            </Sequence>
          ))
        ) : (
          <OffthreadVideo
            src={src}
            muted
            startFrom={Math.max(0, Math.round(segment.srcInSec * fps))}
            playbackRate={
              segment.subphases[0] ? segment.subphases[0].playbackRate : 1
            }
            style={{ width: "100%", height: "100%", objectFit: "cover" }}
          />
        )}
      </AbsoluteFill>
      {flashOpacity > 0.001 ? (
        <AbsoluteFill
          style={{
            backgroundColor: "#ffffff",
            opacity: flashOpacity,
            pointerEvents: "none",
          }}
        />
      ) : null}
    </AbsoluteFill>
  );
};

export const BeatSyncComposition: React.FC<BeatSyncCompositionProps> = ({
  assetPrefix = "media",
  enableBeatPunch = false,
  enableBeatFlash = TIMELINE.beatFlash,
}) => {
  const { fps } = useVideoConfig();
  const audioSrc = resolveMediaSrc(TIMELINE.audioName, assetPrefix);

  return (
    <AbsoluteFill style={{ backgroundColor: "#000000" }}>
      <Audio
        src={audioSrc}
        startFrom={Math.max(0, Math.round(TIMELINE.audioOffsetSec * fps))}
      />
      {TIMELINE.segments.map((segment) => (
        <Sequence
          key={segment.index}
          from={segment.startFrame}
          durationInFrames={segment.durationFrames}
          name={`Beat-${segment.index}`}
        >
          <BeatSegmentLayer
            segment={segment}
            assetPrefix={assetPrefix}
            enableBeatPunch={enableBeatPunch}
            enableBeatFlash={enableBeatFlash}
          />
        </Sequence>
      ))}
    </AbsoluteFill>
  );
};
"""


def build_remotion_data(timeline: dict[str, Any]) -> dict[str, Any]:
    """Convert timeline JSON into Remotion's camelCase data schema."""
    audio_path = Path(timeline["audio_path"])
    segments_out: list[dict[str, Any]] = []
    for seg in timeline["segments"]:
        clip_path = Path(seg["clip_path"])
        vel = seg.get("velocity") or {}
        subphases = [
            {
                "phase": sp["phase"],
                "offsetFrames": int(sp["offset_frames"]),
                "durationFrames": int(sp["duration_frames"]),
                "srcInSec": float(sp["src_in_sec"]),
                "srcOutSec": float(sp["src_out_sec"]),
                "playbackRate": float(sp["playback_rate"]),
            }
            for sp in (vel.get("subphases") or [])
        ]
        segments_out.append(
            {
                "index": int(seg["index"]),
                "startFrame": int(seg["start_frame"]),
                "durationFrames": int(seg["duration_frames"]),
                "beatTimeSec": float(seg["beat_time_sec"]),
                "beatStrength": float(seg["beat_strength"]),
                "isDownbeat": bool(seg["is_downbeat"]),
                "clipName": clip_path.name,
                "clipPath": str(clip_path),
                "srcInSec": float(seg["src_in_sec"]),
                "srcOutSec": float(seg["src_out_sec"]),
                "mode": seg["mode"],
                "velocityDepth": float(vel.get("depth", 0.0)),
                "subphases": subphases,
            }
        )

    return {
        "mode": timeline["mode"],
        "beatFlash": bool(timeline.get("beat_flash", False)),
        "audioName": audio_path.name,
        "audioPath": str(audio_path),
        "audioOffsetSec": float(timeline.get("audio_offset_sec", 0.0)),
        "tempoBpm": float(timeline.get("tempo_bpm", 0.0)),
        "fps": float(timeline["fps"]),
        "width": int(timeline["width"]),
        "height": int(timeline["height"]),
        "durationInFrames": int(timeline["total_frames"]),
        "segments": segments_out,
    }


def export_remotion(timeline: dict[str, Any], out_dir: Path) -> tuple[Path, Path]:
    """Write beatTimeline.json and BeatSyncComposition.tsx into out_dir."""
    out_dir.mkdir(parents=True, exist_ok=True)
    data_path = out_dir / "beatTimeline.json"
    comp_path = out_dir / "BeatSyncComposition.tsx"

    remotion_data = build_remotion_data(timeline)
    data_path.write_text(json.dumps(remotion_data, indent=2), encoding="utf-8")
    comp_path.write_text(REMOTION_COMPONENT_TEMPLATE, encoding="utf-8")
    return data_path, comp_path


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Export a beat-sync timeline JSON to a Remotion TSX composition."
    )
    parser.add_argument("--timeline", required=True, type=Path, help="Input timeline JSON path.")
    parser.add_argument("--out-dir", required=True, type=Path, help="Destination directory for TSX + JSON.")
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    timeline = json.loads(args.timeline.read_text(encoding="utf-8"))
    data_path, comp_path = export_remotion(timeline, args.out_dir)
    print(f"[export_remotion] wrote {data_path} and {comp_path}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
