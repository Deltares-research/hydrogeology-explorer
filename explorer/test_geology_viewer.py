"""Offline regression tests: python -m unittest discover -s <this directory>."""

import test_support  # noqa: F401  (must come first: selects test_config.toml)
import json
from pathlib import Path
import tempfile
import unittest
from email.message import Message
from io import BytesIO
from types import SimpleNamespace
from unittest.mock import patch

import numpy as np
import xarray as xr
import geopandas as gpd
import pandas as pd
from pyproj import CRS
from shapely.geometry import LineString, box

import borelogs
import geology_section as geology
import hydraulics
import webapp
import geology_cache


def isolate_geology_cache(test):
    directory = tempfile.TemporaryDirectory()
    test.addCleanup(directory.cleanup)
    patcher = patch.object(geology_cache, "CACHE_PATH", Path(directory.name) / "geology.sqlite3")
    patcher.start()
    test.addCleanup(patcher.stop)


def original_model_path(model, bbox):
    """Stand-in for preferred_local_path that ignores tiled copies (tests of the original-file /
    OPeNDAP choice patch Path.is_file globally, which would otherwise "find" a tiled copy)."""
    return geology.model_paths(model)[0]


def request_payload():
    return {
        "coordinates": [list(geology.TO_WGS.transform(x, 475148)) for x in [92341, 93341]],
        "top": 20, "bottom": -150,
    }


def voxel_dataset():
    return xr.Dataset(
        {
            "lithok": (("y", "x", "z"), np.array([[[6, 2, np.nan], [5, 1, np.nan]]] * 2, dtype=np.float32)),
            "strat": (("y", "x", "z"), np.array([[[4050, 6420, np.nan], [4050, 1010, np.nan]]] * 2, dtype=np.float32)),
        },
        coords={"x": [100, 200], "y": [500, 400], "z": [-.75, -.25, .25]},
        attrs={"title": "Synthetic GeoTOP test"},
    )


def borehole_collection(identifier="BHR_TEST", x=92841, y=475148, datum="NAP", surface=2.0, soil_field="geotechnicalSoilName"):
    header = gpd.GeoDataFrame(
        {"nr": [identifier], "x": [x], "y": [y], "surface": [surface], "vertical_datum": [datum]},
        geometry=gpd.points_from_xy([x], [y]), crs=28992,
    )
    data = pd.DataFrame({
        "nr": [identifier] * 3, "top": [0.0, 1.0, 3.0], "bottom": [1.0, 3.0, 5.0],
        soil_field: ["sterkZandigeKlei", "matigSiltigZand", None],
    })
    return SimpleNamespace(header=header, data=data, has_inclined=False)


