"""Restart the Python workflow and the isolated loopback Go mock service."""

import asyncio
import json
import os
import shutil
import subprocess
import sys
import time
from contextlib import contextmanager
from datetime import datetime, timedelta
from pathlib import Path

import httpx
import pytest
from langgraph.types import Command

from sentinel.config import MOCK_LEDGER_HEADER
from sentinel.graph import build_graph
from sentinel.local_auth import initialize_state, operator_identity
from sentinel.retention import prune_checkpoints
from sentinel.tools.diagnostic_mcp import MCPDiagnosticClient
from sentinel.tools.diagnostics import DiagnosticReadError, HTTPDiagnosticClient
from sentinel.tools.remediation import HTTPRemediationClient, RemediationClientError

_INCIDENT = "diag-db-auth"
_CONFIG = {
    "configurable": {
        "thread_id": "recovery-test",
        "investigation_mode": "simulated",
        "remediation_mode": "simulated",
    }
}
_INTERRUPTED = 77


class RecoveryTransport(httpx.HTTPTransport):
    """Faults affect only this test worker's view of the real HTTP exchange."""

    def __init__(self, state_dir, fault):
        super().__init__(trust_env=False)
        self.state_dir = state_dir
        self.fault = fault

    def handle_request(self, request):
        if request.method == "POST":
            if self.fault == "before_post":
                os._exit(_INTERRUPTED)
            with (self.state_dir / "posts").open("a", encoding="utf-8") as journal:
                journal.write("POST\n")
            response = super().handle_request(request)
            if self.fault == "after_commit":
                assert response.status_code == 201
                os._exit(_INTERRUPTED)
            if self.fault == "response_lost":
                assert response.status_code == 201
                response.close()
                (self.state_dir / "committed").touch()
                assert sys.stdin.readline().strip() == "continue"
                raise httpx.ReadError("Synthetic response loss", request=request)
            return response
        if (
            self.fault == "before_verification"
            and request.url.path.endswith("/health")
            and MOCK_LEDGER_HEADER in request.headers
        ):
            os._exit(_INTERRUPTED)
        if (
            self.fault == "stale_verification"
            and request.url.path.endswith("/health")
            and MOCK_LEDGER_HEADER in request.headers
        ):
            return httpx.Response(
                200,
                headers={MOCK_LEDGER_HEADER: request.headers[MOCK_LEDGER_HEADER]},
                json={
                    "incident_id": _INCIDENT,
                    "service": "api",
                    "observed_at": "2026-01-01T00:20:00Z",
                    "status": "healthy",
                    "checks": [
                        {
                            "id": "db_login_restored",
                            "status": "healthy",
                            "detail": "Fixture with a stale timestamp.",
                        }
                    ],
                },
            )
        return super().handle_request(request)


def _worker(state_dir, origin, fault):
    from langgraph.checkpoint.sqlite import SqliteSaver

    operator = operator_identity()
    config = {
        "configurable": {**_CONFIG["configurable"], "sentinel_operator": operator},
        "metadata": {
            "sentinel_checkpoint_version": 2,
            "sentinel_owner": operator,
            "sentinel_remediation_mode": "simulated",
        },
    }
    with (
        SqliteSaver.from_conn_string(str(state_dir / "review.sqlite3")) as saver,
        HTTPDiagnosticClient(
            origin, transport=RecoveryTransport(state_dir, fault)
        ) as diagnostics,
        HTTPRemediationClient(
            _INCIDENT,
            origin,
            token=_token(state_dir),
            transport=RecoveryTransport(state_dir, fault),
        ) as actions,
    ):
        graph = build_graph(
            checkpointer=saver,
            diagnostic_client=diagnostics,
            remediation_client=actions,
        )
        invocation = None
        if fault != "recover":
            result = graph.invoke(
                {
                    "incident": {
                        "id": _INCIDENT,
                        "service": "api",
                        "summary": "Synthetic API database login rejection",
                    }
                },
                config,
                durability="sync",
            )
            prompt = result["__interrupt__"][0].value
            proposal = prompt["proposal"]
            assert not (state_dir / "posts").exists()
            invocation = Command(
                resume={
                    "thread_id": prompt["thread_id"],
                    "proposal_id": proposal["proposal_id"],
                    "proposal_fingerprint": proposal["fingerprint"],
                    "incident_id": proposal["incident_id"],
                    "service": proposal["service"],
                    "operator_id": operator,
                    "decision": "reject" if fault == "reject" else "approve",
                }
            )
        result = graph.invoke(invocation, config, durability="sync")
        print(json.dumps(result["remediation_report"]))


