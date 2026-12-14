"""Interactive operator input never grants a synthetic action by default."""

import argparse
import json
import subprocess
import sys
import textwrap
from contextlib import nullcontext
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace

import pytest

from sentinel import cli
from sentinel.local_auth import initialize_state
from sentinel.tools.remediation import RemediationClientError

_FIXTURE_DIR = (
    Path(__file__).resolve().parents[2]
    / "services/mock-service/internal/incidents/fixtures"
)


def test_sqlite_review_survives_cli_process_restart(tmp_path):
    pytest.importorskip("langgraph.checkpoint.sqlite")
    database = str(
        initialize_state(tmp_path / "private").with_name("checkpoint.sqlite3")
    )
    harness = textwrap.dedent("""\
        import runpy
        import sys
        from contextlib import nullcontext
        from sentinel import cli

        fixtures = runpy.run_path(sys.argv.pop(1))

        def diagnostics():
            assert '--id' in sys.argv, 'Resuming must not repeat diagnostics'
            return nullcontext(fixtures['FixtureDiagnostics']())

        def action(*args):
            raise AssertionError('SQLite review must not construct an action client')

        cli.HTTPDiagnosticClient = diagnostics
        cli.HTTPRemediationClient = action
        sys.stdin.isatty = lambda: True
        cli.input = lambda prompt: sys.stdin.readline().rstrip('\\n')
        raise SystemExit(cli.main())
        """)

    def cli_command(*args):
        return [
            sys.executable,
            "-c",
            harness,
            str(Path(__file__).resolve()),
            "--checkpoint-db",
            database,
            *args,
        ]

    def run_cli(*args, decision=""):
        return subprocess.run(
            cli_command(*args),
            input=decision,
            capture_output=True,
            text=True,
            timeout=20,
            check=False,
        )

    start = run_cli(
        "--id", "diag-db-auth", "--service", "api", "--summary", "Login failure"
    )
    assert start.returncode == 0, start.stderr
    pending = json.loads(start.stdout)
    thread_id = pending["thread_id"]
    assert pending["checkpoint_outcome"] == "awaiting_approval"

    inspect = run_cli("--inspect-thread", thread_id)
    assert inspect.returncode == 0, inspect.stderr
    assert json.loads(inspect.stdout) == pending

    unknown = run_cli("--inspect-thread", "missing-thread")
    assert unknown.returncode == 2
    assert "Checkpoint thread not found" in unknown.stderr

    with subprocess.Popen(
        cli_command("--resume-thread", thread_id),
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    ) as competing_review:
        proposal_lines = []
        for line in competing_review.stdout:
            proposal_lines.append(line)
            if line == "}\n":
                break
        assert json.loads("".join(proposal_lines)) == pending
        resumed = run_cli(
            "--resume-thread", thread_id, decision="reject\nlocal-reviewer\n"
        )
        _, error = competing_review.communicate("approve\nother-reviewer\n", timeout=20)
        assert competing_review.returncode == 2
        assert "The checkpoint changed during review" in error
    assert resumed.returncode == 0, resumed.stderr
    shown, offset = json.JSONDecoder().raw_decode(resumed.stdout)
    assert shown == pending
    finished = json.loads(resumed.stdout[offset:])
    assert finished["thread_id"] == thread_id
    assert finished["report"]["outcome"] == "rejected"
    assert finished["report"]["execution_receipt"] is None
    assert finished["report"]["verification_result"] is None

    inspect = run_cli("--inspect-thread", thread_id)
    assert inspect.returncode == 0, inspect.stderr
    assert json.loads(inspect.stdout) == finished

    repeated = run_cli(
        "--resume-thread", thread_id, decision="approve\nlocal-reviewer\n"
    )
    assert repeated.returncode == 2
    assert "Thread is not awaiting an approval-only decision" in repeated.stderr


