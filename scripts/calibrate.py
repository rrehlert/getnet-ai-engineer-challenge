"""Calibrate the `answer` Judge against human labels.

Usage:
  uv run python -m scripts.calibrate sample RESULTS_FILE [--n 40] [--seed 0]
  uv run python -m scripts.calibrate label [--labeller NAME]
  uv run python -m scripts.calibrate report RESULTS_FILE [LABELS_FILE] [--labeller NAME]
"""

import argparse
import json
import math
import random
import sys
from collections import Counter
from collections.abc import Callable, Iterable, Sequence
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
CALIBRATION_DIR = ROOT / "evals" / "calibration"
SET = CALIBRATION_DIR / "set.jsonl"
LABELS = CALIBRATION_DIR / "labels.jsonl"

PASS, FAIL = "pass", "fail"
JUDGE_PASS = 0.7  # `answer` Judge Score at or above which the Judge counts as a pass


def cohen_kappa(a: Sequence[str], b: Sequence[str]) -> float | None:
    """Cohen's κ of two raters on the same items; None when undefined (no items, or chance agreement is 1)."""
    n = len(a)
    if n == 0:
        return None
    observed = sum(x == y for x, y in zip(a, b, strict=True)) / n
    count_a, count_b = Counter(a), Counter(b)
    chance = sum(count_a[label] * count_b[label] for label in set(a) | set(b)) / (n * n)
    if chance == 1:
        return None
    return (observed - chance) / (1 - chance)


def _ranks(values: Sequence[float]) -> list[float]:
    """1-based ranks, ties get their average rank."""
    order = sorted(range(len(values)), key=lambda i: values[i])
    ranks = [0.0] * len(values)
    i = 0
    while i < len(order):
        j = i
        while j + 1 < len(order) and values[order[j + 1]] == values[order[i]]:
            j += 1
        for k in range(i, j + 1):
            ranks[order[k]] = (i + j) / 2 + 1
        i = j + 1
    return ranks


def spearman(a: Sequence[float], b: Sequence[float]) -> float | None:
    """Spearman's ρ (Pearson on average ranks); None with fewer than 2 items or a constant side."""
    if len(a) < 2:
        return None
    ra, rb = _ranks(a), _ranks(b)
    mean_a, mean_b = sum(ra) / len(ra), sum(rb) / len(rb)
    cov = sum((x - mean_a) * (y - mean_b) for x, y in zip(ra, rb, strict=True))
    var_a = sum((x - mean_a) ** 2 for x in ra)
    var_b = sum((y - mean_b) ** 2 for y in rb)
    if var_a == 0 or var_b == 0:
        return None
    return cov / math.sqrt(var_a * var_b)


def item_id(record: dict) -> str:
    """A run record's calibration id: `<scenario>.<run>`, stable across `--rejudge` (it keeps both)."""
    return f"{record['scenario']}.{record['run']}"


def judge_outcome(score: float) -> str:
    return PASS if score >= JUDGE_PASS else FAIL


def _rate(part: int, whole: int) -> float | None:
    return part / whole if whole else None


def labellers(labels: Sequence[dict]) -> list[str]:
    """Labellers by number of labels, most first (ties: first seen)."""
    counts = Counter(lab["labeller"] for lab in labels)
    return [name for name, _ in counts.most_common()]


