#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Frank Secilia

"""Export one ABI's unsigned bundle inputs; never strip the compiler's output.

The ZIP is a build-local interchange artifact, not a Play upload or publication.
Its manifest hashes the enclosed files and records native build IDs and symbol
availability. Bundle assembly must compare common inputs across producers and
validate the final packaging separately.
"""

import argparse
import hashlib
import json
from pathlib import Path
import re
import struct
import subprocess
import sys
import tempfile
import xml.etree.ElementTree as ET
import zipfile

MACHINES = {"arm64-v8a": 183, "x86_64": 62}
PAGE_SIZE = 16 * 1024
ANDROID = "{http://schemas.android.com/apk/res/android}"


def digest(data):
    return hashlib.sha256(data).hexdigest()


def file_digest(path):
    sha = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            sha.update(chunk)
    return sha.hexdigest()


def inspect_elf(path, abi, *, debug_only=False):
    """Read the ELF64 little-endian shared-object subset used by supported Android ABIs."""
    data = path.read_bytes()

    def require(condition, message):
        if not condition:
            raise ValueError(f"{path}: {message}")

    def region(offset, size):
        require(0 <= offset <= len(data) and 0 <= size <= len(data) - offset, "truncated ELF region")
        return data[offset:offset + size]

    def unpack(fmt, offset):
        return struct.unpack(fmt, region(offset, struct.calcsize(fmt)))

    def string(table, offset):
        end = table.find(b"\0", offset)
        require(0 <= offset < len(table) and end >= 0, "invalid ELF string")
        return table[offset:end].decode("utf-8")

    require(data[:7] == b"\x7fELF\x02\x01\x01", "expected little-endian ELF64")
    kind, machine, version, _, phoff, shoff, _, ehsize, phsize, phnum, shsize, shnum, shstr = unpack(
        "<HHIQQQIHHHHHH", 16)
    require(kind == 3 and version == 1 and ehsize == 64, "expected an ELF shared object")
    require(machine == MACHINES[abi], f"ELF architecture does not match {abi} (e_machine={machine})")
    require(phsize == 56 and phnum > 0 and shsize == 64 and 0 < shstr < shnum,
            "missing or unsupported ELF header tables")
    region(phoff, phsize * phnum)
    region(shoff, shsize * shnum)
    build_ids = []
    loads = []
    for index in range(phnum):
        ptype, flags, offset, vaddr, _, filesz, memsz, align = unpack("<IIQQQQQQ", phoff + index * phsize)
        require(ptype != 3, "unexpected ELF interpreter in shared library")
        if ptype == 1:
            require(filesz <= memsz, "ELF load segment exceeds memory extent")
            if filesz or not debug_only:
                region(offset, filesz)
            if not debug_only:
                require(align >= PAGE_SIZE and align & (align - 1) == 0 and offset % align == vaddr % align,
                        "ELF LOAD segment is not 16 KB page aligned")
            loads.append([flags, offset, vaddr, filesz, memsz, align])
        if ptype == 4:
            notes = region(offset, filesz)
            cursor = 0
            while cursor < len(notes):
                require(len(notes) - cursor >= 12, "truncated ELF note header")
                namesz, descsz, ntype = struct.unpack_from("<III", notes, cursor)
                cursor += 12
                name = notes[cursor:cursor + namesz]
                cursor += (namesz + 3) & ~3
                desc = notes[cursor:cursor + descsz]
                cursor += (descsz + 3) & ~3
                require(cursor <= len(notes), "truncated ELF note")
                if name == b"GNU\0" and ntype == 3:
                    require(bool(desc), "empty GNU build ID")
                    build_ids.append(desc.hex())
    require(loads, "missing ELF LOAD segments")
    require(len(build_ids) == 1, "expected exactly one GNU build ID")

    sections = [unpack("<IIQQQQIIQQ", shoff + i * shsize) for i in range(shnum)]
    names = region(sections[shstr][4], sections[shstr][5])
    present = set()
    needed = []
    soname = None
    dynamic_count = 0
    for section in sections:
        name_offset, stype, _, _, offset, size, link, _, _, entsize = section
        name = string(names, name_offset)
        if stype != 8:  # SHT_NOBITS occupies no bytes in the file.
            region(offset, size)
        if size and stype != 8:
            present.add(name)
        if stype == 6:  # SHT_DYNAMIC
            dynamic_count += 1
            require(0 < link < shnum and entsize == 16 and size % entsize == 0, "invalid ELF dynamic table")
            strings = region(sections[link][4], sections[link][5])
            for entry in range(offset, offset + size, entsize):
                tag, value = unpack("<qQ", entry)
                if tag == 0:
                    break
                if tag == 1:  # DT_NEEDED
                    needed.append(string(strings, value))
                elif tag == 14:  # DT_SONAME
                    require(soname is None, "duplicate ELF SONAME")
                    soname = string(strings, value)
    require(dynamic_count == (0 if debug_only else 1), "unexpected ELF dynamic table count")
    dwarf = all(f".debug_{suffix}" in present or f".zdebug_{suffix}" in present for suffix in ("info", "line"))
    return {
        "build_id": build_ids[0], "loads": loads, "needed": needed, "soname": soname,
        "dwarf_sections": dwarf, "symbol_table": ".symtab" in present,
        "debug_sections": any(name.startswith((".debug_", ".zdebug_")) for name in present),
    }


