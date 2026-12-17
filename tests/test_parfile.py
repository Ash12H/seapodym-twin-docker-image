"""Parfile reading and path rewriting."""

from __future__ import annotations

from pathlib import Path

import pytest

from seapodym_twin_process.parfile import Parfile, ParfileError, catch_fisheries, prepare

# A trimmed parfile with the features that matter: commented-out alternatives of the keys
# we rewrite, a "$" template value, layers, forage groups and one catch file.
TEMPLATE = """<?xml version="1.0"?>
<par version="1.0">
<nb_layer value="3"/>
<nb_fishery value="3"/>
<mask_fishery_sp>
\t<!--<skj>0 0 0</skj>-->
\t<skj>{mask}</skj>
</mask_fishery_sp>
<strdir value="$"/>
<str_file_mask value="mask.txt"/>
<str_file_topo value="topo.txt"/>
<strdir_init value="init/skj/F0/"/>
<strdir_forage value="forage/"/>
<strdir_fisheries value="/datalocal/someone/fisheries/"/>
<file_catch_data>
       <nb_files skj="1"/>  <skj file1="spc_catch.txt"/>
</file_catch_data>
<strdir_tags value="/datalocal/someone/tags/"/>
<strfile_pp value="pp.dym"/>
<strfile_sst value="sst.dym"/>
<strfile_vld value="zeu.dym"/>
<strfile_u layer0="u1.dym" layer1="u2.dym" layer2="u3.dym"/>
<strfile_v layer0="v1.dym" layer1="v2.dym" layer2="v3.dym"/>
<strfile_t layer0="t1.dym" layer1="t2.dym" layer2="t3.dym"/>
<strfile_oxy layer0="o1.dym" layer1="o2.dym" layer2="o3.dym"/>
<!--<strdir_output value="output_old/output_F0/"/>-->
<strdir_output value="output/"/>
<frg_name>epi meso</frg_name>
<sp_name>skj</sp_name>
</par>
"""


def make(tmp_path: Path, *, mask: str = "0 0 0", crlf: bool = False) -> Path:
    text = TEMPLATE.format(mask=mask)
    if crlf:
        text = text.replace("\n", "\r\n")
    path = tmp_path / "par.xml"
    path.write_bytes(text.encode())
    return path


def test_facts(tmp_path: Path) -> None:
    p = Parfile.read(make(tmp_path))
    assert p.species == "skj"
    assert p.fishing is False
    assert p.catch_file() == "spc_catch.txt"
    assert p.get("strdir_output") == "output/"  # the commented-out value is ignored
    inputs = p.required_inputs()
    assert inputs[:5] == ["mask.txt", "topo.txt", "pp.dym", "sst.dym", "zeu.dym"]
    assert "o3.dym" in inputs
    assert "forage/Fbiom_meso.dym" in inputs
    assert inputs[-1] == "init/skj/F0/skj_cohorts.dym"


def test_fishing_detected_from_the_active_mask_line(tmp_path: Path) -> None:
    assert Parfile.read(make(tmp_path, mask="0 1 0")).fishing is True


@pytest.mark.parametrize("crlf", [False, True])
def test_prepare_changes_only_the_values(tmp_path: Path, crlf: bool) -> None:
    path = make(tmp_path, mask="1 1 1", crlf=crlf)
    original = path.read_bytes()
    p = Parfile.read(path)
    p.set_catch_file("scenario_catch.txt")
    prepare(
        p,
        input_dir=tmp_path / "in",
        output_dir=tmp_path / "out",
        catch_dir=tmp_path / "catch",
        tags_dir=tmp_path / "tags",
    )
    expected = (
        original.replace(b'"$"', f'"{tmp_path}/in/"'.encode())
        .replace(
            b'<strdir_output value="output/"', f'<strdir_output value="{tmp_path}/out/"'.encode()
        )
        .replace(b"/datalocal/someone/fisheries/", f"{tmp_path}/catch/".encode())
        .replace(b"/datalocal/someone/tags/", f"{tmp_path}/tags/".encode())
        .replace(b"spc_catch.txt", b"scenario_catch.txt")
    )
    assert p.raw == expected
    assert b"output_old/output_F0/" in p.raw  # comments are untouched
    assert (b"\r\n" in p.raw) is crlf
    assert [c.tag for c in p.changes] == [
        "file_catch_data",
        "strdir",
        "strdir_output",
        "strdir_tags",
        "strdir_fisheries",
    ]


def test_without_catch_file_fisheries_point_to_the_inputs(tmp_path: Path) -> None:
    p = Parfile.read(make(tmp_path, mask="1 0 0"))
    prepare(
        p,
        input_dir=tmp_path / "in",
        output_dir=tmp_path / "out",
        catch_dir=None,
        tags_dir=tmp_path / "t",
    )
    assert p.get("strdir_fisheries") == f"{tmp_path}/in/"


def test_duplicate_active_tag_is_refused(tmp_path: Path) -> None:
    path = make(tmp_path)
    path.write_bytes(path.read_bytes().replace(b"</par>", b'<strdir value="/x/"/>\n</par>'))
    with pytest.raises(ParfileError, match="exactly one active <strdir>"):
        Parfile.read(path).set("strdir", "/y/")


CATCH = "2\n2 1\nf\tyr\tmm\tdd\tgr\tlat\tlon\tres\tE\tC\n4\t2011\t1\t15\tS\t-2.5\t157.5\t2\t1.0\t31.7\n4\t2011\t2\t15\tS\t-2.5\t157.5\t2\t1.0\t30.1\n5\t2011\t1\t15\tS\t0.5\t230.5\t2\t1.0\t12.0\n"
FISHERIES = """<par>
<nb_fishery value="3"/>
<list_fishery_name>P1 S4 S5</list_fishery_name>
<mask_fishery_sp><skj>{on}</skj></mask_fishery_sp>
<mask_fishery_no_effort><skj>{ne}</skj></mask_fishery_no_effort>
<sp_name>skj</sp_name>
</par>
"""


def test_catch_file_fisheries(tmp_path: Path) -> None:
    path = tmp_path / "catch.txt"
    path.write_text(CATCH)
    assert catch_fisheries(path) == {"S4", "S5"}


@pytest.mark.parametrize(
    ("on", "ne", "message"),
    [
        ("0 1 1", "0 1 1", None),
        ("0 1 0", "0 1 1", "S5 is switched off"),
        ("0 1 1", "0 1 0", "S5 has effort"),
    ],
)
def test_catch_fisheries_must_be_catch_only(on: str, ne: str, message: str | None) -> None:
    p = Parfile(FISHERIES.format(on=on, ne=ne).encode())
    if message is None:
        p.check_catch_fisheries({"S4", "S5"})
    else:
        with pytest.raises(ParfileError, match=message):
            p.check_catch_fisheries({"S4", "S5"})


def test_unknown_catch_fishery_is_refused() -> None:
    p = Parfile(FISHERIES.format(on="1 1 1", ne="1 1 1").encode())
    with pytest.raises(ParfileError, match="S9 is not in <list_fishery_name>"):
        p.check_catch_fisheries({"S9"})
