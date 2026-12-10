"""Bounded local retrieval. Source is read as data, never imported or executed."""

import ast
from collections import Counter
from dataclasses import dataclass
from functools import lru_cache, partial
from math import log
import os
from pathlib import Path, PureWindowsPath
import re
import shutil
import stat
import subprocess
from hashlib import sha256
from itertools import chain
from .ranking import field_rank, query_fields
from .precision import evidence_gate
from .lines import source_lines

SUFFIXES = frozenset((
    ".c .cc .cpp .cs .css .go .h .hpp .html .java .js .jsx .kt .lua .md "
    ".mjs .php .py .rb .rs .sh .sql .swift .toml .ts .tsx .yaml .yml"
).split())
SKIP_DIRS = {
    "node_modules", "vendor", "dist", "build", "target", "venv", "__pycache__",
    "coverage", "secrets", "credentials",
}
STOP = set(("a an and are as at be by can code do does for from has how i in is it "
            "of on or our show that the this to was what when where which who with").split())
ALIASES = tuple(map(str.split, (
    "auth authentication authenticate identity login signin",
    "authorization authorize permission access acl",
    "retry retries retried retrying backoff attempt attempts attempted attempting",
    "cache memoize memoization cached caching reuse reused",
    "evaluate evaluator evaluation judge judgment assess assessment",
    "timeout deadline duration expire expiry ttl expiration",
    "persist persistence save storage store persistently",
    "sanitize sanitization clean normalize normalization",
    "queue enqueue dequeue backlog worklist",
    "cancel cancellation abort interrupt stop",
    "parse parser tokenize lex decode deserialize",
    "log logging telemetry tracing trace observability",
    "config configuration settings options preferences",
    "error exception failure fault",
    "database db sql postgres sqlite",
    "test tests testing regression fixture",
)))
SENSITIVE = re.compile(
    r"-----BEGIN [A-Z ]*PRIVATE KEY-----|(?:gh[pousr]_|github_pat_|glpat-|npm_|sk-(?:proj-)?)[A-Za-z0-9_-]{18,}"
)
DECL = re.compile(
    r"^\s*(?:(?:export|default|async|pub|public|private|static|unsafe)\s+)*"
    r"(?:function|class|interface|struct|enum|fn|def|trait|type|func)\s+(\w+)"
)
GO_METHOD = re.compile(r"^\s*func\s+\([^)]{1,160}\)\s+(\w+)\s*\(")
C_FUNCTION = re.compile(
    r"^\s*(?!(?:if|for|while|switch|return|else)\b)"
    r"(?:[A-Za-z_]\w*[ \t*]+){1,8}([A-Za-z_]\w*)\s*\([^;{}]*\)\s*\{"
)
RUST_DECL = re.compile(r"^\s*pub\([^)]{1,80}\)\s+(?:(?:async|unsafe|const)\s+)*(?:fn|struct|enum|trait|type)\s+(\w+)")
JAVA_METHOD = re.compile(
    r"^\s*(?!(?:return|throw|new|case|else|assert|yield)\b)"
    r"(?:(?:public|protected|private|static|final|abstract|default|synchronized|native|strictfp)\s+"
    r"|@[\w.]+\s+){0,12}"
    r"(?:<[^;{}()=]{1,120}>\s+)?(?:@[\w.]+\s+){0,4}"
    r"[\w.$]+(?:<[^;{}()=]{1,160}>)?(?:\s*\[\s*\])*\s+([\w$]+)\s*\("
)
TOKEN = re.compile(r"[A-Za-z][A-Za-z0-9]*|[0-9]+")
CAMEL = re.compile(r"(?<=[a-z0-9])(?=[A-Z])|(?<=[A-Z])(?=[A-Z][a-z])")


@dataclass(frozen=True)
class Chunk:
    path: str
    start: int
    end: int
    source: str
    symbol: str
    terms: Counter
    labels: frozenset


