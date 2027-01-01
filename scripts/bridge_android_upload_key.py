#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Frank Secilia

"""Manually provision or inspect an Android upload identity, never a development key."""

import argparse
import getpass
import os
from pathlib import Path
import re
import shutil
import stat
import subprocess
import sys
import warnings

DIRECTORY_ENV = "BRIDGE_ANDROID_SIGNING_DIRECTORY"
PASSWORD_ENV = "BRIDGE_ANDROID_SIGNING_PASSWORD"
TOOL_PASSWORD_ENV = "BRIDGE_ANDROID_KEYTOOL_PASSWORD"
KEYSTORE_NAME = "keystore.p12"
CERTIFICATE_NAME = "certificate.pem"
ALIAS = "upload"
VALIDITY_DAYS = 36525


def require_private(path: Path, directory=False):
    """Reject symlinks, unexpected file types, and group or other access."""
    info = path.lstat()
    expected = stat.S_ISDIR if directory else stat.S_ISREG
    if not expected(info.st_mode):
        raise ValueError(f"{path}: expected a private {'directory' if directory else 'regular file'} (not a symlink)")
    if info.st_mode & 0o077:
        raise ValueError(f"{path}: group or other access is not permitted; use chmod {'700' if directory else '600'}")


def read_password(*, allow_prompt=False, confirm=False):
    if PASSWORD_ENV in os.environ:
        password = os.environ[PASSWORD_ENV]
    elif allow_prompt:
        try:
            with warnings.catch_warnings():
                warnings.simplefilter("error", getpass.GetPassWarning)
                password = getpass.getpass("Upload keystore password: ")
                if confirm and password != getpass.getpass("Confirm upload keystore password: "):
                    raise ValueError("password confirmation does not match")
        except getpass.GetPassWarning as error:
            raise ValueError(f"secure password prompt unavailable; supply {PASSWORD_ENV}") from error
    else:
        raise ValueError(f"supply {PASSWORD_ENV} at execution time")
    if len(password) < 6 or any(character in password for character in "\r\n\0"):
        raise ValueError("upload keystore password must contain at least six characters and no line breaks or NULs")
    return password


def read_expected_fingerprint(path: Path):
    lines = [line.strip() for line in path.read_text(encoding="utf-8").splitlines()
             if line.strip() and not line.lstrip().startswith("#")]
    if not lines:
        raise ValueError(f"{path}: no authorized upload certificate is pinned; provision and inspect the identity, then commit its fingerprint")
    if len(lines) != 1 or not re.fullmatch(r"(?:[0-9a-fA-F]{64}|(?:[0-9a-fA-F]{2}:){31}[0-9a-fA-F]{2})", lines[0]):
        raise ValueError(f"{path}: expected exactly one SHA-256 certificate fingerprint (64 hex digits, optionally colon-separated)")
    return lines[0].replace(":", "").upper()


def resolve_directory(argument):
    selected = argument if argument is not None else os.environ.get(DIRECTORY_ENV)
    if not selected:
        raise ValueError(f"select a credential directory explicitly or set {DIRECTORY_ENV}")
    # Resolve the parent, but do not follow an identity-directory symlink.
    path = Path(selected).expanduser().absolute()
    return path.parent.resolve() / path.name


def find_tool(name):
    executable = shutil.which(name)
    if executable is None:
        raise ValueError(f"JDK tool '{name}' was not found on PATH; install a JDK (11 or newer)")
    return executable


def run_tool(command, password):
    # Only the credential-consuming child sees the password. Never include it in argv or diagnostics.
    environment = os.environ.copy()
    for name in (PASSWORD_ENV, TOOL_PASSWORD_ENV):
        environment.pop(name, None)
    environment[TOOL_PASSWORD_ENV] = password
    result = subprocess.run(command, env=environment, stdin=subprocess.DEVNULL, check=False)
    if result.returncode:
        raise ValueError(f"{Path(command[0]).name} failed with exit status {result.returncode}")


def validate_identity_files(directory, certificate=None):
    """Check identity file types and permissions without reading the password."""
    require_private(directory, directory=True)
    keystore = directory / KEYSTORE_NAME
    certificate = directory / CERTIFICATE_NAME if certificate is None else certificate
    require_private(keystore)
    if not stat.S_ISREG(certificate.lstat().st_mode):
        raise ValueError(f"{certificate}: expected a regular public certificate file (not a symlink)")
    return keystore, certificate


