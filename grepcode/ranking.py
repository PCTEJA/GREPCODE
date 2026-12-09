"""Independent file and excerpt scoring for the offline search engine."""
from collections import Counter, defaultdict
from math import log

TEST_INTENT = {"test", "tests", "fixture", "fixtures", "regression", "simulated", "assert"}
DOC_INTENT = {"docs", "documentation", "guide", "design", "rationale", "readme"}
CONFIG_INTENT = {"config", "configuration", "settings", "configured"}


def query_fields(query, tokens, stop, aliases):
    originals = set(tokens(query)) - stop
    weights = dict.fromkeys(originals, 1.0)
    for family in aliases:
        if originals.intersection(family):
            for alternate in family:
                weights.setdefault(alternate, 0.38)
    return originals, weights


def field_rank(query, chunks, *, tokens, originals, weights, quoted, document_count):
    if not originals and not quoted:
        return []
    focus = set(weights)
    by_path = defaultdict(list)
    coverage = defaultdict(set)
    exact = query.strip().strip('"').casefold()
    path_terms, definitions = {}, {}
    for chunk in chunks:
        by_path[chunk.path].append(chunk)
        if chunk.path not in path_terms:
            path_terms[chunk.path] = set(tokens(chunk.path))
        key = (chunk.path, chunk.symbol)
        if key not in definitions:
            definitions[key] = set(tokens(chunk.symbol))
        coverage[chunk.path].update(t for t in focus if t in chunk.terms)
        coverage[chunk.path].update(focus & chunk.labels)
    if not by_path:
        return []
    df = Counter(term for terms in coverage.values() for term in terms)
    idf = {term: log(1 + (document_count - count + 0.5) / (count + 0.5))
           for term, count in df.items()}
    ranked = []
    for path, group in by_path.items():
        paths = path_terms[path]
        segments = path.lower().replace("-", "_").split("/")
        test_path = bool(paths & {"test", "tests", "spec", "fixtures", "evals"})
        doc_path = path.lower().endswith(".md") or "docs" in segments
        example_path = bool(paths & {"examples", "example", "benchmarks", "bench"})
        intent_multiplier = 1.0
        if test_path and not originals & TEST_INTENT:
            intent_multiplier *= 0.61
        if doc_path and not originals & DOC_INTENT:
            intent_multiplier *= 0.64
        if example_path and not originals & {"examples", "example", "benchmark", "benchmarks"}:
            intent_multiplier *= 0.64
        if originals & TEST_INTENT and test_path:
            intent_multiplier *= 1.10
        if originals & DOC_INTENT and doc_path:
            intent_multiplier *= 1.12
        if originals & CONFIG_INTENT and path.lower().endswith((".toml", ".yaml", ".yml")):
            intent_multiplier *= 1.10
        local = []
        for chunk in group:
            if quoted and any(phrase not in chunk.source.lower() for phrase in quoted):
                continue
            symbols = definitions[(path, chunk.symbol)]
            terms = {t for t in focus if t in chunk.terms or t in chunk.labels}
            if not terms and not quoted:
                continue
            # Keep an exact identifier match distinct from split word matches.
            symbol_exact = bool(chunk.symbol and exact == chunk.symbol.casefold())
            score = sum(weights[t] * idf[t] * (
                (2.0 * chunk.terms[t] / (chunk.terms[t] + 2.0))
                + (1.25 if t in symbols else 0)
                + (1.05 if t in paths else 0)
            ) for t in sorted(terms))
            direct = len(originals & terms)
            score += 3.0 * (direct / max(1, len(originals))) ** 2
            score += 7.0 if symbol_exact else 0
            if quoted:
                score += 2
            local.append((score, chunk, sorted(terms)))
        if not local:
            continue
        local.sort(key=lambda hit: (-hit[0], hit[1].start))
        file_support = sum(idf[t] * weights[t] for t in sorted(coverage[path] & originals))
        basename = set(tokens(path.rsplit("/", 1)[-1].rsplit(".", 1)[0]))
        name_support = sum(idf.get(t, 0) * weights[t] for t in sorted(basename & focus))
        file_score = (local[0][0] + 0.25 * file_support + 0.55 * name_support) * intent_multiplier
        if any(exact == entry[1].symbol.casefold() for entry in local if entry[1].symbol):
            file_score += 4
        ranked.append((file_score, path, local))
    ranked.sort(key=lambda entry: (-entry[0], entry[1]))
    return [(file_score, chunk, matched) for file_score, _, group in ranked
            for _, chunk, matched in group]
