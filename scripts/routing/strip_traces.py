#!/usr/bin/env python3
"""Remove traces (segments) and vias from a KiCad PCB file.

By default removes ALL segments and vias — the same behaviour the script
has always had. Optional filters let you strip a subset:

  --net REGEX        only items whose net matches the regex
  --layer NAME       only items on the named layer (segments only; vias are PTH)
  --width MM         only segments at exactly this width (mm)
  --width-min MM     only segments wider than or equal to this
  --width-max MM     only segments narrower than or equal to this
  --refs A,B,C       only items whose midpoint falls within the bounding
                     box of these footprints (+ --margin mm halo)
  --margin MM        bounding-box halo for --refs (default 2.0)
  --keep-vias        strip segments only, keep vias

Combine any of the above with AND semantics. With no filters, behaviour is
identical to pre-existing scripts that called strip(pcb_path).

Usage:
    python strip_traces.py --pcb board.kicad_pcb
    python strip_traces.py --pcb board.kicad_pcb --width 0.25 --layer B.Cu
    python strip_traces.py --pcb board.kicad_pcb --net 'USB_D[PM]'
    python strip_traces.py --pcb board.kicad_pcb --refs J2,SW3,D5 --margin 3
    python strip_traces.py --pcb board.kicad_pcb --keep-vias --dry-run
"""
import argparse
import re


# ---------------------------------------------------------------------------
# Item parsing — segments and vias are written as small s-exprs that we can
# match with greedy paren-balanced regex. The KiCad writer always emits one
# top-level (segment ...) or (via ...) per block with no nested parens
# inside, so a single-level paren-counter is enough.
# ---------------------------------------------------------------------------


_ITEM_RE = re.compile(
    r'\t\((segment|via)\b'      # opening, captures kind
    r'(?:\n\t\t[^\n]+)+'        # multi-line body (one or more "\t\t...")
    r'\n\t\)\n',                # closing on its own line
    re.MULTILINE,
)

_FLAT_ITEM_RE = re.compile(
    r'\t\((segment|via)\b[^\n]+\n'
)


def _parse_field(body, name):
    """Pull '(name VAL)' out of a segment/via body; return VAL as string or None."""
    m = re.search(rf'\({re.escape(name)}\s+"?([^)"\s]+)', body)
    return m.group(1) if m else None


def _parse_xy_pair(body, key):
    """Extract '(start X Y)' or '(end X Y)' as (float, float) or None."""
    m = re.search(rf'\({re.escape(key)}\s+([\d.\-]+)\s+([\d.\-]+)', body)
    return (float(m.group(1)), float(m.group(2))) if m else None


def _segment_midpoint(body):
    s = _parse_xy_pair(body, "start")
    e = _parse_xy_pair(body, "end")
    if s is None or e is None:
        return None
    return ((s[0] + e[0]) / 2, (s[1] + e[1]) / 2)


def _via_position(body):
    return _parse_xy_pair(body, "at")


# ---------------------------------------------------------------------------
# Net code -> net name lookup, parsed from (net N "NAME") declarations at
# the top of the .kicad_pcb. Used to filter by net name.
# ---------------------------------------------------------------------------


def _net_code_to_name(content):
    """Return {int net_code: str net_name}. KiCad puts (net N "NAME") near the top."""
    out = {0: ""}
    for m in re.finditer(r'\(net\s+(\d+)\s+"([^"]*)"\)', content):
        out[int(m.group(1))] = m.group(2)
    return out


# ---------------------------------------------------------------------------
# Footprint bounding boxes for --refs filter.
# ---------------------------------------------------------------------------


_FOOTPRINT_BLOCK_RE = re.compile(
    r'\(footprint\s+"[^"]+"',
)


def _find_footprint_blocks(content):
    """Yield (start, end) char offsets of each top-level (footprint ...) block."""
    for m in _FOOTPRINT_BLOCK_RE.finditer(content):
        start = m.start()
        depth = 0
        i = start
        while i < len(content):
            c = content[i]
            if c == "(":
                depth += 1
            elif c == ")":
                depth -= 1
                if depth == 0:
                    yield start, i + 1
                    break
            i += 1


