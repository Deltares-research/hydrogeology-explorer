"""Imported first by every test module: run the tests against test_config.toml.

The application reads its settings when its modules are imported, so this must happen before
any of them is imported. An explicitly set HYDROGEOLOGY_EXPLORER_CONFIG is overridden too:
tests must never pick up a developer's real data paths.
"""

import os
from pathlib import Path

os.environ["HYDROGEOLOGY_EXPLORER_CONFIG"] = str(Path(__file__).with_name("test_config.toml"))
for _name in ["GEOTOP_PATH", "GEOTOP_TILED_PATH", "REGIS_PATH", "REGIS_TILED_PATH", "GEOTOP_TNO_K_TABLE",
              "GEOTOP_K_TABLE", "CHLORIDE_PATH", "SALINITY_MEASUREMENTS_PATH", "LHM_ZARR_DIR", "LHM_DIR",
              "LHM_TOPBOT_PATH"]:
    os.environ.pop(_name, None)