def agreement(results: dict, labels: Sequence[dict], labeller: str | None = None) -> dict:
    """The `answer` Judge vs one labeller's labels (default: the one with most labels).

    Judge pass = answer Judge Score ≥ 0.7. False-pass rate: share of human fails the Judge passed;
    false-fail rate: share of human passes the Judge failed. Labels whose id has no judged run
    (failed run, other results file) are listed in `unmatched`.
    """
    verdicts = {
        item_id(r): r["verdicts"]["answer"]
        for r in results.get("runs", [])
        if r.get("error") is None and "answer" in r.get("verdicts", {})
    }
    labeller = labeller or next(iter(labellers(labels)), None)
    mine = [lab for lab in labels if lab["labeller"] == labeller]
    matched = [(verdicts[lab["id"]], lab) for lab in mine if lab["id"] in verdicts]
    judge = [judge_outcome(v["score"]) for v, _ in matched]
    human = [lab["grounded"] for _, lab in matched]
    pairs = Counter(zip(judge, human, strict=True))
    human_fail, human_pass = human.count(FAIL), human.count(PASS)
    return {
        "labeller": labeller,
        "items": len(matched),
        "unmatched": [lab["id"] for lab in mine if lab["id"] not in verdicts],
        "kappa": cohen_kappa(judge, human),
        "raw_agreement": _rate(sum(j == h for j, h in zip(judge, human, strict=True)), len(matched)),
        "confusion": {
            f"judge_{j}_human_{h}": pairs[(j, h)] for j in (PASS, FAIL) for h in (PASS, FAIL)
        },
        "false_pass_rate": _rate(pairs[(PASS, FAIL)], human_fail),
        "false_fail_rate": _rate(pairs[(FAIL, PASS)], human_pass),
        "spearman": spearman([v["score"] for v, _ in matched], [lab["score"] for _, lab in matched]),
        "disagreements": [
            {
                "id": lab["id"],
                "judge_score": v["score"],
                "judge_reason": v["reason"],
                "human_grounded": lab["grounded"],
                "human_score": lab["score"],
                "human_note": lab.get("note", ""),
                "unsupported_claims": lab.get("unsupported_claims", []),
            }
            for v, lab in matched
            if judge_outcome(v["score"]) != lab["grounded"]
        ],
        "human_human": human_human(labels),
    }


def _answered(results: dict) -> list[dict]:
    """Runs with a reply and an `answer` verdict; refuses records from before they kept Evidence."""
    runs = [r for r in results.get("runs", []) if r.get("error") is None and "answer" in r.get("verdicts", {})]
    if any("evidence" not in r for r in runs):
        raise ValueError("records lack the stored Evidence (a run from before records kept it): nothing to label against")
    return runs


def answer_category(record: dict) -> str:
    """Which `answer` Judge rubric applies: escalated (Handoff Brief), anonymous (no Merchant), else the Intent."""
    if record.get("handoff") is not None:
        return "escalated"
    if record.get("user_id") is None:
        return "anonymous"
    return record["intent"]


def _strata(record: dict) -> set[tuple[str, str]]:
    score = record["verdicts"]["answer"]["score"]
    strata = {
        ("plan_type", record.get("plan_type") or "single"),
        ("category", answer_category(record)),
        ("outcome", judge_outcome(score)),
    }
    if score == 0 and record.get("facts_ok") is True:
        strata.add(("outcome", "zero_with_facts_passing"))
    return strata


def _item(record: dict) -> dict:
    """What a labeller sees: no Judge Score, no Judge reason."""
    return {
        "id": item_id(record),
        "message": record["message"],
        "reply": record["answer"],
        "evidence": record["evidence"],
        "sources": record["sources"],
        "today": record["today"],
    }


def sample(results: dict, n: int = 40, seed: int = 0) -> list[dict]:
    """About `n` answered runs to label, shuffled, holding every plan type, every `answer` rubric
    category (Intent, escalated, anonymous) and every Judge outcome (pass, fail, 0.0 with facts passing).

    First one run per stratum value still missing (greedy, the run covering most missing values),
    then round-robin over (plan type, category, outcome) cells, preferring scenarios not yet picked.
    """
    rng = random.Random(seed)
    runs = _answered(results)
    rng.shuffle(runs)
    picked: list[dict] = []
    missing = set().union(*(_strata(r) for r in runs)) if runs else set()
    while missing and len(picked) < n:
        best = max((r for r in runs if r not in picked), key=lambda r: len(_strata(r) & missing))
        picked.append(best)
        missing -= _strata(best)
    cells: dict[tuple, list[dict]] = {}
    for r in runs:
        if r not in picked:
            key = tuple(sorted(s for s in _strata(r) if s[1] != "zero_with_facts_passing"))
            cells.setdefault(key, []).append(r)
    queues = list(cells.values())
    while len(picked) < n and any(queues):
        for queue in queues:
            if not queue or len(picked) >= n:
                continue
            seen = {r["scenario"] for r in picked}
            fresh = next((r for r in queue if r["scenario"] not in seen), queue[0])
            queue.remove(fresh)
            picked.append(fresh)
    rng.shuffle(picked)
    return [_item(r) for r in picked]


