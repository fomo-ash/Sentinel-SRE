"""Summarize a reviewed live pilot without treating it as a production benchmark."""

import argparse
import hashlib
import json
import math
import statistics
from pathlib import Path

from evaluation.review_live_hypotheses import load_results, score_reviews


def summarize(directory: Path, results_path: Path, reviews_path: Path) -> dict:
    """Use the strict review validator, then report model-only timing scope."""
    review = score_reviews(directory, results_path, reviews_path)
    _, results = load_results(directory, results_path)
    latencies = [row.get("latency_ms") for row in results.values()]
    if any(
        isinstance(value, bool)
        or not isinstance(value, (int, float))
        or not math.isfinite(value)
        or value < 0
        for value in latencies
    ):
        raise ValueError("Invalid model suggestion latency")
    ordered = sorted(latencies)
    return {
        "scope": "optional_model_suggestion_only; excludes diagnostic reads and graph",
        "case_count": review["case_count"],
        "results_sha256": hashlib.sha256(results_path.read_bytes()).hexdigest(),
        "reviews_sha256": hashlib.sha256(reviews_path.read_bytes()).hexdigest(),
        "reviewed_case_count": review["graded_case_count"],
        "label_verdicts": review["label_verdicts"],
        "model_failures_on_confirmed_cases": review["model_failures"],
        "model_abstentions_on_confirmed_cases": review["model_abstentions"],
        "arms": review["arms"],
        "latency_sample_count_all_cases": len(ordered),
        "median_model_latency_ms_all_cases": round(statistics.median(ordered), 2),
        "p95_model_latency_ms_all_cases": round(
            ordered[math.ceil(0.95 * len(ordered)) - 1], 2
        ),
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path)
    parser.add_argument("results", type=Path)
    parser.add_argument("reviews", type=Path)
    args = parser.parse_args()
    print(json.dumps(summarize(args.directory, args.results, args.reviews), indent=2))


if __name__ == "__main__":
    main()
