#!/usr/bin/env python3
"""Comprehensive KiCad PCB fix-up script.

Applies a sequence of board-level repairs that are common when iterating on a
PCB layout.  Each fix step can be toggled independently via command-line flags
or a JSON configuration file.

Fix steps (in order):
    1. Add inner copper layers   -- Insert In1.Cu / In2.Cu for a 4-layer stackup.
    2. Fix board outline         -- Replace Edge.Cuts geometry with target dimensions;
                                    remove stale gr_rect if present.
    3. Fix component positions   -- Move footprints to updated target coordinates
                                    (supplied via JSON config).
    4. Strip traces and vias     -- Remove all routed segments and vias so the board
                                    can be re-imported from a router session file.
    5. Recreate GND zones        -- Delete existing copper zones and recreate GND
                                    fill zones on specified layers at the new board
                                    dimensions.
    6. Import SES routing        -- Parse a Specctra SES file and inject the routed
                                    segments/vias into the PCB.

Usage:
    # Apply all fixes using a JSON config
    python fix_all.py board.kicad_pcb --config fixes.json

    # Only strip traces and reimport SES
    python fix_all.py board.kicad_pcb --ses router_output.ses --skip-layers --skip-outline --skip-positions --skip-zones

    # Show what each step would do without writing
    python fix_all.py board.kicad_pcb --config fixes.json --dry-run

Config JSON format:
    {
        "board_width": 80,
        "board_height": 60,
        "old_board_width": 70,
        "old_board_height": 50,
        "gnd_net_name": "GND",
        "zone_layers": ["F.Cu", "B.Cu", "In1.Cu"],
        "zone_clearance": 0.3,
        "zone_min_thickness": 0.2,
        "zone_thermal_gap": 0.3,
        "zone_thermal_bridge": 0.3,
        "positions": {
            "U1": [10.0, 20.0],
            "R1": [15.0, 25.0]
        }
    }
"""
import argparse
import json
import re
import sys
import uuid as uuid_mod


# ---------------------------------------------------------------------------
# Default configuration (override via --config JSON)
# ---------------------------------------------------------------------------
DEFAULT_CONFIG = {
    # Board outline dimensions (mm)
    "board_width": 100,
    "board_height": 80,
    "old_board_width": None,   # if set, find-and-replace outline coords
    "old_board_height": None,

    # GND zone settings
    "gnd_net_name": "GND",
    "zone_layers": ["F.Cu", "B.Cu"],
    "zone_clearance": 0.3,
    "zone_min_thickness": 0.2,
    "zone_thermal_gap": 0.3,
    "zone_thermal_bridge": 0.3,

    # Component positions: {"REF": [x, y], ...} or {"REF": [x, y, rotation], ...}
    # 2-element entries preserve the existing rotation; 3-element entries
    # override it (degrees, KiCad convention: 0/90/180/270 commonly).
    "positions": {},
}


# ---------------------------------------------------------------------------
# Step 1: Add inner copper layers
# ---------------------------------------------------------------------------

def add_inner_layers(pcb):
    """Insert In1.Cu and In2.Cu between F.Cu and B.Cu for a 4-layer stackup."""
    if '"In1.Cu"' in pcb:
        print("  Inner layers already present -- skipping")
        return pcb
    old = '(0 "F.Cu" signal)\n\t\t(2 "B.Cu" signal)'
    new = ('(0 "F.Cu" signal)\n\t\t(1 "In1.Cu" signal)'
           '\n\t\t(2 "In2.Cu" signal)\n\t\t(31 "B.Cu" signal)')
    if old in pcb:
        pcb = pcb.replace(old, new)
        print("  Added In1.Cu and In2.Cu layers")
    else:
        print("  WARNING: Could not find layer definition to patch")
    return pcb


# ---------------------------------------------------------------------------
# Step 2: Fix board outline
# ---------------------------------------------------------------------------