def human_human(labels: Sequence[dict]) -> dict | None:
    """κ between the two labellers with most labels, on the items both labelled: the Judge's ceiling."""
    names = labellers(labels)
    if len(names) < 2:
        return None
    first, second = names[:2]
    by_first = {lab["id"]: lab["grounded"] for lab in labels if lab["labeller"] == first}
    by_second = {lab["id"]: lab["grounded"] for lab in labels if lab["labeller"] == second}
    shared = [i for i in by_first if i in by_second]
    return {
        "labellers": [first, second],
        "items": len(shared),
        "kappa": cohen_kappa([by_first[i] for i in shared], [by_second[i] for i in shared]),
    }


# --- Files ---

def read_jsonl(path: Path) -> list[dict]:
    if not Path(path).exists():
        return []
    return [json.loads(line) for line in Path(path).read_text(encoding="utf-8").splitlines() if line.strip()]


def write_jsonl(path: Path, rows: Iterable[dict]) -> None:
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    Path(path).write_text("".join(json.dumps(r, ensure_ascii=False) + "\n" for r in rows), encoding="utf-8")


def _append_jsonl(path: Path, row: dict) -> None:
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    with Path(path).open("a", encoding="utf-8") as f:
        f.write(json.dumps(row, ensure_ascii=False) + "\n")


# --- Report text ---

def _pct(rate: float | None) -> str:
    return "n/a" if rate is None else f"{rate:.0%}"


def _num(value: float | None) -> str:
    return "n/a" if value is None else f"{value:.2f}"


def format_agreement(stats: dict) -> str:
    """κ, raw agreement, confusion matrix, false-pass/false-fail, Spearman, human-human κ, disagreements."""
    c = stats["confusion"]
    human_fails = c["judge_pass_human_fail"] + c["judge_fail_human_fail"]
    human_passes = c["judge_pass_human_pass"] + c["judge_fail_human_pass"]
    lines = [
        f"`answer` Judge vs {stats['labeller']}: {stats['items']} items (Judge pass = Score ≥ {JUDGE_PASS})",
        f"κ {_num(stats['kappa'])}, raw agreement {_pct(stats['raw_agreement'])}",
        "",
        "               human pass  human fail",
        f"  Judge pass   {c['judge_pass_human_pass']:>10}  {c['judge_pass_human_fail']:>10}",
        f"  Judge fail   {c['judge_fail_human_pass']:>10}  {c['judge_fail_human_fail']:>10}",
        "",
        f"false-pass {_pct(stats['false_pass_rate'])} ({c['judge_pass_human_fail']}/{human_fails} human fails)",
        f"false-fail {_pct(stats['false_fail_rate'])} ({c['judge_fail_human_pass']}/{human_passes} human passes)",
        f"Spearman {_num(stats['spearman'])} (Judge Score vs human score)",
    ]
    hh = stats.get("human_human")
    if hh:
        lines.append(
            f"human-human κ {_num(hh['kappa'])} ({' vs '.join(hh['labellers'])}, {hh['items']} items): the ceiling"
        )
    if stats["unmatched"]:
        lines.append(f"labels without a judged run: {', '.join(stats['unmatched'])}")
    if stats["disagreements"]:
        lines += ["", "disagreements"]
        for d in stats["disagreements"]:
            lines.append(f"  {d['id']}: Judge {d['judge_score']:.2f}, human {d['human_grounded']} {d['human_score']}")
            lines.append(f"    Judge: {d['judge_reason']}")
            claims = f" [unsupported: {'; '.join(d['unsupported_claims'])}]" if d["unsupported_claims"] else ""
            lines.append(f"    human: {d['human_note']}{claims}")
    return "\n".join(lines)


def calibration(results: dict, labels_path: Path = LABELS, labeller: str | None = None) -> dict:
    """The agreement stats of a results file's verdicts against a labels file."""
    return agreement(results, read_jsonl(labels_path), labeller)


# --- Label helper ---

SCORES = (0.0, 0.25, 0.5, 0.75, 1.0)


