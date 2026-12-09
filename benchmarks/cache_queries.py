"""Compare previous and current query-aware caches on pinned public code."""
import argparse
from hashlib import sha256
import json
import os
from pathlib import Path
import platform
import random
import subprocess
import sys
from tempfile import TemporaryDirectory
from time import perf_counter

from compare import git
from team import CLICK, PINS, summarize


def run(engine, root, query, cache, flags=()):
    cmd = [sys.executable, "-m", "grepcode", query, str(root),
           "--kind", "code", "--json", "--max-file-bytes", "1000000",
           "--require-complete", "--cache", str(cache), *flags]
    started = perf_counter()
    data = json.loads(subprocess.check_output(cmd, cwd=engine, timeout=30,
                                              env=dict(os.environ, PYTHONHASHSEED="0")))
    elapsed = round((perf_counter() - started) * 1000, 2)
    stats = data.pop("cache")
    return dict(ms=elapsed, cache=stats,
                evidence=sha256(json.dumps(data, sort_keys=True).encode()).hexdigest())


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for field in ("baseline", "candidate", "corpora", "jevgrep", "click"):
        parser.add_argument(field, type=lambda v: Path(v).resolve(strict=True))
    parser.add_argument("--repeats", type=int, default=3)
    args = parser.parse_args()
    if args.repeats < 1:
        parser.error("--repeats must be positive")
    dirpath = Path(__file__).parent
    cases = json.loads((dirpath / "transfer.json").read_text(encoding="utf-8"))
    upstream = json.loads((dirpath / "upstream.json").read_text(encoding="utf-8"))
    suite = {name: (args.corpora / name, entry["commit"], [item[0] for item in entry["cases"]])
             for name, entry in cases.items() if name in ("hold-its", "hold-rg")}
    suite.update(jevgrep=(args.jevgrep, PINS["jevgrep"], [item[0] for item in upstream]),
                 click=(args.click, PINS["click"], [item[0] for item in CLICK]))
    rng = random.Random(13671)
    report = {}
    for name, (root, commit, queries) in suite.items():
        if git(root, "rev-parse", "HEAD") != commit or git(root, "status", "--porcelain"):
            parser.error(f"{name} must be clean at {commit}")
        with TemporaryDirectory() as directory:
            caches = {arm: Path(directory) / f"{arm}.db" for arm in ("baseline", "candidate")}

            def pair(query, flags=()):
                arms = list(caches)
                rng.shuffle(arms)
                result = {arm: run(getattr(args, arm), root, query, caches[arm], flags) for arm in arms}
                if result["baseline"]["evidence"] != result["candidate"]["evidence"]:
                    raise RuntimeError(f"search output changed for {name}: {query}")
                return dict(query=query, order=arms, **result)

            # Measure a fresh cache, then give each implementation the same full warm-up pass.
            cold = pair(queries[0])
            for query in queries[1:]:
                pair(query)
            sizes = {name: path.stat().st_size for name, path in caches.items()}
            order = queries * args.repeats
            rng.shuffle(order)
            rows = [pair(q) for q in order]
            fallback = [pair(queries[0], flags) for flags in (
                ("--literal",), ("--strong-only",), ("--max-excerpt-bytes", "640", "--related"))]
            report[name] = dict(pin=commit, cold=cold, bytes_after_warmup=sizes, warm=rows,
                                alternate_mode_parity=fallback,
                                warm_summary={arm: summarize([row[arm]["ms"] for row in rows]) for arm in caches})
    print(json.dumps(dict(host=platform.platform(), processor=platform.processor(),
                          python=platform.python_version(), baseline=git(args.baseline, "rev-parse", "HEAD"),
                          repeats=args.repeats,
                          repositories=report), indent=2))


if __name__ == "__main__":
    main()
