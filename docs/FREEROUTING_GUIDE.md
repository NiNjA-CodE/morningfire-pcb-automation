# Freerouting Integration Guide for 4-Layer KiCad Boards

How to use Freerouting (Java autorouter) with KiCad MCP on multi-layer PCBs, including the critical DSN patching required for boards with more than 2 copper layers.

---

## The Problem

The KiCad MCP server's `export_dsn` (SWIG backend) only produces a **2-layer DSN file** — even for 4-layer boards. Freerouting will route using only F.Cu and B.Cu, ignoring inner layers entirely. This means:

- No In1.Cu / In2.Cu routing
- No inner-layer GND plane
- No 4-layer via padstacks
- PTH pads missing inner-layer shapes (causing DRC violations)

You must **manually patch the DSN** after export to enable 4-layer routing.

---

## DSN Coordinate System

```
KiCad (mm)  -->  DSN:    x_dsn = x_mm * 1000
                         y_dsn = -y_mm * 1000  (Y is negated!)

DSN         -->  KiCad:  x_mm = x_dsn / 10000
                         y_mm = -y_dsn / 10000

Board boundary: Add ~50um margin
  Example: 80mm x 60mm board
  DSN boundary: 80050 x -60050 (with margin)
```

---

## Step-by-Step: Patching DSN for 4 Layers

### 1. Add Inner Layer Definitions

Find the `(structure` section and replace the 2-layer definition:

```
; BEFORE (2-layer):
(layer F.Cu  (type signal) (property (index 0)))
(layer B.Cu  (type signal) (property (index 1)))

; AFTER (4-layer):
(layer F.Cu   (type signal) (property (index 0)))
(layer In1.Cu (type signal) (property (index 1)))
(layer In2.Cu (type signal) (property (index 2)))
(layer B.Cu   (type signal) (property (index 3)))
```

### 2. Add Inner-Layer Shapes to PTH Padstacks

Every through-hole padstack (`Round[A]`, `Oval[A]`, etc.) needs shapes on the inner layers. Find each padstack definition and add In1.Cu/In2.Cu shapes:

```
(padstack "Round[A]Pad_1700_um"
  (shape (circle F.Cu 1700))
  (shape (circle In1.Cu 1700))    ; <-- ADD
  (shape (circle In2.Cu 1700))    ; <-- ADD
  (shape (circle B.Cu 1700))
  (attach off)
)
```

Do this for **every** PTH padstack. If you miss one, Freerouting won't route to inner layers through that pad.

### 3. Define 4-Layer Via Padstacks

Replace 2-layer via padstacks with 4-layer versions:

```
(padstack "Via[0-3]_600:300_um"
  (shape (circle F.Cu 600))
  (shape (circle In1.Cu 600))
  (shape (circle In2.Cu 600))
  (shape (circle B.Cu 600))
  (attach off)
)
(padstack "Via[0-3]_800:400_um"
  (shape (circle F.Cu 800))
  (shape (circle In1.Cu 800))
  (shape (circle In2.Cu 800))
  (shape (circle B.Cu 800))
  (attach off)
)
```

The naming convention `Via[0-3]` indicates layers 0 (F.Cu) through 3 (B.Cu).

### 4. Add GND Plane on In1.Cu

In the `(structure` section, add a GND plane polygon:

```
(plane GND (polygon In1.Cu 0
  -25 25
  80025 25
  80025 -60025
  -25 -60025
))
```

Coordinates use the DSN system (×1000, y-negated). The polygon should cover the full board with ~25um margin.

### 5. Update the Via Rule

In the `(rule` section, reference the 4-layer via:

```
(via "Via[0-3]_600:300_um" "Via[0-3]_800:400_um")
```

### 6. Clear Existing Wiring

Replace the wiring section with empty:

```
(wiring
)
```

---

## Running Freerouting

### Basic Usage

