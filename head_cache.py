"""Persistent, versioned JSON storage shared by the viewer's independent caches."""

from contextlib import closing, contextmanager
import gzip
import json
from pathlib import Path
import sqlite3

CACHE_PATH = Path(__file__).resolve().parents[3] / ".cache" / "bro-heads.sqlite3"
CACHE_VERSION = 1


@contextmanager
def connection(path: Path | None = None):
    path = CACHE_PATH if path is None else path
    path.parent.mkdir(parents=True, exist_ok=True)
    with closing(sqlite3.connect(path, timeout=30)) as database, database:
        database.execute(
            "CREATE TABLE IF NOT EXISTS cache_state (id INTEGER PRIMARY KEY CHECK (id=1), generation INTEGER NOT NULL)"
        )
        database.execute("INSERT OR IGNORE INTO cache_state VALUES (1, 0)")
        database.execute(
            "CREATE TABLE IF NOT EXISTS entries (version INTEGER, namespace TEXT, key TEXT, "
            "retrieved TEXT NOT NULL, data BLOB NOT NULL, PRIMARY KEY (version, namespace, key))"
        )
        yield database


def load(namespace: str, key: str, *, path: Path | None = None) -> tuple[dict | list | None, str | None, int]:
    with connection(path) as database:
        generation = database.execute("SELECT generation FROM cache_state WHERE id=1").fetchone()[0]
        row = database.execute(
            "SELECT retrieved, data FROM entries WHERE version=? AND namespace=? AND key=?",
            (CACHE_VERSION, namespace, key),
        ).fetchone()
    if row is None:
        return None, None, generation
    data = json.loads(gzip.decompress(row[1]))
    if not isinstance(data, (dict, list)):
        raise ValueError(f"Invalid cache entry: {namespace}/{key}. Refresh the corresponding viewer cache.")
    return data, row[0], generation


def store(namespace: str, key: str, data: dict | list, retrieved: str, generation: int, *, path: Path | None = None) -> None:
    encoded = gzip.compress(json.dumps(data, allow_nan=False).encode("utf-8"))
    with connection(path) as database:
        # A manual refresh invalidates writes from requests already running before it.
        database.execute(
            "INSERT OR REPLACE INTO entries (version, namespace, key, retrieved, data) "
            "SELECT ?, ?, ?, ?, ? WHERE (SELECT generation FROM cache_state WHERE id=1)=?",
            (CACHE_VERSION, namespace, key, retrieved, encoded, generation),
        )


def clear(*, path: Path | None = None) -> int:
    with connection(path) as database:
        count = database.execute("SELECT COUNT(*) FROM entries").fetchone()[0]
        database.execute("UPDATE cache_state SET generation=generation+1 WHERE id=1")
        database.execute("DELETE FROM entries")
    return count
