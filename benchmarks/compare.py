"""Compare CLI retrieval on pinned, clean public development checkouts."""
import argparse
import json
import os
from pathlib import Path
import platform
import random
import statistics
import subprocess
import sys
import time

from team import CLICK, PINS


def git(root, *args):
    return subprocess.check_output(["git", "-C", str(root), *args], text=True).strip()


def invoke(engine, corpus, query, max_file=192_000, extra=()):
    started = time.perf_counter_ns()
    try:
        proc = subprocess.run([sys.executable, "-m", "grepcode", query, str(corpus),
                              "--json", "--kind", "code", "--require-complete",
                              "--max-file-bytes", str(max_file), *extra],
                             cwd=engine, capture_output=True, timeout=30)
        elapsed = (time.perf_counter_ns() - started) / 1e6
        if proc.returncode:
            return {"status": f"exit_{proc.returncode}", "ms": round(elapsed, 3), "paths": []}
        data = json.loads(proc.stdout)
        return {"status": "ok", "ms": round(elapsed, 3), "bytes": len(proc.stdout),
                "paths": [hit["path"] for hit in data["results"]],
                "spans": [[hit["path"], hit["start_line"], hit["end_line"]] for hit in data["results"]]}
    except (subprocess.TimeoutExpired, ValueError) as exc:
        return {"status": type(exc).__name__, "ms": round((time.perf_counter_ns() - started) / 1e6, 3),
                "paths": []}


def summarize(rows):
    order = sorted(row["ms"] for row in rows)
    return {
        "n": len(rows), "failures": sum(row["status"] != "ok" for row in rows),
        "top1": sum(row["rank"] == 1 for row in rows),
        "top5": sum(row["rank"] is not None for row in rows),
        "mrr_at_5": round(statistics.mean(1 / row["rank"] if row["rank"] else 0
                                         for row in rows), 4),
        "p50_ms": round(statistics.median(order), 2),
        "p95_ms": order[(95 * len(order) + 99) // 100 - 1],
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for arg in ("baseline", "candidate", "jevgrep", "click"):
        parser.add_argument(arg, type=lambda s: Path(s).resolve())
    args = parser.parse_args()
    for name, pin in PINS.items():
        root = getattr(args, name)
        if git(root, "rev-parse", "HEAD") != pin or git(root, "status", "--porcelain"):
            parser.error(f"{name} must be clean at {pin}")
    baseline_pin = "ce9b5bbdc141f7bd8ab057f896712461772d1372"
    if git(args.baseline, "rev-parse", "HEAD") != baseline_pin or git(args.baseline, "status", "--porcelain"):
        parser.error(f"baseline must be clean at {baseline_pin}")
    fixtures = {"jevgrep": json.loads(Path(__file__).with_name("upstream.json").read_text()), "click": CLICK}
    rows = []
    randomizer = random.Random(15551)
    for name, cases in fixtures.items():
        for query, expected in cases:
            arms = ["baseline", "candidate"]
            randomizer.shuffle(arms)
            outputs = {}
            for arm in arms:
                run = invoke(getattr(args, arm), getattr(args, name), query)
                paths = run["paths"]
                outputs[arm] = dict(run, rank=paths.index(expected) + 1 if expected in paths else None)
            rows.append(dict(repository=name, query=query, expected=expected, **outputs))
    print(json.dumps(dict(
        cohort="18 pre-existing development questions; not a blind holdout",
        baseline_commit=baseline_pin, candidate_commit=git(args.candidate, "rev-parse", "HEAD"),
        candidate_tracked_changes=bool(git(args.candidate, "status", "--porcelain", "-uno")),
        system=platform.platform(), python=platform.python_version(), logical_cpus=os.cpu_count(),
        corpus_commits=PINS, provider_jevgrep="not run",
        summary={arm: summarize([row[arm] for row in rows]) for arm in ("baseline", "candidate")},
        observations=rows,
    ), indent=2))


if __name__ == "__main__":
    main()
