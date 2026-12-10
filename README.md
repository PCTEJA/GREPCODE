<p align="center"><img src="assets/grepcode-wordmark.svg" alt="GREPCODE" width="270"></p>

<p align="center">
  <a href="https://github.com/PCTEJA/GREPCODE/actions/workflows/ci.yml?query=branch%3Amain"><img alt="Main branch CLI checks" src="https://github.com/PCTEJA/GREPCODE/actions/workflows/ci.yml/badge.svg?branch=main"></a>
  <a href="https://www.python.org/downloads/"><img alt="Python 3.10+" src="https://img.shields.io/badge/Python-3.10%2B-177667?style=flat-square"></a>
  <a href="LICENSE"><img alt="MIT license" src="https://img.shields.io/badge/License-MIT-177667?style=flat-square"></a>
</p>

**GREPCODE is offline-first code search for your terminal. Ask what the code does and get exact file and line excerpts.** No API key, model download, or source upload in the default mode.

[Quickstart](#quickstart) · [Jevgrep comparison](docs/COMPARISON.md) · [CLI reference](docs/REFERENCE.md) · [Online setup](docs/ONLINE.md)

## Quickstart

```sh
git clone https://github.com/PCTEJA/GREPCODE.git
cd GREPCODE
python -m grepcode "Where are request retries handled?" examples/retry-demo --kind code -k 1
```

Finds **`transport.py:1–7`**, including `def send_with_retry(send, attempts=3):`. Replace `examples/retry-demo` with your own checkout. Requires Python 3.10+; there are no runtime packages to install. Use `python3` or Windows `py -3` if needed.

## What else can it do?

- **Keep the evidence tight:** use `--strong-only` to skip weak excerpts and `--related` to follow supported Python imports.
- **Work with other tools:** use `--json --max-json-bytes 8192` for bounded structured results.
- **Rerank online when allowed:** `--online` sends the query and a bounded local shortlist to OpenRouter. [See what gets sent](docs/ONLINE.md).
- **Pilot on a team:** set path and output limits with a [team policy](docs/TEAM-PILOT.md). It denies online mode by default when supplied.

## Compared with Jevgrep

GREPCODE runs without a provider. [Jevgrep](https://github.com/dzhng/jevgrep), the inspiration for this independent project, uses a hosted model for relevance search. The [comparison report](docs/COMPARISON.md) shows tested retrieval, line coverage, latency, and scope side by side. Hosted rankings haven’t been measured on the same questions.

[Report a search miss](https://github.com/PCTEJA/GREPCODE/issues/new) · [Run the tests](docs/REFERENCE.md#verification) · [MIT license](LICENSE)
