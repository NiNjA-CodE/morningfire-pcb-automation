#!/usr/bin/env python3
"""Remove all traces (segments) and vias from a KiCad PCB file.

Useful for clearing routed copper before re-running an autorouter.
Handles both multi-line and single-line segment/via formats.

Usage:
    python strip_traces.py --pcb board.kicad_pcb
"""
import argparse
import re


def strip(pcb_path):
    with open(pcb_path, "r") as f:
        content = f.read()

    # Count before
    seg_count = len(re.findall(r'\t\(segment\b', content))
    via_count = len(re.findall(r'\t\(via\b', content))
    print(f"Before: {seg_count} segments, {via_count} vias")

    # Remove multi-line segment blocks (tab-indented)
    content = re.sub(r'\t\(segment\n(?:\t\t[^\n]+\n)+\t\)\n', '', content)

    # Remove multi-line via blocks
    content = re.sub(r'\t\(via\n(?:\t\t[^\n]+\n)+\t\)\n', '', content)

    # Also try single-line format just in case
    content = re.sub(r'\t\(segment [^\n]+\n', '', content)
    content = re.sub(r'\t\(via [^\n]+\n', '', content)

    # Count after
    seg_count2 = len(re.findall(r'\t\(segment\b', content))
    via_count2 = len(re.findall(r'\t\(via\b', content))
    print(f"After: {seg_count2} segments, {via_count2} vias")

    opens = content.count('(')
    closes = content.count(')')
    print(f"Parens balanced: {opens == closes} ({opens}/{closes})")

    with open(pcb_path, "w") as f:
        f.write(content)
    print("Traces stripped. File saved.")


def parse_args(argv=None):
    parser = argparse.ArgumentParser(
        description="Remove all traces (segments) and vias from a KiCad PCB file."
    )
    parser.add_argument("--pcb", required=True, help="Path to the .kicad_pcb file")
    return parser.parse_args(argv)


if __name__ == "__main__":
    args = parse_args()
    strip(args.pcb)
