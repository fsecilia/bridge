#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Frank Secilia

"""Exercise the real build graph with real JDK/ZIP tools and explicit Android tool doubles."""

import hashlib
import json
import os
from pathlib import Path
import shutil
import ssl
import subprocess
import sys
import tempfile
import unittest
import zipfile

HERE = Path(__file__).resolve().parent
BRIDGE = HERE.parents[1]
CMAKE = sys.argv.pop(1)


class PackagingFixture(unittest.TestCase):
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


class PackagingTest(PackagingFixture):
    def test_release_asset_list(self):
        sys.path.insert(0, str(BRIDGE / "scripts"))
        from bridge_android_distribution import read_asset_list

        inventory = self.root / "expected assets.tsv"
        source = str(self.assets / "sound effect.wav")
        row = f"audio/sound effect.wav\t{source}\n"
        inventory.write_text(row, encoding="utf-8")
        self.assertEqual(read_asset_list(inventory), [("audio/sound effect.wav", source)])
        for contents, error in ((row + row, "duplicate expected production asset"),
                                ("audio/sound effect.wav\n", "separated by one tab"),
                                ("audio/sound effect.wav\trelative.wav\n", "must be absolute"),
                                ("\t" + source + "\n", "expected asset name")):
            with self.subTest(contents=contents):
                inventory.write_text(contents, encoding="utf-8")
                with self.assertRaisesRegex(ValueError, error):
                    read_asset_list(inventory)
        inventory.unlink()
        with self.assertRaises(FileNotFoundError):
            read_asset_list(inventory)

    def test_release_argument_file_reports_inventory_failure(self):
        # Exercise the real CMake-to-Python handoff without configuring an Android producer or obtaining a key.
        output = self.root / "release output"
        output.mkdir()
        artifact = output / "game.aab"
        completion = output / "manifest.json"
        inventory = self.root / "expected assets.tsv"
        inventory.write_text("malformed inventory\n", encoding="utf-8")
        args_file = self.root / "release args.txt"
        args = ["--source", str(self.root), "--staging", str(self.root / "staging"), "--cmake", CMAKE,
                "--producer-target", "game_native", "--producer", "arm64-v8a", "arm", str(self.root / "arm"),
                "--producer", "x86_64", "x64", str(self.root / "x64"), "--application-id", "com.example.game",
                "--version-name", "1.0", "--version-code", "7", "--min-api", "24", "--target-api", "35",
                "--compile-api", "36", "--expected-fingerprint-file", str(self.root / "pin.sha256"),
                "--asset-list", str(inventory), "--library", "libmain.so"]
        args_file.write_text("\n".join(args) + "\n", encoding="utf-8")
        artifact.write_bytes(b"prior artifact")
        completion.write_text("prior completion")
        self.run_command(CMAKE, f"-DOUTPUT_DIRECTORY={output}", "-DARTIFACT_FILENAME=game.aab",
                         f"-DPython3_EXECUTABLE={sys.executable}", f"-DARGS_FILE={args_file}", "-P",
                         BRIDGE / "scripts/bridge_android_distribution.cmake", error="separated by one tab")
        self.assertFalse(artifact.exists())
        self.assertFalse(completion.exists())

    def test_incremental_and_failure_paths(self):
        self.configure()
        operations = self.build_game()
        self.assert_operations(operations, dex=True, resources=True, apk=True)
        dex = next(command for command in operations if command[0] == "d8")
        link = next(command for command in operations if command[:2] == ["aapt2", "link"])
        self.assertEqual(dex[dex.index("--min-api") + 1], "24")
        self.assertEqual(link[link.index("--min-sdk-version") + 1], "24")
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


