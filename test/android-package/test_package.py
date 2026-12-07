#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Frank Secilia

"""Exercise the real build graph with real JDK/ZIP tools and explicit Android tool doubles."""

import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
import zipfile

HERE = Path(__file__).resolve().parent
BRIDGE = HERE.parents[1]
CMAKE = sys.argv.pop(1)


class PackagingTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="bridge packaging ")
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.build = self.root / "build"
        self.package = self.build / "game-package"
        self.apk = self.build / "game.apk"
        self.key = self.package / "debug.keystore"
        self.tools = self.root / "sdk/build-tools/36.0.0"
        self.tools.mkdir(parents=True)
        for tool in ("d8", "aapt2", "zipalign", "apksigner"):
            path = self.tools / tool
            shutil.copyfile(HERE / "tool_double.py", path)
            path.chmod(0o700)
        android_jar = self.root / "sdk/platforms/android-36/android.jar"
        android_jar.parent.mkdir(parents=True)
        with zipfile.ZipFile(android_jar, "w") as jar:
            jar.writestr("fixture.txt", "not an Android SDK")
        self.java = self.root / "sdl/android-project/app/src/main/java/org/libsdl/app"
        self.java.mkdir(parents=True)
        (self.java / "SDLActivity.java").write_text("package org.libsdl.app; public class SDLActivity {}\n")
        (self.java / "Extra.java").write_text("package org.libsdl.app; class Extra {}\n")
        self.assets = self.root / "assets"
        self.assets.mkdir()
        (self.assets / "asset.txt").write_text("asset")
        self.native = self.root / "native"
        self.native.mkdir()
        for name in ("libgame.so", "libSDL3.so", "libextra.so"):
            (self.native / name).write_text(name)
        self.log = self.root / "tools.jsonl"
        self.env = dict(os.environ, ANDROID_HOME=str(self.root / "sdk"), FIXTURE_LOG=str(self.log))
        self.env.pop("ANDROID_SDK_ROOT", None)
        self.run_command(sys.executable, BRIDGE / "test/application/make_icons.py", self.root / "icons")

    def run_command(self, *args, error=None, **env):
        result = subprocess.run([str(arg) for arg in args], env=dict(self.env, **env),
                                stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, timeout=60)
        if error is None:
            self.assertEqual(result.returncode, 0, result.stdout)
        else:
            self.assertNotEqual(result.returncode, 0, result.stdout)
            self.assertIn(error, result.stdout)
        return result.stdout

    def configure(self, *args):
        self.run_command(CMAKE, "-S", HERE, "-B", self.build, "-G", "Ninja", f"-DBRIDGE_SOURCE_DIR={BRIDGE}",
                         f"-DFIXTURE={self.root}", f"-DPython3_EXECUTABLE={sys.executable}",
                         "-DWITH_ICONS=ON", "-DEXTRA_NAME=libextra.so", *args)

    def build_game(self, error=None, **env):
        self.log.write_text("")
        self.run_command(CMAKE, "--build", self.build, "--target", "game", error=error, **env)
        return [json.loads(line) for line in self.log.read_text().splitlines()]

    def entries(self):
        with zipfile.ZipFile(self.apk) as archive:
            return {name: archive.read(name) for name in archive.namelist() if not name.endswith("/")}

    def assert_operations(self, operations, *, dex, resources, apk):
        self.assertEqual(sum(command[0] == "d8" for command in operations), int(dex), operations)
        self.assertEqual(sum(command[:2] == ["aapt2", "compile"] for command in operations), int(resources), operations)
        self.assertEqual(sum(command[:2] == ["aapt2", "link"] for command in operations), int(apk), operations)
        self.assertEqual(sum(command[:2] == ["apksigner", "verify"] for command in operations), int(apk), operations)

    def test_incremental_and_failure_paths(self):
        self.configure()
        self.assert_operations(self.build_game(), dex=True, resources=True, apk=True)
        entries = self.entries()
        self.assertEqual(entries["fixture-format"], b"binary")
        self.assertEqual(entries["lib/arm64-v8a/libmain.so"], b"libgame.so")
        self.assertEqual(entries["lib/arm64-v8a/libSDL3.so"], b"libSDL3.so")
        self.assertEqual(entries["lib/arm64-v8a/libextra.so"], b"libextra.so")
        self.assertEqual(entries["assets/asset.txt"], b"asset")
        self.assertIn("classes.dex", entries)
        self.assertIn("fixture-res/values_colors.arsc.flat", entries)
        self.assertTrue(Path(str(self.apk) + ".idsig").is_file())
        key_hash = hashlib.sha256(self.key.read_bytes()).digest()
        self.assert_operations(self.build_game(), dex=False, resources=False, apk=False)
        (self.native / "libgame.so").write_text("changed native")
        self.assert_operations(self.build_game(), dex=False, resources=False, apk=True)
        self.assertEqual(self.entries()["lib/arm64-v8a/libmain.so"], b"changed native")
        (self.assets / "asset.txt").unlink()
        (self.assets / "new.txt").write_text("new asset")
        self.assert_operations(self.build_game(), dex=False, resources=False, apk=True)
        self.assertNotIn("assets/asset.txt", self.entries())
        self.assertEqual(self.entries()["assets/new.txt"], b"new asset")
        (self.java / "Extra.java").unlink()
        self.assert_operations(self.build_game(), dex=True, resources=True, apk=True)
        with zipfile.ZipFile(self.package / "classes.jar") as jar:
            self.assertNotIn("org/libsdl/app/Extra.class", jar.namelist())
        (self.package / "compiled/values_colors.arsc.flat").unlink()
        self.assert_operations(self.build_game(), dex=False, resources=True, apk=True)
        (self.tools / "d8").touch()
        self.assert_operations(self.build_game(), dex=True, resources=False, apk=True)
        old = self.apk.read_bytes()
        (self.native / "libgame.so").write_text("next native")
        self.build_game(error="Child return code: 23", FIXTURE_VERIFY_FAIL="1")
        self.assertEqual(self.apk.read_bytes(), old)
        self.assert_operations(self.build_game(), dex=False, resources=False, apk=True)
        self.assertEqual(self.entries()["lib/arm64-v8a/libmain.so"], b"next native")
        (self.tools / "d8").touch()
        self.build_game(error="requires exactly classes.dex", FIXTURE_MULTIDEX="1")
        self.build_game(error="Child return code: 19", FIXTURE_D8_FAIL="1")
        self.assert_operations(self.build_game(), dex=True, resources=False, apk=True)
        (self.tools / "aapt2").touch()
        self.build_game(error="Child return code: 21", FIXTURE_COMPILE_FAIL="1")
        self.assert_operations(self.build_game(), dex=False, resources=True, apk=True)
        self.assertEqual(hashlib.sha256(self.key.read_bytes()).digest(), key_hash)
        self.key.unlink()
        self.assert_operations(self.build_game(), dex=False, resources=False, apk=True)
        self.assertNotEqual(hashlib.sha256(self.key.read_bytes()).digest(), key_hash)
        self.run_command(CMAKE, f"-DINPUTS={self.package / 'inputs-.cmake'}", "-DOPERATION=protobuf-resources",
                         "-P", BRIDGE / "scripts/bridge_android_package.cmake")
        with zipfile.ZipFile(self.package / "resources-proto.apk") as archive:
            self.assertEqual(archive.read("fixture-format"), b"protobuf")
        self.configure("-DWITH_ICONS=OFF")
        self.assert_operations(self.build_game(), dex=True, resources=False, apk=True)
        self.assertFalse(any(name.startswith("fixture-res/") for name in self.entries()))
        self.configure("-DWITH_ICONS=OFF", "-DEXTRA_NAME=libSDL3.so")
        self.build_game(error="Android runtime library name collision: libSDL3.so")


if __name__ == "__main__":
    unittest.main()
