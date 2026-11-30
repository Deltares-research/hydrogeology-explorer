"""Persistence, refresh safety and concurrent access for the local BRO cache."""

import test_support  # noqa: F401  (must come first: selects test_config.toml)
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from unittest.mock import patch

import head_cache


class HeadCacheTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.path = Path(directory.name) / "bro.sqlite3"
        patcher = patch.object(head_cache, "CACHE_PATH", self.path)
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_roundtrip_survives_a_separate_python_process(self):
        _, _, generation = head_cache.load("test", "filter")
        value = {"measurements": [{"timestamp": "2001-01-01T00:00:00+00:00", "value": None}], "median": 1.25}
        head_cache.store("test", "filter", value, "2026-11-12T10:00:00Z", generation)
        code = (
            "import json;from pathlib import Path;import head_cache;"
            f"head_cache.CACHE_PATH=Path({str(self.path)!r});"
            "print(json.dumps(head_cache.load('test','filter')[:2]))"
        )
        result = subprocess.run(
            [sys.executable, "-c", code], cwd=Path(head_cache.__file__).parent,
            capture_output=True, text=True, check=True, timeout=30,
        )
        data, retrieved = json.loads(result.stdout)
        self.assertEqual(data, value)
        self.assertEqual(retrieved, "2026-11-12T10:00:00Z")

    def test_manual_refresh_prevents_old_downloads_repopulating_cache(self):
        _, _, old_generation = head_cache.load("test", "old")
        head_cache.store("test", "old", {"value": 1}, "original", old_generation)
        self.assertEqual(head_cache.clear(), 1)
        head_cache.store("test", "late-old-request", {"value": 2}, "late", old_generation)
        data, _, generation = head_cache.load("test", "late-old-request")
        self.assertIsNone(data)
        self.assertGreater(generation, old_generation)
        head_cache.store("test", "fresh", {"value": 3}, "new", generation)
        self.assertEqual(head_cache.load("test", "fresh")[0], {"value": 3})

    def test_concurrent_writes_and_version_isolation(self):
        def write(index):
            _, _, generation = head_cache.load("test", str(index))
            head_cache.store("test", str(index), {"index": index}, "retrieved", generation)
            return head_cache.load("test", str(index))[0]
        with ThreadPoolExecutor(max_workers=4) as workers:
            results = list(workers.map(write, range(16)))
        self.assertEqual(results, [{"index": index} for index in range(16)])
        with patch.object(head_cache, "CACHE_VERSION", head_cache.CACHE_VERSION + 1):
            self.assertIsNone(head_cache.load("test", "0")[0])

    def test_non_json_values_and_corrupt_entries_do_not_become_silent_misses(self):
        _, _, generation = head_cache.load("test", "invalid")
        with self.assertRaises(ValueError):
            head_cache.store("test", "invalid", {"value": float("nan")}, "retrieved", generation)
        with head_cache.connection() as database:
            database.execute("INSERT INTO entries VALUES (?,?,?,?,?)", (head_cache.CACHE_VERSION, "test", "corrupt", "retrieved", b"invalid gzip"))
        with self.assertRaises(OSError):
            head_cache.load("test", "corrupt")


if __name__ == "__main__":
    unittest.main()
