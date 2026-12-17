"""Environment contract: parsing and validation."""

from __future__ import annotations

from pathlib import Path

import pytest

from seapodym_twin_process.config import ConfigError, S3Uri, load_settings

BASE = {
    "AWS_ACCESS_KEY_ID": "key",
    "AWS_SECRET_ACCESS_KEY": "secret",
    "AWS_S3_ENDPOINT": "minio.example.org",
    "PARFILE_S3_URI": "s3://bucket-a/runs/par_F0.xml",
    "INPUT_S3_URI": "s3://bucket-a/inputs/glo",
    "OUTPUT_S3_URI": "s3://bucket-b/out/run-1/",
}


def test_valid_environment() -> None:
    s = load_settings(BASE)
    assert s.endpoint_url == "https://minio.example.org"
    assert s.parfile == S3Uri("bucket-a", "runs/par_F0.xml")
    assert s.input.prefix == "inputs/glo/"
    assert s.output.join("report.json") == S3Uri("bucket-b", "out/run-1/report.json")
    assert s.catch is None
    assert s.session_token is None
    assert s.region == "us-east-1"
    assert s.path_style is True


def test_full_endpoint_url_wins() -> None:
    s = load_settings({**BASE, "AWS_ENDPOINT_URL": "http://127.0.0.1:9000/"})
    assert s.endpoint_url == "http://127.0.0.1:9000"


def test_every_problem_is_reported_at_once() -> None:
    env = {"PARFILE_S3_URI": "bucket/par.xml", "OUTPUT_S3_URI": "s3://"}
    with pytest.raises(ConfigError) as err:
        load_settings(env)
    message = str(err.value)
    for expected in (
        "PARFILE_S3_URI must start with s3://",
        "INPUT_S3_URI is not set",
        "OUTPUT_S3_URI has no bucket name",
        "AWS_S3_ENDPOINT",
        "AWS_ACCESS_KEY_ID is not set",
        "AWS_SECRET_ACCESS_KEY is not set",
    ):
        assert expected in message


def test_parfile_must_be_a_file() -> None:
    with pytest.raises(ConfigError, match="PARFILE_S3_URI must point to a file"):
        load_settings({**BASE, "PARFILE_S3_URI": "s3://bucket-a/runs/"})


def test_edito_output_folder(tmp_path: Path) -> None:
    s = load_settings({**BASE, "EDITO_INFRA_OUTPUT": str(tmp_path)})
    assert s.local_output_dir == tmp_path


def test_credentials_stay_out_of_the_summary() -> None:
    summary = load_settings({**BASE, "AWS_SESSION_TOKEN": "tok"}).public_summary()
    assert "secret" not in str(summary)
    assert "tok" not in str(summary)
