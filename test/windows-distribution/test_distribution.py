#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Frank Secilia

"""Test real install, CPack ZIP and manifest orchestration with explicit signing process doubles."""

import hashlib
import json
import os
from pathlib import Path
import shutil
import struct
import subprocess
import sys
import tempfile
import unittest
import zipfile

HERE = Path(__file__).resolve().parent
BRIDGE = HERE.parent.parent
sys.path.insert(0, str(BRIDGE / 'scripts'))
from bridge_windows_sign import SigningError, has_signature, verification_subject


def unsigned_pe():
    # Only the header required for testing security-directory handling. This is not executable code.
    data = bytearray(512)
    data[:2] = b'MZ'
    struct.pack_into('<I', data, 60, 128)
    data[128:132] = b'PE\0\0'
    struct.pack_into('<H', data, 148, 240)
    struct.pack_into('<H', data, 152, 0x20b)
    struct.pack_into('<I', data, 152 + 108, 16)
    return bytes(data)


class SignerOutputTest(unittest.TestCase):
    def test_verification_requires_all_evidence(self):
        output = ("Message digest algorithm  : SHA256\nSigner's certificate:\n"
                  "  Signer #0:\n    Subject: CN=Fixture Publisher\n"
                  "Timestamp Server Signature verification: ok\nSignature verification: ok\n")
        self.assertEqual(verification_subject(output), 'CN=Fixture Publisher')
        for line in output.splitlines():
            if line in ("Signer's certificate:",):
                continue
            with self.subTest(line=line):
                with self.assertRaises(SigningError):
                    verification_subject(output.replace(line + '\n', ''))

    def test_malformed_security_directory_is_not_unsigned(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / 'bad.exe'
            data = bytearray(unsigned_pe())
            path.write_bytes(data)
            self.assertFalse(has_signature(path))
            struct.pack_into('<II', data, 152 + 112 + 32, 1024, 16)
            path.write_bytes(data)
            with self.assertRaisesRegex(SigningError, 'invalid PE security directory'):
                has_signature(path)


class PackagingTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix='bridge-windows test-')
        self.addCleanup(self.tmp.cleanup)
        root = Path(self.tmp.name)
        self.inputs = root / 'inputs'
        self.inputs.mkdir()
        self.binary = self.inputs / 'application.exe'
        self.binary.write_bytes(unsigned_pe())
        (self.inputs / 'runtime.dll').write_bytes(unsigned_pe())
        (self.inputs / 'asset.txt').write_text('authored asset', encoding='utf-8')
        self.build = root / 'build'
        self.output = self.build / 'dist'
        self.tools = root / 'tools'
        self.tools.mkdir()
        for name in ('az', 'jsign', 'osslsigncode', 'makensis'):
            path = self.tools / name
            shutil.copyfile(HERE / 'tool_double.py', path)
            path.chmod(0o700)
        self.ca = root / 'trust.pem'
        self.ca.write_text('disposable trust fixture', encoding='utf-8')
        self.log = root / 'tool-calls'
        self.env = dict(os.environ, PATH=str(self.tools) + os.pathsep + os.environ['PATH'],
                        FIXTURE_LOG=str(self.log), FIXTURE_PE=str(self.binary), BRIDGE_WINDOWS_SIGNING_ENDPOINT='https://eus.codesigning.azure.net',
                        BRIDGE_WINDOWS_SIGNING_ACCOUNT='fixture', BRIDGE_WINDOWS_SIGNING_PROFILE='public',
                        BRIDGE_WINDOWS_SIGNING_SUBJECT='CN=Fixture Publisher',
                        BRIDGE_WINDOWS_SIGNING_CA_FILE=str(self.ca), BRIDGE_WINDOWS_TIMESTAMP_CA_FILE=str(self.ca))
        self.run_command([CMAKE, '-S', str(HERE / 'fixture'), '-B', str(self.build), '-G', 'Ninja',
                          '-DCMAKE_BUILD_TYPE=Release', f'-DPython3_EXECUTABLE={sys.executable}',
                          f'-DBRIDGE_SOURCE_DIR={BRIDGE}', f'-DFIXTURE_INPUT={self.inputs}', '-DFIXTURE_FORMATS=ZIP'])
        self.assertFalse(self.log.exists(), 'configuration invoked a signing tool')

    def run_command(self, command, *, mode='', succeeds=True, env=None):
        env = dict(self.env if env is None else env, FIXTURE_MODE=mode)
        result = subprocess.run(command, env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
        if succeeds:
            self.assertEqual(result.returncode, 0, result.stdout)
        else:
            self.assertNotEqual(result.returncode, 0, result.stdout)
        return result.stdout

    def distribute(self, **kwargs):
        return self.run_command([CMAKE, '--build', str(self.build), '--target', 'distribution'], **kwargs)

    def test_real_zip_and_manifest(self):
        self.distribute()
        archive = self.output / 'fixture-windows.zip'
        manifest = json.loads((self.output / 'manifest.json').read_text())
        self.assertEqual(manifest['artifacts'][0]['sha256'], hashlib.sha256(archive.read_bytes()).hexdigest())
        with zipfile.ZipFile(archive) as package:
            self.assertTrue(package.read('fixture-windows/application.exe').endswith(b'test-only-marker'))
            self.assertTrue(package.read('fixture-windows/runtime.dll').endswith(b'test-only-marker'))
            self.assertEqual(package.read('fixture-windows/asset.txt'), b'authored asset')
        self.assertEqual(self.binary.read_bytes(), unsigned_pe())
        self.assertNotIn('test-only-access-token', self.log.read_text())
        self.assertNotIn('test-only-access-token', (self.build / 'build.ninja').read_text())

    def test_failures_invalidate_prior_publication(self):
        self.distribute()
        for mode, diagnostic in (('no-auth', 'Azure CLI authentication failed'),
                                 ('no-timestamp', 'unverified Authenticode timestamp'),
                                 ('wrong-publisher', 'publisher mismatch'),
                                 ('sign-fail', 'simulated failure'),
                                 ('verify-fail', 'osslsigncode failed')):
            with self.subTest(mode=mode):
                output = self.distribute(mode=mode, succeeds=False)
                self.assertIn(diagnostic, output)
                self.assertNotIn('test-only-access-token', output)
                self.assertFalse((self.output / 'manifest.json').exists())
                self.assertFalse((self.output / 'fixture-windows.zip').exists())
                self.assertEqual(self.binary.read_bytes(), unsigned_pe())
                self.distribute()

    def test_existing_external_signature_is_preserved(self):
        data = bytearray(unsigned_pe())
        data.extend(b'test-only-marker')
        struct.pack_into('<II', data, 152 + 112 + 32, 512, 16)
        runtime = self.inputs / 'runtime.dll'
        runtime.write_bytes(data)
        ca = self.ca.with_name('external-trust.pem')
        ca.write_text('disposable third-party trust fixture')
        self.env['BRIDGE_WINDOWS_THIRD_PARTY_CA_FILE'] = str(ca)
        self.distribute()
        self.assertEqual(runtime.read_bytes(), data)
        with zipfile.ZipFile(self.output / 'fixture-windows.zip') as archive:
            self.assertEqual(archive.read('fixture-windows/runtime.dll'), data)
        records = self.log.read_text().splitlines()
        self.assertFalse(any(record.startswith('jsign ') and 'runtime.dll' in record for record in records))
        self.assertTrue(any(record.startswith('osslsigncode ') and 'external-trust.pem' in record for record in records))

    def test_nsis_hook_and_outer_signing_order(self):
        # Real CPack generates the NSIS script; only makensis and the signing
        # tools are doubles. The hook must be present and produce evidence.
        self.run_command([CMAKE, '-S', str(HERE / 'fixture'), '-B', str(self.build),
                          '-DFIXTURE_FORMATS=ZIP;NSIS64'])
        self.distribute()
        self.assertTrue(has_signature(self.output / 'fixture-windows.exe'))
        self.assertTrue(has_signature(self.build / 'staging' / 'signed-uninstaller.exe'))
        records = self.log.read_text().splitlines()
        uninstaller = next(index for index, record in enumerate(records)
                           if record.startswith('jsign ') and 'uninstaller.exe' in record)
        installer = next(index for index, record in enumerate(records)
                         if record.startswith('jsign ') and 'fixture-windows.exe' in record)
        self.assertLess(uninstaller, installer)
        output = self.distribute(mode='skip-hook', succeeds=False)
        self.assertIn('NSIS did not run the required verified uninstaller signing hook', output)
        self.assertFalse((self.output / 'manifest.json').exists())
        self.assertFalse((self.output / 'fixture-windows.exe').exists())

    def test_missing_configuration_fails_at_invocation(self):
        env = dict(self.env)
        del env['BRIDGE_WINDOWS_SIGNING_SUBJECT']
        output = self.distribute(succeeds=False, env=env)
        self.assertIn('BRIDGE_WINDOWS_SIGNING_SUBJECT is required', output)
        self.assertFalse((self.output / 'manifest.json').exists())


if __name__ == '__main__':
    CMAKE = sys.argv.pop(1)
    unittest.main()
