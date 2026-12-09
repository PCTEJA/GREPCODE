from contextlib import redirect_stderr, redirect_stdout
import io
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event
import unittest
from unittest.mock import MagicMock, patch

from grepcode import online
from grepcode.cli import main


TEST_KEY = "-".join(("fake", "test", "value"))
SENSITIVE_FIXTURE = "-".join(("synthetic", "fixture", "only"))
OTHER_FIXTURE = "-".join(("private", "query", "example"))


def mock_vectors(*scores):
    def vector(a, b):
        return [a, b] + [0] * (online.DIMENSIONS - 2)
    return {"data": [
        {"index": index, "embedding": vector(*pair)}
        for index, pair in reversed(list(enumerate(((1, 0), *scores))))
    ]}


class OnlineTests(unittest.TestCase):
    def setUp(self):
        work = TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.root = Path(work.name)
        for name, source in {
            "a.py": "def retry_request():\n    return 'retry request'\n",
            "b.py": "def retry_request():\n    return 'retry other request'\n",
            "hidden.py": "def retry_request():\n    return 'NOT_APPROVED'\n",
            "credential.py": f"def retry_request():\n    password = {SENSITIVE_FIXTURE!r}\n    return password\n",
        }.items():
            (self.root / name).write_bytes(source.encode())
        self.policy = self.root / "policy.json"
        self.policy.write_text('{"version":1,"deny":["hidden.py"],"allow_online":true}')

    def cli(self, *args, query="retry_request", env=None, policy=True):
        stdout, stderr = io.StringIO(), io.StringIO()
        flags = ["--policy", str(self.policy)] if policy else []
        with redirect_stdout(stdout), redirect_stderr(stderr), patch.dict(
                "os.environ", {"OPENROUTER_API_KEY": ""} if env is None else env):
            code = main([query, str(self.root), "--json", *flags, *args])
        return code, stdout.getvalue(), stderr.getvalue()

    def test_offline_unchanged_even_with_env_key(self):
        with patch.object(online, "request_vectors") as request:
            _, offline, _ = self.cli()
            _, with_key, _ = self.cli(env={"OPENROUTER_API_KEY": TEST_KEY})
            request.assert_not_called()
        self.assertEqual(offline, with_key)
        self.assertNotIn("online", json.loads(offline))

    def test_online_can_promote_outside_top_one_and_never_sends_metadata(self):
        with patch.object(online, "request_vectors", return_value=mock_vectors((0, 1), (1, 0))) as request:
            code, output, stderr = self.cli("--online", "-k", "1", "--strong-only", "--audit",
                                            env={"OPENROUTER_API_KEY": TEST_KEY})
        request.assert_called_once()
        body, key, timeout = request.call_args.args
        inputs = json.loads(body)["input"]
        self.assertEqual((code, key, timeout, inputs[0]), (0, TEST_KEY, 1.2, "retry_request"))
        self.assertEqual(len(inputs), 3)
        for fragment in ["NOT_APPROVED", SENSITIVE_FIXTURE, "a.py", "b.py", TEST_KEY, str(self.root)]:
            self.assertNotIn(fragment, body.decode() + stderr)
        payload = json.loads(output)
        self.assertEqual(payload["online"]["status"], "reranked")
        self.assertEqual(payload["online"]["request_bytes"], len(body))
        self.assertEqual(payload["results"][0]["path"], "b.py")
        self.assertEqual(payload["results"][0]["source"], (self.root / "b.py").read_text())
        self.assertEqual(payload["status"], "matches")

    def test_missing_key_and_provider_error_keep_same_results(self):
        _, base, _ = self.cli()
        with patch.object(online, "request_vectors", side_effect=OSError("private error")) as request:
            _, fallback, no_key_error = self.cli("--online")
            request.assert_not_called()
            _, failed, failed_error = self.cli("--online", env={"OPENROUTER_API_KEY": TEST_KEY})
            request.assert_called_once()
        for output, error, status in [(fallback, no_key_error, "missing_key"),
                                       (failed, failed_error, "provider_unavailable")]:
            payload = json.loads(output)
            self.assertEqual(payload.pop("online")["status"], status)
            self.assertEqual(payload, json.loads(base))
            self.assertNotIn("private error", error)

    def test_private_query_and_partial_scan_make_no_request(self):
        with patch.object(online, "request_vectors") as request:
            _, redacted, _ = self.cli("--online", query=f"password={OTHER_FIXTURE!r}",
                                      env={"OPENROUTER_API_KEY": TEST_KEY})
            code, partial, _ = self.cli("--online", "--max-files", "1", "--require-complete",
                                        env={"OPENROUTER_API_KEY": TEST_KEY})
        request.assert_not_called()
        self.assertEqual(json.loads(redacted)["online"]["status"], "query_not_sent")
        self.assertEqual(json.loads(partial)["online"]["status"], "partial_scan")
        self.assertEqual(code, 3)

    def test_policy_denies_by_default(self):
        self.policy.write_text('{"version":1}')
        with patch.object(online, "request_vectors") as request:
            code, stdout, stderr = self.cli("--online", env={"OPENROUTER_API_KEY": TEST_KEY})
        request.assert_not_called()
        self.assertEqual(code, 2)
        self.assertIn("does not permit online reranking", stderr)
        self.assertFalse(stdout)

    def test_timeout_returns_without_waiting_for_provider(self):
        release = Event()

        def blocked(*args):
            self.assertTrue(release.wait(5))
            return mock_vectors((0, 1), (1, 0))

        with patch.object(online, "request_vectors", side_effect=blocked):
            try:
                _, output, _ = self.cli("--online", "--online-timeout-ms", "30",
                                        env={"OPENROUTER_API_KEY": TEST_KEY})
                self.assertEqual(json.loads(output)["online"]["status"], "timeout")
            finally:
                release.set()

    def test_output_cap_and_utf8_excerpt_budget(self):
        _, output, _ = self.cli("--online", "--max-json-bytes", "680", "--max-excerpt-bytes", "128")
        payload = json.loads(output)
        self.assertLessEqual(len(output.replace("\n", os.linesep).encode()), 680)
        self.assertEqual(payload["excerpt_bytes"], sum(len(r["source"].encode()) for r in payload["results"]))
        self.assertLessEqual(payload["excerpt_bytes"], 128)

    def test_malformed_embeddings_rejected(self):
        for index, vector in [(True, [1] * online.DIMENSIONS),
                              (0, [float("nan")] * online.DIMENSIONS),
                              (0, [0] * online.DIMENSIONS), (0, [1])]:
            with self.subTest(index=index, size=len(vector)), self.assertRaises(ValueError):
                online.unit_vectors({"data": [{"index": index, "embedding": vector}]}, 1)
        duplicate = mock_vectors((0, 1))
        duplicate["data"][0]["index"] = 0
        with self.assertRaises(ValueError):
            online.unit_vectors(duplicate, 2)

    def test_request_contract_uses_fixed_https_endpoint_and_does_not_follow_redirect(self):
        response = MagicMock(status=302)
        with patch.object(online, "HTTPSConnection") as connect:
            conn = connect.return_value.__enter__.return_value
            conn.getresponse.return_value = response
            with self.assertRaises(ValueError):
                online.request_vectors(b"sample", "test-key", 0.5)
            connect.assert_called_once_with("openrouter.ai", timeout=0.5)
            conn.request.assert_called_once_with(
                "POST", "/api/v1/embeddings", body=b"sample",
                headers={"Authorization": "Bearer test-key", "Content-Type": "application/json",
                         "Accept": "application/json"},
            )
            response.read.assert_not_called()
