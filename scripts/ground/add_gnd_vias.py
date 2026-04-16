#!/usr/bin/env python3
"""Add GND stitching vias to a KiCad PCB with comprehensive collision checking.

Strategy:
    1. Parse ALL existing copper obstacles (segments, vias, pads) on every layer.
    2. Accept a list of "targeted" placement regions (e.g. near specific GND pads)
       and attempt to place vias in a small grid around each target center.
    3. Optionally place additional "scattered" vias on a regular grid across the
       entire board to bridge GND zone fragments.
    4. Every candidate is checked against all copper on all layers because a
       through-hole via penetrates the full stackup.

Collision model:
    - Segments: point-to-segment distance >= via_radius + trace_half_width + clearance
    - Vias:     center-to-center distance >= via_radius + existing_via_radius + clearance
    - Pads:     center-to-center distance >= via_radius + pad_half_size + clearance
    - Already-placed new vias are also checked to avoid self-overlap.

Usage examples:
    # Minimal: just a PCB file, uses defaults
    python add_gnd_vias.py board.kicad_pcb

    # Custom via geometry
    python add_gnd_vias.py board.kicad_pcb --via-size 0.8 --via-drill 0.4

    # Targets from JSON file (see --help for format)
    python add_gnd_vias.py board.kicad_pcb --targets targets.json

    # Disable scattered grid
    python add_gnd_vias.py board.kicad_pcb --no-scatter
"""
import argparse
import json
import math
import re
import sys
import uuid as uuid_mod


# ---------------------------------------------------------------------------
# Geometry helpers
# ---------------------------------------------------------------------------

def point_to_segment_dist(px, py, x1, y1, x2, y2):
    """Return the shortest distance from point (px, py) to the line segment
    defined by endpoints (x1, y1)-(x2, y2)."""
    dx, dy = x2 - x1, y2 - y1
    if dx == 0 and dy == 0:
        return math.hypot(px - x1, py - y1)
    t = max(0, min(1, ((px - x1) * dx + (py - y1) * dy) / (dx * dx + dy * dy)))
    proj_x = x1 + t * dx
    proj_y = y1 + t * dy
    return math.hypot(px - proj_x, py - proj_y)


# ---------------------------------------------------------------------------
# PCB parsing
# ---------------------------------------------------------------------------

def parse_segments(pcb):
    """Extract all routed segments (traces) from the PCB text."""
    pattern = re.compile(
        r'\(segment\n\t\t\(start ([\d.]+) ([\d.]+)\)\n\t\t\(end ([\d.]+) ([\d.]+)\)'
        r'\n\t\t\(width ([\d.]+)\)\n\t\t\(layer "([^"]+)"\)\n\t\t\(net "([^"]+)"\)',
        re.MULTILINE,
    )
    segments = []
    for m in pattern.finditer(pcb):
        segments.append((
            float(m.group(1)), float(m.group(2)),
            float(m.group(3)), float(m.group(4)),
            float(m.group(5)), m.group(6), m.group(7),
        ))
    return segments


def parse_vias(pcb):
    """Extract all existing vias from the PCB text."""
    pattern = re.compile(
        r'\(via\n\t\t\(at ([\d.]+) ([\d.]+)\)\n\t\t\(size ([\d.]+)\)'
        r'\n\t\t\(drill ([\d.]+)\)\n\t\t\(layers "[^"]+"\s+"[^"]+"\)'
        r'\n\t\t\(net "([^"]+)"\)',
        re.MULTILINE,
    )
    vias = []
    for m in pattern.finditer(pcb):
        vias.append((
            float(m.group(1)), float(m.group(2)),
            float(m.group(3)), m.group(5),
        ))
    return vias


