#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Frank Secilia

"""Sign Windows PE files through Azure Artifact Signing and independently verify Authenticode."""

import argparse
import os
from pathlib import Path
import re
import shutil
import struct
import subprocess
import sys
import tempfile


class SigningError(Exception):
    pass


def require(condition, message):
    if not condition:
        raise SigningError(message)


def required_env(name):
    value = os.environ.get(name, '').strip()
    require(value, f'{name} is required for Windows release signing')
    return value


def trust_file(name):
    path = Path(required_env(name)).expanduser()
    require(path.is_absolute() and path.is_file(), f'{name} must name an existing absolute PEM file: {path}')
    return path


def tool(name):
    path = shutil.which(name)
    require(path, f'Windows release signing requires {name} on PATH')
    return path


def has_signature(path):
    """Distinguish an absent PE security directory from a malformed signature."""
    with path.open('rb') as stream:
        def read_at(offset, length):
            stream.seek(offset)
            data = stream.read(length)
            require(len(data) == length, f'truncated PE header: {path}')
            return data

        require(read_at(0, 2) == b'MZ', f'not a PE file: {path}')
        pe = struct.unpack('<I', read_at(60, 4))[0]
        require(read_at(pe, 4) == b'PE\0\0', f'invalid PE signature: {path}')
        opt_size = struct.unpack('<H', read_at(pe + 20, 2))[0]
        magic = struct.unpack('<H', read_at(pe + 24, 2))[0]
        require(magic in (0x10b, 0x20b), f'unsupported PE optional header: {path}')
        directory = 112 if magic == 0x20b else 96
        require(opt_size >= directory + 40, f'missing PE security directory: {path}')
        count = struct.unpack('<I', read_at(pe + 24 + directory - 4, 4))[0]
        require(count >= 5, f'missing PE security directory: {path}')
        offset, size = struct.unpack('<II', read_at(pe + 24 + directory + 32, 8))
        if not offset and not size:
            return False
        require(offset and size >= 8 and offset % 8 == 0 and offset + size <= path.stat().st_size,
                f'invalid PE security directory: {path}')
        return True


def run_capture(command, *, environment=None, secret=None):
    env = dict(os.environ if environment is None else environment)
    env['LC_ALL'] = 'C'
    result = subprocess.run(command, env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                            text=True, encoding='utf-8', errors='replace')
    output = result.stdout
    if secret:
        output = output.replace(secret, '[redacted]')
    require(result.returncode == 0, f'{Path(command[0]).name} failed ({result.returncode}):\n{output}')
    return output


def verification_subject(output):
    """Accept only explicit successful verification of one SHA-256 signer and its timestamp."""
    require(re.findall(r'^\s*Signature verification:\s*(.+)$', output, re.MULTILINE) == ['ok'],
            'expected exactly one successfully verified Authenticode signature')
    require(re.findall(r'^\s*Timestamp Server Signature verification:\s*(.+)$', output, re.MULTILINE) == ['ok'],
            'missing or unverified Authenticode timestamp')
    require(re.findall(r'^\s*Message digest algorithm\s*:\s*(.+)$', output, re.MULTILINE) == ['SHA256'],
            'expected a SHA-256 Authenticode digest')
    # The certificate list later in the output includes issuers and timestamp certificates.
    # Only the explicitly identified signature signer can supply the publisher identity.
    match = re.search(r'Signer\s+#0:\s*\n\s*Subject:\s*([^\r\n]+)', output)
    require(match is not None and len(re.findall(r'^\s*Signer\s+#\d+:', output, re.MULTILINE)) == 1,
            'cannot identify the single Authenticode signer')
    return match.group(1).strip()


class Verifier:
    def __init__(self):
        self.executable = tool('osslsigncode')
        self.publisher = required_env('BRIDGE_WINDOWS_SIGNING_SUBJECT')
        self.ca_file = trust_file('BRIDGE_WINDOWS_SIGNING_CA_FILE')
        self.tsa_file = trust_file('BRIDGE_WINDOWS_TIMESTAMP_CA_FILE')

    def verify(self, path, *, third_party=False):
        require(has_signature(path), f'unsigned Windows executable: {path}')
        ca_file = trust_file('BRIDGE_WINDOWS_THIRD_PARTY_CA_FILE') if third_party else self.ca_file
        output = run_capture([self.executable, 'verify', '-in', str(path),
                              '-CAfile', str(ca_file), '-TSA-CAfile', str(self.tsa_file)])
        try:
            subject = verification_subject(output)
            if not third_party:
                require(subject == self.publisher,
                        f'publisher mismatch: expected {self.publisher!r}, got {subject!r}')
        except SigningError as error:
            raise SigningError(f'{path}: {error}\n{output}') from error
        print(f'Verified Authenticode and timestamp: {path} ({subject})', flush=True)
        return subject


