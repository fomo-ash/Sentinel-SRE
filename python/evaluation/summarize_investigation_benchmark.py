"""Summarize paired investigation results without hiding small denominators."""

import argparse
import hashlib
import json
import math
import re
import statistics
from pathlib import Path

ARMS = ("baseline", "model", "model_history")
_DIGEST = re.compile(r"[0-9a-f]{64}\Z")


def _number(value):
    return (
        isinstance(value, (int, float))
        and not isinstance(value, bool)
        and math.isfinite(value)
        and value >= 0
    )


def load_result(path: Path) -> dict:
    """Validate a frozen evaluator artifact before calculating comparisons."""
    if path.is_symlink() or path.stat().st_size > 2_000_000:
        raise ValueError("Invalid or oversized benchmark result")
    result = json.loads(path.read_text(encoding="utf-8"))
    cases = result.get("cases") if isinstance(result, dict) else None
    run = result.get("run") if isinstance(result, dict) else None
    if not isinstance(cases, list) or not cases or not isinstance(run, dict):
        raise ValueError("Invalid benchmark result")
    if not isinstance(run.get("dataset_sha256"), str) or not _DIGEST.fullmatch(
        run["dataset_sha256"]
    ):
        raise ValueError("Missing dataset digest")
    seen = set()
    for case in cases:
        if (
            not isinstance(case, dict)
            or not isinstance(case.get("case_id"), str)
            or case["case_id"] in seen
        ):
            raise ValueError("Invalid or duplicate case ID")
        seen.add(case["case_id"])
        if case.get("expected_status") not in ("supported", "inconclusive") or case.get(
            "expected_severity"
        ) not in ("unknown", "sev1", "sev2", "sev3"):
            raise ValueError("Invalid case label")
        for arm in ARMS:
            output = case.get(arm)
            if not isinstance(output, dict) or output.get("case_id") != case["case_id"]:
                raise ValueError("Missing or mismatched arm")
            if any(
                not _number(output.get(key))
                for key in (
                    "total_latency_ms",
                    "diagnostic_latency_ms",
                    "tool_call_count",
                    "diagnosis_model_calls",
                )
            ):
                raise ValueError("Invalid timing or call count")
            if (
                output.get("diagnosis_status") not in ("supported", "inconclusive")
                or output.get("final_severity")
                not in ("unknown", "sev1", "sev2", "sev3")
                or not isinstance(output.get("citations_valid"), bool)
            ):
                raise ValueError("Invalid arm outcome")
    return result


def _percentile(values: list[float], fraction: float) -> float:
    ordered = sorted(values)
    return round(ordered[math.ceil(fraction * len(ordered)) - 1], 3)


def summarize(paths: list[Path]) -> dict:
    if not paths:
        raise ValueError("Provide at least one benchmark result")
    datasets = []
    seen_cases = set()
    for path in paths:
        result = load_result(path)
        ids = {case["case_id"] for case in result["cases"]}
        if seen_cases & ids:
            raise ValueError("Duplicate case across benchmark results")
        seen_cases.update(ids)
        datasets.append(
            {
                "file": str(path),
                "sha256": hashlib.sha256(path.read_bytes()).hexdigest(),
                "dataset_sha256": result["run"]["dataset_sha256"],
                "case_count": len(ids),
                "label_review": result["run"].get("label_review"),
            }
        )
    cases = [case for path in paths for case in load_result(path)["cases"]]
    supported = sum(case["expected_status"] == "supported" for case in cases)
    inconclusive = len(cases) - supported
    arms = {}
    for arm in ARMS:
        outputs = [case[arm] for case in cases]
        times = [output["total_latency_ms"] for output in outputs]
        arms[arm] = {
            "cases": len(cases),
            "severity_correct": sum(
                output["final_severity"] == case["expected_severity"]
                for case, output in zip(cases, outputs, strict=True)
            ),
            "status_correct": sum(
                output["diagnosis_status"] == case["expected_status"]
                for case, output in zip(cases, outputs, strict=True)
            ),
            "supported_status_hits": sum(
                case["expected_status"] == "supported"
                and output["diagnosis_status"] == "supported"
                and output["citations_valid"]
                for case, output in zip(cases, outputs, strict=True)
            ),
            "correct_abstentions": sum(
                case["expected_status"] == "inconclusive"
                and output["diagnosis_status"] == "inconclusive"
                for case, output in zip(cases, outputs, strict=True)
            ),
            "unsupported_claims": sum(
                case["expected_status"] == "inconclusive"
                and output["diagnosis_status"] == "supported"
                for case, output in zip(cases, outputs, strict=True)
            ),
            "invalid_citations": sum(
                not output["citations_valid"] for output in outputs
            ),
            "diagnosis_failures": sum(
                output.get("diagnosis_failure_reason") is not None for output in outputs
            ),
            "mean_ms": round(statistics.mean(times), 3),
            "p50_ms": _percentile(times, 0.5),
            "p95_ms": _percentile(times, 0.95),
            "min_ms": round(min(times), 3),
            "max_ms": round(max(times), 3),
        }
    return {
        "case_count": len(cases),
        "supported_cases": supported,
        "inconclusive_cases": inconclusive,
        "datasets": datasets,
        "arms": arms,
        "paired_model_minus_baseline_ms": {
            arm: {
                "median": round(
                    statistics.median(
                        case[arm]["total_latency_ms"]
                        - case["baseline"]["total_latency_ms"]
                        for case in cases
                    ),
                    3,
                ),
                "faster_cases": sum(
                    case[arm]["total_latency_ms"] < case["baseline"]["total_latency_ms"]
                    for case in cases
                ),
            }
            for arm in ARMS[1:]
        },
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("results", nargs="+", type=Path)
    args = parser.parse_args()
    print(json.dumps(summarize(args.results), indent=2))


if __name__ == "__main__":
    main()
