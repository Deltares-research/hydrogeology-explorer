"""Offline tests for recent BRO heads, map inventories and flow interpretation."""

import test_support  # noqa: F401  (must come first: selects test_config.toml)
import json
import threading
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import hydropandas as hpd
import pandas as pd
from pyproj import CRS
from shapely.geometry import LineString

import heads
import head_cache
import job_control
import webapp
import test_geology_viewer as viewer_tests
from test_geology_viewer import request_payload


def observation(values=None, times=None, qualifiers=None, **metadata):
    values = [1., 2., 3.] if values is None else values
    times = ["2001-01-15", "2001-02-15", "2001-03-15"] if times is None else times
    qualifiers = ["goedgekeurd"] * len(values) if qualifiers is None else qualifiers
    return hpd.GroundwaterObs(
        {"values": values, "qualifier": qualifiers}, index=pd.to_datetime(times, utc=True),
        **{
            "name": "GMW000000000001_1", "location": "GMW000000000001", "tube_nr": 1,
            "x": 92841., "y": 475148., "crs": CRS(28992), "unit": "m NAP",
            "screen_top": -5., "screen_bottom": -7., "ground_level": 1., "tube_top": 1.2,
            **metadata,
        },
    )


def location(**changes):
    return {
        "id": "GMW000000000001_1", "well_id": "GMW000000000001", "tube_nr": 1,
        "x_rd": 92841., "y_rd": 475148., "under_review": False, "dossiers": [],
        **changes,
    }


class HeadTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        patcher = patch.object(head_cache, "CACHE_PATH", Path(directory.name) / "heads.sqlite3")
        patcher.start()
        self.addCleanup(patcher.stop)
        # No DINO wells unless a test provides them (test_dino_heads.py covers the DINO source).
        dino = patch.object(heads.dino_heads, "dino_tile", return_value=[])
        dino.start()
        self.addCleanup(dino.stop)
        heads.well_relations.cache_clear()
        heads.dossier_period.cache_clear()
        self.addCleanup(heads.well_relations.cache_clear)
        self.addCleanup(heads.dossier_period.cache_clear)
        self.line = LineString([(92341, 475148), (93341, 475148)])
        self.now = pd.Timestamp("2026-11-12T10:00:00Z")

    def normalize(self, obs, **changes):
        return heads.normalize_head(obs, location(**changes), self.line, 250, self.now)

    def test_recent_median_screen_and_provenance(self):
        result = self.normalize(observation())
        self.assertEqual(result["median_m_nap"], 2.)
        self.assertEqual(result["screen_mid_m_nap"], -6.)
        self.assertEqual(result["distance_m"], 500.)
        self.assertEqual(result["offset_m"], 0.)
        self.assertEqual(result["count"], 3)
        self.assertEqual(result["unit"], "m NAP")
        self.assertEqual(result["monthly_medians"], {"2001-01": 1., "2001-02": 2., "2001-03": 3.})
        json.dumps(result, allow_nan=False)

    def test_period_quality_missing_duplicates_and_future_data(self):
        obs = observation(
            values=[99., 1., 3., 100., float("nan"), 50.],
            times=["1999-12-31", "2001-01-15", "2001-01-15", "2001-02-15", "2001-03-15", "2027-01-01"],
            qualifiers=["goedgekeurd", "goedgekeurd", "onbeslist", "afgekeurd", "goedgekeurd", "goedgekeurd"],
        )
        result = self.normalize(obs)
        self.assertEqual(result["downloaded_count"], 4)
        self.assertEqual(result["count"], 2)
        self.assertEqual(result["median_m_nap"], 2.)
        self.assertEqual(result["missing_count"], 1)
        self.assertEqual(result["rejected_count"], 1)
        self.assertEqual(result["duplicate_timestamps"], 1)
        self.assertEqual(result["measurements"][2]["value_m_nap"], 100.)
        self.assertFalse(result["measurements"][2]["used_for_median"])
        self.assertIsNone(result["measurements"][3]["value_m_nap"])
        json.dumps(result, allow_nan=False)

    def test_timestamp_timezone_is_preserved_as_utc(self):
        obs = observation(values=[1.], times=["2000-01-01T00:30:00+01:00"])
        result = self.normalize(obs)
        self.assertEqual(result["count"], 0)
        self.assertIsNone(result["median_m_nap"])

    def test_empty_series_and_invalid_screen_do_not_fabricate_results(self):
        empty = self.normalize(observation(values=[], times=[], qualifiers=[]))
        self.assertEqual(empty["count"], 0)
        self.assertIsNone(empty["median_m_nap"])
        invalid = self.normalize(observation(screen_top=float("nan")))
        self.assertEqual(invalid["median_m_nap"], 2.)
        self.assertIsNone(invalid["screen_mid_m_nap"])
        self.assertEqual(heads.flow_patterns([invalid])["lateral"], [])
        json.dumps(empty, allow_nan=False)

    def test_units_crs_and_corridor_are_enforced(self):
        for metadata in [{"unit": "cm"}, {"crs": CRS(4326)}, {"y": 476148}, {"tube_nr": 2}]:
            with self.subTest(metadata=metadata), self.assertRaises(ValueError):
                self.normalize(observation(**metadata))

    def test_dossier_metadata_request_does_not_load_observations(self):
        xml = b"""<response><responseType>dispatch</responseType><researchFirstDate>1980-01-01</researchFirstDate>
        <researchLastDate>2024-01-01</researchLastDate><underReview>ja</underReview></response>"""
        response = SimpleNamespace(content=xml, raise_for_status=lambda: None)
        with patch.object(heads, "metadata_get", return_value=response) as get:
            result = heads.dossier_period("GLD000000000011", "2026-11-12")
        self.assertTrue(result["recent"])
        self.assertTrue(result["under_review"])
        self.assertEqual(get.call_args.kwargs["params"]["observationPeriodBeginDate"], "9999-12-30")
        historical = SimpleNamespace(content=xml.replace(b"2024-01-01", b"1999-12-31"), raise_for_status=lambda: None)
        with patch.object(heads, "metadata_get", return_value=historical):
            self.assertFalse(heads.dossier_period("GLD000000000012", "2026-11-12")["recent"])
        unexpected = SimpleNamespace(content=xml.replace(b"</response>", b"<MeasurementTVP/></response>"), raise_for_status=lambda: None)
        with patch.object(heads, "metadata_get", return_value=unexpected), self.assertRaisesRegex(ValueError, "metadata-only"):
            heads.dossier_period("GLD000000000013", "2026-11-12")
        empty = SimpleNamespace(
            content=b"<response><responseType>dispatch</responseType><registrationStatus>geregistreerd</registrationStatus></response>",
            raise_for_status=lambda: None,
        )
        with patch.object(heads, "metadata_get", return_value=empty):
            self.assertFalse(heads.dossier_period("GLD000000000014", "2026-11-12")["recent"])

    def test_well_relations_only_keep_tubes_with_recent_dossiers(self):
        response = SimpleNamespace(
            raise_for_status=lambda: None,
            json=lambda: {"gmwBroId": "GMW000000000001", "monitoringTubeReferences": [
                {"tubeNumber": 1, "gldReferences": [{"broId": "GLD000000000001"}]},
                {"tubeNumber": 2, "gldReferences": [{"broId": "GLD000000000002"}]},
                {"tubeNumber": 3, "gldReferences": []},
            ]},
        )
        with patch.object(heads, "metadata_get", return_value=response), patch.object(
            heads, "dossier_period", side_effect=lambda identifier, _, generation=0: {"id": identifier, "recent": identifier.endswith("1")},
        ):
            tubes, failures = heads.well_tubes("GMW000000000001", "2026-11-12")
        self.assertEqual([tube["tube_nr"] for tube in tubes], [1])
        self.assertEqual(failures, [])

    def test_viewport_inventory_is_metadata_only_and_deduplicates_wells(self):
        xml = b"""<response><responseType>dispatch</responseType><numberOfDocuments>1</numberOfDocuments>
        <dispatchDocument><broId>GMW000000000001</broId><underReview>ja</underReview>
        <standardizedLocation srsName="urn:ogc:def:crs:EPSG::28992"><pos>92841 475148</pos></standardizedLocation>
        </dispatchDocument></response>"""
        response = SimpleNamespace(content=xml, raise_for_status=lambda: None)
        session = SimpleNamespace(post=lambda *args, **kwargs: response)
        tubes = [{"tube_nr": 1, "dossiers": [{"id": "GLD000000000001", "first_date": "1980-01-01", "last_date": "2021-01-01", "under_review": False}]}]
        with patch.object(heads.requests, "Session") as factory, patch.object(
            heads, "well_tubes", return_value=(tubes, []),
        ) as metadata, patch.object(heads.hpd.GroundwaterObs, "from_bro") as read:
            factory.return_value.__enter__.return_value = session
            result = heads.search_recent_locations((90000, 470000, 96000, 476000))
        self.assertEqual(result["status"], "ok")
        self.assertEqual(len(result["locations"]), 1)
        self.assertTrue(result["locations"][0]["under_review"])
        metadata.assert_called_once()
        read.assert_not_called()
        json.dumps(result, allow_nan=False)

    def test_oversized_map_extent_prioritises_line_corridor_for_heads(self):
        # The full NL bounding box needs far more than MAX_MAP_TILES (64) 5 km tiles; with a
        # line selected, the search must still succeed by prioritising its corridor.
        bounds = {"west": 3.0, "south": 50.5, "east": 7.5, "north": 54.0}
        payload = {**request_payload(), "bounds": bounds, "buffer_m": 250}
        empty = SimpleNamespace(
            content=b"<response><responseType>dispatch</responseType><numberOfDocuments>0</numberOfDocuments></response>",
            raise_for_status=lambda: None,
        )
        with patch.object(heads.requests, "Session") as factory, patch.object(
            heads, "well_tubes", return_value=([], []),
        ):
            factory.return_value.__enter__.return_value.post.return_value = empty
            result = heads.retrieve_head_locations(payload)
        self.assertNotEqual(result["status"], "error")
        self.assertTrue(result["tiles_truncated"])
        self.assertTrue(any("prioritising the selected line's search corridor" in w for w in result["warnings"]))
        json.dumps(result, allow_nan=False)

    def test_oversized_map_extent_with_diagonal_line_uses_true_corridor_not_bounding_box(self):
        # A long diagonal line's bounding box can cover almost the entire oversized extent even
        # though its real, buffered corridor is a thin strip; the search must succeed by
        # prioritising tiles actually near the line, not every tile inside its bounding box.
        bounds = {"west": 3.0, "south": 50.5, "east": 7.5, "north": 54.0}
        diagonal_coordinates = [list(heads.TO_WGS.transform(x, 475148 + x)) for x in [0, 100_000]]
        payload = {"coordinates": diagonal_coordinates, "bounds": bounds, "buffer_m": 250}
        empty = SimpleNamespace(
            content=b"<response><responseType>dispatch</responseType><numberOfDocuments>0</numberOfDocuments></response>",
            raise_for_status=lambda: None,
        )
        with patch.object(heads.requests, "Session") as factory, patch.object(
            heads, "well_tubes", return_value=([], []),
        ):
            factory.return_value.__enter__.return_value.post.return_value = empty
            result = heads.retrieve_head_locations(payload)
        self.assertNotEqual(result["status"], "error")
        self.assertTrue(result["tiles_truncated"])
        json.dumps(result, allow_nan=False)

    def test_well_metadata_disk_cache_reuses_success_across_days_and_memory_reset(self):
        response = SimpleNamespace(json=lambda: {
            "gmwBroId": "GMW_TEST", "monitoringTubeReferences": [{"tubeNumber": 1, "gldReferences": []}],
        })
        with patch.object(heads, "metadata_get", return_value=response) as get:
            for _ in range(10):
                self.assertEqual(heads.well_tubes("GMW_TEST", "2026-11-12"), ([], []))
            self.assertEqual(get.call_count, 1)
            heads.well_relations.cache_clear()
            heads.dossier_period.cache_clear()
            heads.well_tubes("GMW_TEST", "2026-11-13")
            self.assertEqual(get.call_count, 1)
            heads.refresh_head_cache({})
            heads.well_tubes("GMW_TEST", "2026-11-13")
            self.assertEqual(get.call_count, 2)

    def test_failed_relations_and_dossier_metadata_are_retried_not_cached(self):
        response = SimpleNamespace(json=lambda: {
            "gmwBroId": "GMW_TEST", "monitoringTubeReferences": [
                {"tubeNumber": 1, "gldReferences": [{"broId": "GLD_TEST"}]},
            ],
        })
        with patch.object(heads, "metadata_get", side_effect=[OSError("Temporary failure"), response]) as get:
            with self.assertRaises(OSError):
                heads.well_relations("GMW_TEST", "2026-11-12", 0)
            self.assertEqual(heads.well_relations("GMW_TEST", "2026-11-12", 0), ((1, ("GLD_TEST",)),))
            self.assertEqual(get.call_count, 2)
        with patch.object(heads, "dossier_period", side_effect=[
            OSError("Temporary dossier failure"), {"id": "GLD_TEST", "recent": True},
        ]) as period, self.assertLogs("heads", level="ERROR"):
            self.assertEqual(len(heads.well_tubes("GMW_TEST", "2026-11-12")[1]), 1)
            tubes, failures = heads.well_tubes("GMW_TEST", "2026-11-12")
            self.assertEqual(len(tubes), 1)
            self.assertEqual(failures, [])
            self.assertEqual(period.call_count, 2)

    def test_refresh_generation_isolates_inflight_memory_results(self):
        response = SimpleNamespace(json=lambda: {"gmwBroId": "GMW_TEST", "monitoringTubeReferences": []})
        with patch.object(heads, "metadata_get", return_value=response) as get:
            heads.well_relations("GMW_TEST", "2026-11-12", 0)
            heads.refresh_head_cache({})
            # Simulate an old in-flight HTTP request filling its LRU entry after cache_clear().
            heads.well_relations("GMW_TEST", "2026-11-12", 0)
            heads.well_tubes("GMW_TEST", "2026-11-12")
        self.assertEqual(get.call_count, 3)

    def test_malformed_relation_response_is_not_cached(self):
        invalid = SimpleNamespace(json=lambda: {
            "gmwBroId": "GMW_TEST", "monitoringTubeReferences": [{"tubeNumber": 1, "gldReferences": [{}]}],
        })
        valid = SimpleNamespace(json=lambda: {"gmwBroId": "GMW_TEST", "monitoringTubeReferences": []})
        with patch.object(heads, "metadata_get", side_effect=[invalid, valid]) as get:
            with self.assertRaisesRegex(ValueError, "dossier reference"):
                heads.well_relations("GMW_TEST", "2026-11-12")
            self.assertEqual(heads.well_relations("GMW_TEST", "2026-11-12"), ())
            self.assertEqual(get.call_count, 2)

    def test_series_are_requested_only_for_near_line_filters_and_keep_timezone(self):
        inventory = {"locations": [location()], "failures": []}
        with patch.object(heads, "search_recent_locations", return_value=inventory), patch.object(
            heads.hpd.GroundwaterObs, "from_bro", return_value=observation(),
        ) as read:
            result = heads.retrieve_heads(request_payload())
        self.assertEqual(result["filters"][0]["median_m_nap"], 2.)
        self.assertEqual(read.call_args.kwargs["tmin"], heads.START)
        self.assertIsNotNone(read.call_args.kwargs["tmax"].tzinfo)
        self.assertFalse(read.call_args.kwargs["to_wintertime"])
        self.assertFalse(read.call_args.kwargs["drop_duplicate_times"])
        json.dumps(result, allow_nan=False)
        inventory["locations"] = [location(y_rd=476148)]
        with patch.object(heads, "search_recent_locations", return_value=inventory), patch.object(
            heads.hpd.GroundwaterObs, "from_bro",
        ) as read, self.assertRaisesRegex(ValueError, "outside"):
            heads.retrieve_heads(request_payload())
        read.assert_not_called()

    def test_source_failures_are_reported(self):
        inventory = {"locations": [location()], "failures": []}
        with patch.object(heads, "search_recent_locations", return_value=inventory), patch.object(
            heads.hpd.GroundwaterObs, "from_bro", side_effect=OSError("service down"),
        ), self.assertLogs("heads", level="ERROR"):
            result = heads.retrieve_heads(request_payload())
        self.assertEqual(result["status"], "error")
        self.assertIn("service down", result["failures"][0]["error"])
        self.assertEqual(result["filters"], [])
        self.assertIsNone(head_cache.load("head-series", "GMW000000000001_1")[0])

    def test_downloaded_series_persist_and_reproject_for_a_new_line(self):
        inventory = {"locations": [location()], "failures": []}
        with patch.object(heads, "search_recent_locations", return_value=inventory), patch.object(
            heads.hpd.GroundwaterObs, "from_bro", return_value=observation(),
        ) as read:
            original = heads.retrieve_heads({**request_payload(), "include_measurements": True})
        self.assertEqual(read.call_count, 1)
        self.assertFalse(original["filters"][0]["from_cache"])
        self.assertTrue(original["measurements_included"])
        payload = request_payload()
        payload["coordinates"] = [
            list(heads.TO_WGS.transform(x, 475248)) for x in [92341, 93341]
        ][::-1]
        heads.well_relations.cache_clear()
        heads.dossier_period.cache_clear()
        with patch.object(heads, "search_recent_locations", return_value=inventory), patch.object(
            heads.hpd.GroundwaterObs, "from_bro", side_effect=AssertionError("Must reuse persisted download"),
        ):
            cached = heads.retrieve_heads({**payload, "include_measurements": True})
            summary = heads.retrieve_heads(payload)
        self.assertEqual(cached["status"], "ok")
        # The section response carries the median and metadata, not the (large) series.
        self.assertFalse(summary["measurements_included"])
        self.assertNotIn("measurements", summary["filters"][0])
        self.assertEqual(summary["filters"][0]["median_m_nap"], original["filters"][0]["median_m_nap"])
        self.assertTrue(summary["filters"][0]["from_cache"])
        a, b = original["filters"][0], cached["filters"][0]
        self.assertTrue(b["from_cache"])
        self.assertEqual(a["retrieved_at"], b["retrieved_at"])
        self.assertEqual(a["measurements"], b["measurements"])
        self.assertAlmostEqual(b["offset_m"], 100, places=2)
        self.assertAlmostEqual(b["distance_m"], 500, places=2)
        self.assertEqual(b["median_m_nap"], a["median_m_nap"])
        heads.refresh_head_cache({})
        with patch.object(heads, "search_recent_locations", return_value=inventory), patch.object(
            heads.hpd.GroundwaterObs, "from_bro", return_value=observation(),
        ) as read:
            heads.retrieve_heads(payload)
        self.assertEqual(read.call_count, 1)

    def test_persistent_tiles_reused_after_restart_and_filtered_before_series_lookup(self):
        xml = b"""<response><responseType>dispatch</responseType><numberOfDocuments>1</numberOfDocuments>
        <dispatchDocument><broId>GMW000000000001</broId><underReview>ja</underReview>
        <standardizedLocation srsName="urn:ogc:def:crs:EPSG::28992"><pos>92841 475148</pos></standardizedLocation>
        </dispatchDocument></response>"""
        response = SimpleNamespace(content=xml, raise_for_status=lambda: None)
        with patch.object(heads.requests, "Session") as factory, patch.object(heads, "well_tubes", return_value=([], [])):
            factory.return_value.__enter__.return_value.post.return_value = response
            heads.search_recent_locations((92000, 475000, 94000, 476000))
            self.assertEqual(factory.return_value.__enter__.return_value.post.call_count, 1)
        with patch.object(heads.requests, "Session") as factory, patch.object(heads, "well_tubes", return_value=([], [])) as tubes:
            factory.return_value.__enter__.return_value.post.side_effect = AssertionError("Must reuse cached tile")
            heads.search_recent_locations((92500, 475000, 93500, 476000))
            tubes.assert_called_once()
            tubes.reset_mock()
            heads.search_recent_locations((92500, 475000, 93500, 476000), LineString([(92500,475800),(93500,475800)]), 25)
            tubes.assert_not_called()
            factory.return_value.__enter__.return_value.post.assert_not_called()

    def test_lateral_and_vertical_comparisons_use_common_months_and_screen_depths(self):
        shallow = self.normalize(observation(values=[3., 3., 3.]))
        lateral = self.normalize(observation(values=[1., 1., 1.], x=93241, location="GMW000000000002"), id="GMW000000000002_1", well_id="GMW000000000002")
        deep = self.normalize(observation(values=[1., 1., 1.], screen_top=-15., screen_bottom=-17., tube_nr=2), id="GMW000000000001_2", tube_nr=2)
        flow = heads.flow_patterns([shallow, lateral, deep])
        self.assertEqual(flow["lateral"][0]["direction"], "towards B")
        self.assertAlmostEqual(flow["lateral"][0]["gradient"], .005)
        self.assertEqual(flow["vertical"][0]["direction"], "downward")
        self.assertEqual(flow["vertical"][0]["common_months"], 3)
        self.assertAlmostEqual(flow["vertical"][0]["gradient"], .2)
        # A different observation period must not imply a gradient from unrelated medians.
        lateral["monthly_medians"] = {"2010-01": 1., "2010-02": 1., "2010-03": 1.}
        self.assertEqual(heads.flow_patterns([shallow, lateral])["lateral"], [])
        self.assertEqual(heads.flow_patterns([shallow, deep])["lateral"], [])


    def test_section_heads_use_summary_without_decoding_the_series(self):
        inventory = {"locations": [location()], "failures": []}
        with patch.object(heads, "search_recent_locations", return_value=inventory), patch.object(
            heads.hpd.GroundwaterObs, "from_bro", return_value=observation(),
        ):
            first = heads.retrieve_heads(request_payload())
        self.assertNotIn("measurements", first["filters"][0])
        self.assertIsNotNone(head_cache.load("head-series", "GMW000000000001_1")[0],
                             "The full series is still cached for downloads.")
        loaded = []
        original_load = head_cache.load
        with patch.object(heads, "search_recent_locations", return_value=inventory), patch.object(
            head_cache, "load", side_effect=lambda namespace, key, **kw: loaded.append(namespace) or original_load(namespace, key, **kw),
        ):
            heads.retrieve_heads(request_payload())
        self.assertEqual(loaded, ["head-summary"], "A cached section request must not load the full series.")
        with self.assertRaisesRegex(ValueError, "include_measurements"):
            heads.retrieve_heads({**request_payload(), "include_measurements": "yes"})

    def test_cancelled_job_stops_before_downloading_series(self):
        inventory = {"locations": [location()], "failures": []}
        cancel = threading.Event()
        cancel.set()
        token = job_control.CANCEL_EVENT.set(cancel)
        try:
            with patch.object(heads, "search_recent_locations", return_value=inventory), patch.object(
                heads.hpd.GroundwaterObs, "from_bro", return_value=observation(),
            ) as read, self.assertRaises(job_control.JobCancelled):
                heads.retrieve_heads(request_payload())
        finally:
            job_control.CANCEL_EVENT.reset(token)
        read.assert_not_called()

    def test_series_download_in_parallel(self):
        locations = [location(), location(tube_nr=2, id="GMW000000000001_2")]
        inventory = {"locations": locations, "failures": []}
        both_started = threading.Barrier(2, timeout=5)

        def from_bro(well_id, tube_nr, **kwargs):
            both_started.wait()  # deadlocks (BrokenBarrierError) if downloads ran one at a time
            return observation(tube_nr=tube_nr)

        with patch.object(heads, "search_recent_locations", return_value=inventory), patch.object(
            heads.hpd.GroundwaterObs, "from_bro", side_effect=from_bro,
        ):
            result = heads.retrieve_heads(request_payload())
        self.assertEqual([record["tube_nr"] for record in result["filters"]], [1, 2])
        self.assertEqual(result["failures"], [])


