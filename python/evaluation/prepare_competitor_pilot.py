"""Prepare a private, development-only evidence packet from frozen pilot reports."""

import argparse
import hashlib
import json
import re
from pathlib import Path

from evaluation.compare_incident_tools import summarize

_NAME = re.compile(r"[a-z0-9]+(?:-[a-z0-9]+)*\.json\Z")


def prepare(source: Path, destination: Path) -> dict:
    """Verify frozen reports and export observations without labels or conclusions."""
    source = source.resolve(strict=True)
    if not source.is_dir():
        raise ValueError("Source is not a directory")
    if destination.exists():
        raise ValueError("Destination already exists")
    frozen = json.loads((source / "frozen-sha256.json").read_text(encoding="utf-8"))
    if not isinstance(frozen, list) or not frozen:
        raise ValueError("Invalid freeze manifest")
    reports = []
    seen = set()
    for entry in frozen:
        if not isinstance(entry, dict) or set(entry) != {"name", "sha256"}:
            raise ValueError("Invalid freeze entry")
        name = entry["name"]
        if name == "labels.jsonl":
            continue
        if not isinstance(name, str) or not _NAME.fullmatch(name) or name in seen:
            raise ValueError("Invalid or duplicate report name")
        seen.add(name)
        path = source / name
        if path.is_symlink() or not path.is_file():
            raise ValueError("Missing or linked frozen report")
        raw = path.read_bytes()
        if hashlib.sha256(raw).hexdigest() != entry["sha256"]:
            raise ValueError(f"Frozen report changed: {name}")
        report = json.loads(raw)
        if not isinstance(report, dict) or not isinstance(report.get("incident"), dict):
            raise ValueError(f"Invalid report: {name}")
        if not isinstance(report.get("evidence"), list):
            raise ValueError(f"Invalid evidence: {name}")
        case_id = name.removesuffix(".json")
        app = case_id.split("-", 1)[0]
        reports.append(
            (
                case_id,
                app,
                {"incident": report["incident"], "evidence": report["evidence"]},
            )
        )
    if not reports:
        raise ValueError("No frozen reports")
    destination.mkdir(parents=True)
    (destination / "cases").mkdir()
    rows = []
    for case_id, app, payload in sorted(reports):
        output = destination / "cases" / f"{case_id}.json"
        output.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
        rows.append(
            {
                "case_id": case_id,
                "app": app,
                "role": "development",
                "evidence_sha256": hashlib.sha256(output.read_bytes()).hexdigest(),
            }
        )
    (destination / "cases.jsonl").write_text(
        "".join(json.dumps(row) + "\n" for row in rows), encoding="utf-8"
    )
    return summarize(destination)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path)
    parser.add_argument("destination", type=Path)
    args = parser.parse_args()
    print(json.dumps(prepare(args.source, args.destination), indent=2))


if __name__ == "__main__":
    main()
