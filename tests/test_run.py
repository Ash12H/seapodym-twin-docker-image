"""End-to-end runs of the entrypoint with a fake model and a local S3 server."""

from __future__ import annotations

import json
import os
import stat
import sys
from pathlib import Path
from typing import TYPE_CHECKING, Any

import pytest

from seapodym_twin_process import run as run_module
from seapodym_twin_process.config import load_settings

if TYPE_CHECKING:
    from mypy_boto3_s3 import S3Client

PARFILE = """<?xml version="1.0"?>
<par>
<nb_layer value="1"/>
<nb_fishery value="1"/>
<mask_fishery_sp><skj>0</skj></mask_fishery_sp>
<strdir value="/datalocal/elsewhere/"/>
<str_file_mask value="mask.txt"/>
<str_file_topo value="topo.txt"/>
<strdir_init value="init/"/>
<strdir_forage value="forage/"/>
<strfile_pp value="pp.dym"/>
<strfile_t layer0="t1.dym"/>
<strfile_u layer0="u1.dym"/>
<strfile_v layer0="v1.dym"/>
<strfile_oxy layer0="o1.dym"/>
<strdir_output value="output/"/>
<frg_name>epi</frg_name>
<sp_name>skj</sp_name>
</par>
"""
INPUTS = [
    "mask.txt",
    "topo.txt",
    "pp.dym",
    "t1.dym",
    "u1.dym",
    "v1.dym",
    "o1.dym",
    "forage/Fbiom_epi.dym",
    "init/skj_cohorts.dym",
]

# Stands in for the model: writes one monthly DYM output like an F0 run, or fails on demand.
FAKE_MODEL = """#!{python}
import os, re, sys
import numpy as np
from dymfile.writer import write_dym
par = open(sys.argv[2], encoding="latin-1").read()
out = re.search(r'<strdir_output value="([^"]*)"', par).group(1) + "output_F0/"
print("fake seapodym, parfile", sys.argv[2])
if os.environ.get("FAKE_EXIT"):
    print("Error: XPath=/a_sst_larvae does not exist")
    sys.exit(int(os.environ["FAKE_EXIT"]))
os.makedirs(out, exist_ok=True)
data = np.arange(24, dtype=np.float32).reshape(2, 3, 4)
write_dym(out + "skj_totbm.dym", data, np.array([1.0, 3.0, 5.0, 7.0]), np.array([5.0, 3.0, 1.0]),
          np.array([2011.0417, 2011.125]))
open(out + "SumDym.txt", "w").write("date\\ttotal\\n")
"""