def parse_pads(pcb):
    """Extract component pads with absolute positions from footprint blocks."""
    fp_pattern = re.compile(
        r'\(footprint "([^"]+)"\s*\n\s*\(layer "[^"]+"\)\s*\n\s*\(uuid "[^"]+"\)'
        r'\s*\n\s*\(at ([\d.]+) ([\d.]+)(?:\s+[\d.-]+)?\)'
    )
    pad_pattern = re.compile(
        r'\(pad "?(\S+)"? (?:smd|thru_hole) \S+.*?'
        r'\(at ([\d.-]+) ([\d.-]+)(?:\s+[\d.-]+)?\).*?'
        r'\(size ([\d.]+) ([\d.]+)\)',
        re.DOTALL,
    )
    pads = []
    for fp_m in fp_pattern.finditer(pcb):
        fp_x, fp_y = float(fp_m.group(2)), float(fp_m.group(3))
        fp_start = fp_m.start()
        next_fp = pcb.find('(footprint', fp_start + 10)
        if next_fp == -1:
            next_fp = len(pcb)
        block = pcb[fp_start:next_fp]
        for pad_m in pad_pattern.finditer(block):
            pad_x = fp_x + float(pad_m.group(2))
            pad_y = fp_y + float(pad_m.group(3))
            pad_w = float(pad_m.group(4))
            pad_h = float(pad_m.group(5))
            net_m = re.search(r'\(net "?([^"\)]+)"?\)', pad_m.group(0))
            net = net_m.group(1) if net_m else ""
            pads.append((pad_x, pad_y, max(pad_w, pad_h), net))
    return pads


# ---------------------------------------------------------------------------
# Collision checking
# ---------------------------------------------------------------------------

def make_can_place(segments, vias, pads, via_size, clearance,
                   board_width, board_height, board_margin, gnd_net="GND"):
    """Return a closure that checks whether a GND via can be placed at (vx, vy)."""
    via_radius = via_size / 2

    def can_place(vx, vy):
        # Board boundary check
        if vx - via_radius < board_margin or vy - via_radius < board_margin:
            return False
        if vx + via_radius > board_width - board_margin:
            return False
        if vy + via_radius > board_height - board_margin:
            return False

        # Check against ALL segments on ALL layers (through-hole via)
        for x1, y1, x2, y2, width, _layer, net in segments:
            if net == gnd_net:
                continue
            min_dist = via_radius + width / 2 + clearance
            if point_to_segment_dist(vx, vy, x1, y1, x2, y2) < min_dist:
                return False

        # Check against existing vias
        for ex, ey, esize, enet in vias:
            if enet == gnd_net:
                continue
            min_dist = via_radius + esize / 2 + clearance
            if math.hypot(vx - ex, vy - ey) < min_dist:
                return False

        # Check against component pads
        for px, py, psize, pnet in pads:
            if pnet == gnd_net:
                continue
            min_dist = via_radius + psize / 2 + clearance
            if math.hypot(vx - px, vy - py) < min_dist:
                return False

        return True

    return can_place


# ---------------------------------------------------------------------------
# Placement engine
# ---------------------------------------------------------------------------

def try_place(candidates, can_place, placed_vias, via_size, clearance, label):
    """Attempt to place vias at *candidates*; append successes to *placed_vias*."""
    count = 0
    for vx, vy in candidates:
        too_close = any(
            math.hypot(vx - px, vy - py) < via_size + clearance
            for px, py in placed_vias
        )
        if too_close:
            continue
        if can_place(vx, vy):
            placed_vias.append((vx, vy))
            count += 1
    print(f"  {label}: placed {count} GND vias")
    return count


def build_targeted_candidates(targets):
    """Build candidate grid points around each target center.

    *targets* is a list of dicts: {"cx": float, "cy": float, "radius": int}
    where radius controls how many grid points to try around the center.
    """
    candidates = []
    for t in targets:
        cx, cy = t["cx"], t["cy"]
        r = t.get("radius", 2)
        for dx in range(-r, r + 1):
            for dy in range(-r, r + 1):
                candidates.append((cx + dx, cy + dy))
    return candidates


def build_scatter_candidates(board_width, board_height, spacing=5):
    """Build a regular grid of candidate positions across the board."""
    return [
        (x, y)
        for x in range(int(spacing), int(board_width), int(spacing))
        for y in range(int(spacing), int(board_height), int(spacing))
    ]


# ---------------------------------------------------------------------------
# PCB writing
# ---------------------------------------------------------------------------

def inject_vias(pcb, placed_vias, via_size, via_drill, gnd_net="GND"):
    """Insert KiCad via S-expressions into the PCB text."""
    via_text = ""
    for vx, vy in placed_vias:
        uid = str(uuid_mod.uuid4())
        via_text += (
            f'\t(via\n'
            f'\t\t(at {vx} {vy})\n'
            f'\t\t(size {via_size})\n'
            f'\t\t(drill {via_drill})\n'
            f'\t\t(layers "F.Cu" "B.Cu")\n'
            f'\t\t(net "{gnd_net}")\n'
            f'\t\t(uuid "{uid}")\n'
            f'\t)\n'
        )
    last_paren = pcb.rfind('\n)')
    return pcb[:last_paren] + '\n' + via_text + pcb[last_paren:]


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------

