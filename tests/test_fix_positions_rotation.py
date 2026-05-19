"""Tests for fix_positions rotation handling.

The original implementation only accepted [x, y] tuples and silently
dropped any rotation. fix_all now accepts [x, y, rotation] as well; this
test exercises both forms plus the preserve-existing-rotation path.
"""
import sys
import textwrap
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT / "scripts" / "utils"))

import fix_all  # noqa: E402


def _pcb_with(at_line, ref="J2"):
    """Return a PCB snippet with a single footprint whose anchor is at_line.

    The shape must satisfy the regex inside fix_positions: `(at ...)` is
    followed by some non-paren chars, a close paren, `(descr ...)`,
    `(tags ...)`, then `(property "Reference" "<ref>" ...)`.
    """
    return textwrap.dedent(f"""\
        (kicad_pcb (version 20240108) (generator "test")
        \t(footprint "Test:Box"
        \t\t{at_line}
        \t\t(descr "test footprint")
        \t\t(tags "test")
        \t\t(property "Reference" "{ref}"
        \t\t\t(at 0 -5 0)
        \t\t)
        \t)
        )
        """)


def test_two_tuple_preserves_existing_rotation():
    pcb = _pcb_with("(at 30 30 90)")
    out = fix_all.fix_positions(pcb, {"J2": (50, 40)})
    assert "(at 50 40 90)" in out, f"rotation 90 must be preserved.\nGot:\n{out}"


def test_three_tuple_sets_new_rotation():
    pcb = _pcb_with("(at 30 30)")
    out = fix_all.fix_positions(pcb, {"J2": (50, 40, 180)})
    assert "(at 50 40 180)" in out, f"rotation 180 must be written.\nGot:\n{out}"


def test_three_tuple_overrides_existing_rotation():
    pcb = _pcb_with("(at 30 30 90)")
    out = fix_all.fix_positions(pcb, {"J2": (50, 40, 270)})
    assert "(at 50 40 270)" in out, f"rotation 270 must override 90.\nGot:\n{out}"


def test_three_tuple_zero_rotation_drops_rot_token():
    """A new rotation of 0 should emit `(at X Y)` (no rot field) to match KiCad's writer."""
    pcb = _pcb_with("(at 30 30 90)")
    out = fix_all.fix_positions(pcb, {"J2": (50, 40, 0)})
    assert "(at 50 40)\n" in out, f"rot 0 should drop the rotation token.\nGot:\n{out}"


def test_two_tuple_on_unrotated_unchanged_shape():
    pcb = _pcb_with("(at 30 30)")
    out = fix_all.fix_positions(pcb, {"J2": (50, 40)})
    assert "(at 50 40)\n" in out
    # Should not introduce a rotation token where none existed.
    assert "(at 50 40 0" not in out


def test_no_op_when_already_at_target():
    pcb = _pcb_with("(at 50 40 180)")
    out = fix_all.fix_positions(pcb, {"J2": (50, 40, 180)})
    assert out == pcb, "identical-target call must be a no-op (no text rewrite)"


def test_missing_ref_warns_but_does_not_fail(capsys):
    pcb = _pcb_with("(at 30 30)", ref="J1")
    out = fix_all.fix_positions(pcb, {"J2": (50, 40, 90)})
    assert out == pcb, "PCB must be unchanged when ref isn't found"
    captured = capsys.readouterr().out
    assert "J2 not found" in captured


def test_bad_tuple_length_warns(capsys):
    pcb = _pcb_with("(at 30 30)")
    out = fix_all.fix_positions(pcb, {"J2": (50, 40, 90, 99)})  # 4 elements
    captured = capsys.readouterr().out
    assert "bad position spec" in captured
    assert out == pcb
