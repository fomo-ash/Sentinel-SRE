"""Account-owned retention and audit records for the durable CLI."""

import json
from datetime import datetime, timedelta
from types import SimpleNamespace

import pytest
from langgraph.types import Command
from test_cli import FixtureDiagnostics

from sentinel.audit import record_event
from sentinel.graph import build_graph
from sentinel.local_auth import initialize_state, operator_identity
from sentinel.retention import prune_checkpoints


def test_audit_event_only_serializes_declared_fields(tmp_path, monkeypatch):
    credential = initialize_state(tmp_path / "private")
    audit = credential.with_name("workflow.jsonl")
    monkeypatch.setenv("SENTINEL_AUDIT_LOG", str(audit))
    record_event(
        "verification",
        "thread-1",
        action_id="action-1",
        outcome="verified",
        tool_calls=3,
        elapsed_ms=12.5,
    )
    row = json.loads(audit.read_text(encoding="utf-8"))
    assert set(row) == {
        "time",
        "event",
        "thread_id",
        "action_id",
        "outcome",
        "tool_calls",
        "elapsed_ms",
    }
    assert row["action_id"] == "action-1"
    assert credential.read_text(encoding="ascii").strip() not in audit.read_text()


def test_retention_preserves_pending_unresolved_and_newest_boundary(tmp_path):
    sqlite = pytest.importorskip("langgraph.checkpoint.sqlite")
    database = initialize_state(tmp_path / "private").with_name("review.sqlite3")
    owner = operator_identity()

    class UnavailableLedger:
        def get_ledger_id(self, action_id):
            from sentinel.tools.remediation import RemediationClientError

            raise RemediationClientError("unavailable")

        def get_receipt(self, action_id, *, ledger_id):
            pytest.fail("The unavailable ledger must stop execution")

        def execute(self, proposal, approval, action_id, *, ledger_id):
            pytest.fail("The unavailable ledger must stop execution")

    with sqlite.SqliteSaver.from_conn_string(str(database)) as saver:
        diagnostics = FixtureDiagnostics()
        diagnostics.action = SimpleNamespace(receipt=None)
        graph = build_graph(
            diagnostic_client=diagnostics,
            remediation_client=UnavailableLedger(),
            checkpointer=saver,
        )
        configs = {}
        for thread, decision, mode in (
            ("rejected-review", "reject", "approval"),
            ("pending-review", None, "approval"),
            ("unresolved-action", "approve", "simulated"),
        ):
            config = {
                "configurable": {
                    "thread_id": thread,
                    "investigation_mode": "simulated",
                    "remediation_mode": mode,
                    "sentinel_operator": owner,
                },
                "metadata": {
                    "sentinel_checkpoint_version": 2,
                    "sentinel_owner": owner,
                    "sentinel_remediation_mode": mode,
                },
            }
            configs[thread] = config
            pending = graph.invoke(
                {
                    "incident": {
                        "id": "diag-db-auth",
                        "service": "api",
                        "summary": "Synthetic login rejection",
                    }
                },
                config,
                durability="sync",
            )
            if decision is None:
                continue
            proposal = pending["__interrupt__"][0].value["proposal"]
            terminal = graph.invoke(
                Command(
                    resume={
                        "thread_id": thread,
                        "proposal_id": proposal["proposal_id"],
                        "proposal_fingerprint": proposal["fingerprint"],
                        "incident_id": proposal["incident_id"],
                        "service": proposal["service"],
                        "operator_id": owner,
                        "decision": decision,
                    }
                ),
                config,
                durability="sync",
            )
            expected = "rejected" if decision == "reject" else "execution_unknown"
            assert terminal["remediation_report"]["outcome"] == expected

        boundary = datetime.fromisoformat(
            graph.get_state(configs["rejected-review"]).created_at
        )
        cutoff = boundary + timedelta(days=1)
        assert prune_checkpoints(str(database), boundary, apply=True) == []
        assert prune_checkpoints(str(database), cutoff) == ["rejected-review"]
        assert graph.get_state(configs["rejected-review"]).values
        assert prune_checkpoints(str(database), cutoff, apply=True) == [
            "rejected-review"
        ]
        assert not graph.get_state(configs["rejected-review"]).values
        assert graph.get_state(configs["pending-review"]).next == ("approval",)
        assert (
            graph.get_state(configs["unresolved-action"]).values["remediation_outcome"]
            == "execution_unknown"
        )