def parse_args():
    p = argparse.ArgumentParser(
        description="Add GND stitching vias to a KiCad PCB with collision checking.",
    )
    p.add_argument("pcb_file", help="Path to the .kicad_pcb file")
    p.add_argument("--via-size", type=float, default=0.6, help="Via pad diameter in mm (default: 0.6)")
    p.add_argument("--via-drill", type=float, default=0.3, help="Via drill diameter in mm (default: 0.3)")
    p.add_argument("--clearance", type=float, default=0.35,
                    help="Min clearance from via edge to any copper in mm (default: 0.35)")
    p.add_argument("--board-width", type=float, default=None,
                    help="Board width in mm (auto-detected from outline if omitted)")
    p.add_argument("--board-height", type=float, default=None,
                    help="Board height in mm (auto-detected from outline if omitted)")
    p.add_argument("--board-margin", type=float, default=0.3,
                    help="Keep-out margin from board edge in mm (default: 0.3)")
    p.add_argument("--gnd-net", default="GND", help="Name of the ground net (default: GND)")
    p.add_argument("--scatter-spacing", type=float, default=5.0,
                    help="Grid spacing for scattered vias in mm (default: 5)")
    p.add_argument("--no-scatter", action="store_true",
                    help="Disable scattered grid vias; only place targeted vias")
    p.add_argument("--targets", type=str, default=None,
                    help='JSON file with target locations. Format: [{"cx": X, "cy": Y, "radius": N}, ...]')
    p.add_argument("--dry-run", action="store_true",
                    help="Print what would be placed without modifying the PCB file")
    return p.parse_args()


def detect_board_dimensions(pcb):
    """Attempt to detect board width/height from Edge.Cuts outline lines."""
    xs, ys = [], []
    for m in re.finditer(r'\(gr_line.*?\(start ([\d.]+) ([\d.]+)\).*?\(end ([\d.]+) ([\d.]+)\).*?Edge\.Cuts', pcb, re.DOTALL):
        xs.extend([float(m.group(1)), float(m.group(3))])
        ys.extend([float(m.group(2)), float(m.group(4))])
    if xs and ys:
        return max(xs) - min(xs), max(ys) - min(ys)
    return None, None


def main():
    args = parse_args()

    with open(args.pcb_file, "r") as f:
        pcb = f.read()

    # Parse obstacles
    segments = parse_segments(pcb)
    vias = parse_vias(pcb)
    pads = parse_pads(pcb)
    print(f"Parsed: {len(segments)} segments, {len(vias)} vias, {len(pads)} pads")

    # Board dimensions
    bw, bh = args.board_width, args.board_height
    if bw is None or bh is None:
        det_w, det_h = detect_board_dimensions(pcb)
        if bw is None:
            bw = det_w or 100.0
        if bh is None:
            bh = det_h or 100.0
        print(f"Board dimensions: {bw} x {bh} mm")

    can_place = make_can_place(
        segments, vias, pads,
        args.via_size, args.clearance,
        bw, bh, args.board_margin, args.gnd_net,
    )

    placed_vias = []

    # Targeted vias
    if args.targets:
        with open(args.targets) as f:
            targets = json.load(f)
        targeted = build_targeted_candidates(targets)
        try_place(targeted, can_place, placed_vias, args.via_size, args.clearance, "Targeted")

    # Scattered vias
    if not args.no_scatter:
        scattered = build_scatter_candidates(bw, bh, args.scatter_spacing)
        try_place(scattered, can_place, placed_vias, args.via_size, args.clearance, "Scattered grid")

    if not placed_vias:
        print("No vias placed.")
        return

    print(f"\nTotal: {len(placed_vias)} GND stitching vias to place")
    for vx, vy in placed_vias[:10]:
        print(f"  ({vx}, {vy})")
    if len(placed_vias) > 10:
        print(f"  ... and {len(placed_vias) - 10} more")

    if args.dry_run:
        print("\n[dry-run] No changes written.")
        return

    pcb = inject_vias(pcb, placed_vias, args.via_size, args.via_drill, args.gnd_net)
    with open(args.pcb_file, "w") as f:
        f.write(pcb)
    print(f"Done! Wrote {len(placed_vias)} GND vias to {args.pcb_file}")


if __name__ == "__main__":
    main()
