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

## Run the same questions on both

Check out the four clean public repositories specified in [transfer.json](../benchmarks/transfer.json) into the named subdirectories under `PUBLIC_CORPORA`. Run the offline baseline:

```sh
python benchmarks/head_to_head.py PUBLIC_CORPORA
```

To add Jevgrep v0.8.5, configure its provider with `jg auth` in your own terminal, then explicitly allow network use:

```sh
python benchmarks/head_to_head.py PUBLIC_CORPORA --live --provider-label "provider/model"
```

The live run can incur charges and sends selected public source to your configured provider. It defaults to 32 provider requests **per question**; lower it with `--request-limit`. Do not point a hosted tool at private code for this benchmark. The harness never reads or writes credentials.

Both tools see the same pinned repository and question. Their native file eligibility rules differ. The harness uses matched 640- and 4,000-byte source ceilings, a 32 KiB total output ceiling, and no persistent caches. It scores first-file and top-five hits, expected markers in returned source, no-answer false positives, failure counts, and elapsed CLI time. Jevgrep reading leads do not count as source excerpts. A request-budget failure, provider error, or incomplete run is not treated as a normal miss. Compare `matched_complete` alongside overall failure counts, not in isolation. JSON and human-formatted responses have different overhead; the source caps match, not the formatting cost. The cases are small and author-labeled. Measure user tasks separately before making a broad superiority claim.

## Verified so far

In the offline half of this harness, GREPCODE found the expected file in its top five for **15 of 16** answerable questions at both caps. The labeled line appeared on **3 of 16** at 640 source bytes and **9 of 16** at 4,000. It returned results on **3 of 4** no-answer questions. That last result is a reason to test conservative mode, not a claim that the search always knows when no answer exists.

The hosted Jevgrep arm has not been run. Do not compare GREPCODE search time to Jevgrep inventory time.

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
