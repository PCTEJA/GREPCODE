import json
from pathlib import Path
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest

from grepcode.search import search


class SearchTests(unittest.TestCase):
    def setUp(self):
        self.tmp = TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)

    def put(self, path, body):
        p = self.root / path
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(body, encoding="utf-8")
        return p

    def test_behavior_synonyms_and_camel_case(self):
        self.put("auth.ts", "export function authenticateUser() {\n  return verifyIdentity();\n}\n")
        self.put("paint.ts", "export function chooseColor() {}\n")
        out = search("Where does login happen?", self.root)
        self.assertEqual(out["results"][0]["path"], "auth.ts")
        self.assertIn("authenticate", out["results"][0]["matched_terms"])
        self.assertEqual(search("Where does login happen?", self.root, literal=True)["results"], [])

    def test_exact_phrase_and_python_decorator(self):
        self.put("handler.py", "# header\n\n@decorate\ndef create_session():\n    return 'short session'\n")
        self.put("other.py", "def short(): return 'session'\n")
        got = search('"short session"', self.root)["results"]
        self.assertEqual([x["path"] for x in got], ["handler.py"])
        self.assertEqual(got[0]["start_line"], 3)
        self.assertEqual(got[0]["end_line"], 5)
        self.assertTrue(got[0]["source"].startswith("@decorate"))

    def test_budget_and_verbatim_crlf_unicode(self):
        p = self.root / "file.py"
        p.write_bytes("def parse():\r\n    return 'λ café'\r\n".encode())
        out = search("parse", self.root, limit=1, budget=35)
        hit = out["results"][0]
        self.assertLessEqual(out["excerpt_bytes"], 35)
        raw = p.read_bytes().decode().splitlines(keepends=True)
        self.assertEqual(hit["source"], "".join(raw[hit["start_line"]-1:hit["end_line"]]))
        self.assertEqual(search("parse", self.root, limit=1, budget=1)["results"], [])

    def test_scope_blocks_credentials_hidden_binary_and_symlinks(self):
        self.put("normal.py", "parse = True\n")
        self.put(".hidden.py", "parse = True\n")
        self.put("credentials.py", "parse = True\n")
        self.put("vendor/dependency.py", "parse = True\n")
        self.put("binary.py", "parse = \x00\n")
        self.put("leak.py", "parse = True\n# -----BEGIN PRIVATE KEY-----\n")
        try:
            (self.root / "shortcut.py").symlink_to(self.root / "normal.py")
        except (OSError, NotImplementedError):
            pass
        self.assertEqual([x["path"] for x in search("parse", self.root)["results"]], ["normal.py"])

    @unittest.skipUnless(shutil.which("git"), "requires git")
    def test_git_uses_repository_ignore_and_nested_root(self):
        subprocess.run(["git", "init", "-q", str(self.root)], check=True)
        self.put(".gitignore", "ignored.py\n")
        self.put("sub/ignored.py", "parse = True\n")
        self.put("sub/use.py", "parse = True\n")
        self.put("outside.py", "parse = True\n")
        out = search("parse", self.root / "sub")
        self.assertTrue(out["git_ignore"])
        self.assertEqual([x["path"] for x in out["results"]], ["use.py"])

    def test_scan_caps_and_kind(self):
        self.put("a.py", "parse = True\n")
        self.put("z.py", "parse = True\n")
        self.put("notes.md", "How to parse source.\n")
        self.assertTrue(search("parse", self.root, max_files=1)["partial"])
        self.assertTrue(search("parse", self.root, max_read=8)["partial"])
        self.assertEqual([x["path"] for x in search("parse", self.root, kind="docs")["results"]], ["notes.md"])

    def test_json_cli_and_process_exit(self):
        self.put("sample.py", "def noop(): pass\n")
        base = [sys.executable, "-m", "grepcode"]
        proc = subprocess.run(base + ["noop", str(self.root), "--json"],
                              capture_output=True, text=True, check=True)
        self.assertEqual(json.loads(proc.stdout)["schema_version"], 1)
        missing = subprocess.run(base + ["noop", str(self.root / "missing")],
                                 capture_output=True, text=True)
        self.assertEqual(missing.returncode, 2)

    def test_fresh_after_edit_deterministic_and_one_file_once(self):
        p = self.put("a.py", "def parse(): pass\n\n\ndef parseAgain(): pass\n")
        self.put("b.py", "def parse(): pass\n")
        out = search("parse", self.root)
        self.assertEqual(out, search("parse", self.root))
        self.assertEqual(len({x["path"] for x in out["results"]}), len(out["results"]))
        p.write_text("def unrelated(): pass\n", encoding="utf-8")
        self.assertEqual([x["path"] for x in search("parse", self.root)["results"]], ["b.py"])


if __name__ == "__main__":
    unittest.main()
