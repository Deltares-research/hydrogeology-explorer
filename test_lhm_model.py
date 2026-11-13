"""LHM 2020 fresh-salt model sampling, layer geometry and streamline extraction.

All real imod-python/network/disk access is mocked; these tests only verify
this module's own sampling, clipping and contouring logic.
"""

from pathlib import Path
import json
import re
import tempfile
from unittest.mock import Mock, patch
import unittest

import numpy as np
from shapely.geometry import LineString
import xarray as xr

import lhm_cache
import lhm_model


def make_layer_geometry(top_by_layer, bot_by_layer, x=(0.0, 250.0, 500.0), y=(500.0, 250.0, 0.0)):
    """A tiny (layer, y, x) top/bottom dataset; each layer's value is constant across the grid."""
    layers = list(top_by_layer)
    top = np.array([np.full((len(y), len(x)), top_by_layer[layer]) for layer in layers])
    bot = np.array([np.full((len(y), len(x)), bot_by_layer[layer]) for layer in layers])
    return xr.Dataset(
        {"top": (("layer", "y", "x"), top), "bot": (("layer", "y", "x"), bot)},
        coords={"layer": layers, "y": list(y), "x": list(x)},
    )


class LayerGeometryTests(unittest.TestCase):
    def test_nearest_cell_lookup_and_inactive_placeholder_excluded(self):
        ds = make_layer_geometry(
            top_by_layer={1: 0.0, 2: -10.0, 3: 100.0},
            bot_by_layer={1: -10.0, 2: -20.0, 3: 95.0},
        )
        top, bot = lhm_model.layer_top_bottom(ds, xs=np.array([10.0, 600.0]), ys=np.array([490.0, 10.0]))
        self.assertEqual(top.shape, (2, 3))
        np.testing.assert_array_equal(top[:, 0], [0.0, 0.0])
        np.testing.assert_array_equal(bot[:, 1], [-20.0, -20.0])
        self.assertTrue(np.isnan(top[0, 2]), "A layer >= the inactive-elevation placeholder must become NaN.")
        self.assertTrue(np.isnan(bot[0, 2]))

    def test_nan_source_values_remain_nan(self):
        ds = make_layer_geometry(top_by_layer={1: np.nan}, bot_by_layer={1: -5.0})
        top, bot = lhm_model.layer_top_bottom(ds, xs=np.array([10.0]), ys=np.array([490.0]))
        self.assertTrue(np.isnan(top[0, 0]))
        self.assertTrue(np.isnan(bot[0, 0]), "A missing top must also blank the paired bottom; a layer needs both.")


class SampleVariableTests(unittest.TestCase):
    def test_nearest_cell_sample_matches_layer_and_position(self):
        da = xr.DataArray(
            np.array([[[1.0, 2.0], [3.0, 4.0]], [[5.0, 6.0], [7.0, 8.0]]]),
            dims=("layer", "y", "x"), coords={"layer": [1, 2], "y": [500.0, 0.0], "x": [0.0, 500.0]},
        )
        values = lhm_model.sample_variable(da, xs=np.array([10.0, 480.0]), ys=np.array([490.0, 10.0]))
        self.assertEqual(values.shape, (2, 2))
        self.assertEqual(values[0, 0], 1.0)
        self.assertEqual(values[1, 1], 8.0)

    def test_layers_argument_reindexes_a_differently_ordered_source(self):
        # Source stores layer 2 before layer 1 (e.g. lexicographic "l10" < "l2" sorting).
        da = xr.DataArray(
            np.array([[[20.0]], [[10.0]]]),
            dims=("layer", "y", "x"), coords={"layer": [2, 1], "y": [0.0], "x": [0.0]},
        )
        values = lhm_model.sample_variable(da, xs=np.array([0.0]), ys=np.array([0.0]), layers=np.array([1, 2]))
        np.testing.assert_array_equal(values, [[10.0, 20.0]])



class StreamlineExtractionTests(unittest.TestCase):
    def test_contours_stay_within_elevation_window_and_break_at_inactive_layers(self):
        line = LineString([(0.0, 250.0), (500.0, 250.0)])
        ds = make_layer_geometry(
            top_by_layer={1: 10.0, 2: 0.0, 3: -10.0, 4: 100.0},
            bot_by_layer={1: 0.0, 2: -10.0, 3: -20.0, 4: 95.0},
            x=(0.0, 125.0, 250.0, 375.0, 500.0), y=(250.0,),
        )
        s = np.linspace(0, 500, 5)
        values = np.tile(np.linspace(-1, 1, 4), (5, 1))  # smooth gradient over "layer" axis
        sf = xr.DataArray(values, dims=("s", "layer"), coords={"s": s, "layer": [1, 2, 3, 4]})
        lines = lhm_model.streamlines_from_streamfunction(
            sf, ds, line, options={"top": 10.0, "bottom": -20.0}, n_streamlines=3,
        )
        self.assertTrue(lines, "A smooth stream function must yield at least one contour line.")
        for path in lines:
            for dist, elevation in path:
                self.assertTrue(-20.0 <= elevation <= 10.0)
                self.assertTrue(0.0 <= dist <= 500.0)
                # Layer 4 (>=90 m placeholder) must never be interpolated into a real elevation.
                self.assertLess(elevation, 90.0)

    def test_no_finite_values_returns_no_streamlines(self):
        line = LineString([(0.0, 250.0), (500.0, 250.0)])
        ds = make_layer_geometry(top_by_layer={1: 100.0}, bot_by_layer={1: 95.0})
        sf = xr.DataArray(
            np.full((3, 1), np.nan), dims=("s", "layer"), coords={"s": [0.0, 250.0, 500.0], "layer": [1]},
        )
        lines = lhm_model.streamlines_from_streamfunction(sf, ds, line, options={"top": 10.0, "bottom": -20.0})
        self.assertEqual(lines, [])