def _footprint_reference(block):
    m = re.search(r'\(property\s+"Reference"\s+"([^"]+)"', block)
    return m.group(1) if m else None


def _footprint_anchor(block):
    """First (at X Y[ rot]) inside the block — the footprint origin."""
    m = re.search(r'\(at\s+([\d.\-]+)\s+([\d.\-]+)', block)
    return (float(m.group(1)), float(m.group(2))) if m else None


def _footprint_bbox(content, refs, margin_mm):
    """Compute a combined AABB enclosing the named footprints + margin.

    Returns (xmin, ymin, xmax, ymax) in mm or None if no refs matched.
    """
    refs = set(refs)
    found = []
    for s, e in _find_footprint_blocks(content):
        block = content[s:e]
        ref = _footprint_reference(block)
        if ref not in refs:
            continue
        anchor = _footprint_anchor(block)
        if anchor is None:
            continue
        # Approx body size from the courtyard segments inside the block.
        # If we can't find any, fall back to a small ±2.5mm halo so the
        # anchor still contributes.
        xs, ys = [anchor[0]], [anchor[1]]
        for cm in re.finditer(
            r'\((?:gr_line|fp_line)\s*\(start\s+([\d.\-]+)\s+([\d.\-]+)\)'
            r'\s*\(end\s+([\d.\-]+)\s+([\d.\-]+)\)',
            block,
        ):
            xs.extend([float(cm.group(1)) + anchor[0], float(cm.group(3)) + anchor[0]])
            ys.extend([float(cm.group(2)) + anchor[1], float(cm.group(4)) + anchor[1]])
        # Pad anchors too (more reliable than gr_line / fp_line scraping)
        for pm in re.finditer(
            r'\(pad\s+"[^"]*"\s+\S+\s+\S+\s+\(at\s+([\d.\-]+)\s+([\d.\-]+)',
            block,
        ):
            xs.append(float(pm.group(1)) + anchor[0])
            ys.append(float(pm.group(2)) + anchor[1])
        found.append(ref)
        local_min_x, local_max_x = min(xs), max(xs)
        local_min_y, local_max_y = min(ys), max(ys)
        # accumulate into outer bbox
        if not hasattr(_footprint_bbox, "_acc"):
            pass
    if not found:
        return None
    # Re-iterate to compute global bbox cleanly (avoid stateful hack above):
    xmin = ymin = float("inf")
    xmax = ymax = float("-inf")
    for s, e in _find_footprint_blocks(content):
        block = content[s:e]
        ref = _footprint_reference(block)
        if ref not in refs:
            continue
        anchor = _footprint_anchor(block)
        if anchor is None:
            continue
        xs, ys = [anchor[0]], [anchor[1]]
        for cm in re.finditer(
            r'\((?:gr_line|fp_line)\s*\(start\s+([\d.\-]+)\s+([\d.\-]+)\)'
            r'\s*\(end\s+([\d.\-]+)\s+([\d.\-]+)\)',
            block,
        ):
            xs.extend([float(cm.group(1)) + anchor[0], float(cm.group(3)) + anchor[0]])
            ys.extend([float(cm.group(2)) + anchor[1], float(cm.group(4)) + anchor[1]])
        for pm in re.finditer(
            r'\(pad\s+"[^"]*"\s+\S+\s+\S+\s+\(at\s+([\d.\-]+)\s+([\d.\-]+)',
            block,
        ):
            xs.append(float(pm.group(1)) + anchor[0])
            ys.append(float(pm.group(2)) + anchor[1])
        xmin = min(xmin, min(xs))
        ymin = min(ymin, min(ys))
        xmax = max(xmax, max(xs))
        ymax = max(ymax, max(ys))
    if xmin == float("inf"):
        return None
    return xmin - margin_mm, ymin - margin_mm, xmax + margin_mm, ymax + margin_mm


def _point_in_bbox(pt, bbox):
    x, y = pt
    xmin, ymin, xmax, ymax = bbox
    return xmin <= x <= xmax and ymin <= y <= ymax


# ---------------------------------------------------------------------------
# Filter predicates
# ---------------------------------------------------------------------------