def word_parts(word):
    if word.islower() or word.isdigit():
        return (word,)
    normalized = word.lower()
    parts = CAMEL.split(word)
    if len(parts) == 1:
        return (normalized,)
    return (normalized, *(part.lower() for part in parts))


def tokens(text, split_word=word_parts):
    for match in TOKEN.finditer(text):
        yield from split_word(match[0])


def search_tokenizer():
    cached = lru_cache(maxsize=4096)(word_parts)

    def split_word(word):
        return cached(word) if len(word) <= 64 else word_parts(word)

    return partial(tokens, split_word=split_word)


def discover(root):
    git = shutil.which("git")
    if git:
        try:
            out = subprocess.run(
                [git, "-C", str(root), "ls-files", "-z", "--cached", "--others",
                 "--exclude-standard", "--", "."],
                capture_output=True, timeout=10, check=True,
            )
            return sorted(set(os.fsdecode(p) for p in out.stdout.split(b"\0") if p)), True
        except (subprocess.SubprocessError, OSError):
            pass
    names = []
    for base, dirs, files in os.walk(root, followlinks=False):
        dirs[:] = sorted(d for d in dirs if not d.startswith(".")
                         and d.lower() not in SKIP_DIRS and not (Path(base) / d).is_symlink())
        names.extend((Path(base) / f).relative_to(root).as_posix() for f in files)
    return sorted(names), False


def eligible(name):
    parts = name.split("/")
    if any(p in ("", ".", "..") or p.startswith(".") for p in parts):
        return False
    if any(p.lower() in SKIP_DIRS for p in parts[:-1]):
        return False
    leaf = parts[-1].lower()
    if (re.search(r"(^|[._-])(credentials?|secrets?|private[._-]?keys?)([._-]|$)", leaf)
            or leaf.endswith((".pem", ".key", ".env", ".lock"))):
        return False
    return leaf in {"makefile", "dockerfile", "justfile"} or Path(leaf).suffix in SUFFIXES


def snapshot_key(info):
    return (info.st_dev, info.st_ino, info.st_mode, info.st_size, info.st_mtime_ns, info.st_ctime_ns)


def read_source(root, name, cap):
    rel = Path(name)
    if rel.is_absolute() or PureWindowsPath(name).drive or ".." in rel.parts:
        return None, 0, "excluded"
    path = root / rel
    try:
        if any((root / Path(*rel.parts[:i])).is_symlink() for i in range(1, len(rel.parts) + 1)):
            return None, 0, "excluded"
        flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
        initial = path.lstat()
        if not stat.S_ISREG(initial.st_mode):
            return None, 0, "excluded"
        if initial.st_size > cap:
            return None, 0, "file_limit"
        with os.fdopen(os.open(path, flags), "rb") as source:
            before = os.fstat(source.fileno())
            if not stat.S_ISREG(before.st_mode):
                return None, 0, "excluded"
            if before.st_size > cap:
                return None, 0, "file_limit"
            raw = source.read(cap + 1)
            after = os.fstat(source.fileno())
            current = path.lstat()
            if snapshot_key(after) != snapshot_key(before):
                return None, len(raw), "changed"
            if not stat.S_ISREG(current.st_mode):
                return None, len(raw), "changed"
            if os.name == "posix" and any(
                    snapshot_key(info) != snapshot_key(before) for info in (initial, current)):
                return None, len(raw), "changed"
            if os.name != "posix" and any(
                    info.st_size != before.st_size or (info.st_ino and before.st_ino
                    and info.st_dev == before.st_dev and info.st_ino != before.st_ino)
                    for info in (initial, current)):
                return None, len(raw), "changed"
    except (OSError, ValueError):
        return None, 0, "unreadable"
    if len(raw) > cap:
        return None, len(raw), "file_limit"
    if b"\x00" in raw:
        return None, len(raw), "excluded"
    try:
        result = raw.decode("utf-8")
    except UnicodeDecodeError:
        return None, len(raw), "excluded"
    return (None, len(raw), "excluded") if SENSITIVE.search(result) else (result, len(raw), None)


