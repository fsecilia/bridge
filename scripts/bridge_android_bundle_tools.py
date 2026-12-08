#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Frank Secilia

"""Resolve host bundle tools from explicit paths and configured native producers.

The producer descriptions are build-local configuration records, not freshness
proofs. No SDK discovery, download, build, or credential access occurs here.
"""

import argparse
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import zipfile

from bridge_android_bundle import entries, require, unique_object
from bridge_android_native import file_digest

ABIS = {"arm64-v8a", "x86_64"}


def file_path(value, name, executable=False):
    require(isinstance(value, str) and value and Path(value).is_absolute(),
            f"{name}: an explicit absolute path is required")
    path = Path(value)
    require(path.is_file(), f"{name}: not a regular file: {path}")
    if executable:
        require(os.access(path, os.X_OK), f"{name}: not executable: {path}")
    return path


def version(*command):
    environment = dict(os.environ)
    environment.pop("BRIDGE_ANDROID_SIGNING_PASSWORD", None)
    result = subprocess.run([str(arg) for arg in command], text=True, env=environment,
                            stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=60)
    text = result.stdout.strip()
    require(result.returncode == 0, f"{command[0]} version check exited {result.returncode}: {text}")
    require(text, f"tool reported no version: {command[0]}")
    return text


def record(path, reported_version=None):
    result = {"path": str(path), "sha256": file_digest(path)}
    if reported_version is not None:
        result["version"] = reported_version
    return result


def resolve(aapt2, bundletool, java, descriptions, compile_api):
    require(len(descriptions) == len(ABIS), "exactly two configured producer tool descriptions are required")
    producers = {}
    for description in descriptions:
        try:
            data = json.loads(description.read_text(encoding="utf-8"), object_pairs_hook=unique_object)
        except ValueError as error:
            raise ValueError(f"{description}: {error}") from error
        require(isinstance(data, dict) and data.get("schema") == 1 and
                data.get("abi") in ABIS and data.get("configuration") == "RelWithDebInfo",
                f"invalid Android producer tool description: {description}")
        abi = data["abi"]
        require(abi not in producers, f"duplicate producer tool ABI: {abi}")
        require(data.get("compile_api") == compile_api, f"{description}: compile API differs from expected {compile_api}")
        require(description.name.endswith(".zip.tools.json"), f"invalid producer tool sidecar name: {description}")
        archive = description.with_name(description.name.removesuffix(".tools.json"))
        require(archive.is_file() and file_digest(archive) == data.get("archive_sha256"),
                f"producer archive and tool description disagree: {archive}")
        with zipfile.ZipFile(archive) as source:
            require("producer.json" in entries(source), f"producer manifest missing: {archive}")
            manifest = json.loads(source.read("producer.json"), object_pairs_hook=unique_object)
        require(isinstance(manifest, dict) and manifest.get("schema") == 1 and manifest.get("abi") == abi and
                manifest.get("configuration") == data["configuration"] and
                isinstance(manifest.get("identity"), dict) and manifest["identity"].get("compile_api") == compile_api,
                f"producer manifest and tool description disagree: {archive}")
        for field in ("android_jar_sha256", "system_libraries_sha256", "objcopy_sha256", "objcopy_version"):
            require(field in data and manifest.get(field) == data[field],
                    f"producer manifest and tool description disagree: {field}: {archive}")
        tools = {}
        for name, args in (("android_jar", None), ("system_libraries", None), ("objcopy", ("--version",))):
            path = file_path(data.get(name), name, args is not None)
            tools[name] = record(path, version(path, *args) if args is not None else None)
            require(tools[name]["sha256"] == data.get(name + "_sha256"),
                    f"{description}: producer tool changed: {name}")
            if args is not None:
                require(tools[name]["version"] == data.get(name + "_version"),
                        f"{description}: producer tool version changed: {name}")
        producers[abi] = tools
    # Use a single toolchain for assembly. Matching bytes at different paths are
    # permitted, but selecting different SDK or NDK versions is not implicit.
    common = producers["arm64-v8a"]
    for name in common:
        require(common[name]["sha256"] == producers["x86_64"][name]["sha256"] and
                common[name].get("version") == producers["x86_64"][name].get("version"),
                f"producer tool disagreement: {name}")
    aapt2 = file_path(aapt2, "BRIDGE_ANDROID_BUNDLE_AAPT2", True)
    bundletool = file_path(bundletool, "BRIDGE_ANDROID_BUNDLETOOL_JAR")
    require(bundletool.suffix == ".jar", f"bundletool must be the standalone JAR: {bundletool}")
    java_path = shutil.which(java)
    require(java_path is not None, f"host Java executable not found: {java}")
    java = file_path(str(Path(java_path).absolute()), "java", True)
    aapt2_version = version(aapt2, "version")
    require("aapt" in aapt2_version.lower(), f"unexpected AAPT2 version output: {aapt2_version}")
    bundletool_version = version(java, "-jar", bundletool, "version")
    match = re.fullmatch(r"([0-9]+)\.([0-9]+)\.([0-9]+)", bundletool_version)
    require(match is not None and tuple(map(int, match.groups())) >= (1, 17, 0),
            f"bundletool 1.17.0 or newer is required, found: {bundletool_version}")
    return {"schema": 1, "compile_api": compile_api, "producers": producers,
            "android_jar": common["android_jar"], "objcopy": common["objcopy"],
            "aapt2": record(aapt2, aapt2_version), "bundletool": record(bundletool, bundletool_version),
            "java": record(java, version(java, "-version"))}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--aapt2", required=True, help="extracted Maven AAPT2 executable (absolute path)")
    parser.add_argument("--bundletool", required=True, help="standalone bundletool JAR (absolute path)")
    parser.add_argument("--java", default="java")
    parser.add_argument("--producer-tools", type=Path, action="append", required=True)
    parser.add_argument("--compile-api", type=int, required=True)
    args = parser.parse_args()
    try:
        report = resolve(args.aapt2, args.bundletool, args.java, args.producer_tools, args.compile_api)
    except (OSError, ValueError, TypeError, KeyError, zipfile.BadZipFile, subprocess.SubprocessError) as error:
        print(f"Android bundle tools: {error}", file=sys.stderr)
        return 1
    print(json.dumps(report, indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    sys.exit(main())
