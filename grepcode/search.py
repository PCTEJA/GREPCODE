"""Bounded local retrieval. Source is read as data, never imported or executed."""

import ast
from collections import Counter
from dataclasses import dataclass
from math import log
import os
from pathlib import Path, PureWindowsPath
import re
import shutil
import stat
import subprocess
from hashlib import sha256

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
    "retry retries backoff attempt attempts",
    "cache memoize memoization cached caching",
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


def tokens(text):
    for match in TOKEN.finditer(text):
        word = match[0]
        parts = CAMEL.split(word)
        yield word.lower()
        if len(parts) > 1:
            yield from (p.lower() for p in parts)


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


def read_source(root, name, cap):
    rel = Path(name)
    if rel.is_absolute() or PureWindowsPath(name).drive or ".." in rel.parts:
        return None, 0, "excluded"
    path = root / rel
    try:
        if any((root / Path(*rel.parts[:i])).is_symlink() for i in range(1, len(rel.parts) + 1)):
            return None, 0, "excluded"
        flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
        if not stat.S_ISREG(path.lstat().st_mode):
            return None, 0, "excluded"
        if path.stat().st_size > cap:
            return None, 0, "file_limit"
        with os.fdopen(os.open(path, flags), "rb") as source:
            if not stat.S_ISREG(os.fstat(source.fileno()).st_mode):
                return None, 0, "excluded"
            raw = source.read(cap + 1)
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
            declarations = [n for n in tree.body if isinstance(
                n, (ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef))]
            if declarations:
                return [(min([n.lineno] + [d.lineno for d in n.decorator_list]) - 1, n.name)
                        for n in declarations]
        except (SyntaxError, ValueError, RecursionError):
            pass
    return [(i, match[1]) for i, line in enumerate(lines)
            if (match := DECL.match(line.rstrip("\r\n")))]


def split(path, source):
    lines = source.splitlines(keepends=True)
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
            yield Chunk(path, left + 1, right, data, label, Counter(tokens(data)),
                        frozenset(tokens(path + " " + label)))
            if right == end:
                break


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
    quoted = [x.lower() for x in re.findall(r'"([^"\n]+)"', query)]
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


def snippet(chunk, matched, budget):
    lines = chunk.source.splitlines(keepends=True)
    if len(chunk.source.encode()) <= budget:
        return chunk.start, chunk.end, chunk.source
    wanted = set(matched)
    evidence = sorted(range(len(lines)), key=lambda i: (
        -len(set(tokens(lines[i])) & wanted), i))
    for i in evidence:
        if not set(tokens(lines[i])) & wanted:
            continue
        size = len(lines[i].encode())
        if size > budget:
            continue
        lo, hi = i, i + 1
        while lo > 0 or hi < len(lines):
            if lo > 0 and size + len(lines[lo-1].encode()) <= budget:
                lo -= 1
                size += len(lines[lo].encode())
            elif hi < len(lines) and size + len(lines[hi].encode()) <= budget:
                size += len(lines[hi].encode())
                hi += 1
            else:
                break
        return chunk.start + lo, chunk.start + hi - 1, "".join(lines[lo:hi])
    return None


def search(query, root, *, limit=5, budget=4000, max_files=3000,
           max_read=16_000_000, max_file=192_000, literal=False, kind="all", policy=None, snapshots=None):
    root = Path(root).resolve(strict=True)
    if not root.is_dir():
        raise ValueError("search root must be a directory")
    names, git_policy = discover(root)
    skipped = Counter()
    chunks, read, scanned = [], 0, 0
    for name in (n for n in names if eligible(n)):
        if policy is not None and not policy.permits(name):
            skipped["scope_policy"] += 1
            continue
        is_doc = name.endswith(".md")
        if (kind == "code" and is_doc) or (kind == "docs" and not is_doc):
            continue
        if scanned >= max_files or read >= max_read:
            skipped["scan_limit"] = 1
            break
        scanned += 1
        remaining = max_read - read
        cap = min(max_file, remaining - 1)
        source, size, reason = read_source(root, name, cap)
        read += size
        if reason:
            skipped["scan_limit" if reason == "file_limit" and remaining <= max_file else reason] += 1
        if source is None:
            continue
        if snapshots is None:
            chunks.extend(split(name, source))
            continue
        digest = sha256(source.encode("utf-8")).hexdigest()
        parsed = snapshots.get(name, digest)
        if parsed is None:
            parsed = list(split(name, source))
            snapshots.put(name, digest, parsed)
        chunks.extend(parsed)
    if snapshots is not None:
        snapshots.prune()
    ranked = rank(query, chunks, literal)
    hits, used, seen = [], 0, set()
    for score, chunk, matched in ranked:
        if chunk.path in seen:
            continue
        span = snippet(chunk, matched, min(budget - used, max(1, budget // limit)))
        if not span:
            continue
        start, end, source = span
        used += len(source.encode())
        seen.add(chunk.path)
        hits.append(dict(path=chunk.path, start_line=start, end_line=end,
                         symbol=chunk.symbol or None, score=round(score, 6),
                         matched_terms=matched, source=source))
        if len(hits) == limit or used >= budget:
            break
    return dict(schema_version=1, engine="local-bm25" if literal else "local-hybrid",
                git_ignore=git_policy, scanned_files=scanned, scanned_bytes=read,
                partial=any(skipped[x] for x in ("scan_limit", "file_limit", "unreadable")),
                skipped=dict(skipped), excerpt_bytes=used, results=hits)