def spans(source, lines, path):
    if path.endswith(".py"):
        try:
            tree = ast.parse(source)
            declarations = [n for n in ast.walk(tree) if isinstance(
                n, (ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef))]
            if declarations:
                return [(min([n.lineno] + [d.lineno for d in n.decorator_list]) - 1, n.name)
                        for n in declarations]
        except (SyntaxError, ValueError, RecursionError):
            pass
    suffix = Path(path).suffix.lower()
    specialized = {".go": GO_METHOD, ".c": C_FUNCTION, ".h": C_FUNCTION,
                   ".rs": RUST_DECL}.get(suffix)
    found = []
    for i, line in enumerate(lines):
        match = DECL.match(line) or (specialized and specialized.match(line))
        if match:
            found.append((i, match[1]))
    return found


def split(path, source, tokenize=tokens):
    lines = source_lines(source)
    marks = dict(spans(source, lines, path))
    marks.setdefault(0, "")
    marks[len(lines)] = ""
    groups = sorted(marks)
    for start, end in zip(groups, groups[1:]):
        label = marks[start]
        for left in range(start, end, 28):
            right = min(end, left + 36)
            if not any(line.strip() for line in lines[left:right]):
                continue
            data = "".join(lines[left:right])
            yield Chunk(path, left + 1, right, data, label, Counter(tokenize(data)),
                        frozenset(tokenize(path + " " + label)))
            if right == end:
                break


def java_definition_chunks(path, source, symbol, tokenize):
    if not path.lower().endswith(".java") or symbol not in source.casefold():
        return
    lines = source_lines(source)
    for idx, line in enumerate(lines):
        if symbol not in line.casefold():
            continue
        method = JAVA_METHOD.match(line[:512])
        if not method or method[1].casefold() != symbol:
            continue
        end = min(idx + 5, len(lines))
        value = "".join(lines[idx:end])
        yield Chunk(path, idx + 1, end, value, method[1], Counter(tokenize(value)),
                    frozenset(tokenize(path + " " + method[1])))


def rank(query, chunks, literal=False):
    originals = set(tokens(query)) - STOP
    if not originals:
        return []
    weights = dict.fromkeys(originals, 1.0)
    if not literal:
        for family in ALIASES:
            if originals.intersection(family):
                for alternate in family:
                    weights.setdefault(alternate, 0.37)
    counts = Counter(term for chunk in chunks for term in weights
                     if term in chunk.terms or term in chunk.labels)
    average = max(1, sum(sum(c.terms.values()) for c in chunks) / max(1, len(chunks)))
    idf = {t: log(1 + (len(chunks) - n + 0.5) / (n + 0.5))
           for t, n in counts.items()}
    quoted = phrases(query)
    symbol_query = query.strip().strip('"').lower()
    ranked = []
    for c in chunks:
        found = sorted(t for t in weights if t in c.terms or t in c.labels)
        if not found or any(q not in c.source.lower() for q in quoted):
            continue
        length_norm = 0.5 + 0.5 * sum(c.terms.values()) / average
        score = 0.0
        for t in found:
            frequency = c.terms[t] + (2 if not literal and t in c.labels else 0)
            score += weights[t] * idf[t] * (2.2 * frequency) / (frequency + 1.2 * length_norm)
        if not literal:
            docs_query = originals.intersection({"docs", "documentation", "guide", "design", "rationale"})
            if not docs_query and c.path.endswith(".md"):
                score *= 0.6
            score += 0.7 * len(originals.intersection(found)) / len(originals)
            if symbol_query == c.symbol.lower():
                score += 5
        if score:
            ranked.append((score, c, found))
    return sorted(ranked, key=lambda item: (-item[0], item[1].path, item[1].start))


def phrases(query):
    return [x.lower() for x in re.findall(r'"([^"\n]+)"', query)]


