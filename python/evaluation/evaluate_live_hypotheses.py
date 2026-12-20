"""Score optional live suggestions against labels kept outside model input."""

import argparse
import hashlib
import json
import re
import time
from pathlib import Path

from sentinel.nodes.live_model import LiveHypothesisModel, suggest_live_hypotheses

_CASE_ID = re.compile(r"[a-z0-9]+(?:-[a-z0-9]+)*\Z")
_COMPONENT = re.compile(r"[a-z][a-z0-9_-]{0,63}\Z")


def load_cases(directory: Path) -> list[tuple[dict, dict]]:
    """Read bounded reports and separate labels before any provider call."""
    root = directory.resolve(strict=True)
    labels = root / "labels.jsonl"
    if not root.is_dir() or labels.is_symlink() or labels.stat().st_size > 256_000:
        raise ValueError("Invalid evaluation directory or labels")
    cases = []
    seen = set()
    for line in labels.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        label = json.loads(line)
        if not isinstance(label, dict) or set(label) != {
            "case_id",
            "expected_components",
            "label_reason",
        }:
            raise ValueError("Invalid case label")
        case_id = label["case_id"]
        expected = label["expected_components"]
        if (
            not isinstance(case_id, str)
            or not _CASE_ID.fullmatch(case_id)
            or case_id in seen
            or not isinstance(expected, list)
            or len(expected) > 10
            or any(
                not isinstance(name, str) or not _COMPONENT.fullmatch(name)
                for name in expected
            )
            or len(set(expected)) != len(expected)
            or not isinstance(label["label_reason"], str)
            or not label["label_reason"].strip()
        ):
            raise ValueError("Invalid case label")
        seen.add(case_id)
        path = root / f"{case_id}.json"
        if path.is_symlink() or path.stat().st_size > 256_000:
            raise ValueError("Invalid case report")
        report = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(report, dict):
            raise ValueError("Invalid case report")
        incident = report.get("incident")
        evidence = report.get("evidence")
        baseline = report.get("hypothesis_assessments", [])
        if (
            not isinstance(incident, dict)
            or any(
                not isinstance(incident.get(key), str) or not incident[key]
                for key in ("id", "service", "summary")
            )
            or not isinstance(evidence, list)
            or not evidence
            or len(evidence) > 100
            or report.get("diagnostic_failures") != []
            or not isinstance(report.get("quality_notes", []), list)
            or not isinstance(baseline, list)
            or len(baseline) > 3
            or any(
                not isinstance(item, dict)
                or not isinstance(item.get("cause"), str)
                or item.get("source") == "model"
                for item in baseline
            )
            or not isinstance(report.get("next_checks", []), list)
            or len(report.get("next_checks", [])) > 3
            or report.get("hypothesis_model_failure") is not None
            or any(
                not isinstance(item, dict)
                or any(
                    not isinstance(item.get(key), str)
                    for key in (
                        "id",
                        "incident_id",
                        "service",
                        "kind",
                        "source_ref",
                        "observed_at",
                        "observation",
                    )
                )
                or item.get("kind") not in ("health", "metric", "log")
                or item.get("incident_id") != incident.get("id")
                or item.get("service") != incident.get("service")
                for item in evidence
            )
            or len({item["id"] for item in evidence}) != len(evidence)
        ):
            raise ValueError("Invalid or failed case report")
        cases.append((label, report))
    if not cases:
        raise ValueError("No cases")
    return cases


def _candidates(
    case_id: str, source: str, assessments: list[dict], checks: list[dict]
) -> list[dict]:
    candidates = []
    for index, assessment in enumerate(assessments):
        cause = assessment["cause"]
        digest = hashlib.sha256(
            json.dumps([case_id, source, index, cause]).encode("utf-8")
        ).hexdigest()[:20]
        candidates.append(
            {
                "candidate_id": digest,
                "source": source,
                "cause": cause,
                "status": assessment.get("status"),
                "supporting_evidence_ids": assessment.get(
                    "supporting_evidence_ids", []
                ),
                "contradicting_evidence_ids": assessment.get(
                    "contradicting_evidence_ids", []
                ),
                "next_check": checks[index] if index < len(checks) else None,
            }
        )
    return candidates


def evaluate(directory: Path, model: LiveHypothesisModel) -> list[dict]:
    rows = []
    cases = load_cases(directory)
    known_components = sorted(
        {name for label, _ in cases for name in label["expected_components"]}
    )
    for label, report in cases:
        state = {
            "incident": report["incident"],
            "evidence": report["evidence"],
            "quality_notes": report.get("quality_notes", []),
            "severity_assessment": report.get("severity_assessment"),
            "hypothesis_assessments": report.get("hypothesis_assessments", []),
            "next_checks": report.get("next_checks", []),
        }
        start = time.monotonic()
        result = suggest_live_hypotheses(state, model)
        latency_ms = round((time.monotonic() - start) * 1000, 2)
        added = result.get("hypothesis_assessments", [])[
            len(state["hypothesis_assessments"]) :
        ]
        new_checks = result.get("next_checks", [])[len(state["next_checks"]) :]
        candidates = [
            *_candidates(
                label["case_id"],
                "baseline",
                state["hypothesis_assessments"],
                state["next_checks"],
            ),
            *_candidates(label["case_id"], "model", added, new_checks),
        ]
        text = " ".join(item["cause"] for item in added).casefold()
        expected = label["expected_components"]
        rows.append(
            {
                "case_id": label["case_id"],
                "candidates": candidates,
                "expected_components": expected,
                "mentioned_components": [
                    name
                    for name in expected
                    if re.search(rf"(?<!\w){re.escape(name)}(?!\w)", text)
                ],
                "unexpected_components": [
                    name
                    for name in known_components
                    if name not in expected
                    and re.search(rf"(?<!\w){re.escape(name)}(?!\w)", text)
                ],
                "baseline_hypothesis_count": len(state["hypothesis_assessments"]),
                "hypothesis_count": len(added),
                "abstained": not added
                and result.get("hypothesis_model_failure") is None,
                "model_failure": result.get("hypothesis_model_failure"),
                "latency_ms": latency_ms,
            }
        )
    return rows


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("directory", type=Path)
    args = parser.parse_args()
    from sentinel.openai_live_model import create_openai_live_model

    for row in evaluate(args.directory, create_openai_live_model()):
        print(json.dumps(row))


if __name__ == "__main__":
    main()
