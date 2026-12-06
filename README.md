# Staged Size Guard

Check actual staged Git blobs against per-file and optional total byte budgets.
Python 3.11+, Git 2.39+, no Python runtime dependencies. Read-only checks; no hook
installation or repository mutation.

```sh
python3 -m venv .venv
.venv/bin/python -m pip install .
.venv/bin/staged-size-guard --repo /path/to/repository --max-file-bytes 5242880
```

Add `--format json` for all checked file sizes or `--max-total-bytes 20971520`
for a total budget. Exit codes are 0 clean, 1 over budget, 2 incomplete/invalid
inspection. Exact thresholds pass. Worktree edits after staging do not affect
the result. Submodule commit entries are reported and excluded; symlinks measure
the staged link target string. This checks changed staged paths, not history,
compressed transfer size or Git LFS payloads.

Run source tests with `PYTHONPATH=src python3 -m unittest discover -s tests -v`.