class BorelogTests(unittest.TestCase):
    def setUp(self):
        isolate_geology_cache(self)
        self.line = LineString([(92341, 475148), (93341, 475148)])

    def test_depth_nap_and_projection_preserve_observed_classes(self):
        collection = borehole_collection(y=475248)
        records, warnings = borelogs.normalize_collection(collection, "BHR-GT", self.line, 250)
        self.assertEqual(warnings, [])
        self.assertEqual(len(records), 1)
        record = records[0]
        self.assertEqual(record["id"], "BHR_TEST")
        self.assertEqual(record["distance_m"], 500)
        self.assertEqual(record["offset_m"], 100)
        self.assertEqual(record["intervals"][0], {
            "top_depth_m": 0.0, "bottom_depth_m": 1.0, "top_nap_m": 2.0, "bottom_nap_m": 1.0,
            "lithology": "sterkZandigeKlei", "classification_field": "geotechnicalSoilName",
        })
        self.assertIsNone(record["intervals"][-1]["lithology"])
        self.assertIn("no soil description", " ".join(record["warnings"]))
        json.dumps(record, allow_nan=False)

    def test_true_corridor_not_bounding_box(self):
        records, _ = borelogs.normalize_collection(borehole_collection(y=475448), "BHR-GT", self.line, 250)
        self.assertEqual(records, [])
        records, _ = borelogs.normalize_collection(borehole_collection(x=93441), "BHR-GT", self.line, 250)
        self.assertEqual(records[0]["distance_m"], 1000)
        self.assertEqual(records[0]["offset_m"], 100)

    def test_unknown_datum_missing_elevation_and_inclination_remain_depth_only(self):
        for datum, surface, inclined in [("TAW", 2, False), (None, 2, False), ("NAP", np.nan, False), ("NAP", 2, True)]:
            collection = borehole_collection(datum=datum, surface=surface)
            collection.has_inclined = inclined
            with self.subTest(datum=datum, surface=surface, inclined=inclined):
                records, _ = borelogs.normalize_collection(collection, "BHR-GT", self.line, 250)
                self.assertFalse(records[0]["nap_projectable"])
                self.assertIsNone(records[0]["intervals"][0]["top_nap_m"])
                self.assertTrue(records[0]["warnings"])
                json.dumps(records, allow_nan=False)

    def test_datum_on_the_collection_as_geost_05_returns_it(self):
        # geost >= 0.5 has no vertical_datum header column; the datum is a CRS on the collection.
        for crs, projectable in [(CRS.from_epsg(5709), True), (CRS.from_user_input("Unknown_height_system_(meters)"), False),
                                 (None, False)]:
            collection = borehole_collection()
            collection.header = collection.header.drop(columns=["vertical_datum"])
            collection.vertical_datum = crs
            with self.subTest(datum=getattr(crs, "name", None)):
                records, _ = borelogs.normalize_collection(collection, "BHR-GT", self.line, 250)
                self.assertEqual(records[0]["nap_projectable"], projectable)
                self.assertEqual(records[0]["intervals"][0]["top_nap_m"], 2.0 if projectable else None)
                json.dumps(records, allow_nan=False)

    def test_invalid_depths_overlap_and_geological_schema(self):
        collection = borehole_collection()
        collection.data = collection.data.rename(columns={"geotechnicalSoilName": "soilNameNEN5104"})
        collection.data.loc[0, "top"] = -1
        collection.data.loc[2, "top"] = 2
        records, _ = borelogs.normalize_collection(collection, "BHR-G", self.line, 250)
        self.assertEqual(len(records[0]["intervals"]), 2)
        self.assertEqual(records[0]["intervals"][0]["classification_field"], "soilNameNEN5104")
        self.assertIn("invalid/missing", " ".join(records[0]["warnings"]))
        self.assertIn("Overlapping", " ".join(records[0]["warnings"]))

    def test_empty_header_unrecognised_fields_and_crs_are_errors(self):
        for change in ["header", "schema", "crs"]:
            collection = borehole_collection()
            if change == "header":
                collection.header = collection.header.iloc[:0]
            elif change == "schema":
                collection.data = collection.data.drop(columns="top")
            else:
                collection.header = collection.header.to_crs(4326)
            with self.subTest(change=change), self.assertRaises(ValueError):
                borelogs.normalize_collection(collection, "BHR-GT", self.line, 250)

    def test_map_extent_search_returns_locations_without_loading_lithology(self):
        bounds = {
            "west": geology.TO_WGS.transform(91841, 474148)[0],
            "south": geology.TO_WGS.transform(92841, 474148)[1],
            "east": geology.TO_WGS.transform(93841, 474148)[0],
            "north": geology.TO_WGS.transform(92841, 476148)[1],
        }
        def api_factory():
            return SimpleNamespace(session=SimpleNamespace(close=lambda: None))
        ids = {"BHR-G": "1", "BHR-GT": "2", "BHR-P": "3"}
        def search(_api, _bbox, object_type, line, buffer, include_outside_corridor=False):
            self.assertIsNotNone(line)
            self.assertEqual(buffer, 250)
            self.assertTrue(include_outside_corridor)
            return ([{
                "id": f"BHR00000000000{ids[object_type]}",
                "object_type": object_type, "x_rd": 92841, "y_rd": 476148,
                "longitude": 4.4, "latitude": 52.1, "under_review": True,
                "distance_m": 500, "offset_m": 1000,
            }], 1)
        with patch.object(borelogs.geost.bro, "BroApi", side_effect=api_factory), patch.object(
            borelogs, "search_locations", side_effect=search,
        ), patch.object(borelogs.geost, "bro_api_read") as read:
            result = borelogs.retrieve_locations({**request_payload(), "bounds": bounds})
        self.assertEqual(len(result["locations"]), 3)
        self.assertTrue(all(location["under_review"] for location in result["locations"]))
        self.assertTrue(all(location["offset_m"] == 1000 for location in result["locations"]))
        self.assertEqual(result["boreholes"], [])
        self.assertTrue(result["line_valid"])
        read.assert_not_called()
        json.dumps(result, allow_nan=False)

    def test_oversized_map_extent_prioritises_line_corridor_instead_of_failing(self):
        # The full NL bounding box needs far more than MAX_MAP_TILES (64) 5 km tiles; with a
        # line selected, the search must still succeed by prioritising its corridor.
        bounds = {"west": 3.0, "south": 50.5, "east": 7.5, "north": 54.0}
        def api_factory():
            return SimpleNamespace(session=SimpleNamespace(close=lambda: None))
        with patch.object(borelogs.geost.bro, "BroApi", side_effect=api_factory), patch.object(
            borelogs, "search_locations", return_value=([], 0),
        ) as search, patch.object(borelogs.geost, "bro_api_read") as read:
            result = borelogs.retrieve_locations({**request_payload(), "bounds": bounds})
        self.assertNotEqual(result["status"], "error")
        self.assertTrue(result["tiles_truncated"])
        self.assertTrue(all(
            "prioritising the selected line's search corridor" in " ".join(source["warnings"])
            for source in result["sources"]
        ))
        self.assertLessEqual(search.call_count, len(borelogs.SOIL_FIELDS) * borelogs.MAX_MAP_TILES)
        read.assert_not_called()
        json.dumps(result, allow_nan=False)

    def test_empty_map_results_do_not_read_borehole_objects(self):
        bounds = {
            "west": geology.TO_WGS.transform(91841, 474148)[0],
            "south": geology.TO_WGS.transform(92841, 474148)[1],
            "east": geology.TO_WGS.transform(93841, 474148)[0],
            "north": geology.TO_WGS.transform(92841, 476148)[1],
        }
        api = SimpleNamespace(session=SimpleNamespace(close=lambda: None))
        with patch.object(borelogs.geost.bro, "BroApi", return_value=api), patch.object(
            borelogs, "search_locations", return_value=([], 0),
        ), patch.object(borelogs.geost, "bro_api_read") as read:
            result = borelogs.retrieve_locations({"bounds": bounds})
        self.assertEqual(result["status"], "ok")
        self.assertEqual(result["locations"], [])
        self.assertEqual([source["matched_ids"] for source in result["sources"]], [0, 0, 0])
        read.assert_not_called()
        json.dumps(result, allow_nan=False)

    def test_map_tiles_cover_extent_and_reject_unbounded_search(self):
        tiles, truncated = borelogs.map_tiles((0, 0, 11_000, 6_000))
        self.assertEqual(len(tiles), 6)
        self.assertFalse(truncated)
        self.assertEqual(tiles[0], (0, 0, 5_000, 5_000))
        self.assertEqual(tiles[-1], (10_000, 5_000, 11_000, 6_000))
        with self.assertRaisesRegex(ValueError, "zoom in"):
            borelogs.map_tiles((0, 0, 50_000, 50_000))

    def test_map_tiles_prioritises_priority_line_corridor_when_too_large(self):
        # 0,0 to 50000,50000 at 5000 m tiles is a 10x10=100 tile grid, over MAX_MAP_TILES (64).
        priority_line = LineString([(500, 500), (1_000, 1_000)])
        tiles, truncated = borelogs.map_tiles((0, 0, 50_000, 50_000), priority_line, 10)
        self.assertTrue(truncated)
        self.assertEqual(len(tiles), borelogs.MAX_MAP_TILES)
        self.assertEqual(tiles[0], (0, 0, 5_000, 5_000), "The prioritised tile must come first.")
        full_diagonal = LineString([(0, 0), (50_000, 50_000)])
        with self.assertRaisesRegex(ValueError, "search corridor alone"):
            borelogs.map_tiles((0, 0, 50_000, 50_000), full_diagonal, 25_000)

    def test_map_tiles_priority_uses_true_line_distance_not_bounding_box(self):
        # A diagonal line's bounding box can cover almost the entire oversized extent even
        # though the real, buffered corridor along the line is a thin strip; only tiles
        # actually within the buffer of the line itself may be prioritised, not every tile
        # inside the line's bounding box (which previously caused long diagonal lines to fail
        # outright even when their true corridor easily fit within MAX_MAP_TILES). The 10x10
        # grid still exceeds MAX_MAP_TILES overall, so truncation of the rest of the extent is
        # still expected - the regression is specifically that the corridor itself must not be
        # treated as needing the whole bounding box.
        diagonal_line = LineString([(0, 0), (50_000, 50_000)])
        tiles, truncated = borelogs.map_tiles((0, 0, 50_000, 50_000), diagonal_line, 250)
        self.assertTrue(truncated)
        near_line_tiles = [tile for tile in tiles if box(*tile).distance(diagonal_line) <= 250]
        self.assertLess(len(near_line_tiles), borelogs.MAX_MAP_TILES, "The true corridor must be far smaller than its bounding box.")
        start_tile, end_tile = (0, 0, 5_000, 5_000), (45_000, 45_000, 50_000, 50_000)
        self.assertIn(start_tile, tiles, "Tiles near the line's start must be prioritised.")
        self.assertIn(end_tile, tiles, "Tiles near the line's end must also be prioritised, not just its start corner.")
        far_corner = (45_000, 0, 50_000, 5_000)
        self.assertNotIn(far_corner, tiles, "A tile far from the line but inside its bounding box must not be prioritised.")

    def test_map_line_has_no_maximum_length_or_bounding_box_cap(self):
        # Corridor offset/distance display may still use a long, wide-bounding-box line; only
        # the borehole/head map-extent tile search has its own, independent size limit.
        line, valid = borelogs.map_line([[4.0, 51.0], [7.0, 51.0], [7.0, 53.5]])
        self.assertTrue(valid)
        self.assertGreater(line.length, 100_000)
        short_line, short_valid = borelogs.map_line([[4.5, 52.1], [4.50089, 52.1]])
        self.assertFalse(short_valid)

    def test_map_line_accepts_many_vertex_lines_up_to_the_raised_cap(self):
        # A long, meaningfully bent transect needs more than the historical 30-vertex cap;
        # locations searches must not silently lose their corridor once a line exceeds it.
        many_vertices = [[4.0 + i * 0.001, 51.0 + i * 0.001] for i in range(50)]
        line, valid = borelogs.map_line(many_vertices)
        self.assertTrue(valid)
        self.assertEqual(len(line.coords), 50)
        with self.assertRaisesRegex(ValueError, f"2 to {geology.MAX_LINE_VERTICES} vertices"):
            borelogs.map_line([[4.0, 51.0]] * (geology.MAX_LINE_VERTICES + 1))

    def test_characteristics_latitude_longitude_axis_and_corridor(self):
        lon, lat = geology.TO_WGS.transform(92841, 475148)
        xml = f"""<response><responseType>dispatch</responseType><numberOfDocuments>2</numberOfDocuments>
        <dispatchDocument><broId>BHR000000000001</broId><standardizedLocation srsName="urn:ogc:def:crs:EPSG::4326">
        <pos>{lat} {lon}</pos></standardizedLocation></dispatchDocument>
        <dispatchDocument><broId>BHR000000000002</broId><standardizedLocation srsName="urn:ogc:def:crs:EPSG::28992">
        <pos>92841 476148</pos></standardizedLocation></dispatchDocument></response>""".encode()
        locations, count = borelogs.parse_characteristics(xml, "BHR-G", self.line, 250)
        self.assertEqual(count, 2)
        self.assertEqual(len(locations), 1)
        self.assertAlmostEqual(locations[0]["x_rd"], 92841, places=2)
        self.assertEqual(locations[0]["offset_m"], 0)
        all_locations, _ = borelogs.parse_characteristics(xml, "BHR-G", self.line, 250, include_outside_corridor=True)
        self.assertEqual(len(all_locations), 2)
        self.assertEqual(all_locations[1]["offset_m"], 1000)
        with self.assertRaisesRegex(ValueError, "incomplete"):
            borelogs.parse_characteristics(xml.replace(b">2</number", b">3</number"), "BHR-G", self.line, 250)

    def test_on_demand_log_and_validation(self):
        collection = borehole_collection("BHR000000000001")
        payload = {**request_payload(), "id": "BHR000000000001", "object_type": "BHR-GT"}
        with patch.object(borelogs.geost, "bro_api_read", return_value=collection):
            result = borelogs.retrieve_borehole(payload)
        self.assertEqual(result["borehole"]["id"], payload["id"])
        for key, value in [("id", "invalid"), ("object_type", "CPT"), ("buffer_m", 999)]:
            with self.subTest(key=key), self.assertRaises(ValueError):
                borelogs.retrieve_borehole({**payload, key: value})

    def test_bhr_p_soil_boreholes_use_standard_soil_name_and_bhrp_schema(self):
        # BHR-P (bodemkundig/soil-survey boreholes) use a different soil-classification field
        # and XML schema than BHR-G/BHR-GT; both must be dispatched correctly by object_type.
        collection = borehole_collection("BHR000000000003", soil_field="standardSoilName")
        records, warnings = borelogs.normalize_collection(collection, "BHR-P", self.line, 250)
        self.assertEqual(warnings, [])
        self.assertEqual(records[0]["intervals"][0]["classification_field"], "standardSoilName")
        self.assertEqual(records[0]["intervals"][0]["lithology"], "sterkZandigeKlei")
        payload = {**request_payload(), "id": "BHR000000000003", "object_type": "BHR-P"}
        with patch.object(borelogs.geost, "bro_api_read", return_value=collection) as reader:
            result = borelogs.retrieve_borehole(payload)
        self.assertEqual(result["borehole"]["object_type"], "BHR-P")
        self.assertIn("standardSoilName", str(reader.call_args.kwargs["schema"]))

    def test_in_onderzoek_status_preserved_in_search_and_logs(self):
        xml = """<response><responseType>dispatch</responseType><numberOfDocuments>3</numberOfDocuments>{}</response>"""
        for value, expected in [("ja", True), ("nee", False), (None, None)]:
            documents = "".join(
                f'<dispatchDocument><broId>BHR{i:012}</broId>'
                + (f"<underReview>{status}</underReview>" if status else "")
                + '<standardizedLocation srsName="urn:ogc:def:crs:EPSG::28992">'
                '<pos>92841 475148</pos></standardizedLocation></dispatchDocument>'
                for i, status in enumerate(["ja", "nee", None])
            )
            locations, count = borelogs.parse_characteristics(xml.format(documents).encode(), "BHR-G", self.line, 250)
            self.assertEqual(count, 3)
            self.assertEqual([r["under_review"] for r in locations], [True, False, None])
            collection = borehole_collection("BHR000000000001")
            collection.header["under_review"] = value
            geology_cache.refresh_geology_cache({})
            payload = {**request_payload(), "id": "BHR000000000001", "object_type": "BHR-GT"}
            with self.subTest(value=value), patch.object(borelogs.geost, "bro_api_read", return_value=collection) as reader:
                result = borelogs.retrieve_borehole(payload)
            self.assertIs(result["borehole"]["under_review"], expected)
            self.assertIn("under_review", reader.call_args.kwargs["schema"])

    def test_search_does_not_exclude_in_onderzoek(self):
        response = SimpleNamespace(content=b"<response><responseType>dispatch</responseType></response>",
                                   raise_for_status=lambda: None)
        with patch.object(borelogs.geost.bro, "BroApi") as factory:
            api = factory.return_value
            api.apis = {"BHR-G": "/sr/bhrg/v3"}
            api.session.post.return_value = response
            borelogs.search_locations(api, (92000, 474000, 94000, 476000), "BHR-G", self.line, 250)
        self.assertNotIn("underReview", api.session.post.call_args.kwargs["json"])

    def test_map_search_failures_are_not_empty_success(self):
        bounds = {
            "west": geology.TO_WGS.transform(91841, 474148)[0],
            "south": geology.TO_WGS.transform(92841, 474148)[1],
            "east": geology.TO_WGS.transform(93841, 474148)[0],
            "north": geology.TO_WGS.transform(92841, 476148)[1],
        }
        with patch.object(borelogs.geost.bro, "BroApi", side_effect=OSError("service down")), self.assertLogs(
            "borelogs", level="ERROR",
        ):
            result = borelogs.retrieve_locations({"bounds": bounds})
        self.assertEqual(result["status"], "error")
        self.assertTrue(all(source["matched_ids"] is None for source in result["sources"]))
        self.assertTrue(all("service down" in source["error"] for source in result["sources"]))

    def test_map_bounds_and_buffer_limits(self):
        bounds = {"west": 4.3, "south": 52.0, "east": 4.5, "north": 52.2}
        for buffer in ["250", True, float("nan"), 0, 501]:
            with self.subTest(buffer=buffer), self.assertRaises(ValueError):
                borelogs.retrieve_locations({"bounds": bounds, "buffer_m": buffer})
        with self.assertRaisesRegex(ValueError, "finite numbers"):
            borelogs.retrieve_locations({"bounds": {"west": 4, "south": 52, "east": float("nan"), "north": 53}})


