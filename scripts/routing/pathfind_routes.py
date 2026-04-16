#!/usr/bin/env python3
"""Grid-based A* pathfinder for unrouted PCB signals.

Builds an occupancy grid from existing B.Cu traces, then uses A* search
to find paths that avoid them.  Routes are placed on B.Cu with optional
vias at endpoints to transition from F.Cu.

Usage:
    python pathfind_routes.py --pcb board.kicad_pcb --routes routes.json

The routes JSON file should contain a list of route objects:

    [
        {
            "net": "SIG_A",
            "start": [10.0, 20.0],
            "end": [40.0, 35.0],
            "width": 0.2,
            "via_size": 0.6,
            "via_drill": 0.3,
            "pth_start": false,
            "pth_end": true
        }
    ]

Fields:
    net        -- Net name in the PCB
    start/end  -- XY coordinates in mm
    width      -- Trace width in mm
    via_size   -- Via pad diameter in mm
    via_drill  -- Via drill diameter in mm
    pth_start  -- true if the start pad is already through-hole (skip via)
    pth_end    -- true if the end pad is already through-hole (skip via)
"""
import argparse
import json
import re
import uuid as uuid_mod
import heapq
from collections import defaultdict

# ---------------------------------------------------------------------------
# Grid configuration -- adjust to match your board dimensions
# ---------------------------------------------------------------------------
GRID_RES = 0.5   # mm per cell
BOARD_W = 100     # mm  (override with --board-width)
BOARD_H = 100     # mm  (override with --board-height)


def _grid_dims(board_w, board_h, res):
    return int(board_w / res) + 2, int(board_h / res) + 2


def mm_to_grid(x, y, res=GRID_RES):
    return int(round(x / res)), int(round(y / res))


def grid_to_mm(gx, gy, res=GRID_RES):
    return round(gx * res, 2), round(gy * res, 2)


def bresenham(x0, y0, x1, y1):
    """Yield grid cells along a line from (x0,y0) to (x1,y1)."""
    cells = []
    dx = abs(x1 - x0)
    dy = abs(y1 - y0)
    sx = 1 if x0 < x1 else -1
    sy = 1 if y0 < y1 else -1
    err = dx - dy
    while True:
        cells.append((x0, y0))
        if x0 == x1 and y0 == y1:
            break
        e2 = 2 * err
        if e2 > -dy:
            err -= dy
            x0 += sx
        if e2 < dx:
            err += dx
            y0 += sy
    return cells


def mark_segment(grid, x1_mm, y1_mm, x2_mm, y2_mm, width_mm, grid_w, grid_h, res=GRID_RES):
    """Mark grid cells occupied by a trace segment with clearance."""
    clearance = max(1, int((width_mm / 2 + 0.2) / res))
    gx1, gy1 = mm_to_grid(x1_mm, y1_mm, res)
    gx2, gy2 = mm_to_grid(x2_mm, y2_mm, res)
    cells = bresenham(gx1, gy1, gx2, gy2)
    for cx, cy in cells:
        for dx in range(-clearance, clearance + 1):
            for dy in range(-clearance, clearance + 1):
                nx, ny = cx + dx, cy + dy
                if 0 <= nx < grid_w and 0 <= ny < grid_h:
                    grid[ny][nx] = 1


def mark_via(grid, x_mm, y_mm, diameter_mm, grid_w, grid_h, res=GRID_RES):
    """Mark grid cells occupied by a via."""
    clearance = max(1, int((diameter_mm / 2 + 0.2) / res))
    gx, gy = mm_to_grid(x_mm, y_mm, res)
    for dx in range(-clearance, clearance + 1):
        for dy in range(-clearance, clearance + 1):
            nx, ny = gx + dx, gy + dy
            if 0 <= nx < grid_w and 0 <= ny < grid_h:
                grid[ny][nx] = 1


