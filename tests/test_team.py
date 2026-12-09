from contextlib import closing
import json
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest


class TeamTests(unittest.TestCase):
    def setUp(self):
        work = TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.base = Path(work.name)
        self.root = self.base / "project"
        self.root.mkdir()
        self.path = self.root / "jobs.py"
        self.path.write_text("def retry_jobs(): pass\n", encoding="utf-8")
        self.db = self.base / "private" / "index.sqlite3"
        self.policy = self.base / "policy.json"

    def run_cli(self, *args, query="retry"):
        return subprocess.run(
            [sys.executable, "-m", "grepcode", query, str(self.root), "--json", *map(str, args)],
            capture_output=True, text=True)

    def parse(self, *args):
        p = self.run_cli(*args)
        self.assertEqual(p.returncode, 0, p.stderr)
        return json.loads(p.stdout)

    def use_policy(self, **kwargs):
        self.policy.write_text(json.dumps(dict(version=1, **kwargs)), encoding="utf-8")
        return ("--policy", self.policy)

    def test_warm_cache_preserves_evidence_and_handles_same_size_edit(self):
        expected = self.parse()
        self.parse("--cache", self.db)
        warm = self.parse("--cache", self.db)
        self.assertEqual(expected["results"], warm["results"])
        self.assertEqual(warm["cache"], {"hits": 1, "misses": 0})
        stamp = self.path.stat()
        self.path.write_text("def other_jobs(): pass\n", encoding="utf-8")
        os.utime(self.path, ns=(stamp.st_atime_ns, stamp.st_mtime_ns))
        self.assertEqual(self.parse("--cache", self.db)["results"], [])

    def test_deleted_file_is_pruned(self):
        self.parse("--cache", self.db)
        self.path.unlink()
        self.assertEqual(self.parse("--cache", self.db)["results"], [])
        with closing(sqlite3.connect(self.db)) as db:
            self.assertEqual(db.execute("SELECT count(*) FROM cached").fetchone()[0], 0)

    def test_scope_deny_precedes_allow_and_cli_cannot_raise_limits(self):
        (self.root / "internal.py").write_text("def retry_internal(): pass\n", encoding="utf-8")
        args = self.use_policy(allow=["*.py"], deny=["internal.py"],
                               limits={"max_excerpt_bytes": 20})
        result = self.parse(*args, "-k", 1, "--max-excerpt-bytes", 9999)
        self.assertEqual(result["skipped"], {"scope_policy": 1})
        self.assertLessEqual(result["excerpt_bytes"], 20)
        self.assertEqual(len(result["policy_sha256"]), 64)
        self.assertEqual(self.run_cli(*args, "--cache", self.db).returncode, 2)

    def test_audit_does_not_include_query_or_path_or_source(self):
        args = self.use_policy()
        result = self.run_cli(*args, "--audit", query="retry privatequerymarker")
        self.assertEqual(result.returncode, 0)
        audit = json.loads(result.stderr)
        for x in ("jobs.py", "privatequerymarker", "def retry_jobs", str(self.root)):
            self.assertNotIn(x, result.stderr)
        self.assertEqual(audit["status"], "complete")

    def test_partial_status_exit_code(self):
        args = self.use_policy(limits={"max_file_bytes": 1})
        result = self.run_cli(*args, "--require-complete")
        self.assertEqual(result.returncode, 3)
        self.assertTrue(json.loads(result.stdout)["partial"])

    def test_cache_cannot_be_reused_with_different_policy(self):
        self.parse("--cache", self.db)
        args = self.use_policy(allow_cache=True)
        p = self.run_cli(*args, "--cache", self.db)
        self.assertEqual(p.returncode, 2)
        self.assertIn("another root or policy", p.stderr)

    def test_malformed_policy_fails_closed(self):
        for bad in ('{"version": 1, "typo": 1}', '{"version": 1, "deny": 4}',
                    '{"version": 1, "deny": [], "deny": []}'):
            self.policy.write_text(bad, encoding="utf-8")
            result = self.run_cli("--policy", self.policy)
            self.assertEqual(result.returncode, 2)
            self.assertEqual(result.stdout, "")

    @unittest.skipUnless(os.name == "posix", "POSIX file modes")
    def test_cache_requires_private_directory(self):
        self.db.parent.mkdir(mode=0o755)
        self.db.parent.chmod(0o755)
        self.assertEqual(self.run_cli("--cache", self.db).returncode, 2)


if __name__ == "__main__":
    unittest.main()