@pytest.fixture
def case(
    s3: S3Client, s3_endpoint: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> dict[str, str]:
    """Upload a small case to S3 and return the environment of a run."""
    model = tmp_path / "fake-seapodym"
    model.write_text(FAKE_MODEL.format(python=sys.executable))
    model.chmod(model.stat().st_mode | stat.S_IEXEC)
    s3.put_object(Bucket="test-bucket", Key="cases/a/par_F0.xml", Body=PARFILE.encode())
    for name in INPUTS:
        s3.put_object(Bucket="test-bucket", Key=f"cases/a/input/{name}", Body=b"x")
    monkeypatch.delenv("FAKE_EXIT", raising=False)
    return {
        "AWS_ACCESS_KEY_ID": "testing",
        "AWS_SECRET_ACCESS_KEY": "testing",
        "AWS_ENDPOINT_URL": s3_endpoint,
        "PARFILE_S3_URI": "s3://test-bucket/cases/a/par_F0.xml",
        "INPUT_S3_URI": "s3://test-bucket/cases/a/input",
        "OUTPUT_S3_URI": "s3://test-bucket/results/a",
        "SEAPODYM_WORK_DIR": str(tmp_path / "work"),
        "SEAPODYM_BINARY": str(model),
        "SEAPODYM_COMMIT": "4fdd19a",
    }


def report(s3: S3Client) -> dict[str, Any]:
    body = s3.get_object(Bucket="test-bucket", Key="results/a/report.json")["Body"].read()
    return json.loads(body)


def keys(s3: S3Client, prefix: str) -> list[str]:
    return sorted(
        o.get("Key", "")
        for o in s3.list_objects_v2(Bucket="test-bucket", Prefix=prefix).get("Contents", [])
    )


def test_successful_run(s3: S3Client, case: dict[str, str]) -> None:
    assert run_module.run(load_settings(case)) == run_module.EXIT_OK
    assert keys(s3, "results/a/") == [
        "results/a/model/output_F0/SumDym.txt",
        "results/a/model/output_F0/skj_totbm.dym",
        "results/a/netcdf/skj_totbm.nc",
        "results/a/parfile.xml",
        "results/a/report.json",
        "results/a/seapodym.log",
    ]
    r = report(s3)
    assert r["status"] == "success"
    assert r["exit_code"] == 0
    assert r["seapodym"]["exit_status"] == 0
    assert r["seapodym"]["peak_rss_mib"] > 0
    assert r["versions"]["seapodym_commit"] == "4fdd19a"
    assert r["parfile"]["fishing"] is False
    assert r["input_files"]["count"] == len(INPUTS)
    assert "fake seapodym" in r["seapodym_log"]
    assert r["inputs"]["parfile"] == case["PARFILE_S3_URI"]
    used = s3.get_object(Bucket="test-bucket", Key="results/a/parfile.xml")["Body"].read().decode()
    assert "/datalocal/elsewhere/" not in used


def test_outputs_copied_into_a_folder_owned_by_another_user(
    s3: S3Client, case: dict[str, str], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """EDITO's /output-data is not ours: its own mode and times cannot be changed."""
    out = tmp_path / "output-data"
    out.mkdir()
    real_chmod, real_utime = os.chmod, os.utime

    def refuse_on_out(real: Any) -> Any:
        def call(path: Any, *args: Any, **kwargs: Any) -> Any:
            if Path(path) == out:
                raise PermissionError(1, "Operation not permitted", str(path))
            return real(path, *args, **kwargs)

        return call

    monkeypatch.setattr(os, "chmod", refuse_on_out(real_chmod))
    monkeypatch.setattr(os, "utime", refuse_on_out(real_utime))
    assert (
        run_module.run(load_settings({**case, "EDITO_INFRA_OUTPUT": str(out)}))
        == run_module.EXIT_OK
    )
    assert sorted(p.relative_to(out).as_posix() for p in out.rglob("*") if p.is_file()) == [
        "model/output_F0/SumDym.txt",
        "model/output_F0/skj_totbm.dym",
        "netcdf/skj_totbm.nc",
        "parfile.xml",
        "report.json",
        "seapodym.log",
    ]


def test_model_failure_uploads_log_and_report(
    s3: S3Client, case: dict[str, str], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("FAKE_EXIT", "134")
    assert run_module.run(load_settings(case)) == run_module.EXIT_MODEL
    r = report(s3)
    assert r["status"] == "failed"
    assert r["failed_step"] == "model"
    assert r["seapodym"]["exit_status"] == 134
    assert "XPath" in r["seapodym_log"]
    assert "results/a/seapodym.log" in keys(s3, "results/a/")


def test_missing_input_stops_before_the_model(s3: S3Client, case: dict[str, str]) -> None:
    s3.delete_object(Bucket="test-bucket", Key="cases/a/input/forage/Fbiom_epi.dym")
    assert run_module.run(load_settings(case)) == run_module.EXIT_PARFILE
    r = report(s3)
    assert r["failed_step"] == "parfile"
    assert "forage/Fbiom_epi.dym" in r["error"]
    assert "seapodym" not in r


def test_catch_file_with_unfished_parfile_is_refused(s3: S3Client, case: dict[str, str]) -> None:
    s3.put_object(Bucket="test-bucket", Key="cases/a/catch.txt", Body=b"1\n1\nheader\n")
    case["CATCH_S3_URI"] = "s3://test-bucket/cases/a/catch.txt"
    assert run_module.run(load_settings(case)) == run_module.EXIT_PARFILE
    r = report(s3)
    assert r["status"] == "failed"
    assert r["failed_step"] == "parfile"
    assert "CATCH_S3_URI" in r["error"]
    assert "input_files" not in r  # refused before the input prefix is downloaded
    assert "seapodym" not in r


def test_bad_environment_exits_before_any_transfer(monkeypatch: pytest.MonkeyPatch) -> None:
    for name in list(os.environ):
        if name.startswith(("AWS_", "PARFILE_", "INPUT_", "OUTPUT_", "CATCH_")):
            monkeypatch.delenv(name)
    assert run_module.main() == run_module.EXIT_CONFIG
