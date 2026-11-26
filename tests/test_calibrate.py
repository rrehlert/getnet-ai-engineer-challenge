import json

import pytest

from scripts.calibrate import (
    agreement,
    cohen_kappa,
    format_agreement,
    label_items,
    main,
    read_jsonl,
    sample,
    write_jsonl,
)


def test_kappa_is_one_on_perfect_agreement():
    a = ["pass", "fail", "pass", "fail"]
    assert cohen_kappa(a, a) == 1.0


def test_kappa_is_zero_when_agreement_is_only_chance():
    # The Judge always passes: raw agreement 50% equals chance agreement.
    judge = ["pass", "pass", "pass", "pass"]
    human = ["pass", "fail", "pass", "fail"]
    assert cohen_kappa(judge, human) == 0.0


def test_kappa_on_a_worked_example():
    # 10 items: both pass 4, both fail 3, Judge pass/human fail 2, Judge fail/human pass 1.
    # po = 0.7; Judge pass 0.6, human pass 0.5; pe = 0.6*0.5 + 0.4*0.5 = 0.5; κ = 0.2/0.5 = 0.4
    judge = ["pass"] * 4 + ["fail"] * 3 + ["pass"] * 2 + ["fail"]
    human = ["pass"] * 4 + ["fail"] * 3 + ["fail"] * 2 + ["pass"]
    assert cohen_kappa(judge, human) == pytest.approx(0.4)


def test_kappa_is_undefined_when_both_raters_use_one_label():
    assert cohen_kappa(["pass", "pass"], ["pass", "pass"]) is None
    assert cohen_kappa([], []) is None


def run(scenario, run_no=1, *, answer_score, reason="judge reason", error=None, **extra):
    """A run record as the eval runner writes it (only the fields calibration reads)."""
    return {
        "scenario": scenario,
        "run": run_no,
        "message": f"message {scenario}",
        "intent": "knowledge",
        "answer": f"reply {scenario}",
        "error": error,
        "verdicts": {} if error else {"answer": {"score": answer_score, "reason": reason}},
        **extra,
    }


def label(item_id, grounded, score, labeller="ana", claims=(), note="human note"):
    return {
        "id": item_id,
        "labeller": labeller,
        "grounded": grounded,
        "score": score,
        "unsupported_claims": list(claims),
        "note": note,
    }


def test_agreement_joins_judge_verdicts_with_labels():
    # Judge pass = answer score >= 0.7.
    results = {
        "runs": [
            run("a", answer_score=1.0),  # both pass
            run("b", answer_score=0.0),  # both fail
            run("c", answer_score=0.75, reason="all claims supported"),  # false pass
            run("d", answer_score=0.5, reason="omits the fee"),  # false fail
            run("e", answer_score=0.9),  # not labelled: left out
        ]
    }
    labels = [
        label("a.1", "pass", 1),
        label("b.1", "fail", 0),
        label("c.1", "fail", 0.25, claims=["fee is R$ 10"], note="fee not in Evidence"),
        label("d.1", "pass", 0.75),
    ]
    stats = agreement(results, labels)
    assert stats["items"] == 4
    assert stats["raw_agreement"] == 0.5
    assert stats["kappa"] == 0.0
    assert stats["confusion"] == {
        "judge_pass_human_pass": 1,
        "judge_pass_human_fail": 1,
        "judge_fail_human_pass": 1,
        "judge_fail_human_fail": 1,
    }
    # False-pass: share of human fails the Judge passed; false-fail: share of human passes it failed.
    assert stats["false_pass_rate"] == 0.5
    assert stats["false_fail_rate"] == 0.5
    assert [d["id"] for d in stats["disagreements"]] == ["c.1", "d.1"]
    false_pass = stats["disagreements"][0]
    assert false_pass["judge_score"] == 0.75
    assert false_pass["judge_reason"] == "all claims supported"
    assert false_pass["human_score"] == 0.25
    assert false_pass["human_note"] == "fee not in Evidence"
    assert false_pass["unsupported_claims"] == ["fee is R$ 10"]


def test_agreement_rates_when_the_judge_matches_the_human():
    results = {"runs": [run("a", answer_score=0.7), run("b", answer_score=0.69)]}
    stats = agreement(results, [label("a.1", "pass", 1), label("b.1", "fail", 0.5)])
    assert stats["kappa"] == 1.0
    assert stats["raw_agreement"] == 1.0
    assert stats["false_pass_rate"] == 0.0
    assert stats["false_fail_rate"] == 0.0
    assert stats["disagreements"] == []


