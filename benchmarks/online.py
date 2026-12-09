"""Compare offline and opt-in online ranking on pinned public code only."""

import argparse
import json
import os
from pathlib import Path
from random import Random
import subprocess
import sys
from time import perf_counter


def git(root, *args):
    return subprocess.check_output(["git", "-C", str(root), *args], text=True).strip()


def evaluate(root, case, cap, online):
    query, path, marker = case
    started = perf_counter()
    cmd = [sys.executable, "-m", "grepcode", query, str(root),
           "--json", "--kind", "code", "--max-excerpt-bytes", str(cap),
           "--max-file-bytes", "1000000", "--require-complete"]
    if online:
        cmd += ["--online"]
    result = json.loads(subprocess.check_output(cmd, timeout=20))
    elapsed = round((perf_counter() - started) * 1000, 2)
    hits = result["results"]
    # Marker text must be present in a verbatim excerpt from the labeled file.
    return dict(top1=bool(path and hits and hits[0]["path"] == path),
                top5=any(hit["path"] == path for hit in hits),
                excerpt=any(hit["path"] == path and marker in hit["source"] for hit in hits),
                negative_returned=not path and bool(hits), elapsed_ms=elapsed,
                online=result.get("online"))


def summarize(rows):
    times = sorted(row["elapsed_ms"] for row in rows)
    return dict(n=len(rows), top1=sum(row["top1"] for row in rows),
                top5=sum(row["top5"] for row in rows),
                excerpt=sum(row["excerpt"] for row in rows),
                negative_returned=sum(row["negative_returned"] for row in rows),
                p95_ms=times[(95 * len(times) + 99) // 100 - 1],
                reranked=sum((row["online"] or {}).get("status") == "reranked" for row in rows),
                total_request_bytes=sum((row["online"] or {}).get("request_bytes", 0) for row in rows))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("corpora", type=Path, help="parent directory of the four transfer.json checkouts")
    parser.add_argument("--live", action="store_true",
                        help="allow provider requests for these public snapshots; requests can incur charges")
    args = parser.parse_args()
    if args.live and not os.environ.get("OPENROUTER_API_KEY"):
        parser.error("--live requires OPENROUTER_API_KEY in your environment")
    suite = json.loads(Path(__file__).with_name("transfer.json").read_text(encoding="utf-8"))
    for name, data in suite.items():
        root = (args.corpora / name).resolve(strict=True)
        if git(root, "rev-parse", "HEAD") != data["commit"] or git(root, "status", "--porcelain", "--untracked-files=all"):
            parser.error(f"{name} must be clean at {data['commit']}")
    rng = Random(641)
    rows = []
    for cap in (640, 4000):
        for name, data in suite.items():
            for i, case in enumerate(data["cases"]):
                arms = ["offline", "online"] if args.live else ["offline"]
                rng.shuffle(arms)
                row = dict(repository=name, case=i, excerpt_cap=cap, order=arms)
                for arm in arms:
                    row[arm] = evaluate((args.corpora / name).resolve(), case, cap, arm == "online")
                rows.append(row)
    summary = {
        str(cap): {arm: summarize([row[arm] for row in rows if row["excerpt_cap"] == cap])
                   for arm in ("offline", "online") if arm in rows[0]}
        for cap in (640, 4000)
    }
    print(json.dumps(dict(live=args.live, pins={name: item["commit"] for name, item in suite.items()},
                          summary=summary, rows=rows), indent=2))


if __name__ == "__main__":
    main()
