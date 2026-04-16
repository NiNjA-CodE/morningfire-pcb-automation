#!/usr/bin/env python3
"""Fix component positions in a Specctra DSN file and configure net classes.

When exporting a KiCad PCB to DSN format for autorouting (e.g., Freerouting),
the exported positions may be stale due to the SWIG cache issue (see
fix_positions.py). This script patches the DSN file to restore correct
positions, updates board/plane boundaries, configures net classes, and
optionally clears the wiring section.

DSN coordinate system:
  - Units are micrometers (mm * 1000).
  - Y axis is negated relative to KiCad (y_dsn = -y_kicad * 1000).

Usage:
    # Fix positions and add net classes:
    python fix_dsn_positions.py board.dsn \\
        --positions corrections.json \\
        --board-width 80 --board-height 60 \\
        --net-classes net_classes.json

    # Just fix positions (no net class changes):
    python fix_dsn_positions.py board.dsn --positions corrections.json

    # Clear wiring section (before re-routing):
    python fix_dsn_positions.py board.dsn --clear-wiring

Positions JSON format (same as fix_positions.py -- KiCad mm coordinates):
    {
        "U1": [10.0, 15.0],
        "R1": [20.0, 25.0]
    }

Net classes JSON format:
    {
        "Power": {
            "nets": ["VCC", "VIN", "5V"],
            "width": 500,
            "clearance": 300,
            "via": "Via[0-3]_800:400_um"
        },
        "Signal": {
            "nets": ["SDA", "SCL"],
            "width": 250,
            "clearance": 300,
            "via": "Via[0-3]_600:300_um"
        }
    }
"""

import argparse
import json
import re
import sys


def fix_dsn_positions(dsn_text, corrections):
    """Fix component placement positions in DSN text.

    Converts KiCad mm coordinates to DSN micrometers with negated Y.

    Returns (modified_text, fix_count).
    """
    fixed = 0
    for ref, (x_mm, y_mm) in corrections.items():
        x_um = int(round(x_mm * 1000))
        y_um = int(round(-y_mm * 1000))
        pattern = rf'(\(place {re.escape(ref)} )\d+ -?\d+( front \d+)'
        dsn_text, count = re.subn(pattern, rf'\g<1>{x_um} {y_um}\2', dsn_text)
        if count:
            fixed += count
    return dsn_text, fixed


def fix_dsn_boundaries(dsn_text, old_w, old_h, new_w, new_h):
    """Update board and plane boundary coordinates in DSN text.

    DSN boundary coords use um with 50 um margin (e.g., 80mm -> 80050).
    Plane polygon coords use 25 um margin (e.g., 80mm -> 80025).
    """
    # Board boundary
    old_w_bnd = int(old_w * 1000 + 50)
    old_h_bnd = int(old_h * 1000 + 50)
    new_w_bnd = int(new_w * 1000 + 50)
    new_h_bnd = int(new_h * 1000 + 50)

    dsn_text = dsn_text.replace(f'{old_w_bnd} -{old_h_bnd}', f'{new_w_bnd} -{new_h_bnd}')
    dsn_text = dsn_text.replace(f'{old_w_bnd} 50', f'{new_w_bnd} 50')

    # Plane polygon boundaries
    old_w_plane = int(old_w * 1000 + 25)
    old_h_plane = int(old_h * 1000 + 25)
    new_w_plane = int(new_w * 1000 + 25)
    new_h_plane = int(new_h * 1000 + 25)

    dsn_text = re.sub(
        rf'(polygon [A-Za-z._]+ 0\s+-25 25\s+){old_w_plane}( 25)',
        rf'\g<1>{new_w_plane}\2',
        dsn_text,
    )
    dsn_text = re.sub(
        rf'{old_w_plane} -\d+(\s+-25 -)\d+',
        rf'{new_w_plane} -{new_h_plane}\g<1>{new_h_plane}',
        dsn_text,
    )
    return dsn_text


def clear_wiring(dsn_text):
    """Remove all routed wiring from the DSN file."""
    return re.sub(r'\(wiring\n(?:.*\n)*?\s*\)', '(wiring\n  )', dsn_text)


