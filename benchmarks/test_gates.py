import contextlib
import io
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import osworld
from sensitive_scan import scan


class EvidenceGates(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)

    def test_scan_requires_text_in_real_directory(self):
        file = self.root / "file"
        for item in (self.root, file):
            with self.assertRaises(ValueError):
                scan(item)
        file.touch()
        with self.assertRaises(ValueError):
            scan(file)

    def test_credential_and_path_detection(self):
        cases = [
            ("comparison.json", json.dumps({"api_key": "example"})),
            ("comparison.json", json.dumps({"x": r"C:\Users\example\private"})),
            ("SHA256SUMS.txt", "0" * 64 + "  /home/example/entry"),
            ("sample.jsonl", r'{"\u0074oken":"example"}'),
            ("report.json", json.dumps({"client_secret": "example"})),
            ("log.txt", "Authorization: Bearer example"),
        ]
        for name, text in cases:
            with self.subTest(name=name, text=text):
                path = self.root / name
                path.write_text(text)
                with self.assertRaises(ValueError):
                    scan(self.root)
                path.unlink()
        (self.root / "comparison.json").write_text(
            json.dumps({"sha256": "a" * 64, "tokens": 390})
        )
        self.assertEqual(scan(self.root), 1)

    def test_osworld_web_must_be_a_checkout(self):
        release = dict(
            task_hash_manifest=dict(
                path="tasks", sha256="sha256:abc", task_count=0, source_revision="r"
            ),
            tasks=dict(commit="r"),
            assets=dict(commit="assets"),
            website_code=dict(commit="web"),
            provider_images=dict(docker=dict(ubuntu=dict(runtime_image="local"))),
        )
        for root in (self.root, self.root / "absent"):
            output = io.StringIO()
            with (
                patch("osworld.manifest", side_effect=[release, {"files": {}}]),
                patch(
                    "sys.argv", ["test", "--web", str(root), "--cache", str(self.root)]
                ),
                contextlib.redirect_stdout(output),
            ):
                self.assertEqual(osworld.main(), 2)
            self.assertFalse(json.loads(output.getvalue())["web_revision_matches"])
