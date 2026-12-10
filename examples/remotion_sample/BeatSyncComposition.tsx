import React from "react";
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
  const cleanPrefix = prefix.replace(/^\/+|\/+$/g, "");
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