def manifest_identity(data, compile_api):
    root = ET.fromstring(data)
    app = root.find("application")
    sdk = root.find("uses-sdk")
    if root.tag != "manifest" or app is None or sdk is None or app.get(ANDROID + "debuggable") != "false":
        raise ValueError("native producer requires an explicitly non-debuggable Android manifest")
    identity = {
        "application_id": root.attrib["package"],
        "version_name": root.attrib[ANDROID + "versionName"],
        "version_code": int(root.attrib[ANDROID + "versionCode"]),
        "min_api": int(sdk.attrib[ANDROID + "minSdkVersion"]),
        "target_api": int(sdk.attrib[ANDROID + "targetSdkVersion"]),
        "compile_api": compile_api,
    }
    if not 0 < identity["min_api"] <= identity["target_api"] <= compile_api or identity["version_code"] <= 0:
        raise ValueError("invalid Android manifest release identity or SDK levels")
    return identity


def parse_system_libraries(data, path):
    """Read positive API levels, including the decimal strings emitted by the NDK."""
    def unique_entries(pairs):
        entries = {}
        for name, api in pairs:
            if name in entries:
                raise ValueError(f"{path}: duplicate NDK system library {name!r}")
            entries[name] = api
        return entries

    try:
        entries = json.loads(data, object_pairs_hook=unique_entries)
    except (json.JSONDecodeError, UnicodeError) as error:
        raise ValueError(f"{path}: invalid NDK system library metadata: {error}") from error
    if not isinstance(entries, dict) or not entries:
        raise ValueError(f"{path}: invalid NDK system library metadata: expected a nonempty object")
    result = {}
    for name, api in entries.items():
        if not re.fullmatch(r"lib[A-Za-z0-9_.+-]+\.so", name):
            raise ValueError(f"{path}: invalid NDK system library name {name!r}")
        if isinstance(api, str) and re.fullmatch(r"[1-9][0-9]*", api):
            api = int(api)
        if type(api) is not int or api <= 0:
            raise ValueError(f"{path}: invalid NDK system library API level for {name}: {api!r}")
        result[name] = api
    return result


