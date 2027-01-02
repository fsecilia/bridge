#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Frank Secilia

"""Stage, sign, package and verify one Windows release. Never sign compiler outputs."""

import argparse
import hashlib
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import zipfile

from bridge_windows_sign import AzureSigner, SigningError, Verifier, credential_free_environment, has_signature, require, run_capture, tool


def digest(path):
    with path.open('rb') as stream:
        return hash_stream(stream)


def hash_stream(stream):
    result = hashlib.sha256()
    for chunk in iter(lambda: stream.read(1024 * 1024), b''):
        result.update(chunk)
    return result.hexdigest()


def inventory(root):
    require(root.is_dir() and not root.is_symlink(), f'missing or unsafe packaging directory: {root}')
    files = {}
    for path in sorted(root.rglob('*')):
        require(not path.is_symlink(), f'symbolic link in Windows packaging tree: {path}')
        if path.is_dir():
            continue
        require(path.is_file(), f'non-regular file in Windows packaging tree: {path}')
        files[path.relative_to(root).as_posix()] = digest(path)
    require(files, f'empty packaging directory: {root}')
    return files


def audit_zip(path, expected, package_name):
    actual = {}
    with zipfile.ZipFile(path) as archive:
        for entry in archive.infolist():
            if entry.is_dir():
                continue
            prefix = package_name + '/'
            require(entry.filename.startswith(prefix), f'unexpected ZIP member: {entry.filename}')
            relative = entry.filename[len(prefix):]
            require(relative in expected and relative not in actual, f'unexpected or duplicate ZIP member: {entry.filename}')
            with archive.open(entry) as stream:
                actual[relative] = hash_stream(stream)
    require(actual == expected, f'ZIP payload differs from the verified signing stage: {path}')


def nsis_hook():
    # NSIS gives the signing command to a shell. Refuse path syntax that would
    # require extra escaping at both the NSIS preprocessor and shell boundaries.
    paths = [sys.executable, str(Path(__file__).resolve().with_name('bridge_windows_sign.py'))]
    require(all(not re.search(r'[\x00-\x1f\x7f\x22\x27$%`\\]', value) for value in paths),
            'unsupported shell/NSIS characters in the Python or signing script path')
    return f'!uninstfinalize \'"{paths[0]}" "{paths[1]}" uninstaller "%1"\' = 0'


