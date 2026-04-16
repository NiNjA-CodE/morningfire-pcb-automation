# Demo Board Example

A minimal KiCad project demonstrating the PCB automation workflow end-to-end.

## What's Included

- `demo_board.kicad_pro` — KiCad 10 project file
- `demo_board.kicad_sch` — Simple schematic (MCU + a few passives + connector)
- `demo_board.kicad_pcb` — 2-layer PCB with components placed

## How to Use with the Automation Scripts

### 1. Check Courtyard Overlaps

```bash
python ../scripts/placement/check_overlaps.py --pcb demo_board.kicad_pcb
```

### 2. Export DSN and Route with Freerouting

```bash
# Export DSN from KiCad (File > Export > Specctra DSN)
# Then run:
python ../scripts/routing/freeroute_runner.py \
  --dsn demo_board.dsn \
  --attempts 5
```

### 3. Import Routing Results

```bash
python ../scripts/routing/import_ses.py \
  --pcb demo_board.kicad_pcb \
  --ses demo_board.ses
```

### 4. Add GND Stitching Vias

```bash
python ../scripts/ground/add_gnd_vias.py \
  --pcb demo_board.kicad_pcb \
  --via-size 0.6 \
  --via-drill 0.3
```

### 5. Run DRC

```bash
kicad-cli pcb drc --format json demo_board.kicad_pcb
```

### 6. Export for Manufacturing

```bash
kicad-cli pcb export gerbers --output ./gerbers/ demo_board.kicad_pcb
kicad-cli pcb export drill --output ./gerbers/ demo_board.kicad_pcb
```

## Notes

This is a simplified example board for demonstration purposes. Real-world boards will have more components, multi-layer stackups, and tighter constraints — but the same workflow applies.

For 4-layer boards, see [`docs/FREEROUTING_GUIDE.md`](../docs/FREEROUTING_GUIDE.md) for the additional DSN patching steps required.
