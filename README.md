# seapodym-twin-docker-image

A Docker image that runs one simulation of the fish population model SEAPODYM on the
[EDITO](https://help.edito.eu/) platform (European Digital Twin of the Ocean), reading its inputs from S3
and writing its results to S3.

```
S3 inputs -> seapodym-twin-process container (one simulation, about 2 minutes) -> S3 outputs (maps, time series, report)
```

## What it is

**SEAPODYM** (Spatial Ecosystem And POpulation DYnamics Model) simulates where tuna live and how many there are,
month by month and by age, from ocean temperature, currents, oxygen, the biomass of their prey (micronekton) and
fishing. Its code is published by the Pacific Community (SPC) in
[seapodym-codebase](https://github.com/PacificCommunity/seapodym-codebase). The image ships a compiled fork of that
code (SPC master plus the options of the skipjack configuration of the example), whose source is not public.

**This image** packages SEAPODYM for EDITO: one run of the container is one simulation. Everything is set with
environment variables. The container downloads the inputs, runs the model, converts the main maps to NetCDF and
uploads the results with a JSON report. It has no web API and no state between runs.

**The example** in [`examples/edito/`](examples/edito/README.md): skipjack tuna in the Pacific, projected from
2011 to 2099 under 4 climate models, with 5 fishing scenarios, so 20 possible runs. Its inputs are on EDITO
(access on request), and [`catalogue.json`](examples/edito/catalogue.json) lists its runs in machine-readable form
for an interface.

**Names.** `seapodym-twin` is the project that brings SEAPODYM to EDITO.

| Thing | Name |
|---|---|
| this repository | `seapodym-twin-docker-image` |
| the image | `ghcr.io/ash12h/seapodym-twin-process` |
| the command the image runs by default | `seapodym-process` (Python package `seapodym_twin_process`) |
| the model binary inside it | `seapodym` |
| "SEAPODYM-Fish" (package description, image label) | the fish population part of SEAPODYM, which this image runs |

**Terms used below**

| Term | Meaning |
|---|---|
| parfile | the XML file that configures a SEAPODYM run: parameters, input file names, period |
| DYM | SEAPODYM's binary format for gridded fields (maps over time); read in Python with [dymfile](https://github.com/Ash12H/dymfile) |
| forcing | the ocean fields that drive the model (temperature, currents, oxygen, primary production) |
| forage | the biomass of the prey of tuna (micronekton), also an input |
| catch file | a text file that prescribes the catch of each fishery per month and per grid cell |
| F0 | a run without fishing |

## Status

| | |
|---|---|
| Image | `0.2.0`, public: `ghcr.io/ash12h/seapodym-twin-process:0.2.0` |
| Checked | outputs byte-identical to every reference run that exists (historical runs, projections without fishing), through S3, and in a local run that imitates EDITO. See [`docs/validation.md`](docs/validation.md) |
| On EDITO | the inputs of the example are on EDITO. **A first run on EDITO itself is still to be made**; it will be recorded in `docs/validation.md` |
| EDITO process catalogue | not registered yet |
| Maintenance | the image is published under a personal GitHub account (`ash12h`). A new SEAPODYM version can only be built by people with access to the fork's source |

## Quick start

### On EDITO

1. **Access to the inputs.** The example inputs are in the EDITO project bucket `project-seapodym`, which is not
   public. Ask for access to the project by opening an issue on this repository.
2. **Start a run.** Until the image is in the EDITO process catalogue, start it with the datalab service that runs
   a given image (Generic). Use the image `ghcr.io/ash12h/seapodym-twin-process:0.2.0` (never `latest`), the
   variables of one of the files [`examples/edito/*.env.example`](examples/edito/), and 1 CPU, 2 GiB of memory
   and 2 GiB of disk. According to the EDITO documentation, the platform sets the S3 variables itself
   (`AWS_ACCESS_KEY_ID`, `AWS_SECRET_ACCESS_KEY`, `AWS_SESSION_TOKEN`, `AWS_S3_ENDPOINT`, `AWS_DEFAULT_REGION`).
   The exact screens will be documented after the first run on EDITO.
3. **Follow it.** The run takes about 2 minutes. `report.json` appears under `OUTPUT_S3_URI` when the run starts,
   with `"status": "running"`, and is rewritten at the end with `"success"` or `"failed"`. Use the job status
   as well: a run killed by the platform (memory or time limit) cannot rewrite its report.
4. **Read the results** under `OUTPUT_S3_URI` (see [Outputs](#outputs)). The image also copies them into
   `/output-data` when that folder exists. According to the EDITO documentation, a registered process gets that
   folder and EDITO copies it to the user's personal bucket at the end; this was not checked yet.

### Anywhere else

Any machine with Docker and an S3 server (for example MinIO):

```bash
docker run --rm --env-file s3.env --env-file run.env ghcr.io/ash12h/seapodym-twin-process:0.2.0
```

`s3.env` holds the credentials and the endpoint, `run.env` the `*_S3_URI` variables. Keep both out of git.

## Environment variables

| Variable | Required | Meaning |
|---|---|---|
| `PARFILE_S3_URI` | yes | the parfile, e.g. `s3://bucket/parfiles/F0.xml` |
| `INPUT_S3_URI` | yes | prefix holding the forcing, forage, initial state, mask and topography, laid out as the parfile expects |
| `CATCH_S3_URI` | no | a catch file. Only with a parfile that has fishing on; refused otherwise (exit 4) |
| `OUTPUT_S3_URI` | yes | prefix where the run writes its results. Use a new, empty prefix for each run: files with the same names are overwritten and nothing is deleted |
| `AWS_ACCESS_KEY_ID`, `AWS_SECRET_ACCESS_KEY` | yes | S3 credentials (set by EDITO) |
| `AWS_SESSION_TOKEN` | no | temporary credentials token (set by EDITO) |
| `AWS_S3_ENDPOINT` or `AWS_ENDPOINT_URL` | one of them | S3 endpoint: host only (`https://` is added) or full URL. The URL wins if both are set |
| `AWS_DEFAULT_REGION` | no | S3 region (default `us-east-1`) |
| `AWS_PATH_STYLE_ACCESS` | no | path-style addressing, default `true` |
| `EDITO_INFRA_OUTPUT` | no | local folder that also receives a copy of the results. Without it, `/output-data` is used when it exists |

Use full `s3://bucket/prefix` URIs. The credentials must allow reading the inputs and writing to `OUTPUT_S3_URI`.
This is the contract of image 0.2.0. A later version may change it; changes are recorded in the CHANGELOG.

## Exit codes and retries

| Code | Meaning | `report.json` | Retry? |
|---|---|---|---|
| 0 | success | yes | |
| 2 | a variable is missing or wrong; nothing was transferred | no, the problems are in the container log | no, fix the variables |
| 3 | the output prefix is not writable, or an input could not be downloaded | yes, if the prefix is writable | yes, if the cause is the network or expired credentials |
| 4 | the parfile or the inputs do not fit together (missing file, catch file without fishing, unknown fishery) | yes | no, fix the inputs |
| 5 | the model stopped with an error | yes | no, the model log in the report says why |
| 6 | the NetCDF conversion failed | yes | no, report it |
| 7 | the upload of the results failed | partly | yes |

According to the EDITO documentation, a failed process job is retried automatically (up to 4 times), which is
useless for codes 2, 4, 5 and 6.

## Outputs

Under `OUTPUT_S3_URI`:

| Object | Content |
|---|---|
| `report.json` | status, exit code, inputs, versions, run time, peak memory, list of outputs, model log |
| `netcdf/skj_totbm.nc` | total biomass, t/km², per month on the model grid |
| `netcdf/skj_Cpred.nc` | catch taken by the model, tonnes per cell and month (fished runs only) |
| `model/` | every file SEAPODYM wrote: maps in DYM format, the final state, text time series (`SumDym.txt`). Under `model/output_F0/` for a run without fishing |
| `seapodym.log`, `parfile.xml` | the model's screen log and the parfile as run |

[`docs/outputs.md`](docs/outputs.md) describes every file: grid, time axis, units, columns of `SumDym.txt`
and fields of `report.json`.

## Limits

- The example is a set of climate projections (CMIP5, scenario RCP8.5, 2011–2099), not a forecast.
- Its fishing scenarios are illustrative: a constant annual catch per zone, and one test protected area.
- The checks show that the image reproduces the reference runs. They do not assess the scientific quality of the
  projections, which is the modelling team's responsibility.
- The model cannot take more fish than there is: compare requested and taken catch before reading a scenario
  (see [`examples/edito/`](examples/edito/README.md#results)).
- The NetCDF files of image 0.2.0 carry no `units` attribute and have the dimensions (latitude, longitude, time).
  A later version may follow the CF conventions; check the image version you use.

## Versions

| Image | SEAPODYM | Digest |
|---|---|---|
| `0.2.0` | fork of the SPC codebase, commit `e20e7a2` | `sha256:a7efede3c087b697cd0f39cba159ae57b6d311d35797b5a2672bb7efbd030858` |

Always run a fixed version. Changes are in [`CHANGELOG.md`](CHANGELOG.md).

## Documentation

- [`examples/edito/`](examples/edito/README.md): the example, its choices, and
  [`catalogue.json`](examples/edito/catalogue.json), its runs in machine-readable form.
- [`docs/outputs.md`](docs/outputs.md): what each output file contains.
- [`docs/validation.md`](docs/validation.md): what was checked, and the resources measured.
- [`docs/maintainers.md`](docs/maintainers.md): how the image is built, what the process changes in the parfile,
  how to use another configuration, development.

## Questions and problems

Open an issue on this repository.

## Licences

- This repository (the Dockerfile and the Python process): Apache-2.0, see [`LICENSE`](LICENSE).
- SEAPODYM: BSD-3-Clause, © Pacific Community (SPC), Collecte Localisation Satellites and the University of
  Hawaii. The image ships the compiled model with its licence in `/opt/seapodym/share/LICENSE.md`. The source of
  the fork used here is not public; BSD-3-Clause allows distributing the binary with its licence.
- ADMB (the library SEAPODYM is built with): BSD-3-Clause, in `/opt/seapodym/share/ADMB-LICENSE.txt`.
- The Python packages in the image keep their own licences.
- The image label `org.opencontainers.image.licenses` of 0.2.0 names only BSD-3-Clause; this list is the
  complete one.
