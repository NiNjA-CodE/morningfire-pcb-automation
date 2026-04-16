#!/usr/bin/env python3
"""Fix component positions in a KiCad .kicad_pcb file.

Problem: KiCad's SWIG/Python API can cache stale component positions.
When the API is used to place or move components, it may write back old
positions from its internal cache on the next save -- silently reverting
manual edits made in the GUI. This script patches the raw PCB text to
force-correct component positions.

The SWIG cache issue typically manifests when:
  - You move components in the PCB editor, then run a Python script that
    calls board.Save(). The save operation uses cached (pre-move) positions.
  - You use pcbnew.LoadBoard() followed by board.Save() without explicitly
    refreshing footprint positions.
  - A plugin or automation script triggers a save after the board was
    edited interactively.

Usage:
    # Fix positions from a JSON file:
    python fix_positions.py board.kicad_pcb --positions corrections.json

    # Fix positions from command-line key=value pairs:
    python fix_positions.py board.kicad_pcb --set U1=10.0,15.0 --set R1=20.0,25.0

    # Dry run (show what would change without writing):
    python fix_positions.py board.kicad_pcb --positions corrections.json --dry-run

Positions JSON format:
    {
        "U1": [10.0, 15.0],
        "R1": [20.0, 25.0],
        "C1": [30.0, 35.0]
    }
"""

import argparse
import json
import re
import sys


def fix_component_positions(pcb_text, corrections):
    """Apply position corrections to raw PCB text.

    Args:
        pcb_text: The full .kicad_pcb file contents as a string.
        corrections: Dict mapping reference designators to (x, y) tuples.

    Returns:
        (modified_text, fix_count) tuple.
    """
    fixed = 0
    for ref, (cx, cy) in corrections.items():
        pattern = (
            r'(\(at )([\d.]+) ([\d.]+)'
            r'([^)]*\)\n\t\t\(descr[^\n]+\n\t\t\(tags[^\n]+\n\t\t\(property "Reference" "'
            + re.escape(ref) + r'")'
        )
        match = re.search(pattern, pcb_text)
        if match:
            old_x, old_y = float(match.group(2)), float(match.group(3))
            if abs(old_x - cx) > 0.01 or abs(old_y - cy) > 0.01:
                old_str = match.group(0)
                new_str = match.group(1) + f"{cx} {cy}" + match.group(4)
                pcb_text = pcb_text.replace(old_str, new_str, 1)
                print(f"  Fixed {ref}: ({old_x},{old_y}) -> ({cx},{cy})")
                fixed += 1
            else:
                print(f"  {ref}: already correct ({cx},{cy})")
        else:
            print(f"  WARNING: {ref} not found in PCB file!")
    return pcb_text, fixed


def parse_set_arg(value):
    """Parse a REF=X,Y string into (ref, (x, y))."""
    if "=" not in value:
        raise argparse.ArgumentTypeError(
            f"Expected REF=X,Y format, got: {value}"
        )
    ref, coords = value.split("=", 1)
    parts = coords.split(",")
    if len(parts) != 2:
        raise argparse.ArgumentTypeError(
            f"Expected two coordinates (X,Y), got: {coords}"
        )
    return ref.strip(), (float(parts[0]), float(parts[1]))


def main():
    parser = argparse.ArgumentParser(
        description="Fix component positions in a KiCad PCB file "
                    "(workaround for SWIG cache staleness)."
    )
    parser.add_argument("pcb_file", help="Path to the .kicad_pcb file")
    parser.add_argument(
        "--positions", metavar="FILE",
        help="JSON file mapping ref -> [x, y]",
    )
    parser.add_argument(
        "--set", dest="sets", action="append", default=[],
        metavar="REF=X,Y",
        help="Set a single component position (can be repeated)",
    )
    parser.add_argument(
        "--dry-run", action="store_true",
        help="Show changes without writing the file",
    )
    args = parser.parse_args()

    # Build corrections dict
    corrections = {}
    if args.positions:
        with open(args.positions, "r") as f:
            raw = json.load(f)
        corrections.update({ref: tuple(pos) for ref, pos in raw.items()})

    for s in args.sets:
        ref, pos = parse_set_arg(s)
        corrections[ref] = pos

    if not corrections:
        print("No corrections specified. Use --positions FILE or --set REF=X,Y")
        sys.exit(1)

    print(f"Applying {len(corrections)} position correction(s) to {args.pcb_file}")

    with open(args.pcb_file, "r") as f:
        pcb = f.read()

    pcb, fixed = fix_component_positions(pcb, corrections)

    if args.dry_run:
        print(f"\n(dry run) Would fix {fixed} component(s) -- no file written")
    else:
        with open(args.pcb_file, "w") as f:
            f.write(pcb)
        print(f"\nFixed {fixed} component position(s)")


if __name__ == "__main__":
    main()
