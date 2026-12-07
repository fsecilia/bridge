#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Frank Secilia

"""Real JDK integration checks using disposable upload identities only."""

from datetime import datetime, timedelta, timezone
import hashlib
import os
from pathlib import Path
import re
import shutil
import ssl
import subprocess
import sys
import tempfile
import unittest

SCRIPT = Path(__file__).resolve().parents[2] / "scripts/bridge_android_upload_key.py"
PASSWORD = "disposable-upload-fixture"
PASSWORD_ENV = "BRIDGE_ANDROID_SIGNING_PASSWORD"
FILE_ENV = "BRIDGE_ANDROID_SIGNING_PASSWORD_FILE"
DIRECTORY_ENV = "BRIDGE_ANDROID_SIGNING_DIRECTORY"


class UploadKeyTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temp = tempfile.TemporaryDirectory(dir=Path.cwd())
        cls.addClassCleanup(cls.temp.cleanup)
        cls.root = Path(cls.temp.name)
        cls.identity = cls.root / "original"
        cls.other = cls.root / "other"
        cls.environment = os.environ.copy()
        for name in (PASSWORD_ENV, FILE_ENV, DIRECTORY_ENV, "BRIDGE_ANDROID_KEYTOOL_PASSWORD"):
            cls.environment.pop(name, None)
        cls.environment[PASSWORD_ENV] = PASSWORD
        for directory in (cls.identity, cls.other):
            result = cls.run_script("provision", str(directory), "--application-id", "com.example.fixture")
            if result.returncode:
                raise RuntimeError(result.stdout + result.stderr)
        cls.cert = cls.identity / "upload-certificate.pem"
        cls.fingerprint = hashlib.sha256(ssl.PEM_cert_to_DER_cert(cls.cert.read_text())).hexdigest().upper()

    @classmethod
    def run_script(cls, *args, environment=None):
        return subprocess.run([sys.executable, str(SCRIPT), *args],
                              env=cls.environment if environment is None else environment,
                              stdin=subprocess.DEVNULL, capture_output=True, text=True, check=False, start_new_session=True)

    def expect_failure(self, result, message):
        self.assertNotEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn(message, result.stderr)
        self.assertNotIn(PASSWORD, result.stdout + result.stderr)

    def copy_identity(self, name):
        return shutil.copytree(self.identity, self.root / name)

    def test_inspection_matches_independent_certificate_digest(self):
        result = self.run_script("inspect", str(self.identity))
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn(f"SHA-256 fingerprint: {self.fingerprint}", result.stdout)
        self.assertRegex(result.stdout, r"Certificate expires: \d{4}-\d{2}-\d{2}T.*Z")
        expiry = datetime.fromisoformat(re.search(r"Certificate expires: (.*)Z", result.stdout).group(1) + "+00:00")
        self.assertLess(abs(expiry - datetime.now(timezone.utc) - timedelta(days=36525)), timedelta(days=1))
        self.assertNotIn(PASSWORD, result.stdout + result.stderr)
        self.assertEqual(self.identity.stat().st_mode & 0o777, 0o700)
        self.assertEqual((self.identity / "upload.p12").stat().st_mode & 0o777, 0o600)
        self.assertEqual({path.name for path in self.identity.iterdir()}, {"upload.p12", "upload-certificate.pem"})

    def test_provision_refuses_existing_identity_without_modifying_it(self):
        before = {path.name: path.read_bytes() for path in self.identity.iterdir()}
        result = self.run_script("provision", str(self.identity), "--application-id", "com.example.fixture")
        self.expect_failure(result, "refusing to overwrite")
        self.assertEqual(before, {path.name: path.read_bytes() for path in self.identity.iterdir()})

    def test_provision_creates_private_ancestors(self):
        parent = self.root / "existing-parent"
        parent.mkdir(mode=0o755)
        parent.chmod(0o755)
        directory = parent / "missing" / "nested" / "identity"
        result = self.run_script("provision", str(directory), "--application-id", "com.example.fixture")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(parent.stat().st_mode & 0o777, 0o755)
        for path in (parent / "missing", directory.parent, directory):
            self.assertEqual(path.stat().st_mode & 0o777, 0o700)

    def test_provision_refuses_existing_empty_directory(self):
        directory = self.root / "empty"
        directory.mkdir(mode=0o700)
        result = self.run_script("provision", str(directory), "--application-id", "com.example.fixture")
        self.expect_failure(result, "refusing to overwrite")
        self.assertEqual(list(directory.iterdir()), [])

    def test_wrong_password(self):
        environment = self.environment | {PASSWORD_ENV: "incorrect-fixture-password"}
        result = self.run_script("inspect", str(self.identity), environment=environment)
        self.expect_failure(result, "Upload identity verification failed")
        self.assertNotIn(environment[PASSWORD_ENV], result.stdout + result.stderr)

    def test_wrong_alias(self):
        directory = self.copy_identity("wrong-alias")
        result = subprocess.run(["keytool", "-changealias", "-keystore", str(directory / "upload.p12"),
                                 "-storetype", "PKCS12", "-alias", "upload", "-destalias", "unrelated",
                                 "-storepass:env", PASSWORD_ENV], env=self.environment, capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.expect_failure(self.run_script("inspect", str(directory)), "not a private-key entry")

    def test_certificate_only_entry(self):
        directory = self.root / "certificate-only"
        directory.mkdir(mode=0o700)
        shutil.copy2(self.cert, directory / self.cert.name)
        result = subprocess.run(["keytool", "-importcert", "-noprompt", "-keystore", str(directory / "upload.p12"),
                                 "-storetype", "PKCS12", "-alias", "upload", "-file", str(self.cert),
                                 "-storepass:env", PASSWORD_ENV], env=self.environment, capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        (directory / "upload.p12").chmod(0o600)
        self.expect_failure(self.run_script("inspect", str(directory)), "not a private-key entry")

    def test_mismatched_exported_certificate(self):
        directory = self.copy_identity("wrong-certificate")
        shutil.copy2(self.other / self.cert.name, directory / self.cert.name)
        self.expect_failure(self.run_script("inspect", str(directory)), "exported certificate does not match")

    def test_private_key_does_not_match_certificate(self):
        directory = self.copy_identity("wrong-private-key")
        result = subprocess.run(["java", str(Path(__file__).with_name("MismatchedIdentity.java")),
                                 str(directory / "upload.p12"), str(self.other / "upload.p12")],
                                env=self.environment, capture_output=True, text=True, check=False)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.expect_failure(self.run_script("inspect", str(directory)), "private key does not match the certificate")

    def test_expired_certificate(self):
        directory = self.root / "expired"
        directory.mkdir(mode=0o700)
        common = ["-keystore", str(directory / "upload.p12"), "-storetype", "PKCS12", "-alias", "upload",
                  "-storepass:env", PASSWORD_ENV]
        for command in (["keytool", "-genkeypair", *common, "-keyalg", "RSA", "-keysize", "3072",
                         "-sigalg", "SHA256withRSA", "-startdate", "-2d", "-validity", "1",
                         "-dname", "CN=com.example.fixture", "-noprompt"],
                        ["keytool", "-exportcert", *common, "-rfc", "-file", str(directory / self.cert.name)]):
            result = subprocess.run(command, env=self.environment, capture_output=True, text=True, check=False)
            self.assertEqual(result.returncode, 0, result.stderr)
        (directory / "upload.p12").chmod(0o600)
        self.expect_failure(self.run_script("inspect", str(directory)), "CertificateExpiredException")

    def test_concurrent_provision_refuses_second_writer(self):
        directory = self.root / "concurrent-parent" / "concurrent"
        command = [sys.executable, str(SCRIPT), "provision", str(directory), "--application-id", "com.example.fixture"]
        with subprocess.Popen(command, env=self.environment, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True) as first:
            result = self.run_script(*command[2:])
            stdout, stderr = first.communicate()
        self.assertEqual(sorted((first.returncode, result.returncode)), [0, 1], stdout + stderr + result.stdout + result.stderr)
        self.assertEqual(self.run_script("inspect", str(directory)).returncode, 0)

    def test_pin_accepts_only_authorized_identity(self):
        pin = self.root / "pin.sha256"
        pin.write_text("# public pin\n" + ":".join(re.findall("..", self.fingerprint.lower())) + "\n")
        args = ("--expected-fingerprint-file", str(pin))
        result = self.run_script("inspect", str(self.identity), *args)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.expect_failure(self.run_script("inspect", str(self.other), *args), "unauthorized upload certificate")
        pin.write_text("# intentionally unprovisioned\n")
        self.expect_failure(self.run_script("inspect", str(self.identity), *args), "no authorized upload certificate is pinned")
        pin.write_text("invalid fingerprint\n")
        self.expect_failure(self.run_script("inspect", str(self.identity), *args), "expected exactly one SHA-256")

    def test_password_file_and_execution_time_directory(self):
        path = self.root / "password"
        path.write_text(PASSWORD + "\n")
        path.chmod(0o600)
        environment = self.environment.copy()
        del environment[PASSWORD_ENV]
        environment.update({FILE_ENV: str(path), DIRECTORY_ENV: str(self.identity)})
        result = self.run_script("inspect", environment=environment)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn(self.fingerprint, result.stdout)
        path.chmod(0o644)
        self.expect_failure(self.run_script("inspect", environment=environment), "group or other access is not permitted")
        environment[PASSWORD_ENV] = PASSWORD
        self.expect_failure(self.run_script("inspect", environment=environment), "set only one")

    def test_missing_and_insecure_credentials(self):
        self.expect_failure(self.run_script("inspect"), "select a credential directory explicitly")
        self.expect_failure(self.run_script("inspect", str(self.root / "absent")), "No such file or directory")
        directory = self.copy_identity("insecure")
        (directory / "upload.p12").chmod(0o644)
        self.expect_failure(self.run_script("inspect", str(directory)), "group or other access is not permitted")
        environment = self.environment.copy()
        del environment[PASSWORD_ENV]
        self.expect_failure(self.run_script("inspect", str(self.identity), environment=environment), "secure password prompt unavailable")

    def test_missing_keytool_does_not_create_directory(self):
        directory = self.root / "missing-parent" / "missing-tool"
        result = self.run_script("provision", str(directory), "--application-id", "com.example.fixture",
                                 environment=self.environment | {"PATH": ""})
        self.expect_failure(result, "JDK tool 'keytool' was not found")
        self.assertFalse(directory.exists())
        self.assertFalse(directory.parent.exists())


if __name__ == "__main__":
    unittest.main(verbosity=2)
