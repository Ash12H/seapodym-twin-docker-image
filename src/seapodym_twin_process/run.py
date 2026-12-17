"""Entrypoint: one SEAPODYM simulation from S3 inputs to S3 outputs.

Steps, each with its exit code on failure:

1. read and validate the environment (2),
2. write a "running" report to the output prefix, which also proves it is writable (3),
3. download the parfile, the optional catch file and the input prefix (3),
4. rewrite the paths in a copy of the parfile and check the inputs it needs are present (4),
5. run ``seapodym -s`` (5),
6. convert the main outputs to NetCDF (6),
7. upload the outputs, the log, the parfile used and the final report (7).

After step 2 the report and whatever log exists are uploaded on every failure.
"""

from __future__ import annotations

import json
import os
import resource
import shutil
import subprocess
import sys
import time
from dataclasses import dataclass, field
from datetime import UTC, datetime
from importlib.metadata import distribution
from pathlib import Path
from typing import TYPE_CHECKING, Any

from seapodym_twin_process import __version__
from seapodym_twin_process.config import ENV_CATCH, ConfigError, Settings, load_settings
from seapodym_twin_process.convert import convert_outputs
from seapodym_twin_process.parfile import Parfile, ParfileError, catch_fisheries, prepare
from seapodym_twin_process.storage import (
    StorageError,
    client,
    download_file,
    download_prefix,
    upload_file,
)

if TYPE_CHECKING:
    from mypy_boto3_s3 import S3Client

EXIT_OK = 0
EXIT_CONFIG = 2
EXIT_STORAGE_IN = 3
EXIT_PARFILE = 4
EXIT_MODEL = 5
EXIT_CONVERT = 6
EXIT_STORAGE_OUT = 7

REPORT_NAME = "report.json"
LOG_NAME = "seapodym.log"
PARFILE_NAME = "parfile.xml"


def _now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


def _log(message: str) -> None:
    print(f"[{_now()}] {message}", flush=True)


