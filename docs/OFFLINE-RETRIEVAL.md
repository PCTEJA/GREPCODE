# Offline retrieval: v0.3.0rc1 scorecard

**Decision:** advance this build as a release candidate, not as a claimed win over Jevgrep. It finds more expected files at the top than GREPCODE v0.2. It still misses many useful source lines and tends to return plausible-looking results for questions the repository cannot answer.

Baseline: [GREPCODE at `ce9b5bb`](https://github.com/PCTEJA/GREPCODE/tree/ce9b5bbdc141f7bd8ab057f896712461772d1372). Both arms run locally with the same query and eligible checkout. Pinned upstream Jevgrep is one of the source corpora, **not** a provider-backed comparator in these runs.

| Cohort and measure | v0.2 | Candidate |
| --- | ---: | ---: |
| Development: first result is expected file | 5/18 | 9/18 |
| Development: expected file in top 5 | 17/18 | 17/18 |
| Development: MRR@5 | 0.466 | 0.650 |
| Transfer: first result is expected file | 5/16 | 8/16 |
| Transfer: expected file in top 5 | 13/16 | 15/16 |
| Transfer: expected marker line in a returned excerpt | 6/16 | 8/16 |
| Transfer: no-answer query that nevertheless returned hits | 3/4 | 3/4 |

These are small, single-author probes. The 18 development questions informed the ranker. The 20 transfer probes (16 answerable plus four no-answer) were written against four separate public repos: ItsDangerous, jq, Gorilla Mux, and ripgrep. A second iteration added C and Go declaration detection after inspecting the first transfer results, so the final transfer results are **not** a blind holdout. They establish repeatable examples and failure cases, not general superiority. One expected path or marker per query may omit valid alternative answers.

Raw observations: [development](../benchmarks/compare-results.json) · [transfer](../benchmarks/transfer-results.json). CLI timings are diagnostic only: one process per query per arm, page cache not flushed. No portable latency, tail-latency, or provider-cost improvement is claimed. The old cache chart is a separate v0.2 experiment.

## What changed

1. **Separate file ordering from excerpt selection.** File scores blend weighted body terms, path terms, symbols, coverage, and test/documentation intent. Python AST declarations include class methods; lightweight patterns recognize more C, Go, and Rust declarations. Ranking prefers definitions for exact symbols and remains deterministic and offline.
2. **Make incomplete evidence visible.** The shared inventory verifies scope and readability without showing code. Quoted evidence either includes the phrase or points to a location without an excerpt. JSON reports scan incompleteness, source-excerpt budget, and serialized-output clipping separately.
3. **Keep less on disk.** The optional cache rechecks current file content before reconstructing excerpts. It retains terms, paths and ranges, but not verbatim excerpts. A partial scan does not prune unseen entries. Choose a new cache filename instead of reusing a v0.2 cache. This is still a snapshot cache, not a persistent inverted index.
4. **Stay usable without credentials.** No model dependency, network calls, or persistent index in the default search. Source in a result is evidence, not an instruction to the caller. Scope filters are not a sandbox.

## Reproduce

Run the following from this repository with a clean baseline and candidate, the Jevgrep and Click commits pinned in [team.py](../benchmarks/team.py), and the four additional checkouts pinned in [transfer.json](../benchmarks/transfer.json) under their listed names.

```sh
git worktree add --detach ../grepcode-v02 ce9b5bbdc141f7bd8ab057f896712461772d1372
python -m unittest discover -s tests -v
python benchmarks/compare.py ../grepcode-v02 . /path/to/jevgrep /path/to/click
python benchmarks/transfer.py ../grepcode-v02 . /path/to/corpora
```

## Next acceptance gates

- Commission an independently labeled, frozen set of at least 150 cases across six or more repos. Accept multiple correct locations and annotate spans, unanswerable questions, and hard paraphrases. Freeze the grader and thresholds before tuning. Establish paired uncertainty by repo/task.
- Try an abstention rule and better snippet selection before adding embeddings. Require better correct-span rates and fewer false positives without a meaningful drop in retrieval on answerable queries.
- Try a retained-postings prototype only after measuring representative cold, warm, edit, memory and disk workloads. Keep the no-cache default and verify bytes again for returned excerpts.
- Compare against literal search and actual provider-backed Jevgrep on approved public source with the provider/model pinned. Use operator-managed credentials only. Report source handling, correctness, latency, and agent tasks/cost separately. Until then, the defensible claim is **better offline ranking than the previous GREPCODE on these probes**.

## Conservative search experiment

`--strong-only` is opt-in. It trades recall for fewer misleading results and reports `no_strong_match` separately from an incomplete scan. Normal search remains the default.

| Same candidate, same 28 labeled queries | Normal | Strong only |
| --- | ---: | ---: |
| No-answer queries that still returned hits | 12/12 | 3/12 |
| Answerable queries with expected file in top five | 13/16 | 11/16 |
| Answerable queries containing the expected marker line | 7/16 | 6/16 |

The questions are single-author probes on ItsDangerous, jq, Gorilla Mux and ripgrep, not a representative holdout or a head-to-head against Jevgrep. Turn the flag off when discovery matters more than avoiding guesses. The rule checks the containing source chunk; review what the returned lines actually show. Line numbering now preserves physical newlines even when a source string contains a Unicode separator, with cache parity tested. Cache format changed; use a fresh path for older caches.

Reproduce with `python benchmarks/transfer.py . . /path/to/corpora --precision`. See [questions](../benchmarks/precision.json) and [raw results](../benchmarks/precision-results.json).

## Compact excerpts

With a tight source-byte cap, GREPCODE now looks for a contiguous window that covers more direct query terms together. For a clearly matched symbol it also prefers lines that contain that name. Source lines and byte caps remain unchanged, and quoted matching keeps its previous behavior.

With a **640-byte total excerpt cap** on 12 new navigation probes from the four pinned transfer repositories, the expected line appeared in **6/12** excerpts, up from **5/12**, with the same expected-file top-five rate (**11/12**). With the normal cap on the existing transfer probes, expected file and line counts were unchanged (**15/16** and **8/16**). This is a small paired diagnostic, not a speed claim or representative quality estimate.

Reproduce against [the prior main commit](https://github.com/PCTEJA/GREPCODE/tree/8d18b61b94bc99113aa974244c56d2fefc803162) with `python benchmarks/transfer.py /path/to/baseline . /path/to/corpora --compact`. See [questions](../benchmarks/compact.json) and [raw results](../benchmarks/compact-results.json).

## Offline speed and memory

GREPCODE now reuses normalized identifiers within each search. The in-memory cache is bounded to 4,096 entries, skips words longer than 64 characters, and is discarded at the end of the search. It adds no on-disk storage or network traffic.

On one Linux host (AMD EPYC 9V74, Python 3.12), 38 queries repeated twice across six pinned public checkouts produced **76 pairs with byte-for-byte identical JSON**. Another 18 pairs verified literal, strong-only and compact modes. These are same-host comparisons with the previous GREPCODE, not tests of Jevgrep's hosted model.

| Measure | Before | After |
| --- | ---: | ---: |
| Median CLI time, pooled | 252.11 ms | 231.14 ms |
| p95 CLI time, pooled | 467.09 ms | 427.58 ms |
| Maximum observed process peak RSS | 33.8 MiB | 31.3 MiB |
| ripgrep checkout: median CLI time | 410.62 ms | 342.58 ms |
| ripgrep checkout: median process peak RSS | 32.3 MiB | 25.0 MiB |

Process startup is included. Pair order was randomized and the filesystem cache was not flushed. The aggregate improved but not every tail did: Click's p95 was 476.5 → 523.5 ms in this run, and the tiny ItsDangerous checkout's median was roughly flat. The result is not a hardware requirement or a universal speed guarantee.

Run `python benchmarks/performance.py /path/to/baseline . /path/to/corpora /path/to/jevgrep /path/to/click` on Linux. Use baseline `78e0e750386214c2018df3fa16dd1d2254a14ef2`; input commits and every measurement are in the [raw report](../benchmarks/performance-results.json).

## Java identifier lookup

Exact Java identifier queries now look for a matching method declaration, including common annotations and generic return types. The extra evidence is selected from current source, not retained in the optional cache. Natural-language and literal-only searches keep their existing behavior.

On 14 labeled probes across the pinned Gson and jsoup checkouts, the expected file ranked first on **11/12** answerable queries, up from **9/12**. Expected-file top-five retrieval rose from **10/12** to **11/12**. Expected-line coverage stayed at **4/12**, and both versions returned hits on the two unanswerable probes. The current heuristic has limited overload, annotation, and multi-line coverage. It is not a Java parser.

A broader Java declaration splitter was tested and not shipped: on this cohort it improved file ranking but lost one correct source line and took longer. Keeping the change specific to exact identifiers avoids changing how natural-language Java queries are parsed or scored.

Reproduce against the previous main commit `a21c8df2faa009415f346b1629ee2d18a90128e7` with `python benchmarks/transfer.py /path/to/baseline . /path/to/corpora --suite benchmarks/java.json`. The [suite manifest](../benchmarks/java.json) lists the two clone locations, commits, and expected anchors. See the [raw comparison](../benchmarks/java-results.json).


## Reusing the excerpt budget

GREPCODE previously omitted matches when a source line exceeded its per-result share, even if the overall budget still had room. It now uses leftover bytes to retrieve those matches in empty result slots. It does not evict excerpts that already fit or relax the total UTF-8 byte cap. A quoted query still needs all of its phrases in the returned excerpt.

Three new CLI regression cases reproduced the omission: a wide UTF-8 line with CRLF, two wide matches alongside a short result, and two quoted phrases separated by context. All three pass after the change. A fourth check confirms that a real total-budget shortfall still returns a reading lead. The existing compact and Java suites (24 answerable queries combined) kept the same expected-file and line counts.
