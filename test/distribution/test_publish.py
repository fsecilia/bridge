#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Frank Secilia

from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "scripts"))
import bridge_distribution_publish as publication


def publish(transaction, data=b"validated package", **overrides):
    artifact = transaction.work / "game.zip"
    artifact.write_bytes(data)
    (transaction.work / "intermediate.txt").write_text("not for publication")
    arguments = dict(platform="specimen", version="1.0.0", release_revision=3,
                     artifacts=[{"type": "game-zip", "path": artifact.name, "sha256": publication.digest(artifact)}],
                     provenance={"source": "specimen revision"}, validation={"archive": "passed", "device": "not_run"})
    arguments.update(overrides)
    return transaction.publish(**arguments)


class PublicationTest(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory(dir=Path.cwd())
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name) / "platform"

    def produce(self, data=b"validated package", **overrides):
        with publication.Publication(self.root) as transaction:
            return publish(transaction, data, **overrides)

    def test_previous_snapshot_survives_replacement(self):
        first = self.produce(b"first")
        second = self.produce(b"second")
        reference, directory, manifest = publication.read_current(self.root)
        self.assertEqual(reference, second)
        self.assertEqual((directory / "game.zip").read_bytes(), b"second")
        self.assertEqual(manifest["validation"]["device"], "not_run")
        old, _ = publication.read_generation(self.root, first)
        self.assertEqual((old / "game.zip").read_bytes(), b"first")
        self.assertEqual({p.name for p in directory.iterdir()}, {"game.zip", "manifest.json"})
        self.assertFalse(list(self.root.glob(".work-*")))

    def test_failed_validation_preserves_previous(self):
        first = self.produce()
        with self.assertRaisesRegex(ValueError, "validation results"):
            self.produce(validation={"archive": "failed"})
        self.assertEqual(publication.read_current(self.root)[0], first)

    def test_changed_artifact_preserves_previous(self):
        first = self.produce()
        with self.assertRaisesRegex(ValueError, "validated artifact changed"):
            self.produce(artifacts=[{"type": "game-zip", "path": "game.zip", "sha256": "ab" * 32}])
        self.assertEqual(publication.read_current(self.root)[0], first)

    def test_pointer_failure_preserves_previous(self):
        first = self.produce()
        with patch.object(Path, "replace", side_effect=OSError("injected pointer failure")):
            with self.assertRaisesRegex(OSError, "injected pointer failure"):
                self.produce(b"replacement")
        self.assertEqual(publication.read_current(self.root)[0], first)
        self.produce(b"recovery")
        self.assertEqual((publication.read_current(self.root)[1] / "game.zip").read_bytes(), b"recovery")

    def test_interruption_before_commit_preserves_previous(self):
        first = self.produce()
        # A separate process dies at the commit boundary, after installing its generation.
        code = """
import os, sys
from pathlib import Path
from unittest.mock import patch
sys.path.insert(0, sys.argv[1])
from test_publish import publish, publication
with publication.Publication(Path(sys.argv[2])) as transaction:
    with patch.object(Path, 'replace', side_effect=lambda *args: os._exit(17)):
        publish(transaction, b'interrupted')
"""
        result = subprocess.run([sys.executable, "-c", code, str(Path(__file__).parent), str(self.root)])
        self.assertEqual(result.returncode, 17)
        self.assertEqual(publication.read_current(self.root)[0], first)
        recovered = self.produce(b"recovered")
        self.assertEqual(publication.read_current(self.root)[0], recovered)

    def test_concurrent_invocations(self):
        code = """
import sys
from pathlib import Path
sys.path.insert(0, sys.argv[1])
from test_publish import publish, publication
try:
    with publication.Publication(Path(sys.argv[2])) as transaction:
        publish(transaction)
except ValueError as error:
    print(error, file=sys.stderr)
    sys.exit(1)
"""
        command = [sys.executable, "-c", code, str(Path(__file__).parent)]
        with publication.Publication(self.root) as transaction:
            result = subprocess.run(command + [str(self.root)], capture_output=True, text=True)
            self.assertEqual(result.returncode, 1)
            self.assertIn("another publication is active", result.stderr)
            other = self.root.with_name("other-platform")
            subprocess.run(command + [str(other)], check=True)
            self.assertTrue(publication.read_current(other)[1].is_dir())
            publish(transaction)

    def test_tampered_artifact_and_manifest_rejected(self):
        self.produce()
        reference, directory, _ = publication.read_current(self.root)
        (directory / "game.zip").write_bytes(b"tampered")
        with self.assertRaisesRegex(ValueError, "artifact digest mismatch"):
            publication.read_current(self.root)
        (directory / "manifest.json").write_text("{}")
        with self.assertRaisesRegex(ValueError, "manifest digest mismatch"):
            publication.read_generation(self.root, reference)

    def test_missing_and_unexpected_files_rejected(self):
        self.produce()
        _, directory, _ = publication.read_current(self.root)
        (directory / "extra.txt").touch()
        with self.assertRaisesRegex(ValueError, "unexpected or missing"):
            publication.read_current(self.root)
        (directory / "extra.txt").unlink()
        (directory / "game.zip").unlink()
        with self.assertRaisesRegex(ValueError, "unexpected or missing"):
            publication.read_current(self.root)

    def test_invalid_artifact_path_and_symlink_rejected(self):
        with self.assertRaisesRegex(ValueError, "invalid publication artifact"):
            self.produce(artifacts=[{"type": "game-zip", "path": "../game.zip", "sha256": "ab" * 32}])
        with publication.Publication(self.root) as transaction:
            outside = self.root / "outside.zip"
            outside.write_bytes(b"outside")
            (transaction.work / "alias.zip").symlink_to(outside)
            with self.assertRaisesRegex(ValueError, "invalid candidate artifact"):
                publish(transaction, artifacts=[{"type": "game-zip", "path": "alias.zip",
                                                 "sha256": publication.digest(outside)}])
        self.assertFalse((self.root / "current.json").exists())

    def test_abandoned_transaction_does_not_publish(self):
        first = self.produce()
        with self.assertRaisesRegex(RuntimeError, "build failed"):
            with publication.Publication(self.root) as transaction:
                transaction.work.joinpath("partial.zip").touch()
                raise RuntimeError("build failed")
        self.assertEqual(publication.read_current(self.root)[0], first)
        self.assertTrue(list(self.root.glob(".work-*")))


if __name__ == "__main__":
    unittest.main()
