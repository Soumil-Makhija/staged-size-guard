"""Create a disposable synthetic repo and check a staged six-byte file."""

import os
from pathlib import Path
import subprocess
import sys
import tempfile


def main():
    env = {key: value for key, value in os.environ.items() if not key.upper().startswith("GIT_")}
    env.update(GIT_CONFIG_NOSYSTEM="1", GIT_CONFIG_GLOBAL=os.devnull)
    with tempfile.TemporaryDirectory() as directory:
        root = Path(directory)
        subprocess.run(["git", "init", "-q"], cwd=root, env=env, check=True, capture_output=True)
        (root / "asset.bin").write_bytes(b"123456")
        subprocess.run(["git", "add", "--", "asset.bin"], cwd=root, env=env,
                       check=True, capture_output=True)
        # The check still measures six bytes from the staging area.
        (root / "asset.bin").write_bytes(b"x")
        result = subprocess.run(
            [sys.executable, "-I", "-m", "staged_size_guard", "--repo", str(root),
             "--max-file-bytes", "5"], cwd=root, env=env, check=False)
        return result.returncode


if __name__ == "__main__":
    raise SystemExit(main())
