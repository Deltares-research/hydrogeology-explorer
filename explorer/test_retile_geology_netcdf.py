"""retile_geology_netcdf: tiled copies keep the data and chosen variables, with new chunking."""

import test_support  # noqa: F401  (must come first: selects test_config.toml)
from pathlib import Path
import tempfile
import unittest

import netCDF4
import numpy as np
import xarray as xr

import retile_geology_netcdf as retile_module


class RetileTests(unittest.TestCase):
    def test_copies_selected_variables_with_tiles_holding_every_layer(self):
        rng = np.random.default_rng(0)
        x, y, layers = np.arange(7) * 100.0, np.arange(5)[::-1] * 100.0, [b"L1", b"L2", b"L3"]
        source_ds = xr.Dataset(
            {
                "top": (("layer", "y", "x"), rng.random((3, 5, 7)).astype("float32")),
                "kh": (("layer", "y", "x"), rng.random((3, 5, 7)).astype("float32")),
                "unused": (("layer", "y", "x"), np.zeros((3, 5, 7), dtype="float32")),
            },
            coords={"layer": layers, "y": y, "x": x},
            attrs={"title": "fixture"},
        )
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as directory:
            source, destination = Path(directory) / "src.nc", Path(directory) / "dst.nc"
            # Source written in the slow "row strip" layout the real REGIS file uses.
            source_ds.to_netcdf(source, encoding={name: {"chunksizes": (1, 2, 7)} for name in ["top", "kh", "unused"]})
            retile_module.retile(source, destination, ["top", "kh", "missing"], band_dim="y", tile=2)
            with netCDF4.Dataset(destination) as nc:
                self.assertEqual(set(nc.variables) - {"x", "y", "layer"}, {"top", "kh"})
                self.assertEqual(nc["top"].chunking(), [3, 2, 2], "Each tile must hold every layer.")
            with xr.open_dataset(destination) as result:
                np.testing.assert_array_equal(result["top"].values, source_ds["top"].values)
                np.testing.assert_array_equal(result["kh"].values, source_ds["kh"].values)
                np.testing.assert_array_equal(result["y"].values, y)
                self.assertEqual(result.attrs["title"], "fixture")
            self.assertFalse(destination.with_suffix(".partial.nc").exists())
            with self.assertRaises(SystemExit):
                retile_module.retile(source, source, ["top"], band_dim="y")


if __name__ == "__main__":
    unittest.main()
