import json
from pathlib import Path
import sqlite3
import subprocess
import sys
from contextlib import closing
from tempfile import TemporaryDirectory
import unittest

from grepcode.search import inventory, search, search_tokenizer
from grepcode.team import load_policy


class RetrievalTests(unittest.TestCase):
    def setUp(self):
        self.work = TemporaryDirectory()
        self.addCleanup(self.work.cleanup)
        self.root = Path(self.work.name) / "source"
        self.root.mkdir()

    def put(self, name, source):
        path = self.root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(source.encode())
        return path

    def cli(self, *args):
        run = subprocess.run([sys.executable, "-m", "grepcode", *map(str, args)],
                             capture_output=True, check=True)
        return run.stdout, json.loads(run.stdout)

    def test_inventory_applies_same_policy_and_reads_as_search(self):
        self.put("visible.py", "value = 1\n")
        self.put("hidden/vendor.py", "value = 2\n")
        self.put("undecodable.py", "value = \x00\n")
        self.put("notes.MD", "value\n")
        policy_file = self.put("settings.json", '{"version":1,"deny":["hidden/*"]}')
        policy = load_policy(policy_file)
        shown = inventory(self.root, kind="code", policy=policy)
        found = search("value", self.root, kind="code", policy=policy)
        self.assertEqual([x["path"] for x in shown["files"]], ["visible.py"])
        for field in ("scanned_bytes", "scanned_files", "skipped", "partial"):
            self.assertEqual(shown[field], found[field])

    def test_quoted_evidence_or_reading_lead(self):
        self.put("main.py", "phrase = 'exact phrase'\r\n" + "# unrelated\n" * 20)
        result = search('"exact phrase"', self.root, limit=1, budget=26)
        self.assertIn("exact phrase", result["results"][0]["source"])
        tiny = search('"exact phrase"', self.root, limit=1, budget=8)
        self.assertFalse(tiny["partial"])
        self.assertTrue(tiny["evidence_truncated"])
        self.assertEqual(tiny["reading_leads"][0]["path"], "main.py")
        self.assertEqual(tiny["results"], [])

    def test_json_limit_counts_encoding_overhead_and_newline(self):
        for i in range(8):
            self.put(f"æ{i}.py", "def retry():\n    return '" + "λ" * 100 + "'\n")
        stdout, payload = self.cli("retry", self.root, "--json", "--max-json-bytes", 700)
        self.assertLessEqual(len(stdout), 700)
        self.assertTrue(payload["output_truncated"])
        self.assertEqual(payload["excerpt_bytes"], sum(len(hit["source"].encode())
                                                     for hit in payload["results"]))
        _, listing = self.cli("files", self.root, "--json")
        self.assertEqual(len(listing["files"]), 8)
        self.assertFalse(listing["output_truncated"])

    def test_definition_rank_and_exact_nested_symbol(self):
        self.put("docs/how.md", "def issue_token\n" * 8)
        self.put("client.py", "def contact(): return issue_token()\n")
        self.put("server.py", "class Auth:\n    def issue_token(self):\n        return 'issued'\n")
        result = search("issue_token", self.root)
        self.assertEqual(result["results"][0]["path"], "server.py")
        self.assertEqual(result["results"][0]["start_line"], 2)

    def test_cache_keeps_locations_not_excerpts_and_preserves_partial_entries(self):
        self.put("a.py", "def retry():\n    return 'actual   exact   bytes'\n")
        self.put("b.py", "def retry_again(): pass\n")
        cache = Path(self.work.name) / "private" / "snap.db"
        _, normal = self.cli("retry", self.root, "--json", "--cache", cache)
        _, warm = self.cli("retry", self.root, "--json", "--cache", cache)
        self.assertEqual(normal["results"], warm["results"])
        _, partial = self.cli("retry", self.root, "--json", "--cache", cache, "--max-files", 1)
        self.assertTrue(partial["partial"])
        with closing(sqlite3.connect(cache)) as conn:
            rows = conn.execute("SELECT payload FROM cached ORDER BY path").fetchall()
        self.assertEqual(len(rows), 2)
        self.assertNotIn("actual   exact   bytes", rows[0][0])

    def test_c_and_go_definition_take_priority_over_call_sites(self):
        for extension, body, query in (
            ("c", "int read_next(int f) {\n    return f + 1;\n}\n", "read_next"),
            ("go", "func (r Reader) ReadNext() int {\n    return 3\n}\n", "ReadNext"),
        ):
            with self.subTest(extension=extension):
                self.put(f"caller.{extension}", f"// {query}\n" * 5)
                self.put(f"library.{extension}", "/* source */\n" + body)
                first = search(query, self.root)["results"][0]
                self.assertEqual(first["path"], f"library.{extension}")
                self.assertEqual(first["symbol"], query)
                self.assertEqual(first["start_line"], 2)

    def test_inflected_query_finds_retry_definition(self):
        self.put("transport.py", "def send_with_retry(): pass\n")
        result = search("Where are requests retried?", self.root)
        self.assertEqual(result["results"][0]["symbol"], "send_with_retry")

    def test_verbatim_lines_with_python_unicode_separators(self):
        self.put("unicode.py", "label = 'a\u2028b'\r\ndef process_entry():\r\n    return label")
        cache = Path(self.work.name) / "private" / "snap.db"
        _, unindexed = self.cli("process_entry", self.root, "--json")
        self.cli("process_entry", self.root, "--json", "--cache", cache)
        _, cached = self.cli("process_entry", self.root, "--json", "--cache", cache)
        self.assertEqual(unindexed["results"], cached["results"])
        first = cached["results"][0]
        self.assertEqual((first["start_line"], first["end_line"]), (2, 3))
        self.assertEqual(first["source"], "def process_entry():\r\n    return label")

    def test_strong_search_abstains_without_asserting_absence(self):
        self.put("router.py", "def route_request(request): pass\n")
        _, loose = self.cli("route request compress zstandard", self.root, "--json")
        self.assertTrue(loose["results"])
        _, strict = self.cli("route request compress zstandard", self.root, "--json", "--strong-only")
        self.assertEqual(strict["status"], "matches")  # Two of four terms are observable.
        _, abstained = self.cli("route encrypt zstandard payload keys", self.root, "--json", "--strong-only")
        self.assertEqual(abstained["status"], "no_strong_match")
        self.assertFalse(abstained["partial"])
        self.assertEqual(abstained["results"], [])

    def test_strong_search_keeps_incomplete_and_clipped_evidence_distinct(self):
        self.put("main.py", "def route_request():\n    return 'stable phrase'\n")
        _, small = self.cli('"stable phrase"', self.root, "--json", "--strong-only",
                            "--max-excerpt-bytes", "1")
        self.assertEqual(small["status"], "evidence_truncated")
        _, partial = self.cli("unseen", self.root, "--json", "--strong-only", "--max-file-bytes", "1")
        self.assertEqual(partial["status"], "partial")

    def test_strong_search_requires_concepts_in_the_visible_excerpt(self):
        self.put("main.py", "retry = 1\r\n# " + "x" * 80 + "\r\ndeadline = 2\r\n")
        query = "retry deadline"
        _, normal = self.cli(query, self.root, "--json", "--max-excerpt-bytes", 32)
        self.assertEqual(len(normal["results"]), 1)
        _, narrow = self.cli(query, self.root, "--strong-only", "--json", "--max-excerpt-bytes", 32)
        self.assertEqual(narrow["results"], [])
        self.assertEqual(narrow["status"], "evidence_truncated")
        self.assertEqual(narrow["reading_leads"][0]["path"], "main.py")
        _, wide = self.cli(query, self.root, "--strong-only", "--json", "--max-excerpt-bytes", 500)
        self.assertEqual(wide["status"], "matches")
        self.assertIn("retry", wide["results"][0]["source"])
        self.assertIn("deadline", wide["results"][0]["source"])

    def test_strong_search_can_use_spare_budget_for_verifiable_evidence(self):
        self.put("main.py", "retry = 1\n# " + "x" * 28 + "\ndeadline = 2\n")
        _, result = self.cli("retry deadline", self.root, "--strong-only", "--json", "--max-excerpt-bytes", 80)
        self.assertEqual(result["status"], "matches")
        self.assertIn("deadline", result["results"][0]["source"])
        self.assertEqual(result["reading_leads"], [])

    def test_strong_search_does_not_treat_inherited_chunk_labels_as_source(self):
        from grepcode.precision import evidence_gate
        from grepcode.search import pack_excerpts, split

        tokenize = search_tokenizer()
        body = "def process_entry():\n" + "    pass\n" * 50
        chunks = list(split("main.py", body, tokenize))
        trailing = chunks[-1]
        self.assertEqual(trailing.symbol, "process_entry")
        self.assertNotIn("process_entry", trailing.source)
        gate = evidence_gate("process_entry", {"process", "entry"}, (), (), literal=False, tokenize=tokenize)
        hits, _, leads, _ = pack_excerpts([(1, trailing, [])], 1, 4000, (), {"process", "entry"},
                                         "process_entry", gate)
        self.assertEqual(hits, [])
        self.assertEqual([lead["path"] for lead in leads], ["main.py"])

    def test_compact_window_prefers_direct_evidence_across_adjacent_lines(self):
        self.put("limits.py", "# attempts backoff retries\n" + "# " + "x" * 58 + "\n"
                  + "retry = job\r\ndeadline = cfg\r\n")
        _, output = self.cli("retry deadline response", self.root, "--json", "-k", "1",
                             "--max-excerpt-bytes", "32")
        first = output["results"][0]
        self.assertEqual((first["start_line"], first["end_line"]), (3, 4))
        self.assertEqual(first["source"], "retry = job\r\ndeadline = cfg\r\n")
        self.assertLessEqual(output["excerpt_bytes"], 32)

    def test_search_tokenizer_keeps_case_boundaries_and_bypasses_long_terms(self):
        normalize = search_tokenizer()
        long_word = "x" * 100
        token_list = list(normalize(f"HTTP2API retryJob {long_word} HTTP2API 123"))
        self.assertEqual(token_list, [
            "http2api", "http2", "api", "retryjob", "retry", "job",
            long_word, "http2api", "http2", "api", "123",
        ])

    def test_java_method_identifies_generic_and_annotated_definition(self):
        self.put("Calls.java", "class Calls {\n  Object lookup(Object row) {\n"
                 "    return getRecord(row);\n  }\n}\n")
        self.put("Records.java", "class Records {\n"
                 "  public static <T extends Record> @NullableResult List<T> getRecord(T row) {\n"
                 "    return newList(row);\n  }\n}\n")
        _, result = self.cli("getRecord", self.root, "--json")
        first = result["results"][0]
        self.assertEqual(first["path"], "Records.java")
        self.assertEqual(first["symbol"], "getRecord")
        self.assertEqual(first["start_line"], 2)

    def test_java_query_specific_definitions_stay_equal_with_cache(self):
        self.put("Lookup.java", "class Lookup {\n  Object directMatch() { return null; }\n}\n")
        self.put("lookup.py", "def directMatch(): return None\n")
        cache = Path(self.work.name) / "private" / "snap.db"
        _, irrelevant = self.cli("unrelated", self.root, "--json", "--cache", cache)
        self.assertEqual(irrelevant["cache"], {"hits": 0, "misses": 0})
        _, refreshed = self.cli("directMatch", self.root, "--json", "--cache", cache)
        self.assertEqual(refreshed["cache"], {"hits": 0, "misses": 2})
        _, warm = self.cli("directMatch", self.root, "--json", "--cache", cache)
        self.assertEqual(warm["cache"], {"hits": 2, "misses": 0})
        self.assertEqual(refreshed["results"], search("directMatch", self.root)["results"])

    def test_budget_reclaims_unused_share_for_wide_utf8_line(self):
        expected = 'value = "rare phrase ' + "λ" * 90 + '"\r\n'
        self.put("wide.py", expected)
        _, result = self.cli('"rare phrase"', self.root, "--json",
                             "--max-excerpt-bytes", "240", "--strong-only")
        self.assertEqual(result["status"], "matches")
        self.assertEqual(result["results"][0]["source"], expected)
        self.assertEqual(result["excerpt_bytes"], len(expected.encode()))
        self.assertEqual(result["reading_leads"], [])

    def test_budget_recovers_two_files_without_removing_a_short_match(self):
        self.put("z_short.py", 'topic = "priority lane"\n')
        for path in ("a_wide.py", "b_wide.py"):
            self.put(path, 'topic = "priority lane ' + "x" * 70 + '"\n')
        _, result = self.cli('"priority lane"', self.root, "--json", "--max-excerpt-bytes", 230)
        self.assertEqual({hit["path"] for hit in result["results"]},
                         {"a_wide.py", "b_wide.py", "z_short.py"})
        self.assertLessEqual(result["excerpt_bytes"], 230)
        self.assertFalse(result["evidence_truncated"])

    def test_budget_keeps_lead_when_whole_cap_is_too_small(self):
        self.put("wide.py", 'topic = "priority lane ' + "x" * 100 + '"\n')
        _, result = self.cli('"priority lane"', self.root, "--json", "--max-excerpt-bytes", 100)
        self.assertEqual(result["results"], [])
        self.assertTrue(result["evidence_truncated"])
        self.assertEqual(result["reading_leads"][0]["path"], "wide.py")

    def test_budget_keeps_all_quoted_phrases_in_rescued_excerpt(self):
        expected = 'tokens = "first phrase"\n' + '# ' + 'y' * 40 + '\n' + 'other = "last phrase"\n'
        self.put("lines.py", "# unrelated comment\n" + expected + "# extra context\n")
        _, result = self.cli('"first phrase" "last phrase"', self.root, "--json",
                             "--max-excerpt-bytes", 120)
        first = result["results"][0]
        self.assertEqual((first["start_line"], first["end_line"]), (2, 4))
        self.assertEqual(first["source"], expected)

    def test_query_cache_reuses_current_rows_across_queries_and_drops_stale_rows(self):
        self.put("a.py", "def retry_queue(): pass\n")
        self.put("b.py", "def dashboard(): pass\n")
        cache = Path(self.work.name) / "private" / "snap.db"
        for query, expected in (("retry", (0, 1)), ("dashboard", (0, 1)),
                                ("retry", (1, 0)), ("dashboard", (1, 0))):
            _, current = self.cli(query, self.root, "--json", "--cache", cache)
            self.assertEqual(current["cache"], dict(zip(("hits", "misses"), expected)))
            self.assertEqual(current["results"], search(query, self.root)["results"])
        self.put("a.py", "def other_queue(): pass\n")
        self.cli("dashboard", self.root, "--json", "--cache", cache)
        with closing(sqlite3.connect(cache)) as db:
            self.assertEqual(db.execute("SELECT path FROM cached ORDER BY path").fetchall(), [("b.py",)])
        _, edited = self.cli("other_queue", self.root, "--json", "--cache", cache)
        self.assertEqual(edited["results"], search("other_queue", self.root)["results"])

    def test_query_cache_keeps_unicode_quoted_literal_and_filename_scores(self):
        self.put("request_retries.py", "value = 12\n")
        self.put("unicode.py", "def café():\n    return 'rare phrase'\n")
        cache = Path(self.work.name) / "private" / "snap.db"
        for query, flags in (("retry", ()), ("café", ()), ('"rare phrase"', ()),
                             ("value", ("--literal",))):
            _, plain = self.cli(query, self.root, "--json", *flags)
            for _ in range(2):
                _, cached = self.cli(query, self.root, "--json", "--cache", cache, *flags)
                self.assertEqual(plain["results"], cached["results"])

    def test_prefilter_keeps_identifier_and_cache_parity(self):
        self.put("functional.py", "def unrelated(): pass\n")
        self.put("http.py", "def HTTPConnection(): return 1\n")
        cache = Path(self.work.name) / "private" / "snap.db"
        _, regular = self.cli("connection", self.root, "--json")
        _, cached = self.cli("connection", self.root, "--json", "--cache", cache)
        self.assertEqual(regular["results"], cached["results"])
        self.assertEqual(regular["results"][0]["path"], "http.py")


if __name__ == "__main__":
    unittest.main()
