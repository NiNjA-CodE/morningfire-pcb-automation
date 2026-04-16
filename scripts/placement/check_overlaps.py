#!/usr/bin/env python3
"""Check courtyard overlaps between PCB components using approximate footprint sizes.

This script detects physical overlap between component courtyards and flags
any components that extend past the board edge. It works by comparing
axis-aligned bounding boxes derived from known footprint courtyard dimensions.

Usage:
    # Use a JSON positions file:
    python check_overlaps.py --positions positions.json --board-width 65 --board-height 55

    # Use inline component definitions (for quick checks):
    python check_overlaps.py --board-width 50 --board-height 40

    # Auto-extract positions from a KiCad PCB file (requires sexpdata):
    python check_overlaps.py --pcb myboard.kicad_pcb

Positions JSON format:
    {
        "U1": [10.0, 15.0, "SOIC-8"],
        "R1": [20.0, 10.0, "R_0805"],
        "C1": [25.0, 10.0, "C_0805"]
    }

Each entry maps a reference designator to [x_mm, y_mm, footprint_type].
The footprint_type must match a key in the COURTYARD lookup table.
"""

import argparse
import json
import re
import sys

# ---------------------------------------------------------------------------
# Approximate courtyard half-sizes for common footprint types.
# Format: footprint_name -> (offset_x, offset_y, half_width, half_height)
# Offsets are from the component center; half-sizes define the bounding box.
# Add or override entries as needed for your library.
# ---------------------------------------------------------------------------
COURTYARD = {
    # --- ICs ---
    'SOIC-8':               (0, 0, 3.7, 2.8),
    'SOIC-14':              (0, 0, 4.5, 4.5),
    'SOIC-16':              (0, 0, 5.0, 5.0),
    'SOIC-18W':             (0, 0, 5.0, 6.2),
    'TSSOP-20':             (0, 0, 3.5, 3.5),
    'QFP-32':               (0, 0, 5.5, 5.5),
    'QFN-32':               (0, 0, 3.0, 3.0),
    'SOT-23':               (0, 0, 1.5, 1.7),
    'SOT-23-5':             (0, 0, 1.8, 1.7),
    'SOT-23-6':             (0, 0, 2.0, 1.5),
    'SOT-223':              (0, 0, 4.0, 2.5),

    # --- Passives ---
    'R_0402':               (0, 0, 0.8, 0.6),
    'R_0603':               (0, 0, 1.2, 0.8),
    'R_0805':               (0, 0, 1.5, 1.0),
    'R_1206':               (0, 0, 2.0, 1.25),
    'C_0402':               (0, 0, 0.8, 0.6),
    'C_0603':               (0, 0, 1.2, 0.8),
    'C_0805':               (0, 0, 1.5, 1.0),
    'C_1206':               (0, 0, 2.0, 1.25),

    # --- Diodes ---
    'SOD-123':              (0, 0, 2.0, 1.0),
    'SMA_Diode':            (0, 0, 3.0, 1.2),
    'SMB_Diode':            (0, 0, 3.3, 1.5),

    # --- LEDs ---
    'LED_0805':             (0, 0, 1.5, 1.0),
    'WS2812B_5050':         (0, 0, 3.5, 2.5),

    # --- Connectors ---
    'USB_C_16pin':          (0, 0, 4.5, 4.5),
    'MicroSD_Socket':       (0, 0, 7.8, 5.5),
    'PinHeader_1x04':       (0, 0, 1.5, 5.5),
    'PinHeader_2x05':       (0, 0, 3.5, 7.0),

    # --- Inductors ---
    'Inductor_SMD_12x12':   (0, 0, 6.5, 6.5),
    'Inductor_SMD_6x6':     (0, 0, 3.5, 3.5),

    # --- Switches ---
    'SW_Push_6mm':          (0, 0, 4.5, 3.5),
    'SW_Slide_SPDT':        (0, 0, 5.0, 2.5),

    # --- Misc ---
    'PTC_1812':             (0, 0, 3.0, 2.0),
    'Crystal_HC49_SMD':     (0, 0, 7.0, 3.0),
}

# ---------------------------------------------------------------------------
# Example component positions (replace with your own or load from file/PCB).
# Format: reference -> (x_mm, y_mm, footprint_type)
# ---------------------------------------------------------------------------
EXAMPLE_COMPONENTS = {
    'U1': (10.0, 15.0, 'SOIC-8'),
    'R1': (20.0, 10.0, 'R_0805'),
    'R2': (22.0, 10.0, 'R_0805'),
    'C1': (25.0, 10.0, 'C_0805'),
    'C2': (25.0, 13.0, 'C_0805'),
}


def get_bounds(components, ref):
    """Return the (x_min, y_min, x_max, y_max) courtyard bounding box."""
    x, y, fp = components[ref]
    ox, oy, hw, hh = COURTYARD.get(fp, (0, 0, 1.5, 1.0))
    return (x + ox - hw, y + oy - hh, x + ox + hw, y + oy + hh)


