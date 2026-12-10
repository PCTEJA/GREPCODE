from pathlib import Path
import runpy
import subprocess
import sys
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

BENCH = Path(__file__).resolve().parents[1] / "benchmarks"
with patch.object(sys, "path", [str(BENCH), *sys.path]):
    harness = runpy.run_path(str(BENCH / "head_to_head.py"))
parse = harness["parse_jevgrep"]
grade = harness["exact_grade"]


class HeadToHeadTests(TestCase):
    def test_evidence_requires_exact_lines_at_each_pinned_coordinate(self):
        response = '''Jevgrep: 2 relevant files.
- "lead.py" — role uncertain; locations only
- "module.py" — implementation; source below
End file list.
Source block "module.py" lines 2-3:
````
mark = "needle"
# ``` not the terminating fence
````
End context.
'''
        paths, blocks, partial = parse(response)
        self.assertFalse(partial)
        cache = {"module.py": ["# start", 'mark = "needle"', "# ``` not the terminating fence"]}
        root = Path.cwd()
        result = grade(dict(paths=paths, blocks=blocks, status="complete"), root,
                       [("module.py", 2), ("lead.py", 1)], cache)
        self.assertTrue(result["all_files_top5"])
        self.assertTrue(result["any_anchor"])
        self.assertFalse(result["all_anchors"])
        self.assertEqual(result["exact_blocks"], 1)
        blocks[0] = dict(blocks[0], start_line=1, end_line=2)
        result = grade(dict(paths=paths, blocks=blocks, status="complete"), root, [("module.py", 2)], cache)
        self.assertFalse(result["any_anchor"])
        self.assertEqual(result["exact_blocks"], 0)

    def test_partial_blocks_can_still_show_whole_matching_lines(self):
        blocks = [dict(path="a", start_line=1, end_line=3, source="irst\nexact\nlas")]
        result = grade(dict(paths=["a"], blocks=blocks, status="complete"), Path.cwd(), [("a", 2), ("a", 3)],
                       {"a": ["first", "exact", "last"]})
        self.assertEqual(result["anchors_shown"], 1)
        self.assertEqual(result["exact_blocks"], 0)

    def test_incomplete_is_not_a_measured_no_match(self):
        paths, _, partial = parse("Jevgrep: 0 relevant files; discovery incomplete.\nEnd file list.\nEnd context.\n")
        self.assertTrue(partial)
        self.assertFalse(paths)
        result = grade(dict(status="incomplete"), Path.cwd(), [("module.py", 2)], {})
        self.assertIsNone(result["top5"])
        self.assertIsNone(result["all_anchors"])

    def test_bad_response_not_treated_as_empty_valid_result(self):
        with self.assertRaises(ValueError):
            parse("Run jg auth")
        with self.assertRaises(ValueError):
            parse("Jevgrep: corrupted\nEnd context.\n")

    def test_total_ceiling_fails_before_spawning_any_live_arm(self):
        with TemporaryDirectory() as tmp:
            result = subprocess.run([sys.executable, str(BENCH / "head_to_head.py"), tmp, "--smoke",
                                     "--live", "--online", "--provider-label", "test/model",
                                     "--request-limit", "4", "--max-provider-requests", "39",
                                     "--jg", "not-a-real-executable"], capture_output=True, text=True)
        self.assertEqual(result.returncode, 2)
        self.assertIn("up to 40 requests", result.stderr)
