# Outputs

What a run writes under `OUTPUT_S3_URI`, for image 0.2.0. Figures are those of the example
(`examples/edito/`, skipjack `skj`, Pacific, 2°, 2011–2099). Another configuration has another species code,
grid and period.

## Layout

```
report.json            status and summary of the run
seapodym.log           the model's screen log
parfile.xml            the parfile as run (paths rewritten by the process)
netcdf/skj_totbm.nc    total biomass                         11 MiB
netcdf/skj_Cpred.nc    catch taken (fished runs only)          5 MiB
model/                 every file written by SEAPODYM       about 350 MiB
```

In a run without fishing (F0) the model files are under `model/output_F0/` instead of `model/`.
The report lists every object with its size (`outputs`).

## NetCDF files

| | |
|---|---|
| Dimensions | `latitude` (60), `longitude` (101), `time` (1068), in that order |
| `latitude` | cell centres, degrees north, from −53.5 to 64.5, step 2 |
| `longitude` | cell centres, degrees east from 0 to 360, from 89.5 (89.5°E) to 289.5 (70.5°W), step 2 |
| `time` | one value per model step, labelled the 15th of each month, from 2011-01-15 to 2099-12-15 |
| `skj_totbm` | total biomass density of skipjack, all ages, in t/km² (equal to g/m²); float32 |
| `skj_Cpred` | catch taken by the model, all fisheries together, in tonnes per cell and per month; float32 |
| `mask` | 0 = land, 1 to 3 = number of ocean layers in the cell |
| Land | `NaN` |

The model counts each month as one step of 30 days: the dates label the months, they are not 30 days apart.

Units are not written in the files of image 0.2.0 (`units` attribute missing on the data variables). They were
checked against the model's own totals: biomass density × cell area summed over the grid gives the total
biomass of `SumDym.txt` within 0.3 %, and the catch summed over the grid gives the total catch taken of
`SumDym.txt` exactly.

```python
import xarray as xr

ds = xr.open_dataset("skj_totbm.nc")
biomass = ds["skj_totbm"].transpose("time", "latitude", "longitude")  # t/km2
```

## Model files (`model/`)

Gridded fields in DYM format (SEAPODYM's binary format), one map per month, readable with
[dymfile](https://github.com/Ash12H/dymfile) (`dymfile.dym_to_dataset`):

| File | Content |
|---|---|
| `skj_totbm.dym` | total biomass density (the NetCDF above) |
| `skj_larve.dym`, `skj_juvnl.dym`, `skj_recru.dym`, `skj_young.dym`, `skj_adult.dym` | density of each life stage: larvae, juveniles, recruits, young, adults |
| `skj_Ha_first_maturity.dym`, `skj_Ha_oldest.dym` | feeding habitat index of the first mature age and of the oldest age |
| `skj_Vtot_x.dym`, `skj_Vtot_y.dym`, `skj_speed.dym`, `skj_diffusion.dym` | movement: velocity components, speed and diffusion |
| `skj_Cobs.dym`, `skj_Cpred.dym` | catch requested (from the catch file) and catch taken, tonnes per cell and month (fished runs) |
| `skj_cohorts<YYYY>_<MM>.dym` | the state of every cohort at the last step, to restart a run |

Text files:

| File | Content |
|---|---|
| `SumDym.txt` | one line per step, totals over the grid (below) |
| `SumQArea.txt` | numbers and biomass per life stage in 5 regions fixed by the model (bounds at the top of the file), per step |
| `skj_MeanVar.txt` | mortality, temperature, speed and diffusion at each age (37 ages), per step |
| `skj_Spatial_Corr.txt` | fished runs: per fishery and step, number of fished cells and correlation between requested and taken catch |
| `skj_LF_Q_fishery.txt` | fished runs: length frequencies of the catch taken, per fishery, region and quarter |
| `skj_LF_obs.txt` | fished runs: observed length frequencies; the example has none, so it holds zeros |

For the units of the life-stage densities, the habitat indices and the movement fields, see the SEAPODYM
documentation in [seapodym-codebase](https://github.com/PacificCommunity/seapodym-codebase).

## `SumDym.txt`

Tab-separated, one header line, then one line per step.

| Column | Content | Unit |
|---|---|---|
| `date`, `tstep` | date of the step (`YYYY-M-15`) and step number | |
| `P in 10N-45N`, `P in 10S-10N`, `P in 35S-10S`, `P total` | primary production by latitude band and in total | model units |
| `F_<group>` | forage biomass of each micronekton group | model units |
| `B Larvae skj`, `B Juv skj`, `B Rec skj`, `B Young skj`, `B Adult skj`, `B Totalskj` | biomass of each life stage and in total | tonnes |
| `effort <fishery>` | for a catch-only fishery, the number of cells with a catch (unit effort per cell) | |
| `obs C_skj_<fishery>` | catch requested by the catch file | tonnes per step |
| `pred C_skj_<fishery>` | catch taken by the model | tonnes per step |
| `obs CPUE_skj_<fishery>`, `pred CPUE_skj_<fishery>` | catch per unit of effort | |

In the example the fisheries are `WCPO1`, `EPO2` and `IPV3`. When `pred C` is below `obs C`, the zone did not
hold enough fish to take the requested catch.

## `report.json`

Written when the run starts, then rewritten at the end. A final `status` means that every upload before it is
complete.

| Field | Content |
|---|---|
| `status` | `running`, then `success` or `failed` |
| `exit_code` | the container's exit code (see the README), at the end |
| `failed_step`, `error` | on failure: the step that failed and the message |
| `started_at`, `finished_at` | UTC times |
| `inputs` | the URIs, endpoint and region used |
| `versions` | process package version, SEAPODYM commit, image tag, dymfile version |
| `timings_s` | seconds spent on `download`, `model`, `convert`, `upload` |
| `input_files` | number and total size of the downloaded files |
| `parfile` | species, whether fishing is on, and each value the process changed |
| `seapodym` | the model command, its exit status, wall time and peak memory (`peak_rss_mib`) |
| `seapodym_log` | the model's full screen log |
| `netcdf` | the NetCDF files written |
| `outputs` | every uploaded object with its size |

A run killed from outside (memory or time limit of the platform) cannot rewrite its report, which then stays
`running`. Use the job status as well.
