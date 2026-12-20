"""The cross-tool benchmark must count only verifiable, paired runs."""

import hashlib
import json

import pytest

from evaluation.compare_incident_tools import summarize


def _write_json(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value), encoding="utf-8")
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _write_rows(path, rows):
    path.write_text("\n".join(json.dumps(row) for row in rows) + "\n", encoding="utf-8")


def _case(root, case_id="checkout-one", role="heldout"):
    digest = _write_json(root / "cases" / f"{case_id}.json", {"incident": case_id})
    row = {
        "case_id": case_id,
        "app": "checkout",
        "role": role,
        "evidence_sha256": digest,
    }
    _write_rows(root / "cases.jsonl", [row])
    return row


def _run(root, case, tool, elapsed, *, status="success", cause=True, check=True):
    if status == "failure":
        cause = check = False
    digest = _write_json(
        root / "outputs" / tool / f"{case['case_id']}.json",
        {"status": status, "tool": tool},
    )
    return {
        "case_id": case["case_id"],
        "tool": tool,
        "evidence_sha256": case["evidence_sha256"],
        "output_sha256": digest,
        "elapsed_ms": elapsed,
        "status": status,
        "cause_present": cause,
        "next_check_present": check,
    }


def test_missing_competitor_is_unmeasured(tmp_path):
    case = _case(tmp_path)
    _write_rows(tmp_path / "runs.jsonl", [_run(tmp_path, case, "sentinel", 100)])

    heldout = summarize(tmp_path)["roles"]["heldout"]
    assert heldout["tools"]["sentinel"]["latency_p50_ms"] == 100
    assert heldout["tools"]["incident_io"]["latency_p50_ms"] is None
    assert heldout["paired"]["incident_io"] == {
        "cases": 0,
        "sentinel_faster_cases": 0,
        "median_competitor_minus_sentinel_ms": None,
    }


def test_paired_latency_and_confirmed_quality(tmp_path):
    case = _case(tmp_path)
    runs = [
        _run(tmp_path, case, "sentinel", 100),
        _run(tmp_path, case, "incident_io", 160),
        _run(tmp_path, case, "resolve_ai", 90, status="failure"),
    ]
    _write_rows(tmp_path / "runs.jsonl", runs)
    _write_rows(
        tmp_path / "reviews.jsonl",
        [
            {
                "case_id": case["case_id"],
                "tool": "sentinel",
                "reviewer_id": "reviewer-a",
                "label_verdict": "confirmed",
                "cause_grade": "plausible",
                "check_grade": "useful",
                "reason": "Current evidence supports checking the provider.",
            },
            {
                "case_id": case["case_id"],
                "tool": "incident_io",
                "reviewer_id": "reviewer-a",
                "label_verdict": "confirmed",
                "cause_grade": "unsupported",
                "check_grade": "not_useful",
                "reason": "The proposed cause lacks a matching observation.",
            },
        ],
    )

    heldout = summarize(tmp_path)["roles"]["heldout"]
    assert heldout["paired"]["incident_io"] == {
        "cases": 1,
        "sentinel_faster_cases": 1,
        "median_competitor_minus_sentinel_ms": 60,
    }
    assert heldout["paired"]["resolve_ai"]["cases"] == 0
    assert heldout["tools"]["resolve_ai"]["failures"] == 1
    assert heldout["tools"]["sentinel"]["useful_next_checks"] == 1
    assert heldout["tools"]["incident_io"]["unsupported_causes"] == 1


def test_rejects_changed_evidence_and_duplicate_runs(tmp_path):
    case = _case(tmp_path)
    row = _run(tmp_path, case, "sentinel", 100)
    _write_rows(tmp_path / "runs.jsonl", [row, row])
    with pytest.raises(ValueError, match="duplicate"):
        summarize(tmp_path)

    _write_rows(tmp_path / "runs.jsonl", [row])
    _write_json(tmp_path / "cases" / "checkout-one.json", {"incident": "changed"})
    with pytest.raises(ValueError, match="evidence digest"):
        summarize(tmp_path)


def test_rejects_invalid_latency_and_unmatched_review(tmp_path):
    case = _case(tmp_path)
    row = _run(tmp_path, case, "sentinel", True)
    _write_rows(tmp_path / "runs.jsonl", [row])
    with pytest.raises(ValueError, match="tool run"):
        summarize(tmp_path)

    row["elapsed_ms"] = 100
    _write_rows(tmp_path / "runs.jsonl", [row])
    _write_rows(
        tmp_path / "reviews.jsonl",
        [
            {
                "case_id": case["case_id"],
                "tool": "incident_io",
                "reviewer_id": "reviewer-a",
                "label_verdict": "confirmed",
                "cause_grade": "not_applicable",
                "check_grade": "not_applicable",
                "reason": "No output.",
            }
        ],
    )
    with pytest.raises(ValueError, match="review"):
        summarize(tmp_path)