def fix_outline(pcb, cfg):
    """Remove stale gr_rect and update Edge.Cuts line coordinates."""
    bw = cfg["board_width"]
    bh = cfg["board_height"]
    obw = cfg.get("old_board_width")
    obh = cfg.get("old_board_height")

    # Remove any gr_rect on Edge.Cuts
    pcb = re.sub(r'\t\(gr_rect\n(?:\t\t[^\n]+\n)+\t\)\n', '', pcb)
    print("  Removed gr_rect on Edge.Cuts (if any)")

    if obw is not None and obh is not None:
        # Replace old dimension references with new ones
        pcb = pcb.replace(f'(end {obw} 0)', f'(end {bw} 0)')
        pcb = pcb.replace(
            f'(start {obw} 0)\n\t\t(end {obw} {obh})',
            f'(start {bw} 0)\n\t\t(end {bw} {bh})',
        )
        pcb = pcb.replace(
            f'(start {obw} {obh})\n\t\t(end 0 {obh})',
            f'(start {bw} {bh})\n\t\t(end 0 {bh})',
        )
        pcb = pcb.replace(
            f'(start 0 {obh})\n\t\t(end 0 0)',
            f'(start 0 {bh})\n\t\t(end 0 0)',
        )
        # Catch partial updates
        pcb = pcb.replace(f'(end {obw} {obh})', f'(end {bw} {bh})')
        pcb = pcb.replace(f'(start 0 {obh})', f'(start 0 {bh})')
        print(f"  Fixed board outline: {obw}x{obh} -> {bw}x{bh} mm")
    else:
        print("  Outline dimension replacement skipped (old dimensions not specified)")

    return pcb


# ---------------------------------------------------------------------------
# Step 3: Fix component positions
# ---------------------------------------------------------------------------

def fix_positions(pcb, positions):
    """Move footprints to their target (x, y[, rotation]) coordinates.

    Each entry in `positions` is either:
        ref: (x, y)            -- preserves existing rotation
        ref: (x, y, rotation)  -- explicitly sets rotation (degrees)

    KiCad writes footprint anchors as `(at X Y)` (no rotation) or
    `(at X Y ROT)`. We match both and write back whichever form the new
    value requires.
    """
    fixed = 0
    for ref, target in positions.items():
        if len(target) == 2:
            cx, cy = target
            crot = None  # preserve existing
        elif len(target) == 3:
            cx, cy, crot = target
        else:
            print(f"    WARNING: {ref} has bad position spec {target!r} — expected [x,y] or [x,y,rot]")
            continue

        pattern = (
            r'(\(at )([\d.\-]+) ([\d.\-]+)(?: ([\d.\-]+))?'
            r'([^)]*\)\n\t\t\(descr[^\n]+\n\t\t\(tags[^\n]+\n\t\t\(property "Reference" "'
            + re.escape(ref) + r'")'
        )
        match = re.search(pattern, pcb)
        if not match:
            print(f"    WARNING: {ref} not found with position regex")
            continue

        old_x = float(match.group(2))
        old_y = float(match.group(3))
        old_rot = float(match.group(4)) if match.group(4) else 0.0
        new_rot = crot if crot is not None else old_rot

        changed = (
            abs(old_x - cx) > 0.01
            or abs(old_y - cy) > 0.01
            or (crot is not None and abs(old_rot - new_rot) > 0.01)
        )
        if not changed:
            print(f"    {ref}: already at ({cx},{cy}) rot {old_rot}")
            continue

        old_str = match.group(0)
        # Emit rotation only when non-zero (matches KiCad's writer convention)
        if abs(new_rot) > 0.001:
            # KiCad writes whole-number rotations as ints (e.g. "90"), not "90.0"
            rot_str = f"{int(new_rot)}" if abs(new_rot - round(new_rot)) < 1e-4 else f"{new_rot}"
            replacement = match.group(1) + f"{cx} {cy} {rot_str}"
        else:
            replacement = match.group(1) + f"{cx} {cy}"
        new_str = replacement + match.group(5)
        pcb = pcb.replace(old_str, new_str, 1)
        if crot is not None:
            print(f"    Moved {ref}: ({old_x},{old_y}) rot {old_rot} -> ({cx},{cy}) rot {new_rot}")
        else:
            print(f"    Moved {ref}: ({old_x},{old_y}) -> ({cx},{cy})  (rot {old_rot} preserved)")
        fixed += 1

    print(f"  Fixed {fixed} component positions")
    return pcb


# ---------------------------------------------------------------------------
# Step 4: Strip traces and vias
# ---------------------------------------------------------------------------

def strip_traces(pcb):
    """Remove all segment and via objects from the PCB."""
    seg_before = len(re.findall(r'\t\(segment\b', pcb))
    via_before = len(re.findall(r'\t\(via\b', pcb))
    pcb = re.sub(r'\t\(segment\n(?:\t\t[^\n]+\n)+\t\)\n', '', pcb)
    pcb = re.sub(r'\t\(via\n(?:\t\t[^\n]+\n)+\t\)\n', '', pcb)
    pcb = re.sub(r'\t\(segment [^\n]+\n', '', pcb)
    pcb = re.sub(r'\t\(via [^\n]+\n', '', pcb)
    print(f"  Stripped {seg_before} segments, {via_before} vias")
    return pcb


