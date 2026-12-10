# GREPCODE · Team Pilot

**Search code by what it does. Keep the source on your machine.**

GREPCODE is a local-first CLI inspired by [Jevgrep](https://github.com/dzhng/jevgrep). Ask about a behavior and get ranked file locations and exact source excerpts instead of a generated explanation. It needs no API key, model download, internet connection, or persistent index by default. The search engine uses only Python 3.10+; Git is optional for repository ignore handling.

## Quickstart

From this directory:

```sh
python3 -m grepcode "Where are provider request retries and backoff handled?" ./your-repo --kind code
python3 -m grepcode "Where are configuration settings loaded?" ./your-repo --json -k 4
python3 -m grepcode '"exact phrase"' ./your-repo --max-excerpt-bytes 1200
```

On Windows, replace `python3` with `py -3`. To install the `grepcode` command in a Python environment, run `python -m pip install .`. Installation may fetch build tooling; running from source does not. It is distributed here as source, not published to a package registry.

## What it does differently

| | Jevgrep | GREPCODE |
|---|---|---|
| Relevance | Jev model via a configured provider | Local keyword statistics, identifier splitting, and a small dictionary of related terms |
| Source handling | Selected source sent to the configured service | No network by default; explicit `--online` sends bounded data |
| Evidence | Precise source chunks and richer parsing across languages | Exact excerpts, line ranges, matched terms, and machine-readable JSON |
| Best use | Broader meaning-based discovery when provider use is acceptable | A private first pass with no account or setup |

GREPCODE is independent, not a drop-in fork. It does not implement Jevgrep's broad model-based candidate discovery or full multi-language parsing. Python has AST-aware declaration boundaries, including methods. Exact Java identifier queries also look for a matching method declaration, including common annotations and generic return types. This is bounded pattern matching, not a Java parser; other results use simple declaration detection and text windows. No embeddings or LLM are involved in default search. See [online reranking](ONLINE.md) for the opt-in embedding shortlist. Unknown paraphrases can miss; if you know the exact symbol, ordinary `rg` is often the better tool.

## Output and scope

- `--json` returns a versioned object. Each result includes a relative path, 1-based inclusive line range, a symbol when known, matched terms and original excerpt text. A result is a reading lead, not proof of runtime behavior.
- `--kind code` excludes Markdown, `--kind docs` searches Markdown, and `--kind all` does both. Only the supported text suffixes and build filenames in the source are eligible.
- `grepcode files ROOT --json` lists files that pass the same scope, read, and exclusion checks as search. It reads bounded source bytes to check eligibility but returns no excerpts. Use `grepcode search files ROOT` to search for the word “files” rather than run inventory.
- `--max-excerpt-bytes` caps source bytes. Results are one excerpt per file. GREPCODE first shares the byte budget across the requested results, then uses leftover bytes to fill empty slots without removing excerpts that already fit. Quoted phrases must be visible in the excerpt; if the budget cannot fit them, `reading_leads` can contain a location without source and `evidence_truncated` is set.
- `--max-json-bytes N` (minimum 512) caps the serialized JSON response including its newline, preserving valid JSON. It removes whole entries and sets `output_truncated`; an output cap is independent of scan completeness. The default does not apply an additional JSON payload cap.
- `--max-files`, `--max-read-bytes`, and `--max-file-bytes` bound scanning. JSON exposes `partial` and skip counts. A partial result or no match is not proof of absence.
- With Git, tracked files plus non-ignored untracked files are candidates. Outside Git, a local directory walk applies built-in exclusions and does not interpret ignore files. Hidden files, common dependency/build directories, symlinks, common credential paths, selected obvious credential patterns, and binary data are skipped. Those filters are not a complete secret detector or a sandbox: use a repository you trust and review excerpts before feeding them to any external agent.

### Optional Python related lines

```sh
python -m grepcode "How is compressed data made safe for URLs?" ./your-repo --related --json
```

`--related` follows a visible direct Python call through an explicit module-level `from … import …` to a unique, in-scope top-level declaration. It returns its exact source line and the original call site's path and line. This is static navigation for relative imports and standard root/`src` layouts, not a runtime call graph. Unresolved, ambiguous, shadowed, dynamic, and malformed cases can be omitted. This option does not broaden scanning or add a network request.

Ranked results keep their order and excerpts. Related lines use only spare source bytes (up to four lines, each no more than 256 bytes, from the first five ranked excerpts). In JSON the separate `related` array appears only when requested and its source counts toward `excerpt_bytes`. The JSON cap drops a related line if its call site did not fit. When combined with `--online`, these extra lines are still produced locally, after remote reranking.

On nine author-labeled questions across three pinned Python codebases, both the call and declaration were visible on **2 → 4 of 9** at 640 source bytes and **3 → 5 of 9** at 4,000 bytes. Ranked excerpts were unchanged in all 18 pairs. Median paired CLI overhead was about 27–29 ms on one Linux host; this small probe is not a general recall estimate or a Jevgrep comparison. [Frozen questions](../benchmarks/python-related.json) · [Raw results](../benchmarks/python-related-results.json) · [Reproduce](../benchmarks/python_related.py).

## Team controls

```sh
python3 -m grepcode "Where do failed requests retry?" ./your-repo \
  --policy /path/to/approved-policy.json --json --audit --require-complete
```

The [example policy](team-policy.example.json) uses `allow` and `deny` glob lists matching complete relative paths with forward slashes. Globs use Python `fnmatchcase` (including that `*` may match across slashes). Deny wins and CLI flags can tighten limits but cannot raise policy limits. Malformed or unknown policy fields fail closed. Policies are never auto-loaded from a searched repo.

`--audit` writes a JSON event to **stderr** without the query, repository path, filenames, source, or credentials. Result JSON still contains source. Route the streams separately. `--require-complete` returns exit 3 for a partial search even if it found results. Exit 2 indicates invalid input or an operational error. A complete result only covers files eligible under the chosen scope.

Add `--strong-only` for a more conservative search. It checks for an exact definition, an explicit quoted phrase, or multiple distinct query concepts in the returned excerpt. A chunk that qualifies but cannot supply a qualifying excerpt within the budget may be listed only as a reading lead. Path matches alone do not count toward the gate. Machine clients can distinguish `no_strong_match`, `partial`, `evidence_truncated`, and `matches` via `status`; use the separate `output_truncated` flag when applying a JSON cap. A no-strong-match response is not evidence that the implementation doesn't exist. Retry without the flag to see weaker candidates.

### Optional cache

```sh
python3 -m grepcode "Where do failed requests retry?" ./your-repo \
  --cache "$HOME/.grepcode-private/repo.sqlite3" --json
```

Searches gradually fill a local SQLite snapshot cache. Every invocation rechecks eligibility and hashes current file content, so same-size edits with unchanged timestamps invalidate old excerpts. Default hybrid searches skip cache parsing for files and chunks that cannot match the query. Counts under `cache` refer to lookups attempted for the active query, not the number of files scanned. Changed or out-of-scope rows are pruned after a complete scan only. The database is bound to one resolved root, policy fingerprint and search kind; use a new cache path when changing them. A supplied policy disables caching unless `allow_cache` is true.

New caches retain file names, terms, symbols, hashes and line ranges, but **do not store verbatim excerpts**. Excerpts are reconstructed from current source after digest verification. Search terms can still reveal proprietary information. A v0.2 cache used a different format and may still contain old plaintext snippets: choose a new cache path rather than opening it with this version, and handle the old file under your retention policy. Use a dedicated private non-synced directory, mode 0700 on POSIX, or a profile directory protected by your Windows ACL. Do not commit or share it. Keep caching off where retention is not approved. The CLI is not a security boundary against a malicious local user or a filesystem adversary.

See [Team pilot and release gates](TEAM-PILOT.md) for rollout, benchmarking and positioning. This is not an enterprise SaaS; there is no SSO, RBAC, encryption at rest,. Online mode is disabled by default and denied by supplied policies unless explicitly allowed.

## Verification

```sh
python3 -m unittest discover -s tests -v
python3 benchmarks/run.py /path/to/jevgrep-checkout
python3 benchmarks/team.py /path/to/jevgrep-checkout /path/to/click-checkout
```

### v0.2.0 paired CLI results

| Public checkout | Paired searches | Uncached p50 / p95 | Warm p50 / p95 | Expected file, top 1 / top 5 |
|---|---:|---:|---:|---:|
| Jevgrep | 30 | 247.3 / 325.2 ms | 119.7 / 174.5 ms | 2/10 / 9/10 |
| Click | 24 | 429.8 / 571.7 ms | 153.2 / 186.6 ms | 3/8 / 8/8 |

All **54 pairs** returned identical ranked evidence with and without the cache, including the excerpts, line numbers, and scores. Cold cache builds took **265.2 ms** and **412.1 ms** respectively on this Linux host. Each timing includes Python CLI startup; the same on-disk cache was reused across queries, and the OS page cache was not flushed. The 18 questions are handwritten, with one expected path each. This is a repeat-search speed measurement against uncached GREPCODE, not a search-quality or performance win over hosted Jev. See [raw paired data](../benchmarks/team-results.json) and [the harness with pinned clean commits](../benchmarks/team.py).

### v0.1.0 historical baseline

| v0.1.0 historical result: pinned Jevgrep checkout | Top-1 | Top-5 | Median CLI time |
|---|---:|---:|---:|
| GREPCODE lexical-only | 2/10 | 7/10 | 328 ms |
| GREPCODE default local hybrid | 2/10 | 9/10 | 325 ms |

Times include process startup on one Linux cloud computer; the small difference is not evidence of speedup. Expected paths were assigned manually for ten questions on one repository, with no independent holdout. Both modes still missed the cache question and frequently did not return the expected file first. This compares **two GREPCODE modes**, not GREPCODE against Jevgrep's model-powered search. Query list, raw timings and ranked files are under [benchmarks](../benchmarks/).

Upstream checkout: `52a499c628ca64a159f7b6166c52fcfa51e9e1ec`. Published Jevgrep CLI v0.8.5 was installed separately and its local `jg files` command ran against that checkout (223 eligible files, no provider requests). A behavior-search attempt stopped at provider authentication; no key was available and no comparison against the remote model ran.

## Credits

Inspired by David Zhang's MIT-licensed Jevgrep. This is a separate Python implementation; the upstream checkout and npm package are not redistributed.
