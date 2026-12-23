import hashlib
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch

import controller
import guest_keyboard as guard
import planner
import transport
import trial


class FreeformTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.folder = Path(temp.name)

    def test_makeup_requires_exact_target_handshake_before_observation(self):
        with (
            patch(
                "controller.owned",
                return_value={"container": "test", "pid": 89, "hwnd": 42},
            ),
            patch("controller.recheck"),
            patch.object(controller.Live, "open") as launch,
            patch("controller.reap"),
            patch("controller.exchange", return_value=b"ok\n"),
        ):
            live = controller.Live(self.folder, "makeup")
            self.addCleanup(live.resources.close)
            live.rpc = Mock(return_value={"structuredContent": {"task_id": "task"}})
            live.call = Mock(
                return_value={
                    "structuredContent": {
                        "result": {
                            "active": True,
                            "capture_mode": "x11-get-image-exact",
                            "stream_id": 1,
                            "frames_captured": 1,
                        }
                    }
                }
            )
            with self.assertRaisesRegex(RuntimeError, "target-bound"):
                live.start()
            launch.assert_called_with(["/opt/keys/makeup", "89", "42"])

    def test_global_driver_stops_on_focus_or_pid_drift(self):
        for responses in ([43], [42, 90], [42, 89, 42, 89, 43]):
            driver = Mock()
            driver.stdout.readline.return_value = b"ok\n"
            with patch("guest_keyboard.subprocess.check_output", side_effect=responses):
                with self.assertRaisesRegex(RuntimeError, "target changed"):
                    guard.deliver(driver, 89, 42, ["A", "B"])
            self.assertEqual(driver.stdin.write.call_count, int(len(responses) > 2))

    def test_stalled_transport_is_reaped(self):
        with subprocess.Popen(
            [sys.executable, "-c", "import time; time.sleep(15)"],
            stdout=subprocess.PIPE,
            stdin=subprocess.PIPE,
        ) as child:
            with self.assertRaises(TimeoutError):
                controller.exchange(child, b"{}\n", timeout=0.2)
            self.assertIsNotNone(child.poll())

    def test_constructor_error_leaves_a_failed_record(self):
        with patch("trial.Live", side_effect=RuntimeError("session unavailable")):
            trial.attempt(Mock(model="2b"), None, self.folder, "dcc", 42)
        report = json.loads((self.folder / "trial.json").read_text())
        self.assertFalse(report["success"])
        self.assertEqual(report["error"], "session unavailable")

    def test_finalization_and_close_failures_are_independent(self):
        with patch("transport.OneShot") as client, patch("transport.time.sleep"):
            client.return_value.snap.return_value = None
            client.return_value.finish_record.side_effect = RuntimeError("video")
            client.return_value.close.side_effect = RuntimeError("close")
            transport.benchmark(self.folder, "cli")
        result = json.loads((self.folder / "timing.json").read_text())
        self.assertFalse(result["finished"])
        self.assertEqual(
            (result["record_error"], result["cleanup_error"]), ("video", "close")
        )
        self.assertEqual(len(result["actions_ms"]), 3)

    def test_plan_receipt_binds_verified_files_and_generation(self):
        ref = self.folder / "input.png"
        ref.write_bytes(b"fixture")
        with (
            patch("planner.verify_weights", return_value=(ref, ref)),
            patch("planner.sha", return_value="runtime"),
            patch(
                "planner.subprocess.run",
                return_value=Mock(
                    stdout="version: 1.2.0 (build 42, commit abc)", stderr=""
                ),
            ),
        ):
            vision = planner.LocalVision(self.folder, "2b", self.folder / "server.log")
        vision.load_seconds = 1
        reply = dict(choices=[dict(message=dict(content="move"), finish_reason="stop")])
        path = self.folder / "round.json"
        with (
            patch("planner.REF", planner.sha(ref)),
            patch.object(vision, "request", return_value=reply),
        ):
            vision.infer(ref, b"image", path, 20)
        data = json.loads(path.read_text())
        self.assertEqual(data["response_sha256"], hashlib.sha256(b"move").hexdigest())
        self.assertEqual(data["model_sha256"], planner.WEIGHTS["2b"][1])
        self.assertEqual(data["projector_sha256"], planner.WEIGHTS["2b"][2])
        self.assertIn("build 42", data["runtime_version"])
        self.assertEqual(data["generation"]["temperature"], 0.48)
        self.assertNotIn(vision.secret, path.read_text())
