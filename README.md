# Staged Size Guard

Catch large files in Git's staging area before committing. Check a per-file
byte limit and an optional total budget using the **actual staged blobs**,
including when working files have been changed or deleted since `git add`.
Python 3.11+, Git 2.39+, no Python runtime dependencies.

The checker reads Git metadata. It does not stage, reset, commit, install hooks,
read staged file contents into Python, or edit the inspected repository.

## Install and try

```sh
python3 -m venv .venv
.venv/bin/python -m pip install .
.venv/bin/staged-size-guard --repo /path/to/repository
```

On Windows use `.venv\Scripts\python.exe` and
`.venv\Scripts\staged-size-guard.exe`. After activating the environment:

```sh
staged-size-guard --max-file-bytes 5242880
staged-size-guard --repo ../another-repo --max-file-bytes 1048576 --max-total-bytes 10485760
staged-size-guard --format json
python -m staged_size_guard --repo . --max-file-bytes 5242880
```

`--repo` defaults to the current directory. A subdirectory checks its complete
repository, with paths reported relative to the repository root. File and total
limits are **positive integer bytes**. The default file limit is **5 MiB
(5,242,880 bytes)**; there is no default total limit. An exact threshold passes.

Try the disposable synthetic demo, which deliberately exits **1**:

```sh
python scripts/demo.py
```

It stages six bytes as `asset.bin`, shrinks the working file to one byte,
and still reports the six staged bytes:

```text
file_too_large path="asset.bin" bytes=6 limit=5
1 finding(s), 1 staged file(s), 6 byte(s), 0 deletion(s).
```

The demo creates and removes only its own temporary repository.

Exit codes: **0** within budget, **1** file or total budget exceeded,
**2** invalid arguments or incomplete inspection. Errors go to stderr, with
no partial report, file contents, raw Git diagnostics or input directory in the
message. `--help` and `--version` exit 0. Reports include repository-relative
filenames, which may disclose information about a project.

## What is counted

- Compare the index with HEAD. An unborn branch needs no initial commit;
  all actually staged files are checked. Untracked, unstaged, intent-to-add,
  and unchanged tracked files are excluded.
- Every added/modified staged regular file counts its full destination blob
  size, including executable-mode changes. This is the size stored after Git's
  clean filters and line-ending conversion, rather than the working file size.
- Rename detection is disabled. A rename is a deletion and an addition; its
  destination counts in full even when the blob already exists in history.
- Identical blobs staged at multiple paths count once **per path** toward the
  total. This is a changed-path budget, rather than repository storage savings
  or upload size. Deletions contribute zero bytes and have a separate count.
- Symlinks count the bytes of the staged link-target string. Their targets are
  not followed. Submodule/gitlink entries are explicitly listed in
  `skipped_submodules` and excluded from file and byte counts.
- An empty staging area is clean. Unmerged entries, missing objects, unreadable
  repositories, unsupported entries or Git failures return 2.

No history scan, compressed pack-size estimate, GitHub policy check or Git LFS
payload inspection is performed. An LFS pointer is measured as its staged blob;
its referenced large payload is outside this checker's scope.

## JSON report

`--format json` includes every checked file, including files within budget:

```json
{
  "schema_version": 1,
  "ok": false,
  "max_file_bytes": 5,
  "max_total_bytes": null,
  "staged_file_count": 1,
  "staged_total_bytes": 6,
  "deleted_count": 0,
  "skipped_submodules": [],
  "total_exceeds_limit": false,
  "finding_count": 1,
  "files": [
    {"path": "asset.bin", "kind": "file", "size_bytes": 6, "exceeds_limit": true}
  ]
}
```

`finding_count` is the number of files over their limit plus one when the total
budget is exceeded. A file and total finding can describe the same bytes.
`kind` is `file` or `symlink`. Files and skipped submodules sort by raw Git path
bytes. All displayed paths are JSON-escaped, including control characters and
POSIX filenames containing undecodable bytes. JSON has no absolute repository
path or blob content.

## How inspection works and limits

A NUL-delimited [cached raw diff](https://git-scm.com/docs/git-diff#_raw_output_format)
captures destination object IDs. One batch
[`cat-file --batch-check`](https://git-scm.com/docs/git-cat-file#_batch_output)
queries each distinct blob's size. No content filters, external diff helpers,
replacement objects or filesystem-monitor hooks are used during inspection.
Git network transports and lazy fetch are disabled for these child commands;
missing local objects cause failure.

The selected repository's **normal on-disk index** is inspected. Inherited
`GIT_*` environment overrides are cleared for child Git commands, including
`GIT_DIR`, `GIT_WORK_TREE` and `GIT_INDEX_FILE`. Alternate indexes, such as those
used by partial-commit hooks, are outside v0.1's scope. No hook is installed.

Use a stable local repository. An inspection captures one diff then queries
immutable object IDs; concurrent staging, HEAD changes or object deletion can
invalidate the result or cause failure. This is a preflight observation, not a
lock on a later commit. There is a 30-second timeout per Git command and a
100,000 changed-entry limit; raw metadata and the report are held in memory.
Blob contents are not loaded into Python, even for very large staged files.

## Development and Python API

```sh
python -m pip install .
python -m unittest discover -s tests -v
python -m pip check
python scripts/smoke_install.py
```

Source-only tests can use `PYTHONPATH=src`. GitHub Actions tests Linux and Windows
with Python 3.11 and 3.14. Integration tests create real disposable repositories:
SHA-1/SHA-256 objects, conflicts, staged/working differences, symlinks, gitlinks,
mode changes, unusual filenames, replacements and index preservation. POSIX-only
filename cases are skipped on Windows.

```python
from staged_size_guard.core import check_repository, InputError

report = check_repository(".", max_file_bytes=5_242_880, max_total_bytes=20_971_520)
print(report.to_dict())
```

`Report` and its file records are immutable. Invalid or incomplete inspection
raises `InputError`. Version 0.1's bounded scope is staged changed-path byte
budgets. Optional future work: explicit alternate-index support or a separate
whole-index check mode.
