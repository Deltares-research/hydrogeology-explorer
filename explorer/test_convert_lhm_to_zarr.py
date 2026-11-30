"""convert_lhm_to_zarr.py: all real imod-python/disk access is mocked except for the actual
zarr write of small synthetic arrays, which exercises the real chunking behaviour without
needing the multi-gigabyte, multi-year source LHM dataset.
"""

import test_support  # noqa: F401  (must come first: selects test_config.toml)
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import cftime
import numpy as np
import xarray as xr

import convert_lhm_to_zarr as convert_module
import lhm_model


def cftime_year(year):
    return cftime.DatetimeProlepticGregorian(year, 1, 1)


def fake_time_layer(values_by_year, layers=(1, 2), y=(0.0, 1.0), x=(0.0, 1.0)):
    """A (time, layer, y, x) DataArray, matching what one imod.idf.open(use_cftime=True)
    glob covering every timestep/layer of one variable yields."""
    years = sorted(values_by_year)
    data = np.stack([np.full((len(layers), len(y), len(x)), values_by_year[year]) for year in years])
    return xr.DataArray(
        data, dims=("time", "layer", "y", "x"),
        coords={"time": [cftime_year(year) for year in years], "layer": list(layers), "y": list(y), "x": list(x)},
    )


def fake_layer_slice(fill, layers=(1, 2), y=(0.0, 1.0), x=(0.0, 1.0)):
    """A (layer, y, x) DataArray, matching one year's result from _open_head_fresh_idf."""
    return xr.DataArray(
        np.full((len(layers), len(y), len(x)), fill), dims=("layer", "y", "x"),
        coords={"layer": list(layers), "y": list(y), "x": list(x)},
    )


class GatherVariablesTests(unittest.TestCase):
    def setUp(self):
        patcher = patch.object(lhm_model, "_imod", return_value=object())
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_simple_variables_are_read_via_the_shared_idf_helper(self):
        with patch.object(
            lhm_model, "_open_layers_idf", side_effect=lambda folder, prefix: fake_time_layer({2020: 1.0}),
        ) as layers, patch.object(
            lhm_model, "_open_head_fresh_idf", return_value=fake_layer_slice(2.0),
        ) as head_fresh:
            variables = convert_module.gather_variables(Path(r"C:\fake\lhm"))
        self.assertEqual(set(variables), set(convert_module.SIMPLE_VARIABLES) | {lhm_model.HEAD_FRESH_FOLDER})
        self.assertEqual(layers.call_count, len(convert_module.SIMPLE_VARIABLES))
        head_fresh.assert_called_once()
        year_arg, layers_arg = head_fresh.call_args.args
        self.assertEqual(year_arg, 2020)
        np.testing.assert_array_equal(layers_arg, [1, 2])
        self.assertEqual(set(variables[lhm_model.HEAD_FRESH_FOLDER].dims), {"time", "layer", "y", "x"})

    def test_head_fresh_concatenates_every_available_year(self):
        def fake_head_fresh(year, layers):
            return fake_layer_slice(float(year), layers=tuple(layers))

        with patch.object(
            lhm_model, "_open_layers_idf",
            side_effect=lambda folder, prefix: fake_time_layer({2000: 1.0, 2020: 2.0}) if folder == lhm_model.HEAD_VAR
            else fake_time_layer({2000: 0.0, 2020: 0.0}),
        ), patch.object(lhm_model, "_open_head_fresh_idf", side_effect=fake_head_fresh) as head_fresh:
            variables = convert_module.gather_variables(Path(r"C:\fake\lhm"))
        result = variables[lhm_model.HEAD_FRESH_FOLDER]
        self.assertEqual(head_fresh.call_count, 2)
        self.assertEqual(sorted(call.args[0] for call in head_fresh.call_args_list), [2000, 2020])
        years = sorted({lhm_model._year_of(t) for t in np.asarray(result["time"].values)})
        self.assertEqual(years, [2000, 2020])
        selected_2000 = result.sel(time=cftime_year(2000))
        self.assertTrue((selected_2000.values == 2000.0).all())

    def test_one_failing_variable_is_skipped_not_fatal(self):
        def flaky_layers(folder, prefix):
            if prefix == lhm_model.CONC_VAR:
                raise FileNotFoundError("missing conc_zh file")
            return fake_time_layer({2020: 1.0})

        with patch.object(lhm_model, "_open_layers_idf", side_effect=flaky_layers), patch.object(
            lhm_model, "_open_head_fresh_idf", return_value=fake_layer_slice(1.0),
        ):
            variables = convert_module.gather_variables(Path(r"C:\fake\lhm"))
        self.assertNotIn(lhm_model.CONC_VAR, variables)
        self.assertIn(lhm_model.HEAD_VAR, variables, "A different variable's failure must not block unrelated reads.")

    def test_head_fresh_is_skipped_if_head_zh_itself_failed(self):
        def flaky_layers(folder, prefix):
            if prefix == lhm_model.HEAD_VAR:
                raise FileNotFoundError("missing head_zh file")
            return fake_time_layer({2020: 1.0})

        with patch.object(lhm_model, "_open_layers_idf", side_effect=flaky_layers):
            variables = convert_module.gather_variables(Path(r"C:\fake\lhm"))
        self.assertNotIn(lhm_model.HEAD_VAR, variables)
        self.assertNotIn(
            lhm_model.HEAD_FRESH_FOLDER, variables,
            "head_fresh_zh needs head_zh's available years; it cannot proceed without it.",
        )

    def test_only_restricts_conversion_to_the_requested_subset(self):
        with patch.object(lhm_model, "_open_layers_idf", return_value=fake_time_layer({2020: 1.0})):
            variables = convert_module.gather_variables(
                Path(r"C:\fake\lhm"), only={lhm_model.HEAD_VAR, lhm_model.CONC_VAR},
            )
        self.assertEqual(set(variables), {lhm_model.HEAD_VAR, lhm_model.CONC_VAR})


