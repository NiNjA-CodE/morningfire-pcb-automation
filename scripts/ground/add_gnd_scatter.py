#!/usr/bin/env python3
"""Scatter GND stitching vias across a KiCad PCB on a configurable grid.

Purpose:
    Ground-plane zones on different copper layers are only electrically connected
    where a via bridges them.  If a zone is fragmented by traces, each fragment
    needs at least one via to an inner ground layer.  This script places vias on
    a regular grid with jitter/offset search to find clear spots, ensuring every
    zone fragment has a path to the ground plane.

Collision model:
    - Segments: point-to-segment distance (exact projection)
    - Vias:     center-to-center distance
    - Pads:     rectangular clearance envelope (axis-aligned bounding box)
    - Already-placed new vias are kept at least --min-spacing mm apart.
    Footprint rotation is accounted for when computing pad positions.

Usage:
    python add_gnd_scatter.py board.kicad_pcb
    python add_gnd_scatter.py board.kicad_pcb --grid-spacing 4 --clearance 0.3
    python add_gnd_scatter.py board.kicad_pcb --board-width 80 --board-height 60
"""
import argparse
import math
import re
import uuid as uuid_mod


# ---------------------------------------------------------------------------
# Geometry
# ---------------------------------------------------------------------------

def point_to_seg_dist(px, py, x1, y1, x2, y2):
    """Shortest distance from a point to a line segment."""
    dx, dy = x2 - x1, y2 - y1
    if dx == 0 and dy == 0:
        return math.hypot(px - x1, py - y1)
    t = max(0, min(1, ((px - x1) * dx + (py - y1) * dy) / (dx * dx + dy * dy)))
    return math.hypot(px - (x1 + t * dx), py - (y1 + t * dy))


# ---------------------------------------------------------------------------
# Obstacle parsing
# ---------------------------------------------------------------------------

def parse_obstacles(pcb):
    """Return a list of obstacle tuples from the PCB text.

    Obstacle types:
        ('seg', x1, y1, x2, y2, width, net)
        ('via', x, y, size)
        ('pad', x, y, w, h, net, ref, pad_name)
    """
    obstacles = []

    # Segments
    seg_pat = re.compile(
        r'\(segment\n\t\t\(start ([\d.]+) ([\d.]+)\)\n\t\t\(end ([\d.]+) ([\d.]+)\)'
        r'\n\t\t\(width ([\d.]+)\)\n\t\t\(layer "[^"]+"\)\n\t\t\(net "([^"]*)"',
        re.MULTILINE,
    )
    for m in seg_pat.finditer(pcb):
        obstacles.append((
            'seg',
            float(m.group(1)), float(m.group(2)),
            float(m.group(3)), float(m.group(4)),
            float(m.group(5)), m.group(6),
        ))

    # Vias
    via_pat = re.compile(
        r'\(via\n\t\t\(at ([\d.]+) ([\d.]+)\)\n\t\t\(size ([\d.]+)\)',
        re.MULTILINE,
    )
    for m in via_pat.finditer(pcb):
        obstacles.append(('via', float(m.group(1)), float(m.group(2)), float(m.group(3))))

    # Pads inside footprints (handles rotation)
    fp_pat = re.compile(r'\(footprint "([^"]+)"[^\n]*\n(.*?)\n\t\)', re.DOTALL)
    for fp_m in fp_pat.finditer(pcb):
        fp_body = fp_m.group(2)
        at_m = re.search(r'\(at ([\d.]+) ([\d.]+)(?:\s+([\d.]+))?\)', fp_body)
        if not at_m:
            continue
        fp_x, fp_y = float(at_m.group(1)), float(at_m.group(2))
        fp_rot = math.radians(float(at_m.group(3))) if at_m.group(3) else 0
        ref_m = re.search(r'\(property "Reference" "([^"]+)"', fp_body)
        ref = ref_m.group(1) if ref_m else "?"
        pad_pat = re.compile(
            r'\(pad "([^"]+)" (\w+) (\w+)\s+'
            r'\(at ([-\d.]+) ([-\d.]+)(?:\s+[-\d.]+)?\)\s+'
            r'\(size ([\d.]+) ([\d.]+)\)'
        )
        for pad_m in pad_pat.finditer(fp_body):
            pad_dx, pad_dy = float(pad_m.group(4)), float(pad_m.group(5))
            pad_w, pad_h = float(pad_m.group(6)), float(pad_m.group(7))
            if fp_rot != 0:
                cos_r, sin_r = math.cos(fp_rot), math.sin(fp_rot)
                pad_dx, pad_dy = (
                    pad_dx * cos_r - pad_dy * sin_r,
                    pad_dx * sin_r + pad_dy * cos_r,
                )
            pad_x, pad_y = fp_x + pad_dx, fp_y + pad_dy
            pad_section = fp_body[pad_m.start():pad_m.start() + 500]
            net_m = re.search(r'\(net "([^"]*)"', pad_section)
            pad_net = net_m.group(1) if net_m else ""
            obstacles.append(('pad', pad_x, pad_y, pad_w, pad_h, pad_net, ref, pad_m.group(1)))

    return obstacles


# ---------------------------------------------------------------------------
# Clearance check
# ---------------------------------------------------------------------------

