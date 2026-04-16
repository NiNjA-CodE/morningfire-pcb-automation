#!/usr/bin/env python3
"""Remove duplicate footprints from a KiCad .kicad_pcb file.

When a PCB is updated from the schematic multiple times, or footprints are
copy-pasted manually, duplicate instances of the same reference designator
can appear.  KiCad's DRC flags these, and Freerouting may produce incorrect
results.

This script finds every footprint block, groups by Reference designator,
keeps only the first occurrence of each, and removes the rest.  A balanced-
parenthesis parser is used so nested S-expressions are handled correctly.

Usage:
    python dedup_pcb.py board.kicad_pcb
    python dedup_pcb.py board.kicad_pcb --dry-run
"""
import argparse
import re
from collections import defaultdict


def find_footprint_blocks(content):
    """Locate all top-level (footprint ...) blocks and their Reference values.

    Uses a parenthesis-depth counter with string-escape awareness so that
    quoted strings containing parens do not break the parser.

    Returns a list of (start_index, end_index, reference, block_text) tuples.
    """
    footprints = []
    i = 0
    while i < len(content):
        idx = content.find('\t(footprint "', i)
        if idx == -1:
            break

        depth = 0
        j = idx
        in_str = False
        while j < len(content):
            c = content[j]
            if in_str:
                if c == "\\" and j + 1 < len(content):
                    j += 2
                    continue
                elif c == '"':
                    in_str = False
            else:
                if c == '"':
                    in_str = True
                elif c == '(':
                    depth += 1
                elif c == ')':
                    depth -= 1
                    if depth == 0:
                        block = content[idx:j + 1]
                        ref_match = re.search(r'property "Reference" "([^"]+)"', block)
                        ref = ref_match.group(1) if ref_match else "UNKNOWN"
                        footprints.append((idx, j + 1, ref, block))
                        break
            j += 1
        i = j + 1 if j < len(content) else idx + 1

    return footprints


def main():
    parser = argparse.ArgumentParser(
        description="Remove duplicate footprints from a KiCad PCB file.",
    )
    parser.add_argument("pcb_file", help="Path to the .kicad_pcb file")
    parser.add_argument("--dry-run", action="store_true",
                        help="Report duplicates without modifying the file")
    args = parser.parse_args()

    with open(args.pcb_file, 'r') as f:
        content = f.read()

    footprints = find_footprint_blocks(content)
    print(f"Found {len(footprints)} footprint blocks")

    by_ref = defaultdict(list)
    for idx, end, ref, block in footprints:
        by_ref[ref].append((idx, end, block))

    dups = {ref: entries for ref, entries in by_ref.items() if len(entries) > 1}
    print(f"Duplicated references: {len(dups)}")
    for ref in sorted(dups.keys()):
        print(f"  {ref}: {len(dups[ref])} copies")

    if not dups:
        print("No duplicates found -- nothing to do.")
        return

    if args.dry_run:
        print("\n[dry-run] No changes written.")
        return

    # Remove duplicates -- keep first occurrence, remove the rest
    removals = []
    for ref, entries in dups.items():
        for idx, end, block in entries[1:]:
            removals.append((idx, end))

    # Remove from back to front so indices stay valid
    removals.sort(key=lambda x: x[0], reverse=True)

    for start, end in removals:
        # Also consume trailing whitespace
        while end < len(content) and content[end] in '\n\r\t ':
            end += 1
        content = content[:start] + content[end:]

    print(f"Removed {len(removals)} duplicate footprints")

    # Sanity check
    opens = content.count('(')
    closes = content.count(')')
    print(f"Parens balanced: {opens == closes} ({opens}/{closes})")

    remaining = len(find_footprint_blocks(content))
    print(f"Remaining footprints: {remaining}")

    with open(args.pcb_file, 'w') as f:
        f.write(content)
    print(f"Saved {args.pcb_file}")


if __name__ == "__main__":
    main()
