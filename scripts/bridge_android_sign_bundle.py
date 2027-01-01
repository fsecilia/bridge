#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Frank Secilia

"""Sign a previously validated unsigned AAB, or verify every entry of a signed AAB.

This is a signature operation, not bundletool structure or source freshness validation.
Signing never changes the input and replaces the output only after verification.
"""

import argparse
import hashlib
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import zipfile

from bridge_android_bundle import entries, require
from bridge_android_upload_key import (
    ALIAS, PASSWORD_ENV, TOOL_PASSWORD_ENV, find_tool, inspect_identity,
    read_expected_fingerprint, read_password, resolve_directory, run_tool, validate_identity_files,
)

SIGNATURE_FILES = {"META-INF/MANIFEST.MF", "META-INF/UPLOAD.SF", "META-INF/UPLOAD.RSA"}
REQUIRED_FILES = {"BundleConfig.pb", "base/manifest/AndroidManifest.xml", "base/dex/classes.dex", "base/resources.pb"}


def inventory(path, *, signed):
    with zipfile.ZipFile(path) as archive:
        names = entries(archive)
        require(len({entry.filename for entry in archive.infolist()}) == len(archive.infolist()),
                f"{path}: duplicate ZIP entry")
        require(all(not entry.is_dir() or entry.file_size == 0 for entry in archive.infolist()),
                f"{path}: directory entry contains payload bytes")
        # Module root metadata under base/ is ordinary payload and must be signed like everything else.
        signature = {name for name in names if name.upper().startswith("META-INF/")}
        require(signature == (SIGNATURE_FILES if signed else set()),
                f"{path}: unexpected or missing JAR signature metadata: {sorted(signature)}")
        payload = names - signature
        require(REQUIRED_FILES <= payload, f"{path}: missing required bundle entries: {sorted(REQUIRED_FILES - payload)}")
        result = {}
        for name in payload:
            sha = hashlib.sha256()
            with archive.open(name) as stream:
                for chunk in iter(lambda: stream.read(1024 * 1024), b""):
                    sha.update(chunk)
            result[name] = sha.hexdigest()
        return result


def verify(bundle, expected):
    payload = inventory(bundle, signed=True)
    environment = os.environ.copy()
    for name in (PASSWORD_ENV, TOOL_PASSWORD_ENV):
        environment.pop(name, None)
    subprocess.run([find_tool("java"), str(Path(__file__).with_name("BridgeAndroidBundleSignature.java")),
                    str(bundle), expected], env=environment, stdin=subprocess.DEVNULL, check=True)
    return payload


def sign(source, output, expected, *, certificate=None):
    require(source != output and not (output.exists() and source.samefile(output)),
            "signed output must differ from the unsigned input")
    directory = resolve_directory(None)
    require(not output.is_relative_to(directory.resolve()), "signed output must be outside the credential directory")
    keystore, certificate = validate_identity_files(directory, certificate)
    require(output != certificate.resolve() and not (output.exists() and output.samefile(certificate)),
            "signed output must differ from the public certificate")
    password = read_password(allow_prompt=True)
    inspect_identity(directory, password, expected, certificate=certificate)
    output.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="android-sign-", dir=output.parent) as temp:
        snapshot = Path(temp) / "unsigned.aab"
        candidate = Path(temp) / "signed.aab"
        shutil.copyfile(source, snapshot)
        payload = inventory(snapshot, signed=False)
        run_tool([find_tool("jarsigner"), "-keystore", str(keystore), "-storetype", "PKCS12",
                  "-storepass:env", TOOL_PASSWORD_ENV, "-sigalg", "SHA256withRSA", "-digestalg", "SHA-256",
                  "-sigfile", "UPLOAD", "-signedjar", str(candidate), str(snapshot), ALIAS], password)
        require(verify(candidate, expected) == payload, "signed bundle payload differs from the unsigned input")
        candidate.replace(output)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    for command in ("sign", "verify"):
        operation = commands.add_parser(command)
        operation.add_argument("--bundle", type=Path, required=True)
        operation.add_argument("--expected-fingerprint-file", type=Path, required=True)
        if command == "sign":
            operation.add_argument("--output", type=Path, required=True)
            operation.add_argument("--certificate-file", type=Path, help="public certificate path; defaults to certificate.pem in the identity directory")
    args = parser.parse_args(argv)
    try:
        expected = read_expected_fingerprint(args.expected_fingerprint_file)
        bundle = args.bundle.resolve(strict=True)
        require(bundle.is_file() and bundle.suffix == ".aab", "input must be an existing .aab file")
        if args.command == "sign":
            require(os.name == "posix", "upload signing requires a POSIX host")
            os.umask(0o077)
            output = args.output.resolve()
            require(output.suffix == ".aab", "output must have an .aab extension")
            sign(bundle, output, expected, certificate=args.certificate_file)
            print(f"Android upload-signed bundle (not published): {output}")
        else:
            verify(bundle, expected)
            print(f"Android bundle signature verified: {bundle}")
    except (OSError, ValueError, EOFError, KeyboardInterrupt, zipfile.BadZipFile, subprocess.SubprocessError) as error:
        print(f"Android bundle {args.command}: {error or type(error).__name__}; operation failed", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
