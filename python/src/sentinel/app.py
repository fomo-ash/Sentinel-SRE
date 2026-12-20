"""Installed command line interface for local incident exercises."""

import argparse
import json
import os
import subprocess
import sys
import tempfile
import time
from contextlib import contextmanager
from importlib.metadata import version
from pathlib import Path

from sentinel import cli
from sentinel.local_auth import initialize_state
from sentinel.tools.api_probe import probe_api
from sentinel.tools.diagnostics import DiagnosticReadError, HTTPDiagnosticClient
from sentinel.tools.local_sources import LocalSourceClient, load_local_source_config
from sentinel.tools.observability import ObservabilityClient, load_observability_config
from sentinel.tools.snapshot_files import SnapshotDirectoryClient


def state_directory() -> Path:
    base = Path(os.environ.get("LOCALAPPDATA", str(Path.home())))
    return base / ("Sentinel" if os.name == "nt" else ".sentinel")


def mock_binary() -> Path:
    suffix = ".exe" if os.name == "nt" else ""
    path = Path(__file__).resolve().parent / "bin" / f"sentinel-mock{suffix}"
    if not path.is_file():
        raise ValueError(
            "The bundled mock executable is missing. "
            "Install a native wheel, or pass --mock-binary."
        )
    return path


def scenarios() -> list[dict]:
    root = Path(__file__).resolve().parent
    filename = root / "data" / "health_v1.json"
    if not filename.is_file():
        filename = (
            root.parents[2]
            / "services/mock-service/internal/incidents/fixtures/health_v1.json"
        )
    with filename.open(encoding="utf-8") as source:
        return json.load(source)


@contextmanager
def demo_service(binary: Path):
    """Own a temporary mock process, credential, and loopback port until exit."""
    if not binary.is_file():
        raise ValueError("Mock executable does not exist")
    with tempfile.TemporaryDirectory(prefix="sentinel-demo-") as temporary:
        directory = Path(temporary)
        credential = initialize_state(directory / "state")
        environment = {
            **os.environ,
            "SENTINEL_MOCK_SERVICE_PORT": "0",
            "SENTINEL_MOCK_LEDGER_PATH": str(credential.with_name("actions.bolt")),
            "SENTINEL_WORKFLOW_TOKEN_FILE": str(credential),
        }
        log = directory / "service.log"
        flags = subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0
        with log.open("w", encoding="utf-8") as output:
            process = subprocess.Popen(
                [str(binary)],
                env=environment,
                stdout=output,
                stderr=output,
                creationflags=flags,
            )
            try:
                deadline = time.monotonic() + 15
                origin = None
                while time.monotonic() < deadline and process.poll() is None:
                    for line in log.read_text(encoding="utf-8").splitlines():
                        prefix = "mock service listening on "
                        if prefix in line:
                            origin = "http://" + line.split(prefix, 1)[1]
                            break
                    if origin:
                        break
                    time.sleep(0.05)
                if not origin:
                    raise ValueError(
                        "Mock service failed to start. Check executable compatibility."
                    )
                settings = {
                    "SENTINEL_MOCK_SERVICE_URL": origin,
                    "SENTINEL_WORKFLOW_TOKEN_FILE": str(credential),
                    "SENTINEL_AUDIT_LOG": str(credential.with_name("workflow.jsonl")),
                }
                previous = {key: os.environ.get(key) for key in settings}
                os.environ.update(settings)
                try:
                    yield
                finally:
                    for key, value in previous.items():
                        if value is None:
                            os.environ.pop(key, None)
                        else:
                            os.environ[key] = value
            finally:
                if process.poll() is None:
                    process.terminate()
                try:
                    process.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    process.kill()
                    process.wait(timeout=5)


