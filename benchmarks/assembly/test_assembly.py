import json
import tempfile
import unittest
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