class SectionTests(unittest.TestCase):
    def setUp(self):
        isolate_geology_cache(self)

    def test_map_trace_preserves_bends_and_rd_chainage(self):
        line = LineString([(92341, 475148), (92441, 475148), (92441, 475248)])
        trace = geology.map_trace(line)
        self.assertEqual(trace[0]["distance_m"], 0)
        self.assertEqual(trace[-1]["distance_m"], 200)
        self.assertLessEqual(max(np.diff([p["distance_m"] for p in trace])), 25)
        bend = next(p for p in trace if p["distance_m"] == 100)
        x, y = geology.TO_RD.transform(bend["longitude"], bend["latitude"])
        self.assertAlmostEqual(x, 92441, places=2)
        self.assertAlmostEqual(y, 475148, places=2)
        json.dumps(trace, allow_nan=False)

    def test_validate_rd_transform_and_sample_spacing(self):
        line, options = geology.validate_request(request_payload())
        self.assertAlmostEqual(line.coords[0][0], 92341, places=2)
        distance, xs, ys = geology.sample_line(line)
        self.assertLessEqual(np.diff(distance).max(), 100)
        self.assertAlmostEqual(xs[-1], 93341, places=2)
        self.assertEqual(len(ys), len(distance))
        self.assertEqual(options, {"top": 20, "bottom": -150})

    def test_reject_invalid_geometry_and_window(self):
        invalid = [
            {"coordinates": []}, {"coordinates": [[4.5, 52.1]]},
            {"coordinates": [[4.5, 52.1], [4.5, 52.1]]},
            {"coordinates": [[0, 0], [1, 1]]},
            {"coordinates": [[True, 52.1], [4.5, 52.2]]},
            {"coordinates": [[float("nan"), 52.1], [4.5, 52.2]]},
            {**request_payload(), "bottom": 20, "top": 20},
            {**request_payload(), "top": float("inf")},
            {**request_payload(), "bottom": "deep"},
            {"coordinates": [[4.5, 52.1], [4.50089, 52.1]]},  # Just under the 100 m minimum.
        ]
        for payload in invalid:
            with self.subTest(payload=payload), self.assertRaises(ValueError):
                geology.validate_request(payload)

    def test_long_lines_have_no_maximum_length_or_bounding_box_cap(self):
        # A bent, ~130 km line spanning a wide bounding box must still validate: location/map
        # searches may have their own independent extent limits, but line selection must not.
        line, options = geology.validate_request({
            "coordinates": [[4.0, 51.0], [7.0, 51.0], [7.0, 53.5]],
        })
        self.assertGreater(line.length, 100_000)
        self.assertEqual(options["top"], 20)

    def test_validate_request_accepts_many_vertex_lines_up_to_the_raised_cap(self):
        # A long, meaningfully bent transect needs more than the historical 30-vertex cap.
        many_vertices = [[4.0 + i * 0.001, 51.0 + i * 0.001] for i in range(50)]
        line, _ = geology.validate_request({"coordinates": many_vertices})
        self.assertEqual(len(line.coords), 50)
        with self.assertRaisesRegex(ValueError, f"2 to {geology.MAX_LINE_VERTICES} vertices"):
            geology.validate_request({"coordinates": [[4.0 + i * 0.0001, 51.0] for i in range(geology.MAX_LINE_VERTICES + 1)]})

    def test_nearest_sampling_descending_axis_and_outside_mask(self):
        ds = voxel_dataset()
        section, inside = geology.sample_grid(ds, np.array([110, 190, 999]), np.array([490, 410, 410]))
        self.assertEqual(section.lithok.dims, ("sample", "z"))
        np.testing.assert_array_equal(section.x, [100, 200, 200])
        np.testing.assert_array_equal(inside, [True, True, False])
        self.assertEqual(section.lithok.dtype, np.dtype("float32"))
        self.assertTrue(np.isnan(section.lithok.values[0, 2]))

    def test_holocene_channels_and_clipped_thickness(self):
        ds = voxel_dataset()
        with patch.object(geology, "cover_resistance", return_value={"status": "unavailable"}), patch.object(geology, "load_geotop", return_value=(ds, "test.nc", [])):
            result = geology.geotop_section(
                (0, 0, 300, 600), np.array([100, 200]), np.array([500, 400]),
                {"top": -.1, "bottom": -.9},
            )
        self.assertEqual(result["status"], "ok")
        self.assertIn("100% of sampled positions", result["summary"][0])
        self.assertIn("0.4 m", result["summary"][0])
        self.assertIn("50% clay", result["summary"][0])
        self.assertIn("50% organic", result["summary"][0])
        self.assertIn("overlies older classified deposits", result["summary"][1])
        row = next(r for r in result["rows"] if r["code"] == 4050)
        self.assertIn("0.4 m", row["thickness"])
        self.assertEqual(row["name"], "Kreftenheye Formation [KR]")
        self.assertEqual(result["resolution"], [100, 100, .5])
        json.dumps(result, allow_nan=False)

    def test_missing_and_non_holocene_are_not_holocene(self):
        lith = np.array([[5, np.nan], [np.nan, np.nan]])
        strat = np.array([[4050, np.nan], [np.nan, np.nan]])
        paragraphs, rows = geology.summarize_geotop(lith, strat, .5, {4050: "KR"}, {1010, 6420})
        self.assertIn("No classified Holocene", paragraphs[0])
        self.assertIn("0.5 m", rows[0]["thickness"])
        self.assertEqual(rows[0]["coverage"], 50)

    def test_formation_labels_preserve_composites(self):
        self.assertEqual(geology.formation_name("NUPZ-WAz2"), "Peize-Waalre formations")
        self.assertEqual(geology.formation_name("NUKRz3"), "Kreftenheye Formation")
        self.assertEqual(geology.formation_name("KRBXDE"), "Kreftenheye / Boxtel combined unit")
        self.assertEqual(geology.formation_name("ENAWO"), "Naaldwijk Formation")
        self.assertEqual(geology.formation_name("UNKNOWN"), "UNKNOWN")

    def test_regis_lithology_display_classification(self):
        for code in ["NUKRz3", "NUPZ-WAz2", "KRz1"]:
            self.assertEqual(geology.regis_unit_type(code), "aquifer")
        for code in ["NUWAk1", "NUBXSCk1", "WAk2"]:
            self.assertEqual(geology.regis_unit_type(code), "aquitard")
        for code in ["NUhlc", "NUPZc", "NUWBv1", "mv", "UNKNOWN", "NUKRz"]:
            self.assertEqual(geology.regis_unit_type(code), "unclassified")

    def test_regis_geometry_properties_and_clipping(self):
        ds = xr.Dataset(
            {
                "top": (("layer", "y", "x"), [[[0, 0], [0, 0]], [[-10, -10], [-10, -10]]]),
                "bottom": (("layer", "y", "x"), [[[-10, -10], [-10, -10]], [[-50, -50], [-50, -50]]]),
                "kh": (("layer", "y", "x"), [[[2, 2], [2, 2]], [[20, np.nan], [20, 20]]], {"units": "m/dag"}),
                "kD": (("layer", "y", "x"), [[[20, 20], [20, 20]], [[800, np.nan], [800, 800]]], {"units": "m2/dag"}),
            },
            coords={"x": [100, 200], "y": [400, 500], "layer": [b"NUKRz1", b"NUPZ-WAz2"]},
        )
        for layer_axis in ["layer", "name"]:
            with self.subTest(layer_axis=layer_axis), patch.object(
                geology.xr, "open_dataset", return_value=ds.rename({"layer": layer_axis}),
            ):
                result = geology.regis_section((0, 300, 300, 600), np.array([100, 200]), np.array([400, 500]), {"top": 20, "bottom": -30})
            self.assertEqual(result["layer_dimension"], layer_axis)
        self.assertEqual(len(result["layers"]), 2)
        layer = result["layers"][1]
        self.assertEqual(layer["code"], "NUPZ-WAz2")
        self.assertEqual(layer["hydrogeological_type"], "aquifer")
        self.assertIn("20.0 m", layer["thickness"])
        self.assertEqual(layer["bottom"], [-50, -50])
        self.assertEqual(layer["properties"]["kh"], {"median": 20, "units": "m/dag"})
        self.assertEqual(layer["estimates"]["transmissivity"]["full_layer"]["median"], 800)
        self.assertEqual(layer["estimates"]["transmissivity"]["selected_window"]["median"], 400)
        self.assertIn("Peize-Waalre", result["summary"][0])
        self.assertIn("not imply one continuous aquifer", result["summary"][1])
        self.assertEqual(result["hydraulic_coverage"]["kh"], {
            "present": True, "units": "m/dag", "valid_count": 4, "sample_count": 4,
        })
        self.assertFalse(result["hydraulic_coverage"]["kv"]["present"])
        json.dumps(result, allow_nan=False)

    def test_regis_uses_local_file_within_its_regional_extent(self):
        ds = xr.Dataset(
            {
                "top": (("layer", "y", "x"), np.zeros((1, 2, 2))),
                "bottom": (("layer", "y", "x"), np.full((1, 2, 2), -20.)),
            },
            coords={"x": [100, 200], "y": [400, 500], "layer": [b"NUKRz1"]},
        )
        with patch.object(geology, "preferred_local_path", side_effect=original_model_path), patch.object(geology.Path, "is_file", return_value=True), patch.object(
            geology, "local_dataset_extent", return_value=(0., 300., 300., 600.),
        ), patch.object(geology.xr, "open_dataset", return_value=ds) as opened:
            result = geology.regis_section((0, 300, 300, 600), np.array([100]), np.array([400]), {"top": 10, "bottom": -30})
        self.assertEqual(opened.call_args.args[0], str(Path(geology.REGIS_PATH)))
        self.assertIsNone(opened.call_args.kwargs["engine"])
        self.assertFalse(any("OPeNDAP" in w for w in result["warnings"]))

    def test_regis_falls_back_to_opendap_outside_local_regional_extent(self):
        ds = xr.Dataset(
            {
                "top": (("layer", "y", "x"), np.zeros((1, 2, 2))),
                "bottom": (("layer", "y", "x"), np.full((1, 2, 2), -20.)),
            },
            coords={"x": [100, 200], "y": [400, 500], "layer": [b"NUKRz1"]},
        )
        with patch.object(geology, "preferred_local_path", side_effect=original_model_path), patch.object(geology.Path, "is_file", return_value=True), patch.object(
            geology, "local_dataset_extent", return_value=(10_000., 10_000., 10_100., 10_100.),
        ), patch.object(geology.xr, "open_dataset", return_value=ds) as opened:
            result = geology.regis_section((0, 300, 300, 600), np.array([100]), np.array([400]), {"top": 10, "bottom": -30})
        self.assertEqual(opened.call_args.args[0], geology.REGIS_URL)
        self.assertEqual(opened.call_args.kwargs["engine"], "pydap")
        self.assertTrue(any("outside the local REGIS file's regional extent" in w for w in result["warnings"]))

    def test_regis_falls_back_to_opendap_when_extent_unknown(self):
        ds = xr.Dataset(
            {
                "top": (("layer", "y", "x"), np.zeros((1, 2, 2))),
                "bottom": (("layer", "y", "x"), np.full((1, 2, 2), -20.)),
            },
            coords={"x": [100, 200], "y": [400, 500], "layer": [b"NUKRz1"]},
        )
        with patch.object(geology, "preferred_local_path", side_effect=original_model_path), patch.object(geology.Path, "is_file", return_value=True), patch.object(
            geology, "local_dataset_extent", return_value=None,
        ), patch.object(geology.xr, "open_dataset", return_value=ds) as opened:
            result = geology.regis_section((0, 300, 300, 600), np.array([100]), np.array([400]), {"top": 10, "bottom": -30})
        self.assertEqual(opened.call_args.args[0], geology.REGIS_URL)
        self.assertTrue(any("Could not determine the local REGIS file's regional extent" in w for w in result["warnings"]))

    def test_tiled_copy_is_preferred_only_when_present_and_covering(self):
        bbox = (0, 300, 300, 600)
        with tempfile.TemporaryDirectory() as directory:
            tiled = Path(directory) / "REGIS_tiled.nc"
            with patch.dict(geology.os.environ, {"REGIS_TILED_PATH": str(tiled), "REGIS_PATH": "national.nc"}):
                self.assertEqual(geology.preferred_local_path("regis", bbox), Path("national.nc"),
                                 "A missing tiled copy must fall back to the original file.")
                tiled.touch()
                with patch.object(geology, "local_dataset_extent", return_value=(0., 300., 300., 600.)):
                    self.assertEqual(geology.preferred_local_path("regis", bbox), tiled)
                with patch.object(geology, "local_dataset_extent", return_value=(10_000., 10_000., 10_100., 10_100.)):
                    self.assertEqual(geology.preferred_local_path("regis", bbox), Path("national.nc"),
                                     "A tiled copy not covering the request must not be used.")
        with self.assertRaises(ValueError):
            geology.model_paths("unknown")

    def test_local_dataset_extent_reads_coordinates_and_handles_failures(self):
        geology.local_dataset_extent.cache_clear()
        ds = xr.Dataset(coords={"x": [100., 300., 200.], "y": [500., 400.]})
        with patch.object(geology.xr, "open_dataset", return_value=ds):
            self.assertEqual(geology.local_dataset_extent("fixture.nc"), (100., 400., 300., 500.))
        geology.local_dataset_extent.cache_clear()
        with patch.object(geology.xr, "open_dataset", side_effect=OSError("boom")):
            self.assertIsNone(geology.local_dataset_extent("missing.nc"))

    def test_bbox_within_extent_uses_tolerance(self):
        extent = (0., 0., 100., 100.)
        self.assertTrue(geology.bbox_within_extent((10, 10, 90, 90), extent))
        self.assertTrue(geology.bbox_within_extent((-140, -140, 240, 240), extent))
        self.assertFalse(geology.bbox_within_extent((-200, 10, 90, 90), extent))
        self.assertFalse(geology.bbox_within_extent((10, 10, 300, 90), extent))

    def test_regis_positive_kh_does_not_require_source_kd(self):
        ds = xr.Dataset(
            {
                "top": (("layer", "y", "x"), np.zeros((1, 2, 2))),
                "bottom": (("layer", "y", "x"), np.full((1, 2, 2), -20.)),
                "kh": (("layer", "y", "x"), np.full((1, 2, 2), 10.), {"units": "m/day"}),
            },
            coords={"x": [100, 200], "y": [400, 500], "layer": [b"NUKRz1"]},
        )
        for kd in [None, np.nan]:
            fixture = ds if kd is None else ds.assign(kD=xr.full_like(ds.kh, kd))
            with self.subTest(kd=kd), patch.object(geology.xr, "open_dataset", return_value=fixture):
                result = geology.regis_section((0, 300, 300, 600), np.array([100]), np.array([400]), {"top": 10, "bottom": -30})
            self.assertIn("Kreftenheye", result["summary"][0])
            self.assertNotIn("No units", result["summary"][0])
            self.assertEqual(result["layers"][0]["estimates"]["transmissivity"]["full_layer"]["median"], 200)

    def test_regis_missing_kh_distinguishes_geometry_from_hydraulic_coverage(self):
        ds = xr.Dataset(
            {
                "top": (("layer", "y", "x"), np.zeros((1, 2, 2))),
                "bottom": (("layer", "y", "x"), np.full((1, 2, 2), -20.)),
            },
            coords={"x": [100, 200], "y": [400, 500], "layer": [b"NUKRz1"]},
        )
        with patch.object(geology.xr, "open_dataset", return_value=ds):
            result = geology.regis_section((0, 300, 300, 600), np.array([100]), np.array([400]), {"top": 10, "bottom": -30})
        self.assertEqual(len(result["layers"]), 1)
        self.assertIn("1 REGIS layers intersect", result["summary"][0])
        self.assertIn("hydraulic-data limitation", result["summary"][0])
        with patch.object(geology.xr, "open_dataset", return_value=ds):
            empty = geology.regis_section((0, 300, 300, 600), np.array([100]), np.array([400]), {"top": 30, "bottom": 10})
        self.assertEqual(empty["layers"], [])
        self.assertIn("No valid REGIS layer geometry", empty["summary"][0])

    def test_regis_coverage_distinguishes_nodata_and_missing_units(self):
        ds = xr.Dataset(
            {
                "top": (("layer", "y", "x"), np.zeros((1, 2, 2))),
                "bot": (("layer", "y", "x"), np.full((1, 2, 2), -20.)),
                "kh": (("layer", "y", "x"), np.full((1, 2, 2), 10.)),
                "kv": (("layer", "y", "x"), np.full((1, 2, 2), np.nan), {"units": "m/day"}),
            },
            coords={"x": [100, 200], "y": [400, 500], "layer": [b"NUKRz1"]},
        )
        with patch.object(geology.xr, "open_dataset", return_value=ds):
            result = geology.regis_section((0, 300, 300, 600), np.array([100]), np.array([400]), {"top": 10, "bottom": -30})
        self.assertEqual(result["hydraulic_coverage"]["kh"], {
            "present": True, "units": "m/d", "valid_count": 1, "sample_count": 1,
            "source_units": None, "units_source": "user-confirmed fallback",
        })
        self.assertEqual(result["hydraulic_coverage"]["kv"], {
            "present": True, "units": "m/day", "valid_count": 0, "sample_count": 1,
        })
        self.assertEqual(result["layers"][0]["properties"]["kh"]["median"], 10)
        self.assertEqual(result["layers"][0]["estimates"]["transmissivity"]["full_layer"]["median"], 200)
        self.assertIn("user-confirmed m/d", " ".join(result["warnings"]))

    def test_regis_unit_fallback_preserves_explicit_units(self):
        ds = xr.Dataset(
            {
                "top": (("layer", "y", "x"), np.zeros((1, 2, 2))),
                "bottom": (("layer", "y", "x"), np.full((1, 2, 2), -20.)),
                "kh": (("layer", "y", "x"), np.full((1, 2, 2), 10.)),
                "kv": (("layer", "y", "x"), np.full((1, 2, 2), .1)),
            },
            coords={"x": [100, 200], "y": [400, 500], "layer": [b"NUKRz1"]},
        )
        for units, expected_t in [(None, 200), ("", 200), ("  ", 200), ("m/d", 200), ("m/s", 17280000), ("unknown", None)]:
            fixture = ds.copy(deep=True)
            if units is not None:
                fixture.kh.attrs["units"] = units
            with self.subTest(units=units), patch.object(geology.xr, "open_dataset", return_value=fixture):
                result = geology.regis_section((0, 300, 300, 600), np.array([100]), np.array([400]), {"top": -5, "bottom": -15})
            estimates = result["layers"][0]["estimates"]
            if expected_t is None:
                self.assertNotIn("transmissivity", estimates)
                self.assertIn("unknown", " ".join(estimates["warnings"]))
            else:
                self.assertEqual(estimates["transmissivity"]["full_layer"]["median"], expected_t)
                self.assertEqual(estimates["transmissivity"]["selected_window"]["median"], expected_t / 2)
            self.assertEqual(estimates["resistance"]["full_layer"]["median"], 200)
            self.assertEqual(estimates["resistance"]["selected_window"]["median"], 100)
            self.assertEqual(result["layers"][0]["properties"]["kv"]["units"], "m/d")
            self.assertNotIn("units", fixture.kv.attrs)
            json.dumps(result, allow_nan=False)


