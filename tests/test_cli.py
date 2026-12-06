"""Public command behavior against real temporary Git repositories."""

import contextlib
import io
import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from staged_size_guard.cli import main
from staged_size_guard.core import InputError, check_repository


class CliTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.env = {k: v for k, v in os.environ.items() if not k.upper().startswith("GIT_")}
        self.env.update(GIT_CONFIG_NOSYSTEM="1", GIT_CONFIG_GLOBAL=os.devnull)
        subprocess.run(["git", "init", "-q", str(self.root)], env=self.env, check=True,
                       capture_output=True)

    def stage(self, name, content):
        (self.root / name).write_bytes(content)
        subprocess.run(["git", "add", "--", name], cwd=self.root, env=self.env,
                       capture_output=True, check=True)

    def invoke(self, *args):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            try:
                code = main(["--repo", str(self.root), *args])
            except SystemExit as error:
                code = error.code
        return code, out.getvalue(), err.getvalue()

    def test_exact_threshold_clean_and_total_budget(self):
        self.stage("one", b"1234")
        self.stage("two", b"1234")
        code, out, err = self.invoke("--max-file-bytes", "4", "--max-total-bytes", "8", "--format", "json")
        self.assertEqual((code, err), (0, ""))
        report = json.loads(out)
        self.assertTrue(report["ok"])
        self.assertEqual(report["staged_total_bytes"], 8)
        self.assertEqual(report["staged_file_count"], 2)
        self.assertEqual(report["finding_count"], 0)
        code, out, err = self.invoke("--max-file-bytes", "3", "--max-total-bytes", "7", "--format", "json")
        self.assertEqual((code, err), (1, ""))
        self.assertEqual(json.loads(out)["finding_count"], 3)
        self.assertTrue(json.loads(out)["total_exceeds_limit"])

    def test_text_report(self):
        self.stage("asset.bin", b"123456")
        self.assertEqual(self.invoke("--max-file-bytes", "5"),
                         (1, 'file_too_large path="asset.bin" bytes=6 limit=5\n'
                          '1 finding(s), 1 staged file(s), 6 byte(s), 0 deletion(s).\n', ""))

    def test_empty_clean_report(self):
        self.assertEqual(self.invoke(),
                         (0, "0 finding(s), 0 staged file(s), 0 byte(s), 0 deletion(s).\n", ""))

    def test_invalid_args_do_not_echo_values(self):
        for args in (("--max-file-bytes", "0"), ("--max-file-bytes", "-1"),
                     ("--max-total-bytes", "secret"), ("--format", "secret"), ("--secret",)):
            with self.subTest(args=args):
                code, out, err = self.invoke(*args)
                self.assertEqual((code, out), (2, ""))
                self.assertNotIn("secret", err)
                self.assertNotIn("Traceback", err)

    def test_help_and_version(self):
        for option, expected in (("--help", "--max-total-bytes"), ("--version", "staged-size-guard 0.1.0")):
            code, out, err = self.invoke(option)
            self.assertEqual((code, err), (0, ""))
            self.assertIn(expected, out)

    def test_non_repository_and_missing_directory(self):
        for path in (self.root / "missing-secret",):
            out, err = io.StringIO(), io.StringIO()
            with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
                code = main(["--repo", str(path)])
            self.assertEqual((code, out.getvalue()), (2, ""))
            self.assertNotIn("secret", err.getvalue())
            self.assertNotIn("Traceback", err.getvalue())
        with tempfile.TemporaryDirectory() as nonrepo:
            with self.assertRaises(InputError):
                check_repository(nonrepo)

    def test_limits_rejected_before_running_git(self):
        for invalid in (0, -1, True, False, 1.5, "2", None):
            with self.subTest(invalid=invalid):
                with self.assertRaises(InputError):
                    check_repository(self.root / "absent", max_file_bytes=invalid)
        for invalid in (0, -1, True, 1.5, "2"):
            with self.assertRaises(InputError):
                check_repository(self.root, max_total_bytes=invalid)

    def test_git_unavailable_and_timeout_are_safe(self):
        for failure in (FileNotFoundError("secret executable"),
                        subprocess.TimeoutExpired(["git", "secret"], 30)):
            with self.subTest(failure=failure):
                with patch("staged_size_guard.core.subprocess.run", side_effect=failure):
                    code, out, err = self.invoke("--format", "json")
                self.assertEqual((code, out), (2, ""))
                self.assertNotIn("secret", err)
                self.assertNotIn("Traceback", err)

    @unittest.skipIf(os.name == "nt", "Windows does not support newline/control characters in file names")
    def test_text_paths_escape_terminal_characters(self):
        self.stage('line\n\t\x1bfile', b"123")
        code, out, err = self.invoke("--max-file-bytes", "2")
        self.assertEqual((code, err), (1, ""))
        self.assertIn('line\\n\\t\\u001bfile', out)
        self.assertNotIn("\x1b", out)
        self.assertEqual(len(out.splitlines()), 2)


if __name__ == "__main__":
    unittest.main()
