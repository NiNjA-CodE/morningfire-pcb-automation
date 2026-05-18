# Known Issues in `mixelpixx/KiCAD-MCP-Server` (and how this toolkit works around them)

The morningfire automation scripts in this repo were written specifically
to work *around* a handful of MCP-server bugs that bit us during real
board work. This document records them in one place so:

1. New users know what they're walking into.
2. The toolkit's "do edits in Python after MCP is done" architecture has a
   clear rationale that isn't just folklore.
3. We can track when each is fixed upstream and stop carrying the
   workaround.

The notes below were collected against KiCAD-MCP-Server commits up to
**`c538714` (PR #186)** on `mixelpixx/KiCAD-MCP-Server` and **KiCad 10.0.0**
on Windows.

---

## 1. Library path resolver hard-codes `C:\Program Files\KiCad\<version>`

**Symptom:** `list_symbol_libraries` returns `Found 0 symbol libraries`
even though KiCad is installed and the user's `sym-lib-table` is valid.
`add_schematic_component` fails with `Symbol 'X' not found in library 'Y'`
for every standard symbol.

**Affected files:**
- `python/commands/library_symbol.py::_find_kicad_symbol_dir`
- `python/commands/library.py::_find_kicad_footprint_dir`
- `python/commands/dynamic_symbol_loader.py::find_kicad_symbol_libraries`
- `python/commands/dynamic_symbol_loader.py::_resolve_sym_uri`

**Root cause:** Each function carries an explicit list of paths it will
search, hard-coded to `C:\Program Files\KiCad\9.0` /
`C:\Program Files\KiCad\8.0` (and the macOS/Linux equivalents). KiCad 10
isn't in the list, and any install on a different drive (e.g. `K:\KiCad`
or `D:\KiCad`) is invisible regardless of version.

**Workaround:** `scripts/utils/patch_mcp.py` extends those lists with
KiCad 10 paths and any user-specified install root, in-place on your
local MCP checkout. It is idempotent and a no-op if the patches are
already applied.

**Upstream status:** Not filed yet — patch is local-only because the
proper fix is "read the env var `KICAD10_SYMBOL_DIR` reliably," which
needs more refactoring than the tactical lists.

---

## 2. `get_schematic_pin_locations` returned Y-flipped coordinates (FIXED upstream)

**Symptom:** Net labels placed at coordinates returned by
`get_schematic_pin_locations` for asymmetric multi-pin ICs (ESP32-WROOM-32,
SN65HVD230, USB-C receptacles, microSD sockets) land on the *wrong* pin
— mirrored vertically around the symbol centre. ERC reports dangling
labels and the resulting netlist short-circuits unrelated nets.

For symmetric two-pin parts (Device:R, Device:C) the bug was invisible
because pin 1 and pin 2 are electrically interchangeable.

**Root cause:** KiCad library symbols use Y-up coordinates; schematic
files use Y-down. The pre-fix code added `pin_rel_y` to the symbol
position without inverting it.

**Upstream status:** Fixed.

- [Issue #135](https://github.com/mixelpixx/KiCAD-MCP-Server/issues/135) — original report
- [PR #179](https://github.com/mixelpixx/KiCAD-MCP-Server/pull/179) — fix landed
  (refactored the Y-flip handling into `WireDragger.pin_world_xy`)
- [PR #188](https://github.com/mixelpixx/KiCAD-MCP-Server/pull/188) — adds an
  asymmetric multi-pin regression test that locks the behaviour in

**Min-safe upstream commit:** `ff6ae63` (the PR #179 merge) or later.

---

## 3. In-memory board cache desyncs from the filename pointer

**Symptom:** After working on project A, then "switching" to project B,
the MCP can end up in a state where:

- `get_board_info` reports B's filename, but
- `get_component_list` returns A's components, and
- the next `import_ses` / `place_component` / `save_project` writes a
  **Frankenstein file** that mixes the two — destroying both projects.

This is brutal because the destructive write looks like it succeeded —
the MCP returns `success: true` and component counts that match the
schematic, just from the wrong project.

**Reproduction:**
1. `open_project A.kicad_pro`
2. Make any change (e.g. `move_component`)
3. `open_project B.kicad_pro` (some MCP versions only refresh part of the
   internal state)
4. Call any mutating tool — the write goes to B's path but uses A's data

**Workaround (mandatory in this toolkit):**

> All board mutations are performed by direct Python scripts using
> `pcbnew.LoadBoard()` / `board.Save()` **after** every MCP tool call has
> completed. We never alternate "MCP write" → "Python read" → "MCP write"
> on the same file.

The scripts in `scripts/` follow this rule strictly. If you build new
automation on top of them, do the same: do all your MCP queries first,
collect the data you need, then operate on the file via `pcbnew`.

**Upstream status:** Not filed — the proper fix requires the MCP to
either (a) refuse a second `open_project` until the first is explicitly
closed or (b) hard-reset every internal cache on each `open_project`.
Both are substantial changes. Filing as an issue is on the TODO list.

---

## 4. `kicad-skip` package: install name vs import name confusion

**Symptom:** Server startup logs `Failed to import command handlers: No
module named 'skip'`. Every schematic-tool call fails with the same
import error.

**Root cause:** `requirements.txt` lists `kicad-skip>=0.1.0` (the PyPI
distribution name) but the Python module imports it as `import skip`
(the package's own internal name). If your install doesn't install
`kicad-skip` into the **same** Python interpreter the MCP server is
spawned with, you get the cryptic message above.

**Workaround:** Install into KiCad's bundled Python explicitly:

```bash
"C:/Program Files/KiCad/10.0/bin/python.exe" -m pip install kicad-skip
# or
"K:/KiCad/bin/python.exe" -m pip install kicad-skip
```

`scripts/utils/patch_mcp.py` runs this for you when given `--kicad-python`.

**Upstream status:** Not a bug per se — just a setup gotcha. Worth a
sentence in the MCP's README; filed as a docs suggestion.

---

## Verifying your local MCP is fixed

After running `scripts/utils/patch_mcp.py`, restart the MCP server and
run this sanity check:

```python
# in any test schematic with an ESP32-WROOM-32 at (150, 110)
mcp.get_schematic_pin_locations(reference="U3")
# Pin 3 (EN) must return y ≈ 79.52, NOT y ≈ 140.48
```

If you see y ≈ 140.48 you are running pre-PR-#179 code — update your
MCP checkout or apply the upstream patch manually.