@pytest.fixture(scope="module")
def mock_binary(tmp_path_factory):
    pytest.importorskip("langgraph.checkpoint.sqlite")
    go = shutil.which("go")
    if go is None:
        pytest.skip("The recovery integration test requires Go")
    binary = tmp_path_factory.mktemp("mock-binary") / "mock-server.exe"
    service = Path(__file__).resolve().parents[2] / "services" / "mock-service"
    build = subprocess.run(
        [go, "build", "-o", str(binary), "./cmd/server"],
        cwd=service,
        capture_output=True,
        text=True,
        timeout=120,
    )
    assert build.returncode == 0, build.stderr
    return binary


def _wait_for_file(path, process, read):
    deadline = time.monotonic() + 25
    while process.poll() is None and time.monotonic() < deadline:
        if path.exists() and (value := read(path)):
            return value
        time.sleep(0.05)
    pytest.fail(f"Process {process.pid} did not signal readiness via {path.name}")


@contextmanager
def _mock_service(binary, ledger, port="0"):
    log = ledger.with_suffix(".log")
    env = {
        **os.environ,
        "SENTINEL_MOCK_SERVICE_PORT": port,
        "SENTINEL_MOCK_LEDGER_PATH": str(ledger),
        "SENTINEL_WORKFLOW_TOKEN_FILE": str(
            initialize_state(ledger.parent / "private")
        ),
    }

    def address(path):
        prefix = "mock service listening on "
        for line in path.read_text(encoding="utf-8").splitlines():
            if prefix in line:
                return line.split(prefix, 1)[1]
        return None

    with log.open("w", encoding="utf-8") as output:
        with subprocess.Popen([str(binary)], env=env, stderr=output) as process:
            try:
                yield "http://" + _wait_for_file(log, process, address)
            finally:
                process.kill()
                process.wait(timeout=10)


def _run_worker(state_dir, origin, fault):
    return subprocess.run(
        _command(state_dir, origin, fault), capture_output=True, text=True, timeout=90
    )


def _command(state_dir, origin, fault):
    return [
        sys.executable,
        str(Path(__file__).resolve()),
        str(state_dir),
        origin,
        fault,
    ]


def _snapshot(state_dir):
    from langgraph.checkpoint.sqlite import SqliteSaver

    with SqliteSaver.from_conn_string(str(state_dir / "review.sqlite3")) as saver:
        return build_graph(checkpointer=saver).get_state(_CONFIG)


def _token(directory):
    return (directory / "private" / "workflow.token").read_text().strip()


def _read_receipt(origin, snapshot, directory):
    intent = snapshot.values["execution_intent"]
    with HTTPRemediationClient(_INCIDENT, origin, token=_token(directory)) as client:
        return client.get_receipt(intent["action_id"], ledger_id=intent["ledger_id"])


def _report(result):
    assert result.returncode == 0, result.stderr
    return json.loads(result.stdout)