def inspect_identity(directory, password, expected_fingerprint=None, *, certificate=None):
    keystore, certificate = validate_identity_files(directory, certificate)
    command = [find_tool("java"), str(Path(__file__).with_name("BridgeAndroidUploadIdentity.java")),
               str(keystore), ALIAS, str(certificate)]
    if expected_fingerprint is not None:
        command.append(expected_fingerprint)
    run_tool(command, password)


def provision(directory, application_id, password):
    if not re.fullmatch(r"[A-Za-z][A-Za-z0-9_]*(?:\.[A-Za-z][A-Za-z0-9_]*)+", application_id):
        raise ValueError("application ID must be a dot-separated Android application identifier")
    keytool = find_tool("keytool")
    find_tool("java")
    # Missing ancestors inherit the private umask; existing ancestors retain their permissions.
    directory.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    # Exclusive directory creation prevents overwriting an identity, including concurrent provisioning.
    directory.mkdir(mode=0o700)
    try:
        keystore = directory / KEYSTORE_NAME
        certificate = directory / CERTIFICATE_NAME
        common = ["-keystore", str(keystore), "-storetype", "PKCS12", "-alias", ALIAS,
                  "-storepass:env", TOOL_PASSWORD_ENV]
        run_tool([keytool, "-genkeypair", *common, "-keyalg", "RSA", "-keysize", "3072",
                  "-sigalg", "SHA256withRSA", "-validity", str(VALIDITY_DAYS),
                  "-dname", f"CN={application_id}", "-noprompt"], password)
        run_tool([keytool, "-exportcert", *common, "-rfc", "-file", str(certificate)], password)
        inspect_identity(directory, password)
    except BaseException:
        # An interrupted or failed provision may already contain a valid private key. Never delete it automatically.
        print(f"Provisioning did not complete. Inspect the retained private directory {directory} before moving or removing it.",
              file=sys.stderr)
        raise
    print(f"Private keystore: {keystore}\nPublic certificate: {certificate}\nAlias: {ALIAS}")
    print("Keep an independent encrypted backup of the keystore and password. Share only the public certificate or fingerprint.")


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, epilog=(
        f"Use a JDK 11+ on a POSIX host. Credentials are never build outputs. Select a private external directory "
        f"explicitly or via {DIRECTORY_ENV}; provision creates missing parents but requires a nonexistent identity directory. "
        f"Passwords are prompted without echo or supplied at execution time through {PASSWORD_ENV}. "
        "The password is never saved by this script. Inspect verifies the certificate, "
        "its validity and the matching private key; an expected fingerprint also authorizes the identity."))
    commands = parser.add_subparsers(dest="command", required=True)
    create = commands.add_parser("provision", help="create a new PKCS#12 identity and PEM certificate")
    create.add_argument("directory", nargs="?")
    create.add_argument("--application-id", required=True, help="descriptive certificate common name, not proof of authorization")
    inspect = commands.add_parser("inspect", help="inspect an existing identity; never modify it")
    inspect.add_argument("directory", nargs="?")
    inspect.add_argument("--certificate-file", type=Path, help="public certificate path; defaults to certificate.pem in the identity directory")
    inspect.add_argument("--expected-fingerprint-file", type=Path, help="require the SHA-256 pin in this public text file")
    args = parser.parse_args(argv)
    try:
        if os.name != "posix":
            raise ValueError("upload-key provisioning and inspection require a POSIX host; private Windows ACL enforcement is not implemented")
        os.umask(0o077)
        directory = resolve_directory(args.directory)
        if args.command == "provision":
            if os.path.lexists(directory):
                raise ValueError(f"{directory}: refusing to overwrite an existing identity directory")
            provision(directory, args.application_id, read_password(allow_prompt=True, confirm=True))
        else:
            expected = read_expected_fingerprint(args.expected_fingerprint_file) if args.expected_fingerprint_file else None
            validate_identity_files(directory, args.certificate_file)
            inspect_identity(directory, read_password(allow_prompt=True), expected, certificate=args.certificate_file)
        return 0
    except (OSError, ValueError, EOFError, KeyboardInterrupt) as error:
        print(f"Android upload key: {error or type(error).__name__}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