def snippet(chunk, matched, budget, quoted=(), originals=(), exact="", *, compact=False):
    if budget <= 0:
        return None
    if not compact and len(chunk.source.encode()) <= budget:
        return chunk.start, chunk.end, chunk.source
    lines = source_lines(chunk.source)
    sizes = [len(line.encode()) for line in lines]
    if quoted:
        best = None
        for lo in range(len(lines)):
            size = 0
            for hi in range(lo, len(lines)):
                size += sizes[hi]
                if size > budget:
                    break
                value = "".join(lines[lo:hi + 1])
                if all(phrase in value.lower() for phrase in quoted):
                    span = (chunk.start + lo, chunk.start + hi, value)
                    if not compact:
                        return span
                    if best is None or size < best[0]:
                        best = (size, span)
                    break
        return None if best is None else best[1]
    wanted = set(matched)
    direct = set(originals) & wanted
    line_hits = [set(tokens(line)) & wanted for line in lines]
    symbol_matches = set(tokens(chunk.symbol)) & direct
    specific_symbol = chunk.symbol and (chunk.symbol.casefold() == exact or len(symbol_matches) >= 2)
    symbol_pattern = (re.compile(r"(?<!\w)" + re.escape(chunk.symbol) + r"(?!\w)", re.IGNORECASE)
                      if specific_symbol else None)
    has_symbol = [bool(symbol_pattern and symbol_pattern.search(line)) for line in lines]
    best = None
    for lo, marks in enumerate(line_hits):
        if not marks:
            continue
        size = 0
        seen = set()
        anchored = False
        for hi in range(lo, len(lines)):
            size += sizes[hi]
            if size > budget:
                break
            seen.update(line_hits[hi])
            anchored = anchored or has_symbol[hi]
            score = (anchored, len(seen & direct), len(seen), -size, -lo)
            if best is None or score > best[0]:
                best = (score, lo, hi + 1, size)
    if best is None:
        return None
    _, lo, hi, size = best
    if compact:
        return chunk.start + lo, chunk.start + hi - 1, "".join(lines[lo:hi])
    # Keep the evidence anchors, then add nearby context on either side.
    left, right = lo, hi
    while True:
        can_left = lo > 0 and size + sizes[lo - 1] <= budget
        can_right = hi < len(lines) and size + sizes[hi] <= budget
        if not can_left and not can_right:
            break
        if can_left and (not can_right or left - lo < hi - right):
            lo -= 1
            size += sizes[lo]
        else:
            size += sizes[hi]
            hi += 1
    return chunk.start + lo, chunk.start + hi - 1, "".join(lines[lo:hi])


def scan_scope(root, kind, policy, skipped):
    names, git_policy = discover(root)

    def candidates():
        for name in names:
            if not eligible(name):
                continue
            if policy is not None and not policy.permits(name):
                skipped["scope_policy"] += 1
                continue
            is_doc = name.lower().endswith(".md")
            if (kind == "code" and is_doc) or (kind == "docs" and not is_doc):
                continue
            yield name

    return candidates(), git_policy


def scan_files(root, *, max_files, max_read, max_file, kind, policy, skipped, totals):
    root = Path(root).resolve(strict=True)
    if not root.is_dir():
        raise ValueError("search root must be a directory")
    names, git_policy = scan_scope(root, kind, policy, skipped)
    totals["git_ignore"] = git_policy
    for name in names:
        if totals["scanned_files"] >= max_files or totals["scanned_bytes"] >= max_read:
            skipped["scan_limit"] = 1
            break
        totals["scanned_files"] += 1
        remaining = max_read - totals["scanned_bytes"]
        cap = min(max_file, remaining - 1)
        source, size, reason = read_source(root, name, cap)
        totals["scanned_bytes"] += size
        if reason:
            skipped["scan_limit" if reason == "file_limit" and remaining <= max_file else reason] += 1
        if source is not None:
            yield name, source, size


def collect_status(totals, skipped):
    totals["partial"] = any(skipped[x] for x in ("scan_limit", "file_limit", "unreadable", "changed"))
    totals["skipped"] = dict(skipped)


def scan_state():
    return dict(scanned_files=0, scanned_bytes=0)