def _print_report(report: dict, output_format: str) -> None:
    if output_format == "json":
        print(json.dumps(report, indent=2))
    else:
        diagnosis = report["diagnosis"] or {}
        incident = report["incident"]
        print(f"Incident {incident['id']} ({incident['service']})")
        print(f"Severity {report['final_severity']}")
        assessment = report.get("severity_assessment")
        if assessment:
            print(f"Measured severity reason {assessment['reason']}")
            for trigger in assessment["triggers"]:
                print(f"Severity trigger {trigger}")
        print(
            f"Investigation {report['investigation_stop_reason']}, "
            f"{report['tool_call_count']} reads"
        )
        print(f"Diagnosis {diagnosis.get('status', 'unavailable')}")
        print(diagnosis.get("summary", ""))
        print(f"Report {report['incident']['summary']}")
        if report["final_severity"] == "unknown":
            reasons = {
                "insufficient_measured_evidence": (
                    "Required current metrics were missing, mismatched, or below "
                    "the minimum request count."
                ),
                "conflicting_reported_impact": (
                    "Reported impact conflicts with measured service impact."
                ),
                "no_measured_threshold": (
                    "The measured values did not cross a configured severity threshold."
                ),
            }
            explanation = (
                reasons.get(
                    assessment["reason"], "Measured impact remains unclassified."
                )
                if assessment
                else (
                    "The report did not match supported impact criteria "
                    "in the severity policy."
                )
            )
            print(f"Severity explanation: {explanation}")
        print("Observed evidence")
        for item in report["evidence"]:
            print(f"- [{item['id']}] {item['observation']}")
            print(f"  Source {item['source_ref']} at {item['observed_at']}")
        if not report["evidence"]:
            print("No current observations were available for diagnosis.")
        for failure in report["diagnostic_failures"]:
            print(f"Diagnostic read failure {failure['category']}")
        for note in report.get("quality_notes", []):
            print(f"Evidence quality: {note}")
        for route in report.get("route_findings", []):
            print(
                f"Route {route['route']}: {route['failed_requests']:g}/"
                f"{route['total_requests']:g} errors "
                f"({route['error_ratio']:.1%}), p95 {route['p95_seconds']:g}s"
            )
            print(f"  Source {route['source_ref']} at {route['sampled_at']}")
            trend_labels = {
                "breached_all_sampled_points": "above Sev2 at every sampled point",
                "breached_some_sampled_points": "above Sev2 at some sampled points",
                "no_sampled_breach": "below Sev2 at sampled points",
                "insufficient_data": "insufficient comparable samples",
                "not_configured": "no threshold policy configured",
            }
            print(
                f"  Trend {trend_labels[route['trend_status']]} across "
                f"{len(route['trend_samples'])} usable points"
            )
        print(f"Diagnosis method {diagnosis.get('source', 'unavailable')}")
        if diagnosis.get("status") == "supported":
            for hypothesis in diagnosis["hypotheses"]:
                print(f"Finding {hypothesis['cause']}")
                print(
                    "Supporting evidence "
                    + ", ".join(hypothesis["supporting_evidence_ids"])
                )
        elif report.get("next_checks"):
            print(
                "Diagnosis explanation: current signals suggest checks, but do "
                "not prove a root cause."
            )
        elif diagnosis.get("source") == "deterministic":
            print(
                "Diagnosis explanation: the current observations did not meet "
                "the supported database-login rejection rule. "
                "This alpha's deterministic diagnosis covers that narrow mechanism."
            )
        for question in diagnosis.get("unresolved_questions", []):
            print(f"Follow-up: {question}")
        if report.get("hypothesis_model_failure"):
            print(
                f"Model suggestions unavailable: {report['hypothesis_model_failure']}"
            )
        linked_checks = []
        for hypothesis in report.get("hypothesis_assessments", []):
            source = " [model]" if hypothesis.get("source") == "model" else ""
            print(
                f"Possible cause ({hypothesis['status']}){source}: "
                f"{hypothesis['cause']}"
            )
            print("  Evidence " + ", ".join(hypothesis["supporting_evidence_ids"]))
            if hypothesis.get("reasoning"):
                print(f"  Reasoning: {hypothesis['reasoning']}")
            if hypothesis.get("contradicting_evidence_ids"):
                print(
                    "  Contradicting evidence "
                    + ", ".join(hypothesis["contradicting_evidence_ids"])
                )
            for missing in hypothesis.get("missing_evidence", []):
                print(f"  Missing: {missing}")
            if hypothesis.get("next_check"):
                check = hypothesis["next_check"]
                linked_checks.append(check)
                print(f"  Next read-only check: {check['component']} — {check['read']}")
                print(f"  Distinguishes: {check['distinguishes']}")
        for check in report.get("next_checks", []):
            if check in linked_checks:
                continue
            print(f"Next read-only check: {check['component']} — {check['read']}")
            print(f"  Distinguishes: {check['distinguishes']}")