class HeadServerTests(unittest.TestCase):
    call = viewer_tests.ServerTests.call

    def test_manual_cache_refresh_route_and_origin_check(self):
        with patch.object(webapp, "refresh_head_cache", return_value={"status": "ok", "removed_entries": 12}) as refresh:
            status, body = self.call("POST", "/api/head-cache/refresh", "{}")
            self.assertEqual(status, 200)
            self.assertEqual(json.loads(body)["removed_entries"], 12)
            refresh.assert_called_once_with({})
        status, _ = self.call("POST", "/api/head-cache/refresh", "{}", {"Origin": "https://example.com"})
        self.assertEqual(status, 403)

    def test_head_routes_and_validation(self):
        for route, name in [("/api/head-locations", "retrieve_head_locations"), ("/api/heads", "retrieve_heads")]:
            with self.subTest(route=route), patch.object(webapp, name, return_value={"status": "ok"}) as reader:
                status, body = self.call("POST", route, "{}")
                self.assertEqual(status, 200)
                self.assertEqual(json.loads(body)["status"], "ok")
                reader.assert_called_once_with({})
            status, _ = self.call("POST", route, "{}")
            self.assertEqual(status, 400)
            status, _ = self.call("POST", route, "{}", {"Origin": "https://example.com"})
            self.assertEqual(status, 403)
            with webapp.ANALYSIS_LOCK:
                status, _ = self.call("POST", route, "{}")
            self.assertEqual(status, 409)

    def test_background_request_returns_before_internet_lookup_finishes(self):
        release = threading.Event()
        def slow_reader(payload):
            if not release.wait(5):
                raise TimeoutError("Test reader was not released.")
            return {"status": "ok", "locations": []}
        identifier = None
        try:
            with patch.object(webapp, "retrieve_head_locations", side_effect=slow_reader), webapp.ANALYSIS_LOCK:
                status, body = self.call("POST", "/api/head-locations", "{}", {"Prefer": "respond-async"})
            self.assertEqual(status, 202)
            identifier = json.loads(body)["job_id"]
            status, body = self.call("GET", f"/api/jobs/{identifier}")
            self.assertEqual(status, 202)
            self.assertIn(json.loads(body)["status"], ["queued", "running"])
            status, _ = self.call("GET", "/")
            self.assertEqual(status, 200)
            release.set()
            webapp.JOBS[identifier].future.result(timeout=5)
            status, body = self.call("GET", f"/api/jobs/{identifier}")
            self.assertEqual(status, 200)
            self.assertEqual(json.loads(body)["locations"], [])
        finally:
            release.set()
            if identifier:
                webapp.JOBS.pop(identifier, None)

    def test_background_job_can_be_cancelled(self):
        started, finished = threading.Event(), threading.Event()
        seen = {}

        def slow_heads(payload):
            started.set()
            for _ in range(500):
                job_control.check_cancelled()
                threading.Event().wait(0.01)
            seen["completed"] = True
            return {"status": "ok"}

        identifier = None
        try:
            with patch.object(webapp, "retrieve_heads", side_effect=slow_heads):
                status, body = self.call("POST", "/api/heads", "{}", {"Prefer": "respond-async"})
                self.assertEqual(status, 202)
                identifier = json.loads(body)["job_id"]
                future = webapp.JOBS[identifier].future
                self.assertTrue(started.wait(5))
                status, _ = self.call("DELETE", f"/api/jobs/{identifier}", headers={"Origin": "https://example.com"})
                self.assertEqual(status, 403)
                status, body = self.call("DELETE", f"/api/jobs/{identifier}")
                self.assertEqual(status, 200)
                self.assertEqual(json.loads(body)["status"], "cancelled")
                code, result = future.result(timeout=5)
            self.assertEqual(code, 409)
            self.assertTrue(result["cancelled"])
            self.assertNotIn("completed", seen)
            self.assertNotIn(identifier, webapp.JOBS)
            status, _ = self.call("DELETE", f"/api/jobs/{identifier}")
            self.assertEqual(status, 404)
        finally:
            if identifier:
                webapp.JOBS.pop(identifier, None)

    def test_background_errors_are_returned_when_polled(self):
        for error, expected in [(ValueError("Invalid selection"), 400), (OSError("BRO unavailable"), 500)]:
            with self.subTest(error=error), patch.object(webapp, "retrieve_heads", side_effect=error), patch.object(
                webapp.LOGGER, "exception",
            ):
                status, body = self.call("POST", "/api/heads", "{}", {"Prefer": "respond-async"})
                self.assertEqual(status, 202)
                identifier = json.loads(body)["job_id"]
                webapp.JOBS[identifier].future.result(timeout=5)
                status, body = self.call("GET", f"/api/jobs/{identifier}")
                self.assertEqual(status, expected)
                self.assertIn("error", json.loads(body))
                webapp.JOBS.pop(identifier)
        status, _ = self.call("GET", "/api/jobs/nonexistent")
        self.assertEqual(status, 404)


if __name__ == "__main__":
    unittest.main()
