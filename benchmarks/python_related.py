"""Paired CLI evaluation of static Python call/definition evidence on pinned public code."""

import argparse
from collections import Counter
import json
from pathlib import Path
import random
import subprocess
import sys
from time import perf_counter

PINS = {
    "grepcode": "42e2629f8ae2e5320f35d06bd3d3e012138142dc",
    "itsdangerous": "672971d66a2ef9f85151e53283113f33d642dabd",
    "click": "08b803cf32ceb2ae6a772c62d5da42757a897d44",
}


def git(root, *args):
    return subprocess.check_output(["git", "-C", str(root), *args], encoding="utf-8").strip()


def run(root, query, cap, enabled):
    start = perf_counter()
    cmd = [sys.executable, "-m", "grepcode", query, str(root), "--kind", "code",
           "--json", "--max-excerpt-bytes", str(cap), "--require-complete"]
    if enabled:
        cmd.append("--related")
    payload = json.loads(subprocess.check_output(cmd, timeout=20))
    return payload, round((perf_counter() - start) * 1000, 2)


def locate(root, path, marker):
    matches = [i for i, line in enumerate((root / path).read_text(encoding="utf-8").split("\n"), 1)
               if marker in line]
    if len(matches) != 1:
        raise ValueError(f"expected exactly one anchor in {path}: {marker!r}")
    return matches[0]


def contains(entries, path, line):
    return any(e["path"] == path and e["start_line"] <= line <= e["end_line"] for e in entries)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in PINS:
        parser.add_argument(name, type=Path)
    args = parser.parse_args()
    roots = {key: getattr(args, key).resolve(strict=True) for key in PINS}
    for key, root in roots.items():
        if git(root, "rev-parse", "HEAD") != PINS[key] or git(root, "status", "--porcelain"):
            parser.error(f"{key} must be clean at {PINS[key]}")
    cases = json.loads(Path(__file__).with_name("python-related.json").read_text(encoding="utf-8"))
    rows, summary = [], {}
    randomizer = random.Random(2609)

    for cap in (640, 4000):
        totals = Counter()
        for repo, query, caller, marker1, callee, marker2 in cases:
            root = roots[repo]
            a, b = locate(root, caller, marker1), locate(root, callee, marker2)
            arms = [False, True]
            randomizer.shuffle(arms)
            observed = {arm: run(root, query, cap, arm) for arm in arms}
            base, base_ms = observed[False]
            with_related, related_ms = observed[True]
            ranked, links = with_related["results"], with_related["related"]
            assert ranked == base["results"]
            total = sum(len(hit["source"].encode()) for hit in [*ranked, *links])
            assert total == with_related["excerpt_bytes"] <= cap
            for link in links:
                assert contains(ranked, link["from_path"], link["from_line"])
                lines = (root / link["path"]).read_bytes().splitlines(keepends=True)
                assert link["source"].encode() == lines[link["start_line"] - 1]
            caller_found = contains(ranked, caller, a)
            prior = caller_found and contains(ranked, callee, b)
            improved = caller_found and contains([*ranked, *links], callee, b)
            rows.append(dict(cap=cap, repo=repo, query=query, caller_found=caller_found,
                             both_baseline=prior, both_with_related=improved,
                             baseline_ms=base_ms, related_ms=related_ms, links=links,
                             base_bytes=base["excerpt_bytes"], with_related_bytes=total))
            totals.update(caller_found=int(caller_found), both_baseline=int(prior),
                          both_with_related=int(improved), cases=1)
        summary[cap] = dict(totals)
    print(json.dumps(dict(pins=PINS, summary=summary, rows=rows), indent=2))


if __name__ == "__main__":
    main()