def _demo(args) -> int:
    available = {row["incident_id"]: row for row in scenarios()}
    if args.scenario not in available:
        raise ValueError("Unknown scenario. Use 'sentinel scenarios' to list fixtures.")
    fixture = available[args.scenario]
    binary = args.mock_binary or mock_binary()
    arguments = argparse.Namespace(
        id=args.scenario,
        service=fixture["service"],
        summary=args.summary,
    )
    if args.remediate and not sys.stdin.isatty():
        raise ValueError("Remediation review requires an interactive terminal")
    with demo_service(binary.absolute()):
        if args.remediate:
            return cli.main(
                [
                    "--id",
                    arguments.id,
                    "--service",
                    arguments.service,
                    "--summary",
                    arguments.summary,
                    "--simulated-remediation",
                ]
            )
        with HTTPDiagnosticClient() as client:
            report = cli._read_only(arguments, client)
    _print_report(report, args.format)
    return 0


def _analyze(args) -> int:
    arguments = argparse.Namespace(
        id=args.id, service=args.service, summary=args.summary
    )
    client = SnapshotDirectoryClient(args.snapshot_dir)
    report = cli._read_only(arguments, client)
    _print_report(report, args.format)
    return 0


def _inspect(args) -> int:
    arguments = argparse.Namespace(
        id=args.id, service=args.service, summary=args.summary
    )
    config, config_dir = load_local_source_config(args.config)
    if config.service != args.service:
        raise ValueError("Configured service does not match --service")
    model = None
    if args.model_hypotheses:
        from sentinel.openai_live_model import create_openai_live_model

        model = create_openai_live_model()
    with LocalSourceClient(config, config_dir) as client:
        report = cli._read_only(arguments, client, live_hypothesis_model=model)
    _print_report(report, args.format)
    return 0


def _observe(args) -> int:
    arguments = argparse.Namespace(
        id=args.id, service=args.service, summary=args.summary
    )
    config = load_observability_config(args.config)
    model = None
    if args.model_hypotheses:
        if config.diagnosis_policy is None:
            raise ValueError("Model hypotheses require a live diagnosis policy")
        from sentinel.openai_live_model import create_openai_live_model

        model = create_openai_live_model()
    with ObservabilityClient(
        config,
        prometheus_token_file=args.prometheus_token_file,
        loki_token_file=args.loki_token_file,
    ) as client:
        report = cli._read_only(
            arguments,
            client,
            impact_policy=config.impact_policy,
            live_diagnosis_policy=config.diagnosis_policy,
            live_hypothesis_model=model,
        )
    _print_report(report, args.format)
    return 0


