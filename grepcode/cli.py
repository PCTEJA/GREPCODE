import argparse
import json
import os
from pathlib import Path
import sys
import sqlite3
from time import perf_counter

from .search import Chunk, inventory, search
from .lines import source_lines
from .team import DEFAULTS, Snapshots, load_policy, open_cache


def positive(raw):
    try:
        value = int(raw)
    except ValueError as exc:
        raise argparse.ArgumentTypeError("expected a positive integer") from exc
    if value < 1:
        raise argparse.ArgumentTypeError("expected a positive integer")
    return value


def bounded_json(result, bound):
    def encode(value):
        return json.dumps(value, ensure_ascii=True, separators=(",", ":"))

    if bound is None:
        return encode(result)
    field = "files" if "files" in result else "results"
    original = result[field]
    leads = result.get("reading_leads", [])
    truncated = dict(result, output_truncated=True, **{field: []})
    if "reading_leads" in result:
        truncated.update(reading_leads=[], excerpt_bytes=0)
    if "related" in result:
        truncated["related"] = []
    encoded = encode(result)
    if len(encoded) + len(os.linesep) <= bound:
        return encoded
    # Reuse the serialized entry lengths rather than serializing an ever-growing response.
    used = len(encode(truncated)) + len(os.linesep)
    if used > bound:
        raise ValueError("JSON byte budget is too small for the response metadata")
    spans = {}
    for key, records in ((field, original), ("related", result.get("related", ())), ("reading_leads", leads)):
        for record in records:
            if key == "related":
                start, end = spans.get(record["from_path"], (1, 0))
                if not start <= record["from_line"] <= end:
                    continue
            delta = len(encode(record)) + bool(truncated[key])
            if key in ("results", "related"):
                next_bytes = truncated["excerpt_bytes"] + len(record["source"].encode())
                delta += len(str(next_bytes)) - len(str(truncated["excerpt_bytes"]))
            if used + delta > bound:
                break
            truncated[key].append(record)
            used += delta
            if key in ("results", "related"):
                truncated["excerpt_bytes"] = next_bytes
            if key == "results" and result.get("related"):
                spans[record["path"]] = record["start_line"], record["end_line"]
    return encode(truncated)


def printable_path(path):
    return path if path.isprintable() else json.dumps(path, ensure_ascii=True)


def printable_line(line):
    return "".join(c if c.isprintable() or c == "\t" else repr(c)[1:-1] for c in line.rstrip("\r\n"))


