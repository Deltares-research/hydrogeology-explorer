"""LHM 2020 fresh-salt model sampling, layer geometry and streamline extraction.

All real imod-python/network/disk access is mocked; these tests only verify
this module's own sampling, clipping and contouring logic.
"""

import test_support  # noqa: F401  (must come first: selects test_config.toml)
from pathlib import Path
import json
import re
import tempfile
from unittest.mock import Mock, patch
import unittest

import cftime
import numpy as np
from shapely.geometry import LineString
import xarray as xr

import lhm_cache
import lhm_model


def cftime_year(year):
    return cftime.DatetimeProlepticGregorian(year, 1, 1)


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


def make_time_layer_array(values_by_year, layers=(1, 2), y=(625.0, 475.0, 325.0), x=(-1e6, 0.0, 1e6)):
    """A (time, layer, y, x) DataArray with cftime-indexed years, each year filled with a
    constant value (matching what one combined imod.idf.open(use_cftime=True) glob yields)."""
    years = sorted(values_by_year)
    data = np.stack([np.full((len(layers), len(y), len(x)), values_by_year[year]) for year in years])
    return xr.DataArray(
        data, dims=("time", "layer", "y", "x"),
        coords={"time": [cftime_year(year) for year in years], "layer": list(layers), "y": list(y), "x": list(x)},
    )


class SelectYearTests(unittest.TestCase):
    def test_year_of_handles_cftime_and_datetime64(self):
        self.assertEqual(lhm_model._year_of(cftime_year(2277)), 2277)
        self.assertEqual(lhm_model._year_of(np.datetime64("2020-01-01")), 2020)

    def test_exact_year_match_is_selected_without_nearest_fallback(self):
        da = make_time_layer_array({2020: 2.0, 2078: 1.0})
        selected, resolved_year, years = lhm_model.select_year(da, 2020)
        self.assertEqual(resolved_year, 2020)
        self.assertEqual(years, [2020, 2078])
        self.assertTrue((selected.values == 2.0).all())
        self.assertEqual(set(selected.dims), {"layer", "y", "x"})

    def test_unavailable_year_resolves_to_the_nearest_one(self):
        da = make_time_layer_array({2020: 2.0, 2078: 1.0})
        selected, resolved_year, years = lhm_model.select_year(da, 2015)
        self.assertEqual(resolved_year, 2020, "2015 resolves to the nearest year from 2020 onwards.")
        self.assertEqual(years, [2020, 2078])
        self.assertTrue((selected.values == 2.0).all())

    def test_many_distinct_years_are_all_reported(self):
        da = make_time_layer_array({year: float(year) for year in [2020, 2078, 2129, 2205, 2277]})
        _, resolved_year, years = lhm_model.select_year(da, 2277)
        self.assertEqual(resolved_year, 2277)
        self.assertEqual(years, [2020, 2078, 2129, 2205, 2277])

    def test_datetime64_time_axis_is_also_supported(self):
        da = xr.DataArray(
            np.array([[[[1.0]]], [[[2.0]]]]), dims=("time", "layer", "y", "x"),
            coords={"time": [np.datetime64("2020-01-01"), np.datetime64("2078-01-01")], "layer": [1], "y": [0.0], "x": [0.0]},
        )
        selected, resolved_year, years = lhm_model.select_year(da, 2020)
        self.assertEqual(resolved_year, 2020)
        self.assertEqual(years, [2020, 2078])


class MinYearTests(unittest.TestCase):
    def test_only_pre_2020_timesteps_is_an_explicit_error(self):
        with self.assertRaises(ValueError):
            lhm_model.select_year(make_time_layer_array({2000: 1.0, 2001: 2.0}), 2020)

    def test_sea_level_mapping_matches_the_supplied_scenarios(self):
        self.assertEqual(lhm_model.SEA_LEVEL_RISE_M, {2020: 0.0, 2078: 0.5, 2129: 1.0, 2205: 2.0, 2277: 3.0})


