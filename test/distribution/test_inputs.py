#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Frank Secilia

import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "scripts"))
from bridge_distribution_inputs import ProducerTrees, content_identity, observe, require_unchanged


class InputTest(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory(dir=Path.cwd())
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.source = self.root / "source"
        self.source.mkdir()
        self.file = self.source / "game.cpp"
        self.file.write_text("original")

    def snapshot(self):
        return observe(self.root, required=["source"], optional=["CMakeUserPresets.json"])

    def test_content_change_with_preserved_mtime(self):
        first = self.snapshot()
        times = self.file.stat()
        self.file.write_text("modified")
        os.utime(self.file, ns=(times.st_atime_ns, times.st_mtime_ns))
        second = self.snapshot()
        self.assertNotEqual(content_identity(first), content_identity(second))
        with self.assertRaisesRegex(ValueError, "source/game.cpp"):
            require_unchanged(first, second)

    def test_touch_changes_observation_not_content(self):
        first = self.snapshot()
        times = self.file.stat()
        os.utime(self.file, ns=(times.st_atime_ns, times.st_mtime_ns + 1000000000))
        second = self.snapshot()
        self.assertEqual(content_identity(first), content_identity(second))
        with self.assertRaisesRegex(ValueError, "source/game.cpp"):
            require_unchanged(first, second)

    def test_add_remove_and_optional_inputs(self):
        first = self.snapshot()
        (self.source / "untracked.h").write_text("header")
        self.file.unlink()
        (self.root / "CMakeUserPresets.json").write_text("{}")
        second = self.snapshot()
        with self.assertRaisesRegex(ValueError, "CMakeUserPresets.json, source/game.cpp, source/untracked.h"):
            require_unchanged(first, second)
        self.assertNotEqual(content_identity(first), content_identity(second))

    def test_nested_checkout_and_working_tree(self):
        for root in (self.root, self.source):
            subprocess.run(["git", "init", "-q", root], check=True)
            subprocess.run(["git", "-C", root, "-c", "user.name=Test", "-c", "user.email=test@example.invalid",
                            "commit", "--allow-empty", "-qm", "baseline"], check=True)
        first = self.snapshot()
        self.assertEqual(set(first["repositories"]), {".", "source"})
        self.assertFalse(any(".git/" in name for name in first["files"]))
        (self.source / "ignored").write_text("actual source input")
        (self.source / ".gitignore").write_text("ignored\n")
        second = self.snapshot()
        self.assertIn("source/ignored", second["files"])
        self.assertNotEqual(content_identity(first), content_identity(second))
        self.assertEqual(first["repositories"], second["repositories"])

    def test_missing_and_unsupported_inputs(self):
        with self.assertRaises(FileNotFoundError):
            observe(self.root, required=["missing"])
        with self.assertRaisesRegex(ValueError, "invalid distribution input path"):
            observe(self.root, required=["../outside"])
        with self.assertRaisesRegex(ValueError, "overlapping"):
            observe(self.root, required=["source", "source/game.cpp"])
        (self.source / "link").symlink_to(self.file)
        with self.assertRaisesRegex(ValueError, "unsupported distribution input"):
            self.snapshot()

    def test_disjoint_and_overlapping_tree_locks(self):
        first, second, third = (self.root / name for name in ("first", "second", "third"))
        with ProducerTrees([second, first]):
            with ProducerTrees([third]):
                with self.assertRaisesRegex(ValueError, "owns producer tree"):
                    with ProducerTrees([first, third]):
                        self.fail("overlapping lock acquired")
            with self.assertRaisesRegex(ValueError, "owns producer tree"):
                with ProducerTrees([second]):
                    self.fail("overlapping lock acquired")
        with ProducerTrees([first, second, third]) as trees:
            trees.run([sys.executable, "-c", "pass"])
            with self.assertRaises(subprocess.CalledProcessError):
                trees.run([sys.executable, "-c", "raise SystemExit(17)"])

    def test_interrupted_parent_retains_lock_in_running_child(self):
        tree = self.root / "build"
        ready = self.root / "ready"
        release = self.root / "release"
        child = """
import sys, time
from pathlib import Path
Path(sys.argv[1]).touch()
deadline = time.monotonic() + 10
while not Path(sys.argv[2]).exists() and time.monotonic() < deadline:
    time.sleep(0.01)
"""
        code = """
import sys
sys.path.insert(0, sys.argv[1])
from bridge_distribution_inputs import ProducerTrees
with ProducerTrees([sys.argv[2]]) as trees:
    trees.run([sys.executable, '-c', sys.argv[3], *sys.argv[4:]])
"""
        parent = subprocess.Popen([sys.executable, "-c", code, str(Path(__file__).resolve().parents[2] / "scripts"),
                                   str(tree), child, str(ready), str(release)])
        try:
            deadline = time.monotonic() + 5
            while not ready.exists() and parent.poll() is None and time.monotonic() < deadline:
                time.sleep(0.01)
            self.assertTrue(ready.exists(), "child did not start")
            parent.kill()
            parent.wait(timeout=5)
            with self.assertRaisesRegex(ValueError, "owns producer tree"):
                with ProducerTrees([tree]):
                    self.fail("released a running child")
        finally:
            release.touch()
            if parent.poll() is None:
                parent.kill()
                parent.wait(timeout=5)
        deadline = time.monotonic() + 5
        while True:
            try:
                with ProducerTrees([tree]):
                    break
            except ValueError:
                if time.monotonic() >= deadline:
                    raise
                time.sleep(0.01)

    def test_cross_process_lock(self):
        tree = self.root / "build"
        code = """
import sys
sys.path.insert(0, sys.argv[1])
from bridge_distribution_inputs import ProducerTrees
with ProducerTrees([sys.argv[2]]):
    pass
"""
        command = [sys.executable, "-c", code, str(Path(__file__).resolve().parents[2] / "scripts"), str(tree)]
        with ProducerTrees([tree]):
            result = subprocess.run(command, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
            self.assertNotEqual(result.returncode, 0)
            self.assertIn("owns producer tree", result.stdout)
        subprocess.run(command, check=True)


if __name__ == "__main__":
    unittest.main()