def _item_matches(kind, body, filters):
    """Return True iff this item should be stripped given the active filters.

    Semantics: filters compose with AND. Segment-only filters (--layer,
    --width*) cause non-segments (i.e. vias) to be EXCLUDED from the strip
    set, because a via cannot satisfy a segment-only selector. Likewise
    --keep-vias forces all vias to be retained regardless of other filters.
    """
    # --keep-vias trumps everything for vias
    if kind == "via" and filters.get("keep_vias"):
        return False

    has_layer_filter = bool(filters.get("layer"))
    has_width_filter = any(
        filters.get(k) is not None
        for k in ("width_exact", "width_min", "width_max")
    )

    # Segment-only filters exclude vias entirely from the removal set:
    # if the user said "strip width 0.25 segments" they did not mean vias.
    if kind == "via" and (has_layer_filter or has_width_filter):
        return False

    # Net filter — applies to both segments and vias
    net_regex = filters.get("net_regex")
    if net_regex is not None:
        net_code_str = _parse_field(body, "net")
        if net_code_str is None:
            return False
        try:
            net_code = int(net_code_str)
        except ValueError:
            return False
        net_name = filters["net_code_to_name"].get(net_code, "")
        if not net_regex.search(net_name):
            return False

    # Layer filter — segments only (already excluded vias above)
    if has_layer_filter and kind == "segment":
        seg_layer = _parse_field(body, "layer")
        if seg_layer != filters["layer"]:
            return False

    # Width filter — segments only
    if has_width_filter and kind == "segment":
        w_str = _parse_field(body, "width")
        if w_str is None:
            return False
        try:
            w = float(w_str)
        except ValueError:
            return False
        if filters.get("width_exact") is not None:
            if abs(w - filters["width_exact"]) > 1e-4:
                return False
        if filters.get("width_min") is not None and w < filters["width_min"] - 1e-4:
            return False
        if filters.get("width_max") is not None and w > filters["width_max"] + 1e-4:
            return False

    # Refs bbox filter — applies to both
    bbox = filters.get("bbox")
    if bbox is not None:
        mid = _segment_midpoint(body) if kind == "segment" else _via_position(body)
        if mid is None or not _point_in_bbox(mid, bbox):
            return False

    return True


def _any_filter_active(filters):
    return any(
        filters.get(k) is not None
        for k in (
            "net_regex", "layer",
            "width_exact", "width_min", "width_max",
            "bbox",
        )
    ) or filters.get("keep_vias", False)


# ---------------------------------------------------------------------------
# Main entry points
# ---------------------------------------------------------------------------


def strip(pcb_path, filters=None, dry_run=False):
    """Strip traces from pcb_path, honouring filters dict.

    filters keys (all optional):
        net_regex          re.Pattern compiled regex
        layer              str
        width_exact        float
        width_min          float
        width_max          float
        bbox               (xmin, ymin, xmax, ymax) in mm
        keep_vias          bool
        net_code_to_name   dict (computed automatically if not provided)
    """
    filters = dict(filters or {})

    with open(pcb_path, "r") as f:
        content = f.read()

    # Auto-build net code map if any net filter is active
    if "net_code_to_name" not in filters and filters.get("net_regex") is not None:
        filters["net_code_to_name"] = _net_code_to_name(content)

    # Inventory before
    before_segs = len(re.findall(r'\t\(segment\b', content))
    before_vias = len(re.findall(r'\t\(via\b', content))

    if not _any_filter_active(filters):
        # Old "strip everything" path — keep the original simple regex
        # substitutions for maximum compatibility with any edge cases the
        # filter parser doesn't yet handle.
        content = re.sub(r'\t\(segment\n(?:\t\t[^\n]+\n)+\t\)\n', '', content)
        content = re.sub(r'\t\(via\n(?:\t\t[^\n]+\n)+\t\)\n', '', content)
        content = re.sub(r'\t\(segment [^\n]+\n', '', content)
        content = re.sub(r'\t\(via [^\n]+\n', '', content)
        removed_segs = before_segs
        removed_vias = before_vias
    else:
        # Selective: parse each (segment|via) block, decide, splice.
        kept_parts = []
        cursor = 0
        removed_segs = 0
        removed_vias = 0
        for m in _ITEM_RE.finditer(content):
            kept_parts.append(content[cursor:m.start()])
            kind = m.group(1)
            body = m.group(0)
            if _item_matches(kind, body, filters):
                if kind == "segment":
                    removed_segs += 1
                else:
                    removed_vias += 1
                # drop it (don't append)
            else:
                kept_parts.append(body)
            cursor = m.end()
        kept_parts.append(content[cursor:])
        content = "".join(kept_parts)

    after_segs = len(re.findall(r'\t\(segment\b', content))
    after_vias = len(re.findall(r'\t\(via\b', content))

    print(f"Segments: {before_segs} -> {after_segs}  (removed {removed_segs})")
    print(f"Vias:     {before_vias} -> {after_vias}  (removed {removed_vias})")

    opens = content.count("(")
    closes = content.count(")")
    balanced = opens == closes
    print(f"Parens balanced: {balanced} ({opens}/{closes})")
    if not balanced:
        raise SystemExit("ERROR: paren imbalance after strip — refusing to write")

    if dry_run:
        print("Dry-run: no file written.")
        return {
            "before_segs": before_segs, "after_segs": after_segs,
            "before_vias": before_vias, "after_vias": after_vias,
            "removed_segs": removed_segs, "removed_vias": removed_vias,
        }

    with open(pcb_path, "w") as f:
        f.write(content)
    print("Traces stripped. File saved.")
    return {
        "before_segs": before_segs, "after_segs": after_segs,
        "before_vias": before_vias, "after_vias": after_vias,
        "removed_segs": removed_segs, "removed_vias": removed_vias,
    }