class HydraulicTests(unittest.TestCase):
    def test_products_and_ratios_are_computed_before_statistics(self):
        result = hydraulics.layer_estimates(
            np.array([0., 0.]), np.array([-10., -30.]), np.array([True, True]), -20, 10,
            {"kh": (np.array([2., 4.]), "m/dag"), "kv": (np.array([.1, .2]), "m/day")},
        )
        self.assertEqual(result["transmissivity"]["full_layer"]["samples"], [20, 120])
        self.assertEqual(result["transmissivity"]["full_layer"]["median"], 70)
        self.assertEqual(result["transmissivity"]["selected_window"]["samples"], [20, 80])
        self.assertEqual(result["resistance"]["full_layer"]["samples"], [100, 150])
        self.assertEqual(result["resistance"]["selected_window"]["samples"], [100, 100])
        json.dumps(result, allow_nan=False)

    def test_invalid_zero_units_and_missing_conductivity(self):
        args = (np.array([0., 0.]), np.array([-10., -10.]), np.array([True, True]), -20, 10)
        result = hydraulics.layer_estimates(*args, {"kh": (np.array([0., -1.]), "m/day"), "kv": (np.array([0., np.nan]), "m/day")})
        self.assertEqual(result["transmissivity"]["full_layer"]["samples"], [0, None])
        self.assertIsNone(result["resistance"]["full_layer"]["median"])
        bad = hydraulics.layer_estimates(*args, {"kh": (np.array([1., 1.]), "unknown")})
        self.assertNotIn("transmissivity", bad)
        self.assertTrue(bad["warnings"])
        converted = hydraulics.layer_estimates(*args, {"kh": (np.array([1., 1.]), "m/s")})
        self.assertEqual(converted["transmissivity"]["full_layer"]["median"], 864000)

    def test_cover_lookup_precedence_and_partial_coverage(self):
        tno = pd.DataFrame({
            "eenheid": ["NUNAWA"], "lithoklasse": ["klei"],
            "kh_m_per_d": [1.], "kv_m_per_d": [.01], "opmerking": [None],
        })
        legacy = pd.DataFrame({
            "unit_nl": [1050, 1050], "lithoclass": [2, 6], "k_vertical": [.1, 10.],
        })
        strat = np.array([[1050., 1050.], [1050., 1050.], [1050., 1050.]])
        lith = np.array([[2., 6.], [2., 6.], [2., np.nan]])
        with patch.object(hydraulics.pd, "read_csv", side_effect=[tno, legacy]):
            result = hydraulics.cover_resistance(
                strat, lith, np.array([.5, .25]), {1050}, {1050: "NAWA"}, np.array([0., -10.]), 10.,
            )
        # Precedence: TNO's klei value (.01) is used over legacy's (.1) for the exact match.
        self.assertAlmostEqual(result["resistance"]["samples"][0], 50.025)
        self.assertAlmostEqual(result["resistance"]["samples"][1], 50.025)
        self.assertEqual(result["complete_k_coverage"], [True, True, False])
        self.assertIsNone(result["resistance"]["samples"][2])
        self.assertAlmostEqual(result["matched_contribution"]["samples"][2], 50.)
        json.dumps(result, allow_nan=False)

    def test_cover_resistance_depth_conditional_substitution(self):
        tno = pd.DataFrame({
            "eenheid": ["NUNIHO", "NUNIBA"], "lithoklasse": ["veen", "veen"],
            "kh_m_per_d": [.1, .1], "kv_m_per_d": [.001, .01],
            "opmerking": ["indien diepte >10 m NUNIBA", "indien diepte <10m NUNIHO"],
        })
        legacy = pd.DataFrame({"unit_nl": [], "lithoclass": [], "k_vertical": []})
        # Sample 0: shallow peat (depth below surface 5 m) keeps NUNIHO's own value.
        # Sample 1: a shallower non-holocene voxel sets the surface; the deep peat
        # voxel (depth below surface 30 m) is substituted with NUNIBA's value.
        strat = np.array([[1090., np.nan, np.nan], [9999., np.nan, 1090.]])
        lith = np.array([[1., np.nan, np.nan], [np.nan, np.nan, 1.]])
        z, dz = np.array([5., -5., -20.]), 10.
        heights = np.array([10., 10., 10.])
        with patch.object(hydraulics.pd, "read_csv", side_effect=[tno, legacy]):
            result = hydraulics.cover_resistance(strat, lith, heights, {1090}, {1090: "NIHO"}, z, dz)
        self.assertAlmostEqual(result["resistance"]["samples"][0], 10000.)
        self.assertAlmostEqual(result["resistance"]["samples"][1], 1000.)
        self.assertEqual(result["complete_k_coverage"], [True, True])
        own = next(row for row in result["lookup"] if row["unit"] == "NIHO")
        substituted = next(row for row in result["lookup"] if row["unit"] == "NUNIBA")
        self.assertAlmostEqual(own["kv_m_per_day"], .001)
        self.assertEqual(own["voxel_count"], 1)
        self.assertAlmostEqual(substituted["kv_m_per_day"], .01)
        self.assertEqual(substituted["voxel_count"], 1)
        self.assertIn("own value", own["depth_condition"])
        self.assertIn("substituted from NIHO", substituted["depth_condition"])
        json.dumps(result, allow_nan=False)

    def test_cover_resistance_missing_substitute_unit_is_unresolved(self):
        tno = pd.DataFrame({
            "eenheid": ["NUNIHO"], "lithoklasse": ["veen"],
            "kh_m_per_d": [.1], "kv_m_per_d": [.001],
            "opmerking": ["indien diepte >10 m NUNIBA"],
        })
        legacy = pd.DataFrame({"unit_nl": [], "lithoclass": [], "k_vertical": []})
        strat = np.array([[9999., 1090.]])
        lith = np.array([[np.nan, 1.]])
        z, dz = np.array([5., -20.]), 10.
        with patch.object(hydraulics.pd, "read_csv", side_effect=[tno, legacy]):
            result = hydraulics.cover_resistance(strat, lith, np.array([10., 10.]), {1090}, {1090: "NIHO"}, z, dz)
        self.assertIsNone(result["resistance"]["samples"][0])
        self.assertEqual(result["complete_k_coverage"], [False])
        substituted = next(row for row in result["lookup"] if row["unit"] == "NUNIBA")
        self.assertIsNone(substituted["kv_m_per_day"])
        self.assertIn("not found in the TNO table", substituted["warning"])
        json.dumps(result, allow_nan=False)

    def test_cover_resistance_unparsed_conditional_note_is_unresolved(self):
        tno = pd.DataFrame({
            "eenheid": ["NUNIHO"], "lithoklasse": ["veen"],
            "kh_m_per_d": [.1], "kv_m_per_d": [.001], "opmerking": ["zie bijlage C"],
        })
        legacy = pd.DataFrame({"unit_nl": [], "lithoclass": [], "k_vertical": []})
        strat = np.array([[1090.]])
        lith = np.array([[1.]])
        with patch.object(hydraulics.pd, "read_csv", side_effect=[tno, legacy]):
            result = hydraulics.cover_resistance(
                strat, lith, np.array([10.]), {1090}, {1090: "NIHO"}, np.array([0.]), 10.,
            )
        self.assertIsNone(result["resistance"]["samples"][0])
        row = result["lookup"][0]
        self.assertIsNone(row["kv_m_per_day"])
        self.assertIn("Unparsed conditional TNO note", row["warning"])
        json.dumps(result, allow_nan=False)

    def test_parse_depth_rule(self):
        self.assertEqual(hydraulics.parse_depth_rule("indien diepte <10m NUNIHO"), ("<", 10., "NUNIHO"))
        self.assertEqual(hydraulics.parse_depth_rule("indien diepte >10 m NUNIBA"), (">", 10., "NUNIBA"))
        # The CSV has one row whose substitute unit is missing the "NU" prefix.
        self.assertEqual(hydraulics.parse_depth_rule("indien diepte >10 m NIBA"), (">", 10., "NUNIBA"))
        self.assertIsNone(hydraulics.parse_depth_rule("zie bijlage C"))
        self.assertIsNone(hydraulics.parse_depth_rule(""))

    def test_regis_rejects_missing_layer_identifiers(self):
        ds = xr.Dataset(
            {
                "top": (("layer", "y", "x"), np.zeros((1, 2, 2))),
                "bottom": (("layer", "y", "x"), -np.ones((1, 2, 2))),
            },
            coords={"x": [100, 200], "y": [400, 500]},
        )
        with patch.object(geology.xr, "open_dataset", return_value=ds), self.assertRaisesRegex(
            ValueError, "no coordinate containing layer IDs",
        ):
            geology.regis_section((0, 300, 300, 600), np.array([100]), np.array([400]), {"top": 20, "bottom": -30})

    def test_source_failure_is_visible_and_independent(self):
        with patch.object(geology, "geotop_section", side_effect=OSError("service down")), patch.object(
            geology, "regis_section", return_value={"status": "ok"},
        ), self.assertLogs("geology_section", level="ERROR"):
            result = geology.analyze(request_payload())
        self.assertEqual(result["geotop"], {"status": "error", "error": "OSError: service down"})
        self.assertEqual(result["regis"]["status"], "ok")
        json.dumps(result, allow_nan=False)


