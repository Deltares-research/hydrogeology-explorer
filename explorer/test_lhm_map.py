"""Tests for the LHM map layers (seepage, heads per aquifer, isohypses)."""

import test_support  # noqa: F401  (must come first: selects test_config.toml)
import io
import json
import unittest
from unittest.mock import patch

import numpy as np
from PIL import Image

import config
import lhm_map
import test_geology_viewer as viewer_tests


def synthetic() -> lhm_map.Grids:
    """A 40 x 40 grid of 250 m cells around Leiden; head rises 0.1 m per cell eastwards."""
    cols = np.arange(40, dtype="float32")
    head = np.tile(cols * 0.1 - 2, (40, 1))
    head[:5, :5] = np.nan  # outside the model
    seepage = np.full((40, 40), -0.6, dtype="float32")
    seepage[20:, :] = 1.5
    values = {"seepage": seepage, **{f"head-{a['key']}": head for a in lhm_map.AQUIFERS}}
    return lhm_map.Grids(90000.0, 470000.0, 250.0, values)


class LhmMapTests(unittest.TestCase):
    def setUp(self):
        patcher = patch.object(lhm_map, "_GRIDS", synthetic())
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_products_have_legends_and_aquifers_follow_the_model_layers(self):
        keys = [product["key"] for product in lhm_map.products()]
        self.assertEqual(keys, ["seepage", "head-1", "head-2", "head-3", "head-4", "head-5"])
        seepage = lhm_map.products()[0]
        self.assertEqual(seepage["legend"][0]["label"], "> 2 mm/d (seepage)")
        self.assertEqual(seepage["legend"][-1]["label"], "< -2 mm/d (infiltration)")
        self.assertEqual(len(seepage["colours"]), len(seepage["breaks"]) + 1)
        self.assertEqual([a["layers"] for a in lhm_map.AQUIFERS], [[11, 20], [22, 30], [33, 35], [37, 37], [39, 39]])

    def test_identify_reads_every_product_at_a_point(self):
        grid = lhm_map.grids()
        x, y = 90000 + 10.5 * 250, 470000 - 30.5 * 250  # column 10, row 30
        lon, lat = lhm_map._transformer(28992, 4326).transform(x, y)
        values = lhm_map.identify(lon, lat)
        self.assertEqual(values["seepage_mm_d"], 1.5)
        self.assertAlmostEqual(values["heads"]["1"], -1.0, places=2)
        self.assertIs(grid, lhm_map.grids())
        outside = lhm_map.identify(3.0, 51.0)
        self.assertIsNone(outside["seepage_mm_d"])

    def test_tiles_colour_the_classes_and_leave_the_rest_transparent(self):
        png = lhm_map.render_tile("seepage", 12, 2098, 1349)  # covers part of the synthetic grid
        image = np.asarray(Image.open(io.BytesIO(png)))
        self.assertEqual(image.shape, (256, 256, 4))
        colours = {tuple(pixel[:3]) for pixel in image.reshape(-1, 4) if pixel[3]}
        expected = {tuple(int(c[i:i + 2], 16) for i in (1, 3, 5)) for c in ("#e6772a", "#2171b5")}  # -0.6 and 1.5 mm/d
        self.assertTrue(colours and colours <= expected, colours)
        self.assertTrue((image[..., 3] == 0).any(), "Cells outside the grid stay transparent.")
        with self.assertRaisesRegex(ValueError, "Unknown"):
            lhm_map.tile("salt", 12, 2098, 1352)

    def test_contours_follow_the_head_gradient(self):
        to_wgs = lhm_map._transformer(28992, 4326)
        west, south = to_wgs.transform(90000, 460000)
        east, north = to_wgs.transform(100000, 470000)
        result = lhm_map.contours("1", (west, south, east, north))
        self.assertEqual(result["interval"], 0.2)  # range ~3.9 m -> at most 25 levels
        levels = [line["level"] for line in result["lines"]]
        self.assertIn(levels[0], (-2.0, -1.8))
        self.assertTrue(all(abs(b - a - 0.2) < 1e-6 for a, b in zip(levels, levels[1:])))
        # Head rises eastwards, so each isohypse runs north-south at one longitude.
        path = result["lines"][5]["paths"][0]
        self.assertLess(np.ptp([lon for _, lon in path]), 0.005)
        self.assertEqual(lhm_map.contours("1", (west, south, east, north), 1.0)["interval"], 1.0)
        self.assertEqual(lhm_map.contours("1", (3.0, 50.0, 3.1, 50.1))["lines"], [], "Outside the model: nothing.")
        with self.assertRaisesRegex(ValueError, "aquifer"):
            lhm_map.contours("9", (west, south, east, north))

    def test_contour_interval(self):
        self.assertEqual(lhm_map.contour_interval(-5, 80), 5)
        self.assertEqual(lhm_map.contour_interval(0, 1), 0.1)
        self.assertEqual(lhm_map.contour_interval(-5, 80, 0.1), 5, "Too many levels: automatic instead.")
        with self.assertRaises(ValueError):
            lhm_map.contour_interval(0, 1, -1)


class LhmMapServerTests(unittest.TestCase):
    call = viewer_tests.ServerTests.call

    def test_routes(self):
        with patch.object(lhm_map, "_GRIDS", synthetic()):
            status, body = self.call("GET", "/api/lhm-map/tiles/head-1/12/2098/1349.png?v=1")
            self.assertEqual(status, 200)
            self.assertTrue(body.startswith(b"\x89PNG"))
            status, body = self.call("GET", "/api/lhm-map/contours?aquifer=1&bbox=4.0,52.0,4.1&interval=auto")
            self.assertEqual(status, 400)
            status, body = self.call("GET", "/api/lhm-map/identify?lon=4.4&lat=52.1")
            self.assertEqual((status, sorted(json.loads(body))), (200, ["heads", "seepage_mm_d", "year"]))
        with patch.object(config, "enabled", side_effect=lambda name: name != "lhm"):
            self.assertEqual(self.call("GET", "/api/lhm-map/info")[0], 403)

    def test_info_without_a_zarr_store_explains_what_to_set(self):
        with patch.object(lhm_map.lhm_model, "_zarr_dataset", return_value=None):
            status, body = self.call("GET", "/api/lhm-map/info")
        data = json.loads(body)
        self.assertEqual((status, data["status"]), (200, "error"))
        self.assertIn("lhm_zarr", data["error"])


if __name__ == "__main__":
    unittest.main()
