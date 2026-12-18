"""Prepare blinded live-suggestion reviews and aggregate human judgments."""

import argparse
import json
import re
from pathlib import Path

from evaluation.evaluate_live_hypotheses import load_cases

_CANDIDATE_ID = re.compile(r"[0-9a-f]{20}\Z")
_CAUSE_GRADES = {"supported", "plausible", "unsupported", "uncertain"}
_CHECK_GRADES = {"useful", "not_useful", "uncertain", "not_applicable"}
_VERDICTS = {"confirmed", "disputed", "uncertain"}


def _jsonl(path: Path, limit: int) -> list[dict]:
    if path.is_symlink() or path.stat().st_size > limit:
        raise ValueError(f"Invalid or oversized file: {path.name}")
    rows = [
        json.loads(line)
        for line in path.read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]
    if not rows or any(not isinstance(row, dict) for row in rows):
        raise ValueError(f"Invalid or empty file: {path.name}")
    return rows


def load_results(
    directory: Path, results_path: Path
) -> tuple[list[tuple[dict, dict]], dict]:
    cases = load_cases(directory)
    labels = {label["case_id"]: label for label, _ in cases}
    results = {}
    for row in _jsonl(results_path, 1_000_000):
        case_id = row.get("case_id")
        candidates = row.get("candidates")
        if (
            not isinstance(case_id, str)
            or case_id not in labels
            or case_id in results
            or row.get("expected_components") != labels[case_id]["expected_components"]
            or not isinstance(candidates, list)
            or len(candidates) > 6
            or any(
                not isinstance(item, dict)
                or not isinstance(item.get("candidate_id"), str)
                or not _CANDIDATE_ID.fullmatch(item["candidate_id"])
                or item.get("source") not in ("baseline", "model")
                or not isinstance(item.get("cause"), str)
                or not item["cause"]
                or not isinstance(item.get("supporting_evidence_ids"), list)
                or not isinstance(item.get("contradicting_evidence_ids"), list)
                or item.get("next_check") is not None
                and not isinstance(item["next_check"], dict)
                for item in candidates
            )
            or len({item["candidate_id"] for item in candidates}) != len(candidates)
            or row.get("baseline_hypothesis_count")
            != sum(item["source"] == "baseline" for item in candidates)
            or row.get("hypothesis_count")
            != sum(item["source"] == "model" for item in candidates)
            or not isinstance(row.get("abstained"), bool)
            or (
                row.get("model_failure") is not None
                and any(item["source"] == "model" for item in candidates)
            )
        ):
            raise ValueError("Invalid evaluation result")
        results[case_id] = row
    if set(results) != set(labels):
        raise ValueError("Evaluation results do not cover every case")
    return cases, results


def make_packet(directory: Path, results_path: Path) -> list[dict]:
    """Expose evidence and candidates without labels or candidate source."""
    cases, results = load_results(directory, results_path)
    return [
        {
            "case_id": label["case_id"],
            "incident": report["incident"],
            "evidence": report["evidence"],
            "quality_notes": report.get("quality_notes", []),
            "candidates": [
                {key: value for key, value in candidate.items() if key != "source"}
                for candidate in sorted(
                    results[label["case_id"]]["candidates"],
                    key=lambda item: item["candidate_id"],
                )
            ],
        }
        for label, report in cases
    ]


def make_review_template(directory: Path, results_path: Path) -> list[dict]:
    """Create one editable review row per case and candidate."""
    return [
        {
            "case_id": row["case_id"],
            "reviewer_id": "",
            "label_verdict": "uncertain",
            "reason": "",
            "judgments": [
                {
                    "candidate_id": item["candidate_id"],
                    "cause_grade": "uncertain",
                    "check_grade": (
                        "uncertain"
                        if item["next_check"] is not None
                        else "not_applicable"
                    ),
                    "reason": "",
                }
                for item in row["candidates"]
            ],
        }
        for row in make_packet(directory, results_path)
    ]


def score_reviews(directory: Path, results_path: Path, reviews_path: Path) -> dict:
    """Count only cases whose reviewer confirmed the hidden label."""
    cases, results = load_results(directory, results_path)
    case_ids = {label["case_id"] for label, _ in cases}
    reviews = {}
    for review in _jsonl(reviews_path, 256_000):
        case_id = review.get("case_id")
        if (
            not isinstance(case_id, str)
            or case_id not in case_ids
            or case_id in reviews
            or not isinstance(review.get("reviewer_id"), str)
            or not review["reviewer_id"].strip()
            or review.get("label_verdict") not in _VERDICTS
            or not isinstance(review.get("reason"), str)
            or not review["reason"].strip()
            or not isinstance(review.get("judgments"), list)
        ):
            raise ValueError("Invalid case review")
        candidates = {
            item["candidate_id"]: item for item in results[case_id]["candidates"]
        }
        judgments = review["judgments"]
        if (review["label_verdict"] == "confirmed" or judgments) and (
            len(judgments) != len(candidates)
            or any(
                not isinstance(item, dict)
                or item.get("candidate_id") not in candidates
                or item.get("cause_grade") not in _CAUSE_GRADES
                or item.get("check_grade") not in _CHECK_GRADES
                or not isinstance(item.get("reason"), str)
                or not item["reason"].strip()
                or (candidates[item["candidate_id"]]["next_check"] is None)
                != (item["check_grade"] == "not_applicable")
                for item in judgments
            )
            or len({item["candidate_id"] for item in judgments}) != len(judgments)
        ):
            raise ValueError("Invalid candidate judgments")
        reviews[case_id] = review
    if set(reviews) != case_ids:
        raise ValueError("Reviews do not cover every case")

    summary = {
        "case_count": len(cases),
        "label_verdicts": {verdict: 0 for verdict in sorted(_VERDICTS)},
        "graded_case_count": 0,
        "model_failures": 0,
        "model_abstentions": 0,
        "arms": {
            arm: {
                "candidate_count": 0,
                "cause_grades": {grade: 0 for grade in sorted(_CAUSE_GRADES)},
                "check_grades": {grade: 0 for grade in sorted(_CHECK_GRADES)},
            }
            for arm in ("baseline", "model")
        },
    }
    for case_id, review in reviews.items():
        verdict = review["label_verdict"]
        summary["label_verdicts"][verdict] += 1
        if verdict != "confirmed":
            continue
        summary["graded_case_count"] += 1
        row = results[case_id]
        summary["model_failures"] += row.get("model_failure") is not None
        summary["model_abstentions"] += row.get("abstained") is True
        candidates = {item["candidate_id"]: item for item in row["candidates"]}
        for judgment in review["judgments"]:
            arm = summary["arms"][candidates[judgment["candidate_id"]]["source"]]
            arm["candidate_count"] += 1
            arm["cause_grades"][judgment["cause_grade"]] += 1
            arm["check_grades"][judgment["check_grade"]] += 1
    return summary


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("directory", type=Path)
    parser.add_argument("results", type=Path)
    parser.add_argument("--packet", action="store_true")
    parser.add_argument("--template", action="store_true")
    parser.add_argument("--reviews", type=Path)
    args = parser.parse_args()
    if sum((args.packet, args.template, args.reviews is not None)) != 1:
        parser.error("Choose exactly one of --packet, --template, or --reviews")
    if args.packet:
        for row in make_packet(args.directory, args.results):
            print(json.dumps(row))
    elif args.template:
        for row in make_review_template(args.directory, args.results):
            print(json.dumps(row))
    else:
        print(json.dumps(score_reviews(args.directory, args.results, args.reviews)))


if __name__ == "__main__":
    main()