def main(argv=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    files_mode = bool(argv and argv[0] == "files")
    if files_mode or (argv and argv[0] == "search"):
        argv.pop(0)
    parser = argparse.ArgumentParser(prog="grepcode",
        description="Inventory local source files." if files_mode else
        "Find relevant code locally and return exact source lines.")
    if not files_mode:
        parser.add_argument("query", help="behavior, terms, identifier, or quoted phrase")
    parser.add_argument("root", nargs="?", default=".", type=Path)
    parser.add_argument("--json", action="store_true", help="emit schema-versioned JSON")
    parser.add_argument("--max-json-bytes", type=positive, help="limit complete JSON output including newline")
    parser.add_argument("--strong-only", action="store_true",
                        help="withhold matches with weak local query evidence")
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
    if not files_mode:
        parser.add_argument("--related", action="store_true",
                            help="show exact local Python declarations referenced by displayed calls")
        parser.add_argument("--online", action="store_true",
                            help="send the query and bounded source excerpts to OpenRouter (opt in)")
        parser.add_argument("--online-timeout-ms", type=positive,
                            help="wait at most this long for the provider (default 1200; max 5000)")
    parser.add_argument("--audit", action="store_true", help="emit a content-free JSON event to stderr")
    parser.add_argument("--require-complete", action="store_true", help="exit 3 on an incomplete scan")
    parser.add_argument("--version", action="version", version="grepcode 0.3.0rc1")
    args = parser.parse_args(argv)
    if args.max_json_bytes is not None and (not args.json or args.max_json_bytes < 512):
        parser.error("--max-json-bytes requires --json and at least 512 bytes")
    if files_mode and (args.cache or args.literal or args.strong_only):
        parser.error("files does not use --cache, --literal or --strong-only")
    if not files_mode and not args.query.strip():
        parser.error("query cannot be blank")
    if not files_mode and args.online_timeout_ms is not None and (
            not args.online or args.online_timeout_ms > 5000):
        parser.error("--online-timeout-ms requires --online and must not exceed 5000")
    started = perf_counter()
    try:
        policy = load_policy(args.policy) if args.policy else None
        caps = {k: getattr(args, k) for k in DEFAULTS}
        if policy:
            caps = {k: min(v, policy.limits.get(k, v)) for k, v in caps.items()}
        settings = dict(limit=args.limit, budget=caps["max_excerpt_bytes"],
                        max_files=caps["max_files"], max_read=caps["max_read_bytes"],
                        max_file=caps["max_file_bytes"], literal=args.literal, strong_only=args.strong_only,
                        kind=args.kind, policy=policy)
        if not files_mode and args.related:
            settings["related"] = True
        if not files_mode and args.online:
            settings["online"] = dict(key=os.environ.get("OPENROUTER_API_KEY", ""),
                                      timeout=(args.online_timeout_ms or 1200) / 1000)
        cache_stats = None
        if files_mode:
            result = inventory(args.root, max_files=settings["max_files"],
                               max_read=settings["max_read"], max_file=settings["max_file"],
                               kind=args.kind, policy=policy)
        elif args.cache:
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
    result["output_truncated"] = False
    result["cache"] = cache_stats
    result["policy_sha256"] = policy.digest if policy else None
    try:
        json_output = bounded_json(result, args.max_json_bytes) if args.json else None
    except ValueError as exc:
        print(f"grepcode: {exc}", file=sys.stderr)
        return 2
    if args.audit:
        print(json.dumps(dict(event="grepcode.files" if files_mode else "grepcode.search", schema_version=1,
                              engine=result.get("engine"), policy_sha256=result["policy_sha256"],
                              file_count=result["scanned_files"], result_count=len(result.get("results", result.get("files", ()))),
                              partial=result["partial"], skipped=result["skipped"],
                              elapsed_ms=round((perf_counter() - started) * 1000, 2),
                              cache=cache_stats, status="partial" if result["partial"] else "complete")),
              file=sys.stderr)
    if "online" in result and not args.json:
        print(f'Online reranking: {result["online"]["status"]}', file=sys.stderr)
    if args.json:
        sys.stdout.write(json_output + "\n")
    elif files_mode:
        for item in result["files"]:
            path = item["path"]
            print(printable_path(path))
        if result["partial"] and not args.audit:
            print(f'Inventory incomplete: {result["skipped"]}', file=sys.stderr)
    else:
        for hit in result["results"]:
            path = printable_path(hit["path"])
            print(f'{path}:{hit["start_line"]}-{hit["end_line"]} '
                  f'[{", ".join(hit["matched_terms"])}]')
            for lineno, line in enumerate(source_lines(hit["source"]), hit["start_line"]):
                print(f"  {lineno:>5} {printable_line(line)}")
        for link in result.get("related", ()):
            path = printable_path(link["path"])
            caller = printable_path(link["from_path"])
            line = printable_line(link["source"])
            print(f'{path}:{link["start_line"]} [Python import from {caller}:{link["from_line"]}]')
            print(f'  {link["start_line"]:>5} {line}')
        for lead in result["reading_leads"]:
            path = printable_path(lead["path"])
            print(f'{path}:{lead["start_line"]}-{lead["end_line"]} [match did not fit excerpt budget]')
        if not result["results"] and not result["reading_leads"]:
            print("No strong matches in the scanned files." if args.strong_only else "No matching excerpts.")
        if result["partial"] and not args.audit:
            print(f'Search incomplete: {result["skipped"]}', file=sys.stderr)
    return 3 if args.require_complete and result["partial"] else 0


if __name__ == "__main__":
    raise SystemExit(main())
