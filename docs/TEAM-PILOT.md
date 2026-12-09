# Team pilot and release gates

## Positioning

**Code search for teams that can’t send source to a model provider.** GREPCODE is independently implemented and inspired by Jevgrep. It turns a codebase question into verifiable file and line references, works without a hosted model, and gives teams explicit search-scope and output controls. The local cache improves repeat search latency; it does not make retrieval more accurate. Say “team pilot” rather than “enterprise-ready.”

Sample launch copy:

> Where does this repo retry a failed request? GREPCODE gives you files and exact lines to read, without sending the query or source to a model provider. Teams can define what gets searched, bound the output, and record a content-free search event. Start with one repo, run the included checks, and see what it retrieves before rolling it out.

## Suggested pilot

1. Pick a non-sensitive project representing the team's real query patterns.
2. Keep the policy file outside the checkout and deploy it from a trusted location. Use the no-cache path first. Route audit events separately from results; the result stream contains source text.
3. Ask repository owners to write questions and label all acceptable locations before seeing results. Include queries with no relevant result, tests-vs-implementation ambiguity, and unknown terminology.
4. Compare literal search, GREPCODE, and optionally Jevgrep over exactly the same eligible public checkout. Report top-1, top-5, reciprocal rank, p50/p95, failure and no-result rates, and total provider and coding-agent costs separately. Measure cold and warm separately; don't compare model success rates with retrieval-only recall.
5. Gate managed adoption on reviewed OS support, data retention, concurrent use, representative query results, and acceptance by the repository owners.

## Boundaries and later roadmap

This is a single-user CLI, not a hosted service. A policy file scopes an invocation, not a user's OS permissions. For enforcement, point a company-controlled wrapper at immutable approved policy and run it with OS filesystem restrictions. The CLI does not provide SSO, RBAC, tenant separation, tamper-proof audit collection, cache encryption, or guaranteed secret redaction. It does not execute code from the repository.

An opt-in provider reranker could help with unfamiliar terminology, but it would be a separate mode, disabled by default. Require an approved provider and explicit allowlist, send only bounded reviewed excerpts from public fixtures first, use a scoped credential injected by the operator's secret store, and report all egress and cost. Keep the offline engine independent. No provider integration or head-to-head provider result is shipped in this pilot. A temporary API key is still a secret; do not use chat or commit it to the repo.
