"""The kernel package skeleton is importable (XC-FND-02)."""

import importlib

import pytest

import jude_kernel

SUBPACKAGES = (
    "core",
    "shared",
    "k01_io",
    "k02_validate",
    "k03_frames",
    "k04_anchors",
    "k05_measure",
    "k06_ops",
    "k07_compare",
    "k08_replay",
    "k09_export",
)


@pytest.mark.req("VER-20")
@pytest.mark.parametrize("name", SUBPACKAGES)
def test_subpackage__importable(name: str) -> None:
    module = importlib.import_module(f"jude_kernel.{name}")
    assert module.__doc__


def test_version__is_set() -> None:
    assert jude_kernel.__version__