class NativeProducerTest(PackagingFixture):
    def setUp(self):
        super().setUp()
        self.clang = os.environ["BRIDGE_TEST_CLANG"]
        self.objcopy = os.environ["BRIDGE_TEST_OBJCOPY"]
        self.ndk = self.root / "ndk metadata fixture"
        (self.ndk / "meta").mkdir(parents=True)
        self.system_libs = self.ndk / "meta/system_libs.json"
        self.system_libs.write_text(json.dumps({"libc.so": "21"}))
        self.output = self.build / "native.zip"
        self.source = self.root / "probe.c"

    def build_elf(self, name, abi, *, source="int probe(int n) { return n * 3; }", debug=True,
                  alignment=16384, build_id=True, dependencies=()):
        self.source.write_text(source + "\n")
        triple = {"arm64-v8a": "aarch64", "x86_64": "x86_64"}[abi]
        self.run_command(self.clang, f"--target={triple}-linux-android24", "-shared", "-nostdlib", "-fuse-ld=lld",
                         "-fPIC", "-O2", "-DNDEBUG", "-g" if debug else "-g0",
                         "-Wl,--build-id" if build_id else "-Wl,--build-id=none",
                         f"-Wl,-z,max-page-size={alignment}", f"-Wl,-soname,{name}",
                         "-Wl,--no-undefined", self.source, *[self.native / dep for dep in dependencies],
                         "-o", self.native / name)

    def configure_producer(self, abi, *args):
        self.configure("-DWITH_NATIVE_PRODUCER=ON", "-DCMAKE_BUILD_TYPE=RelWithDebInfo",
                       f"-DCMAKE_ANDROID_ARCH_ABI={abi}", f"-DCMAKE_ANDROID_NDK={self.ndk}",
                       f"-DCMAKE_OBJCOPY={self.objcopy}", *args)

    def build_producer(self, error=None):
        self.log.write_text("")
        result = self.run_command(CMAKE, "--build", self.build, "--target", "game_native", error=error)
        operations = [json.loads(line) for line in self.log.read_text().splitlines()]
        self.assertFalse(any(command[0] in ("apksigner", "zipalign") or command[:2] == ["aapt2", "link"]
                             for command in operations), operations)
        self.assertFalse(self.apk.exists())
        self.assertFalse(self.key.exists())
        return result, operations

    def build_libraries(self, abi):
        self.build_elf("libextra.so", abi, source="int extra(int n) { return n * 3; }")
        self.build_elf("libSDL3.so", abi)
        self.build_elf("libgame.so", abi, source="extern int extra(int); int game(int n) { return extra(n); }",
                       dependencies=("libextra.so",))

    def assert_export(self, abi):
        originals = {"libmain.so": "libgame.so", "libSDL3.so": "libSDL3.so", "libextra.so": "libextra.so"}
        with zipfile.ZipFile(self.output) as archive:
            report = json.loads(archive.read("producer.json"))
            self.assertEqual(report["abi"], abi)
            self.assertEqual(report["identity"], {"application_id": "com.example.game", "version_name": "1.0",
                                                   "version_code": 7, "min_api": 24, "target_api": 35, "compile_api": 36})
            self.assertEqual(set(report["common_files"]), {"AndroidManifest.xml", "dex/classes.dex", "assets/asset.txt",
                *[f"res/{path.relative_to(self.package / 'res').as_posix()}" for path in (self.package / "res").rglob("*") if path.is_file()]})
            self.assertEqual(len(report["java_sources"]), 2)
            for name, value in report["common_files"].items():
                self.assertEqual(hashlib.sha256(archive.read(name)).hexdigest(), value)
            self.assertEqual({entry["name"] for entry in report["libraries"]}, set(originals))
            for entry in report["libraries"]:
                name = entry["name"]
                original = (self.native / originals[name]).read_bytes()
                self.assertEqual(archive.read(entry["symbols"]), original)
                self.assertEqual(entry["symbols_sha256"], hashlib.sha256(original).hexdigest())
                runtime = archive.read(entry["runtime"])
                self.assertLess(len(runtime), len(original))
                self.assertEqual(entry["runtime_sha256"], hashlib.sha256(runtime).hexdigest())
                self.assertTrue(entry["dwarf_sections"])
                self.assertEqual(entry["min_load_alignment"], 16384)
                if name == "libmain.so":
                    self.assertIn("libextra.so", entry["needed"])
                # Independent verification using the real object tool's section-dump operation.
                runtime_file = self.root / "runtime.so"
                runtime_file.write_bytes(runtime)
                note = self.root / "build-id.note"
                self.run_command(self.objcopy, "--dump-section", f".note.gnu.build-id={note}", runtime_file)
                self.assertIn(bytes.fromhex(entry["build_id"]), note.read_bytes())
            return report

    def test_real_elf_exports_for_both_abis(self):
        self.system_libs.write_text(json.dumps({"libc.so": "21", "libm.so": "21"}))
        for abi in ("arm64-v8a", "x86_64"):
            with self.subTest(abi=abi):
                self.build_libraries(abi)
                # Link against a fixture with the system library's SONAME, not an actual NDK library.
                self.build_elf("libm.so", abi, source="int math_probe(int n) { return n; }")
                self.build_elf("libSDL3.so", abi, source="extern int math_probe(int); int probe(int n) { return math_probe(n); }",
                               dependencies=("libm.so",))
                (self.native / "libm.so").unlink()
                hashes = {path.name: hashlib.sha256(path.read_bytes()).digest() for path in self.native.iterdir()}
                self.configure_producer(abi)
                self.build_producer()
                report = self.assert_export(abi)
                sdl = next(entry for entry in report["libraries"] if entry["name"] == "libSDL3.so")
                self.assertIn("libm.so", sdl["needed"])
                self.assertEqual(hashes, {path.name: hashlib.sha256(path.read_bytes()).digest() for path in self.native.iterdir()})
                _, operations = self.build_producer()
                self.assertEqual(operations, [])
        (self.package / "res/values/colors.xml").unlink()
        _, operations = self.build_producer()
        self.assertTrue(any(command[:2] == ["aapt2", "compile"] for command in operations))
        self.assert_export("x86_64")
        (self.assets / "asset.txt").unlink()
        (self.assets / "replacement.txt").write_text("replacement")
        self.output.write_bytes(b"stale or damaged producer archive")
        self.build_producer()
        with zipfile.ZipFile(self.output) as archive:
            self.assertNotIn("assets/asset.txt", archive.namelist())
            self.assertEqual(archive.read("assets/replacement.txt"), b"replacement")

    def test_elf_failures_and_missing_symbols(self):
        abi = "arm64-v8a"
        self.build_libraries(abi)
        self.configure_producer(abi)
        self.build_producer()
        good = self.output.read_bytes()
        for options, error in [
            ({"abi": "x86_64"}, "ELF architecture does not match"),
            ({"alignment": 4096}, "not 16 KB page aligned"),
            ({"build_id": False}, "expected exactly one GNU build ID"),
            ({"debug": False}, "application library lacks DWARF"),
        ]:
            with self.subTest(error=error):
                self.build_elf("libgame.so", **{"abi": abi, **options})
                self.build_producer(error=error)
                self.assertEqual(self.output.read_bytes(), good)
        self.build_libraries(abi)
        self.build_elf("libextra.so", abi, source="int extra(int n) { return n * 3; }", debug=False)
        result, _ = self.build_producer()
        self.assertIn("dependency lacks DWARF", result)
        with zipfile.ZipFile(self.output) as archive:
            report = json.loads(archive.read("producer.json"))
            self.assertFalse(next(entry for entry in report["libraries"] if entry["name"] == "libextra.so")["dwarf_sections"])
        self.build_elf("libmissing.so", abi, source="int missing(int n) { return n; }")
        self.build_elf("libgame.so", abi, source="extern int missing(int); int game(int n) { return missing(n); }",
                       dependencies=("libmissing.so",))
        good = self.output.read_bytes()
        result, _ = self.build_producer(error="runtime dependency libmissing.so is not packaged and is absent from")
        self.assertIn(f"{self.system_libs} (minSdk 24)", result)
        self.assertEqual(self.output.read_bytes(), good)
        self.system_libs.write_text(json.dumps({"libc.so": "21", "libmissing.so": "26"}))
        result, _ = self.build_producer(error="runtime dependency libmissing.so requires API 26")
        self.assertIn(f"according to {self.system_libs}, but minSdk is 24", result)
        self.assertEqual(self.output.read_bytes(), good)
        self.system_libs.write_text(json.dumps({"libc.so": "21", "libmissing.so": "24"}))
        self.build_producer()
        self.system_libs.write_text(json.dumps({"libc.so": "21", "libextra.so": "21"}))
        self.build_producer(error="shadows an Android system library")
        self.system_libs.write_text(json.dumps({"libc.so": "21"}))
        self.build_libraries(abi)
        (self.native / "libgame.so").write_bytes(b"not ELF")
        self.build_producer(error="expected little-endian ELF64")
        self.build_libraries(abi)
        manifest = self.package / "AndroidManifest.xml"
        manifest.write_text(manifest.read_text().replace('debuggable="false"', 'debuggable="true"'))
        self.build_producer(error="requires an explicitly non-debuggable Android manifest")


    def test_system_library_metadata(self):
        abi = "arm64-v8a"
        self.build_libraries(abi)
        self.configure_producer(abi)
        self.build_producer()
        good = self.output.read_bytes()
        for api in ("0", "-1", "21.0", " 21", "٢١", "current", True, None, 0, -1, 21.0, []):
            with self.subTest(api=api):
                self.system_libs.write_text(json.dumps({"libc.so": api}))
                self.build_producer(error="invalid NDK system library API level for libc.so")
                self.assertEqual(self.output.read_bytes(), good)
        for data, error in [
            ("{}", "expected a nonempty object"),
            ("[]", "expected a nonempty object"),
            ('{"libc.so":', "invalid NDK system library metadata"),
            ('{"libc.so": "21", "libc.so": "24"}', "duplicate NDK system library"),
            ('{"libc": "21"}', "invalid NDK system library name"),
        ]:
            with self.subTest(data=data):
                self.system_libs.write_text(data)
                self.build_producer(error=error)
                self.assertEqual(self.output.read_bytes(), good)
        self.system_libs.write_text(json.dumps({"libc.so": 21}))
        self.build_producer()
        self.assert_export(abi)

    def test_stripping_failure_and_wrong_output(self):
        abi = "arm64-v8a"
        self.build_libraries(abi)
        self.configure_producer(abi)
        self.build_producer()
        good = self.output.read_bytes()
        unrelated = self.root / "unrelated.so"
        self.run_command(self.objcopy, "--strip-unneeded", self.native / "libextra.so", unrelated)
        wrapper = self.root / "objcopy-wrapper"
        wrapper.write_text(f"#!{sys.executable}\nimport shutil, subprocess, sys\n"
                           f"if sys.argv[1] == '--version':\n"
                           f"    sys.exit(subprocess.call([{self.objcopy!r}, '--version']))\n"
                           f"shutil.copyfile({str(unrelated)!r}, sys.argv[-1])\n")
        wrapper.chmod(0o700)
        self.configure_producer(abi, f"-DCMAKE_OBJCOPY={wrapper}")
        self.build_producer(error="stripping changed ELF build_id")
        self.assertEqual(self.output.read_bytes(), good)
        wrapper.write_text(f"#!{sys.executable}\nimport subprocess, sys\n"
                           f"if sys.argv[1] == '--version':\n"
                           f"    sys.exit(subprocess.call([{self.objcopy!r}, '--version']))\n"
                           "sys.exit(17)\n")
        self.build_producer(error="returned non-zero exit status 17")
        self.assertEqual(self.output.read_bytes(), good)

    def test_bundle_tool_selection(self):
        descriptions = []
        for abi in ("arm64-v8a", "x86_64"):
            self.build_libraries(abi)
            self.configure_producer(abi)
            self.build_producer()
            archive = self.root / f"{abi}.zip"
            description = archive.with_name(archive.name + ".tools.json")
            shutil.copyfile(self.output, archive)
            shutil.copyfile(self.output.with_name(self.output.name + ".tools.json"), description)
            descriptions.append(description)
        for name in ("aapt2-bundle", "java-bundle"):
            path = self.root / name
            shutil.copyfile(HERE / "bundle_tool_double.py", path)
            path.chmod(0o700)
        jar = self.root / "bundletool-fixture.jar"
        jar.write_text("not a real bundletool JAR")
        command = [sys.executable, BRIDGE / "scripts/bridge_android_bundle_tools.py",
                   "--aapt2", self.root / "aapt2-bundle", "--java", self.root / "java-bundle",
                   "--bundletool", jar, "--compile-api", "36"]

        def resolve(paths=descriptions, error=None, **env):
            return self.run_command(*command, *[arg for path in paths for arg in ("--producer-tools", path)],
                                    error=error, **env)

        report = json.loads(resolve())
        self.assertEqual(report["bundletool"]["version"], "1.18.3")
        self.assertEqual(report["android_jar"]["path"], str(self.root / "sdk/platforms/android-36/android.jar"))
        self.assertEqual(report["objcopy"]["path"], self.objcopy)
        self.assertEqual(set(report["producers"]), {"arm64-v8a", "x86_64"})
        # Exercise the same CMake entry point used by the compiler-free host coordinator.
        host_bin = self.root / "host tools"
        host_bin.mkdir()
        shutil.copyfile(self.root / "java-bundle", host_bin / "java")
        (host_bin / "java").chmod(0o700)
        cmake_command = [CMAKE, "-DCOMPILE_API=36", f"-DPRODUCER_TOOLS={';'.join(map(str, descriptions))}",
                         f"-DPython3_EXECUTABLE={sys.executable}"]
        script = BRIDGE / "scripts/bridge_android_bundle_tools.cmake"
        aapt2_path = str(self.root / "aapt2-bundle")
        env_paths = {"BRIDGE_ANDROID_BUNDLE_AAPT2": aapt2_path, "BRIDGE_ANDROID_BUNDLETOOL_JAR": str(jar)}
        def cmake_resolve(*overrides, error=None, **env):
            return self.run_command(*cmake_command, *overrides, "-P", script, error=error,
                                    **dict(env_paths, PATH=f"{host_bin}{os.pathsep}{self.env['PATH']}", **env))

        def cmake_report(*overrides, **env):
            result = cmake_resolve(*overrides, **env)
            # FindPython3 prints a status line before the JSON report.
            return json.loads(result[result.index("{\n"):])

        expected = dict(report, java=dict(report["java"], path=str(host_bin / "java")))
        for overrides in ((), ("-DAAPT2=", "-DBUNDLETOOL="),
                          (f"-DAAPT2={aapt2_path}", f"-DBUNDLETOOL={jar}")):
            self.assertEqual(cmake_report(*overrides), expected)
        self.assertEqual(cmake_report(f"-DAAPT2={aapt2_path}",
                                      BRIDGE_ANDROID_BUNDLE_AAPT2="invalid"), expected)
        self.assertEqual(cmake_report(f"-DBUNDLETOOL={jar}",
                                      BRIDGE_ANDROID_BUNDLETOOL_JAR="invalid"), expected)
        cmake_resolve("-DAAPT2=invalid", error="an explicit absolute path is required")
        cmake_resolve("-DBUNDLETOOL=invalid", error="an explicit absolute path is required")
        for variable in env_paths:
            cmake_resolve(error=variable, **{variable: ""})
        aapt2 = self.root / "aapt2-bundle"
        aapt2.chmod(0o600)
        resolve(error="not executable")
        aapt2.chmod(0o700)
        resolve([descriptions[0], descriptions[0]], error="duplicate producer tool ABI")
        resolve([descriptions[0]], error="exactly two")
        resolve(error="bundletool 1.17.0 or newer", FIXTURE_BUNDLETOOL_VERSION="1.16.0")
        resolve(error="bundletool 1.17.0 or newer", FIXTURE_BUNDLETOOL_VERSION="unrecognized")
        data = descriptions[1].read_bytes()
        descriptions[1].write_bytes(b'{"schema": 1, ' + data.lstrip()[1:])
        resolve(error=f"{descriptions[1]}: duplicate JSON key: schema")
        descriptions[1].write_bytes(data)
        modified = json.loads(data)
        modified["compile_api"] = 35
        descriptions[1].write_text(json.dumps(modified))
        resolve(error="compile API differs")
        descriptions[1].write_bytes(data)
        archive = self.root / "x86_64.zip"
        original = archive.read_bytes()
        archive.write_bytes(b"stale or mismatched archive")
        resolve(error="archive and tool description disagree")
        archive.write_bytes(original)
        sdk = self.root / "sdk/platforms/android-36/android.jar"
        sdk.write_bytes(b"changed SDK")
        resolve(error="producer tool changed: android_jar")

    def test_bundle_assembly_and_failure_paths(self):
        producers = []
        for abi in ("arm64-v8a", "x86_64"):
            self.build_libraries(abi)
            self.configure_producer(abi)
            self.build_producer()
            path = self.root / f"{abi}.zip"
            shutil.copyfile(self.output, path)
            producers.append(path)
        for name in ("aapt2-bundle", "java-bundle"):
            path = self.root / name
            shutil.copyfile(HERE / "bundle_tool_double.py", path)
            path.chmod(0o700)
        jar = self.root / "bundletool-fixture.jar"
        jar.write_text("not a real bundletool JAR")
        output = self.build / "unsigned.aab"
        command = [sys.executable, BRIDGE / "scripts/bridge_android_bundle.py", "--output", output,
                   "--aapt2", self.root / "aapt2-bundle", "--java", self.root / "java-bundle", "--bundletool", jar,
                   "--objcopy", self.objcopy, "--android-jar", self.root / "sdk/platforms/android-36/android.jar",
                   "--application-id", "com.example.game", "--version-name", "1.0", "--version-code", "7",
                   "--min-api", "24", "--target-api", "35", "--compile-api", "36"]
        def assemble(paths=producers, error=None, **env):
            return self.run_command(*command, *[arg for path in paths for arg in ("--producer", path)], error=error, **env)

        assemble()
        good = output.read_bytes()
        with zipfile.ZipFile(output) as archive:
            for path in producers:
                with zipfile.ZipFile(path) as producer:
                    report = json.loads(producer.read("producer.json"))
                    for lib in report["libraries"]:
                        self.assertEqual(archive.read("base/" + lib["runtime"]), producer.read(lib["runtime"]))
                        debug = self.root / "debug.dbg"
                        debug.write_bytes(archive.read(f"BUNDLE-METADATA/com.android.tools.build.debugsymbols/{report['abi']}/{lib['name']}.dbg"))
                        note = self.root / "debug.note"
                        self.run_command(self.objcopy, "--dump-section", f".note.gnu.build-id={note}", debug)
                        self.assertIn(bytes.fromhex(lib["build_id"]), note.read_bytes())
            self.assertEqual(archive.read("base/assets/asset.txt"), b"asset")
        for failure, error in (("no-proto", "did not produce protobuf"), ("validate", "returned non-zero exit status 17"),
                               ("alignment", "16 KB"), ("manifest", "final bundle manifest identity mismatch"),
                               ("changed-payload", "bundle payload changed"), ("missing-symbols", "unexpected bundle inventory"),
                               ("extra-module", "unexpected bundle inventory")):
            with self.subTest(failure=failure):
                assemble(error=error, FIXTURE_BUNDLE_FAILURE=failure)
                self.assertEqual(output.read_bytes(), good)
        assemble([producers[0], producers[0]], error="duplicate ABI")
        assemble([producers[0]], error="exactly two")
        changed = self.root / "changed.zip"
        def mutate(transform):
            with zipfile.ZipFile(producers[1]) as source:
                files = {name: source.read(name) for name in source.namelist()}
            transform(files)
            with zipfile.ZipFile(changed, "w") as archive:
                for name, data in files.items():
                    archive.writestr(name, data)
        mutate(lambda files: files.update({"assets/asset.txt": b"tampered"}))
        assemble([producers[0], changed], error="digest mismatch")
        def change_asset(files):
            files["assets/asset.txt"] = b"different asset"
            report = json.loads(files["producer.json"])
            report["common_files"]["assets/asset.txt"] = hashlib.sha256(files["assets/asset.txt"]).hexdigest()
            files["producer.json"] = json.dumps(report).encode()
        mutate(change_asset)
        assemble([producers[0], changed], error="cross-ABI mismatch: common_files")
        mutate(lambda files: files.update({"../escape": b"unsafe"}))
        assemble([producers[0], changed], error="unsafe ZIP entry")
        mutate(lambda files: files.update({"test/dex/classes.dex": b"unexpected"}))
        assemble([producers[0], changed], error="undeclared ZIP entries")
        self.assertEqual(output.read_bytes(), good)


    def test_coordinated_distribution(self):
        # Real producer ZIPs, objcopy, and JDK signatures. The producer delegation uses an explicit CMake command
        # double; AAPT2 and bundletool use the same controlled archive specimens as the assembly test.
        source = self.root / "source tree"
        source.mkdir()
        fixtures = self.root / "exports"
        fixtures.mkdir()
        producers = []
        for abi in ("arm64-v8a", "x86_64"):
            self.build_libraries(abi)
            self.configure_producer(abi, f"-DCMAKE_CXX_COMPILER={self.clang}")
            self.build_producer()
            folder = fixtures / abi
            folder.mkdir()
            shutil.copyfile(self.output, folder / "android-native-inputs.zip")
            shutil.copyfile(self.output.with_name(self.output.name + ".tools.json"),
                            folder / "android-native-inputs.zip.tools.json")
            producers.extend(("--producer", abi, abi, str(source / "build" / abi)))
        fake_cmake = self.root / "cmake-fixture"
        fake_cmake.write_text(f"#!{sys.executable}\n" + r"""import os, pathlib, shutil, sys
assert 'BRIDGE_ANDROID_SIGNING_PASSWORD' not in os.environ
args = sys.argv[1:]
if args == ['--version']:
    print('CMake coordinator fixture')
    sys.exit(0)
abi = args[args.index('--preset') + 1]
tree = pathlib.Path.cwd() / 'build' / abi
if args[0] == '--preset':
    if os.getenv('FIXTURE_COORDINATOR_FAILURE') == 'configure':
        sys.exit(31)
    tree.mkdir(parents=True, exist_ok=True)
    (tree / 'CMakeCache.txt').write_text('CMAKE_HOME_DIRECTORY:INTERNAL=' + str(pathlib.Path.cwd()) +
                                       '\nCMAKE_BUILD_TYPE:STRING=RelWithDebInfo\n')
else:
    assert args == ['--build', '--preset', abi, '--target', 'game_native']
    if os.getenv('FIXTURE_COORDINATOR_FAILURE') == 'build':
        sys.exit(32)
    for path in (pathlib.Path(os.environ['FIXTURE_EXPORTS']) / abi).iterdir():
        shutil.copyfile(path, tree / path.name)
""")
        fake_cmake.chmod(0o700)
        host_bin = self.root / "host tools"
        host_bin.mkdir()
        java = shutil.which("java")
        java_wrapper = host_bin / "java"
        java_double = self.root / "java-bundle"
        shutil.copyfile(HERE / "bundle_tool_double.py", java_double)
        java_double.chmod(0o700)
        java_wrapper.write_text(f"#!{sys.executable}\nimport os, sys\n"
                                f"tool = {str(java_double)!r} if sys.argv[1] == '-jar' else {java!r}\n"
                                "os.execv(tool, [tool, *sys.argv[1:]])\n")
        java_wrapper.chmod(0o700)
        aapt2 = self.root / "aapt2-bundle"
        shutil.copyfile(HERE / "bundle_tool_double.py", aapt2)
        aapt2.chmod(0o700)
        jar = self.root / "bundletool-fixture.jar"
        jar.write_text("not a real bundletool JAR")
        password = "disposable-distribution-fixture"
        credentials = self.root / "upload identity"
        self.run_command(sys.executable, BRIDGE / "scripts/bridge_android_upload_key.py", "provision", credentials,
                         "--application-id", "com.example.game", BRIDGE_ANDROID_SIGNING_PASSWORD=password)
        pin = self.root / "pin.sha256"
        public_certificate = source / "certificate.pem"
        (credentials / "certificate.pem").rename(public_certificate)
        certificate = ssl.PEM_cert_to_DER_cert(public_certificate.read_text())
        pin.write_text(hashlib.sha256(certificate).hexdigest())
        output = self.root / "publication"
        artifact = output / "game.aab"
        completion = output / "manifest.json"
        inventory = self.root / "expected assets.tsv"
        inventory.write_text(f"asset.txt\t{self.assets / 'asset.txt'}\n", encoding="utf-8")
        args_file = self.root / "release args.txt"
        args = ["--source", str(source), "--staging", str(self.root / "staging"), "--cmake", str(fake_cmake),
                "--producer-target", "game_native", *producers, "--application-id", "com.example.game",
                "--version-name", "1.0", "--version-code", "7", "--min-api", "24", "--target-api", "35",
                "--compile-api", "36", "--expected-fingerprint-file", str(pin), "--certificate-file", str(public_certificate),
                "--asset-list", str(inventory), "--library", "libmain.so", "--library", "libSDL3.so",
                "--library", "libextra.so", "--activity", "org.libsdl.app.SDLActivity", "--gles", "0x00030000"]
        args_file.write_text("\n".join(args) + "\n", encoding="utf-8")
        environment = {"PATH": f"{host_bin}{os.pathsep}{self.env['PATH']}", "FIXTURE_EXPORTS": str(fixtures),
                       "BRIDGE_ANDROID_BUNDLE_AAPT2": str(aapt2), "BRIDGE_ANDROID_BUNDLETOOL_JAR": str(jar),
                       "BRIDGE_ANDROID_SIGNING_DIRECTORY": str(credentials), "BRIDGE_ANDROID_SIGNING_PASSWORD": password}

        def publish(error=None, **overrides):
            result = self.run_command(CMAKE, f"-DOUTPUT_DIRECTORY={output}", "-DARTIFACT_FILENAME=game.aab",
                                      f"-DPython3_EXECUTABLE={sys.executable}", f"-DARGS_FILE={args_file}", "-P",
                                      BRIDGE / "scripts/bridge_android_distribution.cmake", error=error,
                                      **dict(environment, **overrides))
            self.assertNotIn(password, result)
            if error:
                self.assertFalse(completion.exists())
                self.assertFalse(artifact.exists())
            return result

        publish()
        report = json.loads(completion.read_text())
        self.assertEqual(report["artifacts"][0]["sha256"], hashlib.sha256(artifact.read_bytes()).hexdigest())
        self.assertEqual(report["signing"]["certificate_sha256"].lower().replace(":", ""), pin.read_text())
        self.assertEqual(report["android"]["version_code"], 7)
        self.assertEqual(report["validation"]["device_installation"], "not_run")
        self.assertEqual(set(report["tools"]["native_builds"]), {"arm64-v8a", "x86_64"})
        self.assertNotIn(password, completion.read_text())
        good = artifact.read_bytes(), completion.read_bytes()
        for overrides, error in (({"FIXTURE_COORDINATOR_FAILURE": "configure"}, "exit status 31"),
                                 ({"FIXTURE_COORDINATOR_FAILURE": "build"}, "exit status 32"),
                                 ({"FIXTURE_BUNDLE_FAILURE": "no-proto"}, "did not produce protobuf"),
                                 ({"BRIDGE_ANDROID_SIGNING_PASSWORD": "wrong-password"}, "operation failed"),
                                 ({"FIXTURE_BUNDLE_FAILURE": "signed-validate"}, "exit status 17")):
            with self.subTest(overrides=overrides):
                artifact.write_bytes(good[0])
                completion.write_bytes(good[1])
                publish(error=error, **overrides)
        # Common inputs may agree across both ABIs yet be wrong for the shipping product.
        (self.assets / "asset.txt").write_text("changed authored asset")
        publish(error="production asset differs")
        (self.assets / "asset.txt").write_text("asset")
        publish()
        self.assertTrue(completion.is_file())


if __name__ == "__main__":
    if len(sys.argv) == 1:
        sys.argv.append("PackagingTest")
    unittest.main()
