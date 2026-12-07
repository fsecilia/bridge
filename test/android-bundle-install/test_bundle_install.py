#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Frank Secilia

"""Installer orchestration and archive checks with explicit Android tool doubles."""

import argparse
import hashlib
import io
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch
import zipfile

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "scripts"))
import bridge_android_install_bundle as installer


CERTIFICATE = b"development certificate specimen"
FINGERPRINT = hashlib.sha256(CERTIFICATE).hexdigest()


def apk_bytes(payload):
    stream = io.BytesIO()
    with zipfile.ZipFile(stream, "w") as archive:
        for name, content in payload.items():
            archive.writestr(name, content)
    return stream.getvalue()


class BundleInstallTest(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory(dir=Path.cwd())
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.abi = "arm64-v8a"
        self.pages = "4096"
        self.library = "lib/arm64-v8a/libmain.so"
        self.native = b"native library specimen"
        self.payload = {self.library: self.native}
        self.signer = FINGERPRINT
        self.failure = None
        self.commands = []
        self.args = argparse.Namespace(device_id="phone-specimen", abi=self.abi, require_16k=False)
        for name, filename in (("bundle", "signed.aab"), ("expected_fingerprint_file", "pin.sha256"),
                               ("keystore", "debug.keystore"), ("bundletool", "bundletool.jar"), ("adb", "adb"),
                               ("aapt2", "aapt2"), ("zipalign", "zipalign"), ("apksigner", "apksigner"),
                               ("output", "device.apks")):
            path = self.root / filename
            path.touch()
            setattr(self.args, name, path)
        self.args.expected_fingerprint_file.write_text("ab" * 32)
        self.args.output.write_bytes(b"previous successful result")
        with zipfile.ZipFile(self.args.bundle, "w") as archive:
            archive.writestr("base/" + self.library, self.native)
            archive.writestr("base/lib/x86_64/libmain.so", b"other ABI specimen")
        self.original_bundle = self.args.bundle.read_bytes()

    def run_double(self, command, *, capture=False):
        self.commands.append(command)
        if self.failure and self.failure in command:
            raise subprocess.CalledProcessError(7, command)
        name = Path(command[0]).name
        if name == "adb":
            self.assertEqual(command[1:3], ["-s", self.args.device_id])
            if command[-1] == "ro.product.cpu.abi":
                return self.abi.encode()
            if command[-1] == "PAGE_SIZE":
                return self.pages.encode()
        if name == "keytool":
            self.assertIn(str(self.args.keystore), command)
            return CERTIFICATE
        if name == "java":
            if "validate" in command:
                self.assertTrue(Path(next(x.split("=", 1)[1] for x in command if x.startswith("--bundle="))).is_file())
                return None
            if "build-apks" in command:
                self.assertIn(f"--device-id={self.args.device_id}", command)
                self.assertIn(f"--ks={self.args.keystore}", command)
                self.assertIn("--ks-key-alias=androiddebugkey", command)
                output = Path(next(x.split("=", 1)[1] for x in command if x.startswith("--output=")))
                with zipfile.ZipFile(output, "w") as archive:
                    archive.writestr("toc.pb", b"table specimen")
                    archive.writestr("splits/base-master.apk", apk_bytes({"classes.dex": b"dex specimen"}))
                    archive.writestr("splits/base-abi.apk", apk_bytes(self.payload))
                return None
            if "install-apks" in command:
                self.assertIn(f"--device-id={self.args.device_id}", command)
                return None
        if name == "zipalign":
            self.assertEqual(command[1:5], ["-c", "-P", "16", "4"])
            return None
        if name == "apksigner":
            return f"Signer #1 certificate SHA-256 digest: {self.signer}\n".encode()
        self.fail(f"Unexpected command: {command}")

    def invoke(self):
        def verify_snapshot(snapshot, expected):
            self.assertNotEqual(snapshot, self.args.bundle)
            self.assertEqual(snapshot.read_bytes(), self.original_bundle)
            self.assertEqual(expected, "AB" * 32)
        with patch.object(installer, "run", side_effect=self.run_double), \
             patch.object(installer, "verify", side_effect=verify_snapshot), \
             patch.object(installer, "find_tool", side_effect=lambda name: name):
            installer.install(self.args)

    def assert_not_installed(self):
        self.assertFalse(any("install-apks" in command for command in self.commands))
        self.assertEqual(self.args.output.read_bytes(), b"previous successful result")
        self.assertEqual(self.args.bundle.read_bytes(), self.original_bundle)
        self.assertFalse(list(self.root.glob("android-install-*")))

    def test_success_checks_before_install(self):
        self.invoke()
        self.assertIn("install-apks", self.commands[-1])
        self.assertEqual(sum(Path(command[0]).name == "zipalign" for command in self.commands), 2)
        self.assertEqual(sum(Path(command[0]).name == "apksigner" for command in self.commands), 2)
        with zipfile.ZipFile(self.args.output) as archive:
            self.assertIn("toc.pb", archive.namelist())
        self.assertEqual(self.args.bundle.read_bytes(), self.original_bundle)

    def test_x86_64_success(self):
        self.abi = self.args.abi = "x86_64"
        self.args.device_id = "emulator-specimen"
        self.payload = {"lib/x86_64/libmain.so": b"other ABI specimen"}
        self.invoke()
        self.assertIn("install-apks", self.commands[-1])

    def test_wrong_abi_and_page_size(self):
        self.abi = "x86_64"
        with self.assertRaisesRegex(ValueError, "reports ABI"):
            self.invoke()
        self.abi = self.args.abi
        self.args.require_16k = True
        with self.assertRaisesRegex(ValueError, "requires a 16 KB"):
            self.invoke()
        self.assert_not_installed()
        self.pages = "16384"
        self.invoke()

    def test_wrong_native_inventory_or_bytes(self):
        for payload in ({}, {self.library: b"changed"}, {"lib/x86_64/libmain.so": self.native},
                        {self.library: self.native, "lib/arm64-v8a/libextra.so": b"extra"}):
            with self.subTest(payload=payload):
                self.payload = payload
                with self.assertRaisesRegex(ValueError, "native library"):
                    self.invoke()
                self.assert_not_installed()

    def test_wrong_signer_and_tool_failure(self):
        self.signer = "cd" * 32
        with self.assertRaisesRegex(ValueError, "APK signer differs"):
            self.invoke()
        self.assert_not_installed()
        self.signer = FINGERPRINT
        self.failure = "-P"
        with self.assertRaises(subprocess.CalledProcessError):
            self.invoke()
        self.assert_not_installed()

    def test_install_failure_preserves_output_without_uninstall(self):
        self.failure = "install-apks"
        with self.assertRaises(subprocess.CalledProcessError):
            self.invoke()
        self.assertEqual(self.args.output.read_bytes(), b"previous successful result")
        self.assertFalse(any("uninstall" in command or "clear" in command for command in self.commands))
        self.assertFalse(list(self.root.glob("android-install-*")))

    def test_missing_keystore_fails(self):
        self.args.keystore.unlink()
        with self.assertRaises(FileNotFoundError):
            self.invoke()
        self.assert_not_installed()


if __name__ == "__main__":
    unittest.main()
