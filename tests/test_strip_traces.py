"""Tests for scripts/routing/strip_traces.py selective filters.

Builds a minimal in-memory .kicad_pcb-like text fixture with a few
segments and vias on known nets / layers / widths and inside / outside a
footprint bounding box, then asserts each filter strips the right subset.

Run with:
    pytest tests/test_strip_traces.py -v
"""
import re
import sys
import textwrap
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT / "scripts" / "routing"))

import strip_traces as st  # noqa: E402


# ---------------------------------------------------------------------------
# Fixture: a self-contained mini-PCB. We intentionally omit lib_symbols and
# other irrelevant sections — strip_traces only cares about (segment ...),
# (via ...), (net ...), and (footprint ...) blocks.
# ---------------------------------------------------------------------------


_PCB = textwrap.dedent(
    """\
    (kicad_pcb (version 20240108) (generator "test")
    \t(net 0 "")
    \t(net 1 "GND")
    \t(net 2 "USB_DP")
    \t(net 3 "USB_DM")
    \t(net 4 "SIG_X")
    \t(footprint "Test:Box"
    \t\t(layer "F.Cu")
    \t\t(at 50.0 50.0)
    \t\t(property "Reference" "U1"
    \t\t\t(at 0 -5 0)
    \t\t)
    \t\t(fp_line (start -3 -3) (end 3 3) (layer "F.SilkS"))
    \t\t(pad "1" thru_hole circle (at 0 0) (size 1 1) (drill 0.6))
    \t)
    \t(segment
    \t\t(start 10 10) (end 20 10)
    \t\t(width 0.25) (layer "F.Cu") (net 1)
    \t)
    \t(segment
    \t\t(start 20 10) (end 30 10)
    \t\t(width 0.20) (layer "B.Cu") (net 2)
    \t)
    \t(segment
    \t\t(start 30 10) (end 40 10)
    \t\t(width 0.20) (layer "B.Cu") (net 3)
    \t)
    \t(segment
    \t\t(start 49 49) (end 51 51)
    \t\t(width 0.30) (layer "F.Cu") (net 4)
    \t)
    \t(via
    \t\t(at 25 10) (size 0.8) (drill 0.4) (layers "F.Cu" "B.Cu") (net 1)
    \t)
    \t(via
    \t\t(at 50 50) (size 0.8) (drill 0.4) (layers "F.Cu" "B.Cu") (net 1)
    \t)
    )
    """
)


def _write_pcb(tmp_path):
    p = tmp_path / "fixture.kicad_pcb"
    p.write_text(_PCB)
    return p


def _counts(path):
    text = path.read_text()
    return (
        len(re.findall(r"\t\(segment\b", text)),
        len(re.findall(r"\t\(via\b", text)),
    )


def test_no_filters_strips_everything(tmp_path):
    pcb = _write_pcb(tmp_path)
    st.strip(str(pcb))
    segs, vias = _counts(pcb)
    assert (segs, vias) == (0, 0)


def test_keep_vias(tmp_path):
    pcb = _write_pcb(tmp_path)
    st.strip(str(pcb), filters={"keep_vias": True})
    segs, vias = _counts(pcb)
    assert segs == 0
    assert vias == 2, "vias must be retained"


def test_filter_by_layer(tmp_path):
    pcb = _write_pcb(tmp_path)
    st.strip(str(pcb), filters={"layer": "B.Cu"})
    segs, vias = _counts(pcb)
    # Only the two B.Cu segments (USB_DP, USB_DM) get stripped.
    # F.Cu segments (GND on F.Cu, SIG_X on F.Cu) remain. Vias not filtered by layer.
    assert segs == 2
    assert vias == 2


def test_filter_by_exact_width(tmp_path):
    pcb = _write_pcb(tmp_path)
    st.strip(str(pcb), filters={"width_exact": 0.20})
    segs, vias = _counts(pcb)
    # Two segments are width 0.20 — strip them.
    assert segs == 2
    assert vias == 2


def test_filter_width_range(tmp_path):
    pcb = _write_pcb(tmp_path)
    # 0.22..0.32 catches the 0.25 and 0.30 segments but not the 0.20 ones.
    st.strip(str(pcb), filters={"width_min": 0.22, "width_max": 0.32})
    segs, vias = _counts(pcb)
    assert segs == 2
    assert vias == 2


def test_filter_by_net_regex(tmp_path):
    pcb = _write_pcb(tmp_path)
    st.strip(str(pcb), filters={
        "net_regex": re.compile(r"USB_D[PM]"),
        "net_code_to_name": st._net_code_to_name(_PCB),
    })
    segs, vias = _counts(pcb)
    # Two USB segments stripped. GND segment + SIG_X segment remain. Vias on GND remain.
    assert segs == 2
    assert vias == 2


def test_filter_by_refs_bbox(tmp_path):
    pcb = _write_pcb(tmp_path)
    bbox = st._footprint_bbox(_PCB, ["U1"], margin_mm=2.0)
    assert bbox is not None, "U1 should be findable"
    xmin, ymin, xmax, ymax = bbox
    # U1 is at (50, 50), so its bbox should include (50, 50).
    assert xmin <= 50 <= xmax and ymin <= 50 <= ymax
    st.strip(str(pcb), filters={"bbox": bbox})
    segs, vias = _counts(pcb)
    # Inside the bbox: SIG_X segment at (49,49)-(51,51), and the via at (50,50).
    # Outside: three other segments and the via at (25,10).
    assert segs == 3, f"expected 3 surviving segments, got {segs}"
    assert vias == 1, f"expected 1 surviving via, got {vias}"


def test_filters_compose_with_AND(tmp_path):
    pcb = _write_pcb(tmp_path)
    # Layer B.Cu AND net USB_DM: only the third segment qualifies.
    st.strip(str(pcb), filters={
        "layer": "B.Cu",
        "net_regex": re.compile(r"USB_DM"),
        "net_code_to_name": st._net_code_to_name(_PCB),
    })
    segs, vias = _counts(pcb)
    # 4 segments total, 1 stripped -> 3 remain. All vias remain.
    assert segs == 3
    assert vias == 2


def test_dry_run_does_not_write(tmp_path):
    pcb = _write_pcb(tmp_path)
    original = pcb.read_text()
    result = st.strip(str(pcb), filters={"keep_vias": True}, dry_run=True)
    assert pcb.read_text() == original, "dry-run must not modify the file"
    assert result["removed_segs"] == 4
    assert result["removed_vias"] == 0


def test_paren_balance_after_selective_strip(tmp_path):
    pcb = _write_pcb(tmp_path)
    st.strip(str(pcb), filters={"layer": "B.Cu"})
    text = pcb.read_text()
    assert text.count("(") == text.count(")"), "parens must remain balanced"


def test_unknown_refs_errors(tmp_path):
    """_footprint_bbox returns None for an unmatched ref, which CLI surfaces as exit."""
    bbox = st._footprint_bbox(_PCB, ["DOES_NOT_EXIST"], margin_mm=1.0)
    assert bbox is None