class ParseYearTests(unittest.TestCase):
    def test_default_year_when_absent(self):
        self.assertEqual(lhm_model.parse_year({}), lhm_model.DEFAULT_YEAR)

    def test_explicit_year_is_used(self):
        self.assertEqual(lhm_model.parse_year({"year": 2078}), 2078)

    def test_invalid_years_are_rejected(self):
        for year in [True, "2020", float("nan"), 0, 10000]:
            with self.subTest(year=year), self.assertRaises(ValueError):
                lhm_model.parse_year({"year": year})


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
        # Exercise the IDF path with a fake imod, never the real zarr store or source share.
        for target, value in [("_zarr_dataset", Mock(return_value=None)), ("LHM_DIR", r"C:\fake\lhm")]:
            source_patcher = patch.object(lhm_model, target, value)
            source_patcher.start()
            self.addCleanup(source_patcher.stop)

    def request_payload(self, **extra):
        return {"coordinates": [[4.0, 52.0], [4.01, 52.0]], "top": 10.0, "bottom": -10.0, **extra}

    def make_fake_imod(self, years=(2020, 2078)):
        head = make_time_layer_array({year: 1.0 + index * 0.1 for index, year in enumerate(years)})
        conc = make_time_layer_array({year: 0.2 for year in years})
        bdgfrf = make_time_layer_array({year: 0.0 for year in years})
        bdgfff = make_time_layer_array({year: 0.0 for year in years})
        head_fresh_by_year = {year: head.sel(time=cftime_year(year), drop=True) + 0.5 for year in years}
        variables = {"head": head, "conc": conc, "bdgfrf": bdgfrf, "bdgfff": bdgfff}

        def fake_open(path, use_cftime=False, pattern=None):
            text = str(path)
            if "head_fresh" in text:
                layer = int(re.search(r"_l(\d+)_\d{14}_l\d+\.idf$", text).group(1))
                year_match = re.search(r"head_(\d{4})01010000_l", text)
                year = int(year_match.group(1)) if year_match else None
                if year not in head_fresh_by_year or layer not in head_fresh_by_year[year].layer.values:
                    raise FileNotFoundError(path)
                return head_fresh_by_year[year].sel(layer=layer, drop=True)
            return variables[_variable_from_path(text)]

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
        self.assertEqual(result["year"], lhm_model.DEFAULT_YEAR)
        self.assertEqual(result["requested_year"], lhm_model.DEFAULT_YEAR)
        self.assertEqual(result["available_years"], [2020, 2078])
        self.assertEqual(len(result["layers"]), 2)
        for layer in result["layers"]:
            self.assertIn("head", layer)
            self.assertIn("head_fresh", layer)
            self.assertIn("chloride_g_l", layer)
        self.assertIsInstance(result["streamlines"], list)
        self.assertTrue(any("2020" in w and "V35kpslr" in w for w in result["warnings"]))
        self.assertFalse(any("nearest available year" in w for w in result["warnings"]),
                           "An exactly-available default year must not report a nearest-year fallback.")
        self.assertFalse(result["from_cache"])
        json.dumps(result, allow_nan=False)

    def test_unavailable_requested_year_resolves_to_nearest_and_is_reported(self):
        with patch.object(lhm_model, "_imod", return_value=self.make_fake_imod()):
            result = lhm_model.lhm_section(self.request_payload(year=2015))
        self.assertEqual(result["status"], "ok")
        self.assertEqual(result["requested_year"], 2015)
        self.assertEqual(result["year"], 2020, "2015 resolves to the nearest year from 2020 onwards.")
        self.assertTrue(any("2015" in w and "2020" in w and "nearest available year" in w for w in result["warnings"]))

    def test_explicit_available_year_selects_that_years_data(self):
        with patch.object(lhm_model, "_imod", return_value=self.make_fake_imod()):
            result = lhm_model.lhm_section(self.request_payload(year=2078))
        self.assertEqual(result["status"], "ok")
        self.assertEqual(result["year"], 2078)
        # head fill was 1.0 + index*0.1; 2078 is index 1, so head == 1.1 (not 2020's 1.0).
        self.assertTrue(all(h == 1.1 for layer in result["layers"] for h in layer["head"]))
        self.assertEqual(result["sea_level_rise_m"], 0.5)
        self.assertEqual(result["sea_level_rise_by_year"], {"2020": 0.0, "2078": 0.5})

    def test_years_before_2020_are_never_offered_or_selected(self):
        with patch.object(lhm_model, "_imod", return_value=self.make_fake_imod(years=(2000, 2001, 2020, 2078))):
            result = lhm_model.lhm_section(self.request_payload(year=2000))
        self.assertEqual(result["status"], "ok")
        self.assertEqual(result["available_years"], [2020, 2078])
        self.assertEqual(result["year"], 2020, "A pre-2020 request resolves to the first year from 2020 onwards.")
        self.assertEqual(result["sea_level_rise_m"], 0.0)

    def test_year_without_a_supplied_sea_level_reports_none(self):
        with patch.object(lhm_model, "_imod", return_value=self.make_fake_imod(years=(2020, 2050))):
            result = lhm_model.lhm_section(self.request_payload(year=2050))
        self.assertEqual(result["year"], 2050)
        self.assertIsNone(result["sea_level_rise_m"], "An unlisted year must not get a guessed sea level.")

    def test_invalid_year_is_an_explicit_error_without_reading_anything(self):
        with patch.object(lhm_model, "_imod", side_effect=AssertionError("Must not read before validating the year")):
            result = lhm_model.lhm_section(self.request_payload(year="2020"))
        self.assertEqual(result["status"], "error")

    def test_different_years_are_cached_independently(self):
        with patch.object(lhm_model, "_imod", return_value=self.make_fake_imod()):
            first = lhm_model.lhm_section(self.request_payload(year=2078))
            second = lhm_model.lhm_section(self.request_payload(year=2020))
        self.assertFalse(first["from_cache"])
        self.assertFalse(second["from_cache"])
        self.assertNotEqual(first["layers"], second["layers"], "Different years must not share a cache entry.")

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
            fake_imod.idf.open = Mock(return_value=make_time_layer_array({2020: 0.0}, layers=(1,)))
            with patch.object(lhm_model, "_imod", return_value=fake_imod):
                result = lhm_model.lhm_section(self.request_payload())
        self.assertEqual(result["status"], "error")
        self.assertIn("No LHM layer is active", result["error"])