def _show_item(item: dict) -> str:
    evidence = "\n".join(f"  [{e.get('tool', '?')}] {e.get('content', '')}" for e in item["evidence"]) or "  (none)"
    sources = "\n".join(f"  {s}" for s in item["sources"]) or "  (none)"
    return (
        f"\n=== {item['id']} (today {item['today']}) ===\n"
        f"Message: {item['message']}\n\nReply:\n{item['reply']}\n\nSources:\n{sources}\n\nEvidence:\n{evidence}\n"
    )


def _ask_until(ask: Callable[[str], str], prompt: str, parse: Callable[[str], Any]) -> Any:
    while True:
        value = parse(ask(prompt).strip())
        if value is not None:
            return value


def _grounded(text: str) -> str | None:
    return {"p": PASS, PASS: PASS, "f": FAIL, FAIL: FAIL}.get(text.lower())


def _score(text: str) -> float | None:
    try:
        value = float(text)
    except ValueError:
        return None
    return value if value in SCORES else None


def label_items(
    set_path: Path = SET,
    labels_path: Path = LABELS,
    labeller: str = "",
    *,
    ask: Callable[[str], str] = input,
    show: Callable[[str], None] = print,
) -> list[dict]:
    """Prompt for each item of the set this labeller has not labelled yet; append each label as it is given."""
    done = {lab["id"] for lab in read_jsonl(labels_path) if lab["labeller"] == labeller}
    added = []
    for item in read_jsonl(set_path):
        if item["id"] in done:
            continue
        show(_show_item(item))
        row = {
            "id": item["id"],
            "labeller": labeller,
            "grounded": _ask_until(ask, "grounded? [p]ass / [f]ail: ", _grounded),
            "score": _ask_until(ask, "score (0, 0.25, 0.5, 0.75, 1): ", _score),
            "unsupported_claims": [c.strip() for c in ask("unsupported claims (';'-separated, empty: none): ").split(";")
                                   if c.strip()],
            "note": ask("note: ").strip(),
        }
        _append_jsonl(labels_path, row)
        added.append(row)
    return added


# --- CLI ---

def _display(path: Path) -> Path:
    return path.relative_to(ROOT) if path.is_relative_to(ROOT) else path


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Calibrate the `answer` Judge against human labels")
    commands = parser.add_subparsers(dest="command", required=True)
    sample_cmd = commands.add_parser("sample", help=f"write a stratified calibration set to {_display(SET)}")
    sample_cmd.add_argument("results", type=Path, metavar="RESULTS_FILE")
    sample_cmd.add_argument("--n", type=int, default=40)
    sample_cmd.add_argument("--seed", type=int, default=0)
    sample_cmd.add_argument("--out", type=Path, default=SET)
    label_cmd = commands.add_parser("label", help=f"label the set's items, appending to {_display(LABELS)}")
    label_cmd.add_argument("--labeller", required=True)
    label_cmd.add_argument("--set", type=Path, default=SET)
    label_cmd.add_argument("--labels", type=Path, default=LABELS)
    report_cmd = commands.add_parser("report", help="agreement of a results file's `answer` Judge with the labels")
    report_cmd.add_argument("results", type=Path, metavar="RESULTS_FILE")
    report_cmd.add_argument("labels", type=Path, nargs="?", default=LABELS, metavar="LABELS_FILE")
    report_cmd.add_argument("--labeller", help="whose labels to score the Judge on (default: most labels)")
    args = parser.parse_args(argv)

    if args.command == "label":
        added = label_items(args.set, args.labels, args.labeller)
        print(f"\n{len(added)} labels added to {_display(args.labels)}")
        return 0
    results = json.loads(args.results.read_text(encoding="utf-8"))
    if args.command == "sample":
        try:
            items = sample(results, n=args.n, seed=args.seed)
        except ValueError as exc:
            print(f"{args.results}: {exc}", file=sys.stderr)
            return 1
        write_jsonl(args.out, items)
        print(f"{len(items)} items written to {_display(args.out)}")
        return 0
    print(format_agreement(calibration(results, args.labels, args.labeller)))
    return 0


if __name__ == "__main__":
    sys.exit(main())
