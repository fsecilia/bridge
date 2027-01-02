#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Frank Secilia

"""Build both native presets, validate, sign and publish an Android release."""

import argparse
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import xml.etree.ElementTree as ET
import zipfile

from bridge_android_bundle import entries, require
from bridge_android_bundle_tools import resolve, record, version
from bridge_android_native import ANDROID, file_digest, digest, manifest_identity
from bridge_android_upload_key import PASSWORD_ENV, TOOL_PASSWORD_ENV, read_expected_fingerprint


def run(*command, cwd=None, capture=False, signing=False):
    environment = os.environ.copy()
    if not signing:
        environment.pop(PASSWORD_ENV, None)
    environment.pop(TOOL_PASSWORD_ENV, None)
    result = subprocess.run([str(arg) for arg in command], cwd=cwd, env=environment,
                            check=True, text=True, stdout=subprocess.PIPE if capture else None)
    return result.stdout


def git_record(path):
    if not (path / ".git").exists():
        print(f"WARNING: no independent Git metadata at {path}", file=sys.stderr)
        return {"status": "not_run", "reason": "no independent Git metadata at this path"}
    return {"revision": run("git", "rev-parse", "HEAD", cwd=path, capture=True).strip(),
            "dirty": bool(run("git", "status", "--porcelain", "--untracked-files=normal",
                              "--ignore-submodules=none", cwd=path, capture=True).strip())}


def check_producer_tree(tree, source):
    cache = {}
    for line in (tree / "CMakeCache.txt").read_text(encoding="utf-8").splitlines():
        if line.startswith(("#", "//")) or "=" not in line:
            continue
        key, value = line.split("=", 1)
        cache[key.split(":", 1)[0]] = value
    require(Path(cache["CMAKE_HOME_DIRECTORY"]).resolve() == source,
            f"producer tree uses a different source: {tree}")
    require(cache["CMAKE_BUILD_TYPE"] == "RelWithDebInfo", f"unexpected producer configuration: {tree}")


def read_asset_list(path):
    """Read one asset name and absolute source path per UTF-8, tab-separated row."""
    assets = []
    seen = set()
    with path.open(encoding="utf-8") as stream:
        for number, line in enumerate(stream, 1):
            fields = line.rstrip("\n").split("\t")
            require(len(fields) == 2 and all(fields),
                    f"{path}:{number}: expected asset name and absolute file path separated by one tab")
            name, source = fields
            require(Path(source).is_absolute(), f"{path}:{number}: asset source path must be absolute: {source}")
            require(name not in seen, f"{path}:{number}: duplicate expected production asset: {name}")
            seen.add(name)
            assets.append((name, source))
    return assets


def production_content(bundle, manifest, identity, assets, libraries, activity, gles):
    require(manifest_identity(manifest, identity["compile_api"]) == identity, "signed manifest identity differs")
    root = ET.fromstring(manifest)
    app = root.find("application")
    require(root.find("instrumentation") is None, "production manifest contains instrumentation")
    if activity:
        components = [child for child in app if child.tag in ("activity", "activity-alias", "service", "receiver", "provider")]
        require(len(components) == 1 and components[0].tag == "activity" and
                components[0].get(ANDROID + "name") == activity,
                "production manifest contains unexpected application components")
    if gles:
        require(any(feature.get(ANDROID + "glEsVersion") is not None and
                    int(feature.get(ANDROID + "glEsVersion"), 0) == int(gles, 0) and
                    feature.get(ANDROID + "required", "true") == "true" for feature in root.findall("uses-feature")),
                "production manifest does not require the expected GLES version")
    expected_assets = {f"base/assets/{name}": file_digest(Path(path)) for name, path in assets}
    require(len(expected_assets) == len(assets), "duplicate expected production asset")
    expected_libs = {f"base/lib/{abi}/{name}" for abi in ("arm64-v8a", "x86_64") for name in libraries}
    with zipfile.ZipFile(bundle) as archive:
        names = entries(archive)
        for prefix, expected in (("base/assets/", set(expected_assets)), ("base/lib/", expected_libs)):
            actual = {name for name in names if name.startswith(prefix)}
            require(actual == expected, f"production {prefix} inventory differs: missing {sorted(expected - actual)}, "
                                       f"unexpected {sorted(actual - expected)}")
        for name, sha in expected_assets.items():
            require(digest(archive.read(name)) == sha, f"production asset differs from authored input: {name}")