def astar(grid, start, end, grid_w, grid_h):
    """A* pathfinding on grid. Returns list of grid coords or None."""
    sx, sy = start
    ex, ey = end

    open_set = [(0, sx, sy)]
    came_from = {}
    g_score = defaultdict(lambda: float('inf'))
    g_score[(sx, sy)] = 0

    visited = set()

    while open_set:
        f, cx, cy = heapq.heappop(open_set)

        if (cx, cy) in visited:
            continue
        visited.add((cx, cy))

        if cx == ex and cy == ey:
            # Reconstruct path
            path = [(cx, cy)]
            while (cx, cy) in came_from:
                cx, cy = came_from[(cx, cy)]
                path.append((cx, cy))
            path.reverse()
            return path

        # 8-directional movement
        for dx, dy in [(-1, 0), (1, 0), (0, -1), (0, 1),
                       (-1, -1), (-1, 1), (1, -1), (1, 1)]:
            nx, ny = cx + dx, cy + dy
            if nx < 0 or nx >= grid_w or ny < 0 or ny >= grid_h:
                continue
            if grid[ny][nx] == 1 and (nx, ny) != (ex, ey):
                continue

            move_cost = 1.414 if dx != 0 and dy != 0 else 1.0
            tentative = g_score[(cx, cy)] + move_cost

            if tentative < g_score[(nx, ny)]:
                g_score[(nx, ny)] = tentative
                came_from[(nx, ny)] = (cx, cy)
                h = ((nx - ex) ** 2 + (ny - ey) ** 2) ** 0.5
                heapq.heappush(open_set, (tentative + h, nx, ny))

    return None


def simplify_path(path):
    """Remove intermediate points on straight lines."""
    if len(path) <= 2:
        return path
    result = [path[0]]
    for i in range(1, len(path) - 1):
        prev = result[-1]
        curr = path[i]
        next_pt = path[i + 1]
        dx1 = curr[0] - prev[0]
        dy1 = curr[1] - prev[1]
        dx2 = next_pt[0] - curr[0]
        dy2 = next_pt[1] - curr[1]
        if dx1 != dx2 or dy1 != dy2:
            result.append(curr)
    result.append(path[-1])
    return result


def make_seg(net, x1, y1, x2, y2, width, layer):
    uid = str(uuid_mod.uuid4())
    return (
        f'\t(segment\n'
        f'\t\t(start {x1} {y1})\n'
        f'\t\t(end {x2} {y2})\n'
        f'\t\t(width {width})\n'
        f'\t\t(layer "{layer}")\n'
        f'\t\t(net "{net}")\n'
        f'\t\t(uuid "{uid}")\n'
        f'\t)\n'
    )


def make_via(net, x, y, size, drill):
    uid = str(uuid_mod.uuid4())
    return (
        f'\t(via\n'
        f'\t\t(at {x} {y})\n'
        f'\t\t(size {size})\n'
        f'\t\t(drill {drill})\n'
        f'\t\t(layers "F.Cu" "B.Cu")\n'
        f'\t\t(net "{net}")\n'
        f'\t\t(uuid "{uid}")\n'
        f'\t)\n'
    )


