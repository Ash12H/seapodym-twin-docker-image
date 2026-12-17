# Changelog

All notable changes to this project are documented in this file. Versions are the tags of the
`seapodym-twin-process` image. The Python package inside it keeps its own version (0.1.0 in image 0.2.0).

## 0.2.0 - 2026-12-04

First published image (earlier versions were development builds, not published):
`ghcr.io/ash12h/seapodym-twin-process:0.2.0`
(digest `sha256:a7efede3c087b697cd0f39cba159ae57b6d311d35797b5a2672bb7efbd030858`).

- SEAPODYM: a fork of the SPC codebase (commit `e20e7a2` = SPC master `4fdd19a` + corrections and the options of
  the skipjack super-fishery configuration), installed from a prebuilt archive pinned by sha256. The archive is
  built by the `dist` target with ADMB 12.3 and `patches/admb-12.3-get_fp.patch`.
- Process: inputs from S3, one `seapodym -s` run, outputs and NetCDF conversion to S3, `report.json`, exit codes.
  A catch file can be given apart from the inputs (`CATCH_S3_URI`); its fisheries are checked against the parfile.
- Outputs are also copied into `/output-data` (or `EDITO_INFRA_OUTPUT`), file by file, so that a folder owned by
  another user is accepted.
- See `docs/validation.md` for the checks made on this version.