def test_agreement_spearman_on_graded_scores():
    results = {"runs": [run("a", answer_score=0.2), run("b", answer_score=0.5), run("c", answer_score=0.9)]}
    same_order = [label("a.1", "fail", 0), label("b.1", "fail", 0.5), label("c.1", "pass", 1)]
    reversed_order = [label("a.1", "pass", 1), label("b.1", "fail", 0.5), label("c.1", "fail", 0)]
    assert agreement(results, same_order)["spearman"] == pytest.approx(1.0)
    assert agreement(results, reversed_order)["spearman"] == pytest.approx(-1.0)


def test_agreement_skips_unjudged_runs_and_unknown_ids():
    results = {"runs": [run("a", answer_score=1.0), run("b", answer_score=None, error="rate_limited")]}
    stats = agreement(results, [label("a.1", "pass", 1), label("b.1", "fail", 0), label("zz.9", "pass", 1)])
    assert stats["items"] == 1
    assert stats["unmatched"] == ["b.1", "zz.9"]
    # No human fail among the matched items: the false-pass rate is undefined.
    assert stats["false_pass_rate"] is None


def test_agreement_with_two_labellers_adds_human_human_kappa():
    results = {"runs": [run(s, answer_score=1.0) for s in "abcd"]}
    ana = [label(f"{s}.1", g, 1, labeller="ana") for s, g in zip("abcd", ["pass", "fail", "pass", "fail"], strict=True)]
    # Bia relabels three of Ana's items blind and agrees on all three.
    bia = [label(f"{s}.1", g, 1, labeller="bia") for s, g in zip("abc", ["pass", "fail", "pass"], strict=True)]
    stats = agreement(results, ana + bia)
    assert stats["labeller"] == "ana"  # the labeller with most labels
    assert stats["items"] == 4
    assert stats["human_human"] == {"labellers": ["ana", "bia"], "items": 3, "kappa": 1.0}


def test_agreement_with_one_labeller_has_no_human_human_kappa():
    results = {"runs": [run("a", answer_score=1.0)]}
    assert agreement(results, [label("a.1", "pass", 1)])["human_human"] is None


def full_run(scenario, run_no=1, *, intent="support", plan_type="single", score=1.0, facts_ok=True,
             user_id="m1", handoff=None, error=None):
    """A run record with the Judges' inputs, as the runner writes it since records keep Evidence."""
    return {
        **run(scenario, run_no, answer_score=score, error=error, intent=intent, plan_type=plan_type,
              facts_ok=facts_ok, user_id=user_id, handoff=handoff),
        "sources": [f"https://example.com/{scenario}"],
        "evidence": [{"tool": "search_corpus", "content": f"evidence {scenario}"}],
        "today": "2026-11-25",
    }


def pool():
    """Many common runs plus one rare run per stratum the sample must still contain."""
    runs = []
    for i in range(30):
        runs.append(full_run(f"k{i}", intent="knowledge", score=0.25 if i % 3 else 1.0, facts_ok=None))
        runs.append(full_run(f"s{i}", score=0.5 if i % 2 else 1.0))
    runs += [
        full_run("par", plan_type="parallel"),
        full_run("dep", plan_type="dependent", score=0.0, facts_ok=True),  # the harsh 0.0 with facts passing
        full_run("anon", intent="support", user_id=None),
        full_run("esc", intent="human", handoff={"summary": "x"}),
        full_run("err", error="rate_limited"),
    ]
    return {"runs": runs}


def test_sample_is_stratified():
    items = sample(pool(), n=40, seed=1)
    ids = {item["id"] for item in items}
    assert len(items) == 40
    assert {"par.1", "dep.1", "anon.1", "esc.1"} <= ids  # every plan type, every Intent, the 0.0-facts-pass case
    assert "err.1" not in ids  # a failed run has no reply to label
    assert any(i.startswith("k") for i in ids) and any(i.startswith("s") for i in ids)


def test_sample_leaks_no_judge_score():
    for item in sample(pool(), n=40):
        assert set(item) == {"id", "message", "reply", "evidence", "sources", "today"}
    item = next(i for i in sample(pool(), n=40) if i["id"] == "dep.1")
    assert item["reply"] == "reply dep"
    assert item["evidence"] == [{"tool": "search_corpus", "content": "evidence dep"}]
    assert item["sources"] == ["https://example.com/dep"]
    assert item["today"] == "2026-11-25"


