"""Human review uses blinded packets and complete candidate judgments."""

import json

import pytest

from evaluation.evaluate_live_hypotheses import evaluate
from evaluation.review_live_hypotheses import (
    make_packet,
    make_review_template,
    score_reviews,
)


def _fixture(tmp_path):
    report = {
        "incident": {
            "id": "diag-redis",
            "service": "api",
            "summary": "API unavailable",
        },
        "evidence": [
            {
                "id": "diag-redis:health:redis",
                "incident_id": "diag-redis",
                "service": "api",
                "kind": "health",
                "source_ref": "prometheus:redis",
                "observed_at": "2026-12-18T10:00:00Z",
                "observation": "unhealthy: Dependency redis health query returned 0.",
            }
        ],
        "diagnostic_failures": [],
        "hypothesis_assessments": [
            {
                "cause": "Redis may be unavailable.",
                "status": "plausible",
                "supporting_evidence_ids": ["diag-redis:health:redis"],
            }
        ],
        "next_checks": [
            {"component": "redis", "read": "health", "distinguishes": "Reachability"}
        ],
    }
    (tmp_path / "redis.json").write_text(json.dumps(report))
    (tmp_path / "labels.jsonl").write_text(
        json.dumps(
            {
                "case_id": "redis",
                "expected_components": ["redis"],
                "label_reason": "Controlled Redis stop",
            }
        )
    )

    class Model:
        def invoke(self, payload):
            assert "label_reason" not in payload
            return {
                "hypotheses": [
                    {
                        "cause": "Redis connection is unavailable.",
                        "supporting_evidence_ids": ["diag-redis:health:redis"],
                        "next_check": {
                            "component": "redis",
                            "kind": "health",
                            "distinguishes": "Whether Redis recovers.",
                        },
                    }
                ]
            }

    results = tmp_path / "results.jsonl"
    results.write_text(
        "\n".join(json.dumps(row) for row in evaluate(tmp_path, Model()))
    )
    return results


def _review(packet, verdict="confirmed"):
    return {
        "case_id": "redis",
        "reviewer_id": "reviewer-2",
        "label_verdict": verdict,
        "reason": "Reviewed the controlled fault and report evidence.",
        "judgments": [
            {
                "candidate_id": item["candidate_id"],
                "cause_grade": "plausible",
                "check_grade": "useful",
                "reason": "The check is relevant but does not prove root cause.",
            }
            for item in packet["candidates"]
        ],
    }


def test_packet_hides_labels_and_source_and_scores_both_arms(tmp_path):
    results = _fixture(tmp_path)
    [packet] = make_packet(tmp_path, results)
    assert "expected_components" not in json.dumps(packet)
    assert "label_reason" not in json.dumps(packet)
    assert all("source" not in item for item in packet["candidates"])
    assert len(packet["candidates"]) == 2
    [template] = make_review_template(tmp_path, results)
    assert [item["candidate_id"] for item in template["judgments"]] == [
        item["candidate_id"] for item in packet["candidates"]
    ]
    assert template["reviewer_id"] == ""
    reviews = tmp_path / "reviews.jsonl"
    reviews.write_text(json.dumps(_review(packet)))

    summary = score_reviews(tmp_path, results, reviews)
    assert summary["graded_case_count"] == 1
    assert summary["arms"]["baseline"]["candidate_count"] == 1
    assert summary["arms"]["model"]["candidate_count"] == 1
    assert summary["arms"]["model"]["check_grades"]["useful"] == 1


def test_disputed_label_is_excluded_from_quality_counts(tmp_path):
    results = _fixture(tmp_path)
    [packet] = make_packet(tmp_path, results)
    reviews = tmp_path / "reviews.jsonl"
    review = _review(packet, "disputed")
    review["judgments"] = []
    reviews.write_text(json.dumps(review))

    summary = score_reviews(tmp_path, results, reviews)
    assert summary["label_verdicts"]["disputed"] == 1
    assert summary["graded_case_count"] == 0
    assert summary["arms"]["model"]["candidate_count"] == 0


def test_missing_or_repeated_candidate_judgments_fail(tmp_path):
    results = _fixture(tmp_path)
    [packet] = make_packet(tmp_path, results)
    reviews = tmp_path / "reviews.jsonl"
    review = _review(packet)
    review["judgments"] = review["judgments"][:1]
    reviews.write_text(json.dumps(review))
    with pytest.raises(ValueError, match="Invalid candidate judgments"):
        score_reviews(tmp_path, results, reviews)

    review["judgments"] = [review["judgments"][0]] * 2
    reviews.write_text(json.dumps(review))
    with pytest.raises(ValueError, match="Invalid candidate judgments"):
        score_reviews(tmp_path, results, reviews)


def test_changed_result_label_fails_before_packet_generation(tmp_path):
    results = _fixture(tmp_path)
    row = json.loads(results.read_text())
    row["expected_components"] = ["postgres"]
    results.write_text(json.dumps(row))

    with pytest.raises(ValueError, match="Invalid evaluation result"):
        make_packet(tmp_path, results)
