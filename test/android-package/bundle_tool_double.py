#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Frank Secilia

"""Fake AAPT2 and bundletool for archive orchestration tests; not protobuf or AAB validation."""
import json
import os
from pathlib import Path
import sys
import zipfile

args = sys.argv[1:]
mode = Path(sys.argv[0]).name
failure = os.getenv("FIXTURE_BUNDLE_FAILURE")


def value(flag):
    return args[args.index(flag) + 1]


def option(flag):
    return next(arg.split("=", 1)[1] for arg in args if arg.startswith(flag + "="))


if mode == "aapt2-bundle":
    if args[0] == "version":
        print("Android Asset Packaging Tool (aapt) 2.0-fixture")
    elif args[0] == "compile":
        for path in Path(value("--dir")).rglob("*"):
            if path.is_file():
                (Path(value("-o")) / f"{path.parent.name}_{path.name}.flat").write_bytes(path.read_bytes())
    elif args[0] == "link":
        assert "--proto-format" in args
        assert value("--min-sdk-version") == "24"
        assert value("--target-sdk-version") == "35"
        assert "--auto-add-overlay" in args and "-R" in args
        with zipfile.ZipFile(value("-o"), "w") as archive:
            archive.write(value("--manifest"), "AndroidManifest.xml")
            if failure != "no-proto":
                archive.writestr("resources.pb", b"fixture, not protobuf")
            archive.writestr("res/mipmap/icon.png", b"linked icon")
    else:
        raise ValueError(args)
elif mode in ("java-bundle", "java"):
    if args == ["-version"]:
        print("fixture Java version")
        sys.exit(0)
    assert args[0] == "-jar" and Path(args[1]).is_file()
    command = args[2]
    if command == "version":
        print(os.getenv("FIXTURE_BUNDLETOOL_VERSION", "1.18.3"))
    elif command == "build-bundle":
        with zipfile.ZipFile(option("--modules")) as module, zipfile.ZipFile(option("--output"), "w") as bundle:
            bundle.writestr("BundleConfig.pb", Path(option("--config")).read_bytes())
            bundle.writestr("base/native.pb", b"targeting fixture")
            for name in module.namelist():
                data = module.read(name)
                if failure == "changed-payload" and name == "dex/classes.dex":
                    data = b"changed dex"
                bundle.writestr("base/" + name, data)
            for arg in args:
                if arg.startswith("--metadata-file="):
                    name, path = arg.split("=", 1)[1].split(":", 1)
                    if failure != "missing-symbols":
                        bundle.write(path, "BUNDLE-METADATA/" + name)
            if failure == "extra-module":
                bundle.writestr("test/dex/classes.dex", b"test dex")
    elif command == "validate":
        if failure == "validate":
            sys.exit(17)
        if failure == "signed-validate":
            with zipfile.ZipFile(option("--bundle")) as bundle:
                if "META-INF/UPLOAD.RSA" in bundle.namelist():
                    sys.exit(17)
    elif command == "dump":
        with zipfile.ZipFile(option("--bundle")) as bundle:
            if args[3] == "config":
                config = json.loads(bundle.read("BundleConfig.pb"))
                if failure == "alignment":
                    config["optimizations"]["uncompressNativeLibraries"]["alignment"] = "PAGE_ALIGNMENT_4K"
                print(json.dumps(config))
            elif args[3] == "manifest":
                manifest = bundle.read("base/manifest/AndroidManifest.xml").decode()
                if failure == "manifest":
                    manifest = manifest.replace("com.example.game", "com.example.test")
                print(manifest)
            else:
                raise ValueError(args)
    else:
        raise ValueError(args)
else:
    raise ValueError(mode)
