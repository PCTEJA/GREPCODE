"""Compare GREPCODE and optionally Jevgrep v0.8.5 on pinned public repositories."""
import argparse
import json
from pathlib import Path
import random
import re
import subprocess
import sys
from time import perf_counter

from compare import git
from team import summarize

JEVGREP_VERSION = "0.8.5"
BLOCK = re.compile(r'^Source block ("(?:[^"\\]|\\.)*") lines (\d+)-(\d+)(?: \(.*\))?:$')
PATH = re.compile(r'^- ("(?:[^"\\]|\\.)*") — ')
CAPS = (640, 4000)


def parse_jevgrep(output):
    """Parse only actual rendered source, not declaration-only reading leads."""
    paths, blocks = [], []
    lines = output.split("\n")
    if not lines[0].startswith("Jevgrep: ") or not output.rstrip().endswith("End context."):
        raise ValueError("missing Jevgrep response markers")
    i, listing = 1, True
    partial = "; discovery incomplete" in lines[0]
    while i < len(lines):
        line = lines[i]
        if line.startswith("End file list."):
            listing = False
        if listing and line.startswith("Provider error:"):
            partial = True
        if listing and (match := PATH.match(line)):
            paths.append(json.loads(match[1]))
        if not listing and (match := BLOCK.fullmatch(line)):
            i += 1
            fence = lines[i]
            if not re.fullmatch(r"`{3,}", fence):
                raise ValueError("missing source fence")
            end = lines.index(fence, i + 1)
            blocks.append(dict(path=json.loads(match[1]), source="\n".join(lines[i + 1:end])))
            i = end
        i += 1
    if listing:
        raise ValueError("missing end of file list")
    return paths, blocks, partial


def measure(cmd, jevgrep=False):
    started = perf_counter()
    try:
        run = subprocess.run(cmd, capture_output=True, timeout=120)
        elapsed = round((perf_counter() - started) * 1000, 2)
        if run.returncode:
            return dict(status="incomplete" if jevgrep and run.returncode == 2 else "failed",
                        elapsed_ms=elapsed, exit_code=run.returncode)
        if jevgrep:
            paths, blocks, partial = parse_jevgrep(run.stdout.decode("utf-8"))
        else:
            result = json.loads(run.stdout)
            blocks, partial = result["results"], result["partial"]
            paths = [hit["path"] for hit in blocks]
        return dict(status="incomplete" if partial else "complete", elapsed_ms=elapsed,
                    output_bytes=len(run.stdout), paths=paths, blocks=blocks)
    except subprocess.TimeoutExpired:
        return dict(status="timeout", elapsed_ms=round((perf_counter() - started) * 1000, 2))
    except (ValueError, IndexError, KeyError):
        return dict(status="unrecognized_output", elapsed_ms=round((perf_counter() - started) * 1000, 2))


def grade(result, expected, marker):
    paths, blocks = result.pop("paths", []), result.pop("blocks", [])
    observed = result["status"] == "complete"
    return dict(**result, top1=bool(expected and paths and paths[0] == expected) if observed else None,
                top5=expected in paths[:5] if observed else None,
                excerpt=any(hit["path"] == expected and marker in hit["source"] for hit in blocks)
                if observed else None, negative_returned=not expected and bool(paths) if observed else None)



def summarize_arm(results):
    complete = [r for r in results if r["status"] == "complete"]
    return dict(cases=len(results), complete=len(complete), failures=len(results) - len(complete),
                timing=summarize([r["elapsed_ms"] for r in complete]) if complete else {},
                **{key: sum(r[key] for r in complete)
                   for key in ("top1", "top5", "excerpt", "negative_returned")})

def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("corpora", type=Path, help="parent of the clean transfer.json checkouts")
    parser.add_argument("--live", action="store_true", help="permit live provider calls on public snapshots")
    parser.add_argument("--jg", default="jg")
    parser.add_argument("--request-limit", type=int, default=32)
    parser.add_argument("--provider-label", help="provider/model label for the operator's existing jg authentication")
    args = parser.parse_args()
    suite = json.loads(Path(__file__).with_name("transfer.json").read_text(encoding="utf-8"))
    for name, spec in suite.items():
        root = (args.corpora / name).resolve(strict=True)
        if git(root, "rev-parse", "HEAD") != spec["commit"] or git(root, "status", "--porcelain", "--untracked-files=all"):
            parser.error(f"{name} must be clean at {spec['commit']}")
        if args.live and git(root, "ls-files", "--others", "--ignored", "--exclude-standard"):
            parser.error(f"{name} must not contain ignored local files in live mode")
    if args.live:
        if not args.provider_label or not 1 <= args.request_limit <= 1000:
            parser.error("--live requires --provider-label and a valid --request-limit")
        version = subprocess.check_output([args.jg, "--version"], encoding="utf-8", timeout=5).strip()
        if version != JEVGREP_VERSION:
            parser.error(f"expected Jevgrep {JEVGREP_VERSION}, got {version}")
    rng = random.Random(10031)
    rows, summary = [], {}
    for cap in CAPS:
        for name, spec in suite.items():
            root = str((args.corpora / name).resolve())
            for question, expected, marker in spec["cases"]:
                grep = [sys.executable, "-m", "grepcode", question, root, "--kind", "all", "--json",
                        "--max-file-bytes", "1000000", "--max-excerpt-bytes", str(cap),
                        "--max-json-bytes", "32768"]
                arms = [("grepcode", grep)]
                if args.live:
                    arms.append(("jevgrep", [args.jg, question, root, "--max-source-bytes", str(cap),
                                 "--max-output-bytes", "32768", "--max-requests", str(args.request_limit),
                                 "--no-locations", "--no-cache"]))
                rng.shuffle(arms)
                rows.append(dict(repo=name, query=question, expected_path=expected, cap=cap,
                                 order=[arm for arm, _ in arms], **{
                                     arm: grade(measure(cmd, arm == "jevgrep"), expected, marker)
                                     for arm, cmd in arms
                                 }))
        cap_rows = [row for row in rows if row["cap"] == cap]
        summary[cap] = {arm: summarize_arm([row[arm] for row in cap_rows])
                        for arm in ("grepcode", "jevgrep") if arm in rows[0]}
        if args.live:
            matched = [row for row in cap_rows if all(
                row[arm]["status"] == "complete" for arm in ("grepcode", "jevgrep"))]
            summary[cap]["matched_complete"] = {
                arm: summarize_arm([row[arm] for row in matched]) for arm in ("grepcode", "jevgrep")}
    print(json.dumps(dict(live=args.live, jevgrep_version=JEVGREP_VERSION if args.live else None,
                          provider_label=args.provider_label if args.live else None,
                          request_ceiling=args.request_limit if args.live else 0,
                          summary=summary, rows=rows), indent=2))


if __name__ == "__main__":
    main()
