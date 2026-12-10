#!/usr/bin/env python3
"""End-to-end tests for Auto Beat-Sync & Velocity Cutter."""

from __future__ import annotations

import json
import re
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from scripts.verify_sync import verify_output
from tests.generate_fixtures import build_all_fixtures

FIXTURES_DIR = ROOT_DIR / "tests" / "fixtures"
SCRIPTS_DIR = ROOT_DIR / "scripts"


def run_cli(args: list[str]) -> subprocess.CompletedProcess[str]:
    proc = subprocess.run(
        [sys.executable, *args],
        cwd=str(ROOT_DIR),
        capture_output=True,
        text=True,
    )
    if proc.returncode != 0:
        raise AssertionError(
            f"CLI failed ({proc.returncode}): {' '.join(args)}\n"
            f"STDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}"
        )
    return proc


class AutoBeatSyncE2ETest(unittest.TestCase):
    fixtures_meta: dict
    tmp_ctx: tempfile.TemporaryDirectory[str]
    work_dir: Path

    @classmethod
    def setUpClass(cls) -> None:
        cls.fixtures_meta = build_all_fixtures(FIXTURES_DIR)
        cls.tmp_ctx = tempfile.TemporaryDirectory(prefix="beat_sync_e2e_")
        cls.work_dir = Path(cls.tmp_ctx.name)

    @classmethod
    def tearDownClass(cls) -> None:
        cls.tmp_ctx.cleanup()

    def test_01_real_beat_detection_accuracy(self) -> None:
        beats_json = self.work_dir / "beats_120.json"
        res = run_cli(
            [
                str(SCRIPTS_DIR / "beat_detect.py"),
                "--audio",
                self.fixtures_meta["audio_path"],
                "--out",
                str(beats_json),
                "--mode",
                "beats",
            ]
        )
        print(res.stdout.strip())
        manifest = json.loads(beats_json.read_text(encoding="utf-8"))

        self.assertAlmostEqual(manifest["tempo_bpm"], 120.0, delta=2.5)
        detected = [b["time_sec"] for b in manifest["beats"]]
        self.assertGreaterEqual(len(detected), 10)

        # Every interior synthetic 120 BPM beat (0.5s .. 5.5s) must be detected within 25 ms.
        interior_expected = [t for t in self.fixtures_meta["expected_beat_times_sec"] if 0.25 <= t <= 5.75]
        max_err_ms = 0.0
        for exp_t in interior_expected:
            nearest = min(detected, key=lambda dt: abs(dt - exp_t))
            err_ms = abs(nearest - exp_t) * 1000.0
            max_err_ms = max(max_err_ms, err_ms)
            self.assertLessEqual(err_ms, 25.0, f"Expected beat {exp_t}s matched {nearest}s ({err_ms:.1f}ms)")
        print(f"[test_01] verified {len(interior_expected)} interior beats, max_err={max_err_ms:.2f}ms")

        # Verify onset mode and half-time beat thinning.
        onsets_json = self.work_dir / "onsets_halftime.json"
        run_cli(
            [
                str(SCRIPTS_DIR / "beat_detect.py"),
                "--audio",
                self.fixtures_meta["audio_path"],
                "--out",
                str(onsets_json),
                "--mode",
                "onsets",
                "--every-n-beats",
                "2",
                "--start",
                "1.0",
                "--end",
                "4.0",
            ]
        )
        sub_manifest = json.loads(onsets_json.read_text(encoding="utf-8"))
        self.assertAlmostEqual(sub_manifest["duration_sec"], 3.0, delta=0.05)
        self.assertGreaterEqual(sub_manifest["beat_count"], 2)
        self.assertLessEqual(sub_manifest["beat_count"], 4)

    def test_02_hard_cut_pipeline_and_visual_alignment(self) -> None:
        out_dir = self.work_dir / "hard_cut"
        out_mp4 = out_dir / "hard_cut_120bpm.mp4"
        res = run_cli(
            [
                str(SCRIPTS_DIR / "beat_sync.py"),
                "--audio",
                self.fixtures_meta["audio_path"],
                "--clips",
                *self.fixtures_meta["clips"],
                "--mode",
                "hard_cut",
                "--fps",
                "30",
                "--out",
                str(out_mp4),
                "--work-dir",
                str(out_dir),
                "--preset",
                "fast",
                "--verify",
            ]
        )
        print(res.stdout.strip())
        timeline = json.loads((out_dir / "timeline.json").read_text(encoding="utf-8"))
        report = verify_output(out_mp4, timeline=timeline, check_visual_cuts=True, check_velocity_curve=False)
        print(f"[test_02] verify report: av_diff={report['probe']['av_duration_diff_sec']}s cuts={report['cut_alignment']['matched_cuts']}/{report['cut_alignment']['expected_cuts']} max_beat_err={report['cut_alignment']['max_beat_error_ms']}ms")

        self.assertTrue(report["passed"], f"Verification failed: {report['failures']}")
        self.assertEqual(report["probe"]["video"]["nb_frames"], timeline["total_frames"])
        self.assertAlmostEqual(report["probe"]["video"]["fps"], 30.0, delta=0.05)
        self.assertLessEqual(report["probe"]["av_duration_diff_sec"], 0.06)
        self.assertEqual(
            report["cut_alignment"]["matched_cuts"],
            report["cut_alignment"]["expected_cuts"],
        )
        self.assertLessEqual(report["cut_alignment"]["max_beat_error_ms"], 35.0)

    def test_03_velocity_speed_ramp_and_motion_curve(self) -> None:
        out_dir = self.work_dir / "velocity"
        out_mp4 = out_dir / "velocity_120bpm.mp4"
        remotion_dir = out_dir / "remotion"
        ae_jsx = out_dir / "beat_sync_velocity.jsx"

        res = run_cli(
            [
                str(SCRIPTS_DIR / "beat_sync.py"),
                "--audio",
                self.fixtures_meta["audio_path"],
                "--clips",
                *self.fixtures_meta["clips"],
                "--mode",
                "velocity",
                "--velocity-preset",
                "dramatic",
                "--fps",
                "30",
                "--out",
                str(out_mp4),
                "--work-dir",
                str(out_dir),
                "--remotion-dir",
                str(remotion_dir),
                "--ae-jsx",
                str(ae_jsx),
                "--preset",
                "fast",
                "--verify",
            ]
        )
        print(res.stdout.strip())
        timeline = json.loads((out_dir / "timeline.json").read_text(encoding="utf-8"))
        report = verify_output(out_mp4, timeline=timeline, check_visual_cuts=True, check_velocity_curve=True)
        vc = report["velocity_check"]
        ca = report["cut_alignment"]
        print(
            f"[test_03] velocity_ratio={vc['impact_to_slowmo_ratio']}x "
            f"cuts={ca['matched_cuts']}/{ca['expected_cuts']} "
            f"av_diff={report['probe']['av_duration_diff_sec']}s"
        )

        self.assertTrue(report["passed"], f"Velocity verification failed: {report['failures']}")
        self.assertEqual(report["probe"]["video"]["nb_frames"], timeline["total_frames"])
        self.assertLessEqual(report["probe"]["av_duration_diff_sec"], 0.06)
        self.assertGreaterEqual(vc["impact_to_slowmo_ratio"], 1.25)

        # Validate Remotion export schema and exact frame-sum invariants.
        remotion_json = json.loads((remotion_dir / "beatTimeline.json").read_text(encoding="utf-8"))
        remotion_tsx = (remotion_dir / "BeatSyncComposition.tsx").read_text(encoding="utf-8")
        self.assertEqual(
            sum(s["durationFrames"] for s in remotion_json["segments"]),
            remotion_json["durationInFrames"],
        )
        for seg in remotion_json["segments"]:
            self.assertEqual(
                sum(sp["durationFrames"] for sp in seg["subphases"]),
                seg["durationFrames"],
            )
        for symbol in ["BeatSyncComposition", "BEAT_SYNC_COMPOSITION_CONFIG", "OffthreadVideo", "Sequence", "Audio"]:
            self.assertIn(symbol, remotion_tsx)

        # Validate After Effects ExtendScript is ES3-clean and parses cleanly.
        jsx_text = ae_jsx.read_text(encoding="utf-8")
        self.assertIn("timeRemapEnabled = true", jsx_text)
        self.assertIn("KeyframeEase", jsx_text)
        self.assertIn("MarkerValue", jsx_text)
        self.assertIsNone(re.search(r"\b(const|let)\b|=>", jsx_text), "ES6 syntax found in AE ExtendScript")

        node_check = subprocess.run(
            ["node", "-e", "const fs=require('fs'); new Function(fs.readFileSync(process.argv[1],'utf8')); console.log('JSX_PARSE_OK');", str(ae_jsx)],
            capture_output=True,
            text=True,
        )
        self.assertEqual(node_check.returncode, 0, f"JSX syntax check failed: {node_check.stderr}")
        self.assertIn("JSX_PARSE_OK", node_check.stdout)

    def test_04_single_clip_continuous_velocity(self) -> None:
        out_dir = self.work_dir / "single_continuous"
        out_mp4 = out_dir / "single_velocity.mp4"
        res = run_cli(
            [
                str(SCRIPTS_DIR / "beat_sync.py"),
                "--audio",
                self.fixtures_meta["audio_path"],
                "--clips",
                self.fixtures_meta["clips"][0],
                "--mode",
                "velocity",
                "--velocity-preset",
                "punchy",
                "--continuous",
                "--fps",
                "30",
                "--out",
                str(out_mp4),
                "--work-dir",
                str(out_dir),
                "--preset",
                "fast",
            ]
        )
        print(res.stdout.strip())
        timeline = json.loads((out_dir / "timeline.json").read_text(encoding="utf-8"))
        # Single continuous shot has no scene cuts, so verify A/V sync and velocity motion curve only.
        report = verify_output(out_mp4, timeline=timeline, check_visual_cuts=False, check_velocity_curve=True)
        print(
            f"[test_04] single-clip velocity_ratio={report['velocity_check']['impact_to_slowmo_ratio']}x "
            f"av_diff={report['probe']['av_duration_diff_sec']}s"
        )
        self.assertTrue(report["passed"], f"Single-clip verification failed: {report['failures']}")


if __name__ == "__main__":
    unittest.main(verbosity=2)
