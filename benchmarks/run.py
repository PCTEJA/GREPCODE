"""Compare two GREPCODE modes on a pinned checkout; no remote model calls."""

import argparse
import json
from pathlib import Path
from statistics import median
import subprocess
import sys
from time import perf_counter

PIN = "52a499c628ca64a159f7b6166c52fcfa51e9e1ec"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path)
    args = parser.parse_args()
    pin = subprocess.check_output(["git", "-C", str(args.root), "rev-parse", "HEAD"], text=True).strip()
    if pin != PIN:
        parser.error(f"expected Jevgrep checkout {PIN}, got {pin}")
    queries = json.loads(Path(__file__).with_name("upstream.json").read_text(encoding="utf-8"))
    result = {}
    for mode in ("lexical", "hybrid"):
        rows = []
        for question, expected in queries:
            cmd = [sys.executable, "-m", "grepcode", question, str(args.root),
                   "--json", "--kind", "code", "-k", "5"]
            if mode == "lexical":
                cmd.append("--literal")
            start = perf_counter()
            data = json.loads(subprocess.check_output(cmd))
            elapsed = (perf_counter() - start) * 1000
            assert not data["partial"], data["skipped"]
            paths = [row["path"] for row in data["results"]]
            rank = paths.index(expected) + 1 if expected in paths else None
            rows.append(dict(query=question, expected=expected, rank=rank, paths=paths,
                             elapsed_ms=round(elapsed, 1), excerpt_bytes=data["excerpt_bytes"]))
        result[mode] = dict(hit_at_1=sum(row["rank"] == 1 for row in rows),
                            hit_at_5=sum(row["rank"] is not None for row in rows),
                            median_ms=round(median(row["elapsed_ms"] for row in rows), 1),
                            queries=rows)
    print(json.dumps(dict(commit=pin, benchmark=result), indent=2))


if __name__ == "__main__":
    main()
