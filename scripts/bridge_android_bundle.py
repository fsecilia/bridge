#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Frank Secilia

"""Assemble an unsigned AAB from both validated Android native producer archives.

Requires host Python 3.9+, a JDK, bundletool's standalone JAR, protobuf-capable
AAPT2, the exact compile SDK android.jar, and LLVM objcopy. Writes only the
requested build-local AAB after successful structure and payload validation.
This is not a release publication, source freshness proof, or signing operation.
"""

import argparse
import json
from pathlib import Path
import re
import stat
import subprocess
import sys
import tempfile
import xml.etree.ElementTree as ET
import zipfile

from bridge_android_native import ANDROID, MACHINES, digest, inspect_elf, manifest_identity

METADATA = "com.android.tools.build.debugsymbols"
COMMON_FIELDS = ("identity", "configuration", "android_jar_sha256", "system_libraries_sha256",
                 "java_sources", "common_files")


def require(condition, message):
    if not condition:
        raise ValueError(message)


def entries(archive):
    result = set()
    for entry in archive.infolist():
        name = entry.filename
        require(not name.startswith("/") and "\\" not in name and ":" not in name
                and all(part not in ("", ".", "..") for part in name.rstrip("/").split("/")),
                f"unsafe ZIP entry: {name}")
        require(not stat.S_ISLNK(entry.external_attr >> 16), f"ZIP symlink: {name}")
        if entry.is_dir():
            continue
        require(name not in result, f"duplicate ZIP entry: {name}")
        result.add(name)
    return result


def unique_object(pairs):
    result = {}
    for key, value in pairs:
        require(key not in result, f"duplicate JSON key: {key}")
        result[key] = value
    return result


def read_producer(path, work, identity, sdk_hash):
    with zipfile.ZipFile(path) as archive:
        actual = entries(archive)
        metadata = json.loads(archive.read("producer.json"), object_pairs_hook=unique_object)
        abi = metadata["abi"]
        require(abi in MACHINES and metadata["schema"] == 1 and metadata["configuration"] == "RelWithDebInfo",
                f"{path}: unsupported producer ABI, schema or configuration")
        require(metadata["identity"] == identity, f"{path}: producer release identity differs from expected {identity}")
        require(metadata["android_jar_sha256"] == sdk_hash, f"{path}: compile SDK android.jar differs")
        common = metadata["common_files"]
        require({"AndroidManifest.xml", "dex/classes.dex"}.issubset(common), f"{path}: missing common inputs")
        expected = {"producer.json"}
        root = work / abi
        require(not root.exists(), f"{path}: duplicate ABI {abi}")
        root.mkdir()

        def stage(name, sha):
            require(name in actual and name not in expected, f"{path}: missing or duplicate declared entry {name}")
            data = archive.read(name)
            require(digest(data) == sha, f"{path}: digest mismatch for {name}")
            expected.add(name)
            destination = root / name
            destination.parent.mkdir(parents=True, exist_ok=True)
            destination.write_bytes(data)
            return destination

        for name, sha in common.items():
            require(name in ("AndroidManifest.xml", "dex/classes.dex") or name.startswith(("res/", "assets/")),
                    f"{path}: unexpected common input {name}")
            stage(name, sha)
        manifest = (root / "AndroidManifest.xml").read_bytes()
        require(manifest_identity(manifest, identity["compile_api"]) == identity, f"{path}: manifest identity mismatch")
        require(ET.fromstring(manifest).find("instrumentation") is None, f"{path}: instrumentation manifest not allowed")
        require((root / "dex/classes.dex").stat().st_size > 0, f"{path}: empty DEX")
        names = set()
        for library in metadata["libraries"]:
            name = library["name"]
            require(re.fullmatch(r"lib[A-Za-z0-9_.+-]+\.so", name) and name not in names,
                    f"{path}: invalid or duplicate runtime library {name}")
            names.add(name)
            runtime_name, symbols_name = f"lib/{abi}/{name}", f"symbols/{abi}/{name}"
            require(library["runtime"] == runtime_name and library["symbols"] == symbols_name,
                    f"{path}: invalid runtime or symbol entry for {name}")
            runtime = stage(runtime_name, library["runtime_sha256"])
            symbols = stage(symbols_name, library["symbols_sha256"])
            before, after = inspect_elf(symbols, abi), inspect_elf(runtime, abi)
            for field in ("build_id", "needed", "soname"):
                require(before[field] == after[field] == library[field], f"{path}: {name} ELF {field} mismatch")
            ranges = lambda info: [(load[0], load[2], load[4]) for load in info["loads"]]
            require(ranges(before) == ranges(after), f"{path}: {name} load ranges differ")
            require(not after["debug_sections"] and not after["symbol_table"], f"{path}: unstripped runtime {name}")
            require(before["dwarf_sections"] == library["dwarf_sections"] and
                    before["symbol_table"] == library["symbol_table"], f"{path}: {name} symbol metadata mismatch")
            require(min(load[-1] for load in after["loads"]) == library["min_load_alignment"],
                    f"{path}: {name} load alignment metadata mismatch")
            require(name != "libmain.so" or before["dwarf_sections"], f"{path}: application DWARF missing")
        require({"libmain.so", "libSDL3.so"}.issubset(names), f"{path}: required runtime libraries missing")
        require(actual == expected, f"{path}: undeclared ZIP entries: {sorted(actual - expected)}")
        return metadata, root