def check_clearance(x, y, obstacles, min_clear, via_radius, gnd_net,
                    board_width, board_height, board_margin):
    """Return True if a via at (x, y) has sufficient clearance from all obstacles."""
    for obs in obstacles:
        if obs[0] == 'seg':
            _, x1, y1, x2, y2, w, net = obs
            if net == gnd_net:
                continue
            dist = point_to_seg_dist(x, y, x1, y1, x2, y2)
            if dist < via_radius + w / 2 + min_clear:
                return False
        elif obs[0] == 'via':
            _, vx, vy, vs = obs
            if math.hypot(x - vx, y - vy) < via_radius + vs / 2 + min_clear:
                return False
        elif obs[0] == 'pad':
            _, px, py, pw, ph, pnet, _ref, _pname = obs
            if pnet == gnd_net:
                continue
            cx = max(0, abs(x - px) - pw / 2)
            cy = max(0, abs(y - py) - ph / 2)
            dist = math.hypot(cx, cy) if cx > 0 or cy > 0 else 0
            if dist < via_radius + min_clear:
                return False

    # Board boundary
    if (x < board_margin or x > board_width - board_margin
            or y < board_margin or y > board_height - board_margin):
        return False

    return True


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------

def detect_board_dimensions(pcb):
    """Attempt to detect board width/height from Edge.Cuts outline lines."""
    xs, ys = [], []
    for m in re.finditer(
        r'\(gr_line.*?\(start ([\d.]+) ([\d.]+)\).*?\(end ([\d.]+) ([\d.]+)\).*?Edge\.Cuts',
        pcb, re.DOTALL,
    ):
        xs.extend([float(m.group(1)), float(m.group(3))])
        ys.extend([float(m.group(2)), float(m.group(4))])
    if xs and ys:
        return max(xs) - min(xs), max(ys) - min(ys)
    return None, None


def main():
    parser = argparse.ArgumentParser(
        description="Scatter GND stitching vias on a grid across a KiCad PCB.",
    )
    parser.add_argument("pcb_file", help="Path to the .kicad_pcb file")
    parser.add_argument("--via-size", type=float, default=0.6, help="Via pad diameter in mm (default: 0.6)")
    parser.add_argument("--via-drill", type=float, default=0.3, help="Via drill diameter in mm (default: 0.3)")
    parser.add_argument("--clearance", type=float, default=0.25,
                        help="Min clearance from via edge to non-GND copper in mm (default: 0.25)")
    parser.add_argument("--grid-spacing", type=float, default=5.0,
                        help="Grid spacing in mm (default: 5)")
    parser.add_argument("--grid-start-x", type=float, default=None,
                        help="Grid X start offset in mm (default: grid-spacing - 2)")
    parser.add_argument("--grid-start-y", type=float, default=None,
                        help="Grid Y start offset in mm (default: grid-spacing)")
    parser.add_argument("--min-spacing", type=float, default=3.0,
                        help="Minimum distance between placed scatter vias in mm (default: 3)")
    parser.add_argument("--board-width", type=float, default=None,
                        help="Board width in mm (auto-detected if omitted)")
    parser.add_argument("--board-height", type=float, default=None,
                        help="Board height in mm (auto-detected if omitted)")
    parser.add_argument("--board-margin", type=float, default=1.5,
                        help="Keep-out margin from board edge in mm (default: 1.5)")
    parser.add_argument("--gnd-net", default="GND", help="Name of the ground net (default: GND)")
    parser.add_argument("--dry-run", action="store_true",
                        help="Print placement plan without modifying the PCB file")
    args = parser.parse_args()

    via_radius = args.via_size / 2

    with open(args.pcb_file) as f:
        pcb = f.read()

    obstacles = parse_obstacles(pcb)
    print(f"Parsed {len(obstacles)} obstacles")

    # Board dimensions
    bw, bh = args.board_width, args.board_height
    if bw is None or bh is None:
        det_w, det_h = detect_board_dimensions(pcb)
        if bw is None:
            bw = det_w or 100.0
        if bh is None:
            bh = det_h or 100.0
    print(f"Board dimensions: {bw} x {bh} mm")

    grid_start_x = args.grid_start_x if args.grid_start_x is not None else max(3, args.grid_spacing - 2)
    grid_start_y = args.grid_start_y if args.grid_start_y is not None else args.grid_spacing

    # Try placing vias on the grid with jitter offsets
    placed = []
    offsets = [0, 0.5, -0.5, 1.0, -1.0, 1.5, -1.5]
    y = grid_start_y
    while y < bh:
        x = grid_start_x
        while x < bw:
            found = False
            for dx in offsets:
                for dy in offsets:
                    vx, vy = x + dx, y + dy
                    if not check_clearance(vx, vy, obstacles, args.clearance, via_radius,
                                           args.gnd_net, bw, bh, args.board_margin):
                        continue
                    too_close = any(
                        math.hypot(vx - px, vy - py) < args.min_spacing
                        for px, py in placed
                    )
                    if too_close:
                        continue
                    placed.append((vx, vy))
                    found = True
                    break
                if found:
                    break
            x += args.grid_spacing
        y += args.grid_spacing

    print(f"Placing {len(placed)} scattered GND vias:")
    for vx, vy in placed:
        print(f"  ({vx}, {vy})")

    if args.dry_run:
        print("\n[dry-run] No changes written.")
        return

    if not placed:
        print("No vias placed.")
        return

    # Build via S-expressions
    via_text = ""
    for vx, vy in placed:
        uid = str(uuid_mod.uuid4())
        via_text += (
            f'\t(via\n'
            f'\t\t(at {vx} {vy})\n'
            f'\t\t(size {args.via_size})\n'
            f'\t\t(drill {args.via_drill})\n'
            f'\t\t(layers "F.Cu" "B.Cu")\n'
            f'\t\t(net "{args.gnd_net}")\n'
            f'\t\t(uuid "{uid}")\n'
            f'\t)\n'
        )

    last_paren = pcb.rfind('\n)')
    pcb = pcb[:last_paren] + '\n' + via_text + pcb[last_paren:]

    with open(args.pcb_file, 'w') as f:
        f.write(pcb)
    print(f"\nDone! Placed {len(placed)} vias into {args.pcb_file}")


if __name__ == "__main__":
    main()