def add_net_classes(dsn_text, net_classes):
    """Add net class definitions to the DSN file.

    Moves listed nets out of kicad_default and creates new class blocks.

    Args:
        dsn_text: DSN file contents.
        net_classes: Dict mapping class_name -> {nets: [...], width: int,
                     clearance: int, via: str}.

    Returns modified DSN text.
    """
    # Collect all nets that belong to custom classes
    custom_nets = set()
    for cls_info in net_classes.values():
        custom_nets.update(cls_info.get("nets", []))

    # Remove custom nets from kicad_default class
    class_match = re.search(
        r'(\(class kicad_default )(.*?)(\n\s+\(circuit)',
        dsn_text,
        re.DOTALL,
    )
    if class_match:
        nets_text = class_match.group(2)
        all_nets = re.findall(r'"[^"]+"|\S+', nets_text)
        default_nets = [n for n in all_nets if n.strip('"') not in custom_nets]
        dsn_text = (
            dsn_text[:class_match.start(2)]
            + ' '.join(default_nets)
            + dsn_text[class_match.end(2):]
        )

    # Build via padstack and class blocks
    via_padstacks = set()
    class_blocks = []
    for cls_name, cls_info in net_classes.items():
        via_name = cls_info.get("via", "Via[0-3]_600:300_um")
        via_padstacks.add(via_name)

        nets_str = ' '.join(cls_info["nets"])
        width = cls_info.get("width", 250)
        clearance = cls_info.get("clearance", 200)

        class_blocks.append(
            f'    (class {cls_name} {nets_str}\n'
            f'      (circuit\n'
            f'        (use_via "{via_name}")\n'
            f'      )\n'
            f'      (rule\n'
            f'        (width {width})\n'
            f'        (clearance {clearance})\n'
            f'      )\n'
            f'    )'
        )

    # Add via padstacks (extract diameter from name if possible)
    for via_name in via_padstacks:
        # Try to parse "Via[0-3]_800:400_um" -> diameter 800
        m = re.match(r'Via\[\d+-\d+\]_(\d+):', via_name)
        diameter = int(m.group(1)) if m else 600
        padstack = (
            f'    (padstack "{via_name}"\n'
            f'      (shape\n'
            f'        (circle F.Cu {diameter} 0 0)\n'
            f'      )\n'
            f'      (shape\n'
            f'        (circle B.Cu {diameter} 0 0)\n'
            f'      )\n'
            f'      (attach off)\n'
            f'    )'
        )
        dsn_text = dsn_text.replace(
            '(attach off)\n    )\n    (network',
            f'(attach off)\n    )\n{padstack}\n    (network',
            1,
        )

    # Insert class blocks before the wiring section
    all_classes = '\n'.join(class_blocks)
    dsn_text = dsn_text.replace(
        '    )\n  )\n  (wiring',
        f'    )\n{all_classes}\n  )\n  (wiring',
        1,
    )

    return dsn_text


def main():
    parser = argparse.ArgumentParser(
        description="Fix component positions and net classes in a Specctra DSN file."
    )
    parser.add_argument("dsn_file", help="Path to the .dsn file")
    parser.add_argument(
        "--positions", metavar="FILE",
        help="JSON file mapping ref -> [x_mm, y_mm]",
    )
    parser.add_argument(
        "--board-width", type=float,
        help="New board width in mm (for boundary fix)",
    )
    parser.add_argument(
        "--board-height", type=float,
        help="New board height in mm (for boundary fix)",
    )
    parser.add_argument(
        "--old-width", type=float,
        help="Old board width in mm (required with --board-width)",
    )
    parser.add_argument(
        "--old-height", type=float,
        help="Old board height in mm (required with --board-height)",
    )
    parser.add_argument(
        "--net-classes", metavar="FILE",
        help="JSON file defining net classes to add",
    )
    parser.add_argument(
        "--clear-wiring", action="store_true",
        help="Remove all existing wiring (before re-routing)",
    )
    parser.add_argument(
        "--dry-run", action="store_true",
        help="Show changes without writing the file",
    )
    args = parser.parse_args()

    with open(args.dsn_file, "r") as f:
        dsn = f.read()

    # 1. Fix positions
    if args.positions:
        with open(args.positions, "r") as f:
            raw = json.load(f)
        corrections = {ref: tuple(pos) for ref, pos in raw.items()}
        dsn, fixed = fix_dsn_positions(dsn, corrections)
        print(f"Fixed {fixed} component position(s)")

    # 2. Fix board/plane boundaries
    if args.board_width and args.board_height:
        old_w = args.old_width or args.board_width
        old_h = args.old_height or args.board_height
        dsn = fix_dsn_boundaries(dsn, old_w, old_h, args.board_width, args.board_height)
        print(f"Updated boundaries to {args.board_width}x{args.board_height} mm")

    # 3. Clear wiring
    if args.clear_wiring:
        dsn = clear_wiring(dsn)
        print("Cleared wiring section")

    # 4. Add net classes
    if args.net_classes:
        if 'class Power' in dsn or 'class Signal' in dsn:
            print("Net classes already present -- skipping (remove manually to re-add)")
        else:
            with open(args.net_classes, "r") as f:
                net_classes = json.load(f)
            dsn = add_net_classes(dsn, net_classes)
            print(f"Added {len(net_classes)} net class(es)")

    # Write result
    if args.dry_run:
        print("\n(dry run) No file written")
    else:
        with open(args.dsn_file, "w") as f:
            f.write(dsn)
        print(f"\nDSN file updated: {args.dsn_file}")


if __name__ == "__main__":
    main()
