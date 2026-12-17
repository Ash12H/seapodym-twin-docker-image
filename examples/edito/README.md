# Example: Pacific skipjack under climate change and fishing scenarios

Configuration `po-skj-2x30d`: skipjack tuna (*Katsuwonus pelamis*) in the Pacific Ocean, 2° grid, 30-day time step,
projected from January 2011 to December 2099 under 4 CMIP5 Earth system models (scenario RCP8.5, high emissions).
The model parameters come from a fit over 1979–2010 with three groups of fisheries ("super-fisheries"), one per
zone. Every projection restarts from the state of the population at the end of 2010.

One simulation = one climate model + one fishing scenario = one run of the image
`ghcr.io/ash12h/seapodym-twin-process:0.2.0`. A run takes about 2 minutes and needs 1 CPU, 2 GiB of memory and
2 GiB of disk.

[`catalogue.json`](catalogue.json) holds everything below in machine-readable form (choices with labels, variable
templates, resources, outputs with units), for an interface that lets users pick and launch a run.

## Choices

**Climate model** (CMIP5, RCP8.5): `gfdl` (NOAA Geophysical Fluid Dynamics Laboratory), `ipsl` (Institut
Pierre-Simon Laplace), `miroc` (University of Tokyo, NIES and JAMSTEC), `mpi` (Max Planck Institute for
Meteorology).

**Fishing scenario**:

| Name | Meaning |
|---|---|
| `F0` | no fishing |
| `sq` | status quo: the mean 2006–2010 annual catch of each zone, every year |
| `sq-x0.5` | half the status quo |
| `sq-x1.5` | status quo + 50 % |
| `sq-mpa` | status quo with a test marine protected area closed; its catch is taken elsewhere in the zone |

**Zones** ([`zones.geojson`](zones.geojson)) and their status quo:

| Fishery | Zone | Status quo (t/year) |
|---|---|---|
| `WCPO1` | Western and Central Pacific Ocean | 1,187,528 |
| `EPO2` | Eastern Pacific Ocean | 236,394 |
| `IPV3` | Indo-Pacific Warm Pool | 454,078 |

The test protected area is in [`closures/mpa-test.geojson`](closures/mpa-test.geojson) (central-eastern Pacific,
roughly 10°N–15°S, 150°W–120°W); scenarios name a closure by its file name (`mpa-test`).
[`scenarios.json`](scenarios.json) is the definition used to build the catch files (see the last section).

`zones.geojson` and `closures/` are the inputs of `build_scenarios.py`. Their longitudes run from −180 to 180 and
the WCPO polygon crosses the 180° meridian, which seapodym-twin-ocean handles but a web map does not.
For a map, use [`zones-map.geojson`](zones-map.geojson): the same zones and closure, with WCPO split at 180°.

## Data on EDITO

The inputs are in the EDITO project bucket `project-seapodym`, which is not public, under `seapodym-twin/`.
To get access, open an issue on this repository.

```
seapodym-twin/
  inputs/po-skj-2x30d/rcp85-<model>/                     forcing, forage, mask, topography, initial states init/skj/{F0,F}/
  parfiles/po-skj-2x30d/F0.xml                           parfile without fishing
  parfiles/po-skj-2x30d/F.xml                            parfile with the 3 fisheries, catch given by a catch file
  scenarios/po-skj-2x30d/rcp85-<model>/<scenario>.txt    catch file of each scenario
  scenarios/po-skj-2x30d/{scenarios.json,zones.geojson,closures/}
  MANIFEST.sha256                                        sha256 of every file, including the reference outputs
```

The outputs of the 20 reference runs exist (`MANIFEST.sha256` lists them under `outputs/`) but are not on EDITO
yet. The inputs of one climate model are 522 MiB: temperature, currents, oxygen, primary production and euphotic depth
from the Earth system model, micronekton (forage) biomass of 6 functional groups, and the initial states.
Catch files are 58–72 MiB.

## Running a simulation

With `<m>` the climate model, `<s>` the scenario and `B=s3://project-seapodym/seapodym-twin`:

| Variable | Value |
|---|---|
| `PARFILE_S3_URI` | `B/parfiles/po-skj-2x30d/F0.xml` for `F0`, `B/parfiles/po-skj-2x30d/F.xml` otherwise |
| `INPUT_S3_URI` | `B/inputs/po-skj-2x30d/rcp85-<m>` |
| `CATCH_S3_URI` | `B/scenarios/po-skj-2x30d/rcp85-<m>/<s>.txt`; not set for `F0` |
| `OUTPUT_S3_URI` | a new, empty prefix in a bucket you can write to, one per run |

[`run-F0-gfdl.env.example`](run-F0-gfdl.env.example) and [`run-sq-gfdl.env.example`](run-sq-gfdl.env.example)
are two complete examples; replace `<your-bucket>` and `<run-id>` in `OUTPUT_S3_URI`. On EDITO the platform adds the S3
credentials. Elsewhere, add them in a second env file (see the main [README](../../README.md#environment-variables)):

```bash
docker run --rm --env-file s3.env --env-file run-sq-gfdl.env ghcr.io/ash12h/seapodym-twin-process:0.2.0
```

## Results

Under `OUTPUT_S3_URI` (every file is described in [`docs/outputs.md`](../../docs/outputs.md)):

- `report.json`: status, exit code, run time, versions, list of outputs;
- `netcdf/skj_totbm.nc`: total biomass in t/km², one map per month, on the 2° grid;
- `netcdf/skj_Cpred.nc`: catch taken by the model in tonnes per cell and month, for the fished scenarios;
- `model/SumDym.txt` (`model/output_F0/SumDym.txt` for `F0`): monthly totals, among them the biomass of each life
  stage in tonnes, and for each fishery the catch requested (`obs C_skj_<fishery>`) and the catch taken
  (`pred C_skj_<fishery>`), in tonnes.

The model cannot take more fish than there is: where the biomass of a zone is low, the catch taken is lower than
the catch requested. Compare the two columns of `SumDym.txt` before reading a scenario as "the requested catch
was taken".

## How the catch files were made

[`build_scenarios.py`](build_scenarios.py) makes the catch files of one climate model from the outputs of its `F0`
run, with [seapodym-twin-ocean](https://github.com/Ash12H/seapodym-twin-ocean). For each zone and year, the catch
is split equally over the months, then over the cells of the zone whose young + adult biomass in `F0` is above
0.04 t/km², in proportion to that biomass. Cells of a closed area get no catch, and their share goes to the other
cells of the zone. The script and its locked dependencies (`build_scenarios.py.lock`) reproduce the files on
EDITO byte for byte. With a local copy of the outputs of the `F0` run:

```bash
uv run --script build_scenarios.py path/to/F0/model/output_F0 catch/rcp85-gfdl
```

A new scenario is a new entry in `scenarios.json` (a factor on the status quo and a list of closures), then a new
run of the script, and a new entry in `catalogue.json`.
