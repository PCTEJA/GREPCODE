"""Compare GREPCODE and optionally Jevgrep v0.8.5 on pinned public repositories."""
import argparse
import json
import os
import platform
from pathlib import Path
import random
import re
import subprocess
import sys
from collections import Counter
from time import perf_counter

from compare import git
from team import summarize

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from grepcode.lines import source_lines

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
            blocks.append(dict(path=json.loads(match[1]), start_line=int(match[2]),
                               end_line=int(match[3]), fenced=True, source="\n".join(lines[i + 1:end])))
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
        extra = {}
        if jevgrep:
            paths, blocks, partial = parse_jevgrep(run.stdout.decode("utf-8"))
        else:
            result = json.loads(run.stdout)
            blocks = result["results"] + result.get("related", [])
            partial = result["partial"]
            paths = [hit["path"] for hit in result["results"]]
            extra.update(output_clipped=result["output_truncated"], scanned_files=result["scanned_files"])
            if "online" in result:
                status = result["online"]
                extra.update(provider_status=status["status"], request_bytes=status["request_bytes"],
                             provider_candidates=status["candidates"], provider_wait_ms=status["wait_ms"])
        return dict(status="incomplete" if partial else "complete", elapsed_ms=elapsed,
                    output_bytes=len(run.stdout), paths=paths, blocks=blocks, **extra)
    except subprocess.TimeoutExpired:
        return dict(status="timeout", elapsed_ms=round((perf_counter() - started) * 1000, 2))
    except (ValueError, IndexError, KeyError):
        return dict(status="unrecognized_output", elapsed_ms=round((perf_counter() - started) * 1000, 2))


def physical(text):
    return [line.rstrip("\r\n") for line in source_lines(text)]


def pinned_lines(root, name):
    file = (root / name).resolve()
    if not file.is_relative_to(root):
        raise ValueError(f"path outside corpus: {name}")
    return physical(file.read_bytes().decode("utf-8"))


def resolve_anchors(root, anchors):
    gold = []
    for name, marker in anchors:
        matches = [n for n, line in enumerate(pinned_lines(root, name), 1) if marker in line]
        if len(matches) != 1:
            raise ValueError(f"anchor must identify exactly one line: {name}: {marker!r}")
        gold.append((name, matches[0]))
    return gold


def exact_grade(result, root, gold, source_cache):
    paths, blocks = result.pop("paths", []), result.pop("blocks", [])
    kept = set()
    exact_blocks = source_bytes = 0
    for block in blocks:
        text = block["source"]
        source_bytes += len(text.encode("utf-8"))
        name, start, end = (block[k] for k in ("path", "start_line", "end_line"))
        if name not in source_cache:
            try:
                source_cache[name] = pinned_lines(root, name)
            except (OSError, ValueError):
                source_cache[name] = []
        source = source_cache[name]
        if not 1 <= start <= end <= len(source):
            continue
        expected = source[start - 1:end]
        actual = physical(text)
        # Jevgrep prints fenced line records; its final blank line can be a source line.
        if len(actual) != len(expected) and block.get("fenced"):
            actual = [line.rstrip("\r") for line in text.split("\n")]
        if len(expected) != len(actual):
            continue
        exact_blocks += expected == actual
        kept.update((name, start + offset) for offset, (a, b) in enumerate(zip(expected, actual)) if a == b)
    observed = result["status"] == "complete"
    required = {name for name, _ in gold}
    ranks = [i for i, name in enumerate(paths[:5], 1) if name in required]
    visible = sum(anchor in kept for anchor in gold)
    return dict(**result, answerable=bool(gold), anchors=len(gold),
                top1=bool(ranks and ranks[0] == 1) if observed and gold else None,
                top5=bool(ranks) if observed and gold else None,
                all_files_top5=required <= set(paths[:5]) if observed and gold else None,
                reciprocal_rank=(1 / ranks[0] if ranks else 0) if observed and gold else None,
                any_anchor=visible > 0 if observed and gold else None,
                all_anchors=visible == len(gold) if observed and gold else None,
                anchors_shown=visible if observed and gold else None,
                negative_returned=bool(paths or blocks) if observed and not gold else None,
                source_bytes=source_bytes, rendered_blocks=len(blocks), exact_blocks=exact_blocks)


