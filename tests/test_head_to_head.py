from pathlib import Path
import runpy
import sys
from unittest import TestCase
from unittest.mock import patch

BENCH = Path(__file__).resolve().parents[1] / "benchmarks"
with patch.object(sys, "path", [str(BENCH), *sys.path]):
    harness = runpy.run_path(str(BENCH / "head_to_head.py"))
parse = harness["parse_jevgrep"]
grade = harness["grade"]


class HeadToHeadTests(TestCase):
    def test_actual_source_not_paths_or_reading_leads(self):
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
        result = grade(dict(paths=paths, blocks=blocks, status="complete"), "module.py", "needle")
        self.assertFalse(result["top1"])
        self.assertTrue(result["top5"])
        self.assertTrue(result["excerpt"])
        result = grade(dict(paths=paths, blocks=blocks, status="complete"), "lead.py", "needle")
        self.assertTrue(result["top1"])
        self.assertFalse(result["excerpt"])

    def test_incomplete_is_not_a_measured_no_match(self):
        paths, _, partial = parse("Jevgrep: 0 relevant files; discovery incomplete.\nEnd file list.\nEnd context.\n")
        self.assertTrue(partial)
        self.assertFalse(paths)
        result = grade(dict(status="incomplete"), "module.py", "needle")
        self.assertIsNone(result["top5"])

    def test_bad_response_not_treated_as_empty_valid_result(self):
        with self.assertRaises(ValueError):
            parse("Run jg auth")
        with self.assertRaises(ValueError):
            parse("Jevgrep: corrupted\nEnd context.\n")
