"""Pilot exports keep ground truth and prior conclusions out of tool inputs."""

import hashlib
import json

import pytest

from evaluation.prepare_competitor_pilot import prepare


def _freeze(source):
    report = source / "cloudpix-redis.json"
    report.write_text(
        json.dumps(
            {
                "incident": {"id": "redis-incident"},
                "evidence": [{"kind": "log", "observation": "connection refused"}],
                "hypothesis_assessments": [{"cause": "Redis unavailable"}],
                "diagnosis": {"cause": "Redis unavailable"},
                "severity_assessment": {"reason": "measured_threshold"},
            }
        ),
        encoding="utf-8",
    )
    (source / "labels.jsonl").write_text('{"secret_label":"redis"}\n')
    entries = [
        {
            "name": "cloudpix-redis.json",
            "sha256": hashlib.sha256(report.read_bytes()).hexdigest(),
        },
        {
            "name": "labels.jsonl",
            "sha256": hashlib.sha256(
                (source / "labels.jsonl").read_bytes()
            ).hexdigest(),
        },
    ]
    (source / "frozen-sha256.json").write_text(json.dumps(entries))
    return report


def test_exports_development_evidence_without_labels_or_prior_conclusions(tmp_path):
    source = tmp_path / "source"
    source.mkdir()
    _freeze(source)
    destination = tmp_path / "packet"

    summary = prepare(source, destination)

    assert summary["case_count"] == 1
    assert summary["roles"]["development"]["paired"]["incident_io"]["cases"] == 0
    payload = json.loads((destination / "cases" / "cloudpix-redis.json").read_text())
    assert set(payload) == {"incident", "evidence"}
    assert "secret_label" not in (destination / "cases.jsonl").read_text()
    assert not (destination / "runs.jsonl").exists()


def test_rejects_changed_frozen_report(tmp_path):
    source = tmp_path / "source"
    source.mkdir()
    report = _freeze(source)
    report.write_text("{}")

    with pytest.raises(ValueError, match="Frozen report changed"):
        prepare(source, tmp_path / "packet")
    assert not (tmp_path / "packet").exists()
