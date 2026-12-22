"""Pure report tests. No displays or third-party runtimes needed."""
import json
from pathlib import Path
import tempfile
import unittest
from summarize import stats, summarize


class EvidenceTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        common = {"scene": "scene", "trial": "trial"}
        (self.root/"binding.json").write_text(json.dumps(common))
        self.report = dict(**common, engine="reuse", recorded=True, planned=12,
                           first_ms=431, error="missed rotate", steps=[
                               dict(tool="builtin.move",ok=True,ack_ms=30,effect_ms=65,loop_ms=68),
                               dict(tool="builtin.rotate",ok=False)])
        (self.root/"reuse.mp4").write_bytes(b"presence-only")
        (self.root/"events.jsonl").write_text(
            '{"tool":"builtin.select_box"}\n{"tool":"builtin.move"}\n')

    def summarize(self):
        (self.root/"reuse.json").write_text(json.dumps(self.report))
        return summarize(self.root,"reuse")

    def test_acknowledgement_is_not_success(self):
        summary = self.summarize()
        self.assertEqual((summary["attempted"],summary["verified"],summary["unattempted"]),(2,1,10))
        self.assertFalse(summary["complete"])
        self.assertIsNone(summary["warm_ms"])

    def test_unobserved_success_rejected(self):
        self.report["steps"][1]["ok"]=True
        with self.assertRaisesRegex(ValueError,"Blender tool log"):
            self.summarize()

    def test_wrong_generation_rejected(self):
        self.report["trial"]="old"
        with self.assertRaisesRegex(ValueError,"session"):
            self.summarize()

    def test_missing_recording_rejected(self):
        self.report["recorded"]=False
        with self.assertRaisesRegex(ValueError,"footage"):
            self.summarize()

    def test_nearest_rank_p95(self):
        self.assertEqual(stats(range(1,21)),dict(n=20,p50=10.5,p95=19))


if __name__=="__main__":
    unittest.main()
