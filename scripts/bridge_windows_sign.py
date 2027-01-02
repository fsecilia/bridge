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


def required_env(name, *, opaque=False):
    value = os.environ.get(name, '')
    if not opaque:
        value = value.strip()
    require(value, f'{name} is required for Windows release signing')
    return value


def trust_file(name, explicit=None):
    path = Path(explicit if explicit is not None else required_env(name)).expanduser()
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


def credential_free_environment():
    env = dict(os.environ)
    for name in ('AZURE_CLIENT_SECRET', 'BRIDGE_WINDOWS_ACCESS_TOKEN'):
        env.pop(name, None)
    return env


def run_capture(command, *, environment=None, secret=None):
    env = credential_free_environment() if environment is None else dict(environment)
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
    def values(label, section=output):
        return re.findall(r'^[ \t]*' + re.escape(label) + r'[ \t]*:[ \t]*(.*?)[ \t]*$',
                          section, re.MULTILINE)

    indices = values('Signature Index')
    require(len(indices) == 1 and re.fullmatch(r'0[ \t]+\(Primary Signature\)', indices[0]),
            'expected exactly one primary Authenticode signature')
    require(values('Signature verification') == ['ok'],
            'expected exactly one successfully verified Authenticode signature')
    require(values('Timestamp Server Signature verification') == ['ok'],
            'missing or unverified Authenticode timestamp')
    require(values('Number of verified signatures') == ['1'] and output.rstrip().endswith('\nSucceeded'),
            'expected explicit completion of exactly one verified signature')

    # osslsigncode prints the PE digest before the signer and the signature digest
    # afterward; later signer lists describe the timestamp and certificate chains.
    headings = list(re.finditer(r"^Signer's certificate:[ \t]*$", output, re.MULTILINE))
    require(len(headings) == 1, 'cannot identify the Authenticode signer section')
    heading = headings[0]
    before, after = output[:heading.start()], output[heading.end():]
    digests = list(re.finditer(r'^Message digest algorithm[ \t]*:', after, re.MULTILINE))
    require(values('Message digest algorithm', before) == ['SHA256'] and
            values('Message digest algorithm', after) == ['SHA256'] and len(digests) == 1,
            'expected SHA-256 PE and Authenticode signature digests')
    signer = after[:digests[0].start()]
    require(re.findall(r'^[ \t]*Signer #(\d+):[ \t]*$', signer, re.MULTILINE) == ['0'],
            'cannot identify the single Authenticode signer')
    subjects = values('Subject', signer)
    require(len(subjects) == 1 and subjects[0], 'cannot identify the Authenticode signer subject')
    return subjects[0]


def expected_subject(path):
    if path is None:
        return required_env('BRIDGE_WINDOWS_SIGNING_SUBJECT')
    require(path.is_absolute() and path.is_file(), f'publisher pin must name an existing absolute file: {path}')
    lines = path.read_text(encoding='utf-8').splitlines()
    require(len(lines) == 1 and lines[0] and lines[0] == lines[0].strip(),
            f'publisher pin must contain exactly one nonempty subject: {path}')
    configured = os.environ.get('BRIDGE_WINDOWS_SIGNING_SUBJECT')
    require(configured is None or configured == lines[0],
            f'BRIDGE_WINDOWS_SIGNING_SUBJECT conflicts with the committed publisher pin: {path}')
    return lines[0]


class Verifier:
    def __init__(self, subject_file=None, *, ca_file=None, timestamp_ca_file=None):
        self.executable = tool('osslsigncode')
        self.publisher = expected_subject(subject_file)
        self.ca_file = trust_file('BRIDGE_WINDOWS_SIGNING_CA_FILE', ca_file)
        self.tsa_file = trust_file('BRIDGE_WINDOWS_TIMESTAMP_CA_FILE', timestamp_ca_file)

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
        for warning in re.findall(r'^[ \t]*(Warning:.*)$', output, re.MULTILINE):
            print(f'{path}: {warning}', file=sys.stderr, flush=True)
        print(f'Verified Authenticode and timestamp: {path} ({subject})', flush=True)
        return subject


class AzureSigner:
    def __init__(self, verifier):
        self.verifier = verifier
        self.auth = os.environ.get('BRIDGE_WINDOWS_SIGNING_AUTH', 'azure-cli')
        require(self.auth in ('azure-cli', 'service-principal'),
                'BRIDGE_WINDOWS_SIGNING_AUTH must be azure-cli or service-principal')
        self.credentials = {}
        if self.auth == 'service-principal':
            for name in ('AZURE_TENANT_ID', 'AZURE_CLIENT_ID', 'AZURE_CLIENT_SECRET'):
                self.credentials[name] = required_env(name, opaque=name == 'AZURE_CLIENT_SECRET')
        else:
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

    def preflight(self):
        if self.auth == 'azure-cli':
            self.access_token()

    def access_token(self):
        if self.token is None:
            # Do not include captured stdout in an authentication failure: it may contain a token.
            result = subprocess.run([self.az, 'account', 'get-access-token', '--resource',
                                     'https://codesigning.azure.net', '--query', 'accessToken', '--output', 'tsv'],
                                    env=credential_free_environment(), stdout=subprocess.PIPE, text=True, encoding='utf-8')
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
            env = credential_free_environment()
            command = [self.jsign, '--storetype', 'TRUSTEDSIGNING',
                       '--keystore', self.endpoint, '--alias', self.alias]
            if self.auth == 'service-principal':
                env.update(self.credentials)
                secret = self.credentials['AZURE_CLIENT_SECRET']
            else:
                secret = self.access_token()
                env['BRIDGE_WINDOWS_ACCESS_TOKEN'] = secret
                command += ['--storepass', 'env:BRIDGE_WINDOWS_ACCESS_TOKEN']
            command += ['--alg', 'SHA-256', '--tsmode', 'RFC3161',
                        '--tsaurl', 'http://timestamp.acs.microsoft.com', str(candidate)]
            run_capture(command, environment=env, secret=secret)
            self.verifier.verify(candidate)
            os.replace(candidate, path)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('operation', choices=('sign', 'verify', 'uninstaller'))
    parser.add_argument('file', type=Path)
    parser.add_argument('--ca-file', type=Path)
    parser.add_argument('--timestamp-ca-file', type=Path)
    parser.add_argument('--expected-subject-file', type=Path, help='authoritative publisher subject file')
    parser.add_argument('--third-party', action='store_true', help='verify an existing signature using separate trusted roots')
    args = parser.parse_args()
    require(not args.third_party or args.operation == 'verify', '--third-party is only valid for verification')
    verifier = Verifier(args.expected_subject_file, ca_file=args.ca_file, timestamp_ca_file=args.timestamp_ca_file)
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
