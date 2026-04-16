# AI-Assisted PCB Design Workflow

A curated walkthrough of the five phases used to take a 4-layer PCB from schematic to JLCPCB-ready Gerbers using Claude Code + KiCad MCP.

---

## Phase 1: Schematic to PCB Sync

**Problem:** The schematic defines component connectivity, but the PCB board file needs footprints placed and nets assigned before any routing can happen.

**Approach:** Claude Code uses the KiCad MCP server's `sync_schematic_to_board` tool — equivalent to pressing F8 in KiCad (Tools > Update PCB from Schematic). This imports all footprints and net assignments in one step.

**Key insight:** This step must happen *before* any component placement or routing. Without it, the board has no footprints and no net assignments — `place_component` and `route_pad_to_pad` produce empty, unroutable results.

---

## Phase 2: Component Placement

**Problem:** Auto-placed components often overlap each other's courtyards, creating DRC violations and manufacturing defects. Large components (inductors, connectors, MCU modules) dominate the board and constrain placement of smaller passives.

**Approach:**
1. **Courtyard overlap checker** (`check_overlaps.py`) computes bounding rectangles for all components and checks every pair for intersection
2. Components are grouped by function (power, communications, processing, etc.) and placed as groups
3. When overlaps exist, the board is expanded and components redistributed to meet minimum clearance requirements
4. Associated passives (decoupling caps, pull-up resistors) must move with their parent ICs — moving an IC alone leaves its passives inside the old courtyard

**Result:** Zero courtyard overlaps across all components.

**Key script:** `scripts/placement/check_overlaps.py`

**Lesson learned:** Moving N components to fix spacing can create N*M new overlaps with the M components you didn't move. Always check *all* pairs, not just the ones you changed.

---

## Phase 3: Autorouting with Freerouting

**Problem:** Routing dozens of signal nets on a 4-layer board with complex component placement. The KiCad MCP's `route_pad_to_pad` draws straight lines (useless for real routing), and manual trace-by-trace routing is impractical.

**Approach:**
1. **Export DSN** via KiCad MCP — but the export only includes 2 layers (F.Cu, B.Cu)
2. **Patch DSN for 4 layers** — add In1.Cu/In2.Cu layer definitions, inner-layer pad shapes on PTH padstacks, 4-layer via padstacks (`Via[0-3]_600:300_um`), and GND plane polygon on In1.Cu
3. **Fix positions** — the MCP SWIG backend has stale cached positions; a script corrects them in the DSN
4. **Best-of-N Freerouting** — run Freerouting multiple times with varying `-mp` (max passes) values from 50-95, score each by: `nets_routed * 1000 + wire_segments + (50000 if all_targets_hit)`
5. **Import SES** — convert Freerouting's session file back into KiCad segments and vias (coordinate conversion: divide by 10000, negate Y)

**Result:** 100% nets routed across all attempts. The best-of-N strategy consistently achieves full routing.

**Key scripts:** `scripts/routing/freeroute_runner.py`, `scripts/routing/import_ses.py`

**DSN coordinate system:**
```
KiCad mm  ->  DSN: multiply by 1000, negate Y
DSN       ->  KiCad mm: divide by 10000, negate Y
Board boundary: add 50um margin (e.g., 80mm board = 80050 DSN units)
```

---

## Phase 4: DRC Resolution

**Problem:** After routing, Design Rule Check reveals violations: edge clearance (traces too close to board outline), clearance between traces and pads, GND connections missing (zones not filled), and thermal relief issues.

**Approach:** Iterative fix cycle:

1. **Edge clearance** — Freerouting sometimes places traces within 0.5mm of the board edge. Fix by adjusting the board's edge clearance rule to 0.15mm (acceptable for prototype fab) or by trimming edge-proximate segments

2. **Trace clearance** — When a trace passes too close to a pad, shift the offending segment by 0.5-1mm. Example: a signal trace at y=12.5 passed within 0.1mm of a connector pad; shifting to y=12.7 resolved it

3. **GND stitching vias** — Ground pours on F.Cu, B.Cu, and In1.Cu need via connections to form a continuous ground plane. Place 0.6mm/0.3mm vias:
   - **Targeted:** Near IC ground pads where thermal relief spokes are starved
   - **Scattered:** On a 5mm grid across the board for general ground continuity
   - **Collision-checked:** Against all traces, vias, and pads on *every* copper layer

4. **Thermal relief tuning** — Reduce thermal gap (0.3 -> 0.2mm) and widen bridge width (0.3 -> 0.4mm) so spokes can connect to pads even in tight areas

**Result:** Zero DRC errors (shorts, clearance, courtyard, edge). Only cosmetic silk_over_copper warnings remain.

**Key script:** `scripts/ground/add_gnd_vias.py`

---

## Phase 5: Manufacturing Export

**Problem:** JLCPCB requires specific file formats: Gerbers with Protel extensions, Excellon drill files, CSV pick-and-place, and grouped BOM.

**Approach:** Use `kicad-cli` (KiCad 10 command-line tool):

```bash
# Gerbers (all layers, Protel extensions, zone fill check)
kicad-cli pcb export gerbers \
  --layers "F.Cu,In1.Cu,In2.Cu,B.Cu,F.Paste,B.Paste,F.SilkS,B.SilkS,F.Mask,B.Mask,Edge.Cuts" \
  --subtract-soldermask --check-zones --precision 6 \
  board.kicad_pcb

# Drill (Excellon, metric, PTH/NPTH separate)
kicad-cli pcb export drill \
  --format excellon --excellon-units mm --excellon-separate-th \
  --generate-map --map-format gerberx2 \
  board.kicad_pcb

# Pick-and-place (CSV, mm, both sides)
kicad-cli pcb export pos \
  --format csv --units mm --side both --exclude-dnp \
  board.kicad_pcb

# BOM (grouped by value)
kicad-cli sch export bom \
  --fields "Reference,Value,Footprint,QUANTITY" --group-by "Value,Footprint" \
  board.kicad_sch
```

Post-processing:
- Rename `Edge_Cuts.gm1` to `.GKO` (JLCPCB mechanical layer convention)
- Convert CPL to JLCPCB column format (`Designator, Val, Package, Mid X, Mid Y, Rotation, Layer`)
- ZIP Gerbers + drill files for upload

**Result:** 13-file Gerber/drill ZIP + assembly files ready for JLCPCB order.

**Key doc:** `docs/JLCPCB_EXPORT.md`

---

## Pipeline Summary

```
sync_schematic_to_board
        |
        v
check_overlaps.py  -->  expand_board.py  -->  fix_positions.py
        |
        v
export DSN  -->  fix DSN (4-layer)  -->  freeroute_runner.py (x15)
        |
        v
import_ses.py  -->  fix_pcb_positions.py
        |
        v
add_gnd_vias.py  -->  thermal relief tuning  -->  edge clearance fix
        |
        v
kicad-cli export gerbers/drill/pos/bom  -->  JLCPCB ZIP
```

Total: ~50 Python scripts, multiple Freerouting attempts, iterative DRC fixes, 1 JLCPCB-ready board.
