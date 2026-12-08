"""Local, single-user Hydrogeology explorer. Run: python webapp.py."""

from __future__ import annotations

import argparse
import faulthandler
import html
from collections.abc import Callable, Iterator
from contextlib import contextmanager
import itertools
from concurrent.futures import Future, ThreadPoolExecutor
from dataclasses import dataclass
import json
import logging
import sys
import threading
import time
from urllib.parse import parse_qs, urlsplit
import re
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from uuid import uuid4

import importlib

import config
from job_control import CANCEL_EVENT, JobCancelled

LOGGER = logging.getLogger(__name__)

# The scientific stack (xarray, geost, geopandas, imod, ...) takes tens of seconds to import.
# Readers are therefore resolved lazily, so the server listens - and the page and map load -
# immediately; warm_up() imports everything in a background thread at startup. A request that
# arrives before warm-up finishes simply waits on Python's per-module import lock.
BACKEND_MODULES = [
    "geology_section", "borelogs", "heads", "salinity", "geology_cache",
    "dino_nomenclator", "lhm_model", "lhm_cache", "paleo", "ahn",
]


def _lazy(module: str, name: str) -> Callable[[dict], dict]:
    def reader(payload: dict) -> dict:
        return getattr(importlib.import_module(module), name)(payload)
    reader.__name__ = name
    return reader


analyze = _lazy("geology_section", "analyze")
retrieve_borehole = _lazy("borelogs", "retrieve_borehole")
retrieve_locations = _lazy("borelogs", "retrieve_locations")
refresh_head_cache = _lazy("heads", "refresh_head_cache")
retrieve_head_locations = _lazy("heads", "retrieve_head_locations")
retrieve_heads = _lazy("heads", "retrieve_heads")
retrieve_salinity = _lazy("salinity", "retrieve_salinity")
retrieve_salinity_locations = _lazy("salinity", "retrieve_salinity_locations")
refresh_geology_cache = _lazy("geology_cache", "refresh_geology_cache")
refresh_nomenclator = _lazy("dino_nomenclator", "refresh_nomenclator")
lhm_section = _lazy("lhm_model", "lhm_section")
refresh_lhm_cache = _lazy("lhm_cache", "refresh_lhm_cache")
ahn_profile = _lazy("ahn", "ahn_profile")


# Reported with background-job progress, so the page can say why the first requests after a
# server start are slow (library imports take ~25-45 s, longer on a cold disk).
WARM_UP = {"stage": "not started", "done": False}


def warm_up() -> None:
    """Import backends and open the slow-to-open model sources once, off the request path."""
    started = time.monotonic()
    try:
        WARM_UP["stage"] = "loading scientific libraries"
        for module in BACKEND_MODULES:
            importlib.import_module(module)
        LOGGER.info("Backends imported in %.1f s", time.monotonic() - started)
        lhm_model = importlib.import_module("lhm_model")
        if not config.enabled("lhm") or lhm_model._zarr_dataset() is None:
            LOGGER.info("Warm-up finished in %.1f s (LHM switched off or not configured)", time.monotonic() - started)
            return
        WARM_UP["stage"] = "preparing the LHM model"
        lhm_model._zarr_dataset()
        lhm_model.layer_geometry()
        lhm_model._imod()
        # One short sample absorbs the first-call setup (~10 s) that would otherwise delay the
        # user's first LHM section.
        to_wgs = importlib.import_module("geology_section").TO_WGS
        lhm_model.lhm_section({
            "coordinates": [list(to_wgs.transform(92500, 475148)), list(to_wgs.transform(93200, 475148))],
            "top": 20, "bottom": -150, "year": lhm_model.DEFAULT_YEAR,
        })
        LOGGER.info("Warm-up finished in %.1f s", time.monotonic() - started)
    except Exception:
        LOGGER.exception("Warm-up failed; requests will retry the imports themselves.")
    finally:
        WARM_UP.update(stage="ready", done=True)
