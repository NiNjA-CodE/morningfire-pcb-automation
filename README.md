# morningfire-pcb-automation

**AI-Assisted PCB Design Automation with Claude Code + KiCad**

By [Morning Fire LLC](https://github.com/morningfire)

---

> Full 4-layer PCB designed from schematic to JLCPCB-ready Gerbers using Claude Code as the design engineer. Zero manual routing. Zero real DRC errors.

## What This Is

A collection of Python automation scripts and documentation showing how we used **Claude Code** (Anthropic's AI coding agent) with the **KiCad MCP server** to design a production-ready 4-layer PCB — from schematic capture through manufacturing export.

This isn't a toy demo. It's the actual toolkit that produced a real board:

- **38/38 signal nets** routed successfully
- **0 DRC errors** (courtyard, clearance, shorts — all clean)
- **4-layer stackup** (F.Cu, In1.Cu GND plane, In2.Cu, B.Cu)
- **65 x 55 mm** board with 44 components
- **JLCPCB-ready** Gerber + drill + BOM + CPL package

## The Workflow

```
  Schematic          Component           Freerouting          DRC              Manufacturing
  Capture            Placement           Autorouting          Resolution       Export
 ┌─────────┐       ┌───────────┐       ┌────────────┐      ┌──────────┐     ┌────────────┐
 │ KiCad   │──────>│ Courtyard │──────>│ DSN Export  │─────>│ Iterative│────>│ Gerbers    │
 │ MCP     │       │ Overlap   │       │ 4-Layer Fix │     │ Fix Cycle│     │ Drill      │
 │ Server  │       │ Checker   │       │ Best-of-N   │     │ GND Vias │     │ BOM + CPL  │
 │         │       │ Board     │       │ SES Import  │     │ Thermal  │     │ JLCPCB ZIP │
 │         │       │ Expansion │       │             │     │ Relief   │     │            │
 └─────────┘       └───────────┘       └────────────┘      └──────────┘     └────────────┘
```

### Phase 1: Schematic to PCB Sync
Claude Code uses the KiCad MCP server to sync the schematic netlist into the PCB board file, establishing all component footprints and net assignments.

### Phase 2: Component Placement
An overlap-checking algorithm validates courtyard clearances between all component pairs. When overlaps are detected, components are redistributed — maintaining functional grouping while meeting minimum clearance requirements.

### Phase 3: Autorouting with Freerouting
The KiCad MCP's Specctra DSN export only produces a 2-layer file. Our scripts patch it to a full 4-layer configuration: adding inner copper layers, GND plane polygons, 4-layer via padstacks, and inner-layer pad shapes on PTH components. A "best-of-N" strategy runs Freerouting multiple times with varying parameters, scoring each attempt by nets routed and target net coverage.

### Phase 4: DRC Resolution
An iterative fix cycle addresses violations: GND stitching vias connect ground pours between layers, thermal relief settings are tuned to prevent starved connections, and edge clearance rules are adjusted for prototype fab tolerances.

### Phase 5: Manufacturing Export
`kicad-cli` generates JLCPCB-compatible Gerbers (Protel extensions), Excellon drill files, pick-and-place CSVs, and grouped BOMs — all packaged into a ready-to-upload ZIP.

## Key Scripts

| Script | Purpose |
|--------|---------|
| `scripts/routing/freeroute_runner.py` | Best-of-N Freerouting automation with scoring |
| `scripts/routing/import_ses.py` | Import Freerouting results into KiCad PCB |
| `scripts/routing/pathfind_routes.py` | A* grid-based pathfinding for manual routing fallback |
| `scripts/placement/check_overlaps.py` | Courtyard overlap detection for all component pairs |
| `scripts/placement/expand_board.py` | Board dimension expansion with component redistribution |
| `scripts/placement/fix_positions.py` | Fix component positions after SWIG cache corruption |
| `scripts/ground/add_gnd_vias.py` | GND stitching via placer with all-layer collision detection |
| `scripts/utils/fix_all.py` | Comprehensive PCB repair (outline, layers, zones, positions, routing) |
| `scripts/utils/strip_traces.py` | Clean-slate trace/via removal for re-routing |

## Challenges We Solved

### The SWIG Cache Problem
The KiCad MCP's SWIG backend caches component positions in memory. Any MCP write operation overwrites the PCB file with stale data — silently reverting position changes. We solved this by performing all file edits via Python scripts *after* all MCP operations, never mixing the two.

### 2-Layer DSN Export on a 4-Layer Board
The MCP's `export_dsn` only emits F.Cu and B.Cu. For a 4-layer board, you must manually patch the DSN to add inner layers, update PTH padstacks with inner-layer shapes, define 4-layer via padstacks, and add GND plane polygons. See [`docs/FREEROUTING_GUIDE.md`](docs/FREEROUTING_GUIDE.md) for the full procedure.

### GND Via Collision Detection
Placing GND stitching vias requires checking clearance against traces on *all* copper layers (the via is a through-hole). Early iterations only checked F.Cu and created shorts on B.Cu. The final algorithm checks every segment, via, and pad on every layer.

### Courtyard Overlap Cascade
Moving 17 components to fix spacing left 30+ associated passives at their original positions — inside the courtyards of the moved ICs. The fix required computing courtyard bounds for all 44 components and iteratively adjusting positions until zero overlaps remained.

## Prerequisites

- **KiCad 10.0+** with `kicad-cli` in PATH
- **Java 21+** (for Freerouting)
- **Freerouting JAR** — download from [freerouting.org](https://freerouting.org) or place at `~/.kicad-mcp/freerouting.jar`
- **Python 3.10+**
- **Claude Code** with the [KiCad MCP server](https://github.com/kicad-mcp/kicad-mcp) configured

## Quick Start

```bash
# Clone
git clone https://github.com/morningfire/morningfire-pcb-automation.git
cd morningfire-pcb-automation

# Open the demo project in KiCad
# (see examples/README.md for the full walkthrough)

# Or use any script standalone:
python scripts/routing/freeroute_runner.py --dsn path/to/board.dsn --attempts 15
python scripts/placement/check_overlaps.py --pcb path/to/board.kicad_pcb
python scripts/ground/add_gnd_vias.py --pcb path/to/board.kicad_pcb
```

## Results

Starting from a completed schematic, Claude Code produced a fully routed, DRC-clean, JLCPCB-ready 4-layer PCB in a single session:

| Metric | Result |
|--------|--------|
| Signal nets routed | 38/38 (100%) |
| DRC errors | 0 |
| Courtyard overlaps | 0 |
| Shorts | 0 |
| Board layers | 4 (F.Cu, In1.Cu GND, In2.Cu, B.Cu) |
| Board size | 65 x 55 mm |
| Components | 44 |
| GND stitching vias | 52 |
| Freerouting success rate | 15/15 attempts (100%) |
| Manufacturing format | JLCPCB-ready (Gerber + drill + BOM + CPL) |

## Documentation

- [`docs/WORKFLOW.md`](docs/WORKFLOW.md) — Detailed walkthrough of each design phase
- [`docs/FREEROUTING_GUIDE.md`](docs/FREEROUTING_GUIDE.md) — 4-layer Freerouting integration guide
- [`docs/JLCPCB_EXPORT.md`](docs/JLCPCB_EXPORT.md) — Manufacturing export process

## License

MIT License. See [LICENSE](LICENSE).

---

*Built with Claude Code by Anthropic. PCB automation powered by KiCad MCP.*