class AzureSigner:
    def __init__(self, verifier):
        self.verifier = verifier
        self.az = tool('az')
        self.jsign = tool('jsign')
        endpoint = required_env('BRIDGE_WINDOWS_SIGNING_ENDPOINT')
        require(re.fullmatch(r'https://[a-z0-9]+\.codesigning\.azure\.net', endpoint),
                'BRIDGE_WINDOWS_SIGNING_ENDPOINT must be an HTTPS regional codesigning.azure.net endpoint')
        self.endpoint = endpoint
        account = required_env('BRIDGE_WINDOWS_SIGNING_ACCOUNT')
        profile = required_env('BRIDGE_WINDOWS_SIGNING_PROFILE')
        require(all(re.fullmatch(r'[a-zA-Z0-9-]+', name) for name in (account, profile)),
                'Azure signing account and certificate profile must be names, not resource paths')
        self.alias = f'{account}/{profile}'
        self.token = None

    def access_token(self):
        if self.token is None:
            # Do not include captured stdout in an authentication failure: it may contain a token.
            result = subprocess.run([self.az, 'account', 'get-access-token', '--resource',
                                     'https://codesigning.azure.net', '--query', 'accessToken', '--output', 'tsv'],
                                    stdout=subprocess.PIPE, text=True, encoding='utf-8')
            require(result.returncode == 0, f'Azure CLI authentication failed ({result.returncode}); run az login')
            self.token = result.stdout.strip()
            require(self.token and not any(ch.isspace() for ch in self.token),
                    'Azure CLI did not return a usable access token; run az login')
        return self.token

    def sign(self, path):
        require(not has_signature(path), f'refusing to overwrite an existing signature: {path}')
        # NSIS provides an extensionless or .tmp PE; give Jsign an explicit .exe file.
        # Keep the original untouched until both signing and verification succeed.
        with tempfile.TemporaryDirectory(prefix='.bridge-sign-', dir=path.parent) as directory:
            candidate = Path(directory) / (path.name if path.suffix.lower() in ('.exe', '.dll') else 'uninstaller.exe')
            shutil.copy2(path, candidate)
            token = self.access_token()
            env = dict(os.environ, BRIDGE_WINDOWS_ACCESS_TOKEN=token)
            run_capture([self.jsign, '--storetype', 'TRUSTEDSIGNING',
                         '--keystore', self.endpoint, '--alias', self.alias,
                         '--storepass', 'env:BRIDGE_WINDOWS_ACCESS_TOKEN', '--alg', 'SHA-256',
                         '--tsmode', 'RFC3161', '--tsaurl', 'http://timestamp.acs.microsoft.com', str(candidate)],
                        environment=env, secret=token)
            self.verifier.verify(candidate)
            os.replace(candidate, path)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('operation', choices=('sign', 'verify', 'uninstaller'))
    parser.add_argument('file', type=Path)
    parser.add_argument('--third-party', action='store_true', help='verify an existing signature using separate trusted roots')
    args = parser.parse_args()
    require(not args.third_party or args.operation == 'verify', '--third-party is only valid for verification')
    verifier = Verifier()
    if args.operation == 'verify':
        verifier.verify(args.file, third_party=args.third_party)
    else:
        AzureSigner(verifier).sign(args.file)
        if args.operation == 'uninstaller':
            evidence = Path(required_env('BRIDGE_WINDOWS_UNINSTALLER_EVIDENCE'))
            require(not evidence.exists(), f'NSIS uninstaller hook ran more than once: {evidence}')
            shutil.copy2(args.file, evidence)
    return 0


if __name__ == '__main__':
    try:
        sys.exit(main())
    except (SigningError, OSError, ValueError) as error:
        print(f'Windows signing failed: {error}', file=sys.stderr)
        sys.exit(1)
