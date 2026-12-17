# Validation

What was checked on image 0.2.0, and the figures measured. Outputs are compared byte for byte (SHA-256 or a
file comparison), never with a tolerance.

## SEAPODYM binary

- Source: a fork of the SPC codebase, commit `e20e7a2` = SPC master `4fdd19a` + 32 commits (corrections and the
  options of the skipjack super-fishery configuration: `redistribute_no_effort_catch`, `hs_predator_night_mode`).
- Compiler and libraries: Ubuntu 26.04 from a dated snapshot, g++ 15.2.0, libxml2 2.15.2, ADMB 12.3.
- The fork is written for ADMB 13.2 in 4 call sites (`gradient_structure::get()->get_fp()`).
  `patches/admb-12.3-get_fp.patch` restores the ADMB 12.3 form, which is the code of SPC master `4fdd19a`.
  It changes the build only.
- ADMB 13.x does not compile SPC master. ADMB 12.3 must be built with `SHELL=/bin/bash`: under `dash` its makefile
  silently produces incomplete libraries, so the Dockerfile checks the object count.
- Two separate compilations of `e20e7a2` give byte-identical binaries, so the archive installed in the image
  holds the binary that was validated below.
- The binary is linked statically to ADMB and needs only libstdc++, libxml2 (.so.16), libz, libm and libc.
  It must run on the base it was built on, hence one Dockerfile for the archive and the image.
- `check-habitat` (test target) runs the SPC habitat example and compares it with its reference output.

## Model outputs

| Check | Result |
|---|---|
| Native build (ADMB 12.3 + patch) against the configuration's reference runs, historical 1979–2010 (384 steps), with and without fishing | every output file byte-identical, although the reference binary was built with ADMB 13.2 |
| Same runs through the image and a local S3 server (MinIO), environment variables only | 21/21 files of the fished run and 16/16 of the unfished run byte-identical |
| Projections 2011–2099 without fishing, 4 climate models (CMIP5 RCP8.5), through the image | 16/16 files byte-identical to the configuration's reference projections, for each model |
| 16 fished projections 2011–2099 (4 models × 4 scenarios of [`examples/edito/`](../examples/edito/README.md)) | all exit 0. No earlier reference exists for these runs; their catch files are rebuilt byte for byte by `build_scenarios.py` |
| Size-frequency likelihood switched off (`frq_likelihood` = 0), so that no size data are needed | DYM outputs and `SumDym.txt` byte-identical to the run with it on |

## EDITO conditions (imitated locally)

These checks ran on a local machine, not on EDITO. A run on EDITO itself is still to be made; it will be recorded
here. The local run imitated what EDITO does: environment variables only, an arbitrary user id, a mounted
`/output-data` owned by another user, 1 CPU, and a memory limit of 8 GiB (the run needs less than 1 GiB, see below).

- This found a bug: `shutil.copytree` also sets the mode and times of the destination folder, which a folder
  owned by another user refuses. The run ended with exit 7 although every file had been copied and uploaded,
  and EDITO would have retried it. The copy now goes file by file and leaves the folder itself untouched
  (test `test_outputs_copied_into_a_folder_owned_by_another_user`).
- After the fix: exit 0, the outputs in `/output-data`, and the outputs on S3 byte-identical to the reference
  (16/16).

## Failure paths

Checked through the image and a local S3 server during development, except the catch-only case, which the unit
tests check. The unit tests run every case but the wrong key on each change.

| Case | Exit | What reaches `OUTPUT_S3_URI` |
|---|---|---|
| parfile in an older format rejected by the model | 5 | `report.json` with the error from the model log, `seapodym.log`, `parfile.xml` |
| parfile names a missing input file | 4 | `report.json` naming the missing file; the model is not started |
| catch file whose fisheries are not catch-only in the parfile | 4 | `report.json` with the reason; the model is not started |
| `INPUT_S3_URI` missing | 2 | nothing; the list of problems is in the container log |
| wrong secret key | 3 | nothing (the output prefix is not writable); the S3 error is in the log |

The catch-only check exists because the other case fails silently: a fishery left as an effort fishery lands
catchability × unit effort × biomass instead of the prescribed catch, and an unknown fishery is ignored,
both with exit 0.

The unit tests (`uv run pytest`) use a local S3 server (moto) and a fake model.

## Measured resources

Pacific skipjack, 2°, 30 days, 2011–2099 (1068 steps), on one core of a workstation processor at 3.8 GHz.
A slower processor takes proportionally longer.

| Run | Model time | Total time | Model peak memory | Inputs | Outputs |
|---|---|---|---|---|---|
| without fishing | 92–93 s | 96–98 s | 32 MiB | 522 MiB | 312 MiB |
| fished (catch file of 58–72 MiB) | 105–114 s | 110–120 s | 656–808 MiB | 522 MiB + catch file | 366–367 MiB |

SEAPODYM keeps every catch record in memory, so the peak of a fished run grows with the size of the catch file.
1 CPU and 2 GiB of memory are enough for these runs: the fished run with the highest peak (MPI, `sq`, 808 MiB)
was run again through the image with a limit of 1 CPU and 2 GiB without swap. It ended with exit 0 in 123 s, and
its 23 model and NetCDF files are byte-identical to the run with 8 GiB. Inputs and outputs together take about
1 GiB of working disk.

## Notes on parfiles

- SEAPODYM does not expand `$` or environment variables. `strdir` is a plain prefix of every input file name;
  `strdir_fisheries`, `strdir_tags` and `strdir_output` are used as given, relative to the working directory.
- The model writes `newparfile.xml` and ADMB scratch files in its working directory, which must be writable.
- In simulation mode with `frq_likelihood` = 0 and `tag_likelihood` = 0, a fished run reads only the catch file
  among the fisheries files, and a run without fishing reads none.