class ServerTests(unittest.TestCase):
    def call(self, method, path, body=None, headers=None):
        # Exercise the real HTTP handler without requiring a permitted loopback socket.
        handler = webapp.Handler.__new__(webapp.Handler)
        handler.command = method
        handler.path = path
        handler.requestline = f"{method} {path} HTTP/1.1"
        handler.request_version = "HTTP/1.1"
        handler.client_address = ("127.0.0.1", 12345)
        handler.server = SimpleNamespace(server_port=8765)
        handler.headers = Message()
        content = (body or "").encode()
        handler.headers["Content-Length"] = str(len(content))
        for key, value in (headers or {}).items():
            handler.headers[key] = value
        handler.rfile = BytesIO(content)
        handler.wfile = BytesIO()
        with patch.object(handler, "log_message"):
            getattr(handler, f"do_{method}")()
        header, response = handler.wfile.getvalue().split(b"\r\n\r\n", 1)
        return int(header.split(b" ")[1]), response

    def test_page_and_config(self):
        status, body = self.call("GET", "/")
        self.assertEqual(status, 200)
        self.assertIn(b"Hydrogeological system analysis", body)
        self.assertIn(b"Hydrogeology explorer", body)
        status, body = self.call("GET", "/api/config")
        self.assertEqual(status, 200)
        self.assertEqual(len(json.loads(body)["center"]), 2)

    def test_bad_json_bad_payload_and_cross_origin(self):
        for body in ["{", "[]", '{"coordinates": []}']:
            status, response = self.call("POST", "/api/section", body)
            self.assertEqual(status, 400)
            self.assertIn("error", json.loads(response))
        status, _ = self.call("POST", "/api/section", "{}", {"Origin": "https://example.com"})
        self.assertEqual(status, 403)

    def test_valid_json_shape_and_busy_response(self):
        with patch.object(webapp, "analyze", return_value={"geotop": {"status": "ok"}}):
            status, body = self.call("POST", "/api/section", json.dumps(request_payload()))
        self.assertEqual(status, 200)
        self.assertEqual(json.loads(body)["geotop"]["status"], "ok")
        with webapp.ANALYSIS_LOCK:
            status, _ = self.call("POST", "/api/section", json.dumps(request_payload()))
        self.assertEqual(status, 409)

    def test_locations_endpoint_validation_success_and_busy(self):
        payload = {"bounds": {"west": 4.3, "south": 52.0, "east": 4.5, "north": 52.2}}
        result = {"status": "ok", "locations": []}
        with patch.object(webapp, "retrieve_locations", return_value=result) as reader:
            status, body = self.call("POST", "/api/locations", json.dumps(payload))
        self.assertEqual(status, 200)
        self.assertEqual(json.loads(body), result)
        reader.assert_called_once_with(payload)
        status, _ = self.call("POST", "/api/locations", '{"bounds":{}}')
        self.assertEqual(status, 400)
        with webapp.ANALYSIS_LOCK:
            status, _ = self.call("POST", "/api/locations", json.dumps(payload))
        self.assertEqual(status, 409)
        status, _ = self.call("POST", "/api/boreholes", "{}")
        self.assertEqual(status, 404)

    def test_oversized_and_unknown_requests(self):
        status, _ = self.call("POST", "/api/section", "x" * 32769)
        self.assertEqual(status, 400)
        status, _ = self.call("GET", "/not-found")
        self.assertEqual(status, 404)

    def test_lhm_section_endpoint_success_busy_and_refresh(self):
        result = {"status": "ok", "layers": [], "streamlines": [], "warnings": [], "from_cache": False}
        with patch.object(webapp, "lhm_section", return_value=result) as reader:
            status, body = self.call("POST", "/api/lhm-section", json.dumps(request_payload()))
        self.assertEqual(status, 200)
        self.assertEqual(json.loads(body), result)
        reader.assert_called_once_with(request_payload())
        with webapp.ANALYSIS_LOCK:
            status, _ = self.call("POST", "/api/lhm-section", json.dumps(request_payload()))
        self.assertEqual(status, 409)
        with patch.object(webapp, "refresh_lhm_cache", return_value={"status": "ok", "removed_entries": 3}):
            status, body = self.call("POST", "/api/lhm-cache/refresh", "{}")
        self.assertEqual(status, 200)
        self.assertEqual(json.loads(body)["removed_entries"], 3)


if __name__ == "__main__":
    unittest.main()
