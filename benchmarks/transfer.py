"""Single-author transfer probes: pinned repositories, known lines, and no-answer cases."""
import argparse
import json
from pathlib import Path
import random

from compare import git, invoke, summarize


def anchor_line(root, path, anchor):
    source = (root / path).read_bytes().decode("utf-8")
    for line, text in enumerate(source.splitlines(), 1):
        if anchor in text:
            return line
    raise ValueError(f"Missing anchor: {path}: {anchor}")


def evaluate(rows):
    answerable = [row for row in rows if not row["no_answer"]]
    no_answer = [row for row in rows if row["no_answer"]]
    return dict(**summarize(answerable),
                correct_span=sum(row["correct_span"] for row in answerable),
                no_answer_n=len(no_answer),
                no_answer_failures=sum(row["status"] != "ok" for row in no_answer),
                no_answer_false_positives=sum(bool(row["paths"]) for row in no_answer))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for arg in ("baseline", "candidate", "corpora"):
        parser.add_argument(arg, type=lambda x: Path(x).resolve())
    modes = parser.add_mutually_exclusive_group()
    modes.add_argument("--precision", action="store_true", help="compare regular and strong-only search")
    modes.add_argument("--compact", action="store_true", help="compare evidence under a 640-byte cap")
    modes.add_argument("--suite", type=Path, help="use a separate pinned corpus manifest")
    parser.add_argument("--baseline-strong", action="store_true",
                        help="with --precision, use strong-only on both builds")
    parser.add_argument("--excerpt-cap", type=int, help="override the source-byte cap")
    args = parser.parse_args()
    if args.baseline_strong and not args.precision:
        parser.error("--baseline-strong requires --precision")
    if args.excerpt_cap is not None and args.excerpt_cap < 1:
        parser.error("--excerpt-cap must be positive")
    cap = args.excerpt_cap or (640 if args.compact else 4000)
    manifest_path = args.suite or Path(__file__).with_name("transfer.json")
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    if args.precision or args.compact:
        suite = "precision.json" if args.precision else "compact.json"
        cases = json.loads(Path(__file__).with_name(suite).read_text(encoding="utf-8"))
        manifest = {name: dict(manifest[name], **entry) for name, entry in cases.items()}
    rng = random.Random(559)
    rows = []
    for name, data in manifest.items():
        root = args.corpora / name
        if git(root, "rev-parse", "HEAD") != data["commit"] or git(root, "status", "--porcelain"):
            parser.error(f"{root} must be clean at {data['commit']}")
        for query, path, anchor in data["cases"]:
            lineno = anchor_line(root, path, anchor) if path else None
            arms = ["baseline", "candidate"]
            rng.shuffle(arms)
            row = dict(repo=name, query=query, path=path, line=lineno)
            for arm in arms:
                extra = ("--max-excerpt-bytes", str(cap))
                if args.precision and (arm == "candidate" or args.baseline_strong):
                    extra += ("--strong-only",)
                run = invoke(getattr(args, arm), root, query, max_file=1_000_000, extra=extra)
                paths = run["paths"]
                spans = run.get("spans", [])
                row[arm] = dict(run, no_answer=path is None,
                               rank=paths.index(path) + 1 if path in paths else None,
                               correct_span=any(p == path and start <= lineno <= end
                                                for p, start, end in spans) if path else False)
            rows.append(row)
    print(json.dumps(dict(
        cohort=("single-author precision probes, not a blind holdout" if args.precision else
                "single-author compact excerpt probes, not a blind holdout" if args.compact else
                "single-author transfer probes, not an independently adjudicated holdout"),
        pins={name: data["commit"] for name, data in manifest.items()},
        max_excerpt_bytes=cap,
        arms={"baseline": "strong-only" if args.baseline_strong else "normal", "candidate": "strong-only" if args.precision else "normal"},
        baseline_commit=git(args.baseline, "rev-parse", "HEAD"),
        candidate_commit=git(args.candidate, "rev-parse", "HEAD"),
        candidate_tracked_changes=bool(git(args.candidate, "status", "--porcelain", "-uno")),
        summary={arm: evaluate([row[arm] for row in rows]) for arm in ("baseline", "candidate")},
        observations=rows), indent=2))


if __name__ == "__main__":
    main()