def inventory(root, *, max_files=3000, max_read=16_000_000,
              max_file=192_000, kind="all", policy=None):
    totals, skipped = scan_state(), Counter()
    files = [dict(path=name, bytes=size) for name, _, size in scan_files(
        root, max_files=max_files, max_read=max_read, max_file=max_file,
        kind=kind, policy=policy, skipped=skipped, totals=totals)]
    collect_status(totals, skipped)
    return dict(schema_version=1, files=files, **totals)


def pack_excerpts(ranked, limit, budget, quoted, originals, exact, qualifies):
    hits, used, seen = [], 0, set()
    deferred = {}
    lead_omitted = False
    share = max(1, budget // limit)

    def add_hit(position, score, chunk, matched, span):
        nonlocal used
        start, end, source = span
        used += len(source.encode())
        seen.add(chunk.path)
        deferred.pop(chunk.path, None)
        hits.append((position, dict(path=chunk.path, start_line=start, end_line=end,
                                    symbol=chunk.symbol or None, score=round(score, 6),
                                    matched_terms=matched, source=source)))

    def visible(span, chunk):
        return span and (qualifies is None or span[2] == chunk.source or qualifies(chunk, span[2]))

    for position, (score, chunk, matched) in enumerate(ranked):
        if chunk.path in seen or (qualifies is not None and not qualifies(chunk)):
            continue
        span = snippet(chunk, matched, min(budget - used, share), quoted, originals, exact)
        if visible(span, chunk):
            add_hit(position, score, chunk, matched, span)
            if len(hits) == limit:
                break
        elif chunk.path in deferred:
            # A later excerpt in the same file can fit when its first one cannot.
            options = deferred[chunk.path]
            if len(options) < 3:
                options.append((position, score, chunk, matched))
        elif len(deferred) < limit:
            deferred[chunk.path] = [(position, score, chunk, matched)]
        else:
            lead_omitted = True

    # Only fill spare slots; don't evict excerpts that already fit.
    for options in list(deferred.values()):
        if len(hits) == limit or budget - used <= share:
            break
        for position, score, chunk, matched in options:
            span = snippet(chunk, matched, budget - used, quoted, originals, exact, compact=True)
            if visible(span, chunk):
                add_hit(position, score, chunk, matched, span)
                break

    leads = [dict(path=path, start_line=options[0][2].start, end_line=options[0][2].end,
                  reason="excerpt_budget") for path, options in deferred.items()]
    hits.sort(key=lambda item: item[0])
    return [hit for _, hit in hits], used, leads, lead_omitted


def search(query, root, *, limit=5, budget=4000, max_files=3000,
           max_read=16_000_000, max_file=192_000, literal=False, kind="all", policy=None, snapshots=None,
           strong_only=False, online=None, related=False):
    if online is not None and policy and not policy.online:
        raise ValueError("team policy does not permit online reranking")
    if online is not None and literal:
        raise ValueError("literal search does not support online reranking")
    totals, skipped = scan_state(), Counter()
    quoted = phrases(query)
    exact = query.strip().casefold()
    java_exact = exact if not literal and re.fullmatch(r"[A-Za-z_$][\w$]*", exact) else None
    tokenize = search_tokenizer()
    originals, weights = query_fields(query, tokenize, STOP, ALIASES)
    # A split identifier token is always a substring of the lowercased input.
    # Skip parsing definitely irrelevant files; still count them for IDF.
    pattern = (re.compile("|".join(map(re.escape, sorted(weights))))
               if weights and not quoted and not literal and len(weights) <= 100 else None)
    cache_focus = set(weights) if snapshots is not None and not literal and not quoted else None
    document_count = 0
    chunks = []
    python_sources = {} if related else None
    for name, source, _ in scan_files(root, max_files=max_files, max_read=max_read,
                                      max_file=max_file, kind=kind, policy=policy,
                                      skipped=skipped, totals=totals):
        if python_sources is not None and name.endswith(".py"):
            python_sources[name] = source
        document_count += bool(source.strip())
        if java_exact:
            chunks.extend(java_definition_chunks(name, source, java_exact, tokenize))
        irrelevant = (pattern and source.isascii() and not
                      (pattern.search(name.lower()) or pattern.search(source.lower())))
        if snapshots is None:
            if not irrelevant:
                chunks.extend(split(name, source, tokenize))
            continue
        digest = sha256(source.encode("utf-8")).hexdigest()
        if irrelevant:
            snapshots.remember(name, digest)
            continue
        parsed = snapshots.get(name, digest, source, cache_focus)
        if parsed is None:
            parsed = list(split(name, source, tokenize))
            snapshots.put(name, digest, parsed)
        chunks.extend(parsed)
    collect_status(totals, skipped)
    if snapshots is not None and not totals["partial"]:
        snapshots.prune()
    ranked = rank(query, chunks, True) if literal else field_rank(
        query, chunks, tokens=tokenize, originals=originals, weights=weights, quoted=quoted,
        document_count=document_count)
    qualifies = (evidence_gate(query, originals, quoted, ALIASES, literal=literal, tokenize=tokenize)
                 if strong_only else None)
    hits, used, leads, lead_omitted = pack_excerpts(
        ranked, limit, budget, quoted, originals, exact, qualifies)
    result = dict(schema_version=1, engine="local-bm25" if literal else "local-hybrid",
                  excerpt_bytes=used, results=hits, evidence_truncated=bool(leads) or lead_omitted,
                  reading_leads=leads, **totals)
    if online is not None:
        apply_online(result, ranked, query, limit, budget, quoted, originals, exact, qualifies, online)
    if related:
        from .related import find_related

        links = find_related(result["results"], python_sources, budget - result["excerpt_bytes"])
        result["related"] = links
        result["excerpt_bytes"] += sum(len(link["source"].encode()) for link in links)
    if strong_only:
        result["evidence_mode"] = "strong"
        result["status"] = ("partial" if totals["partial"] else "matches" if result["results"] else
                            "evidence_truncated" if result["evidence_truncated"] else
                            "no_strong_match")
    return result


def apply_online(result, ranked, query, limit, budget, quoted, originals, exact, qualifies, online):
    from .online import CANDIDATES, CANDIDATE_BYTES, MODEL, rerank

    if result["partial"]:
        result["online"] = dict(provider="openrouter", model=MODEL, status="partial_scan",
                                candidates=0, request_bytes=0, wait_ms=0)
        return
    hits = result["results"]
    pool = {}

    def candidates():
        # Prefer existing offline spans; add bounded alternatives without a second scan.
        extra, _, _, _ = pack_excerpts(
            ranked, CANDIDATES, CANDIDATES * CANDIDATE_BYTES, quoted, originals, exact, qualifies)
        for hit in (*hits[:CANDIDATES], *extra):
            if hit["path"] not in pool:
                pool[hit["path"]] = hit
                yield hit

    order, status = rerank(query, candidates, budget=budget, **online)
    result["online"] = status
    if not order:
        return

    # Non-uploaded results stay in their original slots. Reuse existing exact spans,
    # and keep the original response if reranking would lose any result slot.
    selected = []
    promote = iter(order)
    reranked = set(order)
    used = 0
    existing = {hit["path"] for hit in hits}
    for hit in chain(hits, (pool[path] for path in order if path not in existing)):
        if len(selected) >= limit:
            break
        if hit["path"] in reranked:
            path = next(promote, None)
            if path is None:
                break
            hit = pool[path]
        size = len(hit["source"].encode())
        if used + size > budget:
            status["status"] = "budget_preserved"
            return
        selected.append(hit)
        used += size
    if len(selected) < len(hits):
        status["status"] = "budget_preserved"
        return
    selected_paths = {hit["path"] for hit in selected}
    result["results"] = selected
    result["excerpt_bytes"] = used
    result["reading_leads"] = [lead for lead in result["reading_leads"] if lead["path"] not in selected_paths]
