"""Offline tests for the AHN ground-level profile (the PDOK WCS is replaced by synthetic grids)."""

import test_support  # noqa: F401  (must come first: selects test_config.toml)
import json
import unittest
from unittest.mock import patch

import numpy as np
import requests

import ahn
import config
import test_geology_viewer as viewer_tests
from geology_section import TO_WGS


def synthetic_grid(bbox, resolution):
    """Ground level = x / 1000 m NAP; no data for x between 100400 and 100600."""
    xmin, ymin, xmax, ymax = bbox
    width, height = int(np.ceil((xmax - xmin) / resolution)), int(np.ceil((ymax - ymin) / resolution))
    centres = xmin + (np.arange(width) + .5) * resolution
    values = np.tile(centres / 1000, (height, 1))
    values[:, (centres > 100400) & (centres < 100600)] = np.nan
    return values, (resolution, 0.0, xmin, 0.0, -resolution, ymax)


def line(x0, y0, x1, y1):
    return {"coordinates": [list(TO_WGS.transform(x0, y0)), list(TO_WGS.transform(x1, y1))]}


class AhnProfileTests(unittest.TestCase):
    def setUp(self):
        ahn.fetch_grid.cache_clear()

    def test_profile_samples_every_five_metres_with_gaps(self):
        with patch.object(ahn, "fetch_grid", side_effect=synthetic_grid) as fetch:
            data = ahn.ahn_profile(line(100000, 450000, 102000, 450000))
        self.assertEqual(data["status"], "ok")
        self.assertAlmostEqual(data["spacing_m"], 5, delta=.05)
        self.assertEqual(len(data["distance"]), len(data["elevation"]))
        self.assertAlmostEqual(data["elevation"][0], 100, delta=.05)
        self.assertAlmostEqual(data["elevation"][-1], 102, delta=.05)
        middle = data["elevation"][100:110]  # x = 100500..100545: AHN has no data there
        self.assertTrue(all(value is None for value in middle))
        self.assertGreater(data["missing_fraction"], 0)
        # ~400 samples at 200 per request: the line is fetched in chunks, all at 5 m.
        self.assertEqual(fetch.call_count, 3)
        self.assertTrue(all(call.args[1] == 5.0 for call in fetch.call_args_list))
        json.dumps(data, allow_nan=False)

    def test_long_lines_are_sampled_more_coarsely(self):
        with patch.object(ahn, "fetch_grid", side_effect=synthetic_grid) as fetch:
            data = ahn.ahn_profile(line(100000, 450000, 140000, 450000))
        self.assertEqual(len(data["distance"]), ahn.MAX_SAMPLES + 1)
        self.assertEqual(data["resolution_m"], 10.0)
        self.assertTrue(all(call.args[1] == 10.0 for call in fetch.call_args_list))

    def test_unreachable_service_is_reported_not_raised(self):
        with patch.object(ahn, "fetch_grid", side_effect=requests.ConnectionError("offline")):
            data = ahn.ahn_profile(line(100000, 450000, 101000, 450000))
        self.assertEqual(data["status"], "unavailable")
        self.assertIn("offline", data["error"])

    def test_line_is_validated(self):
        with self.assertRaises(ValueError):
            ahn.ahn_profile(line(100000, 450000, 100010, 450000))


class AhnRouteTests(unittest.TestCase):
    call = viewer_tests.ServerTests.call

    def test_switched_off_source_is_refused(self):
        with patch.object(config, "enabled", side_effect=lambda name: name != "ahn"):
            status, _ = self.call("POST", "/api/ahn-profile", json.dumps(line(100000, 450000, 101000, 450000)),
                                  {"Content-Type": "application/json"})
        self.assertEqual(status, 403)


if __name__ == "__main__":
    unittest.main()