def parse_args(argv=None):
    parser = argparse.ArgumentParser(
        description="Remove traces (segments) and vias from a KiCad PCB file.",
    )
    parser.add_argument("--pcb", required=True, help="Path to the .kicad_pcb file")
    parser.add_argument("--net", help="Strip only items whose net name matches this regex")
    parser.add_argument("--layer", help="Strip only segments on this layer (e.g. B.Cu)")
    parser.add_argument("--width", type=float, help="Strip only segments at this exact width (mm)")
    parser.add_argument("--width-min", type=float, help="Strip only segments >= this width (mm)")
    parser.add_argument("--width-max", type=float, help="Strip only segments <= this width (mm)")
    parser.add_argument(
        "--refs",
        help="Comma-separated component references; only items inside the combined "
             "bounding box (+ --margin) of these footprints are stripped",
    )
    parser.add_argument(
        "--margin", type=float, default=2.0,
        help="Halo (mm) around the --refs bounding box (default: 2.0)",
    )
    parser.add_argument("--keep-vias", action="store_true",
                        help="Strip segments only, leave vias in place")
    parser.add_argument("--dry-run", action="store_true",
                        help="Report what would be stripped without writing")
    return parser.parse_args(argv)


def _build_filters_from_args(args, pcb_content):
    filters = {}
    if args.net:
        filters["net_regex"] = re.compile(args.net)
        filters["net_code_to_name"] = _net_code_to_name(pcb_content)
    if args.layer:
        filters["layer"] = args.layer
    if args.width is not None:
        filters["width_exact"] = args.width
    if args.width_min is not None:
        filters["width_min"] = args.width_min
    if args.width_max is not None:
        filters["width_max"] = args.width_max
    if args.refs:
        refs = [r.strip() for r in args.refs.split(",") if r.strip()]
        bbox = _footprint_bbox(pcb_content, refs, args.margin)
        if bbox is None:
            raise SystemExit(f"No footprints matched --refs {args.refs!r}")
        print(f"--refs bbox (mm, +{args.margin}mm halo): "
              f"({bbox[0]:.2f},{bbox[1]:.2f}) -> ({bbox[2]:.2f},{bbox[3]:.2f})")
        filters["bbox"] = bbox
    if args.keep_vias:
        filters["keep_vias"] = True
    return filters


if __name__ == "__main__":
    args = parse_args()
    with open(args.pcb, "r") as f:
        pcb_text = f.read()
    filters = _build_filters_from_args(args, pcb_text)
    strip(args.pcb, filters=filters, dry_run=args.dry_run)