def run(*command, capture=False):
    result = subprocess.run([str(arg) for arg in command], check=True, text=True,
                            stdout=subprocess.PIPE if capture else None)
    return result.stdout


def build(args, work):
    identity = {field: getattr(args, field) for field in
                ("application_id", "version_name", "version_code", "min_api", "target_api", "compile_api")}
    sdk_hash = digest(args.android_jar.read_bytes())
    producers = [read_producer(path, work, identity, sdk_hash) for path in args.producer]
    require({report["abi"] for report, _ in producers} == set(MACHINES), "both ARM64 and x86-64 producers are required")
    report, common = producers[0]
    for other, _ in producers[1:]:
        for field in COMMON_FIELDS:
            if report[field] != other[field]:
                detail = ""
                if isinstance(report[field], dict) and isinstance(other[field], dict):
                    keys = report[field].keys() | other[field].keys()
                    detail = ": " + ", ".join(sorted(key for key in keys if report[field].get(key) != other[field].get(key)))
                raise ValueError(f"cross-ABI mismatch: {field}{detail}")
        require({lib["name"] for lib in report["libraries"]} == {lib["name"] for lib in other["libraries"]},
                "cross-ABI mismatch: runtime library inventory")

    # The raw resources are shared across ABI trees; recompile them in the host staging tree.
    flats = work / "compiled"
    flats.mkdir()
    if (common / "res").is_dir():
        run(args.aapt2, "compile", "--dir", common / "res", "-o", flats)
        require(any(flats.glob("*.flat")), "AAPT2 produced no compiled resources")
    resources = work / "resources-proto.apk"
    link = [args.aapt2, "link", "--proto-format", "-o", resources, "-I", args.android_jar,
            "--manifest", common / "AndroidManifest.xml", "--min-sdk-version", args.min_api,
            "--target-sdk-version", args.target_api]
    if (common / "res").is_dir():
        link.append("--auto-add-overlay")
        for flat in sorted(flats.glob("*.flat")):
            link.extend(("-R", flat))
    run(*link)
    module = work / "base.zip"
    payload = {}
    with zipfile.ZipFile(module, "w", compression=zipfile.ZIP_DEFLATED) as base:
        def add(name, data):
            require(name not in payload, f"duplicate base module entry: {name}")
            base.writestr(name, data)
            payload[name] = digest(data)

        with zipfile.ZipFile(resources) as linked:
            names = entries(linked)
            require({"AndroidManifest.xml", "resources.pb"}.issubset(names), "AAPT2 did not produce protobuf resources")
            for name in sorted(names):
                require(name in ("AndroidManifest.xml", "resources.pb") or name.startswith("res/"),
                        f"unexpected linked resource entry: {name}")
                add("manifest/AndroidManifest.xml" if name == "AndroidManifest.xml" else name, linked.read(name))
        for name in sorted(report["common_files"]):
            if name.startswith(("dex/", "assets/")):
                add(name, (common / name).read_bytes())
        for producer, root in producers:
            for library in producer["libraries"]:
                name = library["runtime"]
                add(name, (root / name).read_bytes())

    # Follow AGP's FULL native debug metadata layout; no debug bytes go into base/lib.
    metadata_files = {}
    for producer, root in producers:
        for library in producer["libraries"]:
            name = library["name"]
            if not library["symbol_table"] and not library["dwarf_sections"]:
                print(f"WARNING: {producer['abi']}/{name}: no native debug metadata to embed", file=sys.stderr)
                continue
            source = root / library["symbols"]
            debug = source.with_suffix(".so.dbg")
            run(args.objcopy, "--only-keep-debug", source, debug)
            info = inspect_elf(debug, producer["abi"], debug_only=True)
            require(info["build_id"] == library["build_id"] and info["dwarf_sections"] == library["dwarf_sections"]
                    and info["symbol_table"] == library["symbol_table"], f"{source}: extracted debug metadata mismatch")
            metadata_files[f"{METADATA}/{producer['abi']}/{name}.dbg"] = debug

    config = work / "BundleConfig.json"
    config.write_text(json.dumps({"optimizations": {"uncompressNativeLibraries": {
        "enabled": True, "alignment": "PAGE_ALIGNMENT_16K"}}}), encoding="utf-8")
    candidate = work / "unsigned.aab"
    bundletool = [args.java, "-jar", args.bundletool]
    command = [*bundletool, "build-bundle", f"--modules={module}", f"--output={candidate}", f"--config={config}"]
    for name, path in sorted(metadata_files.items()):
        command.append(f"--metadata-file={name}:{path}")
    run(*command)
    run(*bundletool, "validate", f"--bundle={candidate}")
    dumped = json.loads(run(*bundletool, "dump", "config", f"--bundle={candidate}", capture=True))
    native_config = dumped["optimizations"]["uncompressNativeLibraries"]
    require(native_config.get("enabled") is True and native_config.get("alignment") == "PAGE_ALIGNMENT_16K",
            "bundle does not request 16 KB uncompressed native library alignment")
    manifest = run(*bundletool, "dump", "manifest", f"--bundle={candidate}", "--module=base", capture=True)
    require(manifest_identity(manifest, args.compile_api) == identity, "final bundle manifest identity mismatch")
    require(ET.fromstring(manifest).find("instrumentation") is None, "bundle contains instrumentation")
    with zipfile.ZipFile(candidate) as archive:
        names = entries(archive)
        required = {"BundleConfig.pb", *[f"base/{name}" for name in payload],
                    *[f"BUNDLE-METADATA/{name}" for name in metadata_files]}
        # bundletool generates targeting metadata and may normalize the protobuf manifest/resource table.
        extra = names - required
        require(required <= names and extra <= {"base/native.pb", "base/assets.pb"},
                f"unexpected bundle inventory: missing {sorted(required - names)}, extra {sorted(extra)}")
        for name, sha in payload.items():
            if name not in ("manifest/AndroidManifest.xml", "resources.pb"):
                require(digest(archive.read(f"base/{name}")) == sha, f"bundle payload changed: {name}")
        for name, path in metadata_files.items():
            require(archive.read(f"BUNDLE-METADATA/{name}") == path.read_bytes(), f"bundle symbols changed: {name}")
    candidate.replace(args.output)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("output", "aapt2", "android-jar", "bundletool", "objcopy"):
        parser.add_argument("--" + name, type=Path, required=True)
    parser.add_argument("--java", default="java", help="host Java executable (default: java on PATH)")
    parser.add_argument("--producer", type=Path, action="append", required=True, help="one native inputs ZIP per ABI")
    for name in ("application-id", "version-name"):
        parser.add_argument("--" + name, required=True)
    for name in ("version-code", "min-api", "target-api", "compile-api"):
        parser.add_argument("--" + name, type=int, required=True)
    args = parser.parse_args()
    try:
        require(len(args.producer) == len(MACHINES), "exactly two native producer archives are required")
        for name in ("aapt2", "android_jar", "bundletool", "objcopy"):
            path = getattr(args, name).resolve(strict=True)
            require(path.is_file(), f"missing tool or SDK file: {path}")
            setattr(args, name, path)
        args.output = args.output.resolve()
        require(args.output.suffix == ".aab", "output must have an .aab extension")
        args.output.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(prefix="android-bundle-", dir=args.output.parent) as temp:
            build(args, Path(temp))
    except (OSError, ValueError, KeyError, TypeError, ET.ParseError, zipfile.BadZipFile, subprocess.SubprocessError) as error:
        print(f"Android bundle assembly: {error}; no new unsigned bundle was produced", file=sys.stderr)
        return 1
    print(f"Android unsigned bundle (not for upload): {args.output}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
