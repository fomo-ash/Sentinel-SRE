"""Prune terminal checkpoints while retaining pending and unresolved work."""

import argparse
import json
import sqlite3
from contextlib import closing
from datetime import UTC, datetime, timedelta

from sentinel.cli import _saved_mode
from sentinel.config import checkpoint_database
from sentinel.graph import build_graph
from sentinel.local_auth import operator_identity
from sentinel.state_ops import checkpoint_lock

_RETENTION = timedelta(days=30)
_CLOSED = {"no_action", "proposal_ready", "rejected", "approved", "verified"}


def prune_checkpoints(
    filename: str, cutoff: datetime, *, apply: bool = False
) -> list[str]:
    from langgraph.checkpoint.sqlite import SqliteSaver

    database = checkpoint_database(filename)
    owner = operator_identity()
    with (
        checkpoint_lock(database),
        closing(
            sqlite3.connect(f"{database.as_uri()}?mode=rw", uri=True)
        ) as connection,
    ):
        saver = SqliteSaver(connection)
        graph = build_graph(checkpointer=saver)
        rows = connection.execute(
            "SELECT DISTINCT thread_id FROM checkpoints WHERE checkpoint_ns = ''"
        ).fetchall()
        expired = []
        for (thread_id,) in rows:
            config = {"configurable": {"thread_id": thread_id}}
            snapshot = graph.get_state(config)
            try:
                _saved_mode(snapshot, owner)
            except ValueError:
                continue
            report = snapshot.values.get("remediation_report")
            if (
                snapshot.next
                or not report
                or report.get("outcome") not in _CLOSED
                or not snapshot.created_at
                or datetime.fromisoformat(snapshot.created_at) >= cutoff
            ):
                continue
            expired.append(thread_id)
        if apply:
            for thread_id in expired:
                saver.delete_thread(thread_id)
    return sorted(expired)


def main() -> None:
    parser = argparse.ArgumentParser(description="Review expired Sentinel checkpoints")
    parser.add_argument("database", help="Account-private SQLite checkpoint database")
    parser.add_argument(
        "--apply", action="store_true", help="Delete listed checkpoints"
    )
    args = parser.parse_args()
    try:
        cutoff = datetime.now(UTC) - _RETENTION
        print(
            json.dumps(
                {
                    "applied": args.apply,
                    "cutoff": cutoff.isoformat(),
                    "threads": prune_checkpoints(
                        args.database, cutoff, apply=args.apply
                    ),
                },
                indent=2,
            )
        )
    except ImportError:
        parser.error("Install the project with the 'sqlite' extra")
    except (ValueError, sqlite3.Error, OSError) as exc:
        parser.error(str(exc))


if __name__ == "__main__":
    main()