def test_sample_is_reproducible_and_capped_by_the_pool():
    assert sample(pool(), n=40, seed=3) == sample(pool(), n=40, seed=3)
    assert len(sample(pool(), n=500)) == 64  # every answered run


def test_sample_refuses_records_without_evidence():
    old = {"runs": [run("a", answer_score=1.0)]}  # from before records kept Evidence
    with pytest.raises(ValueError, match="Evidence"):
        sample(old, n=40)


def test_format_agreement_prints_kappa_rates_matrix_and_disagreements():
    results = {"runs": [run("a", answer_score=1.0), run("c", answer_score=0.75, reason="all claims supported")]}
    labels = [label("a.1", "pass", 1), label("c.1", "fail", 0.25, claims=["fee is R$ 10"], note="fee not in Evidence")]
    text = format_agreement(agreement(results, labels))
    assert "κ 0.00" in text
    assert "raw agreement 50%" in text
    assert "false-pass 100% (1/1 human fails)" in text
    assert "false-fail 0% (0/1 human passes)" in text
    assert "c.1" in text and "all claims supported" in text and "fee not in Evidence" in text
    assert "fee is R$ 10" in text


def test_format_agreement_shows_undefined_values():
    results = {"runs": [run("a", answer_score=1.0)]}
    text = format_agreement(agreement(results, [label("a.1", "pass", 1)]))
    assert "κ n/a" in text
    assert "Spearman n/a" in text


def test_label_helper_prompts_each_unlabelled_item_and_appends_jsonl(tmp_path):
    set_path, labels_path = tmp_path / "set.jsonl", tmp_path / "labels.jsonl"
    write_jsonl(set_path, sample(pool(), n=3))
    ids = [item["id"] for item in read_jsonl(set_path)]
    write_jsonl(labels_path, [label(ids[0], "pass", 1, labeller="ana")])  # already labelled by ana
    answers = iter([
        "f", "0.25", "fee is R$ 10; settles tomorrow", "fee not in Evidence",  # item 2
        "x", "p", "0.3", "1", "", "",  # item 3: bad inputs are asked again
    ])
    shown = []
    added = label_items(set_path, labels_path, "ana", ask=lambda prompt: next(answers), show=shown.append)
    assert [lab["id"] for lab in added] == ids[1:]
    assert added[0] == {
        "id": ids[1], "labeller": "ana", "grounded": "fail", "score": 0.25,
        "unsupported_claims": ["fee is R$ 10", "settles tomorrow"], "note": "fee not in Evidence",
    }
    assert added[1]["grounded"] == "pass" and added[1]["score"] == 1.0 and added[1]["unsupported_claims"] == []
    assert len(read_jsonl(labels_path)) == 3
    assert not any("score" in line.lower() and "judge" in line.lower() for line in shown)


def test_cli_sample_and_report(tmp_path, capsys):
    results_path = tmp_path / "results.json"
    results_path.write_text(json.dumps(pool()), encoding="utf-8")
    set_path, labels_path = tmp_path / "set.jsonl", tmp_path / "labels.jsonl"
    assert main(["sample", str(results_path), "--n", "5", "--out", str(set_path)]) == 0
    items = read_jsonl(set_path)
    assert len(items) == 5
    write_jsonl(labels_path, [label(item["id"], "pass", 1) for item in items])
    assert main(["report", str(results_path), str(labels_path)]) == 0
    assert "raw agreement" in capsys.readouterr().out


def test_cli_sample_refuses_a_results_file_without_evidence(tmp_path, capsys):
    results_path = tmp_path / "old.json"
    results_path.write_text(json.dumps({"runs": [run("a", answer_score=1.0)]}), encoding="utf-8")
    set_path = tmp_path / "set.jsonl"
    assert main(["sample", str(results_path), "--out", str(set_path)]) == 1
    assert not set_path.exists()
    assert "Evidence" in capsys.readouterr().err


def test_judge_pass_uses_the_review_flag_threshold():
    from app.judge import FLAG_BELOW
    from scripts.calibrate import judge_outcome

    assert judge_outcome(FLAG_BELOW) == "pass"
    assert judge_outcome(FLAG_BELOW - 0.01) == "fail"
