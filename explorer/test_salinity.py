"""Offline tests for chloride units, section geometry and source isolation."""

import test_support  # noqa: F401  (must come first: selects test_config.toml)
import json
import unittest
from unittest.mock import patch

import geopandas as gpd
import numpy as np
import pandas as pd
from shapely.geometry import LineString, Point
import xarray as xr

import salinity
import webapp
import test_geology_viewer as viewer_tests

request_payload = viewer_tests.request_payload


def chloride_dataset():
    values = np.full((3, 3, 3, 3), 100.0)
    values[0] = 50
    values[2] = 150
    values[:, 1] *= 10
    values[:, 2] *= 100
    return xr.Dataset(
        {"3d-chloride": (("percentile", "layer", "y", "x"), values)},
        coords={
            "percentile": ["p25", "p50", "p75"], "layer": [1, 2, 3],
            "x": [0., 250., 500.], "y": [500., 250., 0.],
            "top": ("layer", [10., 0., -10.]), "bottom": ("layer", [0., -10., -40.]),
            "z": ("layer", [5., -5., -25.]),
        },
    )


def measurements():
    rows = []
    for kind, x, y, z, value in [
        ("ANA", 300, 10, -5, .08), ("BL", 400, 20, -15, 2.5),
        ("AEM", 500, 300, -20, 3), ("ANA", 1100, 0, -5, .2),
        ("VES", 200, 0, -45, 5),
    ]:
        rows.append({
            "locationco": f"SYNTHETIC_{kind}", "x": float(x), "y": float(y), "z": float(z),
            "filter_top": z+1 if kind == "ANA" else np.nan,
            "filter_bot": z-1 if kind == "ANA" else np.nan,
            "median_val": value if kind == "ANA" else np.nan,
            "value": value if kind != "ANA" else np.nan,
            "typecode": kind, "parameter": "Cl", "unit": "g/L", "count": 5,
            "start_time": "1950/01/01", "end_time": "1990/01/01", "datetime": None,
            "geometry": Point(x, y, z),
        })
    return gpd.GeoDataFrame(rows, geometry="geometry", crs=28992)


