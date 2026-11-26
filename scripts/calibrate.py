"""Calibrate the `answer` Judge against human labels.

Usage:
  uv run python -m scripts.calibrate sample RESULTS_FILE [--n 40] [--seed 0]
  uv run python -m scripts.calibrate label [--labeller NAME]
  uv run python -m scripts.calibrate report RESULTS_FILE [LABELS_FILE] [--labeller NAME]
"""

import math
import random
from collections import Counter
from collections.abc import Sequence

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