def summarize_arm(results):
    complete = [r for r in results if r["status"] == "complete"]
    positives = [r for r in complete if r["answerable"]]
    return dict(cases=len(results), complete=len(complete), statuses=dict(Counter(r["status"] for r in results)),
                answerable=len(positives), negatives=len(complete) - len(positives),
                timing_complete=summarize([r["elapsed_ms"] for r in complete]) if complete else {},
                timing_all=summarize([r["elapsed_ms"] for r in results]) if results else {},
                output_bytes_total=sum(r.get("output_bytes", 0) for r in results),
                provider_statuses=dict(Counter(r["provider_status"] for r in results if "provider_status" in r)),
                output_clipped=sum(r.get("output_clipped", False) for r in complete),
                mrr_at_5=round(sum(r["reciprocal_rank"] for r in positives) / len(positives), 4) if positives else None,
                **{key: sum(r[key] or 0 for r in complete)
                   for key in ("top1", "top5", "all_files_top5", "any_anchor", "all_anchors", "anchors_shown",
                               "anchors", "negative_returned", "source_bytes", "rendered_blocks", "exact_blocks")})


def load_suite(expanded):
    folder = Path(__file__).resolve().parent
    suite = json.loads((folder / "transfer.json").read_text(encoding="utf-8"))
    precision = json.loads((folder / "precision.json").read_text(encoding="utf-8")) if expanded else {}
    cross_file = json.loads((folder / "cross_file.json").read_text(encoding="utf-8")) if expanded else {}
    exact = json.loads((folder / "exact_anchors.json").read_text(encoding="utf-8"))
    for name, spec in suite.items():
        cases = spec["cases"] + precision.get(name, {}).get("cases", [])
        spec["cases"] = [(q, [(p, exact.get(p, {}).get(m, m))] if p else []) for q, p, m in cases] + cross_file.get(name, [])
    return suite