class ChlorideTests(unittest.TestCase):
    def test_units_percentiles_nonuniform_layers_nodata_and_no_extrapolation(self):
        ds = chloride_dataset()
        ds["3d-chloride"].values[:, 1, 1, 1] = -999
        ds["3d-chloride"].values[:, 2, 1, 1] = np.nan
        with patch.object(salinity.xr, "open_dataset", return_value=ds):
            result = salinity.chloride_section(
                np.array([0., 250., 800.]), np.array([250., 250., 250.]), {"top": 8, "bottom": -30},
            )
        self.assertEqual(result["source_unit"], "mg/L")
        self.assertEqual(result["unit"], "g/L")
        self.assertEqual(result["resolution_xy_m"], [250, 250])
        self.assertEqual(result["layer_top"], [10, 0, -10])
        self.assertEqual(result["layer_bottom"], [0, -10, -40])
        self.assertEqual(result["p50"], [[.1, 1., 10.], [.1, None, None], [None, None, None]])
        self.assertEqual(result["p25"][0], [.05, .5, 5.])
        self.assertEqual(result["p75"][0], [.15, 1.5, 15.])
        json.dumps(result, allow_nan=False)

    def test_descending_x_ascending_y_and_vertical_selection(self):
        ds = chloride_dataset().sortby("x", ascending=False).sortby("y")
        with patch.object(salinity.xr, "open_dataset", return_value=ds):
            result = salinity.chloride_section(np.array([0., 500.]), np.array([250., 250.]), {"top": -1, "bottom": -9})
        self.assertEqual(result["z"], [-5])
        self.assertEqual(result["p50"], [[1.], [1.]])
        with patch.object(salinity.xr, "open_dataset", return_value=chloride_dataset()):
            result = salinity.chloride_section(np.array([0., 500.]), np.array([250., 250.]), {"top": 100, "bottom": 50})
        self.assertEqual(result["p50"], [[], []])

    def test_malformed_dimensions_coordinates_or_intervals_fail_explicitly(self):
        for ds in [
            chloride_dataset().rename({"percentile": "quantile"}),
            chloride_dataset().assign_coords(x=[0., 250., 251.]),
            chloride_dataset().assign_coords(top=("layer", [0., 0., -10.])),
        ]:
            with self.subTest(ds=ds), patch.object(salinity.xr, "open_dataset", return_value=ds), self.assertRaises(ValueError):
                salinity.chloride_section(np.array([0., 500.]), np.array([250., 250.]), {"top": 10, "bottom": -40})

    def test_measurement_types_true_buffer_screen_elevations_and_historical_dates(self):
        with patch.object(salinity.gpd, "read_file", return_value=measurements()) as reader:
            result = salinity.measurement_section(LineString([(0, 0), (1000, 0)]), 100, {"top": 10, "bottom": -40})
        self.assertEqual(reader.call_args.kwargs["bbox"], (-100, -100, 1100, 100))
        self.assertEqual(len(result["records"]), 3)
        analysis, borelog, endpoint = result["records"]
        self.assertEqual(analysis["kind"], "analysis")
        self.assertEqual(analysis["value_field"], "median_val")
        self.assertEqual(analysis["chloride_g_l"], .08)
        self.assertEqual(analysis["screen_top_m_nap"], -4)
        self.assertEqual(analysis["start_time"], "1950/01/01")
        self.assertEqual(borelog["kind"], "geophysics")
        self.assertEqual(borelog["value_field"], "value")
        self.assertEqual(borelog["chloride_g_l"], 2.5)
        self.assertIsNone(borelog["screen_top_m_nap"])
        self.assertTrue(borelog["warnings"])
        self.assertEqual(endpoint["distance_m"], 1000)
        self.assertEqual(endpoint["offset_m"], 100)
        json.dumps(result, allow_nan=False)

    def test_invalid_units_values_geometry_and_unknown_types_are_reported(self):
        for column, value, reason in [
            ("unit", "mg/L", "parameter/unit"), ("median_val", -1, "negative chloride"),
            ("typecode", "UNKNOWN", "unsupported typecode"), ("x", 400, "coordinates disagree"),
        ]:
            data = measurements().iloc[:1].copy()
            data[column] = value
            with self.subTest(column=column), patch.object(salinity.gpd, "read_file", return_value=data):
                result = salinity.measurement_section(LineString([(0, 0), (1000, 0)]), 100, {"top": 10, "bottom": -40})
                self.assertEqual(result["records"], [])
                self.assertIn(reason, " ".join(result["excluded"]))
        with patch.object(salinity.gpd, "read_file", return_value=measurements().to_crs(4326)), self.assertRaises(ValueError):
            salinity.measurement_section(LineString([(0, 0), (1000, 0)]), 100, {"top": 10, "bottom": -40})

    def test_summary_is_area_weighted_not_cell_count_weighted(self):
        model = {"status": "ok", "p50": [[.1, 2.], [.1, 2.]], "layer_top": [0., -1.], "layer_bottom": [-1., -10.]}
        summary = salinity.summarize_salinity(model, {"status": "ok", "records": []}, np.array([0., 100.]), {"top": 0, "bottom": -10})
        self.assertIn("10% is fresh", summary[0])
        self.assertIn("90% is saline", summary[0])

    def test_uncertainty_area_weights_thresholds_and_exact_equality(self):
        model = {
            "status": "ok", "p25": [[.05, .5], [.05, .5]], "p50": [[.1, 1.], [.1, 1.]],
            "p75": [[.15, 2.], [.15, 2.]], "layer_top": [0., -1.], "layer_bottom": [-1., -10.],
        }
        result = salinity.salinity_uncertainty(model, np.array([0., 100.]), {"top": 0, "bottom": -10})
        self.assertEqual(result["coverage_of_p50_area_pct"], 100)
        self.assertEqual(result["ordered_area_m2"], 1000)
        self.assertAlmostEqual(result["iqr"]["area_weighted_mean_g_l"], 1.36)
        fresh, saline, _ = result["thresholds"]
        self.assertAlmostEqual(fresh["straddles_pct"], 10)
        self.assertAlmostEqual(fresh["all_at_or_above_pct"], 90)
        self.assertAlmostEqual(saline["all_below_pct"], 10)
        self.assertAlmostEqual(saline["straddles_pct"], 90)
        for row in result["thresholds"]:
            self.assertAlmostEqual(sum(row[key] for key in ["all_below_pct", "straddles_pct", "all_at_or_above_pct"]), 100)
        model["p25"] = [[.15, 1.], [.15, 1.]]
        model["p50"] = [[.15, 1.], [.15, 1.]]
        result = salinity.salinity_uncertainty(model, np.array([0., 100.]), {"top": 0, "bottom": -10})
        self.assertEqual(result["thresholds"][0]["straddles_pct"], 0)
        self.assertEqual(result["thresholds"][0]["all_at_or_above_pct"], 100)
        self.assertEqual(result["thresholds"][1]["all_at_or_above_pct"], 90)
        json.dumps(result, allow_nan=False)

    def test_uncertainty_does_not_sort_crossed_percentiles_or_fill_missing_values(self):
        model = {
            "status": "ok", "p25": [[.1, 3., None]], "p50": [[.2, 2., .2]],
            "p75": [[.3, 4., .3]], "layer_top": [0., -1., -2.], "layer_bottom": [-1., -2., -3.],
        }
        result = salinity.salinity_uncertainty(model, np.array([0.]), {"top": 0, "bottom": -3})
        self.assertEqual(result["crossed_cell_count"], 1)
        self.assertEqual(result["incomplete_cell_count"], 1)
        self.assertEqual(result["status"], "unavailable")  # Zero-length area must not produce percentages.
        model = {**model, "p25": [[.1, 3., None], [.1, 3., None]],
                 "p50": [[.2, 2., .2], [.2, 2., .2]], "p75": [[.3, 4., .3], [.3, 4., .3]]}
        result = salinity.salinity_uncertainty(model, np.array([0., 100.]), {"top": 0, "bottom": -3})
        self.assertEqual(result["crossed_cell_count"], 2)
        self.assertEqual(result["incomplete_cell_count"], 2)
        self.assertAlmostEqual(result["coverage_of_p50_area_pct"], 100/3)
        self.assertEqual(model["p25"][0][1], 3)
        self.assertIn("not sorted/relabelled", " ".join(result["warnings"]))
        self.assertAlmostEqual(result["iqr"]["area_weighted_mean_g_l"], .2)
        json.dumps(result, allow_nan=False)

    def test_uncertainty_empty_or_unavailable_model_is_explicit(self):
        model = {"status": "ok", "p25": [[], []], "p50": [[], []], "p75": [[], []],
                 "layer_top": [], "layer_bottom": []}
        result = salinity.salinity_uncertainty(model, np.array([0., 100.]), {"top": 0, "bottom": -10})
        self.assertEqual(result["status"], "unavailable")
        self.assertIsNone(result["iqr"])
        self.assertEqual(result["thresholds"], [])
        self.assertEqual(salinity.salinity_uncertainty({"status": "error"}, np.array([0., 100.]), {})["status"], "unavailable")
        json.dumps(result, allow_nan=False)

    def test_boundary_depths_use_single_crossings_and_report_vertical_grid_brackets(self):
        model = {
            "layer_top": [0, -10, -20, -40], "layer_bottom": [-10, -20, -40, -60],
            "z": [-5, -15, -30, -50],
            "p25": [[.1, .5, 2, 8]]*2, "p50": [[.2, 2, 6, 10]]*2, "p75": [[.5, 6, 8, 12]]*2,
        }
        one, five = salinity.boundary_depth_uncertainty(model, np.array([0.,100.]), {"top": 0, "bottom": -60})
        self.assertEqual(one["comparable_length_pct"], 100)
        self.assertEqual(one["columns"][0]["percentiles"]["p25"]["elevation_m_nap"], -20)
        self.assertEqual(one["columns"][0]["percentiles"]["p50"]["elevation_m_nap"], -10)
        self.assertEqual(one["statistics"]["spread_length_weighted_median_m"], 10)
        self.assertEqual(one["statistics"]["grid_bracket_span_length_weighted_median_m"], 25)
        self.assertEqual(five["statistics"]["spread_length_weighted_median_m"], 30)
        self.assertEqual(five["statistics"]["grid_bracket_span_length_weighted_median_m"], 45)
        # All concentration percentiles cross at the same cell edge, but the grid bracket is not zero.
        model["p25"] = [[.1,.2,8,9]]*2
        model["p50"] = [[.2,.3,9,10]]*2
        model["p75"] = [[.3,.4,10,11]]*2
        one, five = salinity.boundary_depth_uncertainty(model, np.array([0.,100.]), {"top": 0, "bottom": -60})
        self.assertEqual(one["statistics"]["spread_max_m"], 0)
        self.assertEqual(one["statistics"]["grid_bracket_span_length_weighted_median_m"], 15)
        self.assertEqual(five["statistics"]["spread_max_m"], 0)
        json.dumps(one, allow_nan=False)

    def test_boundary_depths_do_not_extrapolate_or_match_multiple_crossings(self):
        model = {
            "layer_top": [0,-10,-20,-30], "layer_bottom": [-10,-20,-30,-40],
            "p25": [[.1,2,.1,2]]*2, "p50": [[.2,3,.2,3]]*2, "p75": [[.3,4,.3,4]]*2,
        }
        result = salinity.boundary_depth_uncertainty(model, np.array([0.,100.]), {"top": 0,"bottom": -40})
        self.assertIsNone(result[0]["statistics"])
        self.assertEqual(result[0]["unresolved_percentile_column_counts"]["multiple_crossings"], 6)
        self.assertEqual(result[1]["unresolved_percentile_column_counts"]["not_reached_within_valid_depths"], 6)
        model["p75"] = [[6,6,6,6]]*2
        result = salinity.boundary_depth_uncertainty(model, np.array([0.,100.]), {"top": 0,"bottom": -40})
        self.assertEqual(result[1]["unresolved_percentile_column_counts"]["already_at_or_above_at_top"], 2)
        model["p25"] = [[.1,None,.1,2]]*2
        result = salinity.boundary_depth_uncertainty(model, np.array([0.,100.]), {"top": 0,"bottom": -40})
        self.assertEqual(result[0]["unresolved_percentile_column_counts"]["gap_or_invalid_percentiles"], 6)
        json.dumps(result, allow_nan=False)

    def test_map_locations_are_grouped_metadata_only_and_independent_of_line(self):
        data = measurements().iloc[:1].copy()
        data = gpd.GeoDataFrame(pd.concat([data, data], ignore_index=True), crs=28992)
        data.loc[1, "typecode"] = "BL"
        data.loc[1, "z"] = -20
        data["x"] += 92841
        data["y"] += 475148
        data.geometry = data.geometry.translate(xoff=92841, yoff=475148)
        payload = {"bounds": {"west": 4.3, "south": 52.1, "east": 4.7, "north": 52.4}}
        with patch.object(salinity.gpd, "read_file", return_value=data) as reader, patch.object(
            salinity.xr, "open_dataset", side_effect=AssertionError("Map locations must not read the chloride distribution"),
        ):
            result = salinity.retrieve_salinity_locations(payload)
        self.assertNotIn("median_val", reader.call_args.kwargs["columns"])
        self.assertNotIn("value", reader.call_args.kwargs["columns"])
        self.assertEqual(len(result["locations"]), 1)
        site = result["locations"][0]
        self.assertEqual(site["record_count"], 2)
        self.assertEqual(site["typecodes"], ["ANA", "BL"])
        self.assertEqual(site["elevation_min_m_nap"], -20)
        self.assertEqual(site["elevation_max_m_nap"], -5)
        self.assertTrue(4.3 <= site["longitude"] <= 4.7)
        self.assertNotIn("chloride_g_l", site)
        json.dumps(result, allow_nan=False)

    def test_map_locations_validate_bounds_crs_and_do_not_leak_outside_viewport(self):
        with self.assertRaises(ValueError):
            salinity.retrieve_salinity_locations({})
        data = measurements().iloc[:1].copy()
        payload = {"bounds": {"west": 4.3, "south": 52.1, "east": 4.7, "north": 52.4}}
        with patch.object(salinity.gpd, "read_file", return_value=data):
            result = salinity.retrieve_salinity_locations(payload)
        self.assertEqual(result["locations"], [])  # RD origin is outside the actual WGS84 viewport.
        with patch.object(salinity.gpd, "read_file", return_value=data.to_crs(4326)), self.assertRaises(ValueError):
            salinity.retrieve_salinity_locations(payload)
        data["typecode"] = "UNKNOWN"
        with patch.object(salinity.gpd, "read_file", return_value=data):
            result = salinity.retrieve_salinity_locations(payload)
        self.assertIn("unsupported typecode UNKNOWN", result["excluded"])

    def test_independent_source_failure_and_buffer_validation(self):
        for buffer in [True, float("nan"), 24, 501]:
            with self.subTest(buffer=buffer), self.assertRaises(ValueError):
                salinity.retrieve_salinity({**request_payload(), "buffer_m": buffer})
        with patch.object(salinity, "chloride_section", side_effect=OSError("test missing model")), patch.object(
            salinity, "measurement_section", return_value={"status": "ok", "records": []},
        ), self.assertLogs("salinity", level="ERROR"):
            result = salinity.retrieve_salinity(request_payload())
        self.assertEqual(result["status"], "partial")
        self.assertIn("test missing model", result["model"]["error"])
        json.dumps(result, allow_nan=False)