def find_overlaps(components):
    """Return a list of (ref_a, ref_b, overlap_x_mm, overlap_y_mm) tuples."""
    overlaps = []
    refs = sorted(components.keys())
    for i in range(len(refs)):
        a = get_bounds(components, refs[i])
        for j in range(i + 1, len(refs)):
            b = get_bounds(components, refs[j])
            if a[0] < b[2] and a[2] > b[0] and a[1] < b[3] and a[3] > b[1]:
                ox = min(a[2], b[2]) - max(a[0], b[0])
                oy = min(a[3], b[3]) - max(a[1], b[1])
                overlaps.append((refs[i], refs[j], ox, oy))
    return overlaps


def find_boundary_violations(components, board_width, board_height, margin=0.2):
    """Return refs whose courtyard extends past the board edge."""
    violations = []
    for ref in sorted(components.keys()):
        a = get_bounds(components, ref)
        if a[0] < -margin or a[1] < -margin or a[2] > board_width + margin or a[3] > board_height + margin:
            violations.append((ref, a))
    return violations


def load_positions_json(path):
    """Load component positions from a JSON file.

    Expected format: {"REF": [x, y, "footprint_type"], ...}
    """
    with open(path, "r") as f:
        raw = json.load(f)
    return {ref: tuple(vals) for ref, vals in raw.items()}


def extract_positions_from_pcb(pcb_path):
    """Extract component positions from a KiCad .kicad_pcb file.

    Parses footprint blocks to find reference designators, positions,
    and footprint library names. This is a regex-based best-effort
    extraction -- for complex boards, consider using the KiCad Python API.
    """
    with open(pcb_path, "r") as f:
        pcb = f.read()

    components = {}
    # Match footprint blocks: (footprint "Library:Name" ... (at X Y ...) ... (property "Reference" "REF") ...)
    fp_pattern = re.compile(
        r'\(footprint "([^"]+)".*?\(at ([\d.]+) ([\d.]+).*?\(property "Reference" "([^"]+)"',
        re.DOTALL,
    )
    for m in fp_pattern.finditer(pcb):
        full_fp = m.group(1)       # e.g. "Resistor_SMD:R_0805_2012Metric"
        x = float(m.group(2))
        y = float(m.group(3))
        ref = m.group(4)

        # Extract short footprint name (after the colon, strip size suffix)
        fp_short = full_fp.split(":")[-1] if ":" in full_fp else full_fp
        # Try to match against COURTYARD keys
        matched_fp = fp_short
        for key in COURTYARD:
            if key in fp_short:
                matched_fp = key
                break

        components[ref] = (x, y, matched_fp)

    return components


def main():
    parser = argparse.ArgumentParser(
        description="Check courtyard overlaps between PCB components."
    )
    parser.add_argument(
        "--pcb", metavar="FILE",
        help="Path to a .kicad_pcb file to auto-extract positions from",
    )
    parser.add_argument(
        "--positions", metavar="FILE",
        help="Path to a JSON file with component positions",
    )
    parser.add_argument(
        "--board-width", type=float, default=100.0,
        help="Board width in mm (default: 100)",
    )
    parser.add_argument(
        "--board-height", type=float, default=100.0,
        help="Board height in mm (default: 100)",
    )
    parser.add_argument(
        "--margin", type=float, default=0.2,
        help="Allowed overhang past board edge in mm (default: 0.2)",
    )
    args = parser.parse_args()

    # Determine component set
    if args.pcb:
        components = extract_positions_from_pcb(args.pcb)
        print(f"Extracted {len(components)} components from {args.pcb}")
    elif args.positions:
        components = load_positions_json(args.positions)
        print(f"Loaded {len(components)} components from {args.positions}")
    else:
        components = EXAMPLE_COMPONENTS
        print("Using built-in example components (pass --pcb or --positions for real data)")

    if not components:
        print("No components found.")
        sys.exit(1)

    # Check overlaps
    overlaps = find_overlaps(components)
    if overlaps:
        print(f"\nFound {len(overlaps)} overlap(s):")
        for r1, r2, ox, oy in sorted(overlaps):
            print(f"  {r1:6s} x {r2:6s}  overlap=({ox:.1f}, {oy:.1f}) mm")
    else:
        print("\nNO OVERLAPS -- layout is clean!")

    # Check board boundary
    violations = find_boundary_violations(
        components, args.board_width, args.board_height, args.margin
    )
    if violations:
        print(f"\nBoard boundary violations ({args.board_width}x{args.board_height} mm):")
        for ref, (x0, y0, x1, y1) in violations:
            print(f"  {ref} extends past edge: ({x0:.1f},{y0:.1f})-({x1:.1f},{y1:.1f})")

    # Exit code: non-zero if any problems found
    if overlaps or violations:
        sys.exit(1)


if __name__ == "__main__":
    main()
