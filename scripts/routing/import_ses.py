#!/usr/bin/env python3
"""Import Freerouting SES results into a KiCad PCB file.

Parses the Specctra SES output (wires and vias) and writes corresponding
KiCad segment/via entries into the .kicad_pcb file.

SES coordinate convention: resolution um 10, so divide by 10000 for mm
and negate the Y axis.

Usage:
    python import_ses.py --pcb board.kicad_pcb --ses board.ses
"""
import argparse
import re
import uuid as uuid_mod


def ses_to_mm(val):
    """Convert a SES coordinate value (resolution um 10) to millimetres."""
    return round(int(val) / 10000, 6)


def parse_ses(ses_text):
    """Parse wire segments and vias from SES text.

    Returns:
        segments: list of (net, layer, width_mm, x1, y1, x2, y2)
        vias:     list of (net, x, y, size_mm, drill_mm)
    """
    net_pattern = r'\(net (\S+)\n(.*?)\n      \)'
    net_blocks = re.findall(net_pattern, ses_text, re.DOTALL)

    segments = []
    vias = []

    wire_pattern = r'\(path (\S+) (\d+)\n\s+([\d\s\n-]+?)\s*\)'
    via_pattern = r'\(via "?Via\[0-\d\]_(\d+):(\d+)_um"? (\d+) (-?\d+)\s*\)'

    for net_name, net_content in net_blocks:
        clean_name = net_name.strip('"')

        # Wire paths
        for m in re.finditer(wire_pattern, net_content):
            layer = m.group(1)
            width_ses = int(m.group(2))
            coords_str = m.group(3)

            width_mm = round(width_ses / 10000, 4)
            coords = coords_str.split()
            points = []
            for i in range(0, len(coords), 2):
                x = ses_to_mm(coords[i])
                y = -ses_to_mm(coords[i + 1])  # negate y
                points.append((x, y))

            for i in range(len(points) - 1):
                x1, y1 = points[i]
                x2, y2 = points[i + 1]
                segments.append((clean_name, layer, width_mm, x1, y1, x2, y2))

        # Vias
        for m in re.finditer(via_pattern, net_content):
            via_diam = int(m.group(1))
            via_drill = int(m.group(2))
            x = ses_to_mm(m.group(3))
            y = -ses_to_mm(m.group(4))

            size_mm = round(via_diam / 1000, 4)
            drill_mm = round(via_drill / 1000, 4)
            vias.append((clean_name, x, y, size_mm, drill_mm))

    return segments, vias


def build_kicad_items(segments, vias):
    """Convert parsed segments/vias into KiCad PCB text blocks."""
    seg_lines = []
    for net_name, layer, width, x1, y1, x2, y2 in segments:
        uid = str(uuid_mod.uuid4())
        seg = (
            f'\t(segment\n'
            f'\t\t(start {x1} {y1})\n'
            f'\t\t(end {x2} {y2})\n'
            f'\t\t(width {width})\n'
            f'\t\t(layer "{layer}")\n'
            f'\t\t(net "{net_name}")\n'
            f'\t\t(uuid "{uid}")\n'
            f'\t)\n'
        )
        seg_lines.append(seg)

    via_lines = []
    for net_name, x, y, size, drill in vias:
        uid = str(uuid_mod.uuid4())
        v = (
            f'\t(via\n'
            f'\t\t(at {x} {y})\n'
            f'\t\t(size {size})\n'
            f'\t\t(drill {drill})\n'
            f'\t\t(layers "F.Cu" "B.Cu")\n'
            f'\t\t(net "{net_name}")\n'
            f'\t\t(uuid "{uid}")\n'
            f'\t)\n'
        )
        via_lines.append(v)

    return seg_lines, via_lines


def main(pcb_path, ses_path):
    with open(pcb_path, "r") as f:
        pcb = f.read()
    with open(ses_path, "r") as f:
        ses = f.read()

    segments, vias = parse_ses(ses)
    print(f"Found {len(segments)} segments, {len(vias)} vias in SES")

    seg_lines, via_lines = build_kicad_items(segments, vias)

    # Insert before final closing paren
    all_new = ''.join(seg_lines) + ''.join(via_lines)
    last_paren = pcb.rfind('\n)')
    pcb = pcb[:last_paren] + '\n' + all_new + pcb[last_paren:]

    with open(pcb_path, "w") as f:
        f.write(pcb)

    print(f"Wrote {len(seg_lines)} segments + {len(via_lines)} vias to PCB")
    print("Done!")


def parse_args(argv=None):
    parser = argparse.ArgumentParser(
        description="Import Freerouting SES results into a KiCad PCB file."
    )
    parser.add_argument("--pcb", required=True, help="Path to the .kicad_pcb file")
    parser.add_argument("--ses", required=True, help="Path to the .ses file")
    return parser.parse_args(argv)


if __name__ == "__main__":
    args = parse_args()
    main(args.pcb, args.ses)
