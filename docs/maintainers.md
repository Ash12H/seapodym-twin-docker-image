# For maintainers

How the image is built, what the process does to a parfile, how to run another configuration, and how to
develop this repository. Users of the image only need the [README](../README.md).

## What the image holds

- Ubuntu 26.04, with packages from a dated Ubuntu snapshot.
- A prebuilt SEAPODYM binary (`seapodym`), with the SEAPODYM and ADMB licences and a `BUILD-INFO.txt`
  (commit, ADMB version, compiler, patch) in `/opt/seapodym/share/`.
- CPython 3.13 and the locked environment of this package (`uv.lock`), which does the S3 transfers, the parfile
  rewrite, the checks and the NetCDF conversion. It runs by default (`seapodym-process`). The model can still be
  called directly: `docker run <image> seapodym -h`.
- User 10001, working directory `/work`, writable by any user id (EDITO runs containers under an arbitrary one).

## The SEAPODYM binary

The model is a fork of the [SPC codebase](https://github.com/PacificCommunity/seapodym-codebase): SPC master
`4fdd19a` plus corrections and the options used by the skipjack super-fishery configuration (`SEAPODYM_COMMIT`
in the `Dockerfile`). Its source is not public, so the image does not compile it. It installs an archive of the
binary (`SEAPODYM_DIST`) whose sha256 is pinned in the `Dockerfile` (`SEAPODYM_DIST_SHA256`): every image ships
the binary that was validated.

The archive is made once per SEAPODYM version by the `dist` target of the same `Dockerfile`, from a clone of the
source, with ADMB 12.3 and `patches/admb-12.3-get_fp.patch`. The patch restores the ADMB 12.3 form of 4 calls
written for ADMB 13.2; it changes the build only. The compilation is reproducible (two builds give identical
binaries). Details in [`validation.md`](validation.md).

### A new SEAPODYM version

With access to the source:

```bash
docker build --build-context seapodym-git=/path/to/seapodym-clone/.git --target dist --output type=local,dest=dist .
sha256sum dist/*.tar.gz      # then set SEAPODYM_COMMIT, SEAPODYM_DIST and SEAPODYM_DIST_SHA256 in the Dockerfile
```

Without `--build-context`, the commit is fetched from `--build-arg SEAPODYM_REPO=<git URL>`. Either way the
checked-out commit is verified. Then rebuild the image and compare the new binary's outputs with reference runs
before using it.

### Building the image

The archive is not stored in this repository. Put it in `dist/`, then:

```bash
docker build --build-context seapodym-dist=dist --build-arg IMAGE_TAG=<version> -t seapodym-twin-process:<version> .
docker build --build-context seapodym-dist=dist --target test -t seapodym-twin-process:test .
docker run --rm seapodym-twin-process:test check-habitat      # SPC habitat example against its reference output
```

The build stops if the archive is missing, if its sha256 differs from `SEAPODYM_DIST_SHA256`, or if its
`BUILD-INFO.txt` does not name `SEAPODYM_COMMIT`. The `justfile` has these commands
(`just seapodym-dist <clone>`, `just image-test`, `just image`).

## What the process does to the parfile

The parfile is taken whole. In a copy, the process rewrites:

- `strdir`, `strdir_output`, `strdir_fisheries` and `strdir_tags`, so that they point to local folders;
- the first catch file of the species, when `CATCH_S3_URI` is given and the parfile has fishing on.

It changes nothing else: comments, line endings and parameters are kept byte for byte. Every change is listed
in `report.json` (`parfile.changes`).

Before running, it checks that every file the parfile names is under the input prefix: mask, topography,
forcing, forage, initial state, and the catch file when fishing is on.

## Another configuration

Any SEAPODYM simulation configuration can run, as long as:

- the parfile names its input files relative to `strdir`, and `INPUT_S3_URI` holds them with that layout.
  SEAPODYM does not expand `$` or environment variables: `strdir` is a plain prefix of every file name;
- the run is a simulation (`seapodym -s`): no parameter optimisation;
- with a catch file from `CATCH_S3_URI`, each of its fisheries (gear code + fishery number, for example `WCPO1`)
  is in `list_fishery_name`, switched on in `mask_fishery_sp` and declared catch-only in `mask_fishery_no_effort`.
  Catch files of scenarios give a unit effort with each catch: an effort fishery would take
  catchability × 1 × biomass instead of the prescribed catch, and an unknown fishery would be ignored, both
  silently. The process refuses such a parfile (exit 4);
- `frq_likelihood` and `tag_likelihood` are 0, so that no length-frequency or tagging data are needed.

The model can also be run directly with mounted folders. The parfile's paths are then read inside the container,
so mount them at the same path:

```bash
docker run --rm --user "$(id -u):$(id -g)" -v /path/to/inputs:/path/to/inputs:ro \
  -v "$PWD":"$PWD" -w "$PWD" ghcr.io/ash12h/seapodym-twin-process:0.2.0 seapodym -s par_F0.xml
```

## Development

```bash
uv sync --all-extras        # environment with the dev tools
uv run pytest               # tests, with a local S3 server (moto) and a fake model
uv run ruff check . && uv run ruff format --check . && uv run pyright
```

`scripts/dym_subset.py` cuts a DYM file to a range of years, byte for byte, to make small test inputs.
The names of the environment variables are defined in one place, `src/seapodym_twin_process/config.py`.

## Releasing a version

1. Update `CHANGELOG.md` and the Versions table of the README.
2. Build with `--build-arg IMAGE_TAG=<version>` and run the checks above.
3. Push the image to `ghcr.io/ash12h/seapodym-twin-process:<version>` and record its digest.
4. Tag the commit `v<version>`.