def package(args):
    require(sys.platform.startswith('linux'), 'signed Windows distribution requires a Linux host')
    require(re.fullmatch(r'[A-Za-z0-9_.+-]+', args.name) and args.name not in ('.', '..'),
            'invalid Windows package name')
    require(len(set(args.format)) == len(args.format), 'duplicate Windows distribution format')
    args.build, args.staging, args.output = (path.resolve() for path in (args.build, args.staging, args.output))
    require(args.staging != args.build and args.output != args.build and
            args.staging.is_relative_to(args.build) and args.output.is_relative_to(args.build) and
            not args.staging.is_relative_to(args.output) and not args.output.is_relative_to(args.staging),
            'staging and publication must be separate subdirectories of the configured build tree')
    require(not any(';' in str(path) for path in (args.build, args.staging, args.output)),
            'CMake packaging paths must not contain semicolons')
    if 'NSIS64' in args.format:
        require(not re.search(r'[\x00-\x1f\x7f\x22\x27$%`\\]', str(args.staging)),
                'unsupported shell/NSIS characters in the staging directory')
    # This directory is for this producer only. Invalidate the previous completion
    # record before touching its outputs, even if the signing preflight fails.
    args.output.mkdir(parents=True, exist_ok=True)
    (args.output / 'manifest.json').unlink(missing_ok=True)
    for suffix in ('.zip', '.exe'):
        (args.output / (args.name + suffix)).unlink(missing_ok=True)
    if 'NSIS64' in args.format:
        version_output = run_capture([tool('makensis'), '-VERSION']).strip()
        version = re.match(r'v?(\d+)\.(\d+)', version_output)
        require(version and tuple(map(int, version.groups())) >= (3, 8),
                f'signed installers require NSIS 3.08 or newer, got {version_output!r}')
        nsis_hook()
    verifier = Verifier(args.expected_subject_file, ca_file=args.ca_file, timestamp_ca_file=args.timestamp_ca_file)
    signer = AzureSigner(verifier)
    signer.preflight()
    args.staging.mkdir(parents=True, exist_ok=True)
    (args.staging / 'signed-uninstaller.exe').unlink(missing_ok=True)
    with tempfile.TemporaryDirectory(prefix='candidate-', dir=args.staging) as temporary:
        work = Path(temporary)
        stage = work / 'payload'
        subprocess.run([args.cmake, '--install', str(args.build), '--config', args.config,
                        '--component', args.component, '--prefix', str(stage)], env=credential_free_environment(), check=True)
        original = inventory(stage)
        pe_names = {name for name in original if Path(name).suffix.lower() in ('.exe', '.dll')}
        required = set(args.owned)
        require(required and required <= pe_names, f'missing owned PE files: {sorted(required - pe_names)}')
        for name in sorted(pe_names):
            staged_file = stage / name
            if has_signature(staged_file):
                verifier.verify(staged_file, third_party=name not in required)
            else:
                signer.sign(staged_file)
        expected = inventory(stage)
        require(expected.keys() == original.keys() and
                all(expected[name] == original[name] for name in original if name not in pe_names),
                'signing changed the non-PE payload or file inventory')
        for name in pe_names:
            require(has_signature(stage / name), f'signing did not produce a signature: {name}')

        candidates = []
        for format_name in args.format:
            directory = work / format_name
            directory.mkdir()
            evidence = work / 'signed-uninstaller.exe'
            command = [args.cpack, '--config', str(args.build / 'CPackConfig.cmake'),
                       '-G', format_name, '-C', args.config, '-B', str(directory),
                       '-D', 'CPACK_INSTALL_CMAKE_PROJECTS=',
                       '-D', f'CPACK_INSTALLED_DIRECTORIES={stage};/',
                       '-D', 'CPACK_PACKAGE_INSTALL_DIRECTORY=' + args.install_directory,
                       '-D', 'CPACK_INCLUDE_TOPLEVEL_DIRECTORY=ON' if format_name == 'ZIP'
                       else 'CPACK_INCLUDE_TOPLEVEL_DIRECTORY=OFF',
                       '-D', f'BRIDGE_WINDOWS_SIGNED_STAGE={stage}',
                       '-D', f'BRIDGE_WINDOWS_PACKAGING_PYTHON={sys.executable}',
                       '-D', f'CPACK_PRE_BUILD_SCRIPTS={Path(__file__).resolve().with_name("bridge_windows_stage_check.cmake")}']
            env = credential_free_environment()
            if format_name == 'NSIS64':
                # Only this packager needs credentials for its uninstaller signing child.
                env.update(signer.credentials)
                # The uninstaller must use the publisher authorized by the parent verifier.
                env['BRIDGE_WINDOWS_SIGNING_SUBJECT'] = verifier.publisher
                env['BRIDGE_WINDOWS_SIGNING_CA_FILE'] = str(verifier.ca_file)
                env['BRIDGE_WINDOWS_TIMESTAMP_CA_FILE'] = str(verifier.tsa_file)
                command += ['-D', 'CPACK_NSIS_EXTRA_PREINSTALL_COMMANDS=' + nsis_hook()]
                env['BRIDGE_WINDOWS_UNINSTALLER_EVIDENCE'] = str(evidence)
                env['TMPDIR'] = str(work)
                env['TMP'] = str(work)
                env['TEMP'] = str(work)
            subprocess.run(command, env=env, check=True)
            path = directory / (args.name + ('.zip' if format_name == 'ZIP' else '.exe'))
            require(path.is_file(), f'CPack did not create the expected artifact: {path}')
            if format_name == 'ZIP':
                audit_zip(path, expected, args.name)
            else:
                require(evidence.is_file(), 'NSIS did not run the required verified uninstaller signing hook')
                verifier.verify(evidence)
                signer.sign(path)
            candidates.append(path)

        # The producer manifest is the completion record and is installed by
        # the separate Bridge manifest target only after this command succeeds.
        for path in candidates:
            os.replace(path, args.output / path.name)
            print(f'Published signed Windows artifact: {args.output / path.name}', flush=True)
        if evidence.is_file():
            # Retain the exact hook output for later installed-uninstaller validation.
            shutil.copy2(evidence, args.staging / 'signed-uninstaller.exe')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest='operation', required=True)
    build = sub.add_parser('package', help='sign staged installer inputs, create and validate requested packages')
    for field in ('build', 'staging', 'output'):
        build.add_argument('--' + field, type=Path, required=True)
    for field in ('cmake', 'cpack', 'config', 'component', 'name', 'install-directory'):
        build.add_argument('--' + field, required=True)
    build.add_argument('--format', choices=('ZIP', 'NSIS64'), action='append', required=True)
    build.add_argument('--ca-file', type=Path)
    build.add_argument('--timestamp-ca-file', type=Path)
    build.add_argument('--expected-subject-file', type=Path)
    build.add_argument('--owned', action='append', required=True, help='PE path whose existing signature must match the publisher')
    compare = sub.add_parser('compare-stage', help='prove CPack consumed exactly the signed payload')
    compare.add_argument('expected', type=Path)
    compare.add_argument('actual', type=Path)
    args = parser.parse_args()
    if args.operation == 'package':
        package(args)
    else:
        require(inventory(args.expected) == inventory(args.actual), 'CPack staging differs from the signed payload')
        print('Verified CPack staging against the signed payload', flush=True)


if __name__ == '__main__':
    try:
        main()
    except (SigningError, OSError, ValueError, subprocess.CalledProcessError, zipfile.BadZipFile) as error:
        print(f'Windows distribution failed: {error}', file=sys.stderr)
        sys.exit(1)
