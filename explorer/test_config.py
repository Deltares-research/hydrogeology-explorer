"""Tests for config.toml handling and the data-source switches."""

import test_support  # noqa: F401  (must come first: selects test_config.toml)
import json
import os
from pathlib import Path
from types import SimpleNamespace
import threading
import time
import tempfile
import unittest
from unittest.mock import patch

import config
import test_geology_viewer as viewer_tests
import webapp


class ConfigFileTests(unittest.TestCase):
    def use(self, text: str) -> Path:
        directory = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(directory.cleanup)
        path = Path(directory.name) / "config.toml"
        path.write_text(text, encoding="utf-8")
        patcher = patch.dict(os.environ, {config.CONFIG_ENV: str(path)})
        patcher.start()
        self.addCleanup(patcher.stop)
        config.settings.cache_clear()
        self.addCleanup(config.settings.cache_clear)
        return path

    def test_paths_relative_to_the_config_file_and_environment_overrides(self):
        path = self.use('[paths]\ngeotop = "data/geotop.nc"\nregis = "C:/models/REGIS.nc"\n')
        self.assertEqual(Path(config.path_setting("geotop")), path.parent / "data" / "geotop.nc")
        self.assertEqual(Path(config.path_setting("regis")), Path("C:/models/REGIS.nc"))
        self.assertEqual(config.path_setting("chloride_3d"), "", "Unset paths are empty, not guessed.")
        with patch.dict(os.environ, {"GEOTOP_PATH": "override.nc"}):
            self.assertEqual(config.path_setting("geotop"), "override.nc")

    def test_require_names_the_missing_setting(self):
        self.use("")
        with self.assertRaisesRegex(FileNotFoundError, r"\[paths\] chloride_3d in config.toml"):
            config.require(config.path_setting("chloride_3d"), "chloride_3d")

    def test_sources_default_on_and_can_be_switched_off(self):
        self.use("[sources]\nlhm = false\n")
        self.assertFalse(config.enabled("lhm"))
        self.assertTrue(config.enabled("heads"))
        summary = config.summary()
        self.assertFalse(summary["sources"]["lhm"])
        self.assertIn("lhm_zarr", summary["paths"])

    def test_unknown_keys_and_bad_values_are_reported(self):
        self.use('[paths]\ngeotp = "x.nc"\n')
        with self.assertRaisesRegex(ValueError, "paths.geotp"):
            config.settings()
        self.use("[sourcez]\n")
        with self.assertRaisesRegex(ValueError, "sourcez"):
            config.settings()
        self.use('[sources]\nheads = "no"\n')
        with self.assertRaisesRegex(ValueError, "true or false"):
            config.enabled("heads")

    def test_map_start(self):
        self.use("")
        self.assertEqual(config.map_start(), ([92841.0, 475148.0], 13))
        self.use("[map]\ncenter_rd = [155000, 463000]\nzoom = 10\n")
        self.assertEqual(config.map_start(), ([155000.0, 463000.0], 10))
        self.use("[map]\nzoom = 30\n")
        with self.assertRaisesRegex(ValueError, "zoom"):
            config.map_start()

    def test_map_basemaps(self):
        self.use("")
        self.assertEqual(config.map_basemaps(), ["osm", "aerial", "satellite"])
        self.use('[map]\nbasemaps = ["aerial", "osm"]\n')
        self.assertEqual(config.map_basemaps(), ["aerial", "osm"])
        for bad in ('[]', '["osm", "osm"]', '["google"]', '"osm"'):
            self.use(f"[map]\nbasemaps = {bad}\n")
            with self.assertRaisesRegex(ValueError, "basemaps"):
                config.map_basemaps()

    def test_page_title(self):
        self.use("")
        self.assertEqual(config.page_title(), "Hydrogeological system analysis")
        self.use('[page]\ntitle = "Duin- en Bollenstreek"\n')
        self.assertEqual(config.page_title(), "Duin- en Bollenstreek")
        self.use('[page]\ntitle = ""\n')
        with self.assertRaisesRegex(ValueError, "title"):
            config.page_title()

    def test_example_config_is_valid(self):
        example = config.REPO_ROOT / "config.example.toml"
        self.use(example.read_text(encoding="utf-8"))
        self.assertTrue(all(config.enabled(name) for name in config.SOURCES))
        # All example paths are commented out: a fresh copy runs on public data only.
        self.assertEqual(config.settings().get("paths", {}), {})
        commented = [line for line in example.read_text(encoding="utf-8").splitlines() if line.startswith("# geotop = ")]
        self.assertEqual(len(commented), 1, "The example still documents each path.")


