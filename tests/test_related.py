import json
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest

from grepcode.related import find_related
from grepcode.search import search
from grepcode.team import load_policy


class RelatedTests(unittest.TestCase):
    def setUp(self):
        workspace = TemporaryDirectory()
        self.addCleanup(workspace.cleanup)
        self.root = Path(workspace.name)
        self.caller = "src/pkg/caller.py"
        self.definer = "src/pkg/lib.py"
        self.put(self.caller, "from .lib import fruit as select\n\ndef nectarine():\n    return select()\n")
        self.put(self.definer, "def fruit():\r\n    return 'Café'\r\n")

    def put(self, path, text):
        target = self.root / path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(text.encode())

    def test_exact_lines_top_one_and_no_default_output_change(self):
        before = search("nectarine", self.root, limit=1)
        after = search("nectarine", self.root, limit=1, related=True)
        self.assertNotIn("related", before)
        self.assertEqual(before["results"], after["results"])
        self.assertEqual(after["related"], [{
            "path": self.definer, "start_line": 1, "end_line": 1, "source": "def fruit():\r\n",
            "symbol": "fruit", "from_path": self.caller, "from_line": 4,
            "relation": "python_import_reference",
        }])
        self.assertEqual(after["excerpt_bytes"], before["excerpt_bytes"] + len("def fruit():\r\n"))

    def test_denied_and_outside_scan_targets_never_in_results(self):
        self.put("policy.json", '{"version":1,"deny":["src/pkg/lib.py"]}')
        policy = load_policy(self.root / "policy.json")
        self.assertEqual(search("nectarine", self.root, limit=1, related=True, policy=policy)["related"], [])
        self.assertEqual(search("nectarine", self.root, limit=1, related=True, max_files=1)["related"], [])

    def test_ambiguous_module_and_shadowed_call_abstain(self):
        self.put(self.caller, "from pkg.lib import fruit\n\ndef nectarine():\n    return fruit()\n")
        self.put("pkg/lib.py", "def fruit():\n    return 'different module'\n")
        self.assertEqual(search("nectarine", self.root, related=True)["related"], [])
        self.put(self.caller, "from .lib import fruit\n\ndef nectarine(fruit):\n    return fruit()\n")
        self.assertEqual(search("nectarine", self.root, related=True)["related"], [])

    def test_malformed_missing_duplicate_and_rebound_targets_abstain(self):
        for source in ("def fruit(\n", "def fruit(): pass\n\ndef fruit(): pass\n",
                       "def fruit(): pass\nfruit = other\n", "def other(): pass\n"):
            with self.subTest(source=source):
                self.put(self.definer, source)
                self.assertEqual(search("nectarine", self.root, related=True)["related"], [])
        (self.root / self.definer).unlink()
        self.assertEqual(search("nectarine", self.root, related=True)["related"], [])

    def test_respects_combined_source_byte_limit_and_current_edits(self):
        main = search("nectarine", self.root, limit=1)
        cap = main["excerpt_bytes"] + 4
        small = search("nectarine", self.root, limit=1, related=True, budget=cap)
        self.assertEqual(small["related"], [])
        self.assertEqual(main["results"], small["results"])
        self.assertLessEqual(small["excerpt_bytes"], cap)
        self.put(self.definer, "# edited\ndef fruit(): return 3")
        new = search("nectarine", self.root, limit=1, related=True, budget=640)
        self.assertEqual(new["related"][0]["start_line"], 2)
        self.assertEqual(new["related"][0]["source"], "def fruit(): return 3")

    def test_json_cap_and_deduplication(self):
        args = [sys.executable, "-m", "grepcode", "nectarine", str(self.root), "-k", "1",
                "--related", "--max-excerpt-bytes", "640", "--json"]
        full = json.loads(subprocess.check_output(args))
        self.assertEqual(len(full["related"]), 1)
        compact = subprocess.check_output([*args, "--max-json-bytes", "660"])
        result = json.loads(compact)
        self.assertLessEqual(len(compact), 660)
        self.assertEqual(result["excerpt_bytes"], sum(len(h["source"].encode())
                                                     for h in result["results"] + result["related"]))
        for link in result["related"]:
            self.assertTrue(any(h["path"] == link["from_path"] and
                                h["start_line"] <= link["from_line"] <= h["end_line"]
                                for h in result["results"]))
        self.assertGreaterEqual(len(compact), len(os.linesep))
        module = (self.root / self.caller).read_text()
        target = (self.root / self.definer).read_text()
        hits = full["results"] + [dict(path=self.definer, start_line=1, end_line=1)]
        self.assertEqual(find_related(hits, {self.caller: module, self.definer: target}, 700), [])
