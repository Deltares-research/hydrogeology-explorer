"""Offline tests for DINOloket archive heads and their combination with BRO heads."""

import test_support  # noqa: F401  (must come first: selects test_config.toml)
import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import pandas as pd
from shapely.geometry import LineString

import dino_heads
import head_cache
import heads
from test_geology_viewer import request_payload
from test_heads import location, observation

# Trimmed from a real export (B31H0697 filter 1): two metadata periods, a remark-only row.
CSV = '''"Periode aangevraagd:","01-01-1800","tot:","07-12-2026",,,,,,,,,
"Gegevens beschikbaar:","28-10-1999","tot:","31-12-2019",,,,,,,,,
"Datum:","07-12-2026",,,,,,,,,,,
"Referentie:","NAP",,,,,,,,,,,
,,,,,,,,,,,,
"NAP:","Normaal Amsterdams Peil",,,,,,,,,,,
,,,,,,,,,,,,
"Locatie","Filternummer","Externe aanduiding","X-coordinaat","Y-coordinaat","Maaiveld (cm t.o.v. NAP)","Datum maaiveld gemeten","Startdatum","Einddatum","Meetpunt (cm t.o.v. NAP)","Meetpunt (cm t.o.v. MV)","Bovenkant filter (cm t.o.v. NAP)","Onderkant filter (cm t.o.v. NAP)"
"B31H0697","001","31HP0697","92841","475148","59","13-03-1996","13-03-1996","07-05-2014","73","14","-541","-741"
"B31H0697","001","31HP0697","92841","475148","59","13-03-1996","07-05-2014","","71","12","",""
,,,,,,,,,,,,
"Locatie","Filternummer","Peildatum","Stand (cm t.o.v. MP)","Stand (cm t.o.v. MV)","Stand (cm t.o.v NAP)","Bijzonderheid","Opmerking","","","","",""
"B31H0697","001","28-10-1999","150","136","-77","","","","","","",""
"B31H0697","001","14-01-2001","150","136","-100","","","","","","",""
"B31H0697","001","14-02-2001","","","","N","piek","","","","",""
"B31H0697","001","14-03-2001","150","136","-200","","","","","","",""
'''


def dino_series(**changes):
    return {**dino_heads.parse_series(CSV, "B31H0697", 1), **changes}


class DinoParseTests(unittest.TestCase):
    def test_export_is_parsed_to_metres_nap_and_trimmed_to_2000(self):
        series = dino_heads.parse_series(CSV, "B31H0697", 1)
        self.assertEqual((series["first_date"], series["last_date"]), ("1999-10-28", "2019-12-31"))
        # Screen from the latest period that has one; reference levels from the latest period.
        self.assertEqual((series["screen_top_m_nap"], series["screen_bottom_m_nap"]), (-5.41, -7.41))
        self.assertEqual(series["tube_top_m_nap"], .71)
        self.assertEqual(series["ground_level_m_nap"], .59)
        self.assertEqual(series["measurements"], [
            ["2001-01-14", -1.0, None], ["2001-02-14", None, "N piek"], ["2001-03-14", -2.0, None],
        ])
        self.assertTrue(dino_heads.recent(series))
        json.dumps(series, allow_nan=False)

    def test_empty_unknown_and_mismatched_exports(self):
        empty = dino_heads.parse_series("", "B31H0697", 16)
        self.assertFalse(dino_heads.recent(empty))
        self.assertEqual(empty["measurements"], [])
        with self.assertRaisesRegex(ValueError, "unrecognised"):
            dino_heads.parse_series("<html><body>Resource not found</body></html>", "B31H0697", 1)
        with self.assertRaisesRegex(ValueError, "another well"):
            dino_heads.parse_series(CSV, "B31H0697", 2)

    def test_old_series_are_not_recent(self):
        old = CSV.replace('"tot:","31-12-2019"', '"tot:","30-11-1999"')
        self.assertFalse(dino_heads.recent(dino_heads.parse_series(old, "B31H0697", 1)))


class DinoSourceTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        patcher = patch.object(head_cache, "CACHE_PATH", Path(directory.name) / "heads.sqlite3")
        patcher.start()
        self.addCleanup(patcher.stop)
        self.line = LineString([(92341, 475148), (93341, 475148)])

    def test_tile_search_and_tube_downloads_are_cached(self):
        layer = SimpleNamespace(raise_for_status=lambda: None, json=lambda: {"features": [
            {"attributes": {"DINO_NR": "B31H0697", "X_RD_CRD": 92841, "Y_RD_CRD": 475148, "ST_CNT": 2}},
            {"attributes": {"DINO_NR": "B31H0001", "X_RD_CRD": 92841, "Y_RD_CRD": 475148, "ST_CNT": 0}},
        ]})
        export = SimpleNamespace(raise_for_status=lambda: None, text=CSV)
        with patch.object(dino_heads.requests, "Session") as factory:
            factory.return_value.__enter__.return_value.get.side_effect = [layer, export]
            wells = dino_heads.dino_tile((90000, 470000, 95000, 475000))
            self.assertEqual(wells, [{"dino_nr": "B31H0697", "x_rd": 92841., "y_rd": 475148., "tube_count": 2}])
            self.assertEqual(dino_heads.dino_tile((90000, 470000, 95000, 475000)), wells)
            series, _ = dino_heads.tube_series("B31H0697", 1)
            self.assertEqual(dino_heads.tube_series("B31H0697", 1)[0], series)
            self.assertEqual(factory.return_value.__enter__.return_value.get.call_count, 2)
            self.assertTrue(factory.return_value.__enter__.return_value.get.call_args.args[0].endswith("/B31H0697/001"))
        truncated = SimpleNamespace(raise_for_status=lambda: None, json=lambda: {"features": [], "exceededTransferLimit": True})
        with patch.object(dino_heads.requests, "Session") as factory, self.assertRaisesRegex(ValueError, "incomplete"):
            factory.return_value.__enter__.return_value.get.return_value = truncated
            dino_heads.dino_tile((0, 0, 5000, 5000))

    def test_batched_cache_reads_writes_and_refresh_guard(self):
        _, _, generation = head_cache.load("dino-well", "none")
        head_cache.store_many("dino-well", {"A": [1], "B": []}, "2026-12-08", generation)
        self.assertEqual(head_cache.load_many("dino-well", ["A", "B", "C"]), ({"A": [1], "B": []}, generation))
        head_cache.clear()
        head_cache.store_many("dino-well", {"A": [1]}, "2026-12-08", generation)  # stale generation
        self.assertEqual(head_cache.load_many("dino-well", ["A"])[0], {})

    def test_well_details_are_batched_metadata_and_cached(self):
        payload = [{"dinoId": "B31H0664", "levels": [
            {"piezometerNr": "001", "startDate": "1991-01-15", "endDate": "2007-08-28", "headCount": 353,
             "topHeightNap": -11.7, "bottomHeightNap": -13.7},
            {"piezometerNr": "006", "startDate": "1991-01-15", "endDate": "1999-08-28", "headCount": 352,
             "topHeightNap": None, "bottomHeightNap": None},
        ]}, {"dinoId": "B31H0685", "levels": []}]
        response = SimpleNamespace(raise_for_status=lambda: None, json=lambda: payload)
        with patch.object(dino_heads.requests, "Session") as factory:
            post = factory.return_value.__enter__.return_value.post
            post.return_value = response
            details = dino_heads.well_details(["B31H0664", "B31H0685", "B31H9999"])
            self.assertEqual(post.call_args.kwargs["json"], ["B31H0664", "B31H0685", "B31H9999"])
            # Tube numbers come from the service (they can skip); B31H9999 was not answered.
            self.assertEqual([t["tube_nr"] for t in details["B31H0664"]], [1, 6])
            self.assertEqual(details["B31H0685"], [])
            self.assertNotIn("B31H9999", details)
            self.assertEqual([dino_heads.recent(t) for t in details["B31H0664"]], [True, False])
            post.return_value = SimpleNamespace(raise_for_status=lambda: None, json=lambda: [])
            dino_heads.well_details(["B31H0664", "B31H0685", "B31H9999"])
            self.assertEqual(post.call_args.kwargs["json"], ["B31H9999"])
            post.return_value = SimpleNamespace(raise_for_status=lambda: None, json=lambda: [{"dinoId": "OTHER", "levels": []}])
            with self.assertRaisesRegex(ValueError, "unexpected record"):
                dino_heads.well_details(["B31H9999"])

    def test_dino_filters_complement_and_link_to_bro(self):
        bro_well = {"id": "GMW000000000001", "x_rd": 92841., "y_rd": 475148., "under_review": False,
                    "nitg_code": "B31H0697", "location_retrieved_at": "2026-12-01T00:00:00+00:00"}
        # BRO filter 1 has a recent dossier; filter 2 is only in DINO; filter 3 is DINO but pre-2000.
        locations = [location(source="bro")]
        wells = [{"dino_nr": "B31H0697", "x_rd": 92840., "y_rd": 475150., "tube_count": 3},
                 {"dino_nr": "B31H0698", "x_rd": 93000., "y_rd": 475100., "tube_count": 1},
                 {"dino_nr": "B31H0699", "x_rd": 93000., "y_rd": 478000., "tube_count": 1}]
        tube = lambda number, last="2011-12-30": {"tube_nr": number, "first_date": "1990-01-01", "last_date": last}
        details = {"B31H0697": [tube(1), tube(2), tube(3, "1999-01-01")], "B31H0698": [tube(1)]}
        failures = []
        with patch.object(dino_heads, "dino_tile", return_value=wells), patch.object(
            dino_heads, "well_details", return_value=details,
        ) as metadata, patch.object(dino_heads, "tube_series", side_effect=AssertionError("metadata only")):
            count = heads.add_dino_locations([(90000, 470000, 95000, 480000)], (90000, 470000, 96000, 476000),
                                             self.line, 250, {"B31H0697": bro_well}, locations, failures)
        self.assertEqual(count, 3)
        self.assertEqual(failures, [])
        # Only wells within the corridor are looked up, in one batch.
        self.assertEqual(sorted(metadata.call_args.args[0]), ["B31H0697", "B31H0698"])
        by_id = {record["id"]: record for record in locations}
        self.assertEqual(sorted(by_id), ["B31H0698_1", "GMW000000000001_1", "GMW000000000001_2"])
        self.assertEqual(by_id["GMW000000000001_1"]["dino_nr"], "B31H0697")
        linked = by_id["GMW000000000001_2"]
        self.assertEqual((linked["source"], linked["well_id"], linked["dino_nr"], linked["x_rd"]), ("dino", "GMW000000000001", "B31H0697", 92841.))
        self.assertEqual(by_id["B31H0698_1"]["well_id"], "B31H0698")
        json.dumps(locations, allow_nan=False)

    def test_dino_series_and_bro_extension_in_section_heads(self):
        dino_only = location(id="B31H0697_1", well_id="B31H0697", source="dino", dino_nr="B31H0697")
        extended = location(id="GMW000000000002_1", well_id="GMW000000000002", source="bro", dino_nr="B31H0697")
        inventory = {"locations": [dino_only, extended], "failures": []}
        bro = observation(location="GMW000000000002", values=[5., 6.], times=["2001-03-01", "2001-04-01"])
        with patch.object(heads, "search_recent_locations", return_value=inventory), patch.object(
            dino_heads, "tube_series", return_value=(dino_series(), "2026-12-07"),
        ), patch.object(heads.hpd.GroundwaterObs, "from_bro", return_value=bro):
            result = heads.retrieve_heads({**request_payload(), "include_measurements": True})
        self.assertEqual(result["failures"], [])
        by_id = {record["id"]: record for record in result["filters"]}
        only = by_id["B31H0697_1"]
        self.assertEqual(only["median_m_nap"], -1.5)
        self.assertEqual(only["missing_count"], 1)
        self.assertEqual(only["screen_mid_m_nap"], -6.41)
        self.assertEqual(only["qualifier_counts"], {"dino-archive": 3})
        self.assertEqual(only["measurements"][1]["remark"], "N piek")
        # DINO fills only the years before the first BRO value (2001-03-01): its 2001-03-14 value is dropped.
        combined = by_id["GMW000000000002_1"]
        self.assertEqual(combined["source_counts"], {"BRO": 2, "DINO": 2})
        self.assertEqual([m["source"] for m in combined["measurements"]], ["DINO", "DINO", "BRO", "BRO"])
        self.assertEqual(combined["median_m_nap"], 5.)
        self.assertEqual(combined["screen_mid_m_nap"], -6.)  # BRO metadata, not DINO
        self.assertIn("dinoloket", result["source"])
        self.assertIsNotNone(head_cache.load("head-series", "GMW000000000002_1+dino")[0])
        self.assertIsNone(head_cache.load("head-series", "GMW000000000002_1")[0])
        json.dumps(result, allow_nan=False)

    def test_disabled_dino_source_is_not_requested(self):
        extended = location(source="bro", dino_nr="B31H0697")
        with patch.object(heads, "search_recent_locations", return_value={"locations": [extended], "failures": []}), patch.object(
            heads.config, "enabled", side_effect=lambda name: name != "dino_heads",
        ), patch.object(dino_heads, "tube_series", side_effect=AssertionError("DINO is switched off")), patch.object(
            heads.hpd.GroundwaterObs, "from_bro", return_value=observation(),
        ):
            result = heads.retrieve_heads(request_payload())
        self.assertEqual(result["filters"][0]["source_counts"], {"BRO": 3})
        with patch.object(heads.config, "enabled", side_effect=lambda name: name != "dino_heads"), patch.object(
            dino_heads, "dino_tile", side_effect=AssertionError("DINO is switched off"),
        ), patch.object(heads.requests, "Session") as factory:
            factory.return_value.__enter__.return_value.post.return_value = SimpleNamespace(
                content=b"<response><responseType>dispatch</responseType><numberOfDocuments>0</numberOfDocuments></response>",
                raise_for_status=lambda: None)
            self.assertEqual(heads.search_recent_locations((92000, 475000, 94000, 476000))["locations"], [])


if __name__ == "__main__":
    unittest.main()