def export(args):
    names = [name for name, _ in args.library]
    if not {"libmain.so", "libSDL3.so"}.issubset(names) or len(set(names)) != len(names):
        raise ValueError("missing required Android libraries or duplicate runtime library name")
    if any(not re.fullmatch(r"lib[A-Za-z0-9_.+-]+\.so", name) for name in names):
        raise ValueError("invalid Android runtime library name")
    system_data = args.system_libraries.read_bytes()
    system_libraries = parse_system_libraries(system_data, args.system_libraries)
    if set(names) & system_libraries.keys():
        raise ValueError("a packaged runtime library shadows an Android system library")
    manifest = args.manifest.read_bytes()
    metadata = {
        "schema": 1, "abi": args.abi, "configuration": "RelWithDebInfo",
        "identity": manifest_identity(manifest, args.compile_api),
        "android_jar_sha256": digest(args.android_jar.read_bytes()),
        "system_libraries_sha256": digest(system_data),
        "objcopy_version": subprocess.check_output([str(args.objcopy), "--version"], text=True).strip(),
        "objcopy_sha256": file_digest(args.objcopy),
        "java_sources": {}, "common_files": {}, "libraries": [],
    }
    for source in args.java:
        name = source.relative_to(args.java_root).as_posix()
        if name in metadata["java_sources"]:
            raise ValueError(f"duplicate Java source: {name}")
        metadata["java_sources"][name] = digest(source.read_bytes())
    if not metadata["java_sources"]:
        raise ValueError("missing Java sources")

    args.output.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="android-native-", dir=args.output.parent) as temp:
        work = Path(temp)
        candidate = work / "inputs.zip"
        with zipfile.ZipFile(candidate, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=3) as archive:
            def common(name, data):
                if name in metadata["common_files"]:
                    raise ValueError(f"duplicate common input: {name}")
                archive.writestr(name, data)
                metadata["common_files"][name] = digest(data)

            common("AndroidManifest.xml", manifest)
            dex = args.dex.read_bytes()
            if not dex:
                raise ValueError("empty classes.dex")
            common("dex/classes.dex", dex)
            for source in args.resource:
                common("res/" + source.relative_to(args.resource_root).as_posix(), source.read_bytes())
            if args.assets is not None:
                if not args.assets.is_dir():
                    raise ValueError(f"asset directory is missing: {args.assets}")
                for source in sorted(args.assets.rglob("*")):
                    if source.is_symlink() or not (source.is_file() or source.is_dir()):
                        raise ValueError(f"unsupported asset entry: {source}")
                    if source.is_file():
                        common("assets/" + source.relative_to(args.assets).as_posix(), source.read_bytes())

            for name, source in sorted(args.library):
                original = work / name
                original.write_bytes(Path(source).read_bytes())
                before = inspect_elf(original, args.abi)
                for needed in before["needed"]:
                    if needed in names:
                        continue
                    min_api = metadata["identity"]["min_api"]
                    if needed not in system_libraries:
                        raise ValueError(f"{source}: runtime dependency {needed} is not packaged and is absent from "
                                         f"{args.system_libraries} (minSdk {min_api})")
                    if system_libraries[needed] > min_api:
                        raise ValueError(f"{source}: runtime dependency {needed} requires API {system_libraries[needed]} "
                                         f"according to {args.system_libraries}, but minSdk is {min_api}")
                if name == "libmain.so" and not before["dwarf_sections"]:
                    raise ValueError(f"{source}: application library lacks DWARF info/line sections in RelWithDebInfo")
                if not before["dwarf_sections"]:
                    print(f"WARNING: {source}: dependency lacks DWARF info/line sections; symbolication may be incomplete",
                          file=sys.stderr)
                runtime = work / (name + ".stripped")
                subprocess.run([str(args.objcopy), "--strip-unneeded", str(original), str(runtime)], check=True)
                after = inspect_elf(runtime, args.abi)
                for field in ("build_id", "needed", "soname"):
                    if before[field] != after[field]:
                        raise ValueError(f"{source}: stripping changed ELF {field}")
                # Symbol addresses refer to the original load ranges. Stripping may remove non-loadable sections,
                # but it must not relocate the loaded image or change its protection flags.
                load_ranges = lambda info: [(load[0], load[2], load[4]) for load in info["loads"]]
                if load_ranges(before) != load_ranges(after):
                    raise ValueError(f"{source}: stripping changed ELF load ranges")
                if after["debug_sections"] or after["symbol_table"]:
                    raise ValueError(f"{source}: runtime copy still contains debug sections or static symbol table")
                runtime_entry = f"lib/{args.abi}/{name}"
                symbols_entry = f"symbols/{args.abi}/{name}"
                runtime_data, symbols_data = runtime.read_bytes(), original.read_bytes()
                archive.writestr(runtime_entry, runtime_data)
                archive.writestr(symbols_entry, symbols_data)
                metadata["libraries"].append({
                    "name": name, "build_id": before["build_id"], "needed": before["needed"], "soname": before["soname"],
                    "dwarf_sections": before["dwarf_sections"], "symbol_table": before["symbol_table"],
                    "runtime": runtime_entry, "runtime_sha256": digest(runtime_data),
                    "symbols": symbols_entry, "symbols_sha256": digest(symbols_data),
                    "min_load_alignment": min(load[-1] for load in after["loads"]),
                })
            archive.writestr("producer.json", json.dumps(metadata, indent=2, sort_keys=True) + "\n")
        # The sidecar binds the selected host tools to this exact portable export. The two file replacements
        # are not a transaction: a reader must reject a mismatched pair, including after interruption.
        for name in ("android_jar", "system_libraries", "objcopy"):
            if file_digest(getattr(args, name)) != metadata[name + "_sha256"]:
                raise ValueError(f"Android native producer tool changed during export: {name}")
        tools = {"schema": 1, "abi": args.abi, "configuration": "RelWithDebInfo", "compile_api": args.compile_api,
                 "archive_sha256": file_digest(candidate), "android_jar": str(args.android_jar.absolute()),
                 "system_libraries": str(args.system_libraries.absolute()), "objcopy": str(args.objcopy.absolute()),
                 "android_jar_sha256": metadata["android_jar_sha256"],
                 "system_libraries_sha256": metadata["system_libraries_sha256"],
                 "objcopy_sha256": metadata["objcopy_sha256"], "objcopy_version": metadata["objcopy_version"]}
        for name in ("compiler", "build_tool"):
            path = getattr(args, name)
            if path is not None:
                tools[name] = str(path.absolute())
        description = work / "tools.json"
        description.write_text(json.dumps(tools, indent=2, sort_keys=True) + "\n", encoding="utf-8")
        # Only report success after both replacements. A mixed pair fails at tool resolution.
        candidate.replace(args.output)
        description.replace(args.output.with_name(args.output.name + ".tools.json"))
    print(f"Android native inputs ({args.abi}): {args.output}")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("output", "objcopy", "manifest", "dex", "android-jar", "java-root", "resource-root", "system-libraries"):
        parser.add_argument("--" + name, type=Path, required=True)
    parser.add_argument("--compiler", type=Path)
    parser.add_argument("--build-tool", type=Path)
    parser.add_argument("--abi", choices=MACHINES, required=True)
    parser.add_argument("--compile-api", type=int, required=True)
    parser.add_argument("--java", type=Path, action="append", default=[])
    parser.add_argument("--resource", type=Path, action="append", default=[])
    parser.add_argument("--library", nargs=2, metavar=("NAME", "FILE"), action="append", required=True)
    parser.add_argument("--assets", type=Path)
    try:
        export(parser.parse_args())
    except (OSError, ValueError, KeyError, ET.ParseError, subprocess.SubprocessError) as error:
        print(f"Android native producer: {error}; export failed; do not use this invocation’s outputs", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