# Which config.toml [sources] switch each data endpoint belongs to; switched-off sources are refused.
ENDPOINT_SOURCES = {
    "/api/salinity": "salinity", "/api/salinity-locations": "salinity",
    "/api/lhm-section": "lhm", "/api/lhm-cache/refresh": "lhm",
    "/api/heads": "heads", "/api/head-locations": "heads", "/api/head-cache/refresh": "heads",
    "/api/locations": "boreholes", "/api/borehole": "boreholes",
    "/api/nomenclator/refresh": "nomenclator",
    "/api/ahn-profile": "ahn",
}


def endpoint_enabled(path: str) -> bool:
    if path == "/api/section":
        return config.enabled("geotop") or config.enabled("regis")
    return path not in ENDPOINT_SOURCES or config.enabled(ENDPOINT_SOURCES[path])


ANALYSIS_LOCK = threading.Lock()
JOB_LOCK = threading.Lock()
WORKERS = ThreadPoolExecutor(max_workers=4, thread_name_prefix="hydrogeology")
# Local model sections get their own pool, so they never queue behind slow BRO network searches
# (map locations, borelogs, heads) that share WORKERS.
MODEL_PATHS = {"/api/section", "/api/salinity", "/api/lhm-section", "/api/ahn-profile"}
MODEL_WORKERS = ThreadPoolExecutor(max_workers=3, thread_name_prefix="hydrogeology-model")
# Heads have their own worker, so a head download never waits behind borelog or map-location
# searches on WORKERS (heads take precedence over borelogs). A superseded heads job is cancelled
# by the page (DELETE /api/jobs/{id}) and stops before its next series download.
HEAD_PATHS = {"/api/heads"}
HEAD_WORKERS = ThreadPoolExecutor(max_workers=2, thread_name_prefix="hydrogeology-heads")
NETCDF_PATHS = {"/api/section", "/api/salinity"}
NETCDF_LOCK = threading.Lock()
MAX_JOBS = 16
JOB_TTL_SECONDS = 300


@dataclass
class Job:
    future: Future[tuple[int, dict]]
    last_access: float
    cancel: threading.Event
    label: str = ""
    submitted: float = 0.0
    started: float | None = None  # set by the worker when the request starts running


JOBS: dict[str, Job] = {}
STARTED = time.monotonic()
# Work done directly while the browser waits (map tiles, cursor lookups), not as a background job.
ACTIVE_LOCK = threading.Lock()
ACTIVE: dict[int, tuple[str, float]] = {}
ACTIVE_IDS = itertools.count()


@contextmanager
def tracked(label: str) -> Iterator[None]:
    """Show a direct (non-job) piece of work in the server status while it runs."""
    key = next(ACTIVE_IDS)
    with ACTIVE_LOCK:
        ACTIVE[key] = (label, time.monotonic())
    try:
        yield
    finally:
        with ACTIVE_LOCK:
            ACTIVE.pop(key, None)
# What each background request does, for the page's server-status line.
JOB_LABELS = {
    "/api/section": "Geology section (GeoTOP, REGIS)",
    "/api/borehole": "Borelog",
    "/api/locations": "Borehole locations for the map",
    "/api/head-locations": "Groundwater wells for the map",
    "/api/heads": "Groundwater heads along the line",
    "/api/head-cache/refresh": "Refreshing the head cache",
    "/api/geology-cache/refresh": "Refreshing the borehole/geology cache",
    "/api/nomenclator/refresh": "Loading the DINOloket nomenclator",
    "/api/salinity": "Salinity section (NHI chloride)",
    "/api/salinity-locations": "Salinity measurement locations for the map",
    "/api/lhm-section": "LHM model section",
    "/api/lhm-cache/refresh": "Refreshing the LHM cache",
    "/api/ahn-profile": "AHN ground level along the line",
}


def job_label(path: str, payload: dict) -> str:
    label = JOB_LABELS.get(path, path)
    if path == "/api/borehole" and isinstance(payload.get("id"), str):
        label += f" {payload.get('object_type', '')} {payload['id']}".rstrip()
    elif path == "/api/lhm-section" and isinstance(payload.get("year"), int):
        label += f", year {payload['year']}"
    return label