# ---------------------------------------------------------------------------
# Step 5: Recreate GND zones
# ---------------------------------------------------------------------------

def recreate_zones(pcb, cfg):
    """Remove all existing zones and add GND fill zones for the configured layers."""
    pcb = re.sub(r'\t\(zone\n(?:.*?\n)*?\t\)\n', '', pcb)
    print("  Removed old zones")

    # Find GND net number
    gnd_net_match = re.search(r'\(net (\d+) "' + re.escape(cfg["gnd_net_name"]) + r'"\)', pcb)
    gnd_net = gnd_net_match.group(1) if gnd_net_match else "1"
    print(f"  GND net number: {gnd_net}")

    bw = cfg["board_width"]
    bh = cfg["board_height"]
    clr = cfg["zone_clearance"]
    min_t = cfg["zone_min_thickness"]
    tgap = cfg["zone_thermal_gap"]
    tbridge = cfg["zone_thermal_bridge"]
    margin = 0.025  # small overshoot to ensure full coverage

    zone_text = ""
    for layer in cfg["zone_layers"]:
        uid = str(uuid_mod.uuid4())
        zone_text += (
            f'\t(zone\n'
            f'\t\t(net {gnd_net})\n'
            f'\t\t(net_name "{cfg["gnd_net_name"]}")\n'
            f'\t\t(layer "{layer}")\n'
            f'\t\t(uuid "{uid}")\n'
            f'\t\t(hatch edge 0.5)\n'
            f'\t\t(connect_pads\n'
            f'\t\t\t(clearance {clr})\n'
            f'\t\t)\n'
            f'\t\t(min_thickness {min_t})\n'
            f'\t\t(filled_areas_thickness no)\n'
            f'\t\t(fill yes\n'
            f'\t\t\t(thermal_gap {tgap})\n'
            f'\t\t\t(thermal_bridge_width {tbridge})\n'
            f'\t\t)\n'
            f'\t\t(polygon\n'
            f'\t\t\t(pts\n'
            f'\t\t\t\t(xy {-margin} {-margin}) (xy {bw + margin} {-margin})'
            f' (xy {bw + margin} {bh + margin}) (xy {-margin} {bh + margin})\n'
            f'\t\t\t)\n'
            f'\t\t)\n'
            f'\t)\n'
        )

    last_paren = pcb.rfind('\n)')
    pcb = pcb[:last_paren] + '\n' + zone_text + pcb[last_paren:]
    print(f"  Added {len(cfg['zone_layers'])} GND zones: {', '.join(cfg['zone_layers'])}")
    return pcb


# ---------------------------------------------------------------------------
# Step 6: Import SES routing
# ---------------------------------------------------------------------------

def ses_to_mm(val):
    """Convert a Specctra SES coordinate (in 0.1-micron units) to mm."""
    return round(int(val) / 10000, 6)


