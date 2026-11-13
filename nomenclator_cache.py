"""Independent DINOloket stratigraphic nomenclator cache using the viewer's shared JSON storage."""

from pathlib import Path

import head_cache

CACHE_PATH = Path(__file__).resolve().parents[3] / ".cache" / "dino-nomenclator.sqlite3"


def load(namespace: str, key: str) -> tuple[dict | list | None, str | None, int]:
    return head_cache.load(namespace, key, path=CACHE_PATH)


def store(namespace: str, key: str, data: dict | list, retrieved: str, generation: int) -> None:
    head_cache.store(namespace, key, data, retrieved, generation, path=CACHE_PATH)
