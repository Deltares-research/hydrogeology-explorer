"""Persistent cache contracts for location inventories, logs and model sections."""

import test_support  # noqa: F401  (must come first: selects test_config.toml)
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from shapely.geometry import LineString

import borelogs
import geology_cache
import geology_section as geology
import head_cache
import webapp
import test_geology_viewer as fixtures


class GeologyCacheTests(unittest.TestCase):
    def setUp(self):
        fixtures.isolate_geology_cache(self)
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        patcher = patch.object(head_cache, "CACHE_PATH", Path(directory.name) / "heads.sqlite3")
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_log_reuses_source_intervals_but_reprojects_and_enforces_new_corridor(self):
        payload = {**fixtures.request_payload(), "id": "BHR000000000001", "object_type": "BHR-GT"}
        with patch.object(borelogs, "read_collection", return_value=fixtures.borehole_collection(payload["id"])) as reader:
            original = borelogs.retrieve_borehole(payload)
        self.assertEqual(reader.call_count, 1)
        self.assertFalse(original["borehole"]["from_cache"])
        payload["coordinates"] = [list(geology.TO_WGS.transform(x,475248)) for x in [92541,93541]]
        with patch.object(borelogs, "read_collection", side_effect=AssertionError("Must not download again")):
            cached = borelogs.retrieve_borehole(payload)
            self.assertTrue(cached["borehole"]["from_cache"])
            self.assertAlmostEqual(cached["borehole"]["distance_m"], 300, places=2)
            self.assertAlmostEqual(cached["borehole"]["offset_m"], 100, places=2)
            self.assertEqual(cached["borehole"]["intervals"], original["borehole"]["intervals"])
            self.assertEqual(cached["borehole"]["retrieved_at"], original["borehole"]["retrieved_at"])
            with self.assertRaisesRegex(ValueError, "corridor"):
                borelogs.retrieve_borehole({**payload, "buffer_m": 25})
        json.dumps(cached, allow_nan=False)

    def test_failed_or_wrong_id_boreholes_are_not_cached(self):
        payload = {**fixtures.request_payload(), "id": "BHR000000000001", "object_type": "BHR-GT"}
        for error in [OSError("BRO unavailable"), ValueError("Malformed log")]:
            with patch.object(borelogs, "read_collection", side_effect=error), self.assertRaises(type(error)):
                borelogs.retrieve_borehole(payload)
        with patch.object(borelogs, "read_collection", return_value=fixtures.borehole_collection("BHR000000000002")), self.assertRaises(ValueError):
            borelogs.retrieve_borehole(payload)
        self.assertEqual(geology_cache.refresh_geology_cache({})["removed_entries"], 0)

    def test_location_inventory_is_line_independent_and_filters_new_corridors(self):
        xml = b"""<response><responseType>dispatch</responseType><numberOfDocuments>1</numberOfDocuments>
        <dispatchDocument><broId>BHR000000000001</broId><underReview>ja</underReview>
        <standardizedLocation srsName="urn:ogc:def:crs:EPSG::28992"><pos>92841 475148</pos></standardizedLocation>
        </dispatchDocument></response>"""
        api = SimpleNamespace(apis={"BHR-G": "/sr/bhrg/v3"}, session=SimpleNamespace(
            post=lambda *args, **kwargs: SimpleNamespace(content=xml, raise_for_status=lambda: None),
        ))
        bbox = (90000.,475000.,95000.,480000.)
        line = LineString([(92341,475148),(93341,475148)])
        original, _ = borelogs.search_locations(api, bbox, "BHR-G", line, 250)
        api.session.post = lambda *args, **kwargs: self.fail("Cached inventory must avoid network")
        cached, matched = borelogs.search_locations(api, bbox, "BHR-G", LineString([(92341,475248),(93341,475248)]), 250)
        self.assertEqual(matched, 1)
        self.assertEqual(cached[0]["offset_m"], 100)
        self.assertTrue(cached[0]["from_cache"])
        self.assertTrue(cached[0]["under_review"])
        self.assertEqual(original[0]["retrieved_at"], cached[0]["retrieved_at"])
        missing, matched = borelogs.search_locations(api, bbox, "BHR-G", LineString([(92341,476148),(93341,476148)]), 25)
        self.assertEqual(missing, [])
        self.assertEqual(matched, 1)

    def test_model_sources_cache_independently_and_failures_are_retried(self):
        payload = fixtures.request_payload()
        with patch.object(geology, "geotop_section", return_value={"status":"ok","model":"test GeoTOP"}) as geotop, patch.object(
            geology, "regis_section", side_effect=OSError("REGIS unavailable"),
        ), self.assertLogs("geology_section", level="ERROR"):
            first = geology.analyze(payload)
        self.assertFalse(first["geotop"]["from_cache"])
        self.assertEqual(first["regis"]["status"], "error")
        with patch.object(geology, "geotop_section", side_effect=AssertionError("Must reuse successful GeoTOP")), patch.object(
            geology, "regis_section", return_value={"status":"ok","model":"test REGIS"},
        ) as regis:
            second = geology.analyze(payload)
        self.assertTrue(second["geotop"]["from_cache"])
        self.assertFalse(second["regis"]["from_cache"])
        self.assertEqual(first["geotop"]["retrieved_at"], second["geotop"]["retrieved_at"])
        regis.assert_called_once()
        # A new process must avoid all original model reads.
        code = (
            "from pathlib import Path;from unittest.mock import patch;import json,geology_cache,geology_section as g;"
            f"geology_cache.CACHE_PATH=Path({str(geology_cache.CACHE_PATH)!r});"
            "g.geotop_section=lambda *a: (_ for _ in ()).throw(AssertionError('GeoTOP read'));"
            "g.regis_section=lambda *a: (_ for _ in ()).throw(AssertionError('REGIS read'));"
            f"print(json.dumps(g.analyze({payload!r})))"
        )
        result = subprocess.run([sys.executable,"-c",code], cwd=Path(geology.__file__).parent,
                                capture_output=True,text=True,check=True,timeout=60)
        restarted = json.loads(result.stdout)
        self.assertTrue(restarted["geotop"]["from_cache"])
        self.assertTrue(restarted["regis"]["from_cache"])
        self.assertEqual(restarted["geotop"]["model"], "test GeoTOP")

    def test_cache_key_distinguishes_geometry_window_and_configured_sources(self):
        with patch.object(geology, "geotop_section", return_value={"status":"ok"}) as geotop, patch.object(
            geology,"regis_section",return_value={"status":"ok"},
        ) as regis:
            payload = fixtures.request_payload()
            geology.analyze(payload)
            geology.analyze(payload)
            self.assertEqual(geotop.call_count,1)
            geology.analyze({**payload,"bottom":-100})
            geology.analyze({**payload,"coordinates":payload["coordinates"][::-1]})
            with patch.dict(geology.os.environ, {"GEOTOP_PATH":"different-source.nc"}):
                geology.analyze(payload)
            self.assertEqual(geotop.call_count,4)
            self.assertEqual(regis.call_count,3)

    def test_refresh_is_separate_from_head_cache_and_discards_inflight_writes(self):
        _, _, generation = geology_cache.load("geotop","test")
        geology_cache.store("geotop","test",{"status":"ok"},"original",generation)
        _, _, head_generation = head_cache.load("head-series","filter")
        head_cache.store("head-series","filter",{"median":1.},"original",head_generation)
        self.assertEqual(geology_cache.refresh_geology_cache({})["removed_entries"],1)
        self.assertEqual(head_cache.load("head-series","filter")[0],{"median":1.})
        geology_cache.store("geotop","late",{"status":"ok"},"old request",generation)
        self.assertIsNone(geology_cache.load("geotop","late")[0])
        _, _, fresh_generation = geology_cache.load("geotop","new")
        geology_cache.store("geotop","new",{"status":"ok"},"new",fresh_generation)
        head_cache.clear()
        self.assertEqual(geology_cache.load("geotop","new")[0],{"status":"ok"})


class GeologyCacheServerTests(unittest.TestCase):
    call = fixtures.ServerTests.call

    def test_refresh_route_success_background_and_origin(self):
        for headers in [{},{"Prefer":"respond-async"}]:
            with patch.object(webapp,"refresh_geology_cache",return_value={"status":"ok","removed_entries":5}) as refresh:
                status,body = self.call("POST","/api/geology-cache/refresh","{}",headers)
                if headers:
                    self.assertEqual(status,202)
                    identifier = json.loads(body)["job_id"]
                    webapp.JOBS[identifier].future.result(timeout=5)
                    status,body = self.call("GET","/api/jobs/"+identifier)
                    webapp.JOBS.pop(identifier)
                self.assertEqual(status,200)
                self.assertEqual(json.loads(body)["removed_entries"],5)
                refresh.assert_called_once_with({})
        status,_ = self.call("POST","/api/geology-cache/refresh","{}",{"Origin":"https://example.com"})
        self.assertEqual(status,403)
