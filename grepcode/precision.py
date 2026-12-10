"""Conservative evidence check for callers that prefer abstention."""
import re


FRAMING = frozenset("""
    code find function functions implement implementation implemented locate logic
    method methods module occurs show source defined definition happen happens
    please simply actually used using which
""".split())
SIMPLE_SYMBOL = re.compile(r"\w+")


def word_key(term):
    if len(term) > 4 and term.endswith("ies"):
        return term[:-3] + "y"
    if len(term) > 3 and term.endswith("s") and not term.endswith(("ss", "us", "is")):
        return term[:-1]
    return term


def evidence_gate(query, originals, quoted, aliases, *, literal, tokenize):
    meaningful = originals - FRAMING or originals
    original_keys = {word_key(term) for term in meaningful}
    groups = {key: {key} for key in original_keys}
    if not literal:
        for family in aliases:
            keys = {word_key(word) for word in family}
            for key in original_keys & keys:
                groups[key].update(keys)
    raw_query = query.strip().casefold()
    exact_symbol = bool(SIMPLE_SYMBOL.fullmatch(raw_query))
    required = max(2, (len(groups) + 1) // 2) if len(groups) > 1 else 1

    exact_pattern = re.compile(r"(?<!\w)" + re.escape(raw_query) + r"(?!\w)") if exact_symbol else None

    def qualifies(chunk, visible=None):
        if quoted:
            return True  # The ranker and snippet renderer both enforce the phrase.
        if exact_symbol and raw_query == chunk.symbol.casefold():
            if visible is None or exact_pattern.search(visible.casefold()):
                return True
        terms = chunk.terms if visible is None else tokenize(visible)
        present = {word_key(term) for term in terms}
        # Each term from the source may satisfy at most one query group.
        direct = groups.keys() & present
        remaining = present - direct
        covered = len(direct)
        for key in sorted(groups.keys() - direct):
            candidates = groups[key] & remaining
            if candidates:
                remaining.remove(min(candidates))
                covered += 1
        return covered >= required

    return qualifies
