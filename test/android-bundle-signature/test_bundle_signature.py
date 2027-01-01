#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Frank Secilia

"""Real JDK signing tests on AAB-shaped ZIP specimens, not valid Android bundles."""

from contextlib import redirect_stderr
import hashlib
import io
import os
from pathlib import Path
import shutil
import ssl
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch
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


class CredentialPreflightTest(unittest.TestCase):
    """Exercise both command entry points with real paths and a controlled password reader."""

    def setUp(self):
        sys.path.insert(0, str(SCRIPTS))
        self.addCleanup(sys.path.remove, str(SCRIPTS))
        import bridge_android_upload_key as upload_key
        import bridge_android_sign_bundle as sign_bundle
        self.upload_key = upload_key
        self.sign_bundle = sign_bundle
        self.addCleanup(os.umask, os.umask(0o077))

    def prepare(self, root):
        identity = root / "identity"
        identity.mkdir(mode=0o700)
        (identity / "keystore.p12").write_bytes(b"keystore specimen; must not reach JDK")
        (identity / "certificate.pem").write_bytes(b"certificate specimen; must not reach JDK")
        pin = root / "pin.sha256"
        pin.write_text("ab" * 32 + "\n")
        bundle = root / "unsigned.aab"
        bundle.write_bytes(b"bundle specimen; must not reach signing")
        output = root / "signed.aab"
        output.write_bytes(b"previous output")
        return identity, pin, bundle, output

    def invoke(self, command, identity, pin, bundle, output, password_reader, *extra_args):
        module = self.upload_key if command == "inspect" else self.sign_bundle
        args = (["inspect", str(identity)] if command == "inspect" else
                ["sign", "--bundle", str(bundle), "--output", str(output)])
        args.extend(("--expected-fingerprint-file", str(pin), *extra_args))
        diagnostics = io.StringIO()
        with patch.dict(os.environ, {DIRECTORY_ENV: str(identity)}), \
                patch.object(module, "read_password", side_effect=password_reader) as reader, \
                patch.object(self.upload_key, "run_tool", side_effect=AssertionError("JDK must not run")), \
                redirect_stderr(diagnostics):
            result = module.main(args)
        self.assertEqual(result, 1, diagnostics.getvalue())
        self.assertEqual(output.read_bytes(), b"previous output")
        return diagnostics.getvalue(), reader.call_count

    def test_invalid_identity_is_rejected_before_password(self):
        for command in ("inspect", "sign"):
            for target, defect, message in (
                ("identity", "missing", "No such file or directory"),
                ("keystore.p12", "missing", "No such file or directory"),
                ("certificate.pem", "missing", "No such file or directory"),
                ("identity", "permissions", "use chmod 700"),
                ("keystore.p12", "permissions", "use chmod 600"),
                ("identity", "symlink", "expected a private directory"),
                ("keystore.p12", "symlink", "expected a private regular file"),
                ("certificate.pem", "symlink", "expected a regular public certificate file"),
                ("identity", "wrong-type", "expected a private directory"),
                ("keystore.p12", "wrong-type", "expected a private regular file"),
                ("certificate.pem", "wrong-type", "expected a regular public certificate file"),
            ):
                with self.subTest(command=command, target=target, defect=defect), tempfile.TemporaryDirectory() as temp:
                    root = Path(temp)
                    identity, pin, bundle, output = self.prepare(root)
                    path = identity if target == "identity" else identity / target
                    if defect == "permissions":
                        path.chmod(0o755 if path == identity else 0o644)
                    else:
                        moved = root / "moved"
                        path.rename(moved)
                        if defect == "symlink":
                            path.symlink_to(moved)
                        elif defect == "wrong-type":
                            if path == identity:
                                path.touch()
                            else:
                                path.mkdir()
                    diagnostics, calls = self.invoke(command, identity, pin, bundle, output,
                                                     AssertionError("password must not be requested"))
                    self.assertIn(str(path), diagnostics)
                    self.assertIn(message, diagnostics)
                    self.assertEqual(calls, 0)

    def test_missing_explicit_certificate_does_not_fall_back_to_adjacent_file(self):
        for command in ("inspect", "sign"):
            with self.subTest(command=command), tempfile.TemporaryDirectory() as temp:
                root = Path(temp)
                identity, pin, bundle, output = self.prepare(root)
                missing = root / "absent certificate.pem"
                diagnostics, calls = self.invoke(command, identity, pin, bundle, output,
                                                 AssertionError("password must not be requested"),
                                                 "--certificate-file", str(missing))
                self.assertIn(str(missing), diagnostics)
                self.assertEqual(calls, 0)

    def test_identity_is_rechecked_after_password(self):
        for command in ("inspect", "sign"):
            for target in ("identity", "keystore.p12", "certificate.pem"):
                with self.subTest(command=command, target=target), tempfile.TemporaryDirectory() as temp:
                    root = Path(temp)
                    identity, pin, bundle, output = self.prepare(root)
                    path = identity if target == "identity" else identity / target

                    def read_password(**kwargs):
                        if target == "certificate.pem":
                            path.unlink()
                        else:
                            path.chmod(0o755 if path == identity else 0o644)
                        return PASSWORD

                    diagnostics, calls = self.invoke(command, identity, pin, bundle, output, read_password)
                    self.assertIn(str(path), diagnostics)
                    self.assertIn("No such file or directory" if target == "certificate.pem" else
                                  "group or other access is not permitted", diagnostics)
                    self.assertEqual(calls, 1)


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
            certificate = ssl.PEM_cert_to_DER_cert((directory / "certificate.pem").read_text())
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

    def test_signing_with_only_the_keystore_in_the_private_directory(self):
        private_directory = self.root / "private key only"
        private_directory.mkdir(mode=0o700)
        identity = self.root / "identity"
        shutil.copy2(identity / "keystore.p12", private_directory / "keystore.p12")
        signed = self.root / "separate-certificate.aab"
        result = self.run_script("sign", self.unsigned, "--output", str(signed),
                                 "--certificate-file", str(identity / "certificate.pem"),
                                 env=self.environment | {DIRECTORY_ENV: str(private_directory)})
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(self.run_script("verify", signed).returncode, 0)
        self.assertEqual({path.name for path in private_directory.iterdir()}, {"keystore.p12"})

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
        subprocess.run(["jarsigner", "-keystore", str(self.root / "other/keystore.p12"),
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