class SourceSwitchServerTests(unittest.TestCase):
    call = viewer_tests.ServerTests.call

    def test_switched_off_source_is_refused(self):
        with patch.object(config, "enabled", side_effect=lambda name: name != "lhm"):
            status, body = self.call("POST", "/api/lhm-section", "{}")
            self.assertEqual(status, 403)
            self.assertIn("switched off", json.loads(body)["error"])
            with patch.object(webapp, "retrieve_heads", return_value={"status": "ok"}):
                status, _ = self.call("POST", "/api/heads", "{}")
            self.assertEqual(status, 200)

    def test_status_lists_running_and_queued_work(self):
        running, queued, done = (SimpleNamespace(done=lambda: False, running=lambda: True),
                                 SimpleNamespace(done=lambda: False, running=lambda: False),
                                 SimpleNamespace(done=lambda: True, running=lambda: False))
        now = time.monotonic()
        jobs = {
            "a": webapp.Job(running, now, threading.Event(), webapp.job_label("/api/borehole", {"id": "BHR000000390869", "object_type": "BHR-G"}), now - 4),
            "b": webapp.Job(queued, now, threading.Event(), webapp.job_label("/api/lhm-section", {"year": 2078}), now - 1),
            "c": webapp.Job(done, now, threading.Event(), "finished", now - 9),
        }
        with patch.dict(webapp.JOBS, jobs, clear=True), patch.dict(webapp.WARM_UP, {"stage": "ready", "done": True}):
            status, body = self.call("GET", "/api/status")
        data = json.loads(body)
        self.assertEqual((status, data["status"]), (200, "busy"))
        self.assertEqual(data["running"], [{"label": "Borelog BHR-G BHR000000390869", "seconds": 4}])
        self.assertEqual(data["queued"], [{"label": "LHM model section, year 2078", "seconds": 1}])
        with patch.dict(webapp.JOBS, {}, clear=True), patch.dict(webapp.WARM_UP, {"stage": "ready", "done": True}):
            self.assertEqual(json.loads(self.call("GET", "/api/status")[1])["status"], "idle")

    def test_status_includes_direct_work_such_as_map_tiles(self):
        with patch.dict(webapp.JOBS, {}, clear=True), patch.dict(webapp.WARM_UP, {"stage": "ready", "done": True}):
            with webapp.tracked("Paleogeography map tiles, 2000 AD"), webapp.tracked("Paleogeography map tiles, 2000 AD"):
                data = json.loads(self.call("GET", "/api/status")[1])
                self.assertEqual(data["status"], "busy")
                self.assertEqual([job["label"] for job in data["running"]],
                                 ["Paleogeography map tiles, 2000 AD (2 at once)"])
            self.assertEqual(json.loads(self.call("GET", "/api/status")[1])["status"], "idle")

    def test_section_needs_geotop_or_regis(self):
        with patch.object(config, "enabled", side_effect=lambda name: name not in {"geotop", "regis"}):
            status, _ = self.call("POST", "/api/section", "{}")
        self.assertEqual(status, 403)

    def test_page_carries_sources_and_map_start(self):
        with patch.object(config, "enabled", side_effect=lambda name: name != "salinity"), patch.object(
            config, "map_start", return_value=([155000.0, 463000.0], 10),
        ), patch.object(config, "page_title", return_value="Duin- & Bollenstreek"), patch.object(
            config, "map_basemaps", return_value=["osm", "aerial"],
        ):
            status, body = self.call("GET", "/")
        self.assertEqual(status, 200)
        page = body.decode()
        self.assertIn('data-basemaps="[&quot;osm&quot;, &quot;aerial&quot;]"', page)
        self.assertIn("&quot;salinity&quot;: false", page)
        self.assertIn('data-zoom="10"', page)
        self.assertIn("<h1>Duin- &amp; Bollenstreek</h1>", page)
        self.assertIn("<title>Duin- &amp; Bollenstreek | Hydrogeology explorer</title>", page)
        self.assertNotIn("52.26084998269849", page, "The configured map centre replaces the default.")


if __name__ == "__main__":
    unittest.main()
