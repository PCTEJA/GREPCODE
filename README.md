<div align="center">
  <img src="assets/grepcode-hero.webp" alt="A search beam isolates matching lines across layers of source code." width="840">
  <h1>GREPCODE</h1>
  <p><strong>Ask what the code does. Get the lines that show it.</strong></p>
  <p>Local-first code search with optional online reranking.</p>
  <p>
    <a href="https://github.com/PCTEJA/GREPCODE/actions/workflows/ci.yml"><img alt="CLI tests" src="https://github.com/PCTEJA/GREPCODE/actions/workflows/ci.yml/badge.svg"></a>
    <a href="https://www.python.org/downloads/"><img alt="Python 3.10+" src="https://img.shields.io/badge/python-3.10%2B-6ab0ff?style=flat-square"></a>
    <a href="LICENSE"><img alt="MIT license" src="https://img.shields.io/badge/license-MIT-71e4bd?style=flat-square"></a>
  </p>
  <p><a href="#quickstart">Quickstart</a> · <a href="#optional-online-reranking">Online mode</a> · <a href="#benchmarks">Benchmarks</a> · <a href="docs/COMPARISON.md">Jevgrep comparison</a> · <a href="#team-pilot">Team pilot</a> · <a href="docs/REFERENCE.md">CLI reference</a></p>
</div>

---

You know the behavior you’re looking for. You don’t know the function name. GREPCODE turns a question into a shortlist of files, with exact line numbers and source excerpts you can verify yourself.

It ranks files using source terms, paths, definitions, and a small dictionary of related terms. **By default: no model download, API key, or source upload.** Use `rg` for a symbol you already know; try GREPCODE when you only know what the code should do.

## Quickstart

Requires **Python 3.10+**. Git is optional for searching Git repositories and is used to clone the source below.

```sh
git clone https://github.com/PCTEJA/GREPCODE.git
cd GREPCODE
python3 -m grepcode "Where are request retries handled?" examples/retry-demo --kind code -k 1
```

On Windows, use `py -3` instead of `python3`. To install the `grepcode` command, run `python -m pip install .` in a Python environment. Running from source needs no dependency download.

<details>
<summary>See the result from the example above</summary>

```text
transport.py:1-7 [attempt, attempts, retry]
      1 def send_with_retry(send, attempts=3):
      2     for attempt in range(attempts):
      3         try:
      4             return send()
      5         except TimeoutError:
      6             if attempt == attempts - 1:
      7                 raise
```

</details>

Point it at your own checkout and add `--json` when another tool needs to consume the results.

```sh
python3 -m grepcode files ./your-repo --kind code --json
python3 -m grepcode "Where are requests retried?" ./your-repo --json --max-json-bytes 8192
```

Use `--strong-only` when a weak guess is worse than no result. Leave it off for discovery. The inventory runs the same scope and readability checks as search. In JSON, an incomplete scan, a matching excerpt that did not fit, and a clipped response are reported separately.

Use `--related` to follow visible Python calls to exact local declaration lines, without changing the ranked results or raising the byte cap. [Scope and measured results](docs/REFERENCE.md#optional-python-related-lines).

## Optional online reranking

On public or approved code, `--online` makes one bounded OpenRouter request to rerank a local shortlist. Exact source lines still come from your checkout. If the provider is unavailable, GREPCODE keeps its offline results.

```sh
python3 -m grepcode "Where are request retries handled?" ./public-repo --online --json
```

This sends the query and selected excerpts to the provider and requires `OPENROUTER_API_KEY`. Skip the flag to keep everything local. [Setup, data sharing, and benchmark instructions](docs/ONLINE.md).

## Team pilot

| Control | What you get |
| :--- | :--- |
| **Search scope** | An explicit [policy file](docs/team-policy.example.json) can allow or deny paths and cap scanning and output. CLI flags can tighten those caps, not override them. |
| **Audit events** | `--audit` writes counts, timing, and a policy fingerprint to stderr. It leaves out the query, repository path, filenames, source text, and credentials. The results stream can contain source. |
| **Repeat searches** | An opt-in local SQLite cache reuses parsing work after checking each current file’s content. It retains sensitive search terms and locations but not verbatim excerpt payloads, and stays off by default. |
| **CI behavior** | `--require-complete` returns exit code 3 if a search is partial, even when it found results. |

This is a **single-user CLI ready to pilot**, not a managed enterprise service. It ships no SSO, RBAC, or cache encryption. A supplied team policy denies online mode by default. Read the [rollout guide](docs/TEAM-PILOT.md) before enabling caching on work code.

## Benchmarks

See the [Jevgrep comparison and reproducible runner](docs/COMPARISON.md) for what has and has not been measured. The query-aware cache reduced median warm-search latency from **136 ms to 123 ms** in 84 local pairs against previous GREPCODE, with identical ranked evidence. That is not a speed claim against hosted Jevgrep.

See the [offline retrieval scorecard](docs/OFFLINE-RETRIEVAL.md) for the latest comparison with GREPCODE v0.2. The cache chart below is historical v0.2 evidence.

<img src="assets/repeat-search.svg" alt="Median repeat-search latency: Jevgrep checkout, 247.3 ms uncached versus 119.7 ms warm; Click checkout, 429.8 ms uncached versus 153.2 ms warm." width="840">

**All 54 paired searches returned identical ranked files, line numbers, excerpts, and scores** with and without caching. The chart includes CLI startup on one Linux host. This compares two GREPCODE runs, not GREPCODE versus the hosted Jev model.

| Public checkout | Paired runs | Uncached p95 | Warm p95 | Expected file in top 5 |
| :--- | ---: | ---: | ---: | ---: |
| Jevgrep | 30 | 325.2 ms | 174.5 ms | 9 of 10 questions |
| Click | 24 | 571.7 ms | 186.6 ms | 8 of 8 questions |

The expected file ranked first in only 5 of 18 questions across both repos. Treat results as leads, not conclusions. [Pinned benchmark harness](benchmarks/team.py) · [Raw paired data](benchmarks/team-results.json) · [Methodology](docs/REFERENCE.md#verification)

## Upstream credit

GREPCODE is independently implemented and inspired by [David Zhang’s Jevgrep](https://github.com/dzhng/jevgrep). Jevgrep uses a provider-backed model to judge relevance; GREPCODE can run without a provider and can optionally rerank a bounded local shortlist. It isn’t a drop-in fork or a claim of higher retrieval quality.

[MIT license](LICENSE) · [Run the tests](docs/REFERENCE.md#verification)
