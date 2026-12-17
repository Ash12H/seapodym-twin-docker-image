# /// script
# requires-python = ">=3.13"
# dependencies = [
#     "dymfile @ git+https://github.com/Ash12H/dymfile@bb2608a17adc6d1bbfd3c740fb2b9bc4c927b447",
#     "seapodym-twin-ocean @ git+https://github.com/Ash12H/seapodym-twin-ocean@83fbb3fd4d5c40cfc423e2215bb970f79fe44fb7",
#     "numpy==2.5.5",
#     "pandas==2.3.3",
#     "shapely==2.2.0",
#     "xarray==2025.12.0",
# ]
# ///
"""Build the catch files of the example scenarios for one climate model.

The catch of each zone is prescribed per year (``scenarios.json``) and spread over the cells of the zone with
seapodym-twin-ocean: each year's catch is split equally over its months, then over the cells whose young + adult
biomass of the run without fishing (F0) is above a threshold, in proportion to that biomass. Closed areas
(``closures/``) receive no catch; their share goes to the rest of the zone.

Usage::

    uv run build_scenarios.py F0_OUTPUT_DIR OUT_DIR [--scenario NAME ...]

``F0_OUTPUT_DIR`` holds ``skj_young.dym`` and ``skj_adult.dym`` of the F0 run of the same climate model
(``model/output_F0/`` under its ``OUTPUT_S3_URI``). One ``<scenario>.txt`` per scenario is written to ``OUT_DIR``;
it is the file given to the image as ``CATCH_S3_URI``.
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Any

import shapely
import xarray as xr
from dymfile import dym_to_dataset
from seapodym_twin_ocean.core import ScenarioConfig, distribute, to_samples, to_seapodym_text

HERE = Path(__file__).resolve().parent
SPECIES = "skj"
DELTA_TIME_DAYS = 30
RESOLUTION_DEG = 2


def read_json(path: Path) -> Any:
    """Read a JSON file."""
    return json.loads(path.read_text())


def f0_biomass(f0_dir: Path) -> xr.DataArray:
    """Young + adult biomass of the run without fishing, as (time, latitude, longitude)."""
    parts = [
        dym_to_dataset(f0_dir / f"{SPECIES}_{v}.dym", name="b", delta_time=DELTA_TIME_DAYS)["b"]
        for v in ("young", "adult")
    ]
    return (parts[0] + parts[1]).transpose("time", "latitude", "longitude")


def zones_of(spec: dict[str, Any], scenario: dict[str, Any]) -> list[dict[str, Any]]:
    """Zone definitions of one scenario, in the form seapodym-twin-ocean expects."""
    regions = {
        f["properties"]["name"]: f["geometry"]
        for f in read_json(HERE / "zones.geojson")["features"]
    }
    first, last = spec["years"]
    return [
        {
            "name": fishery,
            "identifier": zone["identifier"],
            "gear": zone["gear"],
            "species": SPECIES,
            "region": regions[zone["region"]],
            "threshold": spec["threshold_t_per_km2"],
            "catch": {
                "kind": "constant",
                "tonnes": zone["status_quo_tonnes_per_year"] * scenario["factor"],
                "first_year": first,
                "last_year": last,
            },
            "allocation": "biomass_weighted",
        }
        for fishery, zone in spec["zones"].items()
    ]


def closed_areas(names: list[str]) -> list[shapely.Geometry]:
    """Shapes of the closures named by a scenario."""
    return [
        shapely.geometry.shape(f["geometry"])
        for name in names
        for f in read_json(HERE / "closures" / f"{name}.geojson")["features"]
    ]


def main() -> None:
    """Write one catch file per scenario."""
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument(
        "f0_dir", type=Path, help="folder with skj_young.dym and skj_adult.dym of the F0 run"
    )
    parser.add_argument("out_dir", type=Path, help="folder for the <scenario>.txt catch files")
    parser.add_argument("--scenario", action="append", help="build only this scenario (repeatable)")
    args = parser.parse_args()

    spec = read_json(HERE / "scenarios.json")
    names = args.scenario or list(spec["scenarios"])
    biomass = f0_biomass(args.f0_dir)
    years = spec["years"][1] - spec["years"][0] + 1
    args.out_dir.mkdir(parents=True, exist_ok=True)
    for name in names:
        scenario = spec["scenarios"][name]
        config = ScenarioConfig.model_validate({"zones": zones_of(spec, scenario)})
        catch = distribute(
            biomass, config.to_zones(), closed_areas=closed_areas(scenario["closures"])
        )
        samples = to_samples(catch, resolution=RESOLUTION_DEG)
        target = args.out_dir / f"{name}.txt"
        target.write_text(to_seapodym_text(samples))
        per_year = {f: round(float(catch[f].sum()) / years, 1) for f in spec["zones"]}
        print(f"{target}: {len(samples)} samples, tonnes per year {per_year}")


if __name__ == "__main__":
    main()
