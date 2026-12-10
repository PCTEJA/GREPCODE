<div align="center">
  <img src="assets/grepcode-hero.webp" alt="GREPCODE wordmark beside a mint-green magnifying glass over source lines" width="840">
  <h1>GREPCODE</h1>
  <p><strong>Ask what the code does. Get the lines that show it.</strong></p>
  <p>Open-source code search for your terminal. Offline by default.</p>
  <p>
    <a href="https://github.com/PCTEJA/GREPCODE/actions/workflows/ci.yml?query=branch%3Amain"><img alt="Main branch CLI checks" src="https://github.com/PCTEJA/GREPCODE/actions/workflows/ci.yml/badge.svg?branch=main"></a>
    <a href="https://www.python.org/downloads/"><img alt="Python 3.10+" src="https://img.shields.io/badge/python-3.10%2B-177667?style=flat-square"></a>
    <a href="LICENSE"><img alt="MIT license" src="https://img.shields.io/badge/license-MIT-177667?style=flat-square"></a>
  </p>
  <p><a href="#try-it">Try it</a> · <a href="#benchmarks">Benchmarks</a> · <a href="docs/COMPARISON.md">Jevgrep comparison</a> · <a href="docs/REFERENCE.md">CLI reference</a></p>
</div>

You know what the code does. You just don’t know what it’s called. Ask a question and get a shortlist of files with exact line numbers and source excerpts. No model download, API key, or source upload in the default mode.

## Try it

Clone and run from source with **Python 3.10+** on Linux, macOS, or Windows. There are no runtime dependencies to install.

```sh
git clone https://github.com/PCTEJA/GREPCODE.git
cd GREPCODE
python -m grepcode "Where are request retries handled?" examples/retry-demo --kind code -k 1
```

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

Now replace `examples/retry-demo` with any local checkout. Use `python3` on systems where `python` isn’t available, or `py -3` on Windows. To install the `grepcode` command, run `python -m pip install .` in a virtual environment.

## Pick the right search

| Need | Use |
| :--- | :--- |
| Find a known symbol or exact string | Start with `rg`, or use GREPCODE’s quoted search for context. |
| Find a behavior without the symbol name | Ask in plain language. GREPCODE ranks by local source terms, identifiers, paths, and related words. |
| Skip weak excerpts | Use `--strong-only`. When supporting lines won’t fit, GREPCODE can give a reading lead instead of presenting a weaker excerpt as a strong hit. |
| Follow a Python call to its declaration | Use `--related` for exact, locally resolved lines from supported imports. |
| Feed results into another tool | Add `--json --max-json-bytes 8192` for bounded, structured output with separate scan and output truncation indicators. |

### Optional online reranking

On public or approved code, add `--online` to send the query and a bounded shortlist of source excerpts to OpenRouter for reranking. The returned source still comes from your checkout. The command falls back to local results when the provider is unavailable. Set `OPENROUTER_API_KEY` in your own shell and read the [data-sharing and setup guide](docs/ONLINE.md) before enabling it. No online flag means no provider calls.

### Team pilot

Use a [team policy file](docs/team-policy.example.json) to restrict paths, scan size, and output. CLI flags can tighten those limits. `--audit` writes timing and counts to stderr without query or source text; result output can contain source. The local SQLite cache is opt-in and retains search terms and locations, not verbatim excerpts. A supplied policy denies online mode by default. This is a team-pilot CLI, not a managed service with SSO, RBAC, or cache encryption. [Rollout guide](docs/TEAM-PILOT.md)

## Benchmarks

| Metric | Previous GREPCODE | Query-aware cache build |
| :--- | ---: | ---: |
| Warm search, median | 136 ms | **123 ms** |
| Warm search, p95 | 233 ms | **204 ms** |

Measured across **84 paired CLI searches** on four pinned public repositories on one Linux host, including startup. Ranked files and excerpts matched in every pair. The gain was not uniform across repositories. [Method, raw results, and comparison runner](docs/COMPARISON.md) · [Offline retrieval scorecard](docs/OFFLINE-RETRIEVAL.md)

GREPCODE is independently implemented and inspired by [Jevgrep](https://github.com/dzhng/jevgrep). The main difference is the default: GREPCODE searches locally without a provider; Jevgrep’s relevance search uses a configured provider. Hosted head-to-head quality and latency haven’t been measured.

## Give it a hard query

Try GREPCODE on a public repo you know. If it misses, [open an issue](https://github.com/PCTEJA/GREPCODE/issues/new) with the query, commit, and expected file and lines. A reproducible miss makes a better benchmark.

[MIT license](LICENSE) · [Run the tests](docs/REFERENCE.md#verification)
