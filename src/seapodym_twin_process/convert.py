"""Convert the main SEAPODYM outputs from DYM to NetCDF with dymfile."""

from __future__ import annotations

from pathlib import Path

from dymfile import dym_to_dataset

# Outputs converted when present: total biomass always, predicted catch in a run with fishing.
NETCDF_FIELDS = ("totbm", "Cpred")


def convert_outputs(model_output: Path, species: str, dest: Path) -> list[Path]:
    """Write ``<species>_<field>.nc`` in ``dest`` for each field of NETCDF_FIELDS found."""
    dest.mkdir(parents=True, exist_ok=True)
    written: list[Path] = []
    for name in NETCDF_FIELDS:
        found = sorted(model_output.rglob(f"{species}_{name}.dym"))
        if not found:
            continue
        stem = f"{species}_{name}"
        ds = dym_to_dataset(found[0], name=stem)
        ds.attrs["source"] = f"SEAPODYM output {found[0].name}, converted with dymfile"
        target = dest / f"{stem}.nc"
        encoding = {var: {"zlib": True, "complevel": 4} for var in ds.data_vars}
        ds.to_netcdf(target, engine="netcdf4", encoding=encoding)  # pyright: ignore[reportUnknownMemberType]
        ds.close()
        written.append(target)
    return written