def main(pcb_path, routes, board_w, board_h, res=GRID_RES):
    with open(pcb_path, "r") as f:
        pcb = f.read()

    grid_w, grid_h = _grid_dims(board_w, board_h, res)

    # Build B.Cu occupancy grid
    grid = [[0] * grid_w for _ in range(grid_h)]

    # Parse existing B.Cu segments
    segs = re.findall(
        r'\(segment\n\t\t\(start ([\d.]+) ([\d.]+)\)\n\t\t\(end ([\d.]+) ([\d.]+)\)\n'
        r'\t\t\(width ([\d.]+)\)\n\t\t\(layer "B\.Cu"\)',
        pcb
    )
    print(f"Marking {len(segs)} B.Cu segments on grid...")
    for s in segs:
        mark_segment(grid, float(s[0]), float(s[1]), float(s[2]), float(s[3]),
                     float(s[4]), grid_w, grid_h, res)

    # Parse existing vias
    vias = re.findall(
        r'\(via\n\t\t\(at ([\d.]+) ([\d.]+)\)\n\t\t\(size ([\d.]+)\)',
        pcb
    )
    print(f"Marking {len(vias)} vias on grid...")
    for v in vias:
        mark_via(grid, float(v[0]), float(v[1]), float(v[2]), grid_w, grid_h, res)

    occupied = sum(sum(row) for row in grid)
    total = grid_w * grid_h
    print(f"Grid: {grid_w}x{grid_h}, {occupied}/{total} cells occupied ({100 * occupied / total:.1f}%)")

    items = []

    for route in routes:
        net = route["net"]
        sx, sy = route["start"]
        ex, ey = route["end"]
        width = route.get("width", 0.25)
        via_sz = route.get("via_size", 0.6)
        via_dr = route.get("via_drill", 0.3)
        pth_start = route.get("pth_start", False)
        pth_end = route.get("pth_end", False)

        print(f"\n=== Routing {net}: ({sx},{sy}) -> ({ex},{ey}) ===")

        gs = mm_to_grid(sx, sy, res)
        ge = mm_to_grid(ex, ey, res)

        # Clear start/end cells so pathfinder can use them
        for dx in range(-1, 2):
            for dy in range(-1, 2):
                for pt in [gs, ge]:
                    nx, ny = pt[0] + dx, pt[1] + dy
                    if 0 <= nx < grid_w and 0 <= ny < grid_h:
                        grid[ny][nx] = 0

        path = astar(grid, gs, ge, grid_w, grid_h)

        if path is None:
            print(f"  NO PATH FOUND for {net}!")
            continue

        simple = simplify_path(path)
        print(f"  Path found: {len(path)} cells -> {len(simple)} waypoints")

        # Mark this route on the grid so subsequent routes avoid it
        for i in range(len(path) - 1):
            c1, c2 = path[i], path[i + 1]
            x1, y1 = grid_to_mm(*c1, res)
            x2, y2 = grid_to_mm(*c2, res)
            mark_segment(grid, x1, y1, x2, y2, width, grid_w, grid_h, res)

        # Via at source (if not PTH)
        if not pth_start:
            via_x, via_y = grid_to_mm(*simple[0], res)
            items.append(make_via(net, via_x, via_y, via_sz, via_dr))
            items.append(make_seg(net, sx, sy, via_x, via_y, width, "F.Cu"))

        # B.Cu segments along path
        for i in range(len(simple) - 1):
            x1, y1 = grid_to_mm(*simple[i], res)
            x2, y2 = grid_to_mm(*simple[i + 1], res)
            items.append(make_seg(net, x1, y1, x2, y2, width, "B.Cu"))

        # Via at destination (if not PTH)
        if not pth_end:
            via_x, via_y = grid_to_mm(*simple[-1], res)
            items.append(make_via(net, via_x, via_y, via_sz, via_dr))
            items.append(make_seg(net, via_x, via_y, ex, ey, width, "F.Cu"))

        # Print waypoints
        for wp in simple:
            x, y = grid_to_mm(*wp, res)
            print(f"  ({x}, {y})")

    if not items:
        print("\nNo routes found!")
        return

    # Add to PCB
    all_new = ''.join(items)
    last_paren = pcb.rfind('\n)')
    pcb = pcb[:last_paren] + '\n' + all_new + pcb[last_paren:]

    with open(pcb_path, "w") as f:
        f.write(pcb)

    print(f"\nAdded {len(items)} items to PCB")
    print("Done!")


def parse_args(argv=None):
    parser = argparse.ArgumentParser(
        description="Grid-based A* pathfinder for unrouted PCB signals."
    )
    parser.add_argument("--pcb", required=True, help="Path to the .kicad_pcb file")
    parser.add_argument("--routes", required=True,
                        help="JSON file describing routes to find (see module docstring)")
    parser.add_argument("--board-width", type=float, default=BOARD_W,
                        help=f"Board width in mm (default: {BOARD_W})")
    parser.add_argument("--board-height", type=float, default=BOARD_H,
                        help=f"Board height in mm (default: {BOARD_H})")
    parser.add_argument("--grid-res", type=float, default=GRID_RES,
                        help=f"Grid resolution in mm (default: {GRID_RES})")
    return parser.parse_args(argv)


if __name__ == "__main__":
    args = parse_args()

    with open(args.routes, "r") as f:
        routes = json.load(f)

    main(
        pcb_path=args.pcb,
        routes=routes,
        board_w=args.board_width,
        board_h=args.board_height,
        res=args.grid_res,
    )
