"""S3 transfers against a local moto server."""

from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING

import pytest

from seapodym_twin_process.config import S3Uri
from seapodym_twin_process.storage import StorageError, download_prefix, upload_dir

if TYPE_CHECKING:
    from mypy_boto3_s3 import S3Client


def test_round_trip_keeps_layout_and_sizes(s3: S3Client, tmp_path: Path) -> None:
    src = tmp_path / "src"
    (src / "forage").mkdir(parents=True)
    (src / "mask.txt").write_text("1 0\n")
    (src / "forage" / "Fbiom_epi.dym").write_bytes(bytes(range(256)) * 10)
    sent = upload_dir(s3, src, S3Uri("test-bucket", "in/case"))
    assert sorted(sent) == [("forage/Fbiom_epi.dym", 2560), ("mask.txt", 4)]

    dest = tmp_path / "dest"
    files, total = download_prefix(s3, S3Uri("test-bucket", "in/case/"), dest)
    assert (files, total) == (2, 2564)
    assert (dest / "forage" / "Fbiom_epi.dym").read_bytes() == (
        src / "forage" / "Fbiom_epi.dym"
    ).read_bytes()


def test_empty_prefix_is_an_error(s3: S3Client, tmp_path: Path) -> None:
    with pytest.raises(StorageError, match="no object under"):
        download_prefix(s3, S3Uri("test-bucket", "nothing/"), tmp_path)


def test_unsafe_object_names_are_refused(s3: S3Client, tmp_path: Path) -> None:
    s3.put_object(Bucket="test-bucket", Key="in/../../escape.txt", Body=b"x")
    with pytest.raises(StorageError, match="unsafe object name"):
        download_prefix(s3, S3Uri("test-bucket", "in/"), tmp_path / "dest")
