#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Frank Secilia

"""Test-only process double; never supplies a real Authenticode signature."""

import os
from pathlib import Path
import struct
import re
import shutil
import subprocess
import sys

mode = os.environ.get('FIXTURE_MODE', '')
args = sys.argv[1:]
tool = Path(sys.argv[0]).name
token = 'test-only-access-token'
with Path(os.environ['FIXTURE_LOG']).open('a') as log:
    log.write(f'{tool} {args!r}\n')

if tool == 'az':
    if mode == 'no-auth':
        sys.exit(8)
    print(token)
elif tool == 'jsign':
    assert args[args.index('--storepass') + 1] == 'env:BRIDGE_WINDOWS_ACCESS_TOKEN'
    assert os.environ['BRIDGE_WINDOWS_ACCESS_TOKEN'] == token
    assert token not in args
    assert args[args.index('--tsmode') + 1] == 'RFC3161'
    if mode == 'sign-fail':
        print(f'simulated failure with {token}')
        sys.exit(9)
    path = Path(args[-1])
    data = bytearray(path.read_bytes())
    pe = struct.unpack_from('<I', data, 60)[0]
    magic = struct.unpack_from('<H', data, pe + 24)[0]
    directory = 112 if magic == 0x20b else 96
    while len(data) % 8:
        data.append(0)
    offset = len(data)
    data.extend(b'test-only-marker')
    struct.pack_into('<II', data, pe + 24 + directory + 32, offset, len(data) - offset)
    path.write_bytes(data)
elif tool == 'osslsigncode':
    assert 'BRIDGE_WINDOWS_ACCESS_TOKEN' not in os.environ
    if mode == 'verify-fail':
        sys.exit(10)
    print('Message digest algorithm  : SHA256')
    print("Signer's certificate:")
    print('   Signer #0:')
    print('       Subject: ' + ('CN=Wrong Publisher' if mode == 'wrong-publisher' else 'CN=Fixture Publisher'))
    if mode != 'no-timestamp':
        print('Timestamp Server Signature verification: ok')
    print('Signature verification: ok')
elif tool == 'makensis':
    if any(arg.upper() in ('-VERSION', '/VERSION') for arg in args):
        print('v3.11')
        sys.exit(0)
    script = next(Path(arg) for arg in args if arg.endswith('.nsi'))
    source = script.read_text()
    output = re.search(r'^\s*OutFile\s+"([^"]+)"', source, re.MULTILINE)
    hook = re.search(r"^\s*!uninstfinalize '(.+)' = 0$", source, re.MULTILINE)
    assert output and hook, source
    if mode != 'skip-hook':
        uninstaller = script.parent / 'generated-uninstaller.tmp'
        shutil.copyfile(os.environ['FIXTURE_PE'], uninstaller)
        subprocess.run(hook.group(1).replace('%1', str(uninstaller)), shell=True, check=True)
    shutil.copyfile(os.environ['FIXTURE_PE'], Path(output.group(1)))
else:
    raise SystemExit(f'unexpected test tool {tool}')