class ClipToLineTests(unittest.TestCase):
    def test_clips_to_line_bounds_plus_margin_for_descending_y(self):
        x = np.arange(0.0, 10_000.0, 250.0)
        y = x[::-1]
        da = xr.DataArray(np.zeros((2, len(y), len(x))), dims=("layer", "y", "x"),
                          coords={"layer": [1, 2], "y": y, "x": x})
        clipped = lhm_model.clip_to_line(da, LineString([(4000, 5000), (6000, 5500)]), margin_m=500)
        self.assertEqual(float(clipped.x.min()), 3500.0)
        self.assertEqual(float(clipped.x.max()), 6500.0)
        self.assertEqual(float(clipped.y.max()), 6000.0, "Descending y must still select the right range.")
        self.assertEqual(float(clipped.y.min()), 4500.0)
        self.assertEqual(clipped.sizes["layer"], 2)


def _variable_from_path(path):
    text = str(path)
    for name in ["head", "conc", "bdgfrf", "bdgfff"]:
        if f"\\{name}\\" in text:
            return name
    raise AssertionError(f"Unrecognised fake IDF path: {text}")


class ZarrPreferenceTests(unittest.TestCase):
    """lhm_model.py must prefer a converted zarr store when present, and fall back to the
    original IDF/NetCDF reads transparently (same return shape either way) when it is absent,
    unreadable, or missing the requested variable.
    """

    def setUp(self):
        lhm_model._zarr_dataset.cache_clear()
        self.addCleanup(lhm_model._zarr_dataset.cache_clear)
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.zarr_path = Path(directory.name) / "lhmzz_zarr"
        patcher = patch.object(lhm_model, "zarr_dir", return_value=self.zarr_path)
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_missing_zarr_store_falls_back_to_idf_without_opening_anything(self):
        # The default/most common case (never converted): must not even attempt xr.open_zarr.
        with patch.object(lhm_model.xr, "open_zarr", side_effect=AssertionError("Must not be called")):
            self.assertIsNone(lhm_model._zarr_dataset())

    def test_present_store_is_opened_once_and_cached(self):
        fake_dataset = xr.Dataset({"head": (("time", "layer", "y", "x"), np.zeros((1, 1, 1, 1)))})
        self.zarr_path.mkdir()
        with patch.object(lhm_model.xr, "open_zarr", return_value=fake_dataset) as opener:
            first = lhm_model._zarr_dataset()
            second = lhm_model._zarr_dataset()
        self.assertIs(first, fake_dataset)
        self.assertIs(second, fake_dataset)
        opener.assert_called_once()

    def test_unreadable_store_is_reported_not_raised(self):
        self.zarr_path.mkdir()
        with patch.object(lhm_model.xr, "open_zarr", side_effect=OSError("corrupt store")):
            self.assertIsNone(lhm_model._zarr_dataset(), "A present but unreadable store must fall back, not raise.")

    def test_open_layers_prefers_zarr_variable_when_present(self):
        fake_dataset = xr.Dataset({"head": make_time_layer_array({2020: 2.0, 2078: 1.0})})
        with patch.object(lhm_model, "_zarr_dataset", return_value=fake_dataset), patch.object(
            lhm_model, "_open_layers_idf", side_effect=AssertionError("Must not read IDFs when zarr has this variable"),
        ):
            selected, resolved_year, years = lhm_model.open_layers("head", "head", 2020)
        self.assertEqual(resolved_year, 2020)
        self.assertEqual(years, [2020, 2078])
        self.assertTrue((selected.values == 2.0).all())

    def test_open_layers_falls_back_to_idf_when_variable_absent_from_zarr(self):
        fake_dataset = xr.Dataset({"conc": make_time_layer_array({2020: 0.2})})
        sentinel = make_time_layer_array({2020: 9.0})
        with patch.object(lhm_model, "_zarr_dataset", return_value=fake_dataset), patch.object(
            lhm_model, "_open_layers_idf", return_value=sentinel,
        ) as idf_reader:
            selected, resolved_year, _ = lhm_model.open_layers("head", "head", 2020)
        self.assertEqual(resolved_year, 2020)
        self.assertTrue((selected.values == 9.0).all())
        idf_reader.assert_called_once_with("head", "head")

    def test_open_head_fresh_prefers_zarr_and_selects_requested_layers(self):
        fake_dataset = xr.Dataset({"head_fresh": make_time_layer_array(
            {2020: 1.0}, layers=(1, 2, 3),
        )})
        with patch.object(lhm_model, "_zarr_dataset", return_value=fake_dataset), patch.object(
            lhm_model, "_open_head_fresh_idf", side_effect=AssertionError("Must not read IDFs"),
        ):
            result = lhm_model.open_head_fresh(2020, np.array([1, 3]))
        np.testing.assert_array_equal(np.unique(result.values), [1.0])
        self.assertEqual(list(result.layer.values), [1, 3])

    def test_layer_geometry_prefers_zarr_top_bot_when_present(self):
        fake_dataset = xr.Dataset({
            "top": (("layer", "y", "x"), np.ones((1, 1, 1))),
            "bot": (("layer", "y", "x"), np.zeros((1, 1, 1))),
            "head": (("layer", "y", "x"), np.full((1, 1, 1), 5.0)),
        })
        lhm_model.layer_geometry.cache_clear()
        self.addCleanup(lhm_model.layer_geometry.cache_clear)
        with patch.object(lhm_model, "_zarr_dataset", return_value=fake_dataset), patch.object(
            lhm_model.xr, "open_dataset", side_effect=AssertionError("Must not read the NetCDF when zarr has top/bot"),
        ):
            result = lhm_model.layer_geometry()
        self.assertEqual(set(result.data_vars), {"top", "bot"}, "Only top/bot must be exposed, not unrelated variables.")

    def test_layer_geometry_falls_back_to_netcdf_when_zarr_lacks_top_bot(self):
        fake_dataset = xr.Dataset({"head": (("layer", "y", "x"), np.zeros((1, 1, 1)))})
        sentinel = xr.Dataset({"top": (("layer", "y", "x"), np.ones((1, 1, 1)))})
        lhm_model.layer_geometry.cache_clear()
        self.addCleanup(lhm_model.layer_geometry.cache_clear)
        with patch.object(lhm_model, "_zarr_dataset", return_value=fake_dataset), patch.object(
            lhm_model.xr, "open_dataset", return_value=sentinel,
        ):
            result = lhm_model.layer_geometry()
        self.assertIs(result, sentinel)

    def test_section_reports_zarr_as_the_source_when_used(self):
        self.zarr_path.mkdir()
        ds = make_layer_geometry(top_by_layer={1: 10.0}, bot_by_layer={1: 0.0})
        fake_dataset = xr.Dataset({
            "head": make_time_layer_array({2020: 1.0}, layers=(1,), y=(0.0,), x=(0.0,)),
            "conc": make_time_layer_array({2020: .1}, layers=(1,), y=(0.0,), x=(0.0,)),
            "head_fresh": make_time_layer_array({2020: 1.0}, layers=(1,), y=(0.0,), x=(0.0,)),
            "bdgfrf": make_time_layer_array({2020: 1.0}, layers=(1,), y=(0.0,), x=(0.0,)),
            "bdgfff": make_time_layer_array({2020: 1.0}, layers=(1,), y=(0.0,), x=(0.0,)),
        })
        with tempfile.TemporaryDirectory() as directory:
            with patch.object(lhm_model, "layer_geometry", return_value=ds), patch.object(
                lhm_model, "_zarr_dataset", return_value=fake_dataset,
            ), patch.object(lhm_cache, "CACHE_PATH", Path(directory) / "lhm.sqlite3"), patch.object(
                # Streamline extraction still needs imod's streamfunction_linestring regardless
                # of zarr (zarr only speeds up reading head/conc/head_fresh/bdgfrf/bdgfff);
                # stubbed here so this test stays focused on the source/from_zarr reporting.
                lhm_model, "cross_section_streamfunction",
                return_value=xr.DataArray(np.zeros((1, 1)), dims=("s", "layer"), coords={"s": [0.0], "layer": [1]}),
            ):
                result = lhm_model.lhm_section({
                    "coordinates": [[4.0, 52.0], [4.01, 52.0]], "top": 10.0, "bottom": -10.0,
                })
        self.assertEqual(result["status"], "ok")
        self.assertTrue(result["from_zarr"])
        self.assertEqual(result["source"], str(self.zarr_path))
        self.assertEqual(result["year"], 2020)


if __name__ == "__main__":
    unittest.main()

