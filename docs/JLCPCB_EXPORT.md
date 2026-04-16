# JLCPCB Manufacturing Export Guide

How to generate JLCPCB-compatible manufacturing files from a KiCad 10 PCB using `kicad-cli`.

---

## File Requirements

JLCPCB expects these files for PCB fabrication:

| File | Extension | Content |
|------|-----------|---------|
| Top copper | `.gtl` | Signal traces, pads (front) |
| Bottom copper | `.gbl` | Signal traces, pads (back) |
| Inner layer 1 | `.g1` | GND plane or signals |
| Inner layer 2 | `.g2` | Power plane or signals |
| Top solder mask | `.gts` | Mask openings (front) |
| Bottom solder mask | `.gbs` | Mask openings (back) |
| Top silkscreen | `.gto` | Component labels (front) |
| Bottom silkscreen | `.gbo` | Component labels (back) |
| Top paste | `.gtp` | Stencil openings (front) |
| Bottom paste | `.gbp` | Stencil openings (back) |
| Board outline | `.GKO` or `.gm1` | Edge cuts / mechanical |
| PTH drill | `.drl` | Plated through-holes |
| NPTH drill | `.drl` | Non-plated holes |

For SMT assembly, also needed:
- **BOM** (`.csv`) — Bill of Materials with Designator, Value, Footprint, LCSC Part #
- **CPL** (`.csv`) — Component Placement List with Designator, Mid X, Mid Y, Rotation, Layer

---

## Export Commands

### Gerbers

```bash
kicad-cli pcb export gerbers \
  --output ./gerbers/ \
  --layers "F.Cu,In1.Cu,In2.Cu,B.Cu,F.Paste,B.Paste,F.SilkS,B.SilkS,F.Mask,B.Mask,Edge.Cuts" \
  --subtract-soldermask \
  --check-zones \
  --precision 6 \
  board.kicad_pcb
```

| Flag | Purpose |
|------|---------|
| `--layers` | Explicit layer list (omit unused layers) |
| `--subtract-soldermask` | Clips silkscreen under mask openings |
| `--check-zones` | Refills zones before plotting |
| `--precision 6` | 6-digit coordinate precision (standard) |

KiCad defaults to Protel extensions (`.gtl`, `.gbl`, etc.). To use KiCad extensions instead, add `--no-protel-ext`.

### Drill Files

```bash
kicad-cli pcb export drill \
  --output ./gerbers/ \
  --format excellon \
  --excellon-units mm \
  --excellon-zeros-format decimal \
  --drill-origin absolute \
  --excellon-separate-th \
  --generate-map \
  --map-format gerberx2 \
  board.kicad_pcb
```

| Flag | Purpose |
|------|---------|
| `--excellon-separate-th` | Separate PTH and NPTH into two files |
| `--excellon-units mm` | Metric drill coordinates |
| `--excellon-zeros-format decimal` | Decimal point format (2:4 equivalent) |
| `--drill-origin absolute` | Absolute coordinates (not relative to aux origin) |

### Pick-and-Place (CPL)

```bash
kicad-cli pcb export pos \
  --output ./gerbers/board_cpl.csv \
  --format csv \
  --units mm \
  --side both \
  --exclude-dnp \
  board.kicad_pcb
```

### Bill of Materials (BOM)

```bash
kicad-cli sch export bom \
  --output ./gerbers/board_bom.csv \
  --fields "Reference,Value,Footprint,QUANTITY,DNP" \
  --labels "Designator,Value,Footprint,Qty,DNP" \
  --group-by "Value,Footprint" \
  --sort-field "Reference" \
  --exclude-dnp \
  board.kicad_sch
```

---

## Post-Processing

### Rename Edge Cuts

JLCPCB accepts `.gm1` but `.GKO` is the traditional convention:

```bash
mv board-Edge_Cuts.gm1 board-Edge_Cuts.GKO
```

### Convert CPL to JLCPCB Format

KiCad CPL columns: `Ref, Val, Package, PosX, PosY, Rot, Side`
JLCPCB expects: `Designator, Val, Package, Mid X, Mid Y, Rotation, Layer`

```python
import csv

with open('board_cpl.csv', 'r') as f:
    reader = csv.DictReader(f)
    rows = list(reader)

with open('board_cpl_jlcpcb.csv', 'w', newline='') as f:
    writer = csv.writer(f)
    writer.writerow(['Designator', 'Val', 'Package', 'Mid X', 'Mid Y', 'Rotation', 'Layer'])
    for row in rows:
        side = 'T' if row['Side'] == 'top' else 'B'
        writer.writerow([
            row['Ref'], row['Val'], row['Package'],
            f"{float(row['PosX']):.4f}mm",
            f"{float(row['PosY']):.4f}mm",
            row['Rot'], side
        ])
```

### Convert BOM to JLCPCB Format

JLCPCB assembly requires an LCSC Part # column:

```python
# Add empty LCSC column — fill in manually or from your parts list
writer.writerow(['Comment', 'Designator', 'Footprint', 'LCSC Part #'])
for row in bom_rows:
    writer.writerow([row['Value'], row['Designator'], row['Footprint'], ''])
```

### Create Upload ZIP

```python
import zipfile, glob

with zipfile.ZipFile('board_JLCPCB.zip', 'w', zipfile.ZIP_DEFLATED) as zf:
    for pattern in ['*.gtl', '*.gbl', '*.g1', '*.g2', '*.gto', '*.gbo',
                    '*.gts', '*.gbs', '*.gtp', '*.gbp', '*.GKO', '*.drl']:
        for f in glob.glob(f'gerbers/{pattern}'):
            zf.write(f, os.path.basename(f))
```

---

## JLCPCB Order Settings

| Setting | Value |
|---------|-------|
| Base material | FR-4 |
| Layers | 4 |
| Thickness | 1.6mm |
| Min track/spacing | 0.1mm / 0.1mm |
| Min hole size | 0.3mm |
| Surface finish | HASL (lead-free) or ENIG |
| Copper weight | 1 oz outer, 0.5 oz inner |
| Via process | Tenting |
| Impedance control | No (unless RF design) |

Upload the ZIP at https://jlcpcb.com, verify the Gerber preview matches your design, and place the order.

For SMT assembly: toggle "PCB Assembly" and upload the CPL and BOM CSVs separately.
