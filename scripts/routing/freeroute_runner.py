#!/usr/bin/env python3
"""Run Freerouting multiple times and keep the best result.

Scores each attempt by: most nets routed, most segments, fewest issues.
Prioritizes total routing quality, with a bonus when all target nets are routed.

Usage:
    python freeroute_runner.py --dsn board.dsn --ses board.ses --jar freerouting.jar
    python freeroute_runner.py --dsn board.dsn --ses board.ses --jar freerouting.jar --attempts 5

Configuration:
    Edit TARGET_NETS below (or pass --targets) to specify which nets are
    critical for your design. The scorer awards a large bonus when every
    target net is routed.
"""
import argparse
import subprocess
import re
import shutil
import os
import sys

# ---------------------------------------------------------------------------
# Default configuration -- override via CLI flags or edit here
# ---------------------------------------------------------------------------

# Nets that are critical for your design.  The scorer awards a big bonus
# when *all* of them appear in the routed SES output.
TARGET_NETS = {"NET1", "NET2", "NET3", "NET4", "NET5"}

# Max-pass values cycled across attempts (one per attempt, wraps around)
PASS_SCHEDULE = [50, 60, 65, 70, 75, 80, 85, 90, 55, 95]

DEFAULT_ATTEMPTS = 10


def find_java(java_home=None):
    """Return path to java executable."""
    if java_home:
        candidate = os.path.join(java_home, "bin", "java.exe" if os.name == "nt" else "java")
        if os.path.isfile(candidate):
            return candidate
    # Fall back to PATH
    return "java"


def score_ses(ses_text, target_nets):
    """Parse a SES file and return (score, info_string, missing_targets)."""
    nets = set(re.findall(r'\(net (\S+)\s*\n\s*\(wire', ses_text))
    segs = len(re.findall(r'\(wire', ses_text))
    vias = len(re.findall(r'\(via ', ses_text))

    found_targets = target_nets & {n.strip('"') for n in nets}
    missing = target_nets - found_targets

    # Score: nets * 1000 + segments (prioritize total nets routed)
    score = len(nets) * 1000 + segs
    if not missing:
        score += 50000  # big bonus for all targets

    n_targets = len(target_nets)
    info = f"{len(nets)} nets, {segs} wires, {vias} vias, targets={len(found_targets)}/{n_targets}"
    return score, info, missing


def run(dsn_file, ses_file, jar, attempts, target_nets, java_home=None):
    best_ses = dsn_file.replace(".dsn", "_best.ses")
    java = find_java(java_home)

    best_score = 0
    best_info = ""

    for i in range(attempts):
        mp = PASS_SCHEDULE[i % len(PASS_SCHEDULE)]
        print(f"\n=== Attempt {i+1}/{attempts} (mp={mp}) ===")

        cmd = [java, "-jar", jar, "-de", dsn_file, "-do", ses_file, "-mp", str(mp), "-mt", "1", "-dl"]
        env = os.environ.copy()
        if java_home:
            env["JAVA_HOME"] = java_home
        subprocess.run(cmd, env=env, capture_output=True)

        with open(ses_file, "r") as f:
            ses = f.read()

        score, info, missing = score_ses(ses, target_nets)

        print(f"  {info}")
        if missing:
            print(f"  Missing targets: {missing}")
        else:
            print(f"  *** ALL TARGETS! ***")

        if score > best_score:
            best_score = score
            best_info = info
            shutil.copy2(ses_file, best_ses)
            print(f"  -> New best! (score={score})")

    shutil.copy2(best_ses, ses_file)
    print(f"\nBest result: {best_info} (score={best_score})")


def parse_args(argv=None):
    parser = argparse.ArgumentParser(
        description="Run Freerouting multiple times and keep the best result."
    )
    parser.add_argument("--dsn", required=True, help="Path to the Specctra DSN file")
    parser.add_argument("--ses", required=True, help="Path for the SES output file")
    parser.add_argument("--jar", required=True, help="Path to freerouting.jar")
    parser.add_argument("--java-home", default=None, help="JAVA_HOME directory (optional)")
    parser.add_argument("--attempts", type=int, default=DEFAULT_ATTEMPTS,
                        help=f"Number of routing attempts (default: {DEFAULT_ATTEMPTS})")
    parser.add_argument("--targets", nargs="*", default=None,
                        help="Critical net names to track (default: built-in TARGET_NETS)")
    return parser.parse_args(argv)


if __name__ == "__main__":
    args = parse_args()
    targets = set(args.targets) if args.targets else TARGET_NETS
    run(
        dsn_file=args.dsn,
        ses_file=args.ses,
        jar=args.jar,
        attempts=args.attempts,
        target_nets=targets,
        java_home=args.java_home,
    )
