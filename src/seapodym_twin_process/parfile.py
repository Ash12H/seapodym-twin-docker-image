"""Read a SEAPODYM parfile and rewrite the paths that must change on a new machine.

The parfile is an input taken whole: only directory values, and the catch file name when a
catch file is given, are changed. Everything else, including comments, line endings and
spacing, is kept byte for byte. Values inside XML comments are never read or changed.

How SEAPODYM resolves paths (``src/VarParamCoupled.cpp``, SPC master; unchanged in the fork ``e20e7a2``):

- ``strdir`` is a plain string prefix of the mask, topography, forcing, forage and initial
  condition file names. ``$`` and environment variables are not expanded.
- ``strdir_forage`` and ``strdir_init`` are appended to ``strdir``.
- ``strdir_fisheries``, ``strdir_tags`` and ``strdir_output`` are used as given (absolute, or
  relative to the working directory). The catch and length-frequency file names are relative
  to ``strdir_fisheries``.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path

_COMMENT = re.compile(rb"<!--.*?-->", re.S)


class ParfileError(ValueError):
    """The parfile cannot be read or rewritten as expected."""


@dataclass(frozen=True)
class Change:
    """One value changed in the parfile."""

    tag: str
    attribute: str
    old: str
    new: str


@dataclass
class Parfile:
    """A parfile held as bytes, with comment spans masked for searching."""

    raw: bytes
    changes: list[Change] = field(default_factory=lambda: list[Change]())

    @classmethod
    def read(cls, path: Path) -> Parfile:
        """Load a parfile from disk."""
        return cls(path.read_bytes())

    def write(self, path: Path) -> None:
        """Save the (possibly rewritten) parfile."""
        path.write_bytes(self.raw)

    # --- searching outside comments ----------------------------------------
    def _masked(self) -> bytes:
        """Return the parfile with every comment replaced by spaces of the same length."""
        return _COMMENT.sub(lambda m: b" " * len(m.group(0)), self.raw)

    def _find(self, pattern: bytes) -> list[re.Match[bytes]]:
        return list(re.finditer(pattern, self._masked(), re.S))

    def _element(self, tag: str) -> list[re.Match[bytes]]:
        return self._find(rb"<" + tag.encode() + rb"\b[^>]*>")

    def get(self, tag: str, attribute: str = "value") -> str | None:
        """Value of ``attribute`` on the single active ``<tag>``; None if the tag is absent."""
        matches = self._element(tag)
        if not matches:
            return None
        if len(matches) > 1:
            raise ParfileError(f"<{tag}> appears {len(matches)} times outside comments")
        attr = re.search(rb"\b" + attribute.encode() + rb'="([^"]*)"', matches[0].group(0))
        return attr.group(1).decode("latin-1") if attr else None

    def text(self, tag: str) -> str | None:
        """Text content of the single active ``<tag>...</tag>``, whitespace-normalised."""
        t = tag.encode()
        matches = self._find(rb"<" + t + rb">(.*?)</" + t + rb">")
        if not matches:
            return None
        return " ".join(matches[0].group(1).decode("latin-1").split())

    # --- rewriting -----------------------------------------------------------
    def set(self, tag: str, new: str, attribute: str = "value") -> None:
        """Set ``attribute`` of the single active ``<tag>``; it must already exist."""
        matches = self._element(tag)
        if len(matches) != 1:
            raise ParfileError(f"expected exactly one active <{tag}>, found {len(matches)}")
        start = matches[0].start()
        element = matches[0].group(0)
        attr = re.search(rb"\b" + attribute.encode() + rb'="([^"]*)"', element)
        if attr is None:
            raise ParfileError(f"<{tag}> has no {attribute}= attribute")
        a, b = start + attr.start(1), start + attr.end(1)
        old = self.raw[a:b].decode("latin-1")
        self.raw = self.raw[:a] + new.encode("latin-1") + self.raw[b:]
        self.changes.append(Change(tag, attribute, old, new))

    def set_catch_file(self, name: str) -> None:
        """Make the first catch file of the species point to ``name``."""
        sp = self.species
        block = self._find(rb"<file_catch_data>(.*?)</file_catch_data>")
        if len(block) != 1:
            raise ParfileError("expected exactly one active <file_catch_data> block")
        inner_start = block[0].start(1)
        inner = block[0].group(1)
        element = re.search(rb"<" + sp.encode() + rb"\b[^>]*\bfile1=\"([^\"]*)\"", inner)
        if element is None:
            raise ParfileError(f"<file_catch_data> has no <{sp} file1=...> entry")
        a, b = inner_start + element.start(1), inner_start + element.end(1)
        old = self.raw[a:b].decode("latin-1")
        self.raw = self.raw[:a] + name.encode("latin-1") + self.raw[b:]
        self.changes.append(Change("file_catch_data", f"{sp}.file1", old, name))

    # --- facts used by the process ------------------------------------------
    @property
    def species(self) -> str:
        """The species name (``<sp_name>``). Only one species is supported."""
        names = (self.text("sp_name") or "").split()
        if len(names) != 1:
            raise ParfileError(f"expected one species in <sp_name>, found {names}")
        return names[0]

    @property
    def fishing(self) -> bool:
        """True if at least one fishery is switched on in ``<mask_fishery_sp>``."""
        nb = int(self.get("nb_fishery") or "0")
        return "1" in self._mask("mask_fishery_sp")[:nb]

    def catch_file(self) -> str | None:
        """Name of the first catch file of the species, or None."""
        block = self._find(rb"<file_catch_data>(.*?)</file_catch_data>")
        if not block:
            return None
        m = re.search(
            rb"<" + self.species.encode() + rb'\b[^>]*\bfile1="([^"]*)"', block[0].group(1)
        )
        return m.group(1).decode("latin-1") if m else None

    def _mask(self, tag: str) -> list[str]:
        """Return the 0/1 flags of the active line of ``<tag>`` (one per fishery)."""
        block = self.text(tag) or ""
        values: list[str] = re.findall(r"<[^>]+>\s*([01 \t]+)\s*</", block)
        return values[0].split() if values else []

    def fisheries(self) -> dict[str, tuple[bool, bool]]:
        """Map each fishery name to (switched on, catch-only i.e. without effort)."""
        names = (self.text("list_fishery_name") or "").split()
        on, no_effort = self._mask("mask_fishery_sp"), self._mask("mask_fishery_no_effort")
        return {
            name: (i < len(on) and on[i] == "1", i < len(no_effort) and no_effort[i] == "1")
            for i, name in enumerate(names)
        }

    def check_catch_fisheries(self, names: set[str]) -> None:
        """Check that every fishery of a scenario catch file is usable by this parfile.

        Scenario files prescribe catches with a unit effort. A fishery that is missing,
        switched off, or declared with effort would be ignored or would land q x 1 x biomass,
        so the run would succeed with wrong catches.
        """
        known = self.fisheries()
        problems: list[str] = []
        for name in sorted(names):
            if name not in known:
                problems.append(f"{name} is not in <list_fishery_name>")
            elif not known[name][0]:
                problems.append(f"{name} is switched off in <mask_fishery_sp>")
            elif not known[name][1]:
                problems.append(
                    f"{name} has effort in <mask_fishery_no_effort> (must be 1 for a catch file)"
                )
        if problems:
            raise ParfileError(
                "catch file does not match the parfile fisheries: " + "; ".join(problems)
            )

    def required_inputs(self) -> list[str]:
        """Input files the model reads from ``strdir``, as paths relative to it."""
        files: list[str] = []
        for tag in (
            "str_file_mask",
            "str_file_topo",
            "strfile_pp",
            "strfile_sst",
            "strfile_vld",
            "strfile_ph1",
        ):
            value = self.get(tag)
            if value:
                files.append(value)
        nb_layer = int(self.get("nb_layer") or "0")
        for tag in ("strfile_t", "strfile_u", "strfile_v", "strfile_oxy"):
            for k in range(nb_layer):
                value = self.get(tag, f"layer{k}")
                if value:
                    files.append(value)
        forage_dir = self.get("strdir_forage") or ""
        files.extend(
            f"{forage_dir}Fbiom_{group}.dym" for group in (self.text("frg_name") or "").split()
        )
        if (self.get("tuna_spinup") or "0").strip() == "0":
            files.append(f"{self.get('strdir_init') or ''}{self.species}_cohorts.dym")
        if (self.get("tuna_spinup") or "0").strip() != "0" or (
            self.get("nb_yr_forecast") or "0"
        ).strip() != "0":
            raise ParfileError("spin-up and forecast runs (climatology files) are not supported")
        return files


def prepare(
    parfile: Parfile, *, input_dir: Path, output_dir: Path, catch_dir: Path | None, tags_dir: Path
) -> None:
    """Rewrite the directories of ``parfile`` for a run in the given local folders."""

    def folder(p: Path) -> str:
        return str(p).rstrip("/") + "/"

    parfile.set("strdir", folder(input_dir))
    parfile.set("strdir_output", folder(output_dir))
    if parfile.get("strdir_tags") is not None:
        parfile.set("strdir_tags", folder(tags_dir))
    if parfile.get("strdir_fisheries") is not None:
        parfile.set("strdir_fisheries", folder(catch_dir or input_dir))


def catch_fisheries(path: Path) -> set[str]:
    """Fishery names (gear code + fishery number, e.g. ``S4``) found in a SEAPODYM catch file.

    Format: number of fisheries, records per fishery, a header line, then one record per line
    ``f yr mm dd gr lat lon res E C``.
    """
    names: set[str] = set()
    with path.open(encoding="latin-1") as f:
        for _ in range(3):
            f.readline()
        for line in f:
            fields = line.split()
            if len(fields) >= 5:
                names.add(fields[4] + fields[0])
    if not names:
        raise ParfileError(f"no record in catch file {path.name}")
    return names
