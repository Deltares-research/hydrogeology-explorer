"""Local, single-user Hydrogeology explorer. Run: python webapp.py."""

from __future__ import annotations

import argparse
from collections.abc import Callable
from concurrent.futures import Future, ThreadPoolExecutor
from dataclasses import dataclass
import json
import logging
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from uuid import uuid4

from geology_section import TO_WGS, analyze
from borelogs import retrieve_borehole, retrieve_locations
from heads import refresh_head_cache, retrieve_head_locations, retrieve_heads
from salinity import retrieve_salinity, retrieve_salinity_locations
from geology_cache import refresh_geology_cache
from dino_nomenclator import refresh_nomenclator
from lhm_model import lhm_section
from lhm_cache import refresh_lhm_cache

LOGGER = logging.getLogger(__name__)
ANALYSIS_LOCK = threading.Lock()
JOB_LOCK = threading.Lock()
WORKERS = ThreadPoolExecutor(max_workers=4, thread_name_prefix="hydrogeology")
MAX_JOBS = 16
JOB_TTL_SECONDS = 300


@dataclass
class Job:
    future: Future[tuple[int, dict]]
    last_access: float


JOBS: dict[str, Job] = {}


def run_query(path: str, reader: Callable[[dict], dict], payload: dict) -> tuple[int, dict]:
    try:
        if path in {"/api/section", "/api/salinity", "/api/lhm-section"}:
            with ANALYSIS_LOCK:
                data = reader(payload)
        else:
            data = reader(payload)
        json.dumps(data, allow_nan=False)
        return 200, data
    except ValueError as error:
        return 400, {"error": str(error)}
    except Exception:
        LOGGER.exception("Hydrogeological request failed: %s", path)
        return 500, {"error": "Hydrogeological query failed; see the server log."}


class Handler(BaseHTTPRequestHandler):
    def send_json(self, status: int, data: dict) -> None:
        body = json.dumps(data, allow_nan=False).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self) -> None:
        if self.path.startswith("/api/jobs/"):
            identifier = self.path.removeprefix("/api/jobs/")
            with JOB_LOCK:
                job = JOBS.get(identifier)
                if job:
                    job.last_access = time.monotonic()
            if job is None:
                self.send_json(404, {"error": "Background query expired or was not found. Please retry."})
            elif not job.future.done():
                self.send_json(202, {
                    "job_id": identifier, "status": "running" if job.future.running() else "queued",
                })
            else:
                status, result = job.future.result()
                self.send_json(status, result)
        elif self.path == "/api/config":
            lon, lat = TO_WGS.transform(92841, 475148)
            self.send_json(200, {"center": [lat, lon]})
        elif self.path == "/":
            body = Path(__file__).with_name("geology_viewer.html").read_bytes()
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(body)
        else:
            self.send_json(404, {"error": "Not found"})

    def do_POST(self) -> None:
        readers = {
            "/api/section": analyze, "/api/borehole": retrieve_borehole,
            "/api/locations": retrieve_locations,
            "/api/head-locations": retrieve_head_locations, "/api/heads": retrieve_heads,
            "/api/head-cache/refresh": refresh_head_cache,
            "/api/geology-cache/refresh": refresh_geology_cache,
            "/api/nomenclator/refresh": refresh_nomenclator,
            "/api/salinity": retrieve_salinity,
            "/api/salinity-locations": retrieve_salinity_locations,
            "/api/lhm-section": lhm_section,
            "/api/lhm-cache/refresh": refresh_lhm_cache,
        }
        if self.path not in readers:
            self.send_json(404, {"error": "Not found"})
            return
        origin = self.headers.get("Origin")
        if origin and origin not in [
            f"http://127.0.0.1:{self.server.server_port}",
            f"http://localhost:{self.server.server_port}",
        ]:
            self.send_json(403, {"error": "Only the local interface may request geological data."})
            return
        try:
            length = int(self.headers.get("Content-Length", "0"))
            if not 0 < length <= 32_768:
                raise ValueError("Request body must be between 1 and 32768 bytes.")
            payload = json.loads(self.rfile.read(length))
            if not isinstance(payload, dict):
                raise ValueError("Expected a JSON object.")
        except (ValueError, UnicodeDecodeError) as error:
            self.send_json(400, {"error": str(error)})
            return
        if self.headers.get("Prefer") == "respond-async":
            with JOB_LOCK:
                now = time.monotonic()
                expired = [
                    identifier for identifier, job in JOBS.items()
                    if job.future.done() and now - job.last_access > JOB_TTL_SECONDS
                ]
                for identifier in expired:
                    del JOBS[identifier]
                if len(JOBS) >= MAX_JOBS:
                    completed = sorted(
                        (identifier for identifier, job in JOBS.items() if job.future.done()),
                        key=lambda identifier: JOBS[identifier].last_access,
                    )
                    if completed:
                        del JOBS[completed[0]]
                if len(JOBS) >= MAX_JOBS:
                    self.send_json(429, {"error": "Too many background queries are pending. Please wait and retry."})
                    return
                identifier = uuid4().hex
                future = WORKERS.submit(run_query, self.path, readers[self.path], payload)
                JOBS[identifier] = Job(future, now)
            self.send_json(202, {"job_id": identifier, "status": "queued"})
            return
        if not ANALYSIS_LOCK.acquire(blocking=False):
            self.send_json(409, {"error": "Another geological query is loading. Please wait for it to finish."})
            return
        try:
            reader = readers[self.path]
            self.send_json(200, reader(payload))
        except ValueError as error:
            self.send_json(400, {"error": str(error)})
        except Exception:
            LOGGER.exception("Geological request failed")
            self.send_json(500, {"error": "Geological query failed; see the server log."})
        finally:
            ANALYSIS_LOCK.release()


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, default=8765)
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO)
    server = ThreadingHTTPServer(("127.0.0.1", args.port), Handler)
    print(f"Hydrogeology explorer: http://127.0.0.1:{args.port}", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nStopping Hydrogeology explorer.", flush=True)
    finally:
        server.server_close()
        WORKERS.shutdown(wait=False, cancel_futures=True)


if __name__ == "__main__":
    main()