@dataclass
class Report:
    """The JSON report written to the output prefix."""

    data: dict[str, Any] = field(default_factory=lambda: dict[str, Any]())

    def save(self, path: Path) -> Path:
        """Write the report as JSON to ``path`` and return it."""
        path.write_text(
            json.dumps(self.data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
        )
        return path


def _versions(settings: Settings) -> dict[str, str | None]:
    return {
        "seapodym_twin_process": __version__,
        "seapodym_commit": settings.seapodym_commit,
        "image_tag": settings.image_tag,
        "dymfile": _dist_version("dymfile"),
    }


def _dist_version(name: str) -> str:
    """Version of an installed distribution, with its git commit when installed from git."""
    dist = distribution(name)
    text = dist.read_text("direct_url.json")
    commit = json.loads(text).get("vcs_info", {}).get("commit_id") if text else None
    return f"{dist.version} ({commit[:7]})" if commit else dist.version


GNU_TIME = Path("/usr/bin/time")


def _run_model(binary: str, parfile: Path, cwd: Path, log_path: Path) -> dict[str, Any]:
    """Run ``binary -s parfile`` in ``cwd``; return exit status, wall time and peak memory.

    Peak memory comes from GNU time when it is installed (as in the image): the resource
    usage of Python's own children would include the interpreter's memory copied at fork.
    """
    command = [binary, "-s", str(parfile)]
    rss_file = cwd / "peak_rss_kib.txt"
    wrapped = (
        [str(GNU_TIME), "-f", "%M", "-o", str(rss_file), *command]
        if GNU_TIME.is_file()
        else command
    )
    start = time.monotonic()
    with log_path.open("wb") as log:
        proc = subprocess.run(wrapped, cwd=cwd, stdout=log, stderr=subprocess.STDOUT, check=False)  # noqa: S603
    wall = time.monotonic() - start
    peak_kib: int | None = None
    method = "gnu-time"
    if wrapped is not command and rss_file.is_file():
        lines = rss_file.read_text().split()
        peak_kib = int(lines[-1]) if lines and lines[-1].isdigit() else None
    else:
        method = "rusage-children (includes the interpreter copied at fork)"
        peak_kib = resource.getrusage(resource.RUSAGE_CHILDREN).ru_maxrss
    return {
        "command": [Path(binary).name, "-s", parfile.name],
        "exit_status": proc.returncode,
        "wall_time_s": round(wall, 2),
        "peak_rss_mib": round(peak_kib / 1024, 1) if peak_kib is not None else None,
        "peak_rss_method": method,
    }


def _publish(s3: S3Client | None, settings: Settings, staging: Path, report: Report) -> None:
    """Upload ``staging`` and the report; mirror them to the EDITO output folder if any."""
    report.data["finished_at"] = _now()
    report.save(staging / REPORT_NAME)
    if s3 is not None:
        # The report goes last, so a complete report means a complete upload.
        for path in sorted(p for p in staging.rglob("*") if p.is_file() and p.name != REPORT_NAME):
            upload_file(s3, path, settings.output.join(path.relative_to(staging).as_posix()))
        upload_file(
            s3, staging / REPORT_NAME, settings.output.join(REPORT_NAME), "application/json"
        )
    if settings.local_output_dir is not None:
        _copy_into(staging, settings.local_output_dir)


def _copy_into(src: Path, dst: Path) -> None:
    """Copy the files of ``src`` into the existing folder ``dst``, leaving ``dst`` itself untouched.

    ``shutil.copytree`` also copies the mode and times of the folder, which fails when ``dst`` belongs
    to another user: EDITO mounts ``/output-data`` and runs the container under an arbitrary uid.
    """
    for path in sorted(src.rglob("*")):
        target = dst / path.relative_to(src)
        if path.is_dir():
            target.mkdir(parents=True, exist_ok=True)
        else:
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(path, target)


def _catch_without_fishing(settings: Settings, parfile_src: Path) -> bool:
    """Tell whether a catch file is given while the parfile has no fishery switched on.

    The model would then ignore the catch file and the run would succeed without fishing.
    Checked right after the parfile download, so the input prefix is not fetched for nothing.
    """
    if settings.catch is None:
        return False
    try:
        return not Parfile.read(parfile_src).fishing
    except (ParfileError, ValueError, OSError):
        return False  # an unreadable parfile is reported by the parfile step itself


def run(settings: Settings) -> int:
    """Execute one run. Return the process exit code."""
    work = settings.work_dir
    input_dir, catch_dir, tags_dir = work / "input", work / "catch", work / "tags"
    model_dir, output_dir = work / "model", work / "output"
    staging = work / "publish"
    for d in (input_dir, tags_dir, model_dir, output_dir, staging):
        d.mkdir(parents=True, exist_ok=True)

    report = Report(
        {
            "status": "running",
            "started_at": _now(),
            "inputs": settings.public_summary(),
            "versions": _versions(settings),
        }
    )
    timings: dict[str, float] = {}
    report.data["timings_s"] = timings
    s3 = client(settings)

    # 2. Prove the output prefix is writable before downloading anything.
    try:
        upload_file(
            s3,
            report.save(work / REPORT_NAME),
            settings.output.join(REPORT_NAME),
            "application/json",
        )
    except Exception as exc:
        _log(f"ERROR cannot write to {settings.output}: {exc}")
        return EXIT_STORAGE_IN

    try:
        # 3. Download.
        t = time.monotonic()
        _log(f"downloading {settings.parfile}")
        parfile_src = work / "parfile.source.xml"
        download_file(s3, settings.parfile, parfile_src)
        if _catch_without_fishing(settings, parfile_src):
            message = (
                f"{ENV_CATCH} is set but the parfile has no fishery switched on in "
                "<mask_fishery_sp>, so the catch file would be ignored. Use a fished parfile, "
                f"or leave {ENV_CATCH} unset for a run without fishing"
            )
            raise_failed(report, s3, settings, staging, EXIT_PARFILE, "parfile", message)
            return EXIT_PARFILE
        if settings.catch is not None:
            _log(f"downloading {settings.catch}")
            catch_dir.mkdir(exist_ok=True)
            download_file(s3, settings.catch, catch_dir / Path(settings.catch.key).name)
        _log(f"downloading {settings.input}")
        n_files, n_bytes = download_prefix(s3, settings.input, input_dir)
        timings["download"] = round(time.monotonic() - t, 2)
        report.data["input_files"] = {"count": n_files, "bytes": n_bytes}
        _log(f"downloaded {n_files} input files, {n_bytes / 2**20:.1f} MiB")
    except StorageError as exc:
        raise_failed(report, s3, settings, staging, EXIT_STORAGE_IN, "download", str(exc))
        return EXIT_STORAGE_IN

    # 4. Parfile.
    try:
        parfile = Parfile.read(parfile_src)
        species = parfile.species
        fishing = parfile.fishing
        if fishing and settings.catch is not None:
            catch_path = catch_dir / Path(settings.catch.key).name
            parfile.check_catch_fisheries(catch_fisheries(catch_path))
            parfile.set_catch_file(catch_path.name)
        prepare(
            parfile,
            input_dir=input_dir,
            output_dir=output_dir,
            catch_dir=catch_dir if settings.catch is not None else None,
            tags_dir=tags_dir,
        )
        missing = [f for f in parfile.required_inputs() if not (input_dir / f).is_file()]
        if fishing:
            catch_name = parfile.catch_file()
            catch_root = catch_dir if settings.catch is not None else input_dir
            if not catch_name or not (catch_root / catch_name).is_file():
                missing.append(f"catch file {catch_name!r}")
        if missing:
            raise ParfileError("input files missing under the input prefix: " + ", ".join(missing))
        used = model_dir / PARFILE_NAME
        parfile.write(used)
        shutil.copy2(used, staging / PARFILE_NAME)
        report.data["parfile"] = {
            "species": species,
            "fishing": fishing,
            "changes": [vars(c) for c in parfile.changes],
        }
        _log(f"parfile ready: species {species}, fishing {'on' if fishing else 'off'}")
    except (ParfileError, ValueError, OSError) as exc:
        raise_failed(report, s3, settings, staging, EXIT_PARFILE, "parfile", str(exc))
        return EXIT_PARFILE

    # 5. Model.
    _log("running seapodym -s")
    log_path = staging / LOG_NAME
    try:
        result = _run_model(settings.binary, model_dir / PARFILE_NAME, model_dir, log_path)
    except OSError as exc:
        raise_failed(
            report,
            s3,
            settings,
            staging,
            EXIT_MODEL,
            "model",
            f"cannot start {settings.binary}: {exc}",
        )
        return EXIT_MODEL
    report.data["seapodym"] = result
    report.data["seapodym_log"] = log_path.read_text(encoding="utf-8", errors="replace")
    timings["model"] = result["wall_time_s"]
    _log(
        f"seapodym exit status {result['exit_status']}, {result['wall_time_s']} s, peak {result['peak_rss_mib']} MiB"
    )
    if result["exit_status"] != 0:
        raise_failed(
            report,
            s3,
            settings,
            staging,
            EXIT_MODEL,
            "model",
            f"seapodym exited with status {result['exit_status']}",
        )
        return EXIT_MODEL

    # 6. NetCDF.
    try:
        t = time.monotonic()
        # Move, not copy: a 45-year run writes about 300 MB of outputs.
        shutil.move(output_dir, staging / "model")
        written = convert_outputs(staging / "model", species, staging / "netcdf")
        timings["convert"] = round(time.monotonic() - t, 2)
        report.data["netcdf"] = [p.name for p in written]
    except Exception as exc:
        raise_failed(
            report,
            s3,
            settings,
            staging,
            EXIT_CONVERT,
            "convert",
            f"NetCDF conversion failed: {exc}",
        )
        return EXIT_CONVERT

    # 7. Upload.
    report.data["outputs"] = [
        {"name": p.relative_to(staging).as_posix(), "bytes": p.stat().st_size}
        for p in sorted(staging.rglob("*"))
        if p.is_file() and p.name != REPORT_NAME
    ]
    report.data["status"] = "success"
    report.data["exit_code"] = EXIT_OK
    try:
        t = time.monotonic()
        timings["upload"] = 0.0
        _publish(s3, settings, staging, report)
        timings["upload"] = round(time.monotonic() - t, 2)
        # Rewrite the report with the upload time; outputs are already in place.
        upload_file(
            s3,
            report.save(staging / REPORT_NAME),
            settings.output.join(REPORT_NAME),
            "application/json",
        )
    except Exception as exc:
        _log(f"ERROR upload failed: {exc}")
        return EXIT_STORAGE_OUT
    _log(f"done: outputs in {settings.output}")
    return EXIT_OK


def raise_failed(
    report: Report,
    s3: S3Client,
    settings: Settings,
    staging: Path,
    code: int,
    step: str,
    message: str,
) -> None:
    """Record a failure in the report and upload whatever exists. Never raises."""
    _log(f"ERROR [{step}] {message}")
    report.data.update(
        {"status": "failed", "failed_step": step, "error": message, "exit_code": code}
    )
    try:
        _publish(s3, settings, staging, report)
    except Exception as exc:
        _log(f"ERROR could not upload the failure report: {exc}")


def main() -> int:
    """Command-line entrypoint (``seapodym-process``)."""
    try:
        settings = load_settings(os.environ)
    except ConfigError as exc:
        _log(f"ERROR {exc}")
        return EXIT_CONFIG
    _log(f"seapodym-twin-process {__version__}, output {settings.output}")
    return run(settings)


if __name__ == "__main__":
    sys.exit(main())
