"""Environment contract of the process.

Every environment variable the process reads is named in this module, and only here.
The final names will be agreed with the interface developers, so change them here.
"""

from __future__ import annotations

import os
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path

# --- Variable names -------------------------------------------------------
# S3 credentials and endpoint, as EDITO sets them in its services and processes.
ENV_ACCESS_KEY = "AWS_ACCESS_KEY_ID"
ENV_SECRET_KEY = "AWS_SECRET_ACCESS_KEY"
ENV_SESSION_TOKEN = "AWS_SESSION_TOKEN"  # optional
ENV_ENDPOINT_HOST = "AWS_S3_ENDPOINT"  # host only, e.g. minio.example.org
ENV_ENDPOINT_URL = "AWS_ENDPOINT_URL"  # full URL, e.g. https://minio.example.org
ENV_REGION = "AWS_DEFAULT_REGION"
ENV_PATH_STYLE = "AWS_PATH_STYLE_ACCESS"  # optional, "true" or "false"
# What to run.
ENV_PARFILE = "PARFILE_S3_URI"
ENV_INPUT = "INPUT_S3_URI"
ENV_CATCH = "CATCH_S3_URI"  # optional
ENV_OUTPUT = "OUTPUT_S3_URI"
# Optional local copy of the outputs: EDITO copies this folder to the user's bucket.
ENV_EDITO_OUTPUT = "EDITO_INFRA_OUTPUT"
EDITO_DEFAULT_OUTPUT_DIR = Path("/output-data")
# Optional tuning, mainly for tests.
ENV_WORK_DIR = "SEAPODYM_WORK_DIR"
ENV_BINARY = "SEAPODYM_BINARY"
# Versions baked into the image at build time (reported, never required).
ENV_SEAPODYM_COMMIT = "SEAPODYM_COMMIT"
ENV_IMAGE_TAG = "IMAGE_TAG"

DEFAULT_REGION = "us-east-1"
DEFAULT_WORK_DIR = Path("/work/run")
DEFAULT_BINARY = "seapodym"


class ConfigError(ValueError):
    """The environment does not describe a valid run. The message lists every problem."""


@dataclass(frozen=True)
class S3Uri:
    """An ``s3://bucket/key`` address."""

    bucket: str
    key: str

    @classmethod
    def parse(cls, value: str) -> S3Uri:
        """Parse ``s3://bucket/key``; raise ``ValueError`` with a readable reason."""
        if not value.startswith("s3://"):
            raise ValueError(f"must start with s3:// (got {value!r})")
        rest = value[len("s3://") :]
        bucket, _, key = rest.partition("/")
        if not bucket:
            raise ValueError(f"has no bucket name (got {value!r})")
        return cls(bucket=bucket, key=key)

    @property
    def prefix(self) -> str:
        """The key as a folder prefix: empty, or ending with ``/``."""
        return self.key if not self.key or self.key.endswith("/") else self.key + "/"

    def join(self, name: str) -> S3Uri:
        """Return the address of ``name`` under this prefix."""
        return S3Uri(self.bucket, self.prefix + name)

    def __str__(self) -> str:
        """Return the address as ``s3://bucket/key``."""
        return f"s3://{self.bucket}/{self.key}"


@dataclass(frozen=True)
class Settings:
    """Everything a run needs, read from the environment and validated."""

    parfile: S3Uri
    input: S3Uri
    catch: S3Uri | None
    output: S3Uri
    endpoint_url: str
    region: str
    access_key: str
    secret_key: str
    session_token: str | None
    path_style: bool
    work_dir: Path
    binary: str
    local_output_dir: Path | None
    seapodym_commit: str | None
    image_tag: str | None

    def public_summary(self) -> dict[str, str | None]:
        """Addresses and versions for the report. Never includes credentials."""
        return {
            "parfile": str(self.parfile),
            "input": str(self.input),
            "catch": str(self.catch) if self.catch else None,
            "output": str(self.output),
            "endpoint": self.endpoint_url,
            "region": self.region,
        }


