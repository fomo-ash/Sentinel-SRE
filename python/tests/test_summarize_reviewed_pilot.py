"""Reviewed pilot timing and quality have separate denominators."""

import json

from evaluation.summarize_reviewed_pilot import summarize


def test_reviewed_pilot_excludes_uncertain_grade_but_keeps_latency(tmp_path):
    for case_id, latency in (("healthy", 10), ("fault", 30)):
        report = {
            "incident": {"id": f"diag-{case_id}", "service": "api", "summary": "API"},
            "evidence": [
                {
                    "id": f"diag-{case_id}:health:api",
                    "incident_id": f"diag-{case_id}",
                    "service": "api",
                    "kind": "health",
                    "source_ref": "local:health/api",
                    "observed_at": "2026-12-19T00:00:00Z",
                    "observation": "unhealthy",
                }
            ],
            "diagnostic_failures": [],
            "quality_notes": [],
            "hypothesis_assessments": [],
            "next_checks": [],
        }
        (tmp_path / f"{case_id}.json").write_text(json.dumps(report))
    (tmp_path / "labels.jsonl").write_text(
        "\n".join(
            json.dumps(
                {
                    "case_id": case_id,
                    "expected_components": [],
                    "label_reason": "Controlled state",
                }
            )
            for case_id in ("healthy", "fault")
        )
    )
    results = tmp_path / "results.jsonl"
    results.write_text(
        "\n".join(
            json.dumps(
                {
                    "case_id": case_id,
                    "expected_components": [],
                    "candidates": [],
                    "baseline_hypothesis_count": 0,
                    "hypothesis_count": 0,
                    "abstained": True,
                    "model_failure": None,
                    "latency_ms": latency,
                }
            )
            for case_id, latency in (("healthy", 10), ("fault", 30))
        )
    )
    reviews = tmp_path / "reviews.jsonl"
    reviews.write_text(
        "\n".join(
            json.dumps(
                {
                    "case_id": case_id,
                    "reviewer_id": "reviewer",
                    "label_verdict": verdict,
                    "reason": "Observed controlled state",
                    "judgments": [],
                }
            )
            for case_id, verdict in (("healthy", "confirmed"), ("fault", "uncertain"))
        )
    )
    summary = summarize(tmp_path, results, reviews)
    assert summary["reviewed_case_count"] == 1
    assert summary["model_abstentions_on_confirmed_cases"] == 1
    assert summary["latency_sample_count_all_cases"] == 2
    assert summary["median_model_latency_ms_all_cases"] == 20
    assert summary["p95_model_latency_ms_all_cases"] == 30
