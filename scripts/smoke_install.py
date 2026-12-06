"""Verify installed console/module behavior outside the source checkout."""

import json
import os
from pathlib import Path
import subprocess
import sys
import sysconfig
import tempfile


def main():
    env = {key: value for key, value in os.environ.items() if not key.upper().startswith("GIT_")}
    env.pop("PYTHONPATH", None)
    env.update(GIT_CONFIG_NOSYSTEM="1", GIT_CONFIG_GLOBAL=os.devnull)
    console = Path(sysconfig.get_path("scripts")) / (
        "staged-size-guard.exe" if os.name == "nt" else "staged-size-guard")
    with tempfile.TemporaryDirectory() as directory:
        root = Path(directory)
        subprocess.run(["git", "init", "-q"], cwd=root, env=env, check=True, capture_output=True)
        (root / "asset.bin").write_bytes(b"123456")
        subprocess.run(["git", "add", "--", "asset.bin"], cwd=root, env=env,
                       check=True, capture_output=True)
        (root / "asset.bin").write_bytes(b"x")
        expected = {
            "schema_version": 1, "ok": False, "max_file_bytes": 5, "max_total_bytes": None,
            "staged_file_count": 1, "staged_total_bytes": 6, "deleted_count": 0,
            "skipped_submodules": [], "total_exceeds_limit": False, "finding_count": 1,
            "files": [{"path": "asset.bin", "kind": "file", "size_bytes": 6, "exceeds_limit": True}],
        }
        for entry in ([sys.executable, "-I", "-m", "staged_size_guard"], [str(console)]):
            result = subprocess.run(
                entry + ["--repo", str(root), "--max-file-bytes", "5", "--format", "json"],
                cwd=root, env=env, capture_output=True, text=True, encoding="utf-8", check=False)
            assert (result.returncode, result.stderr) == (1, ""), result
            assert json.loads(result.stdout) == expected, result.stdout
        clean = subprocess.run(
            [str(console), "--repo", str(root), "--max-file-bytes", "6"],
            cwd=root, env=env, capture_output=True, text=True, encoding="utf-8", check=False)
        assert (clean.returncode, clean.stderr) == (0, ""), clean
        invalid = subprocess.run(
            [str(console), "--repo", str(root / "missing")], cwd=root, env=env,
            capture_output=True, text=True, encoding="utf-8", check=False)
        assert (invalid.returncode, invalid.stdout) == (2, ""), invalid
        assert "Traceback" not in invalid.stderr, invalid
        installed = subprocess.run(
            [sys.executable, "-I", "-c",
             "import pathlib, staged_size_guard; print(pathlib.Path(staged_size_guard.__file__).resolve())"],
            cwd=root, env=env, capture_output=True, text=True, encoding="utf-8", check=True)
        checkout = Path(__file__).resolve().parents[1]
        assert not Path(installed.stdout.strip()).is_relative_to(checkout / "src"), installed.stdout
    demo = subprocess.run([sys.executable, str(Path(__file__).with_name("demo.py"))],
                          env=env, capture_output=True, text=True, encoding="utf-8", check=False)
    assert (demo.returncode, demo.stderr) == (1, ""), demo
    assert demo.stdout == ('file_too_large path="asset.bin" bytes=6 limit=5\n'
                           '1 finding(s), 1 staged file(s), 6 byte(s), 0 deletion(s).\n'), demo
    print("Installed module, console and demo passed outside checkout; exits 0/1/2 verified.")


if __name__ == "__main__":
    main()