class SalinityServerTests(unittest.TestCase):
    call = viewer_tests.ServerTests.call

    def test_endpoint_and_background_polling(self):
        for headers in [{}, {"Prefer": "respond-async"}]:
            with patch.object(webapp, "retrieve_salinity", return_value={"status": "ok"}) as reader:
                status, body = self.call("POST", "/api/salinity", "{}", headers)
                if headers:
                    self.assertEqual(status, 202)
                    identifier = json.loads(body)["job_id"]
                    webapp.JOBS[identifier].future.result(timeout=5)
                    status, body = self.call("GET", "/api/jobs/" + identifier)
                    webapp.JOBS.pop(identifier)
                self.assertEqual(status, 200)
                self.assertEqual(json.loads(body), {"status": "ok"})
                reader.assert_called_once_with({})
        status, _ = self.call("POST", "/api/salinity", "{}")
        self.assertEqual(status, 400)
        status, _ = self.call("POST", "/api/salinity", "{}", {"Origin": "https://example.com"})
        self.assertEqual(status, 403)

    def test_map_location_endpoint_and_background_polling(self):
        for headers in [{}, {"Prefer": "respond-async"}]:
            with patch.object(webapp, "retrieve_salinity_locations", return_value={"status": "ok", "locations": []}):
                status, body = self.call("POST", "/api/salinity-locations", "{}", headers)
                if headers:
                    self.assertEqual(status, 202)
                    identifier = json.loads(body)["job_id"]
                    webapp.JOBS[identifier].future.result(timeout=5)
                    status, body = self.call("GET", "/api/jobs/" + identifier)
                    webapp.JOBS.pop(identifier)
                self.assertEqual(status, 200)
                self.assertEqual(json.loads(body)["locations"], [])
        status, _ = self.call("POST", "/api/salinity-locations", "{}")
        self.assertEqual(status, 400)


if __name__ == "__main__":
    unittest.main()
