"""Paired benchmark summaries reject incomplete and misleading artifacts."""

import json

import pytest

from evaluation.summarize_investigation_benchmark import summarize


def _result(path):
    case = {
        "case_id": "one",
        "expected_status": "supported",
        "expected_severity": "sev2",
    }
    for arm, latency, status in (
        ("baseline", 10, "inconclusive"),
        ("model", 100, "supported"),
        ("model_history", 120, "supported"),
    ):
        case[arm] = {
            "case_id": "one",
            "total_latency_ms": latency,
            "diagnostic_latency_ms": 2,
            "tool_call_count": 3,
            "diagnosis_model_calls": 0 if arm == "baseline" else 1,
            "diagnosis_status": status,
            "final_severity": "sev2",
            "citations_valid": True,
            "supporting_evidence_ids": ["one:health"] if status == "supported" else [],
            "diagnosis_failure_reason": None,
        }
    path.write_text(json.dumps({"cases": [case], "run": {"dataset_sha256": "a" * 64}}))
    return case


def test_summary_counts_quality_and_paired_latency(tmp_path):
    path = tmp_path / "result.json"
    _result(path)
    summary = summarize([path])
    assert summary["supported_cases"] == 1
    assert summary["arms"]["baseline"]["supported_status_hits"] == 0
    assert summary["arms"]["model"]["supported_status_hits"] == 1
    assert summary["arms"]["model"]["p95_ms"] == 100
    assert summary["paired_model_minus_baseline_ms"]["model"]["median"] == 90


def test_summary_rejects_mismatched_arm_and_negative_latency(tmp_path):
    path = tmp_path / "result.json"
    case = _result(path)
    case["model"]["case_id"] = "other"
    path.write_text(json.dumps({"cases": [case], "run": {"dataset_sha256": "a" * 64}}))
    with pytest.raises(ValueError, match="mismatched arm"):
        summarize([path])
    case["model"]["case_id"] = "one"
    case["model"]["total_latency_ms"] = -1
    path.write_text(json.dumps({"cases": [case], "run": {"dataset_sha256": "a" * 64}}))
    with pytest.raises(ValueError, match="timing"):
        summarize([path])


def test_summary_rejects_duplicate_case_across_files(tmp_path):
    first = tmp_path / "first.json"
    second = tmp_path / "second.json"
    _result(first)
    _result(second)
    with pytest.raises(ValueError, match="Duplicate case"):
        summarize([first, second])
