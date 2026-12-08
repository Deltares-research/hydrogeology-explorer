"""Offline tests for the paleogeographic maps: conversion, tiles, identify and routes."""

import test_support  # noqa: F401  (must come first: selects test_config.toml)
import io
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import geopandas as gpd
import numpy as np
from PIL import Image
from pyproj import Transformer
from shapely.geometry import LineString, box

import config
import paleo
import test_geology_viewer as viewer_tests
import webapp

TO_MERCATOR = Transformer.from_crs(28992, 3857, always_xy=True)
TO_WGS = Transformer.from_crs(28992, 4326, always_xy=True)


def tile_containing(x_rd: float, y_rd: float, z: int) -> tuple[int, int]:
    x, y = TO_MERCATOR.transform(x_rd, y_rd)
    size = 2 * paleo.WEB_MERCATOR_HALF / 2 ** z
    return int((x + paleo.WEB_MERCATOR_HALF) // size), int((paleo.WEB_MERCATOR_HALF - y) // size)


class PaleoTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.directory = tempfile.TemporaryDirectory()
        root = Path(cls.directory.name)
        source = root / "source"
        source.mkdir()
        # A large peat area (crosses the 5 km grid), a dune ridge, and a feature without legenda.
        gpd.GeoDataFrame({"legenda": ["veen", "strandwal", None], "omschrijvi": ["Veengebied", "", None]},
                         geometry=[box(90000, 470000, 110000, 480000), box(80000, 470000, 85000, 480000),
                                   box(70000, 470000, 71000, 471000)], crs=28992).to_file(source / "Paleo_2000AD.shp")
        gpd.GeoDataFrame({"legenda": ["getijdenzone"], "omschrijvi": ["Wadden en slikken"]},
                         geometry=[box(80000, 470000, 110000, 480000)], crs=28992).to_file(source / "Paleo_500BC.shp")
        gpd.GeoDataFrame({"jaar": ["2000nc"], "jaar2": [2000]},
                         geometry=[LineString([(95000, 470500), (95000, 479500)])], crs=28992).to_file(source / "waterlopen.shp")
        cls.gpkg = root / "paleo.gpkg"
        cls.result = paleo.convert(source, cls.gpkg)
        cls.cache = root / "cache"

    @classmethod
    def tearDownClass(cls):
        paleo.close_connections()
        cls.directory.cleanup()

    def setUp(self):
        for patcher in (patch.object(paleo, "gpkg_path", return_value=self.gpkg),
                        patch.object(config, "cache_dir", return_value=self.cache)):
            patcher.start()
            self.addCleanup(patcher.stop)

    def test_names_and_levels(self):
        self.assertEqual(paleo.slice_year("Paleo_9000BC"), -9000)
        self.assertEqual(paleo.slice_year("Paleo_100AD"), 100)
        self.assertEqual(paleo.river_year("3850vc"), -3850)
        self.assertEqual(paleo.river_year("1250nc"), 1250)
        self.assertEqual(paleo.slice_label(-9000), "9000 BC")
        self.assertEqual([paleo.level_for_zoom(z) for z in (7, 8, 9, 11, 12, 18)], [0, 0, 1, 1, 2, 2])
        with self.assertRaises(ValueError):
            paleo.slice_year("waterlopen")

    def test_slices_have_their_own_legend(self):
        data = paleo.slices()
        self.assertEqual(data["status"], "ok")
        self.assertEqual([entry["label"] for entry in data["slices"]], ["500 BC", "2000 AD"])
        recent = data["slices"][1]
        self.assertEqual([item["label"] for item in recent["legend"]], ["Strandwallen en lage duinen", "Veengebied"])
        self.assertTrue(recent["rivers"])
        self.assertEqual(recent["skipped_features"], 1)
        self.assertFalse(data["slices"][0]["rivers"])
        json.dumps(data, allow_nan=False)

    def test_tiles_use_legend_colours_and_draw_watercourses(self):
        z = 12
        x, y = tile_containing(100000, 475000, z)
        image = Image.open(io.BytesIO(paleo.tile(2000, z, x, y))).convert("RGBA")
        colours = {colour for _, colour in image.getcolors(TILE_PIXELS)}
        self.assertIn((0xA1, 0x54, 0x52, 255), colours, "Peat must be drawn in the published colour.")
        x, y = tile_containing(95000, 475000, z)
        river = np.asarray(Image.open(io.BytesIO(paleo.tile(2000, z, x, y))).convert("RGBA"))
        self.assertTrue((np.abs(river[..., :3].astype(int) - paleo.RIVER_COLOUR[:3]).sum(axis=2) < 40).any(),
                        "The watercourse must be drawn.")
        # Zoomed out, the simplified level is used; outside the data a tile is transparent.
        x, y = tile_containing(100000, 475000, 7)
        self.assertGreater(Image.open(io.BytesIO(paleo.tile(-500, 7, x, y))).convert("RGBA").getextrema()[3][1], 0)
        empty = Image.open(io.BytesIO(paleo.tile(2000, 12, 0, 0))).convert("RGBA")
        self.assertEqual(empty.getextrema()[3], (0, 0))
        with self.assertRaisesRegex(ValueError, "No paleogeographic time slice"):
            paleo.tile(1234, 12, 0, 0)

    def test_tiles_are_cached_per_version(self):
        x, y = tile_containing(100000, 475000, 12)
        first = paleo.tile(2000, 12, x, y)
        with patch.object(paleo, "render_tile", side_effect=AssertionError("must come from the cache")):
            self.assertEqual(paleo.tile(2000, 12, x, y), first)

    def test_identify_reports_the_unit_at_a_point(self):
        longitude, latitude = TO_WGS.transform(100000, 475000)
        self.assertEqual(paleo.identify(2000, longitude, latitude)["unit"], "Veengebied")
        self.assertEqual(paleo.identify(-500, longitude, latitude)["unit"], "Wadden en slikken")
        longitude, latitude = TO_WGS.transform(150000, 475000)
        self.assertIsNone(paleo.identify(2000, longitude, latitude)["unit"])

    def test_missing_store_is_reported_not_raised(self):
        with patch.object(paleo, "gpkg_path", return_value=Path(self.directory.name) / "missing.gpkg"):
            data = paleo.slices()
        self.assertEqual(data["status"], "unavailable")
        self.assertIn("convert-paleo", data["error"])

    def test_unknown_legend_codes_are_refused(self):
        with tempfile.TemporaryDirectory() as directory:
            source = Path(directory)
            gpd.GeoDataFrame({"legenda": ["onbekend"]}, geometry=[box(0, 300000, 1000, 301000)],
                             crs=28992).to_file(source / "Paleo_100AD.shp")
            with self.assertRaisesRegex(ValueError, "without a legend entry"):
                paleo.convert(source, source / "out.gpkg")


TILE_PIXELS = paleo.TILE * paleo.TILE


class PaleoRouteTests(unittest.TestCase):
    call = viewer_tests.ServerTests.call

    def test_routes_and_source_switch(self):
        with patch.object(paleo, "slices", return_value={"status": "ok", "slices": []}):
            status, body = self.call("GET", "/api/paleo/slices")
        self.assertEqual((status, json.loads(body)["status"]), (200, "ok"))
        with patch.object(paleo, "tile", return_value=b"\x89PNG") as tile:
            status, body = self.call("GET", "/api/paleo/tiles/-9000/12/2100/1350.png?v=1")
        self.assertEqual((status, body), (200, b"\x89PNG"))
        tile.assert_called_once_with(-9000, 12, 2100, 1350)
        with patch.object(paleo, "identify", side_effect=ValueError("No paleogeographic time slice")):
            status, _ = self.call("GET", "/api/paleo/identify?year=1&lat=52&lon=4")
        self.assertEqual(status, 400)
        status, _ = self.call("GET", "/api/paleo/tiles/x/1/2/3.png")
        self.assertEqual(status, 404)
        with patch.object(config, "enabled", side_effect=lambda name: name != "paleo"):
            status, _ = self.call("GET", "/api/paleo/slices")
        self.assertEqual(status, 403)


if __name__ == "__main__":
    unittest.main()
