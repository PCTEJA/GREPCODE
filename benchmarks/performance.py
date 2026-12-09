"""Paired Linux CLI timings, peak RSS, and byte-for-byte response parity."""
import argparse
from hashlib import sha256
import json
import os
from pathlib import Path
import platform
import random
import statistics
import subprocess
import sys
import time

from compare import git
from team import CLICK, PINS


WRAPPER = """
import resource, runpy, sys
sys.argv = sys.argv[1:]
try:
    runpy.run_module('grepcode', run_name='__main__')
finally:
    print(resource.getrusage(resource.RUSAGE_SELF).ru_maxrss, file=sys.stderr)
"""


def run(engine, root, query, flags):
    start = time.perf_counter_ns()
    env = dict(os.environ, PYTHONHASHSEED="0")
    proc = subprocess.run(
        [sys.executable, "-c", WRAPPER, "grepcode", query, str(root),
         "--json", "--kind", "code", "--max-file-bytes", "1000000", "--require-complete", *flags],
        cwd=engine, capture_output=True, timeout=30, check=True, env=env,
    )
    ms = round((time.perf_counter_ns() - start) / 1e6, 3)
    body = json.loads(proc.stdout)
    return dict(ms=ms,
                rss_kib=int(proc.stderr.strip()), sha256=sha256(proc.stdout).hexdigest(),
                hits=len(body["results"]))


def summary(rows):
    elapsed = sorted(row["ms"] for row in rows)
    return dict(n=len(rows), p50_ms=round(statistics.median(elapsed), 2),
                p95_ms=elapsed[(95 * len(rows) + 99) // 100 - 1],
                median_peak_rss_kib=statistics.median(row["rss_kib"] for row in rows),
                max_peak_rss_kib=max(row["rss_kib"] for row in rows))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("baseline", "candidate", "corpora", "jevgrep", "click"):
        parser.add_argument(name, type=lambda value: Path(value).resolve())
    parser.add_argument("--repeats", type=int, default=2)
    args = parser.parse_args()
    if sys.platform != "linux" or args.repeats < 1:
        parser.error("this benchmark requires Linux and at least one repetition")
    here = Path(__file__).parent
    transfer = json.loads((here / "transfer.json").read_text(encoding="utf-8"))
    corpora = {name: (args.corpora / name, data["commit"], [case[0] for case in data["cases"]])
               for name, data in transfer.items()}
    jev = json.loads((here / "upstream.json").read_text(encoding="utf-8"))
    corpora["jevgrep"] = (args.jevgrep, PINS["jevgrep"], [case[0] for case in jev])
    corpora["click"] = (args.click, PINS["click"], [case[0] for case in CLICK])
    for name, (root, commit, _) in corpora.items():
        if git(root, "rev-parse", "HEAD") != commit or git(root, "status", "--porcelain"):
            parser.error(f"{name} must be clean at {commit}")
    rng = random.Random(9097)
    schedule = [(name, query, rep) for name, data in corpora.items()
                for query in data[2] for rep in range(args.repeats)]
    rng.shuffle(schedule)
    rows = []
    for name, query, rep in schedule:
        root = corpora[name][0]
        arms = ["baseline", "candidate"]
        rng.shuffle(arms)
        paired = {arm: run(getattr(args, arm), root, query, ()) for arm in arms}
        if paired["baseline"]["sha256"] != paired["candidate"]["sha256"]:
            raise RuntimeError(f"JSON output changed for {name}: {query}")
        rows.append(dict(repo=name, query=query, repeat=rep + 1, order=arms, **paired))
    parity = []
    for name, (root, _, queries) in corpora.items():
        for flags in (("--literal",), ("--strong-only",), ("--max-excerpt-bytes", "640")):
            arms = [run(engine, root, queries[0], flags) for engine in (args.baseline, args.candidate)]
            if arms[0]["sha256"] != arms[1]["sha256"]:
                raise RuntimeError(f"JSON output changed for {name}: {flags}")
            parity.append(dict(repo=name, flags=flags, sha256=arms[0]["sha256"]))
    print(json.dumps(dict(
        platform=platform.platform(), python=platform.python_version(),
        logical_cpus=os.cpu_count(),
        cpu_model=next((line.split(":", 1)[1].strip()
                        for line in Path("/proc/cpuinfo").read_text().splitlines()
                        if line.startswith("model name")), None),
        baseline=git(args.baseline, "rev-parse", "HEAD"),
        candidate=git(args.candidate, "rev-parse", "HEAD"),
        candidate_tracked_changes=bool(git(args.candidate, "status", "--porcelain", "-uno")),
        pins={name: data[1] for name, data in corpora.items()},
        summary={arm: summary([row[arm] for row in rows]) for arm in ("baseline", "candidate")},
        repositories={name: {arm: summary([row[arm] for row in rows if row["repo"] == name])
                             for arm in ("baseline", "candidate")} for name in corpora},
        observations=rows, additional_modes=parity,
    ), indent=2))


if __name__ == "__main__":
    main()
