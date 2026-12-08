# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Frank Secilia

"""Content-based input observations and cooperative producer-tree exclusion.

An observation records the files actually present, not just Git's index or
output timestamps. Callers explicitly select input roots. The observations
can detect changes across a build, but cannot by themselves prove that an
incremental build consumed those inputs; the caller must establish that link.
"""

from contextlib import ExitStack
import hashlib
import json
import os
from pathlib import Path
import stat
import subprocess

from bridge_distribution_publish import require


def _stat_identity(info):
    return (info.st_dev, info.st_ino, info.st_mode, info.st_size, info.st_mtime_ns, info.st_ctime_ns)


def _observe_file(path):
    # Open first and compare both the open object and the path after reading. A replaced file must not be
    # recorded with the metadata of its replacement, even when its contents have the same length.
    before = path.lstat()
    require(stat.S_ISREG(before.st_mode), f"unsupported distribution input (expected regular file): {path}")
    sha = hashlib.sha256()
    with path.open("rb") as stream:
        require(_stat_identity(os.fstat(stream.fileno())) == _stat_identity(before), f"input changed: {path}")
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            sha.update(chunk)
        require(_stat_identity(os.fstat(stream.fileno())) == _stat_identity(before), f"input changed: {path}")
    require(_stat_identity(path.lstat()) == _stat_identity(before), f"input changed: {path}")
    return {"kind": "file", "sha256": sha.hexdigest(), "mode": stat.S_IMODE(before.st_mode),
            "observation": list(_stat_identity(before))}


def _git_head(path):
    return subprocess.check_output(["git", "-C", str(path), "rev-parse", "--verify", "HEAD"], text=True).strip()


def observe(root, *, required, optional=()):
    """Observe explicitly named relative files and trees, including untracked and ignored source files.

    Git administration data and Python bytecode caches are excluded. Symlinks
    and special files fail rather than silently omitting an input. Keep build
    trees and credential directories out of the selected roots.
    """
    root = Path(root).resolve(strict=True)
    require(root.is_dir(), f"not a distribution input root: {root}")
    selected = [(Path(path), False) for path in required] + [(Path(path), True) for path in optional]
    require(selected, "no distribution inputs selected")
    files = {}
    repositories = {}

    def checkout(path):
        if (path / ".git").exists():
            repositories[path.relative_to(root).as_posix()] = _git_head(path)

    def visit(path):
        name = path.relative_to(root).as_posix()
        require(name not in files, f"overlapping distribution input selection: {name}")
        info = path.lstat()
        if stat.S_ISDIR(info.st_mode):
            checkout(path)
            files[name] = {"kind": "directory", "mode": stat.S_IMODE(info.st_mode)}
            for child in sorted(path.iterdir()):
                if child.name not in (".git", "__pycache__"):
                    visit(child)
            require(_stat_identity(path.lstat()) == _stat_identity(info), f"input directory changed: {path}")
        else:
            files[name] = _observe_file(path)

    checkout(root)
    for relative, allow_missing in selected:
        require(not relative.is_absolute() and relative.parts and ".." not in relative.parts and
                not any(part in (".git", "__pycache__") for part in relative.parts),
                f"invalid distribution input path: {relative}")
        path = root / relative
        # Do not traverse a symlink in an intermediate component either.
        for parent in path.parents:
            if parent == root:
                break
            require(not parent.is_symlink(), f"symlink in distribution input path: {parent}")
        if allow_missing and not path.exists() and not path.is_symlink():
            name = relative.as_posix()
            require(name not in files, f"overlapping distribution input selection: {name}")
            files[name] = {"kind": "missing"}
        else:
            visit(path)
    # Catch checkout changes during the inventory walk.
    for relative, revision in repositories.items():
        require(_git_head(root / relative) == revision, f"source revision changed: {relative}")
    return {"schema": 1, "root": str(root), "files": files, "repositories": repositories}


def content_identity(observation):
    """Stable identity for content and checkout revisions, independent of file timestamps."""
    files = {name: {key: value for key, value in entry.items() if key != "observation"}
             for name, entry in observation["files"].items()}
    data = {"schema": observation["schema"], "files": files, "repositories": observation["repositories"]}
    return hashlib.sha256(json.dumps(data, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def require_unchanged(before, after):
    require(before["root"] == after["root"], "distribution input root changed")
    for section in ("files", "repositories"):
        first, second = before[section], after[section]
        changed = sorted(name for name in first.keys() | second.keys() if first.get(name) != second.get(name))
        require(not changed, f"distribution {section} changed during invocation: {', '.join(changed)}")


class ProducerTrees:
    """Lock the actual build roots across configuration, building and collection.

    All coordinators using these roots must cooperate. Direct developer builds
    do not acquire these locks and must not run concurrently. Pass the lock
    descriptors to child processes so an interrupted parent cannot immediately
    release a tree while its directly launched build command is still running.
    """

    def __init__(self, roots):
        self.roots = sorted({Path(root).resolve() for root in roots})
        require(self.roots, "no producer build trees selected")
        self._stack = None
        self._locks = []

    def __enter__(self):
        require(os.name == "posix", "producer-tree locks require a POSIX host")
        import fcntl
        require(self._stack is None, "producer-tree locks already held")
        stack = ExitStack()
        try:
            for root in self.roots:
                root.mkdir(parents=True, exist_ok=True)
                lock = stack.enter_context((root / ".bridge-producer.lock").open("a+b"))
                try:
                    fcntl.flock(lock.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
                except BlockingIOError as error:
                    raise ValueError(f"another distribution invocation owns producer tree: {root}") from error
                self._locks.append(lock)
        except BaseException:
            stack.close()
            self._locks.clear()
            raise
        self._stack = stack
        return self

    def __exit__(self, *args):
        self._stack.close()
        self._stack = None
        self._locks.clear()

    def run(self, command, **kwargs):
        require(self._stack is not None, "producer commands require held build-tree locks")
        return subprocess.run(command, check=True, pass_fds=tuple(lock.fileno() for lock in self._locks), **kwargs)
