#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Frank Secilia

"""Real JDK signing tests on AAB-shaped ZIP specimens, not valid Android bundles."""

import hashlib
import os
from pathlib import Path
import ssl
import subprocess
import sys
import tempfile
import unittest
import warnings
import zipfile

SCRIPTS = Path(__file__).resolve().parents[2] / "scripts"
PASSWORD = "disposable-bundle-signing-fixture"
PASSWORD_ENV = "BRIDGE_ANDROID_SIGNING_PASSWORD"
DIRECTORY_ENV = "BRIDGE_ANDROID_SIGNING_DIRECTORY"
PAYLOAD = {
    "BundleConfig.pb": b"configuration specimen",
    "base/manifest/AndroidManifest.xml": b"manifest specimen",
    "base/resources.pb": b"resource specimen",
    "base/dex/classes.dex": b"dex specimen",
    "base/lib/arm64-v8a/libmain.so": b"native specimen",
    "base/lib/x86_64/libmain.so": b"other native specimen",
    "BUNDLE-METADATA/com.android.tools.build.debugsymbols/arm64-v8a/libmain.so.dbg": b"symbols specimen",
}


class BundleSignatureTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temp = tempfile.TemporaryDirectory(dir=Path.cwd())
        cls.addClassCleanup(cls.temp.cleanup)
        cls.root = Path(cls.temp.name)
        cls.environment = os.environ.copy()
        cls.environment[PASSWORD_ENV] = PASSWORD
        for name in ("identity", "other"):
            directory = cls.root / name
            subprocess.run([sys.executable, str(SCRIPTS / "bridge_android_upload_key.py"),
                            "provision", str(directory), "--application-id", "com.example.fixture"],
                           env=cls.environment, capture_output=True, text=True, check=True)
            certificate = ssl.PEM_cert_to_DER_cert((directory / "upload-certificate.pem").read_text())
            (cls.root / (name + ".sha256")).write_text(hashlib.sha256(certificate).hexdigest())
        cls.environment[DIRECTORY_ENV] = str(cls.root / "identity")
        cls.unsigned = cls.root / "unsigned.aab"
        cls.signed = cls.root / "signed.aab"
        with zipfile.ZipFile(cls.unsigned, "w") as archive:
            for name, data in PAYLOAD.items():
                archive.writestr(name, data)
        result = cls.run_script("sign", cls.unsigned, "--output", str(cls.signed))
        if result.returncode:
            raise RuntimeError(result.stdout + result.stderr)

    @classmethod
    def run_script(cls, command, bundle, *args, pin="identity", env=None):
        return subprocess.run([sys.executable, str(SCRIPTS / "bridge_android_sign_bundle.py"), command,
                               "--bundle", str(bundle), "--expected-fingerprint-file", str(cls.root / (pin + ".sha256")), *args],
                              env=cls.environment if env is None else env, stdin=subprocess.DEVNULL,
                              capture_output=True, text=True, start_new_session=True)

    def failure(self, result, message):
        self.assertNotEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn(message, result.stdout + result.stderr)
        self.assertNotIn(PASSWORD, result.stdout + result.stderr)

    def modified(self, name, changes):
        path = self.root / (name + ".aab")
        with zipfile.ZipFile(self.signed) as source, zipfile.ZipFile(path, "w") as target:
            for entry in source.infolist():
                if entry.filename not in changes:
                    target.writestr(entry, source.read(entry))
            for key, value in changes.items():
                if value is not None:
                    target.writestr(key, value)
        return path

    def test_real_signature_and_payload_preservation(self):
        with zipfile.ZipFile(self.unsigned) as original, zipfile.ZipFile(self.signed) as signed:
            self.assertEqual({name: original.read(name) for name in original.namelist()}, PAYLOAD)
            self.assertEqual({name: signed.read(name) for name in PAYLOAD}, PAYLOAD)
        env = {key: value for key, value in self.environment.items() if key not in (PASSWORD_ENV, DIRECTORY_ENV)}
        result = self.run_script("verify", self.signed, env=env)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn(f"Verified {len(PAYLOAD)} payload entries", result.stdout)

    def test_unsigned_wrong_pin_and_tampering(self):
        self.failure(self.run_script("verify", self.unsigned), "signature metadata")
        self.failure(self.run_script("verify", self.signed, pin="other"), "unauthorized signer")
        for index, name in enumerate(PAYLOAD):
            with self.subTest(entry=name):
                changed = self.modified(f"tampered-{index}", {name: b"tampered bytes"})
                self.failure(self.run_script("verify", changed), "signature verification failed")

    def test_unsigned_additions_and_extra_signatures(self):
        for name in ("base/assets/added.txt", "BUNDLE-METADATA/added.txt"):
            with self.subTest(entry=name):
                added = self.modified("added", {name: b"unsigned addition"})
                self.failure(self.run_script("verify", added), "expected exactly one signer")
        removed = self.modified("removed", {"BUNDLE-METADATA/com.android.tools.build.debugsymbols/arm64-v8a/libmain.so.dbg": None})
        self.failure(self.run_script("verify", removed), "signed manifest and payload inventory differ")
        extra = self.modified("extra-signature", {"META-INF/OTHER.SF": b"extra signature"})
        self.failure(self.run_script("verify", extra), "signature metadata")
        duplicate = self.modified("duplicate", {})
        with warnings.catch_warnings(), zipfile.ZipFile(duplicate, "a") as archive:
            warnings.simplefilter("ignore", UserWarning)
            archive.writestr("BundleConfig.pb", PAYLOAD["BundleConfig.pb"])
        self.failure(self.run_script("verify", duplicate), "duplicate ZIP entry")

    def test_real_second_signer_and_corrupted_signature(self):
        multisigned = self.root / "multisigned.aab"
        subprocess.run(["jarsigner", "-keystore", str(self.root / "other/upload.p12"),
                        "-storepass:env", PASSWORD_ENV, "-sigfile", "OTHER", "-signedjar",
                        str(multisigned), str(self.signed), "upload"], env=self.environment,
                       capture_output=True, text=True, check=True)
        self.failure(self.run_script("verify", multisigned), "signature metadata")
        broken = self.modified("bad-block", {"META-INF/UPLOAD.RSA": b"invalid signature block"})
        self.failure(self.run_script("verify", broken), "signature verification failed")
        with zipfile.ZipFile(self.signed) as archive:
            manifest = archive.read("META-INF/MANIFEST.MF")
        changed = self.modified("manifest-change", {"META-INF/MANIFEST.MF": manifest + b"\r\n"})
        self.failure(self.run_script("verify", changed), "complete signed manifest digest mismatch")

    def test_signing_tool_failure_preserves_output(self):
        original = self.signed.read_bytes()
        tools = self.root / "failed-tools"
        tools.mkdir()
        signer = tools / "jarsigner"
        env = self.environment | {"PATH": str(tools) + os.pathsep + self.environment["PATH"]}
        # Exercise a tool that fails and one that reports success without signing.
        unsigned_copy = 'while [ "$1" != -signedjar ]; do shift; done; cp "$3" "$2"'
        for body, diagnostic in (("exit 7", "jarsigner failed"), (unsigned_copy, "signature metadata")):
            signer.write_text("#!/bin/sh\n" + body + "\n")
            signer.chmod(0o700)
            with self.subTest(body=body):
                self.failure(self.run_script("sign", self.unsigned, "--output", str(self.signed), env=env), diagnostic)
                self.assertEqual(self.signed.read_bytes(), original)
        self.assertFalse(list(self.root.glob("android-sign-*")))

    def test_rejected_credentials_preserve_previous_output(self):
        original = self.signed.read_bytes()
        for env, message in (
            (self.environment | {PASSWORD_ENV: "incorrect-password"}, "Upload identity verification failed"),
            (self.environment | {DIRECTORY_ENV: str(self.root / "other")}, "unauthorized upload certificate"),
            ({key: value for key, value in self.environment.items() if key != DIRECTORY_ENV}, "select a credential directory"),
            ({key: value for key, value in self.environment.items() if key != PASSWORD_ENV}, "secure password prompt unavailable"),
        ):
            with self.subTest(message=message):
                self.failure(self.run_script("sign", self.unsigned, "--output", str(self.signed), env=env), message)
                self.assertEqual(self.signed.read_bytes(), original)
        self.failure(self.run_script("sign", self.unsigned, "--output", str(self.unsigned)), "must differ")
        self.failure(self.run_script("sign", self.signed, "--output", str(self.root / "resigned.aab")), "signature metadata")
        self.assertFalse((self.root / "resigned.aab").exists())


if __name__ == "__main__":
    unittest.main()