@pytest.mark.parametrize(
    ("fault", "storage"),
    [
        ("before_post", "running"),
        ("after_commit", "restarted"),
        ("before_verification", "restarted"),
        ("after_commit", "replacement"),
        ("after_commit", "offline"),
        ("before_verification", "offline"),
    ],
)
def test_recover_after_python_exit(mock_binary, tmp_path, fault, storage):
    ledger = tmp_path / "action.bolt"
    with _mock_service(mock_binary, ledger) as origin:
        interrupted = _run_worker(tmp_path, origin, fault)
        assert interrupted.returncode == _INTERRUPTED, interrupted.stderr
        snapshot = _snapshot(tmp_path)
        assert snapshot.values["approval_decision"]["decision"] == "approve"
        original = _read_receipt(origin, snapshot, tmp_path)
        if fault == "before_verification":
            assert snapshot.next == ("verify_remediation",)
            assert snapshot.values["execution_receipt"] == original
        else:
            assert snapshot.next == ("remediate",)
            assert snapshot.values["execution_receipt"] is None
        assert (original is None) == (fault == "before_post")
        if storage == "running":
            assert not (tmp_path / "posts").exists()
            report = _report(_run_worker(tmp_path, origin, "recover"))
            assert report["execution_receipt"] == _read_receipt(
                origin, snapshot, tmp_path
            )

    if storage == "restarted":
        with _mock_service(mock_binary, ledger) as restarted:
            assert _read_receipt(restarted, snapshot, tmp_path) == original
            report = _report(_run_worker(tmp_path, restarted, "recover"))
            assert report["execution_receipt"] == original
    elif storage == "replacement":
        with _mock_service(mock_binary, tmp_path / "replacement.bolt") as replacement:
            report = _report(_run_worker(tmp_path, replacement, "recover"))
            intent = snapshot.values["execution_intent"]
            with HTTPRemediationClient(
                _INCIDENT, replacement, token=_token(tmp_path)
            ) as client:
                assert client.get_receipt(intent["action_id"]) is None
    elif storage == "offline":
        report = _report(_run_worker(tmp_path, origin, "recover"))

    if storage in ("running", "restarted"):
        assert report["outcome"] == "verified"
        assert report["verification_result"]["status"] == "verified"
    elif fault == "before_verification":
        assert report["outcome"] == "verification_unknown"
        assert report["execution_receipt"] == original
        assert report["verification_result"]["failure_reason"] in {
            "timeout",
            "unavailable",
        }
    else:
        assert report["outcome"] == "execution_unknown"
        assert report["execution_receipt"] is None
        assert report["verification_result"] is None
    assert not _snapshot(tmp_path).next
    assert (tmp_path / "posts").read_text(encoding="utf-8").splitlines() == ["POST"]


def test_reconcile_lost_response_after_go_restart(mock_binary, tmp_path):
    tmp_path = initialize_state(tmp_path / "account").parent
    ledger = tmp_path / "action.bolt"
    with subprocess_worker_after_go_commit(mock_binary, tmp_path, ledger) as (
        process,
        port,
        snapshot,
        original,
    ):
        with _mock_service(mock_binary, ledger, port) as restarted:
            assert _read_receipt(restarted, snapshot, tmp_path) == original
            stdout, stderr = process.communicate("continue\n", timeout=30)
            assert process.returncode == 0, stderr
            report = json.loads(stdout)
            assert report["outcome"] == "verified"
            assert report["execution_receipt"] == original
            cutoff = datetime.fromisoformat(_snapshot(tmp_path).created_at)
            database = str(tmp_path / "review.sqlite3")
            assert prune_checkpoints(database, cutoff, apply=True) == []
            assert _report(_run_worker(tmp_path, restarted, "recover")) == report
            with HTTPRemediationClient(
                _INCIDENT, restarted, token=_token(tmp_path)
            ) as client:
                with pytest.raises(RemediationClientError, match="conflict"):
                    client.execute(
                        snapshot.values["action_proposal"],
                        snapshot.values["approval_decision"],
                        "action-recovery-conflict",
                        ledger_id=snapshot.values["execution_intent"]["ledger_id"],
                    )
            assert prune_checkpoints(
                database, cutoff + timedelta(seconds=1), apply=True
            ) == [_CONFIG["configurable"]["thread_id"]]
            assert _read_receipt(restarted, snapshot, tmp_path) == original
    assert (tmp_path / "posts").read_text(encoding="utf-8").splitlines() == ["POST"]


