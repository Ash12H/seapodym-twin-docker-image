"""S3 transfers: list, download a prefix, upload a folder, with size checks.

EDITO's S3 is MinIO and did not return object checksums set at upload (2026-09), so copies
are checked by size after each transfer.
"""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path, PurePosixPath
from typing import TYPE_CHECKING

import boto3
from boto3.s3.transfer import TransferConfig
from botocore.config import Config

from seapodym_twin_process.config import S3Uri, Settings

if TYPE_CHECKING:
    from mypy_boto3_s3 import S3Client

# Large transfers inside EDITO reached about 400 MiB/s with 64 MiB parts, 16 in parallel.
TRANSFER = TransferConfig(
    multipart_threshold=64 * 1024 * 1024,
    multipart_chunksize=64 * 1024 * 1024,
    max_concurrency=16,
)


class StorageError(RuntimeError):
    """An S3 transfer failed or produced a file of the wrong size."""


def client(settings: Settings) -> S3Client:
    """S3 client for the configured endpoint and credentials."""
    return boto3.client(  # pyright: ignore[reportUnknownMemberType]  (overloads of boto3 stubs)
        "s3",
        endpoint_url=settings.endpoint_url,
        region_name=settings.region,
        aws_access_key_id=settings.access_key,
        aws_secret_access_key=settings.secret_key,
        aws_session_token=settings.session_token,
        config=Config(
            signature_version="s3v4",
            s3={"addressing_style": "path" if settings.path_style else "auto"},
            retries={"max_attempts": 5, "mode": "standard"},
        ),
    )


def list_objects(s3: S3Client, uri: S3Uri) -> Iterator[tuple[str, int]]:
    """Yield (key, size) of every object under the prefix ``uri``, folder markers excluded."""
    paginator = s3.get_paginator("list_objects_v2")
    for page in paginator.paginate(Bucket=uri.bucket, Prefix=uri.prefix):
        for obj in page.get("Contents", []):
            key, size = obj.get("Key", ""), obj.get("Size", 0)
            if key and not key.endswith("/"):
                yield key, size


def _local_path(root: Path, relative: str) -> Path:
    parts = PurePosixPath(relative).parts
    if not parts or any(p in ("..", "") for p in parts) or PurePosixPath(relative).is_absolute():
        raise StorageError(f"refusing unsafe object name {relative!r}")
    return root.joinpath(*parts)


def download_file(s3: S3Client, uri: S3Uri, dest: Path) -> int:
    """Download one object to ``dest``; return its size."""
    try:
        size = s3.head_object(Bucket=uri.bucket, Key=uri.key)["ContentLength"]
    except Exception as exc:
        raise StorageError(f"cannot read {uri}: {exc}") from exc
    dest.parent.mkdir(parents=True, exist_ok=True)
    s3.download_file(uri.bucket, uri.key, str(dest), Config=TRANSFER)
    if dest.stat().st_size != size:
        raise StorageError(f"{uri}: downloaded {dest.stat().st_size} bytes, expected {size}")
    return size


def download_prefix(s3: S3Client, uri: S3Uri, dest: Path) -> tuple[int, int]:
    """Download every object under ``uri`` into ``dest``, keeping the layout. Return (files, bytes)."""
    files = total = 0
    for key, size in list_objects(s3, uri):
        target = _local_path(dest, key[len(uri.prefix) :])
        target.parent.mkdir(parents=True, exist_ok=True)
        s3.download_file(uri.bucket, key, str(target), Config=TRANSFER)
        if target.stat().st_size != size:
            raise StorageError(
                f"s3://{uri.bucket}/{key}: downloaded {target.stat().st_size} bytes, expected {size}"
            )
        files += 1
        total += size
    if files == 0:
        raise StorageError(f"no object under {uri}")
    return files, total


def upload_file(s3: S3Client, path: Path, uri: S3Uri, content_type: str | None = None) -> int:
    """Upload one file and check its size on the server; return the size."""
    extra = {"ContentType": content_type} if content_type else None
    s3.upload_file(str(path), uri.bucket, uri.key, Config=TRANSFER, ExtraArgs=extra)
    remote = s3.head_object(Bucket=uri.bucket, Key=uri.key)["ContentLength"]
    local = path.stat().st_size
    if remote != local:
        raise StorageError(f"{uri}: server holds {remote} bytes, local file has {local}")
    return local


def upload_dir(s3: S3Client, root: Path, uri: S3Uri) -> list[tuple[str, int]]:
    """Upload every file under ``root`` to the prefix ``uri``. Return (relative name, size) pairs."""
    sent: list[tuple[str, int]] = []
    for path in sorted(p for p in root.rglob("*") if p.is_file()):
        name = path.relative_to(root).as_posix()
        sent.append((name, upload_file(s3, path, uri.join(name))))
    return sent