def distribute(args):
    source = args.source.resolve(strict=True)
    output = args.output.absolute()
    require(not output.is_symlink(), f"publication directory must not be a symlink: {output}")
    output.mkdir(parents=True, exist_ok=True)
    completion = output / "manifest.json"
    artifact = output / args.filename
    require(artifact.name == args.filename and artifact.suffix == ".aab", "expected a simple AAB filename")
    # These are the only published files owned by this invocation. Remove the completion record first.
    completion.unlink(missing_ok=True)
    artifact.unlink(missing_ok=True)
    require(not any(output.iterdir()), f"unexpected files in dedicated Android publication directory: {output}")
    require({abi for abi, _, _ in args.producer} == {"arm64-v8a", "x86_64"} and len(args.producer) == 2,
            "exactly one producer per ABI is required")
    assets = read_asset_list(args.asset_list) if args.asset_list is not None else args.asset
    scripts = Path(__file__).resolve().parent
    expected = read_expected_fingerprint(args.expected_fingerprint_file)
    identity = {field: getattr(args, field) for field in
                ("application_id", "version_name", "version_code", "min_api", "target_api", "compile_api")}
    archives, descriptions, compilers = [], [], {}
    for abi, preset, directory in args.producer:
        tree = Path(directory).resolve()
        print(f"Building Android {abi} producer ({preset})", flush=True)
        run(args.cmake, "--preset", preset, cwd=source)
        check_producer_tree(tree, source)
        run(args.cmake, "--build", "--preset", preset, "--target", args.producer_target, cwd=source)
        archive = tree / "android-native-inputs.zip"
        description = archive.with_name(archive.name + ".tools.json")
        producer = json.loads(description.read_text(encoding="utf-8"))
        require(producer["abi"] == abi, f"wrong ABI export: {archive}")
        compilers[abi] = {}
        for name in ("compiler", "build_tool"):
            path = Path(producer[name])
            compilers[abi][name] = record(path, version(path, "--version"))
        archives.append(archive)
        descriptions.append(description)
    tools = resolve(args.aapt2 or os.environ.get("BRIDGE_ANDROID_BUNDLE_AAPT2", ""),
                    args.bundletool or os.environ.get("BRIDGE_ANDROID_BUNDLETOOL_JAR", ""),
                    "java", descriptions, args.compile_api)
    tools["cmake"] = record(Path(args.cmake), version(args.cmake, "--version"))
    tools["python"] = {"path": sys.executable, "version": sys.version}
    tools["native_builds"] = compilers
    repositories = {".": git_record(source)}
    for repository in args.repository:
        repositories[repository] = git_record(source / repository)
    args.staging.mkdir(parents=True, exist_ok=True)
    require(args.staging.stat().st_dev == output.stat().st_dev, "staging and publication must be on the same filesystem")
    with tempfile.TemporaryDirectory(prefix="android-release-", dir=args.staging) as temporary:
        work = Path(temporary)
        unsigned, signed = work / "unsigned.aab", work / "signed.aab"
        command = [sys.executable, scripts / "bridge_android_bundle.py", "--output", unsigned]
        for archive in archives:
            command.extend(("--producer", archive))
        for name, value in identity.items():
            command.extend(("--" + name.replace("_", "-"), value))
        for name in ("aapt2", "bundletool", "android_jar", "objcopy", "java"):
            command.extend(("--" + name.replace("_", "-"), tools[name]["path"]))
        run(*command)
        signing = [sys.executable, scripts / "bridge_android_sign_bundle.py"]
        pin = ["--expected-fingerprint-file", args.expected_fingerprint_file]
        certificate = ["--certificate-file", args.certificate_file] if args.certificate_file is not None else []
        run(*signing, "sign", "--bundle", unsigned, "--output", signed, *pin, *certificate, signing=True)
        run(*signing, "verify", "--bundle", signed, *pin)
        bundletool = [tools["java"]["path"], "-jar", tools["bundletool"]["path"]]
        run(*bundletool, "validate", f"--bundle={signed}")
        manifest = run(*bundletool, "dump", "manifest", f"--bundle={signed}", "--module=base", capture=True)
        production_content(signed, manifest, identity, assets, args.library, args.activity, args.gles)
        report = {"schema_version": 1, "artifacts": [{"type": "android-aab", "platform": "android",
                   "version": args.version_name, "release_revision": args.version_code,
                   "path": artifact.name, "sha256": file_digest(signed), "validation": "passed"}],
                  "android": identity, "abis": [abi for abi, _, _ in args.producer],
                  "signing": {"policy": "play-upload-key", "certificate_sha256": expected},
                  "repositories": repositories, "tools": tools,
                  "validation": {"native_producers": "passed", "cross_abi_assembly": "passed",
                                 "upload_signature": "passed", "bundletool": "passed", "production_content": "passed",
                                 "device_installation": "not_run", "16k_runtime": "not_run", "play_delivery": "not_run",
                                 "play_symbolication": "not_run", "game_tests": "not_run"}}
        candidate = work / "manifest.json"
        candidate.write_text(json.dumps(report, indent=2, sort_keys=True) + "\n", encoding="utf-8")
        signed.replace(artifact)
        candidate.replace(completion)
    print(f"Published Android release: {artifact}\nCompletion manifest: {completion}")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("source", "output", "staging", "expected-fingerprint-file"):
        parser.add_argument("--" + name, type=Path, required=True)
    parser.add_argument("--certificate-file", type=Path, help="public certificate to use when signing")
    for name in ("cmake", "filename", "producer-target", "application-id", "version-name"):
        parser.add_argument("--" + name, required=True)
    for name in ("version-code", "min-api", "target-api", "compile-api"):
        parser.add_argument("--" + name, type=int, required=True)
    for name in ("aapt2", "bundletool", "activity", "gles"):
        parser.add_argument("--" + name, default="")
    parser.add_argument("--producer", nargs=3, action="append", required=True, metavar=("ABI", "PRESET", "TREE"))
    parser.add_argument("--repository", action="append", default=[])
    asset_input = parser.add_mutually_exclusive_group()
    asset_input.add_argument("--asset", nargs=2, action="append", default=[], metavar=("NAME", "FILE"))
    asset_input.add_argument("--asset-list", type=Path, help="UTF-8 asset inventory: NAME<TAB>ABSOLUTE_FILE per line")
    parser.add_argument("--library", action="append", required=True)
    try:
        distribute(parser.parse_args())
    except (OSError, ValueError, KeyError, TypeError, ET.ParseError, zipfile.BadZipFile, subprocess.SubprocessError) as error:
        print(f"Android distribution failed: {error}; no new release was completed", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
