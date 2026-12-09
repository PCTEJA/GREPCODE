"""Benchmark complete CLI invocations and compare exact ranked evidence."""

import argparse
import hashlib
import json
import os
from pathlib import Path
import platform
import random
import statistics
import subprocess
import sys
from tempfile import TemporaryDirectory
from time import perf_counter

PINS = {
    "jevgrep": "52a499c628ca64a159f7b6166c52fcfa51e9e1ec",
    "click": "08b803cf32ceb2ae6a772c62d5da42757a897d44",
}
CLICK = [
    ("Where are terminal escape codes stripped from text?", "src/click/_compat.py"),
    ("Where does the library paginate terminal output?", "src/click/_termui_impl.py"),
    ("Where are argument tokens parsed into options?", "src/click/parser.py"),
    ("Where are values converted into typed command line parameters?", "src/click/types.py"),
    ("Where are options and arguments registered by decorators?", "src/click/decorators.py"),
    ("Where is a command tested with simulated terminal input?", "src/click/testing.py"),
    ("Where are error messages for a missing parameter formatted?", "src/click/exceptions.py"),
    ("Where does the main command catch abort and exit?", "src/click/core.py"),
]


def summarize(numbers):
    ordered = sorted(numbers)
    return {"p50_ms": round(statistics.median(ordered), 1),
            "p95_ms": round(ordered[(95 * len(ordered) + 99) // 100 - 1], 1)}


def trial(root, query, cache=None):
    cmd = [sys.executable, "-m", "grepcode", query, str(root), "--json", "--kind", "code"]
    if cache is not None:
        cmd += ["--cache", str(cache)]
    start = perf_counter()
    data = json.loads(subprocess.check_output(cmd))
    elapsed = (perf_counter() - start) * 1000
    assert not data["partial"], data["skipped"]
    return round(elapsed, 3), data


def benchmark(root, cases, repeats):
    rows = []
    randomizer = random.Random(15551)
    with TemporaryDirectory() as work:
        cache = Path(work) / "cache.sqlite3"
        cold, built = trial(root, cases[0][0], cache)
        for query, expected in cases * repeats:
            modes = ["uncached", "warm"]
            randomizer.shuffle(modes)
            paired = dict((name, trial(root, query, cache if name == "warm" else None))
                          for name in modes)
            uncached, a = paired["uncached"]
            warm, b = paired["warm"]
            assert a["results"] == b["results"], query
            found = [r["path"] for r in a["results"]]
            rows.append({"query": query, "expected": expected, "paths": found,
                         "rank": found.index(expected) + 1 if expected in found else None,
                         "uncached_ms": uncached, "warm_ms": warm,
                         "evidence_sha256": hashlib.sha256(json.dumps(a["results"],
                            sort_keys=True).encode()).hexdigest()})
        assert Path(cache).exists() and built["cache"]["misses"] > 0
        size = cache.stat().st_size
    unique = rows[:len(cases)]
    return {"cold_ms": cold, "cache_bytes": size, "pairs": len(rows),
            "top1": sum(x["rank"] == 1 for x in unique),
            "top5": sum(x["rank"] is not None for x in unique),
            "query_count": len(cases),
            "uncached": summarize([x["uncached_ms"] for x in rows]),
            "warm": summarize([x["warm_ms"] for x in rows]), "observations": rows}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("jevgrep", type=Path)
    parser.add_argument("click", type=Path)
    parser.add_argument("--repeats", type=int, default=3)
    args = parser.parse_args()
    if args.repeats < 1:
        parser.error("repeats must be positive")
    cases = {"jevgrep": json.loads(Path(__file__).with_name("upstream.json").read_text()),
             "click": CLICK}
    summary = {}
    for name, pin in PINS.items():
        root = getattr(args, name)
        actual = subprocess.check_output(["git", "-C", str(root), "rev-parse", "HEAD"], text=True).strip()
        dirty = subprocess.check_output(["git", "-C", str(root), "status", "--porcelain"], text=True)
        if actual != pin or dirty:
            parser.error(f"{name} must be a clean checkout at {pin}")
        summary[name] = dict(commit=pin, **benchmark(root, cases[name], args.repeats))
    print(json.dumps(dict(python=platform.python_version(), system=platform.platform(),
                          logical_cpus=os.cpu_count(), repositories=summary), indent=2))


if __name__ == "__main__":
    main()