def _endpoint(env: Mapping[str, str], errors: list[str]) -> str:
    url = env.get(ENV_ENDPOINT_URL, "").strip()
    host = env.get(ENV_ENDPOINT_HOST, "").strip()
    if url:
        if not url.startswith(("http://", "https://")):
            errors.append(
                f"{ENV_ENDPOINT_URL} must be a full URL starting with http:// or https://"
            )
        return url.rstrip("/")
    if host:
        if host.startswith(("http://", "https://")):
            return host.rstrip("/")
        return "https://" + host.rstrip("/")
    errors.append(f"set {ENV_ENDPOINT_HOST} (host only) or {ENV_ENDPOINT_URL} (full URL)")
    return ""


def _uri(env: Mapping[str, str], name: str, errors: list[str], *, required: bool) -> S3Uri | None:
    value = env.get(name, "").strip()
    if not value:
        if required:
            errors.append(f"{name} is not set")
        return None
    try:
        return S3Uri.parse(value)
    except ValueError as exc:
        errors.append(f"{name} {exc}")
        return None


def _flag(value: str) -> bool:
    return value.strip().lower() in {"1", "true", "yes", "on"}


def load_settings(env: Mapping[str, str] | None = None) -> Settings:
    """Read and validate the environment. Raise ``ConfigError`` listing every problem."""
    env = os.environ if env is None else env
    errors: list[str] = []

    parfile = _uri(env, ENV_PARFILE, errors, required=True)
    input_ = _uri(env, ENV_INPUT, errors, required=True)
    catch = _uri(env, ENV_CATCH, errors, required=False)
    output = _uri(env, ENV_OUTPUT, errors, required=True)
    if parfile is not None and (not parfile.key or parfile.key.endswith("/")):
        errors.append(f"{ENV_PARFILE} must point to a file, not a prefix")
    if catch is not None and (not catch.key or catch.key.endswith("/")):
        errors.append(f"{ENV_CATCH} must point to a file, not a prefix")
    endpoint = _endpoint(env, errors)
    access_key = env.get(ENV_ACCESS_KEY, "").strip()
    secret_key = env.get(ENV_SECRET_KEY, "").strip()
    if not access_key:
        errors.append(f"{ENV_ACCESS_KEY} is not set")
    if not secret_key:
        errors.append(f"{ENV_SECRET_KEY} is not set")

    if errors:
        raise ConfigError("invalid environment:\n  - " + "\n  - ".join(errors))
    if parfile is None or input_ is None or output is None:  # already reported above
        raise ConfigError("invalid environment")

    edito_dir = env.get(ENV_EDITO_OUTPUT, "").strip()
    if edito_dir:
        local_output: Path | None = Path(edito_dir)
    elif EDITO_DEFAULT_OUTPUT_DIR.is_dir():
        local_output = EDITO_DEFAULT_OUTPUT_DIR
    else:
        local_output = None

    return Settings(
        parfile=parfile,
        input=input_,
        catch=catch,
        output=output,
        endpoint_url=endpoint,
        region=env.get(ENV_REGION, "").strip() or DEFAULT_REGION,
        access_key=access_key,
        secret_key=secret_key,
        session_token=env.get(ENV_SESSION_TOKEN, "").strip() or None,
        path_style=_flag(env.get(ENV_PATH_STYLE, "true")),
        work_dir=Path(env.get(ENV_WORK_DIR, "").strip() or DEFAULT_WORK_DIR),
        binary=env.get(ENV_BINARY, "").strip() or DEFAULT_BINARY,
        local_output_dir=local_output,
        seapodym_commit=env.get(ENV_SEAPODYM_COMMIT, "").strip() or None,
        image_tag=env.get(ENV_IMAGE_TAG, "").strip() or None,
    )