@pytest.mark.parametrize("storage", ["missing", "corrupt"])
def test_saved_review_fails_for_unusable_database(tmp_path, capsys, storage):
    pytest.importorskip("langgraph.checkpoint.sqlite")
    database = initialize_state(tmp_path / "private").with_name("checkpoint.sqlite3")
    if storage == "corrupt":
        database.write_bytes(b"not a SQLite database")

    with pytest.raises(SystemExit, match="2"):
        cli.main(["--checkpoint-db", str(database), "--inspect-thread", "saved-thread"])

    captured = capsys.readouterr()
    assert not captured.out
    assert "Checkpoint database is unavailable, invalid, or busy" in captured.err
    assert database.exists() == (storage == "corrupt")


def test_saved_review_rejects_incompatible_workflow_version(
    tmp_path, monkeypatch, capsys
):
    pytest.importorskip("langgraph.checkpoint.sqlite")
    database = initialize_state(tmp_path / "private").with_name("checkpoint.sqlite3")
    database_args = ["--checkpoint-db", str(database)]
    with monkeypatch.context() as previous_release:
        previous_release.setattr(cli, "_CHECKPOINT_VERSION", 0)
        previous_release.setattr(
            cli, "HTTPDiagnosticClient", lambda: nullcontext(FixtureDiagnostics())
        )
        assert (
            cli.main(
                [
                    *database_args,
                    "--id",
                    "diag-db-auth",
                    "--service",
                    "api",
                    "--summary",
                    "Login failure",
                ]
            )
            == 0
        )
    pending = json.loads(capsys.readouterr().out)
    assert pending["checkpoint_outcome"] == "awaiting_approval"

    with pytest.raises(SystemExit, match="2"):
        cli.main([*database_args, "--inspect-thread", pending["thread_id"]])

    captured = capsys.readouterr()
    assert not captured.out
    assert "Unsupported checkpoint workflow version" in captured.err


class FixtureDiagnostics:
    def __init__(self):
        self.action = None
        self.health_reads = 0

    def read(self, kind, incident_id, service, *, limit=None):
        if kind == "health":
            self.health_reads += 1
            if self.health_reads > 1 and self.action.receipt is not None:
                receipt = self.action.receipt
                return {
                    "incident_id": incident_id,
                    "service": service,
                    "observed_at": receipt["applied_at"],
                    "status": "healthy",
                    "checks": [
                        {
                            "id": "db_login_restored",
                            "status": "healthy",
                            "detail": "Simulated database login restored.",
                        }
                    ],
                }
        snapshots = json.loads((_FIXTURE_DIR / f"{kind}_v1.json").read_text())
        snapshot = next(
            item for item in snapshots if item["incident_id"] == incident_id
        )
        assert snapshot["service"] == service
        return snapshot


class FakeAction:
    def __init__(self, error=None):
        self.error = error
        self.receipt = None
        self.calls = []

    def get_receipt(self, action_id):
        self.calls.append("get")
        return self.receipt

    def execute(self, proposal, approval, action_id):
        self.calls.append("post")
        if self.error is not None:
            raise self.error
        self.receipt = {
            "action_id": action_id,
            "incident_id": proposal["incident_id"],
            "service": proposal["service"],
            "action": proposal["action"],
            "proposal_fingerprint": proposal["fingerprint"],
            "approval_reference": approval["decision_id"],
            "status": "applied",
            "applied_at": datetime.now(UTC).isoformat(timespec="microseconds"),
        }
        return self.receipt


def _clients():
    diagnostics = FixtureDiagnostics()
    action = FakeAction()
    diagnostics.action = action
    return diagnostics, action


def _args(incident_id="diag-db-auth"):
    return argparse.Namespace(
        id=incident_id,
        service="api",
        summary="Investigate the synthetic incident.",
    )


