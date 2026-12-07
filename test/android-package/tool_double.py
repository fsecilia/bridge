#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Frank Secilia

"""Controlled Android tool double: tests orchestration, never APK validity or signing."""

import hashlib
import json
import os
from pathlib import Path
import shutil
import sys
import zipfile

tool = Path(sys.argv[0]).name
args = sys.argv[1:]
with open(os.environ["FIXTURE_LOG"], "a", encoding="utf-8") as log:
    log.write(json.dumps([tool, *args]) + "\n")


def value(flag):
    return args[args.index(flag) + 1]


if tool == "d8":
    assert value("--min-api") == "24"
    assert Path(value("--lib")).parent.name == "android-36"
    with zipfile.ZipFile(args[-1]) as jar:
        assert "org/libsdl/app/SDLActivity.class" in jar.namelist()
    output = Path(value("--output"))
    # DEX content depends on class bytes, not ZIP timestamps or container metadata.
    content = hashlib.sha256()
    with zipfile.ZipFile(args[-1]) as jar:
        for name in sorted(jar.namelist()):
            if name.endswith(".class"):
                content.update(name.encode())
                content.update(jar.read(name))
    (output / "classes.dex").write_bytes(content.digest())
    if os.environ.get("FIXTURE_MULTIDEX"):
        (output / "classes2.dex").write_bytes(b"unexpected dex")
    if os.environ.get("FIXTURE_D8_FAIL"):
        sys.exit(19)
elif tool == "aapt2":
    if args[0] == "compile":
        source = Path(value("--dir"))
        output = Path(value("-o"))
        for path in source.rglob("*"):
            if path.is_file():
                name = path.stem + ".arsc" if path.parent.name == "values" else path.name
                (output / f"{path.parent.name}_{name}.flat").write_bytes(path.read_bytes())
        if os.environ.get("FIXTURE_COMPILE_FAIL"):
            sys.exit(21)
    elif args[0] == "link":
        assert value("--min-sdk-version") == "24"
        assert value("--target-sdk-version") == "35"
        assert Path(value("-I")).parent.name == "android-36"
        with zipfile.ZipFile(value("-o"), "w") as archive:
            archive.write(value("--manifest"), "AndroidManifest.xml")
            archive.writestr("fixture-format", "protobuf" if "--proto-format" in args else "binary")
            for i, arg in enumerate(args):
                if arg == "-R":
                    path = Path(args[i + 1])
                    archive.write(path, f"fixture-res/{path.name}")
    else:
        raise ValueError(args)
elif tool == "zipalign":
    assert args[:4] == ["-P", "16", "-f", "4"]
    shutil.copyfile(args[-2], args[-1])
elif tool == "apksigner":
    if args[0] == "sign":
        assert value("--ks-key-alias") == "androiddebugkey"
        assert Path(value("--ks")).is_file()
        shutil.copyfile(args[-1], value("--out"))
        Path(value("--out") + ".idsig").write_bytes(b"fixture sidecar")
    elif args[0] == "verify":
        if os.environ.get("FIXTURE_VERIFY_FAIL"):
            sys.exit(23)
        with zipfile.ZipFile(args[-1]) as archive:
            assert archive.testzip() is None
    else:
        raise ValueError(args)
else:
    raise ValueError(tool)
