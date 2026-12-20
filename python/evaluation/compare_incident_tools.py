"""Compare recorded incident-tool runs on the same frozen case evidence."""

import argparse
import hashlib
import json
import math
import re
import statistics
from pathlib import Path

TOOLS = ("sentinel", "incident_io", "resolve_ai", "pagerduty_aiops")
_ID = re.compile(r"[a-z0-9]+(?:-[a-z0-9]+)*\Z")
_DIGEST = re.compile(r"[0-9a-f]{64}\Z")
_VERDICTS = {"confirmed", "disputed", "uncertain"}
_CAUSE = {"supported", "plausible", "unsupported", "uncertain", "not_applicable"}
_CHECK = {"useful", "not_useful", "uncertain", "not_applicable"}


def _rows(path: Path, *, required: bool) -> list[dict]:
    if not path.exists() and not required:
        return []
    if path.is_symlink() or not path.is_file() or path.stat().st_size > 1_000_000:
        raise ValueError(f"Invalid or oversized file: {path.name}")
    rows = [
        json.loads(line)
        for line in path.read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]
    if (required and not rows) or any(not isinstance(row, dict) for row in rows):
        raise ValueError(f"Invalid or empty file: {path.name}")
    return rows


def _digest(path: Path, root: Path) -> str:
    if (
        path.is_symlink()
        or not path.is_file()
        or not path.resolve(strict=True).is_relative_to(root)
        or path.stat().st_size > 256_000
    ):
        raise ValueError(f"Invalid case or output file: {path.name}")
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _percentile(values: list[float], fraction: float) -> float | None:
    if not values:
        return None
    ordered = sorted(values)
    return round(ordered[math.ceil(fraction * len(ordered)) - 1], 2)


