<p align="center"><img src="assets/grepcode-wordmark.svg" alt="GREPCODE" width="270"></p>

<p align="center">
  <a href="https://github.com/PCTEJA/GREPCODE/actions/workflows/ci.yml?query=branch%3Amain"><img alt="Main branch CLI checks" src="https://github.com/PCTEJA/GREPCODE/actions/workflows/ci.yml/badge.svg?branch=main"></a>
  <a href="https://www.python.org/downloads/"><img alt="Python 3.10+" src="https://img.shields.io/badge/Python-3.10%2B-177667?style=flat-square"></a>
  <a href="LICENSE"><img alt="MIT license" src="https://img.shields.io/badge/License-MIT-177667?style=flat-square"></a>
</p>

**GREPCODE is offline-first code search for your terminal. Ask what the code does and get exact file and line excerpts.** No API key, model download, or source upload in the default mode.

[Quickstart](#quickstart) · [Search modes](#search-modes) · [Online reranking](#optional-online-reranking) · [Team controls](#team-controls) · [Benchmarks](#benchmarks-and-jevgrep-comparison)

## Quickstart

Requires **Python 3.10+**. Run from source on Linux, macOS, or Windows. There are no runtime packages to install.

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

Replace `examples/retry-demo` with your own checkout. Use `python3` or Windows `py -3` if `python` isn't available. To install the `grepcode` command rather than using `python -m grepcode`, run `python -m pip install .` in a virtual environment.

## How it works

GREPCODE scans eligible text files without importing or running repository code. It ranks chunks using source terms, identifiers, paths, and a small built-in dictionary of related terms. It then returns selected lines from the checkout with their file and line numbers. An excerpt is evidence of what a file says, not proof of what happens at runtime.

Use GREPCODE when you know the behavior but not the symbol name. If you already know the exact string or regular expression, start with `rg`. GREPCODE has no model or embeddings in its default mode, so a query with little overlap with the source can miss the answer.

## Search modes

| Goal | Use |
| --- | --- |
| Find code by behavior | Describe what happens, then add `--kind code` to exclude Markdown. |
| Find an exact phrase | Put double quotes around the phrase inside the query. `--literal` disables synonym expansion and symbol boosts. |
| Prefer no answer to weak evidence | Use `--strong-only`. If supporting source cannot fit, you may get a reading lead instead of an excerpt. |
| Follow a Python call | Use `--related` to show a matching declaration for supported explicit imports. |
| See what can be searched | Run `files ROOT --json` to inventory eligible files without returning source excerpts. |

```sh
python -m grepcode "Where are configuration settings loaded?" ./your-repo --kind code -k 4
python -m grepcode '"request timeout"' ./your-repo --literal --max-excerpt-bytes 1200
python -m grepcode "How is compressed data made safe for URLs?" ./your-repo --related --json
python -m grepcode files ./your-repo --kind code --json
```

`--related` is static navigation, not a runtime call graph. It only follows visible direct calls through supported Python imports to unique, in-scope declarations and uses leftover excerpt bytes. It can omit ambiguous, dynamic, or out-of-scope calls.

### JSON output and budgets

For scripts and coding tools, use the versioned JSON response. Each hit includes a relative path, a 1-based inclusive line range, matched terms, and original excerpt text. The symbol is included when known.

```sh
python -m grepcode "Where are requests retried?" ./your-repo --json --max-json-bytes 8192
```

- `--max-excerpt-bytes` controls source bytes. `evidence_truncated` can indicate a match was reduced to a reading lead.
- `--max-json-bytes` limits the serialized response, including its newline. GREPCODE removes whole entries and sets `output_truncated`; the response remains valid JSON.
- `--max-files`, `--max-read-bytes`, and `--max-file-bytes` bound scanning. Inspect `partial` and the skip counts before treating an empty result as meaningful. `--require-complete` exits with code 3 for a partial scan; it does not guarantee that the output contains every match.

See the [CLI reference](docs/REFERENCE.md#output-and-scope) for result fields and scope rules.

## Optional online reranking

Use offline mode for source that cannot leave your machine. For public or explicitly approved code, set `OPENROUTER_API_KEY` in your shell and opt in:

```sh
python -m grepcode "Where are failed requests retried?" ./public-repo --online --json
```

GREPCODE sends the query and up to eight bounded excerpts in one OpenRouter embeddings request. It uses the returned vectors to reorder local candidates; the provider does not supply code or discover new files. If the provider is unavailable or times out, GREPCODE keeps the original local results and reports the reason. A successful command isn't proof that reranking ran: check `online.status` in JSON.

[Data sent, provider limits, and fallback behavior](docs/ONLINE.md)

## Team controls

| Control | What it does |
| --- | --- |
| **Policy** | An explicit policy can allow or deny paths and cap how much is read and returned. CLI flags can tighten those limits. A supplied policy denies online mode and caching unless enabled. |
| **Audit** | `--audit` emits timing, counts, and a policy fingerprint to stderr without query text, filenames, or excerpts. The result stream can still contain source; route it separately. |
| **Repeat search** | The opt-in local SQLite cache retains search terms and locations, not verbatim excerpts. Treat it as sensitive and keep it outside shared checkouts. |

```sh
python -m grepcode "Where are retries configured?" ./your-repo --policy ./approved-policy.json --json --audit --require-complete
```

Adapt the [example policy](docs/team-policy.example.json) to your repo, and keep the approved policy in a trusted location. This is a single-user CLI for team pilots. It does not supply SSO, RBAC, cache encryption, or guaranteed secret redaction. See the [team rollout guide](docs/TEAM-PILOT.md).

## Benchmarks and Jevgrep comparison

The expanded suite used **50 questions on four pinned public repositories**, run in three offline GREPCODE modes at two source limits. All **300 searches completed**. At 4,000 source bytes:

| Metric | Default | Strong only |
| --- | ---: | ---: |
| Expected file in top five | 30/34 | 22/34 |
| Every required line shown | 15/34 | 10/34 |
| Queries returned a match where no answer was expected | 15/16 | 4/16 |
| CLI latency, median / p95 | 117.6 / 408.9 ms | 102.7 / 403.4 ms |

Strong mode gave fewer false matches but also missed more required lines. These are author-labeled probes on one Linux host, not a quality or speed guarantee. In a separate repeat-search test, the query-aware cache cut median latency from **136 to 123 ms** across 84 warm pairs against a previous GREPCODE build, with identical ranked evidence.

[Jevgrep](https://github.com/dzhng/jevgrep) inspired this independent project. Both tools expose source and file locations. GREPCODE searches locally by default; Jevgrep's relevance search uses a configured provider. Their inventories both covered all 23 labeled file paths in this test, but **hosted relevance and latency haven't been measured head to head**.

[Full comparison and reproduction commands](docs/COMPARISON.md) · [Per-case results](benchmarks/head-to-head-offline.json) · [Offline retrieval experiments](docs/OFFLINE-RETRIEVAL.md)

## Contribute

Run `python -m unittest discover -s tests -v`. For a retrieval miss, [open a GitHub issue](https://github.com/PCTEJA/GREPCODE/issues/new) with the query, public checkout and commit, and the file and lines you expected. Don't include private source or credentials.

[CLI reference](docs/REFERENCE.md) · [MIT license](LICENSE)
