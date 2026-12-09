# Optional online reranking

GREPCODE always finds candidates and reads exact source lines locally. Add `--online` when you want to send a small shortlist from **public or explicitly approved source** to OpenRouter for semantic reranking. No other command, including inventory, uses the provider, even when an API key is present.

## Run it

Set `OPENROUTER_API_KEY` in your own terminal or secret manager. Do not paste it in chat, a tracked config file, or the command line.

```sh
python -m grepcode "Where are failed requests retried?" ./public-repo --online --json
```

With a team policy, online mode is denied unless an administrator adds `"allow_online": true` to that explicit policy. Path denies and search caps still apply. For approved work code, restrict the allowlist, review the provider's terms and routing, and confirm that both the query and the excerpts may leave your machine. Credential heuristics can miss secrets; they are not a confidentiality guarantee. Do not use online mode as a way to preview what might be sent.

## Scope and failure behavior

- GREPCODE sends one HTTPS batch to the [OpenRouter embeddings endpoint](https://openrouter.ai/docs/api/api-reference/embeddings/submit-an-embedding-request) using `openai/text-embedding-3-small`. It sends the query and up to eight local excerpts of at most 768 UTF-8 bytes each. The query is capped at 1,024 UTF-8 bytes, the entire serialized request at 8,192 bytes, and the sum of source excerpt bytes cannot exceed the configured excerpt budget. It sends no separate filenames, absolute paths, embeddings from earlier searches, or other repository metadata; the query or excerpt text itself can still mention such details.
- Similarities are calculated locally from the returned vectors. The provider cannot return source, fabricate line numbers, add new paths, or execute tools. Existing local `score` values are not remote similarity scores. A candidate that the local shortlist missed cannot be recovered by this mode.
- The CLI waits up to 1,200 ms for the provider by default; set `--online-timeout-ms` from 1 to 5,000 ms. This is a provider-wait budget, not a limit on the full search. A timeout never retracts data already sent. No redirects or retries; there is no persistent remote index, key store, or response cache in GREPCODE. The transport connects directly over HTTPS and does not read HTTP proxy settings. If your network requires a proxy, use offline mode.
- If there is no usable key, fewer than two uploadable candidates, an incomplete scan, a credential-like or oversized query, an invalid response, or a timeout, GREPCODE retains its original local results. It also keeps the original ordering if the reranked result would violate the output budget. An explicit policy denial exits 2 instead of silently accepting the flag. Literal search is offline-only; strong-only can be combined with reranking to enforce the local evidence gate.
- In online mode JSON includes an `online` object with provider, model, status, attempted candidate count and request bytes, and provider wait time. Plain output reports the status on stderr. The normal result cap and separate JSON output cap still apply. No raw provider errors or API key are printed.

## Evaluate before enabling for a team

```sh
python benchmarks/online.py /path/to/pinned-public-corpora
python benchmarks/online.py /path/to/pinned-public-corpora --live
```

The first command is offline; `--live` incurs provider calls and may cost money. Use the four clean public checkouts and commits in [transfer.json](../benchmarks/transfer.json). The paired test reports exact excerpt hits, expected-file recall, no-answer false hits, p95 latency, network bytes, and how often reranking actually ran at matched 640-byte and 4,000-byte evidence budgets. Never interpret local fallback as a successful remote ranking.

The transport and fallback are exercised with mocked provider responses in CI. There is no published live quality or latency comparison with Jevgrep. A fair next test must run both real implementations on the same public code and tasks, with comparable output budgets, and report provider/model, calls, costs, and latency alongside relevance. Python dependency-free offline search and a single bounded call online are design differences, not measured wins over Jevgrep.

### Offline verification for this change

On one Linux AMD EPYC 9V74 host, `benchmarks/performance.py` compared the previous main (`5eb435e`) and this implementation with online mode off. All 76 paired default runs plus 18 additional mode comparisons returned identical JSON bytes. Median CLI latency was 233 ms before and 237 ms after (p95 408 → 418 ms); median peak RSS was 20 MiB in both. Each timing includes process startup, and the OS page cache was not flushed. This verifies result parity, not a speedup.

The four pinned public corpora contain 20 handwritten queries, four with no labeled answer. Local top-five file recall was 15/16 at both excerpt budgets, but labeled excerpts were found on 3/16 at 640 bytes and 9/16 at 4,000 bytes. Online reranking has not been scored on this suite. It can reorder the shortlist, not repair missing cross-file evidence; those remain separate roadmap goals.
