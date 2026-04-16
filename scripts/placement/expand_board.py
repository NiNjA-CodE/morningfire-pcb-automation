#!/usr/bin/env python3
"""Expand a KiCad PCB board outline and optionally move components.

Performs three operations on a .kicad_pcb file:
  1. Updates the board outline (Edge.Cuts) from old dimensions to new dimensions.
  2. Updates zone (copper pour) boundaries to match the new board size.
  3. Moves listed components to new positions.
  4. Optionally strips all traces and vias (useful before re-routing).

The board outline is assumed to be a rectangle starting at the origin (0, 0).
Zone boundaries are assumed to extend 0.025 mm beyond the board edge on each side.

Usage:
    # Expand from 58x50 to 65x55, move components, strip traces:
    python expand_board.py board.kicad_pcb \\
        --old-width 58 --old-height 50 \\
        --new-width 65 --new-height 55 \\
        --moves moves.json --strip-traces

    # Just resize the board outline and zones (no component moves):
    python expand_board.py board.kicad_pcb \\
        --old-width 50 --old-height 50 \\
        --new-width 60 --new-height 60

Moves JSON format:
    {
        "U1": [20.0, 30.0],
        "R1": [15.0, 25.0]
    }
"""

import argparse
import json
import re
import sys


def build_outline_replacements(old_w, old_h, new_w, new_h):
    """Generate (old_string, new_string) pairs for rectangular board outline."""
    return [
        (f"(end {old_w} 0)",       f"(end {new_w} 0)"),        # top edge
        (f"(end {old_w} {old_h})", f"(end {new_w} {new_h})"),   # diagonal / right-bottom
        (f"(start {old_w} 0)",     f"(start {new_w} 0)"),       # right edge start
        (f"(start {old_w} {old_h})", f"(start {new_w} {new_h})"),  # bottom-right
        (f"(start 0 {old_h})",     f"(start 0 {new_h})"),       # left edge bottom
        (f"(end 0 {old_h})",       f"(end 0 {new_h})"),         # left edge bottom end
    ]


def build_zone_replacements(old_w, old_h, new_w, new_h, margin=0.025):
    """Generate zone boundary replacement strings.

    KiCad zones typically extend slightly beyond the board edge.
    """
    def fmt(v):
        return f"{v:.3f}" if v != int(v) else f"{v}"

    old_zone = (
        f"(xy -{margin} -{margin}) "
        f"(xy {old_w + margin} -{margin}) "
        f"(xy {old_w + margin} {old_h + margin}) "
        f"(xy -{margin} {old_h + margin})"
    )
    new_zone = (
        f"(xy -{margin} -{margin}) "
        f"(xy {new_w + margin} -{margin}) "
        f"(xy {new_w + margin} {new_h + margin}) "
        f"(xy -{margin} {new_h + margin})"
    )
    return old_zone, new_zone


def move_components(pcb, moves):
    """Move components to new positions.

    Uses KiCad 7/8 file format where the reference property follows the
    footprint's (at ...) and (descr ...) lines.

    Returns (modified_pcb_text, move_count).
    """
    moved = 0
    for ref, (nx, ny) in moves.items():
        pattern = (
            r'(\(at )([\d.]+) ([\d.]+)'
            r'([^)]*\)\n\t\t\(descr[^\n]+\n\t\t\(tags[^\n]+\n\t\t\(property "Reference" "'
            + re.escape(ref) + r'")'
        )
        match = re.search(pattern, pcb)
        if match:
            old_x, old_y = float(match.group(2)), float(match.group(3))
            if abs(old_x - nx) > 0.01 or abs(old_y - ny) > 0.01:
                old_str = match.group(0)
                new_str = match.group(1) + f"{nx} {ny}" + match.group(4)
                pcb = pcb.replace(old_str, new_str, 1)
                print(f"  Moved {ref}: ({old_x},{old_y}) -> ({nx},{ny})")
                moved += 1
            else:
                print(f"  {ref}: already at ({nx},{ny})")
        else:
            print(f"  WARNING: {ref} not found in PCB file!")
    return pcb, moved


def strip_traces(pcb):
    """Remove all trace segments and vias from the PCB text.

    Returns (modified_pcb_text, segment_count, via_count).
    """
    seg_count = len(re.findall(r'\(segment\n', pcb))
    via_count = len(re.findall(r'\(via\n', pcb))
    pcb = re.sub(r'\t\(segment\n.*?\t\)\n', '', pcb, flags=re.DOTALL)
    pcb = re.sub(r'\t\(via\n.*?\t\)\n', '', pcb, flags=re.DOTALL)
    return pcb, seg_count, via_count


def main():
    parser = argparse.ArgumentParser(
        description="Expand a KiCad PCB board and optionally move components."
    )
    parser.add_argument("pcb_file", help="Path to the .kicad_pcb file")
    parser.add_argument("--old-width", type=float, required=True,
                        help="Current board width in mm")
    parser.add_argument("--old-height", type=float, required=True,
                        help="Current board height in mm")
    parser.add_argument("--new-width", type=float, required=True,
                        help="Target board width in mm")
    parser.add_argument("--new-height", type=float, required=True,
                        help="Target board height in mm")
    parser.add_argument("--moves", metavar="FILE",
                        help="JSON file mapping ref -> [new_x, new_y]")
    parser.add_argument("--strip-traces", action="store_true",
                        help="Remove all traces and vias (for re-routing)")
    parser.add_argument("--zone-margin", type=float, default=0.025,
                        help="Zone boundary margin in mm (default: 0.025)")
    parser.add_argument("--dry-run", action="store_true",
                        help="Print changes without writing the file")
    args = parser.parse_args()

    with open(args.pcb_file, "r") as f:
        pcb = f.read()

    # 1. Update board outline
    outline_changes = build_outline_replacements(
        args.old_width, args.old_height, args.new_width, args.new_height
    )
    for old, new in outline_changes:
        pcb = pcb.replace(old, new, 1)
    print(f"Board outline: {args.old_width}x{args.old_height} -> "
          f"{args.new_width}x{args.new_height} mm")

    # 2. Update zone boundaries
    old_zone, new_zone = build_zone_replacements(
        args.old_width, args.old_height,
        args.new_width, args.new_height,
        args.zone_margin,
    )
    zone_count = pcb.count(old_zone)
    pcb = pcb.replace(old_zone, new_zone)
    print(f"Updated {zone_count} zone boundary/boundaries")

    # 3. Move components (if requested)
    if args.moves:
        with open(args.moves, "r") as f:
            moves_raw = json.load(f)
        moves = {ref: tuple(pos) for ref, pos in moves_raw.items()}
        pcb, moved = move_components(pcb, moves)
        print(f"Moved {moved} component(s)")

    # 4. Strip traces (if requested)
    if args.strip_traces:
        pcb, seg, via = strip_traces(pcb)
        print(f"Stripped {seg} segment(s), {via} via(s)")

    # Write result
    if args.dry_run:
        print("\n(dry run -- no file written)")
    else:
        with open(args.pcb_file, "w") as f:
            f.write(pcb)
        print(f"\nBoard expansion complete: {args.pcb_file}")


if __name__ == "__main__":
    main()
