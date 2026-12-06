"""Integration checks against actual Git indexes and object databases."""

import os
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from staged_size_guard.core import InputError, check_repository


class GitRepositoryTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="staged-size-test-")
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.repo = self.root / "repo"
        self.repo.mkdir()
        env = {key: value for key, value in os.environ.items() if not key.startswith("GIT_")}
        env.update({
            "GIT_CONFIG_NOSYSTEM": "1",
            "GIT_CONFIG_GLOBAL": os.devnull,
            "GIT_TERMINAL_PROMPT": "0",
        })
        self.environment = patch.dict(os.environ, env, clear=True)
        self.environment.start()
        self.addCleanup(self.environment.stop)
        self.git("init", "-b", "main")
        self.git("config", "user.name", "Integration Test")
        self.git("config", "user.email", "test@example.invalid")
        self.git("config", "commit.gpgsign", "false")
        self.git("config", "core.hooksPath", str(self.root / "no-hooks"))

    def git(self, *args, data=None):
        completed = subprocess.run(
            ["git", "-C", str(self.repo), *args], input=data,
            stdout=subprocess.PIPE, stderr=subprocess.PIPE, check=False,
        )
        self.assertEqual(
            completed.returncode, 0,
            f"git {args!r} failed: {completed.stderr.decode(errors='replace')}",
        )
        return completed.stdout

    def blob(self, contents):
        return self.git("hash-object", "-w", "--stdin", data=contents).strip()

    def index(self, name, contents=b"content", mode="100644"):
        oid = self.blob(contents)
        raw_name = os.fsencode(name)
        record = mode.encode("ascii") + b" " + oid + b"\t" + raw_name + b"\0"
        self.git("update-index", "-z", "--index-info", data=record)
        return oid

    def commit(self):
        self.git("commit", "--allow-empty", "-m", "fixture")

    def report(self, limit=5_242_880, total=None, path=None):
        return check_repository(
            self.repo if path is None else path,
            max_file_bytes=limit, max_total_bytes=total,
        ).to_dict()

    def test_empty_unborn_index(self):
        self.assertEqual(self.report(), {
            "schema_version": 1,
            "ok": True,
            "max_file_bytes": 5_242_880,
            "max_total_bytes": None,
            "staged_file_count": 0,
            "staged_total_bytes": 0,
            "deleted_count": 0,
            "skipped_submodules": [],
            "total_exceeds_limit": False,
            "finding_count": 0,
            "files": [],
        })

    def test_unborn_index_checks_actual_blob(self):
        self.index("large.bin", b"0123456789")
        report = self.report(limit=9)
        self.assertFalse(report["ok"])
        self.assertEqual(report["staged_file_count"], 1)
        self.assertEqual(report["staged_total_bytes"], 10)
        self.assertEqual(report["files"], [{
            "path": "large.bin", "kind": "file", "size_bytes": 10, "exceeds_limit": True,
        }])

    def test_shrinking_working_file_does_not_hide_staged_large_blob(self):
        file = self.repo / "data.bin"
        file.write_bytes(b"0123456789")
        self.git("add", "--", "data.bin")
        file.write_bytes(b"x")
        self.assertEqual(self.report(limit=9)["files"][0]["size_bytes"], 10)
        self.assertFalse(self.report(limit=9)["ok"])

    def test_deleting_working_file_does_not_hide_staged_blob(self):
        file = self.repo / "data.bin"
        file.write_bytes(b"0123456789")
        self.git("add", "--", "data.bin")
        file.unlink()
        report = self.report(limit=9)
        self.assertEqual(report["deleted_count"], 0)
        self.assertEqual(report["files"][0]["size_bytes"], 10)

    def test_unstaged_large_edit_is_not_measured(self):
        file = self.repo / "data.bin"
        file.write_bytes(b"x")
        self.git("add", "--", "data.bin")
        file.write_bytes(b"x" * 100)
        report = self.report(limit=2)
        self.assertTrue(report["ok"])
        self.assertEqual(report["staged_total_bytes"], 1)

    def test_intent_to_add_does_not_count_worktree_contents(self):
        file = self.repo / "intent-only"
        file.write_bytes(b"x" * 100)
        self.git("add", "--intent-to-add", "--", "intent-only")
        report = self.report(limit=1)
        self.assertTrue(report["ok"])
        self.assertEqual(report["staged_file_count"], 0)
        self.assertEqual(report["staged_total_bytes"], 0)

    def test_threshold_equality_and_empty_blob(self):
        self.index("empty", b"")
        self.index("exact", b"12345")
        self.assertTrue(self.report(limit=5, total=5)["ok"])
        report = self.report(limit=4, total=4)
        self.assertEqual(report["finding_count"], 2)
        self.assertTrue(report["total_exceeds_limit"])
        self.assertEqual([item["exceeds_limit"] for item in report["files"]], [False, True])

    def test_total_counts_repeated_blob_once_per_path(self):
        self.index("a", b"1234")
        self.index("b", b"1234")
        report = self.report(limit=4, total=7)
        self.assertEqual(report["staged_total_bytes"], 8)
        self.assertEqual(report["staged_file_count"], 2)
        self.assertTrue(report["total_exceeds_limit"])
        self.assertEqual(report["finding_count"], 1)
        self.assertTrue(self.report(limit=4, total=8)["ok"])

    def test_unchanged_tracked_large_file_is_not_counted(self):
        self.index("existing", b"x" * 100)
        self.commit()
        self.assertTrue(self.report(limit=1)["ok"])
        self.assertEqual(self.report(limit=1)["staged_file_count"], 0)

    def test_staged_deletion_is_counted_without_reading_deleted_blob(self):
        self.index("removed", b"x" * 100)
        self.commit()
        self.git("update-index", "--force-remove", "--", "removed")
        report = self.report(limit=1)
        self.assertTrue(report["ok"])
        self.assertEqual(report["deleted_count"], 1)
        self.assertEqual(report["staged_total_bytes"], 0)
        self.assertEqual(report["files"], [])

    def test_rename_is_destination_plus_deletion(self):
        contents = b"1234567890"
        self.index("old", contents)
        self.commit()
        self.git("update-index", "--force-remove", "--", "old")
        self.index("new", contents)
        self.git("config", "diff.renames", "copies")
        report = self.report(limit=9)
        self.assertEqual(report["deleted_count"], 1)
        self.assertEqual(report["staged_file_count"], 1)
        self.assertEqual(report["files"][0]["path"], "new")
        self.assertEqual(report["files"][0]["size_bytes"], 10)

    def test_mode_only_change_counts_entire_blob(self):
        self.index("script", b"1234567890")
        self.commit()
        self.index("script", b"1234567890", mode="100755")
        report = self.report(limit=9)
        self.assertFalse(report["ok"])
        self.assertEqual(report["files"][0]["size_bytes"], 10)
        self.assertEqual(report["files"][0]["kind"], "file")

    def test_symlink_measures_target_blob_without_following(self):
        target = b"../../absent-target"
        self.index("link", target, mode="120000")
        report = self.report(limit=len(target) - 1)
        self.assertEqual(report["files"], [{
            "path": "link", "kind": "symlink", "size_bytes": len(target), "exceeds_limit": True,
        }])

    def test_regular_file_to_symlink_type_change(self):
        self.index("entry", b"regular")
        self.commit()
        self.index("entry", b"missing-target", mode="120000")
        report = self.report(limit=100)
        self.assertEqual(report["staged_file_count"], 1)
        self.assertEqual(report["files"][0]["kind"], "symlink")
        self.assertEqual(report["files"][0]["size_bytes"], len(b"missing-target"))

    def test_submodules_are_explicitly_skipped_despite_ignore_configuration(self):
        self.commit()
        oid = self.git("rev-parse", "HEAD").strip()
        self.git("update-index", "-z", "--index-info", data=b"160000 " + oid + b"\tvendor\0")
        self.git("config", "diff.ignoreSubmodules", "all")
        self.git("config", "submodule.vendor.ignore", "all")
        report = self.report(limit=1)
        self.assertTrue(report["ok"])
        self.assertEqual(report["skipped_submodules"], ["vendor"])
        self.assertEqual(report["staged_file_count"], 0)
        self.assertEqual(report["staged_total_bytes"], 0)

    def test_subdirectory_invocation_covers_entire_repository(self):
        self.index("outside", b"123456")
        self.index("nested/inside", b"x")
        nested = self.repo / "nested"
        nested.mkdir()
        self.git("config", "diff.relative", "true")
        report = self.report(limit=5, path=nested)
        self.assertFalse(report["ok"])
        self.assertEqual([item["path"] for item in report["files"]], ["nested/inside", "outside"])

    def test_missing_configured_diff_orderfile_is_overridden(self):
        self.index("z-last", b"xx")
        self.index("a-first", b"x")
        self.git("config", "diff.orderFile", str(self.root / "missing-orderfile"))
        report = self.report(limit=1)
        self.assertFalse(report["ok"])
        self.assertEqual([item["path"] for item in report["files"]], ["a-first", "z-last"])

    def test_sha256_repository_object_ids(self):
        alternate = self.root / "sha256-repo"
        completed = subprocess.run(
            ["git", "init", "--object-format=sha256", "-b", "main", str(alternate)],
            stdout=subprocess.PIPE, stderr=subprocess.PIPE, check=False,
        )
        if completed.returncode:
            message = completed.stderr.decode(errors="replace")
            if "unknown option" in message or "not supported" in message:
                self.skipTest("Installed Git does not support SHA-256 repositories")
            self.fail(f"Cannot initialize SHA-256 fixture: {message}")
        self.repo = alternate
        oid = self.index("payload", b"1234567890")
        self.assertEqual(len(oid), 64)
        report = self.report(limit=9)
        self.assertFalse(report["ok"])
        self.assertEqual(report["files"][0]["size_bytes"], 10)

    def test_ordinary_unusual_names_are_preserved_and_sorted(self):
        names = ["space name", "-leading-option", "café", "Z-last", "nested/file"]
        for name in reversed(names):
            self.index(name, b"x")
        report = self.report(limit=1)
        self.assertEqual(
            [item["path"] for item in report["files"]],
            sorted(names, key=os.fsencode),
        )

    @unittest.skipIf(os.name == "nt", "POSIX filenames")
    def test_control_characters_and_undecodable_path_bytes(self):
        names = [b"line\nbreak", b"tab\tname", b"colon:name", b"quote\"name", b"invalid-\xff"]
        for name in reversed(names):
            self.index(name, b"xx")
        report = self.report(limit=1)
        self.assertEqual(
            [os.fsencode(item["path"]) for item in report["files"]], sorted(names),
        )
        self.assertEqual(report["finding_count"], len(names))

    def test_unmerged_index_rejected(self):
        oids = [self.blob(contents) for contents in (b"base", b"ours", b"theirs")]
        records = b"".join(
            b"100644 " + oid + b" " + str(stage).encode() + b"\tconflict\0"
            for stage, oid in enumerate(oids, start=1)
        )
        self.git("update-index", "-z", "--index-info", data=records)
        self.index("otherwise-valid", b"x")
        with self.assertRaises(InputError):
            self.report()

    def test_missing_staged_object_rejected(self):
        missing_oid = b"1" * 40
        self.git("update-index", "-z", "--index-info", data=b"100644 " + missing_oid + b"\tmissing\0")
        with self.assertRaises(InputError):
            self.report()

    def test_inspection_preserves_index_and_working_files(self):
        file = self.repo / "payload"
        file.write_bytes(b"staged")
        self.git("add", "--", "payload")
        file.write_bytes(b"unstaged content")
        index = self.repo / ".git" / "index"
        before_index, before_file = index.read_bytes(), file.read_bytes()
        self.report(limit=1)
        self.assertEqual(index.read_bytes(), before_index)
        self.assertEqual(file.read_bytes(), before_file)
        self.assertFalse((self.repo / ".git" / "index.lock").exists())

    def test_inherited_git_routing_does_not_redirect_inspection(self):
        self.index("actual", b"1234567890")
        with patch.dict(os.environ, {
            "GIT_DIR": str(self.root / "missing-git-dir"),
            "GIT_WORK_TREE": str(self.root / "missing-work-tree"),
            "GIT_INDEX_FILE": str(self.root / "alternate-index"),
        }):
            report = self.report(limit=9)
        self.assertFalse(report["ok"])
        self.assertEqual(report["files"][0]["path"], "actual")
        self.assertFalse((self.root / "alternate-index").exists())

    def test_replace_refs_do_not_change_literal_blob_size(self):
        original = self.index("actual", b"1234567890")
        replacement = self.blob(b"x")
        self.git("replace", original.decode("ascii"), replacement.decode("ascii"))
        report = self.report(limit=9)
        self.assertFalse(report["ok"])
        self.assertEqual(report["files"][0]["size_bytes"], 10)

    def test_outside_repository_rejected(self):
        outside = self.root / "outside"
        outside.mkdir()
        with self.assertRaises(InputError):
            self.report(path=outside)

    def test_invalid_limits_rejected(self):
        for value in (0, -1, True, False, 1.5, "1", None):
            with self.subTest(file_limit=value):
                with self.assertRaises(InputError):
                    check_repository(self.repo, max_file_bytes=value)
        for value in (0, -1, True, False, 1.5, "1"):
            with self.subTest(total_limit=value):
                with self.assertRaises(InputError):
                    check_repository(self.repo, max_total_bytes=value)


if __name__ == "__main__":
    unittest.main()
