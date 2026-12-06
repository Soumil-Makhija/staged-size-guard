"""Inspect staged object metadata without reading worktree file contents."""

from dataclasses import dataclass
import os
from pathlib import Path
import re
import subprocess

DEFAULT_FILE_BYTES = 5 * 1024 * 1024
MAX_ENTRIES = 100_000
GIT_TIMEOUT = 30
_OID = rb"(?:[0-9a-f]{40}|[0-9a-f]{64})"
_HEADER = re.compile(rb":([0-7]{6}) ([0-7]{6}) (" + _OID + rb") (" + _OID + rb") ([AMDTU])")


class InputError(ValueError):
    """An inspection could not be completed; safe to display without excerpts."""


def _environment() -> dict[str, str]:
    # --repo always selects its normal on-disk index, regardless of a calling
    # shell's alternate index, worktree or object routing settings.
    env = {key: value for key, value in os.environ.items()
           if not key.upper().startswith("GIT_")}
    env.update(GIT_OPTIONAL_LOCKS="0", GIT_TERMINAL_PROMPT="0",
               GIT_NO_LAZY_FETCH="1", GIT_ALLOW_PROTOCOL="", LC_ALL="C")
    return env


def _git(path: str | Path, args: list[str], data: bytes | None = None) -> bytes:
    command = ["git", "--no-pager", "--no-replace-objects", "-c", "core.fsmonitor=false", *args]
    try:
        result = subprocess.run(command, cwd=path, env=_environment(), input=data,
                                stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                timeout=GIT_TIMEOUT, check=False)
    except subprocess.TimeoutExpired:
        raise InputError("Git inspection timed out.") from None
    except (OSError, ValueError):
        raise InputError("Cannot run Git in the selected directory.") from None
    if result.returncode:
        raise InputError("Git inspection failed; check repository access and object availability.")
    return result.stdout


@dataclass(frozen=True)
class StagedFile:
    path: str
    kind: str
    size_bytes: int
    exceeds_limit: bool

    def to_dict(self) -> dict:
        return {"path": self.path, "kind": self.kind, "size_bytes": self.size_bytes,
                "exceeds_limit": self.exceeds_limit}


@dataclass(frozen=True)
class Report:
    max_file_bytes: int
    max_total_bytes: int | None
    files: tuple[StagedFile, ...]
    deleted_count: int
    skipped_submodules: tuple[str, ...]

    @property
    def staged_total_bytes(self) -> int:
        return sum(file.size_bytes for file in self.files)

    @property
    def total_exceeds_limit(self) -> bool:
        return self.max_total_bytes is not None and self.staged_total_bytes > self.max_total_bytes

    @property
    def finding_count(self) -> int:
        return sum(file.exceeds_limit for file in self.files) + int(self.total_exceeds_limit)

    @property
    def ok(self) -> bool:
        return self.finding_count == 0

    def to_dict(self) -> dict:
        return {"schema_version": 1, "ok": self.ok, "max_file_bytes": self.max_file_bytes,
                "max_total_bytes": self.max_total_bytes, "staged_file_count": len(self.files),
                "staged_total_bytes": self.staged_total_bytes, "deleted_count": self.deleted_count,
                "skipped_submodules": list(self.skipped_submodules),
                "total_exceeds_limit": self.total_exceeds_limit,
                "finding_count": self.finding_count,
                "files": [file.to_dict() for file in self.files]}


def _validate_limit(value: int) -> None:
    if isinstance(value, bool) or not isinstance(value, int) or value < 1:
        raise InputError("Byte limits must be positive integers.")


def _entries(raw: bytes) -> list[tuple[bytes, bytes, bytes, bytes]]:
    if not raw:
        return []
    parts = raw.split(b"\0")
    if parts.pop() != b"" or len(parts) % 2:
        raise InputError("Unsupported Git diff output.")
    if len(parts) // 2 > MAX_ENTRIES:
        raise InputError("Too many staged changes; maximum is 100000.")
    entries = []
    seen = set()
    for index in range(0, len(parts), 2):
        match = _HEADER.fullmatch(parts[index])
        path = parts[index + 1]
        if not match or not path or path in seen:
            raise InputError("Unsupported Git diff output.")
        seen.add(path)
        _, mode, _, oid, status = match.groups()
        if status == b"U":
            raise InputError("Resolve unmerged index entries before checking sizes.")
        if status != b"D" and (mode not in (b"100644", b"100755", b"120000", b"160000")
                                 or not oid.strip(b"0")):
            raise InputError("Unsupported staged entry.")
        entries.append((path, mode, oid, status))
    return sorted(entries)


def check_repository(path: str | Path = ".", max_file_bytes: int = DEFAULT_FILE_BYTES,
                     max_total_bytes: int | None = None) -> Report:
    """Measure added/modified destination blobs relative to HEAD, including mode changes.

    Unborn branches work without a synthetic empty tree. Renames are deliberately
    represented as a deletion plus addition. Identical blobs count once per path.
    Gitlinks are reported but excluded; symlink sizes measure link-target bytes.
    """
    _validate_limit(max_file_bytes)
    if max_total_bytes is not None:
        _validate_limit(max_total_bytes)
    root = _git(path, ["rev-parse", "--show-toplevel"])
    if not root.endswith(b"\n"):
        raise InputError("Cannot locate repository working tree.")
    directory = os.fsdecode(root[:-1])
    raw = _git(directory, ["diff", "--cached", "--raw", "-z", "--no-abbrev",
                           "--no-renames", "--no-relative", "--no-ext-diff", "--no-textconv",
                           "--ignore-submodules=none", "--ita-invisible-in-index",
                           "-O" + os.devnull, "--"])
    entries = _entries(raw)
    blobs = [(name, mode, oid) for name, mode, oid, status in entries
             if status != b"D" and mode != b"160000"]
    oids = sorted({oid for _, _, oid in blobs})
    sizes = {}
    if oids:
        metadata = _git(directory, ["cat-file", "--batch-check"], b"\n".join(oids) + b"\n")
        rows = metadata.splitlines()
        if len(rows) != len(oids):
            raise InputError("Incomplete staged object metadata.")
        for expected, row in zip(oids, rows):
            fields = row.split(b" ")
            if (len(fields) != 3 or fields[0] != expected or fields[1] != b"blob"
                    or not fields[2].isdigit()):
                raise InputError("Cannot measure a staged blob; check object availability.")
            sizes[expected] = int(fields[2])
    files = tuple(StagedFile(os.fsdecode(name), "symlink" if mode == b"120000" else "file",
                             sizes[oid], sizes[oid] > max_file_bytes)
                  for name, mode, oid in blobs)
    submodules = tuple(os.fsdecode(name) for name, mode, _, status in entries
                       if status != b"D" and mode == b"160000")
    return Report(max_file_bytes, max_total_bytes, files,
                  sum(status == b"D" for _, _, _, status in entries), submodules)