@pytest.mark.parametrize(
    "decision,expected_outcome,expected_calls,health_reads",
    [
        ("approve", "verified", ["get", "post"], 2),
        ("reject", "rejected", [], 1),
    ],
)
def test_operator_sees_checkpoint_before_explicit_decision(
    decision, expected_outcome, expected_calls, health_reads
):
    diagnostics, action = _clients()
    output = []
    answers = iter([decision, "local-reviewer"])

    def read_input(_):
        # The proposal and pending checkpoint must be visible before any input.
        shown = json.loads(output[0])
        assert shown["checkpoint_outcome"] == "awaiting_approval"
        assert shown["approval_recorded"] is False
        assert shown["action_receipt_recorded"] is False
        assert shown["proposal"]["action"] == "restore_simulated_db_login"
        assert (
            shown["current_evidence_ids"] == shown["proposal"]["current_evidence_ids"]
        )
        assert action.calls == []
        return next(answers)

    code = cli.run_operator_flow(
        _args(), diagnostics, action, read_input=read_input, emit=output.append
    )
    assert code == 0
    report = json.loads(output[-1])["report"]
    assert report["outcome"] == expected_outcome
    assert action.calls == expected_calls
    assert diagnostics.health_reads == health_reads
    if decision == "approve":
        assert report["approval_decision"]["decision"] == "approve"
        assert report["execution_receipt"]["status"] == "applied"
        assert report["verification_result"]["status"] == "verified"
    else:
        assert report["execution_receipt"] is None


def test_ineligible_incident_reports_without_prompt_or_action():
    diagnostics, action = _clients()
    output = []

    def no_prompt(_):
        raise AssertionError("An ineligible incident must not request approval")

    code = cli.run_operator_flow(
        _args("diag-healthy"),
        diagnostics,
        action,
        read_input=no_prompt,
        emit=output.append,
    )
    assert code == 0
    assert json.loads(output[-1])["report"]["outcome"] == "no_action"
    assert action.calls == []


@pytest.mark.parametrize(
    "answers", [["", "maybe", "yes"], ["approve", "  ", "x", "reject", ""]]
)
def test_invalid_input_ends_without_recorded_decision_or_action(answers):
    diagnostics, action = _clients()
    output = []
    inputs = iter(answers)
    code = cli.run_operator_flow(
        _args(),
        diagnostics,
        action,
        read_input=lambda _: next(inputs),
        emit=output.append,
    )
    assert code == 2
    assert "No action was requested" in output[-1]
    assert action.calls == []


def test_closed_input_ends_without_action():
    diagnostics, action = _clients()
    output = []

    def closed(_):
        raise EOFError

    assert (
        cli.run_operator_flow(
            _args(), diagnostics, action, read_input=closed, emit=output.append
        )
        == 2
    )
    assert action.calls == []


def test_execution_unknown_is_reported_without_health_claim():
    diagnostics, action = _clients()
    action.error = RemediationClientError("execution_unknown")
    output = []
    answers = iter(["approve", "local-reviewer"])
    code = cli.run_operator_flow(
        _args(),
        diagnostics,
        action,
        read_input=lambda _: next(answers),
        emit=output.append,
    )
    assert code == 0
    report = json.loads(output[-1])["report"]
    assert report["outcome"] == "execution_unknown"
    assert report["verification_status"] is None
    assert diagnostics.health_reads == 1


def test_cli_requires_tty_before_constructing_action_client(monkeypatch, capsys):
    monkeypatch.setattr(cli.sys, "stdin", SimpleNamespace(isatty=lambda: False))

    def unexpected():
        raise AssertionError("No HTTP client should be constructed")

    monkeypatch.setattr(cli, "HTTPDiagnosticClient", unexpected)
    with pytest.raises(SystemExit) as error:
        cli.main(
            [
                "--id",
                "diag-db-auth",
                "--service",
                "api",
                "--summary",
                "Synthetic review",
                "--simulated-remediation",
            ]
        )
    assert error.value.code == 2
    assert "requires an interactive terminal" in capsys.readouterr().err


