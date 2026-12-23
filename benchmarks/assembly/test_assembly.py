import json
import tempfile
import unittest
from unittest.mock import patch, Mock
import subprocess
import sys
import io
import hashlib
from host import upload
from verify import verify, verify_video
from pathlib import Path
from PIL import Image, ImageDraw
from plan import validate
from vision import locate, progress, FeedbackClock
from aggregate import stats, compare, evidence, paired_summary
from plan import sha

OPTIONS = dict(
    axles=3,
    paint="ivory",
    accent="orange",
    lenses=2,
    cargo=True,
    winch=True,
    antenna=True,
    treads="chevron",
    nose="sloped",
)


class PlanTests(unittest.TestCase):
    def test_bounded_model_decisions(self):
        self.assertEqual(validate(OPTIONS), OPTIONS)
        for change in (
            dict(axles=7),
            dict(lenses=True),
            dict(cargo=1),
            dict(accent="unapproved"),
            dict(command="arbitrary"),
        ):
            with self.subTest(change=change), self.assertRaises(ValueError):
                validate({**OPTIONS, **change})

    def test_missing_model_decision(self):
        with self.assertRaises(ValueError):
            validate({})


class PaletteTests(unittest.TestCase):
    def image(self, states):
        pic = Image.new("RGB", (1440, 881))
        draw = ImageDraw.Draw(pic)
        for i, done in enumerate(states):
            x, y = 87 + 128 * (i % 2), 251 + 25 * (i // 2)
            draw.rectangle(
                (x, y, x + 8, y + 9), fill=(46, 227, 133) if done else (22, 185, 230)
            )
        return pic

    def test_offset_layout_and_confirmation(self):
        image = self.image([True] * 17 + [False] * 16)
        points = locate(image, 33)
        self.assertEqual(points[0], (91, 255))
        self.assertEqual(progress(image, points), 17)
        self.assertEqual(progress(self.image([True] * 33), points), 33)

    def test_mixed_or_hidden_patch_stops(self):
        image = self.image([True, False])
        points = locate(image, 2)
        with self.assertRaises(ValueError):
            progress(self.image([True]), points)
        with self.assertRaises(ValueError):
            progress(self.image([False, True]), points)
        with self.assertRaises(ValueError):
            locate(self.image([]), 1)

    def test_backoff_is_bounded(self):
        clock = FeedbackClock()
        for _ in range(20):
            clock.observed(12000)
        self.assertLessEqual(clock.delay_ms, 240)
        self.assertLessEqual(clock.poll_interval(45), 0.065)
        clock.observed(30)
        self.assertLess(clock.delay_ms, 240)


class AggregateTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.folder = Path(temp.name)
        plan = self.folder / "plan.json"
        plan.write_text(json.dumps(dict(model="test", settings=OPTIONS)))
        b = dict(
            stage_count=33,
            engine="dcc",
            trial="a",
            panel_hash="abc",
            source="abc",
            image="abc",
            plan_hash=sha(plan),
            builder_hash="abc",
            blender_start_ms=10,
            binding_total_ms=20,
        )
        (self.folder / "binding.json").write_text(json.dumps(b))
        self.report = dict(
            **b,
            complete=False,
            model="test",
            settings=OPTIONS,
            actions=[dict(index=0, ok=False)],
        )
        self.save()

    def save(self):
        (self.folder / "report.json").write_text(json.dumps(self.report))

    def test_unfinished_trace_has_no_speed_credit(self):
        r = evidence(self.folder)
        self.assertEqual((r["attempted"], r["completed"], r["remaining"]), (1, 0, 32))
        self.assertFalse(r["valid"])
        self.assertIsNone(r["warm"])

    def test_recording_verdict_requires_current_footage_and_visual_check(self):
        for file in ("candidate.blend", "build.mp4"):
            (self.folder / file).write_bytes(b"tested")
        self.report.update(
            recorded=True,
            complete=True,
            actions=[
                dict(
                    index=i,
                    ok=True,
                    visible_ms=30,
                    ack_ms=10,
                    geometry_ms=5,
                    press_ms=2,
                    tool="part",
                )
                for i in range(33)
            ],
        )
        self.save()
        digest = sha(self.folder / "build.mp4")
        audit = dict(
            trial="a",
            video_verified=True,
            reopened=True,
            video_sha256=digest,
            candidate_sha256=digest,
        )
        (self.folder / "verified.json").write_text(json.dumps(audit))
        visual = self.folder / "visual.json"
        visual.write_text(
            json.dumps(dict(trial="a", matched=True, video_sha256=digest))
        )
        self.assertTrue(evidence(self.folder)["valid"])
        (self.folder / "build.mp4").write_bytes(b"replacement")
        self.assertFalse(evidence(self.folder)["valid"])
        (self.folder / "build.mp4").write_bytes(b"tested")
        visual.write_text(
            json.dumps(dict(trial="a", matched=False, video_sha256=digest))
        )
        self.assertFalse(evidence(self.folder)["valid"])

    def test_video_failure_keeps_reopen_evidence_and_counts_as_failure(self):
        ref = self.folder / "reference.png"
        ref.write_bytes(b"input")
        candidate = self.folder / "candidate.blend"
        candidate.write_bytes(b"fixture")
        b = json.loads((self.folder / "binding.json").read_text())
        b.update(stage_count=1, source=sha(ref))
        (self.folder / "binding.json").write_text(json.dumps(b))
        (self.folder / "events.jsonl").write_text(
            json.dumps(dict(empty=True, trial="a", buttons=["Save model"]))
            + "\n"
            + json.dumps(dict(step=0, before=0, after=0, name="Save model"))
        )
        self.report.update(
            **b,
            complete=True,
            recorded=True,
            actions=[dict(index=0, ok=True, tool="Save model", visible_ms=1)],
        )
        self.save()
        self.assertFalse(evidence(self.folder)["valid"])
        audit = dict(
            trial="a",
            driver="dcc",
            planner="test",
            assembly_steps=0,
            decisions=json.dumps(OPTIONS),
            candidate_sha256=sha(candidate),
            mesh_objects=1,
            checks={"mesh": True},
        )
        (self.folder / "audit.json").write_text(json.dumps(audit))
        with patch("verify.guest", return_value=1.2) as reopen:
            with self.assertRaisesRegex(ValueError, "Recording"):
                verify(self.folder, ref, False)
            reopen.assert_called_once()
        result = evidence(self.folder)
        self.assertTrue(result["reopened"])
        self.assertFalse(result["valid"])
        self.assertFalse(result["recording_verified"])
        self.assertIsNone(result["assembly_ms"])

    def test_non_prefix_video_frame_rejected(self):
        (self.folder / "stagecut.log").write_text(
            json.dumps(
                dict(
                    capture=dict(
                        source=dict(kind="window", id=88), fps=15, duplicated_frames=0
                    )
                )
            )
        )
        (self.folder / "build.mp4").write_bytes(b"video")
        raw = bytearray(184 * 480 * 3)
        raw[4] = 255
        with patch("verify.subprocess.Popen") as decoder:
            decoder.return_value.stdout = io.BytesIO(raw)
            decoder.return_value.wait.return_value = 0
            with self.assertRaisesRegex(ValueError, "Non-prefix"):
                verify_video(
                    self.folder,
                    dict(recorded=True, hwnd=88, markers=[(64, 230), (65, 230)]),
                )

    def test_recorder_timeout_keeps_report_and_closes_both_clients(self):
        with patch.object(
            sys,
            "path",
            [str(Path(__file__).resolve().parents[1] / "blender"), *sys.path],
        ):
            import operate
        rec, driver, sensor = Mock(), Mock(), Mock()
        rec.poll.return_value = None
        rec.wait.side_effect = [subprocess.TimeoutExpired("stagecut", 35), 0]
        with patch.object(operate, "ROOT", self.folder), patch("operate.time.sleep"):
            operate.finalize(self.report, rec, driver, sensor, False)
        rec.kill.assert_called_once()
        driver.close.assert_called_once()
        sensor.close.assert_called_once()
        report = json.loads((self.folder / "report.json").read_text())
        self.assertEqual(report["actions"], self.report["actions"])
        self.assertFalse(report["recorded"])
        self.assertIn("record_error", report)

    def test_staged_digest_matches_normalized_bytes(self):
        source = self.folder / "input"
        source.write_bytes(b"\xef\xbb\xbfpass\r\n")
        with patch("host.pod"):
            hashes = upload("guest", [(source, "panel.py"), (source, "plan.json")])
        self.assertEqual(hashes["panel.py"], hashlib.sha256(b"pass\n").hexdigest())
        self.assertEqual(hashes["plan.json"], sha(source))

    def test_duplicate_excluded(self):
        with self.assertRaisesRegex(ValueError, "Duplicate"):
            compare([self.folder, self.folder])

    def test_cannot_relabel_model(self):
        self.report["model"] = "different"
        self.save()
        with self.assertRaisesRegex(ValueError, "Planner"):
            evidence(self.folder)

    def test_timing_nearest_rank(self):
        self.assertEqual(stats([10, 30, 20])["median"], 20)
        self.assertEqual(stats(range(1, 21))["p95"], 19)

    def test_pairs_exclude_fallbacks_and_measure_bytes_separately(self):
        a = dict(
            folder="control",
            valid=True,
            engine="dcc",
            assembly_ms=100,
            bytes_received=200,
        )
        b = dict(
            folder="fast",
            valid=True,
            engine="dcc-roi",
            assembly_ms=110,
            bytes_received=60,
            profile="adaptive_window",
        )
        pair = paired_summary([a, b])[0]
        self.assertEqual(pair["response_change_pct"], -70)
        self.assertEqual(pair["elapsed_change_pct"], 10)
        b["profile"] = None
        self.assertEqual(paired_summary([a, b]), [])
        self.assertEqual(paired_summary([a]), [])


if __name__ == "__main__":
    unittest.main()