def server_status() -> dict:
    """What the server is doing: running and queued background requests, direct work, and warm-up."""
    now = time.monotonic()
    with JOB_LOCK:
        pending = [(job.future.running(), job.label, now - (job.started or job.submitted))
                   for job in JOBS.values() if not job.future.done()]
    # Running: seconds since it started; queued: seconds it has been waiting.
    running = [{"label": label, "seconds": round(age)} for active, label, age in pending if active]
    with ACTIVE_LOCK:
        direct = list(ACTIVE.values())
    grouped: dict[str, list[float]] = {}
    for label, start in direct:
        grouped.setdefault(label, []).append(now - start)
    for label, ages in grouped.items():
        name = f"{label} ({len(ages)} at once)" if len(ages) > 1 else label
        running.append({"label": name, "seconds": round(max(ages))})
    queued = [{"label": label, "seconds": round(age)} for active, label, age in pending if not active]
    warming = not WARM_UP["done"]
    return {
        "status": "busy" if running or queued or warming else "idle",
        "running": sorted(running, key=lambda job: -job["seconds"]),
        "queued": sorted(queued, key=lambda job: -job["seconds"]),
        "warming_up": warming, "warm_up_stage": WARM_UP["stage"],
        "uptime_s": round(now - STARTED),
    }


