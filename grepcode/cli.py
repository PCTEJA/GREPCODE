import argparse
import json
from pathlib import Path
import sys
import sqlite3
from time import perf_counter

from .search import Chunk, search
from .team import DEFAULTS, Snapshots, load_policy, open_cache


def positive(raw):
    try:
        value = int(raw)
    except ValueError as exc:
        raise argparse.ArgumentTypeError("expected a positive integer") from exc
    if value < 1:
        raise argparse.ArgumentTypeError("expected a positive integer")
    return value


def main(argv=None):
    parser = argparse.ArgumentParser(prog="grepcode",
        description="Find relevant code locally and return exact source lines.")
    parser.add_argument("query", help="behavior, terms, identifier, or quoted phrase")
    parser.add_argument("root", nargs="?", default=".", type=Path)
    parser.add_argument("--json", action="store_true", help="emit schema-versioned JSON")
    parser.add_argument("--literal", action="store_true",
                        help="use lexical BM25 without synonym expansion or symbol boosts")
    parser.add_argument("--kind", choices=("all", "code", "docs"), default="all")
    parser.add_argument("-k", "--limit", type=positive, default=5)
    parser.add_argument("--max-excerpt-bytes", type=positive, default=4000)
    parser.add_argument("--max-files", type=positive, default=3000)
    parser.add_argument("--max-read-bytes", type=positive, default=16_000_000)
    parser.add_argument("--max-file-bytes", type=positive, default=192_000)
    parser.add_argument("--policy", type=Path, help="explicit versioned team scope policy")
    parser.add_argument("--cache", type=Path, help="opt in to an on-disk snapshot cache")
    parser.add_argument("--audit", action="store_true", help="emit a content-free JSON event to stderr")
    parser.add_argument("--require-complete", action="store_true", help="exit 3 on an incomplete scan")
    parser.add_argument("--version", action="version", version="grepcode 0.2.0")
    args = parser.parse_args(argv)
    if not args.query.strip():
        parser.error("query cannot be blank")
    started = perf_counter()
    try:
        policy = load_policy(args.policy) if args.policy else None
        caps = {k: getattr(args, k) for k in DEFAULTS}
        if policy:
            caps = {k: min(v, policy.limits.get(k, v)) for k, v in caps.items()}
        settings = dict(limit=args.limit, budget=caps["max_excerpt_bytes"],
                        max_files=caps["max_files"], max_read=caps["max_read_bytes"],
                        max_file=caps["max_file_bytes"], literal=args.literal,
                        kind=args.kind, policy=policy)
        cache_stats = None
        if args.cache:
            if policy and not policy.cache:
                raise ValueError("team policy does not allow writing a source snapshot cache")
            root = args.root.resolve(strict=True)
            scope = json.dumps([str(root), policy.digest if policy else None, args.kind])
            with open_cache(args.cache, scope) as db:
                snapshots = Snapshots(db, Chunk)
                result = search(args.query, root, snapshots=snapshots, **settings)
                cache_stats = dict(hits=snapshots.hits, misses=snapshots.misses)
        else:
            result = search(args.query, args.root, **settings)
    except (OSError, ValueError, sqlite3.Error) as exc:
        print(f"grepcode: {exc}", file=sys.stderr)
        return 2
    result["cache"] = cache_stats
    result["policy_sha256"] = policy.digest if policy else None
    if args.audit:
        print(json.dumps(dict(event="grepcode.search", schema_version=1,
                              engine=result["engine"], policy_sha256=result["policy_sha256"],
                              file_count=result["scanned_files"], result_count=len(result["results"]),
                              partial=result["partial"], skipped=result["skipped"],
                              elapsed_ms=round((perf_counter() - started) * 1000, 2),
                              cache=cache_stats, status="partial" if result["partial"] else "complete")),
              file=sys.stderr)
    if args.json:
        print(json.dumps(result, ensure_ascii=True))
    else:
        for hit in result["results"]:
            path = json.dumps(hit["path"], ensure_ascii=True) if not hit["path"].isprintable() else hit["path"]
            print(f'{path}:{hit["start_line"]}-{hit["end_line"]} '
                  f'[{", ".join(hit["matched_terms"])}]')
            for lineno, line in enumerate(hit["source"].splitlines(), hit["start_line"]):
                display = "".join(c if c.isprintable() or c == "\t" else repr(c)[1:-1] for c in line)
                print(f"  {lineno:>5} {display}")
        if not result["results"]:
            print("No matching excerpts.")
        if result["partial"] and not args.audit:
            print(f'Search incomplete: {result["skipped"]}', file=sys.stderr)
    return 3 if args.require_complete and result["partial"] else 0


if __name__ == "__main__":
    raise SystemExit(main())
