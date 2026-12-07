#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Frank Secilia

"""Build, validate and install a device-specific APK set from an upload-signed AAB.

Uses an existing build-tree development keystore, never the upload key or a
host-global debug identity. Does not uninstall, clear data or publish artifacts.
"""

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

from bridge_android_bundle import entries, require
from bridge_android_native import MACHINES
from bridge_android_sign_bundle import verify
from bridge_android_upload_key import PASSWORD_ENV, TOOL_PASSWORD_ENV, find_tool, read_expected_fingerprint


def run(command, *, capture=False):
    environment = os.environ.copy()
    for name in (PASSWORD_ENV, TOOL_PASSWORD_ENV):
        environment.pop(name, None)
    return subprocess.run(command, env=environment, stdin=subprocess.DEVNULL,
                          stdout=subprocess.PIPE if capture else None, check=True).stdout


def check_apks(candidate, bundle, abi, certificate, zipalign, apksigner, work):
    with zipfile.ZipFile(bundle) as source:
        expected = {name.removeprefix("base/"): hashlib.sha256(source.read(name)).hexdigest()
                    for name in entries(source) if name.startswith(f"base/lib/{abi}/")}
    require(expected, f"bundle contains no native libraries for {abi}")
    actual = {}
    with zipfile.ZipFile(candidate) as archive:
        names = entries(archive)
        apks = sorted(name for name in names if name.endswith(".apk"))
        require("toc.pb" in names and apks, "bundletool did not produce an APK set with a table of contents")
        for index, name in enumerate(apks):
            print(f"Checking {name}", flush=True)
            apk = work / f"check-{index}.apk"
            with archive.open(name) as source, apk.open("wb") as destination:
                shutil.copyfileobj(source, destination)
            run([zipalign, "-c", "-P", "16", "4", str(apk)])
            result = run([apksigner, "verify", "--print-certs", str(apk)], capture=True).decode("utf-8")
            fingerprints = re.findall(r"^Signer #\d+ certificate SHA-256 digest: ([0-9a-fA-F]{64})\s*$", result, re.M)
            require([value.lower() for value in fingerprints] == [certificate],
                    f"{name}: APK signer differs from the selected development certificate")
            with zipfile.ZipFile(apk) as payload:
                for library in sorted(entries(payload)):
                    if not library.startswith("lib/"):
                        continue
                    require(library in expected and library not in actual,
                            f"{name}: unexpected or duplicate native library {library}")
                    if payload.getinfo(library).compress_type != zipfile.ZIP_STORED:
                        print(f"WARNING: {name}: {library} is compressed; ZIP page alignment applies only to stored libraries",
                              file=sys.stderr)
                    actual[library] = hashlib.sha256(payload.read(library)).hexdigest()
    require(actual == expected, "APK native library inventory or bytes differ from the selected ABI in the AAB")
    print(f"Verified {len(apks)} APKs and {len(actual)} native libraries for {abi}", flush=True)


def install(args):
    bundle = args.bundle.resolve(strict=True)
    key = args.keystore.resolve(strict=True)
    output = args.output.resolve()
    require(bundle.is_file() and bundle.suffix == ".aab", "input must be an existing .aab")
    require(key.is_file() and key.name == "debug.keystore", "select the existing build-tree debug.keystore")
    require(output.suffix == ".apks", "output must have an .apks extension")
    expected = read_expected_fingerprint(args.expected_fingerprint_file)
    adb = [str(args.adb.resolve(strict=True)), "-s", args.device_id]
    abi = run([*adb, "shell", "getprop", "ro.product.cpu.abi"], capture=True).decode().strip()
    require(abi == args.abi, f"device {args.device_id} reports ABI {abi!r}, expected {args.abi}")
    pages = run([*adb, "shell", "getconf", "PAGE_SIZE"], capture=True).decode().strip()
    require(pages.isdecimal() and int(pages) > 0, f"invalid device page size: {pages!r}")
    print(f"Device {args.device_id}: {abi}, {pages}-byte pages", flush=True)
    if args.require_16k:
        require(pages == "16384", "this acceptance test requires a 16 KB-page device")
    certificate = hashlib.sha256(run([find_tool("keytool"), "-exportcert", "-keystore", str(key),
                                      "-alias", "androiddebugkey", "-storepass", "android"], capture=True)).hexdigest()
    tool = [find_tool("java"), "-jar", str(args.bundletool.resolve(strict=True))]
    output.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="android-install-", dir=output.parent) as directory:
        work = Path(directory)
        snapshot = work / "signed.aab"
        candidate = work / "device.apks"
        shutil.copyfile(bundle, snapshot)
        verify(snapshot, expected)
        run([*tool, "validate", f"--bundle={snapshot}"])
        run([*tool, "build-apks", f"--bundle={snapshot}", f"--output={candidate}", "--connected-device",
             f"--device-id={args.device_id}", f"--adb={adb[0]}", f"--aapt2={args.aapt2.resolve(strict=True)}",
             f"--ks={key}", "--ks-key-alias=androiddebugkey", "--ks-pass=pass:android", "--key-pass=pass:android"])
        check_apks(candidate, snapshot, abi, certificate, str(args.zipalign.resolve(strict=True)),
                   str(args.apksigner.resolve(strict=True)), work)
        run([*tool, "install-apks", f"--apks={candidate}", f"--device-id={args.device_id}", f"--adb={adb[0]}"])
        candidate.replace(output)
    print(f"Installed bundle-derived APK set on {args.device_id}: {output}")


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("bundle", "expected-fingerprint-file", "bundletool", "aapt2", "adb", "zipalign", "apksigner",
                 "keystore", "output"):
        parser.add_argument(f"--{name}", type=Path, required=True)
    parser.add_argument("--device-id", required=True)
    parser.add_argument("--abi", choices=sorted(MACHINES), required=True)
    parser.add_argument("--require-16k", action="store_true")
    args = parser.parse_args(argv)
    try:
        require(bool(args.device_id.strip()), "an explicit device serial is required")
        install(args)
    except (OSError, ValueError, EOFError, KeyboardInterrupt, zipfile.BadZipFile, subprocess.SubprocessError) as error:
        print(f"Android bundle installation: {error or type(error).__name__}; operation failed. "
              "No automatic uninstall or data clearing was attempted. Inspect the device and do not use a retained APK set as the new result.",
              file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