def run_query(
    path: str, reader: Callable[[dict], dict], payload: dict, cancel: threading.Event | None = None,
) -> tuple[int, dict]:
    # LHM (zarr) runs concurrently with everything else. Geology and salinity both read
    # compressed NetCDF through the single global HDF5 lock; interleaving them was measured to be
    # ~3x slower than running them back to back (23-30 s vs 7.5 s), so they take turns.
    token = CANCEL_EVENT.set(cancel)
    try:
        if cancel is not None and cancel.is_set():
            raise JobCancelled("The request was cancelled before it started.")
        if path in NETCDF_PATHS:
            with NETCDF_LOCK:
                data = reader(payload)
        else:
            data = reader(payload)
        json.dumps(data, allow_nan=False)
        return 200, data
    except JobCancelled as error:
        LOGGER.info("Cancelled background request: %s", path)
        return 409, {"error": str(error), "cancelled": True}
    except ValueError as error:
        return 400, {"error": str(error)}
    except Exception:
        LOGGER.exception("Hydrogeological request failed: %s", path)
        return 500, {"error": "Hydrogeological query failed; see the server log."}
    finally:
        CANCEL_EVENT.reset(token)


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

    def send_png(self, body: bytes, immutable: bool) -> None:
        self.send_response(200)
        self.send_header("Content-Type", "image/png")
        self.send_header("Content-Length", str(len(body)))
        # Tile URLs carry the GeoPackage version (?v=...), so a versioned tile never changes.
        self.send_header("Cache-Control", "public, max-age=31536000, immutable" if immutable else "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.end_headers()
        self.wfile.write(body)

    def paleo_get(self) -> None:
        """Paleogeographic maps: GET slices (JSON), tiles (PNG) and identify (JSON)."""
        if not config.enabled("paleo"):
            self.send_json(403, {"error": "This data source is switched off in config.toml ([sources])."})
            return
        url = urlsplit(self.path)
        query = parse_qs(url.query)
        paleo = importlib.import_module("paleo")
        try:
            if url.path == "/api/paleo/slices":
                self.send_json(200, paleo.slices())
            elif match := re.fullmatch(r"/api/paleo/tiles/(-?\d+)/(\d+)/(\d+)/(\d+)\.png", url.path):
                year, z, x, y = map(int, match.groups())
                with tracked(f"Paleogeography map tiles, {paleo.slice_label(year)}"):
                    png = paleo.tile(year, z, x, y)
                self.send_png(png, immutable="v" in query)
            elif url.path == "/api/paleo/identify":
                value = lambda name: query.get(name, [""])[0]
                with tracked("Paleogeography unit at the cursor"):
                    found = paleo.identify(value("year"), float(value("lon")), float(value("lat")))
                self.send_json(200, found)
            else:
                self.send_json(404, {"error": "Not found"})
        except (ValueError, FileNotFoundError) as error:
            self.send_json(400, {"error": str(error)})
        except Exception:
            LOGGER.exception("Paleogeographic request failed: %s", self.path)
            self.send_json(500, {"error": "Paleogeographic request failed; see the server log."})

    def lhm_map_get(self) -> None:
        """LHM map layers (present day): GET info (JSON), tiles (PNG), identify and contours (JSON)."""
        if not config.enabled("lhm"):
            self.send_json(403, {"error": "This data source is switched off in config.toml ([sources])."})
            return
        url = urlsplit(self.path)
        query = parse_qs(url.query)
        value = lambda name: query.get(name, [""])[0]
        lhm_map = importlib.import_module("lhm_map")
        # The first request after a fresh install derives the national grids (about half a minute).
        first = "" if lhm_map.ready() else " (reading the model results, first time only)"
        try:
            if url.path == "/api/lhm-map/info":
                self.send_json(200, lhm_map.info())
            elif match := re.fullmatch(r"/api/lhm-map/tiles/([a-z0-9-]+)/(\d+)/(\d+)/(\d+)\.png", url.path):
                product, (z, x, y) = match.group(1), map(int, match.groups()[1:])
                with tracked(f"LHM map tiles, {product}{first}"):
                    png = lhm_map.tile(product, z, x, y)
                self.send_png(png, immutable="v" in query)
            elif url.path == "/api/lhm-map/identify":
                with tracked(f"LHM values at the cursor{first}"):
                    found = lhm_map.identify(float(value("lon")), float(value("lat")))
                self.send_json(200, found)
            elif url.path == "/api/lhm-map/contours":
                bbox = tuple(float(part) for part in value("bbox").split(","))
                if len(bbox) != 4:
                    raise ValueError("bbox must be west,south,east,north.")
                interval = float(value("interval")) if value("interval") not in ("", "auto") else None
                with tracked(f"LHM isohypses, aquifer {value('aquifer')}{first}"):
                    found = lhm_map.contours(value("aquifer"), bbox, interval)
                self.send_json(200, found)
            else:
                self.send_json(404, {"error": "Not found"})
        except (ValueError, FileNotFoundError) as error:
            self.send_json(400, {"error": str(error)})
        except Exception:
            LOGGER.exception("LHM map request failed: %s", self.path)
            self.send_json(500, {"error": "LHM map request failed; see the server log."})

    def do_GET(self) -> None:
        if self.path.startswith("/api/paleo/"):
            self.paleo_get()
        elif self.path.startswith("/api/lhm-map/"):
            self.lhm_map_get()
        elif self.path.startswith("/api/jobs/"):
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
                    "warming_up": not WARM_UP["done"], "warm_up_stage": WARM_UP["stage"],
                })
            else:
                status, result = job.future.result()
                self.send_json(status, result)
        elif self.path == "/api/status":
            self.send_json(200, server_status())
        elif self.path == "/api/config":
            lon, lat = importlib.import_module("geology_section").TO_WGS.transform(92841, 475148)
            self.send_json(200, {"center": [lat, lon], **config.summary()})
        elif self.path == "/":
            body = Path(__file__).with_name("geology_viewer.html").read_bytes()
            # The page reads which data sources are switched on from #app-config.
            sources = json.dumps({name: config.enabled(name) for name in config.SOURCES})
            body = body.replace(b'data-sources="{}"', b'data-sources="' + sources.replace('"', "&quot;").encode() + b'"', 1)
            basemaps = json.dumps(config.map_basemaps())
            body = body.replace(b'data-basemaps="null"', b'data-basemaps="' + basemaps.replace('"', "&quot;").encode() + b'"', 1)
            # ... and where the map opens ([map] in config.toml).
            (x, y), zoom = config.map_start()
            # pyproj directly: importing geology_section here would hold the page until the slow
            # scientific imports finish.
            from pyproj import Transformer
            lon, lat = Transformer.from_crs(28992, 4326, always_xy=True).transform(x, y)
            body = body.replace(b'data-center="[52.26084998269849,4.476727057963672]" data-zoom="13"',
                                f'data-center="[{lat},{lon}]" data-zoom="{zoom}"'.encode(), 1)
            # ... and its title ([page] title).
            title = html.escape(config.page_title()).encode()
            body = body.replace(b"<title>Hydrogeological system analysis |", b"<title>" + title + b" |", 1)
            body = body.replace(b"<h1>Hydrogeological system analysis</h1>", b"<h1>" + title + b"</h1>", 1)
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(body)
        else:
            self.send_json(404, {"error": "Not found"})

    def local_origin(self) -> bool:
        origin = self.headers.get("Origin")
        return not origin or origin in [
            f"http://127.0.0.1:{self.server.server_port}",
            f"http://localhost:{self.server.server_port}",
        ]

    def do_DELETE(self) -> None:
        """Cancel a background job whose result the page no longer needs."""
        if not self.path.startswith("/api/jobs/"):
            self.send_json(404, {"error": "Not found"})
            return
        if not self.local_origin():
            self.send_json(403, {"error": "Only the local interface may cancel queries."})
            return
        identifier = self.path.removeprefix("/api/jobs/")
        with JOB_LOCK:
            job = JOBS.pop(identifier, None)
        if job is None:
            self.send_json(404, {"error": "Background query expired or was not found."})
            return
        job.cancel.set()
        job.future.cancel()
        self.send_json(200, {"job_id": identifier, "status": "cancelled"})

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
            "/api/ahn-profile": ahn_profile,
        }
        if self.path not in readers:
            self.send_json(404, {"error": "Not found"})
            return
        if not endpoint_enabled(self.path):
            self.send_json(403, {"error": "This data source is switched off in config.toml ([sources])."})
            return
        if not self.local_origin():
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
                pool = (
                    MODEL_WORKERS if self.path in MODEL_PATHS
                    else HEAD_WORKERS if self.path in HEAD_PATHS else WORKERS
                )
                cancel = threading.Event()
                job = Job(None, now, cancel, job_label(self.path, payload), now)
                path, reader = self.path, readers[self.path]

                def task(job=job, path=path, reader=reader):
                    job.started = time.monotonic()
                    return run_query(path, reader, payload, cancel)

                job.future = pool.submit(task)
                JOBS[identifier] = job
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
    parser.add_argument("--port", type=int, default=config.settings().get("server", {}).get("port", 8765))
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO)
    # A crash inside a native library (GDAL, HDF5, lxml, ...) ends the process without a Python
    # traceback; faulthandler still writes every thread's stack to the log.
    faulthandler.enable(all_threads=True)
    # On Windows SO_REUSEADDR lets a second server bind a port that is already in use, after
    # which a stale older instance can keep answering requests. Fail loudly instead.
    ThreadingHTTPServer.allow_reuse_address = sys.platform != "win32"
    try:
        server = ThreadingHTTPServer(("127.0.0.1", args.port), Handler)
    except OSError as error:
        raise SystemExit(
            f"Port {args.port} is already in use ({error}). Is the Hydrogeology explorer already "
            "running? Stop the old instance or pass --port."
        ) from error
    print(f"Hydrogeology explorer: http://127.0.0.1:{args.port}", flush=True)
    threading.Thread(target=warm_up, name="warm-up", daemon=True).start()
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nStopping Hydrogeology explorer.", flush=True)
    finally:
        server.server_close()
        for pool in (WORKERS, MODEL_WORKERS, HEAD_WORKERS):
            pool.shutdown(wait=False, cancel_futures=True)


if __name__ == "__main__":
    main()