class LhmSectionTests(unittest.TestCase):
    def setUp(self):
        self.ds = make_layer_geometry(
            top_by_layer={1: 10.0, 2: 0.0}, bot_by_layer={1: 0.0, 2: -10.0},
        )
        patcher = patch.object(lhm_model, "layer_geometry", return_value=self.ds)
        patcher.start()
        self.addCleanup(patcher.stop)
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        cache_patcher = patch.object(lhm_cache, "CACHE_PATH", Path(directory.name) / "lhm.sqlite3")
        cache_patcher.start()
        self.addCleanup(cache_patcher.stop)

    def request_payload(self):
        return {"coordinates": [[4.0, 52.0], [4.01, 52.0]], "top": 10.0, "bottom": -10.0}

    def make_fake_imod(self):
        head = xr.DataArray(
            np.zeros((2, 3, 3)) + 1.0, dims=("layer", "y", "x"),
            coords={"layer": [1, 2], "y": [625.0, 475.0, 325.0], "x": [-1e6, 0.0, 1e6]},
        )
        head_fresh_full = head + 0.5
        conc = xr.DataArray(
            np.zeros((2, 3, 3)) + 0.2, dims=("layer", "y", "x"),
            coords={"layer": [1, 2], "y": [625.0, 475.0, 325.0], "x": [-1e6, 0.0, 1e6]},
        )

        def fake_open(path, **kwargs):
            variable = _variable_from_path(path)
            if variable == "head_fresh":
                layer = int(re.search(r"_l(\d+)_\d{14}_l\d+\.idf$", str(path)).group(1))
                if layer not in head_fresh_full.layer.values:
                    raise FileNotFoundError(path)
                return head_fresh_full.sel(layer=layer, drop=True)
            return {"head": head, "conc": conc}[variable]

        fake_imod = type("FakeImod", (), {})()
        fake_imod.idf = type("Idf", (), {})()
        fake_imod.idf.open = Mock(side_effect=fake_open)
        fake_imod.evaluate = type("Evaluate", (), {})()
        fake_imod.evaluate.streamfunction_linestring = Mock(return_value=xr.DataArray(
            np.linspace(-1, 1, 8).reshape(4, 2), dims=("s", "layer"),
            coords={"s": [0.0, 300.0, 600.0, 900.0], "layer": [1, 2]},
        ))
        return fake_imod

    def test_successful_section_includes_layers_heads_chloride_and_streamlines(self):
        with patch.object(lhm_model, "_imod", return_value=self.make_fake_imod()):
            result = lhm_model.lhm_section(self.request_payload())
        self.assertEqual(result["status"], "ok")
        self.assertEqual(result["timestamp"], lhm_model.TIMESTAMP)
        self.assertEqual(len(result["layers"]), 2)
        for layer in result["layers"]:
            self.assertIn("head", layer)
            self.assertIn("head_fresh", layer)
            self.assertIn("chloride_g_l", layer)
        self.assertIsInstance(result["streamlines"], list)
        self.assertTrue(any("2020" in w for w in result["warnings"]))
        self.assertFalse(result["from_cache"])
        json.dumps(result, allow_nan=False)

    def test_repeated_identical_request_reuses_the_persisted_cache(self):
        with patch.object(lhm_model, "_imod", return_value=self.make_fake_imod()):
            first = lhm_model.lhm_section(self.request_payload())
        self.assertFalse(first["from_cache"])
        with patch.object(lhm_model, "_imod", side_effect=AssertionError("Must reuse the cached result")):
            second = lhm_model.lhm_section(self.request_payload())
        self.assertTrue(second["from_cache"])
        self.assertEqual(second["layers"], first["layers"])
        self.assertEqual(second["retrieved_at"], first["retrieved_at"])

    def test_read_failure_is_reported_not_raised(self):
        with patch.object(lhm_model, "_imod", side_effect=OSError("LHM share unavailable")):
            result = lhm_model.lhm_section(self.request_payload())
        self.assertEqual(result["status"], "error")
        self.assertIn("LHM share unavailable", result["error"])

    def test_all_layers_inactive_in_window_is_an_explicit_error(self):
        ds = make_layer_geometry(top_by_layer={1: 100.0}, bot_by_layer={1: 95.0})
        with patch.object(lhm_model, "layer_geometry", return_value=ds):
            fake_imod = type("FakeImod", (), {})()
            fake_imod.idf = type("Idf", (), {})()
            fake_imod.idf.open = Mock(return_value=xr.DataArray(
                np.zeros((1, 3, 3)), dims=("layer", "y", "x"),
                coords={"layer": [1], "y": [625.0, 475.0, 325.0], "x": [-1e6, 0.0, 1e6]},
            ))
            with patch.object(lhm_model, "_imod", return_value=fake_imod):
                result = lhm_model.lhm_section(self.request_payload())
        self.assertEqual(result["status"], "error")
        self.assertIn("No LHM layer is active", result["error"])


def _variable_from_path(path):
    text = str(path)
    for name in ["head", "conc"]:
        if f"\\{name}\\" in text:
            return name
    return "head_fresh"


if __name__ == "__main__":
    unittest.main()