def main(argv: list[str] | None = None) -> int:
    arguments = list(sys.argv[1:] if argv is None else argv)
    if arguments and arguments[0] == "investigate":
        return cli.main(arguments[1:])
    parser = argparse.ArgumentParser(
        description="Investigate and rehearse synthetic incidents locally"
    )
    parser.add_argument("--version", action="version", version=version("sentinel-sre"))
    commands = parser.add_subparsers(dest="command", required=True)
    initialize = commands.add_parser(
        "init", help="Provision account-private workflow state"
    )
    initialize.add_argument("--state-dir", type=Path, default=state_directory())
    doctor = commands.add_parser(
        "doctor", help="Check installation and bundled service"
    )
    doctor.add_argument("--mock-binary", type=Path)
    commands.add_parser("scenarios", help="List embedded incident fixtures")
    commands.add_parser(
        "investigate", help="Investigate using an existing mock service"
    )
    demo = commands.add_parser("demo", help="Run an isolated local incident exercise")
    demo.add_argument("--scenario", default="diag-db-auth")
    demo.add_argument(
        "--summary", default="Investigate synthetic database login rejection"
    )
    demo.add_argument("--mock-binary", type=Path)
    demo.add_argument(
        "--remediate",
        action="store_true",
        help="Review a synthetic action interactively",
    )
    demo.add_argument("--format", choices=("text", "json"), default="text")
    analyze = commands.add_parser(
        "analyze", help="Investigate exported project snapshots (read-only)"
    )
    analyze.add_argument("--snapshot-dir", type=Path, required=True)
    analyze.add_argument("--id", required=True, help="Incident ID beginning with diag-")
    analyze.add_argument("--service", required=True)
    analyze.add_argument("--summary", required=True)
    analyze.add_argument("--format", choices=("text", "json"), default="text")
    inspect = commands.add_parser(
        "inspect", help="Investigate a configured local health API and optional sources"
    )
    inspect.add_argument("--config", type=Path, required=True)
    inspect.add_argument("--id", required=True)
    inspect.add_argument("--service", required=True)
    inspect.add_argument("--summary", required=True)
    inspect.add_argument("--format", choices=("text", "json"), default="text")
    inspect.add_argument(
        "--model-hypotheses",
        action="store_true",
        help="Suggest cited, read-only hypotheses using your configured OpenAI key",
    )
    observe = commands.add_parser(
        "observe", help="Investigate configured Prometheus and Loki data (read-only)"
    )
    observe.add_argument("--config", type=Path, required=True)
    observe.add_argument("--id", required=True)
    observe.add_argument("--service", required=True)
    observe.add_argument("--summary", required=True)
    observe.add_argument("--prometheus-token-file", type=Path)
    observe.add_argument("--loki-token-file", type=Path)
    observe.add_argument("--format", choices=("text", "json"), default="text")
    observe.add_argument(
        "--model-hypotheses",
        action="store_true",
        help="Suggest cited, read-only hypotheses using your configured OpenAI key",
    )
    probe = commands.add_parser(
        "probe", help="Measure one GET response from a project API"
    )
    probe.add_argument("--url", required=True)
    probe.add_argument("--timeout", type=float, default=5.0)
    probe.add_argument("--format", choices=("text", "json"), default="text")
    args = parser.parse_args(arguments)
    try:
        if args.command == "init":
            credential = initialize_state(args.state_dir.expanduser().absolute())
            print(f"State directory {credential.parent}")
            print(f"Workflow credential file {credential}")
        elif args.command == "doctor":
            binary = args.mock_binary or mock_binary()
            print(f"Sentinel {version('sentinel-sre')}")
            with demo_service(binary.absolute()):
                with HTTPDiagnosticClient() as client:
                    client.read("health", "diag-healthy", "api")
            print("Bundled mock and diagnostic connection passed")
        elif args.command == "scenarios":
            for row in scenarios():
                print(f"{row['incident_id']}  {row['service']}  {row['status']}")
        elif args.command == "demo":
            return _demo(args)
        elif args.command == "analyze":
            return _analyze(args)
        elif args.command == "inspect":
            return _inspect(args)
        elif args.command == "observe":
            return _observe(args)
        elif args.command == "probe":
            result = probe_api(args.url, timeout=args.timeout)
            if args.format == "json":
                print(json.dumps(result, indent=2))
            else:
                print(f"GET {result['url']}")
                print(f"Response {result['status']} in {result['elapsed_ms']:g} ms")
                print(
                    "A single response cannot identify the cause or incident "
                    "severity. Add health, metrics, and logs for diagnosis."
                )
    except DiagnosticReadError as exc:
        parser.error(f"Demo diagnostic read failed ({exc.category})")
    except (OSError, ValueError) as exc:
        parser.error(str(exc))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