def summarize(directory: Path) -> dict:
    """Count coverage and paired outcomes without treating missing runs as wins."""
    root = directory.resolve(strict=True)
    if not root.is_dir():
        raise ValueError("Case directory is not a directory")
    cases = {}
    for row in _rows(root / "cases.jsonl", required=True):
        if (
            set(row) != {"case_id", "app", "role", "evidence_sha256"}
            or not isinstance(row["case_id"], str)
            or not _ID.fullmatch(row["case_id"])
            or row["case_id"] in cases
            or not isinstance(row["app"], str)
            or not _ID.fullmatch(row["app"])
            or row["role"] not in ("development", "heldout")
            or not isinstance(row["evidence_sha256"], str)
            or not _DIGEST.fullmatch(row["evidence_sha256"])
            or _digest(root / "cases" / f"{row['case_id']}.json", root)
            != row["evidence_sha256"]
        ):
            raise ValueError("Invalid case manifest or evidence digest")
        cases[row["case_id"]] = row
    runs = {}
    for row in _rows(root / "runs.jsonl", required=False):
        key = (row.get("case_id"), row.get("tool"))
        if (
            set(row)
            != {
                "case_id",
                "tool",
                "evidence_sha256",
                "output_sha256",
                "elapsed_ms",
                "status",
                "cause_present",
                "next_check_present",
            }
            or not isinstance(key[0], str)
            or key[0] not in cases
            or key[1] not in TOOLS
            or key in runs
            or row["evidence_sha256"] != cases[key[0]]["evidence_sha256"]
            or not isinstance(row["output_sha256"], str)
            or not _DIGEST.fullmatch(row["output_sha256"])
            or _digest(root / "outputs" / key[1] / f"{key[0]}.json", root)
            != row["output_sha256"]
            or isinstance(row["elapsed_ms"], bool)
            or not isinstance(row["elapsed_ms"], (int, float))
            or not math.isfinite(row["elapsed_ms"])
            or row["elapsed_ms"] < 0
            or row["status"] not in ("success", "failure")
            or not isinstance(row["cause_present"], bool)
            or not isinstance(row["next_check_present"], bool)
            or row["status"] == "failure"
            and (row["cause_present"] or row["next_check_present"])
        ):
            raise ValueError("Invalid, duplicate, or mismatched tool run")
        runs[key] = row
    reviews = {}
    verdicts = {}
    for row in _rows(root / "reviews.jsonl", required=False):
        key = (row.get("case_id"), row.get("tool"))
        if (
            set(row)
            != {
                "case_id",
                "tool",
                "reviewer_id",
                "label_verdict",
                "cause_grade",
                "check_grade",
                "reason",
            }
            or not isinstance(key[0], str)
            or not isinstance(key[1], str)
            or key not in runs
            or key in reviews
            or not isinstance(row["reviewer_id"], str)
            or not row["reviewer_id"].strip()
            or row["label_verdict"] not in _VERDICTS
            or row["cause_grade"] not in _CAUSE
            or row["check_grade"] not in _CHECK
            or not isinstance(row["reason"], str)
            or not row["reason"].strip()
            or key[0] in verdicts
            and verdicts[key[0]] != row["label_verdict"]
            or (row["cause_grade"] == "not_applicable")
            != (not runs[key]["cause_present"])
            or (row["check_grade"] == "not_applicable")
            != (not runs[key]["next_check_present"])
        ):
            raise ValueError("Invalid or conflicting review")
        reviews[key] = row
        verdicts[key[0]] = row["label_verdict"]
    roles = {}
    for role in ("development", "heldout"):
        ids = [case_id for case_id, case in cases.items() if case["role"] == role]
        if not ids:
            continue
        tools = {}
        for tool in TOOLS:
            present = [
                runs[case_id, tool] for case_id in ids if (case_id, tool) in runs
            ]
            success = [row for row in present if row["status"] == "success"]
            graded = [
                reviews[case_id, tool]
                for case_id in ids
                if (case_id, tool) in reviews
                and reviews[case_id, tool]["label_verdict"] == "confirmed"
            ]
            times = [row["elapsed_ms"] for row in success]
            tools[tool] = {
                "cases": len(ids),
                "runs": len(present),
                "successes": len(success),
                "failures": len(present) - len(success),
                "latency_p50_ms": _percentile(times, 0.5),
                "latency_p95_ms": _percentile(times, 0.95),
                "confirmed_reviews": len(graded),
                "useful_next_checks": sum(
                    row["check_grade"] == "useful" for row in graded
                ),
                "unsupported_causes": sum(
                    row["cause_grade"] == "unsupported" for row in graded
                ),
            }
        paired = {}
        for tool in TOOLS[1:]:
            matched = [
                (
                    runs[case_id, "sentinel"]["elapsed_ms"],
                    runs[case_id, tool]["elapsed_ms"],
                )
                for case_id in ids
                if (case_id, "sentinel") in runs
                and (case_id, tool) in runs
                and runs[case_id, "sentinel"]["status"] == "success"
                and runs[case_id, tool]["status"] == "success"
            ]
            paired[tool] = {
                "cases": len(matched),
                "sentinel_faster_cases": sum(left < right for left, right in matched),
                "median_competitor_minus_sentinel_ms": (
                    round(statistics.median(right - left for left, right in matched), 2)
                    if matched
                    else None
                ),
            }
        roles[role] = {"cases": len(ids), "tools": tools, "paired": paired}
    return {
        "protocol": "frozen_incident_tool_comparison_v1",
        "case_count": len(cases),
        "tools": list(TOOLS),
        "roles": roles,
        "input_digests": {
            name: (
                hashlib.sha256((root / name).read_bytes()).hexdigest()
                if (root / name).exists()
                else None
            )
            for name in ("cases.jsonl", "runs.jsonl", "reviews.jsonl")
        },
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("case_directory", type=Path)
    args = parser.parse_args()
    print(json.dumps(summarize(args.case_directory), indent=2))


if __name__ == "__main__":
    main()