def import_ses(pcb, ses_path):
    """Parse a Specctra SES file and inject segments/vias into the PCB."""
    with open(ses_path, "r") as f:
        ses = f.read()

    net_pattern = r'\(net (\S+)\n(.*?)\n      \)'
    net_blocks = re.findall(net_pattern, ses, re.DOTALL)

    wire_pattern = r'\(path (\S+) (\d+)\n\s+([\d\s\n-]+?)\s*\)'
    via_pattern = r'\(via "?Via\[0-\d\]_(\d+):(\d+)_um"? (\d+) (-?\d+)\s*\)'

    segments = []
    vias = []

    for net_name, net_content in net_blocks:
        clean_name = net_name.strip('"')
        for m in re.finditer(wire_pattern, net_content):
            layer = m.group(1)
            width_mm = round(int(m.group(2)) / 10000, 4)
            coords = m.group(3).split()
            points = []
            for i in range(0, len(coords), 2):
                x = ses_to_mm(coords[i])
                y = -ses_to_mm(coords[i + 1])
                points.append((x, y))
            for i in range(len(points) - 1):
                x1, y1 = points[i]
                x2, y2 = points[i + 1]
                segments.append((clean_name, layer, width_mm, x1, y1, x2, y2))
        for m in re.finditer(via_pattern, net_content):
            via_diam = int(m.group(1))
            via_drill = int(m.group(2))
            x = ses_to_mm(m.group(3))
            y = -ses_to_mm(m.group(4))
            size_mm = round(via_diam / 1000, 4)
            drill_mm = round(via_drill / 1000, 4)
            vias.append((clean_name, x, y, size_mm, drill_mm))

    print(f"  SES: {len(segments)} segments, {len(vias)} vias from {len(net_blocks)} nets")

    new_traces = ""
    for net_name, layer, width, x1, y1, x2, y2 in segments:
        uid = str(uuid_mod.uuid4())
        new_traces += (
            f'\t(segment\n'
            f'\t\t(start {x1} {y1})\n'
            f'\t\t(end {x2} {y2})\n'
            f'\t\t(width {width})\n'
            f'\t\t(layer "{layer}")\n'
            f'\t\t(net "{net_name}")\n'
            f'\t\t(uuid "{uid}")\n'
            f'\t)\n'
        )
    for net_name, x, y, size, drill in vias:
        uid = str(uuid_mod.uuid4())
        new_traces += (
            f'\t(via\n'
            f'\t\t(at {x} {y})\n'
            f'\t\t(size {size})\n'
            f'\t\t(drill {drill})\n'
            f'\t\t(layers "F.Cu" "B.Cu")\n'
            f'\t\t(net "{net_name}")\n'
            f'\t\t(uuid "{uid}")\n'
            f'\t)\n'
        )

    last_paren = pcb.rfind('\n)')
    pcb = pcb[:last_paren] + '\n' + new_traces + pcb[last_paren:]
    print(f"  Imported {len(segments)} segments + {len(vias)} vias")
    return pcb


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------

def parse_args():
    p = argparse.ArgumentParser(
        description="Comprehensive KiCad PCB fix-up: layers, outline, positions, zones, SES import.",
    )
    p.add_argument("pcb_file", help="Path to the .kicad_pcb file")
    p.add_argument("--config", type=str, default=None,
                   help="JSON config file (see module docstring for format)")
    p.add_argument("--ses", type=str, default=None,
                   help="Path to Specctra SES file to import")
    p.add_argument("--skip-layers", action="store_true", help="Skip adding inner layers")
    p.add_argument("--skip-outline", action="store_true", help="Skip fixing board outline")
    p.add_argument("--skip-positions", action="store_true", help="Skip fixing component positions")
    p.add_argument("--skip-strip", action="store_true", help="Skip stripping existing traces/vias")
    p.add_argument("--skip-zones", action="store_true", help="Skip recreating GND zones")
    p.add_argument("--skip-ses", action="store_true", help="Skip SES import even if --ses is given")
    p.add_argument("--dry-run", action="store_true", help="Parse and report but do not write changes")
    return p.parse_args()


def main():
    args = parse_args()

    # Load config
    cfg = dict(DEFAULT_CONFIG)
    if args.config:
        with open(args.config) as f:
            user_cfg = json.load(f)
        cfg.update(user_cfg)
        # Normalize positions: JSON gives lists, we need them as tuples
        if "positions" in cfg:
            cfg["positions"] = {ref: tuple(xy) for ref, xy in cfg["positions"].items()}

    with open(args.pcb_file, "r") as f:
        pcb = f.read()

    # Step 1
    if not args.skip_layers:
        print("[Step 1] Add inner copper layers")
        pcb = add_inner_layers(pcb)

    # Step 2
    if not args.skip_outline:
        print("[Step 2] Fix board outline")
        pcb = fix_outline(pcb, cfg)

    # Step 3
    if not args.skip_positions and cfg["positions"]:
        print("[Step 3] Fix component positions")
        pcb = fix_positions(pcb, cfg["positions"])

    # Step 4
    if not args.skip_strip:
        print("[Step 4] Strip traces and vias")
        pcb = strip_traces(pcb)

    # Step 5
    if not args.skip_zones:
        print("[Step 5] Recreate GND zones")
        pcb = recreate_zones(pcb, cfg)

    # Step 6
    ses_path = args.ses
    if ses_path and not args.skip_ses:
        print("[Step 6] Import SES routing")
        pcb = import_ses(pcb, ses_path)

    # Verify paren balance
    opens = pcb.count('(')
    closes = pcb.count(')')
    print(f"\nParens balanced: {opens == closes} ({opens}/{closes})")

    if args.dry_run:
        print("[dry-run] No changes written.")
        return

    with open(args.pcb_file, "w") as f:
        f.write(pcb)
    print(f"PCB saved to {args.pcb_file}")


if __name__ == "__main__":
    main()
