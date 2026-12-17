"""Smoke tests for the seapodym_twin_process package."""

import seapodym_twin_process


def test_package_exposes_version() -> None:
    assert seapodym_twin_process.__version__
