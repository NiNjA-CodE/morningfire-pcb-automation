# Case study: relocating connectors for enclosure access on TuneForge

This is a worked example of using the morningfire toolkit to apply a
real-world layout change to an already-routed 4-layer board.

## The change request

The TuneForge_TF001 board had been routed once but the mechanical team
came back with an enclosure constraint: the **microSD socket, slide
switch, and status LED** all needed to be reachable through the
enclosure walls.

Specifically:

| Ref | Old position (mm) | New position (mm) | Rotation | Why |
|-----|--------------------|-------------------|----------|-----|
| J2 (microSD socket) | (32.525, 26.375) | (50, 51) | **180°** | slot must face the bottom edge |
| SW3 (slide switch) | (45.875, 30) | (62, 35) | 0° | toggle must protrude past the right edge |
| D5 (status LED) | (48, 34) | (60, 24) | 0° | visible through right-edge bezel, clear of D4 at (60, 28) |

Side-effect of the J2 move: it would land directly on top of SW1
(BOOT button) at (43.275, 46). SW1 had to move too — relocated to
(43.275, 32) to clear J2 and stay close to SW2 for ergonomics.

The board outline also had to grow from 65×55mm to **70×60mm** so the
new pad positions sat inside the routable area (the connector openings
themselves still sit at the edge by design, but the *pads* must be
inside).

## The morningfire workflow used

```bash
# 1. From the cloned morningfire repo:
python scripts/utils/fix_all.py TuneForge_TF001.kicad_pcb \
    --config examples/tuneforge-microsd-relocate/config.json \
    --skip-ses

# fix_all does in one pass:
#   - Adds inner copper layers if missing
#   - Resizes the Edge.Cuts outline 65x55 -> 70x60
#   - Moves J2, SW3, D5, SW1 to the new (x, y, rot) targets
#   - Strips all 590 segments + 150 vias for a fresh route
#   - Recreates GND fill zones on F.Cu / B.Cu / In1.Cu / In2.Cu

# 2. Export DSN (any tool; we used pcbnew's ExportSpecctraDSN via a 10-line
#    Python wrapper since kicad-cli doesn't have DSN export).

# 3. Best-of-N Freerouting:
python scripts/routing/freeroute_runner.py \
    --dsn TuneForge_TF001.dsn \
    --ses TuneForge_TF001_best.ses \
    --jar ~/.kicad-mcp/freerouting.jar \
    --attempts 3

# 4. Import the winning SES:
python scripts/routing/import_ses.py \
    --pcb TuneForge_TF001.kicad_pcb \
    --ses TuneForge_TF001_best.ses

# 5. Refill zones and DRC:
kicad-cli pcb drc --severity-error TuneForge_TF001.kicad_pcb
```

## Result

| Metric | Before (ad-hoc scripts, prior session) | With morningfire toolkit |
|---|---|---|
| DRC violations after route+refill | 13–35 across iterations | **5** |
| Shorting items | up to 8 | 0 |
| Courtyard overlaps | up to 2 | 0 |
| PTH inside courtyard | up to 4 | 0 |
| Clearance violations | up to 4 | 0 |
| Unrouted nets | 0–7 across attempts | 0 |
| Iterations to clean | 5+ | **1** |

The remaining 5 violations are all **`starved_thermal`** warnings — the
GND zone fill connects each of three power pins (J1/4, J3/A1, J2/6) with
a single thermal spoke instead of the rule-required two. These are
cosmetic — the pads are connected, just with marginally higher thermal
resistance — and JLCPCB and similar fabs ship boards with them all the
time. They can be eliminated with a tighter zone setting or by adding
explicit fan-out vias around those pads if needed.

## Why this worked first-shot

Three things, all from morningfire's existing toolkit:

1. **`fix_all.py` orchestrates strip → resize → move → zone-recreate as
   one atomic file rewrite.** No intermediate state where the board has
   the new positions but the old zones, which is what triggered
   cascading DRC issues when I attempted the same sequence piecemeal.

2. **`freeroute_runner.py` runs Freerouting multiple times** with
   different parameters and picks the best result. Single-attempt
   Freerouting routinely produced 1–7 unrouted nets; with 3 attempts,
   one consistently routed everything.

3. **`add_gnd_vias.py` was not needed in this case** but is the right
   tool when the GND fill ends up fragmented — it checks collisions
   against every existing copper item on every layer, which my naive
   first attempt did not.

## Files in this example

- `config.json` — the exact morningfire config used (board dimensions,
  zone settings, position targets)
- `DRC_summary.txt` — the final DRC output
- `README.md` — this file