class ConvertTests(unittest.TestCase):
    """Real zarr/dask I/O is mocked here (consistent with this project's "mock all real
    imod-python/network/disk access" test policy); these tests verify the Dataset handed to
    to_zarr (variables included, chunk sizes applied), not the zarr backend itself.
    """

    def test_writes_rechunked_zarr_store_including_geometry(self):
        big = tuple(float(v) for v in range(6))
        variables = {lhm_model.HEAD_VAR: fake_time_layer({2000: 1.0, 2020: 2.0}, y=big, x=big)}
        topbot = xr.Dataset({
            "top": fake_time_layer({2020: 10.0}, y=big, x=big).isel(time=0, drop=True),
            "bot": fake_time_layer({2020: 0.0}, y=big, x=big).isel(time=0, drop=True),
        })
        written = {}

        def fake_to_zarr(self, path, mode=None, consolidated=None):
            written["dataset"] = self
            written["path"] = path

        with tempfile.TemporaryDirectory() as directory:
            zarr_path = Path(directory) / "out.zarr"
            with patch.object(convert_module, "gather_variables", return_value=variables), patch.object(
                lhm_model, "topbot_path", return_value=Path(directory) / "unused_topbot.nc",
            ), patch.object(xr, "open_dataset", return_value=topbot), patch.object(
                xr.Dataset, "to_zarr", fake_to_zarr,
            ):
                convert_module.convert(Path(r"C:\fake\lhm"), zarr_path, chunk_cells=2)
        self.assertEqual(written["path"], zarr_path)
        dataset = written["dataset"]
        self.assertEqual(set(dataset.data_vars), {lhm_model.HEAD_VAR, "top", "bot"})
        head = dataset[lhm_model.HEAD_VAR]
        self.assertEqual(head.chunks[head.get_axis_num("y")][0], 2,
                          "The spatial chunk size must be applied before writing.")
        self.assertEqual(head.chunks[head.get_axis_num("layer")], (2,),
                         "All layers of a tile must share one chunk: a section always needs every layer.")
        self.assertEqual(head.chunks[head.get_axis_num("time")][0], 1, "Timesteps must be chunked one at a time.")
        np.testing.assert_array_equal(dataset["top"].values, topbot["top"].values)

    def test_geometry_is_skipped_when_only_excludes_it(self):
        variables = {lhm_model.HEAD_VAR: fake_time_layer({2020: 1.0})}
        written = {}

        def fake_to_zarr(self, path, mode=None, consolidated=None):
            written["dataset"] = self

        with tempfile.TemporaryDirectory() as directory:
            zarr_path = Path(directory) / "out.zarr"
            with patch.object(convert_module, "gather_variables", return_value=variables), patch.object(
                xr, "open_dataset", side_effect=AssertionError("Must not read topbot.nc when geometry is excluded"),
            ), patch.object(xr.Dataset, "to_zarr", fake_to_zarr):
                convert_module.convert(Path(r"C:\fake\lhm"), zarr_path, chunk_cells=2, only={lhm_model.HEAD_VAR})
        self.assertEqual(set(written["dataset"].data_vars), {lhm_model.HEAD_VAR})

    def test_rechunk_replaces_whole_grid_chunks_of_an_existing_store(self):
        # A tiny real store written with one whole-grid chunk per layer (the slow layout); its
        # carried-over encoding must not leak into the re-tiled copy.
        big = tuple(float(v) for v in range(6))
        source_ds = xr.Dataset({"head": fake_time_layer({2000: 1.0, 2020: 2.0}, y=big, x=big)})
        source_ds["head"].encoding["chunks"] = (1, 1, 6, 6)
        # Windows may still hold a zarr file handle briefly at cleanup; that is not a test failure.
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as directory:
            source, destination = Path(directory) / "src.zarr", Path(directory) / "dst.zarr"
            source_ds.to_zarr(source, mode="w", consolidated=True)
            convert_module.rechunk(source, destination, chunk_cells=2)
            with xr.open_zarr(destination, consolidated=True) as result:
                self.assertEqual(tuple(result["head"].encoding["chunks"]), (1, 2, 2, 2))
                np.testing.assert_array_equal(result["head"].values, source_ds["head"].values)
            with self.assertRaises(SystemExit):
                convert_module.rechunk(source, source, chunk_cells=2)

    def test_no_readable_variables_raises(self):
        with patch.object(convert_module, "gather_variables", return_value={}):
            with self.assertRaises(SystemExit):
                convert_module.convert(Path(r"C:\fake\lhm"), Path(tempfile.mkdtemp()) / "out.zarr", chunk_cells=2)


if __name__ == "__main__":
    unittest.main()
