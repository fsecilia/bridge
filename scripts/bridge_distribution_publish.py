# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Frank Secilia

"""POSIX publication transactions for already validated distribution artifacts.

The caller owns production, freshness checks and validation. Hold a transaction
for the entire invocation, write intermediates in work, and publish only after
all required checks pass. A generation is never overwritten. Readers resolve
current.json once, then verify the selected immutable generation by its digest.
"""

import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import tempfile
import uuid


def require(condition, message):
    if not condition:
        raise ValueError(message)


def digest(path):
    sha = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            sha.update(chunk)
    return sha.hexdigest()


def write_json(path, value):
    path.write_text(json.dumps(value, indent=2, sort_keys=True, allow_nan=False) + "\n", encoding="utf-8")


def read_json(path):
    def unique(pairs):
        result = {}
        for key, value in pairs:
            require(key not in result, f"{path}: duplicate JSON key: {key}")
            result[key] = value
        return result

    return json.loads(path.read_text(encoding="utf-8"), object_pairs_hook=unique)


def token(value, pattern):
    return isinstance(value, str) and re.fullmatch(pattern, value) is not None


def filename(value):
    return token(value, r"[A-Za-z0-9_.+-]+") and value not in {".", "..", "manifest.json"}


def validate_manifest(manifest, generation):
    require(isinstance(manifest, dict) and manifest.get("schema_version") == 1 and
            manifest.get("generation") == generation, "invalid publication manifest identity")
    require(token(manifest.get("platform"), r"[a-z0-9-]+") and
            token(manifest.get("version"), r"[0-9A-Za-z.+-]+") and
            type(manifest.get("release_revision")) is int and manifest["release_revision"] > 0,
            "invalid publication release identity")
    require(isinstance(manifest.get("provenance"), dict) and manifest["provenance"], "missing input provenance")
    checks = manifest.get("validation")
    require(isinstance(checks, dict) and checks and all(isinstance(key, str) and key and
            value in ("passed", "not_run") for key, value in checks.items()) and "passed" in checks.values(),
            "publication requires explicit validation results without failed checks")
    artifacts = manifest.get("artifacts")
    require(isinstance(artifacts, list) and artifacts, "publication requires artifacts")
    names = set()
    for entry in artifacts:
        require(isinstance(entry, dict) and token(entry.get("type"), r"[a-z0-9-]+") and
                filename(entry.get("path")) and token(entry.get("sha256"), r"[0-9a-f]{64}"),
                "invalid publication artifact entry")
        require(entry["path"] not in names, f"duplicate publication artifact: {entry['path']}")
        names.add(entry["path"])
    return names


def read_generation(root, reference):
    """Verify an explicitly selected generation, even after current has advanced."""
    require(isinstance(reference, dict) and reference.get("schema_version") == 1 and
            token(reference.get("generation"), r"[0-9a-f]{32}") and
            token(reference.get("manifest_sha256"), r"[0-9a-f]{64}"), "invalid publication reference")
    directory = Path(root) / "generations" / reference["generation"]
    manifest_path = directory / "manifest.json"
    require(directory.is_dir() and not directory.is_symlink() and manifest_path.is_file() and
            not manifest_path.is_symlink(), f"missing or invalid generation: {directory}")
    require(digest(manifest_path) == reference["manifest_sha256"], f"manifest digest mismatch: {manifest_path}")
    manifest = read_json(manifest_path)
    names = validate_manifest(manifest, reference["generation"])
    require({path.name for path in directory.iterdir()} == names | {"manifest.json"},
            f"unexpected or missing generation files: {directory}")
    for artifact in manifest["artifacts"]:
        path = directory / artifact["path"]
        require(path.is_file() and not path.is_symlink() and digest(path) == artifact["sha256"],
                f"artifact digest mismatch or invalid file: {path}")
    return directory, manifest


def read_current(root):
    """Return the reference, directory and manifest of one verified snapshot."""
    reference = read_json(Path(root) / "current.json")
    directory, manifest = read_generation(root, reference)
    return reference, directory, manifest


class Publication:
    """Serialize one platform invocation; never implicitly publish on scope exit.

    Artifacts must be regular files directly inside work. Supply their validated
    SHA-256 values, not hashes from an earlier invocation. Failed work is retained
    for diagnosis. A successful invocation removes its private intermediate work.
    """

    def __init__(self, root):
        self.root = Path(root).resolve()
        self.work = None
        self._lock = None
        self._published = False

    def __enter__(self):
        require(os.name == "posix", "distribution publication requires a POSIX host")
        import fcntl
        require(self._lock is None and self.work is None, "publication transaction cannot be reused")
        self.root.mkdir(parents=True, exist_ok=True)
        self._lock = (self.root / ".publication.lock").open("a+b")
        try:
            try:
                fcntl.flock(self._lock.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError as error:
                raise ValueError(f"another publication is active: {self.root}") from error
            (self.root / "generations").mkdir(exist_ok=True)
            self.work = Path(tempfile.mkdtemp(prefix=".work-", dir=self.root))
        except BaseException:
            self._lock.close()
            self._lock = None
            raise
        return self

    def __exit__(self, exc_type, exc_value, traceback):
        self._lock.close()
        self._lock = None

    def publish(self, *, platform, version, release_revision, artifacts, provenance, validation):
        require(self._lock is not None and not self._published, "no active unpublished transaction")
        generation = uuid.uuid4().hex
        manifest = {"schema_version": 1, "generation": generation, "platform": platform,
                    "version": version, "release_revision": release_revision, "artifacts": artifacts,
                    "provenance": provenance, "validation": validation}
        validate_manifest(manifest, generation)
        # Copy only explicitly named validated files. Intermediates are never exposed.
        candidate = Path(tempfile.mkdtemp(prefix=".candidate-", dir=self.root))
        for artifact in artifacts:
            source = self.work / artifact["path"]
            require(source.is_file() and not source.is_symlink(), f"invalid candidate artifact: {source}")
            destination = candidate / source.name
            shutil.copyfile(source, destination)
            require(digest(destination) == artifact["sha256"], f"validated artifact changed: {source}")
        write_json(candidate / "manifest.json", manifest)
        reference = {"schema_version": 1, "generation": generation,
                     "manifest_sha256": digest(candidate / "manifest.json")}
        destination = self.root / "generations" / generation
        require(not destination.exists(), f"generation already exists: {destination}")
        candidate.rename(destination)
        read_generation(self.root, reference)
        shutil.rmtree(self.work)
        # The pointer replacement is the commit point. No existing generation is changed.
        with tempfile.NamedTemporaryFile(prefix=".current-", dir=self.root, delete=False) as stream:
            pointer = Path(stream.name)
        write_json(pointer, reference)
        pointer.replace(self.root / "current.json")
        self._published = True
        return reference