```bash
java -jar freerouting.jar -de board.dsn -do board.ses -mp 80 -mt 1 -dl
```

| Flag | Meaning |
|------|---------|
| `-de` | Design input (DSN file) |
| `-do` | Design output (SES file) |
| `-mp` | Max passes (higher = more optimization, 50-95 typical) |
| `-mt` | Max threads (1 = deterministic, reproducible) |
| `-dl` | Don't launch GUI |

### Best-of-N Strategy

Different `-mp` values produce different routing solutions. Run Freerouting N times with varied parameters and keep the best:

```python
mp_values = [50, 55, 60, 65, 70, 75, 80, 85, 90, 95]
best_score = 0

for mp in mp_values:
    run_freerouting(dsn_file, ses_file, mp=mp)
    nets, wires, vias = parse_ses(ses_file)

    # Score: prioritize total nets, then wire count
    score = len(nets) * 1000 + wires
    if all_target_nets_routed(nets):
        score += 50000  # Big bonus

    if score > best_score:
        save_as_best(ses_file)
        best_score = score
```

See `scripts/routing/freeroute_runner.py` for the full implementation.

---

## Importing SES Results

The SES file uses a different coordinate resolution than the DSN:

```python
def ses_to_mm(val):
    """Convert SES coordinate to KiCad mm."""
    return round(int(val) / 10000, 6)

# Wire paths: divide by 10000, negate Y
# Via positions: divide by 10000, negate Y
# Via sizes: divide by 1000 (different scale!)
```

### Wire Format in SES

```
(net NET_NAME
  (wire
    (path F.Cu 2000       ; layer, width (in SES units)
      12345 -67890        ; x1, y1
      12345 -89012        ; x2, y2
    )
  )
  (via "Via[0-3]_600:300_um" 34567 -12345)  ; via type, x, y
)
```

### KiCad PCB Via Syntax

**Important:** KiCad via layers use only start/end layers, NOT all 4:

```
; CORRECT:
(via
  (at 3.4567 1.2345)
  (size 0.6)
  (drill 0.3)
  (layers "F.Cu" "B.Cu")      ; Only start and end!
  (net "GND")
  (uuid "...")
)

; WRONG — KiCad rejects this:
(via
  (at 3.4567 1.2345)
  (size 0.6)
  (drill 0.3)
  (layers "F.Cu" "In1.Cu" "In2.Cu" "B.Cu")  ; ERROR!
  ...
)
```

See `scripts/routing/import_ses.py` for the full import implementation.

---

## The SWIG Position Cache Problem

The KiCad MCP's SWIG backend caches component positions in memory. If you:

1. Modify positions in the PCB file via Python script
2. Then call any MCP tool that writes (e.g., `refill_zones`, `route_pad_to_pad`)

...the SWIG backend will **overwrite your file with stale cached positions**, silently reverting all changes.

### Solution

**Never mix MCP write operations with Python file edits.** Do all MCP operations first, then all Python file edits last. Or better: do everything via Python scripts and use `kicad-cli` for DRC/export instead of MCP tools.

The position-fix scripts (`fix_positions.py`, `fix_dsn_positions.py`) exist to correct positions after SWIG corruption.

---

## Troubleshooting

| Symptom | Cause | Fix |
|---------|-------|-----|
| Freerouting only routes on 2 layers | DSN missing inner layers | Patch DSN per steps 1-5 above |
| "Via padstack not found" | Missing 4-layer via definition | Add `Via[0-3]_600:300_um` padstack |
| Components at wrong positions after import | SWIG cache overwrote file | Run `fix_positions.py` after import |
| Nets routed but DRC shows shorts on B.Cu | GND vias checked F.Cu only | Use all-layer collision checking |
| 0 nets routed | Wiring section not cleared | Clear `(wiring )` in DSN |
| Board outline wrong after DSN fix | Partial boundary coordinate update | Check all 4 boundary coordinates match |
