"""Serialize writes that span more than one checkpoint transaction."""

import sqlite3
from contextlib import closing, contextmanager
from pathlib import Path


@contextmanager
def checkpoint_lock(database: Path):
    lock_path = database.with_name(f"{database.name}.lock.sqlite3")
    with closing(sqlite3.connect(lock_path)) as lock:
        lock.execute("BEGIN IMMEDIATE")
        yield