@pytest.mark.parametrize("scenario", ["reject", "stale_verification"])
def test_durable_reports_distinguish_rejection_and_failed_verification(
    mock_binary, tmp_path, scenario
):
    with _mock_service(mock_binary, tmp_path / "action.bolt") as origin:
        report = _report(_run_worker(tmp_path, origin, scenario))
        if scenario == "reject":
            assert report["outcome"] == "rejected"
            assert report["execution_receipt"] is None
            assert not (tmp_path / "posts").exists()
            with HTTPDiagnosticClient(origin) as diagnostics:
                assert (
                    diagnostics.read("health", _INCIDENT, "api")["status"]
                    == "unhealthy"
                )
        else:
            assert report["outcome"] == "verification_failed"
            assert report["verification_result"]["failure_reason"] == "stale"
            assert report["execution_receipt"] == _read_receipt(
                origin, _snapshot(tmp_path), tmp_path
            )
            assert (tmp_path / "posts").read_text().splitlines() == ["POST"]


@contextmanager
def subprocess_worker_after_go_commit(mock_binary, tmp_path, ledger):
    with _mock_service(mock_binary, ledger) as origin:
        process = subprocess.Popen(
            _command(tmp_path, origin, "response_lost"),
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
        )
        try:
            _wait_for_file(tmp_path / "committed", process, lambda path: path.exists())
            snapshot = _snapshot(tmp_path)
            assert snapshot.values["execution_receipt"] is None
            original = _read_receipt(origin, snapshot, tmp_path)
            assert original is not None
        except BaseException:
            process.kill()
            process.communicate(timeout=10)
            raise
    with process:
        try:
            yield process, origin.rsplit(":", 1)[1], snapshot, original
        finally:
            if process.poll() is None:
                process.kill()
                process.communicate(timeout=10)


def test_stdio_mcp_matches_direct_diagnostics(mock_binary, tmp_path):
    pytest.importorskip("mcp")
    from mcp import Client, StdioServerParameters

    async def discover(origin):
        from mcp.shared.exceptions import MCPError

        parameters = StdioServerParameters(
            command=sys.executable,
            args=["-m", "sentinel.tools.diagnostic_mcp", "--origin", origin],
        )
        async with Client(parameters, read_timeout_seconds=10) as client:
            tools = await client.list_tools()
            assert {tool.name for tool in tools.tools} == {
                "incident_health",
                "incident_metrics",
                "incident_logs",
            }
            for tool in tools.tools:
                assert tool.annotations.read_only_hint is True
            try:
                response = await client.call_tool("restore_simulated_db_login", {})
            except MCPError:
                return
            assert response.is_error

    def investigate(client):
        graph = build_graph(diagnostic_client=client)
        return graph.invoke(
            {
                "incident": {
                    "id": _INCIDENT,
                    "service": "api",
                    "summary": "API login fails",
                }
            },
            {
                "configurable": {
                    "thread_id": "mcp-parity",
                    "investigation_mode": "simulated",
                }
            },
        )

    with _mock_service(mock_binary, tmp_path / "mcp.bolt") as origin:
        asyncio.run(discover(origin))
        with HTTPDiagnosticClient(origin) as direct, MCPDiagnosticClient(origin) as mcp:
            for kind in ("health", "metrics", "logs"):
                assert mcp.read(kind, _INCIDENT, "api") == direct.read(
                    kind, _INCIDENT, "api"
                )
            with pytest.raises(DiagnosticReadError, match="not_found") as error:
                mcp.read("health", "diag-unknown", "api")
            assert error.value.category == "not_found"
            expected = investigate(direct)
            actual = investigate(mcp)
    for field in ("evidence", "diagnosis", "diagnostic_failures", "tool_call_count"):
        assert actual[field] == expected[field]
    assert actual["diagnosis"]["status"] == "supported"


if __name__ == "__main__":
    _worker(Path(sys.argv[1]), sys.argv[2], sys.argv[3])