def test_cli_flag_wires_interactive_clients_and_keeps_read_only_default(
    monkeypatch, capsys
):
    diagnostics, action = _clients()
    monkeypatch.setattr(cli.sys, "stdin", SimpleNamespace(isatty=lambda: True))
    monkeypatch.setattr(cli, "HTTPDiagnosticClient", lambda: nullcontext(diagnostics))
    monkeypatch.setattr(cli, "workflow_token", lambda: "test-token")
    monkeypatch.setattr(
        cli, "HTTPRemediationClient", lambda incident_id, *, token: nullcontext(action)
    )
    monkeypatch.setattr("builtins.input", lambda _: "reject")
    arguments = ["--id", "diag-db-auth", "--service", "api", "--summary", "test"]
    assert cli.main([*arguments, "--simulated-remediation"]) == 0
    assert action.calls == []
    assert '"outcome": "rejected"' in capsys.readouterr().out

    diagnostics, action = _clients()
    monkeypatch.setattr(cli, "HTTPDiagnosticClient", lambda: nullcontext(diagnostics))
    assert cli.main(arguments) == 0
    assert action.calls == []
    assert '"investigation_stop_reason": "checks_complete"' in capsys.readouterr().out


@pytest.mark.parametrize("decision", ["approve", "reject"])
def test_private_durable_review_binds_os_owner(tmp_path, monkeypatch, capsys, decision):
    pytest.importorskip("langgraph.checkpoint.sqlite")
    diagnostics, action = _clients()
    database = initialize_state(tmp_path / "private").with_name("review.sqlite3")
    store = ["--checkpoint-db", str(database)]
    monkeypatch.setattr(cli.sys, "stdin", SimpleNamespace(isatty=lambda: True))
    monkeypatch.setattr(cli, "HTTPDiagnosticClient", lambda: nullcontext(diagnostics))
    monkeypatch.setattr(cli, "workflow_token", lambda: "test-token")

    class FixtureDurableAction(FakeAction):
        def get_ledger_id(self, action_id):
            return "a" * 32

        def get_receipt(self, action_id, *, ledger_id):
            assert ledger_id == "a" * 32
            return super().get_receipt(action_id)

        def execute(self, proposal, approval, action_id, *, ledger_id):
            assert ledger_id == "a" * 32
            return super().execute(proposal, approval, action_id)

    class FixtureBoundHealth(FixtureDiagnostics):
        def read_bound_health(self, incident_id, service, ledger_id):
            assert ledger_id == "a" * 32
            return self.read("health", incident_id, service)

    action = FixtureDurableAction()
    diagnostics = FixtureBoundHealth()
    diagnostics.action = action
    monkeypatch.setattr(
        cli, "HTTPRemediationClient", lambda incident_id, *, token: nullcontext(action)
    )
    assert (
        cli.main(
            [
                *store,
                "--simulated-remediation",
                "--id",
                "diag-db-auth",
                "--service",
                "api",
                "--summary",
                "Login failure",
            ]
        )
        == 0
    )
    pending = json.loads(capsys.readouterr().out)
    thread = pending["thread_id"]
    assert action.calls == []
    with monkeypatch.context() as different_user:
        different_user.setattr(cli, "operator_identity", lambda: "wrong-account")
        for command in ("--inspect-thread", "--resume-thread"):
            with pytest.raises(SystemExit, match="2"):
                cli.main([*store, command, thread])
        assert not capsys.readouterr().out
    monkeypatch.setattr("builtins.input", lambda _: decision)
    assert cli.main([*store, "--resume-thread", thread]) == 0
    output = capsys.readouterr().out
    _, offset = json.JSONDecoder().raw_decode(output)
    report = json.loads(output[offset:])["report"]
    assert report["approval_decision"]["operator_id"] == cli.operator_identity()
    assert report["outcome"] == ("verified" if decision == "approve" else "rejected")
    assert action.calls == (["get", "post"] if decision == "approve" else [])