def compare_inventory(root, jg, gold_paths):
    grep = json.loads(subprocess.check_output(
        [sys.executable, "-m", "grepcode", "files", str(root), "--json", "--max-file-bytes", "1000000"],
        timeout=30))
    jev = subprocess.check_output([jg, "files", str(root), "--list"], encoding="utf-8", timeout=30)
    header = re.match(r"Jevgrep files: (\d+) files eligible .*?\. No provider requests were made\.", jev)
    _, marker, listing = jev.partition("\nEligible paths:\n")
    if not header or not marker or not listing.rstrip().endswith("End files."):
        raise ValueError("unrecognized or incomplete Jevgrep inventory")
    jp = {json.loads(row[2:]) for row in listing.splitlines() if row.startswith("- ")}
    if len(jp) != int(header[1]):
        raise ValueError("Jevgrep inventory count does not match its path list")
    gp = {item["path"] for item in grep["files"]}
    return dict(grepcode_scanned_files=len(gp), grepcode_scanned_bytes=grep["scanned_bytes"],
                grepcode_partial=grep["partial"], jevgrep_eligible_files=len(jp),
                overlap=len(gp & jp), grepcode_only=len(gp - jp), jevgrep_only=len(jp - gp),
                gold_paths=len(gold_paths), grepcode_gold_scanned=len(gold_paths & gp),
                jevgrep_gold_eligible=len(gold_paths & jp))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("corpora", type=Path, help="parent of the clean transfer.json checkouts")
    parser.add_argument("--inventory", action="store_true", help="also run both native offline inventory commands")
    parser.add_argument("--expanded", action="store_true", help="add precision and multi-file probes")
    parser.add_argument("--strong", action="store_true", help="add an offline conservative arm")
    parser.add_argument("--related", action="store_true", help="add an offline Python cross-file arm")
    parser.add_argument("--live", action="store_true", help="add hosted Jevgrep search")
    parser.add_argument("--online", action="store_true", help="add GREPCODE OpenRouter reranking")
    parser.add_argument("--smoke", action="store_true", help="one positive and one negative per repo at 4,000 bytes")
    parser.add_argument("--jg", default="jg")
    parser.add_argument("--request-limit", type=int, default=6, help="Jevgrep calls per query")
    parser.add_argument("--max-provider-requests", type=int, help="explicit whole-run ceiling across hosted arms")
    parser.add_argument("--provider-label", help="provider/model label for the operator's existing jg authentication")
    args = parser.parse_args()
    suite = load_suite(args.expanded)
    caps = (4000,) if args.smoke else CAPS
    remote = args.live or args.online
    if args.smoke:
        for spec in suite.values():
            spec["cases"] = [next(case for case in spec["cases"] if bool(case[1]) == positive)
                             for positive in (True, False)]
    case_count = len(caps) * sum(len(spec["cases"]) for spec in suite.values())
    ceiling = case_count * ((args.request_limit if args.live else 0) + int(args.online))
    if args.live and (not args.provider_label or not 1 <= args.request_limit <= 1000):
        parser.error("--live requires --provider-label and a valid --request-limit")
    if remote and (args.max_provider_requests is None or not 1 <= ceiling <= args.max_provider_requests):
        parser.error(f"this run can make up to {ceiling} requests; set an explicit sufficient --max-provider-requests")
    if args.online and not os.environ.get("OPENROUTER_API_KEY"):
        parser.error("--online requires OPENROUTER_API_KEY in the operator's shell")
    for name, spec in suite.items():
        root = (args.corpora / name).resolve(strict=True)
        if git(root, "rev-parse", "HEAD") != spec["commit"] or git(root, "status", "--porcelain", "--untracked-files=all"):
            parser.error(f"{name} must be clean at {spec['commit']}")
        if remote and git(root, "ls-files", "--others", "--ignored", "--exclude-standard"):
            parser.error(f"{name} must not contain ignored local files in hosted mode")
        spec["root"] = root
        spec["cases"] = [(q, resolve_anchors(root, anchors)) for q, anchors in spec["cases"]]
    if args.live or args.inventory:
        version = subprocess.check_output([args.jg, "--version"], encoding="utf-8", timeout=5).strip()
        if version != JEVGREP_VERSION:
            parser.error(f"expected Jevgrep {JEVGREP_VERSION}, got {version}")
    inventory = {}
    if args.inventory:
        for name, spec in suite.items():
            gold_paths = {path for _, gold in spec["cases"] for path, _ in gold}
            try:
                inventory[name] = compare_inventory(spec["root"], args.jg, gold_paths)
            except ValueError as exc:
                parser.error(f"{name}: {exc}")
    rng = random.Random(10031)
    rows, summary = [], {}
    files = {repo: {} for repo in suite}
    for cap in caps:
        for name, spec in suite.items():
            root = spec["root"]
            for question, gold in spec["cases"]:
                grep = [sys.executable, "-m", "grepcode", question, str(root), "--kind", "all", "--json",
                        "--max-file-bytes", "1000000", "--max-excerpt-bytes", str(cap),
                        "--max-json-bytes", "32768"]
                arms = [("grepcode", grep)]
                if args.strong:
                    arms.append(("grepcode_strong", grep + ["--strong-only"]))
                if args.related:
                    arms.append(("grepcode_related", grep + ["--related"]))
                if args.online:
                    arms.append(("grepcode_online", grep + ["--online"]))
                if args.live:
                    arms.append(("jevgrep", [args.jg, question, str(root), "--max-source-bytes", str(cap),
                                 "--max-output-bytes", "32768", "--max-requests", str(args.request_limit),
                                 "--no-locations", "--no-cache"]))
                rng.shuffle(arms)
                rows.append(dict(repo=name, query=question, gold=gold, cap=cap,
                                 order=[arm for arm, _ in arms], **{
                                     arm: exact_grade(measure(cmd, arm == "jevgrep"), root, gold, files[name])
                                     for arm, cmd in arms
                                 }))
        cap_rows = [row for row in rows if row["cap"] == cap]
        arm_names = sorted(cap_rows[0]["order"])
        matched = [row for row in cap_rows if all(
            row[arm]["status"] == "complete" for arm in arm_names)]
        summary[cap] = dict(all={arm: summarize_arm([row[arm] for row in cap_rows]) for arm in arm_names},
                            matched_complete={arm: summarize_arm([row[arm] for row in matched]) for arm in arm_names})
    print(json.dumps(dict(jevgrep_version=JEVGREP_VERSION if args.live or args.inventory else None,
                          provider_label=args.provider_label if args.live else None,
                          theoretical_provider_request_ceiling=ceiling,
                          corpus_pins={name: spec["commit"] for name, spec in suite.items()},
                          grepcode_revision=git(Path(__file__).resolve().parents[1], "rev-parse", "HEAD"),
                          host=dict(os=platform.system(), arch=platform.machine(), python=platform.python_version()),
                          inventory=inventory, summary=summary, rows=rows), indent=2))


if __name__ == "__main__":
    main()
