# GREPCODE vs. Jevgrep: what to measure

GREPCODE is an independent code-search CLI inspired by [Jevgrep](https://github.com/dzhng/jevgrep). It is not a model or a fork. The best default depends on whether code can leave the machine and whether the user's question has good lexical clues.

| Dimension | GREPCODE | Jevgrep v0.8.5 |
| --- | --- | --- |
| Default search | Local ranking; no API key, network access, or source upload | Hosted Jev relevance judgments through a configured provider |
| Optional network use | One bounded embedding request to rerank a local shortlist | Provider-supported discovery and ranking; configurable request limit |
| Source evidence | Exact lines, reading leads, optional related Python declarations, and JSON | Source excerpts, structural context, and declaration locations |
| Local inventory | Runs without credentials | `jg files` also runs without credentials |
| Evaluation status | Local results and cache behavior measured | Hosted quality and speed not measured here |

Jevgrep's provider-backed search can consider candidates GREPCODE's shortlist misses. GREPCODE is designed for offline use and to give predictable control over what leaves a workstation. Neither distinction proves a broad relevance or latency win. See [pinned upstream documentation](https://github.com/dzhng/jevgrep/blob/52a499c628ca64a159f7b6166c52fcfa51e9e1ec/README.md) and [our online-mode contract](ONLINE.md).

## Reproduce the comparison

Check out the four public revisions in [transfer.json](../benchmarks/transfer.json) into their named subdirectories under `PUBLIC_CORPORA`. The expanded suite has 50 author-labeled questions: 32 single-file, two multi-file, and 16 with no expected answer. It uses [precision probes](../benchmarks/precision.json), [unique line anchors](../benchmarks/exact_anchors.json), and [multi-file probes](../benchmarks/cross_file.json).

```sh
python benchmarks/head_to_head.py PUBLIC_CORPORA --expanded --strong --related --inventory --jg jg
```

`--inventory` needs Jevgrep 0.8.5 installed but does not need credentials. Omit it to run only GREPCODE. The harness records repo pins, tool revision, OS, architecture, Python version, and each query’s arm order. CLI latency includes process startup with no persistent tool cache; OS cache is uncontrolled. Do not use these single-host timings as hardware guarantees.

The three-arm hosted smoke test compares GREPCODE offline, GREPCODE with OpenRouter reranking, and Jevgrep with its configured provider. First configure `jg auth` locally and set `OPENROUTER_API_KEY` in the operator's shell. The example runs eight public questions at 4,000 bytes. Six Jevgrep requests plus one OpenRouter request per case gives a **maximum of 56 requests across the run**, not actual usage or a cost estimate.

```sh
python benchmarks/head_to_head.py PUBLIC_CORPORA --smoke --live --online \
  --provider-label "provider/model" --request-limit 6 --max-provider-requests 56
```

Hosted runs can incur charges and send public queries and eligible source to providers. Both credentials are operator-managed; the runner never prints them or reads the Jevgrep credential file. It checks the total request ceiling before invoking either hosted arm and rejects dirty or ignored files in hosted corpora. If Jevgrep exhausts the request cap, record the result as incomplete, not a relevance miss. Actual Jevgrep request counts and spend are not emitted by the CLI and must be reconciled separately with provider telemetry. An online GREPCODE fallback is reported separately from successful reranking. Do not compare hosted quality until the completed and fallback counts are visible.

### What is scored

- **Search quality:** top-one, top-five, reciprocal rank, all required files, all required exact lines, and false matches on no-answer cases. For multi-file cases, the first-file/top-five counts accept any labeled path; the all-files and all-lines counts require every one.
- **Source integrity and output:** compare displayed lines against the pinned originals at their reported coordinates, preserving content and normalizing line endings. A reading lead is not source. Source ceilings are 640 and 4,000 bytes. Total CLI output is capped at 32 KiB; JSON and human-formatted output have different overhead.
- **Coverage and completion:** inventory intersection and gold-path eligibility are separate from relevance; the tools apply different native filters. Record complete, incomplete, failed, unrecognized, and timed-out results, plus p50/p95 for both all runs and completed runs. Matched-complete summaries use the same cases for all arms.

## Expanded results

See [per-case data and timing](../benchmarks/head-to-head-offline.json). This is an engineering diagnostic, not an independently labeled leaderboard. Hosted Jevgrep and live OpenRouter reranking were not run.

| Source cap | Offline arm | Top five (any file) | All exact lines | False matches | p50 / p95 |
| ---: | --- | ---: | ---: | ---: | ---: | ---: |
| 640 B | Default | 30/34 | 5/34 | 15/16 | 102.4 / 394.1 ms |
| 640 B | Strong only | 23/34 | 5/34 | 4/16 | 123.8 / 397.8 ms |
| 640 B | Python related | 30/34 | 5/34 | 15/16 | 104.9 / 384.2 ms |
| 4,000 B | Default | 30/34 | 15/34 | 15/16 | 117.6 / 408.9 ms |
| 4,000 B | Strong only | 22/34 | 10/34 | 4/16 | 102.7 / 403.4 ms |
| 4,000 B | Python related | 30/34 | 15/34 | 15/16 | 123.6 / 426.4 ms |

All **300** offline searches completed; all emitted source blocks matched the pinned source at the reported coordinates. Neither multi-file case showed every required line in any arm. At 4,000 bytes, strong mode cut false matches from **15/16 to 4/16**, but also cut all-exact-line hits from **15/34 to 10/34**. Keep it opt-in.

| Public checkout | GREPCODE unique paths scanned | Jevgrep eligible paths | Shared labeled paths |
| --- | ---: | ---: | ---: |
| hold-its | 18 | 36 | 6 |
| hold-jq | 76 | 383 | 5 |
| hold-mux | 19 | 21 | 4 |
| hold-rg | 143 | 218 | 8 |

All 23 labeled paths appeared in both inventories. Every path in GREPCODE’s inventory also appeared in Jevgrep’s eligibility preview. Eligibility does not imply Jevgrep read or ranked the file, and broader eligibility does not establish better answers.

### Repeat-search improvement

A separate local test compared this cache change with [previous GREPCODE main](https://github.com/PCTEJA/GREPCODE/tree/eeae1c30600bdc2cfbac16763ae86f3ca614281a), not with Jevgrep's search. Across 84 paired warm-cache CLI searches on four pinned public repositories, all outputs matched after excluding cache counters. On one Linux host, pooled median latency went from **136 → 123 ms** and p95 from **233 → 204 ms**. The Click and ripgrep checkout runs improved; Jevgrep's own source checkout saw a small median gain but a worse p95 (**149 → 163 ms**). The single cold-cache ripgrep trial also got slower. This comparison includes CLI startup, uses warmed filesystem caches, and is not a hardware-wide speed guarantee.

The cache skips materializing irrelevant excerpt records, but it still reads and checks source before reusing cached terms. Quoted and literal modes retain their existing matching behavior. [Runner](../benchmarks/cache_queries.py) · [Raw paired measurements](../benchmarks/cache-query-results.json)

### Check strong evidence after clipping

`--strong-only` now checks the actual excerpt as well as the larger source chunk. When evidence cannot fit, a reading lead can point to the candidate without presenting a partial excerpt as a strong match. Normal search is unchanged.

On 16 answerable and 12 no-answer author-labeled precision probes across the same four public checkouts, comparing both builds in strong-only mode:

| Source cap | Expected file in top five, before → after | Labeled line shown, before → after | No-answer queries with results, before → after |
| --- | ---: | ---: | ---: |
| 640 bytes | 11/16 → 12/16 | 5/16 → 5/16 | 3/12 → 3/12 |
| 4,000 bytes | 11/16 → 11/16 | 6/16 → 6/16 | 3/12 → 3/12 |

This test does not show a reduction in false matches on the public probes. The regression test covers the specific case where two query concepts are too far apart to fit together. To reproduce, check out [the previous build](https://github.com/PCTEJA/GREPCODE/tree/8b22dd1c57f22a9200a5b6fe3d1a80ca7c72aaf8) separately and run:

```sh
python benchmarks/transfer.py PREVIOUS_BUILD . PUBLIC_CORPORA --precision --baseline-strong --excerpt-cap 640
python benchmarks/transfer.py PREVIOUS_BUILD . PUBLIC_CORPORA --precision --baseline-strong --excerpt-cap 4000
```
