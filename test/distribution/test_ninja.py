#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Frank Secilia

import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "scripts"))
from bridge_distribution_ninja import NinjaTarget


class NinjaTest(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory(prefix="ninja freshness ", dir=Path.cwd())
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.source = self.root / "source"
        self.source.mkdir()
        self.build = self.root / "build"
        self.build.mkdir()
        (self.source / "common.h").write_text("#define VALUE 17\n")
        (self.source / "main.c").write_text('#include "common.h"\nint value(void); int main(void) { return value(); }\n')
        (self.source / "value.c").write_text('#include "common.h"\nint value(void) { return VALUE; }\n')
        (self.source / "asset file").write_text("original")
        (self.build / "build.ninja").write_text('''rule cc
  command = cc -MMD -MF $out.d -c $in -o $out
  deps = gcc
  depfile = $out.d
rule link
  command = cc $in -o $out
rule cp
  command = cp $in $out
rule key
  command = echo development > $out
build main.o: cc ../source/main.c
build value.o: cc ../source/value.c
build game: link main.o value.o
build asset: cp ../source/asset$ file
build nested: phony game
build package: phony nested asset
build debug.keystore: key
build apk: phony package debug.keystore
''')
        self.run_ninja("apk")

    def run_ninja(self, target):
        subprocess.run(["ninja", "-C", str(self.build), target], check=True, stdout=subprocess.PIPE)

    def graph(self):
        return NinjaTarget(self.build, "package")

    def preserved_edit(self, path, text):
        before = path.stat()
        path.write_text(text)
        os.utime(path, ns=(before.st_atime_ns, before.st_mtime_ns))

    def test_hidden_source_edit_invalidates_only_its_object(self):
        source = self.source / "value.c"
        self.preserved_edit(source, "int value(void) { return 19; }\n")
        self.run_ninja("package")
        self.assertEqual(subprocess.run([self.build / "game"]).returncode, 17)
        graph = self.graph()
        outputs, unmapped = graph.plan([source])
        self.assertEqual(outputs, {self.build / "value.o"})
        self.assertEqual(unmapped, set())
        graph.invalidate(outputs)
        unchanged = (self.build / "main.o").stat()
        self.run_ninja("package")
        self.assertEqual(subprocess.run([self.build / "game"]).returncode, 19)
        self.assertEqual((self.build / "main.o").stat().st_mtime_ns, unchanged.st_mtime_ns)

    def test_cmake_generated_graph(self):
        # CMake uses phony aliases, order-only dependencies and absolute byproduct aliases.
        cmake_source = self.root / "cmake source"
        cmake_source.mkdir()
        cmake_build = self.root / "cmake build"
        (cmake_source / "main.c").write_text("int main(void) { return 17; }\n")
        (cmake_source / "CMakeLists.txt").write_text('''cmake_minimum_required(VERSION 3.20)
project(Freshness C)
add_executable(game main.c)
add_custom_command(OUTPUT "${CMAKE_CURRENT_BINARY_DIR}/payload"
    COMMAND "${CMAKE_COMMAND}" -E copy "$<TARGET_FILE:game>" "${CMAKE_CURRENT_BINARY_DIR}/payload"
    DEPENDS game VERBATIM)
add_custom_target(package DEPENDS "${CMAKE_CURRENT_BINARY_DIR}/payload")
''')
        subprocess.run(["cmake", "-S", str(cmake_source), "-B", str(cmake_build), "-G", "Ninja"],
                       check=True, stdout=subprocess.PIPE)
        subprocess.run(["cmake", "--build", str(cmake_build), "--target", "package"],
                       check=True, stdout=subprocess.PIPE)
        graph = NinjaTarget(cmake_build, "package")
        self.assertIn(cmake_build / "game", graph.outputs)
        self.assertIn(cmake_build / "payload", graph.outputs)
        self.assertNotIn(cmake_build / "build.ninja", graph.outputs)
        source = cmake_source / "main.c"
        self.preserved_edit(source, "int main(void) { return 19; }\n")
        outputs, unmapped = graph.plan([source])
        self.assertEqual(outputs, {cmake_build / "CMakeFiles/game.dir/main.c.o"})
        self.assertFalse(unmapped)
        graph.invalidate(outputs)
        subprocess.run(["cmake", "--build", str(cmake_build), "--target", "package"],
                       check=True, stdout=subprocess.PIPE)
        self.assertEqual(subprocess.run([cmake_build / "payload"]).returncode, 19)

    def test_hidden_header_edit_invalidates_depfile_consumers(self):
        header = self.source / "common.h"
        self.preserved_edit(header, "#define VALUE 23\n")
        graph = self.graph()
        outputs, unmapped = graph.plan([header])
        self.assertEqual(outputs, {self.build / "main.o", self.build / "value.o"})
        self.assertFalse(unmapped)
        graph.invalidate(outputs)
        self.run_ninja("package")
        self.assertEqual(subprocess.run([self.build / "game"]).returncode, 23)

    def test_asset_with_spaces(self):
        source = self.source / "asset file"
        self.preserved_edit(source, "changed")
        graph = self.graph()
        outputs, unmapped = graph.plan([source])
        self.assertEqual(outputs, {self.build / "asset"})
        self.assertFalse(unmapped)
        graph.invalidate(outputs)
        self.run_ninja("package")
        self.assertEqual((self.build / "asset").read_text(), "changed")

    def test_bootstrap_and_unknown_inputs_preserve_unrelated_outputs(self):
        graph = self.graph()
        self.assertEqual(graph.plan([]), (set(), set()))
        self.assertEqual(graph.plan(None), (graph.outputs, None))
        added = self.source / "new.h"
        added.write_text("new")
        outputs, unmapped = graph.plan([added])
        self.assertEqual(outputs, graph.outputs)
        self.assertEqual(unmapped, {added})
        key = self.build / "debug.keystore"
        before = key.stat()
        graph.invalidate(outputs)
        self.assertTrue(key.is_file())
        self.run_ninja("apk")
        self.assertEqual(key.stat().st_mtime_ns, before.st_mtime_ns)
        self.assertEqual(subprocess.run([self.build / "game"]).returncode, 17)

    def test_reject_unrelated_output_and_directory(self):
        graph = self.graph()
        with self.assertRaisesRegex(ValueError, "outside selected"):
            graph.invalidate({self.build / "debug.keystore"})
        asset = self.build / "asset"
        asset.unlink()
        asset.mkdir()
        with self.assertRaisesRegex(ValueError, "not a generated file"):
            graph.invalidate({asset, self.build / "value.o"})
        self.assertTrue((self.build / "value.o").is_file())


if __name__ == "__main__":
    unittest.main()
