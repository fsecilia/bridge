# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Frank Secilia

"""Invalidate generated Ninja outputs when input content changes outside timestamp tracking.

Use a configured graph under a producer-tree lock. The caller supplies changed
input paths from content observations. Unknown inputs require conservative
invalidation of the selected target's output closure, not a clean build tree.
This is an invalidation mechanism, not a complete source freshness proof.
"""

import os
from pathlib import Path
import re
import shlex
import stat
import subprocess

from bridge_distribution_publish import require


class NinjaTarget:
    def __init__(self, build, target, ninja="ninja"):
        self.build = Path(build).resolve(strict=True)
        self.target = target
        self.ninja = ninja
        require(self.build.is_dir(), f"not a Ninja build directory: {self.build}")
        require(isinstance(target, str) and target and not target.startswith("-"), "invalid Ninja target")
        self.rules = {}
        for line in self._tool("targets", "all").splitlines():
            name, separator, rule = line.rpartition(": ")
            require(separator and name and rule and name not in self.rules, f"invalid Ninja target entry: {line}")
            self.rules[name] = rule
        require(target in self.rules, f"unknown Ninja target: {target}")
        self.nodes = {target}
        for line in self._tool("inputs", target).splitlines():
            names = shlex.split(line)
            require(len(names) == 1, f"invalid Ninja input entry: {line}")
            self.nodes.add(names[0])
        # Ninja's inputs tool visits phony edges but omits their immediate output-producing children.
        # Expand those edges explicitly, including nested aliases and order-only phony dependencies.
        pending = [name for name in self.nodes if self.rules.get(name) == "phony"]
        visited = set()
        while pending:
            name = pending.pop()
            if name in visited:
                continue
            visited.add(name)
            lines = self._query(name)
            require(lines[1] == "  input: phony", f"invalid Ninja phony input: {name}")
            for line in lines[2:lines.index("  outputs:")]:
                require(line.startswith("    "), f"invalid Ninja phony dependency: {line}")
                dependency = line[4:]
                for prefix in ("|| ", "| "):
                    if dependency.startswith(prefix):
                        dependency = dependency[len(prefix):]
                        break
                require(dependency and not dependency.startswith("|@ "), f"unsupported Ninja phony dependency: {line}")
                self.nodes.add(dependency)
                if self.rules.get(dependency) == "phony":
                    pending.append(dependency)
        # Only paths produced by real edges in the requested dependency closure may be invalidated.
        self.outputs = {self._path(name) for name in self.nodes if self._generated(name)}
        require(self.outputs, f"no generated outputs for Ninja target: {target}")
        for path in self.outputs:
            self._require_inside(path)
        self.dependencies = self._depfile_consumers()
        self.graph_inputs = {}
        for name in self.nodes:
            self.graph_inputs.setdefault(self._path(name), set()).add(name)

    def _tool(self, *args):
        return subprocess.check_output([self.ninja, "-C", str(self.build), "-t", *args], text=True)

    def _path(self, name):
        # Normalize the spelling without traversing symlinks; Ninja may use both relative and absolute names.
        return Path(os.path.abspath(self.build / name))

    def _generated(self, name):
        return name in self.rules and self.rules[name] not in ("phony", "RERUN_CMAKE")

    def _require_inside(self, path):
        require(path != self.build and path.is_relative_to(self.build) and
                path.parent.resolve().is_relative_to(self.build), f"Ninja output outside producer tree: {path}")

    def _depfile_consumers(self):
        consumers = {}
        output = None
        remaining = 0
        for line in self._tool("deps").splitlines():
            if not line:
                require(remaining == 0, "incomplete Ninja dependency record")
                output = None
                continue
            if line.startswith("    "):
                require(output is not None and remaining > 0 and line[4:], f"invalid Ninja dependency entry: {line}")
                if output in self.outputs:
                    consumers.setdefault(self._path(line[4:]), set()).add(output)
                remaining -= 1
            else:
                require(remaining == 0, "incomplete Ninja dependency record")
                match = re.fullmatch(r"(.+): #deps (\d+), deps mtime -?\d+ \((VALID|STALE)\)", line)
                require(match is not None, f"invalid Ninja dependency record: {line}")
                output = self._path(match[1])
                remaining = int(match[2])
        require(remaining == 0, "incomplete Ninja dependency record")
        return consumers

    def _query(self, name):
        lines = self._tool("query", name).splitlines()
        require(len(lines) >= 2 and lines[0] == f"{name}:" and "  outputs:" in lines,
                f"invalid Ninja query result for: {name}")
        return lines

    def _explicit_consumers(self, name):
        result = set()
        visited = set()
        pending = [name]
        while pending:
            node = pending.pop()
            if node in visited:
                continue
            visited.add(node)
            lines = self._query(node)
            for line in lines[lines.index("  outputs:") + 1:]:
                require(line.startswith("    ") and line[4:], f"invalid Ninja consumer entry: {line}")
                consumer = line[4:]
                if consumer not in self.nodes:
                    continue
                if self._generated(consumer):
                    result.add(self._path(consumer))
                elif self.rules.get(consumer) == "phony":
                    pending.append(consumer)
        return result

    def plan(self, changed):
        """Return paths and unmapped inputs; unmapped inputs invalidate the full selected closure.

        Paths must be absolute. A caller with no trusted previous observation must pass
        None to bootstrap the selected outputs. Depfile and explicit graph consumers are
        both included; Ninja propagates missing generated outputs through downstream edges.
        """
        if changed is None:
            return set(self.outputs), None
        affected = set()
        unmapped = set()
        for path in changed:
            path = Path(path)
            require(path.is_absolute(), f"changed Ninja input must be absolute: {path}")
            path = self._path(path)
            direct = set(self.dependencies.get(path, ()))
            for name in self.graph_inputs.get(path, ()):
                direct.update(self._explicit_consumers(name))
            if direct:
                affected.update(direct)
            else:
                unmapped.add(path)
        return (set(self.outputs) if unmapped else affected), unmapped

    def invalidate(self, outputs):
        """Remove only named generated files. Never remove directories, sources, or unrelated targets."""
        outputs = set(outputs)
        require(outputs <= self.outputs, "cannot invalidate files outside selected Ninja target outputs")
        for path in sorted(outputs):
            self._require_inside(path)
            try:
                mode = path.lstat().st_mode
            except FileNotFoundError:
                continue
            require(stat.S_ISREG(mode) or stat.S_ISLNK(mode), f"not a generated file: {path}")
        for path in sorted(outputs):
            path.unlink(missing_ok=True)
