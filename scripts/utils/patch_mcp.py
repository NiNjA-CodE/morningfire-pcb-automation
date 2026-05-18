#!/usr/bin/env python3
"""Apply local fixes to a `mixelpixx/KiCAD-MCP-Server` checkout.

Fixes applied (see ../docs/MCP_KNOWN_ISSUES.md for full context):

  1. Library path resolver: teach the symbol/footprint library finders
     about KiCad 10 and about user-supplied non-standard install roots
     (e.g. K:\\KiCad). Affects:
         python/commands/library_symbol.py
         python/commands/library.py
         python/commands/dynamic_symbol_loader.py

  2. Install `kicad-skip` (and any other listed requirement) into the
     specific Python interpreter KiCad ships, so the spawned MCP
     subprocess finds them on `import skip`.

This script is **idempotent**: re-running it on an already-patched tree
is a no-op except for re-running pip install. It refuses to write if a
patch target file doesn't match the expected shape (i.e. you're on a
version of the MCP we haven't seen before) — surfacing the conflict
explicitly rather than silently mis-patching.

Usage:
    # Minimum: just patch paths
    python patch_mcp.py /path/to/KiCAD-MCP-Server

    # Add your KiCad install root so paths get appended
    python patch_mcp.py /path/to/KiCAD-MCP-Server --kicad-root K:/KiCad

    # Also install kicad-skip into KiCad's bundled Python
    python patch_mcp.py /path/to/KiCAD-MCP-Server \\
        --kicad-root K:/KiCad \\
        --kicad-python K:/KiCad/bin/python.exe

    # Dry-run: show what would change
    python patch_mcp.py /path/to/KiCAD-MCP-Server --dry-run
"""
import argparse
import re
import subprocess
import sys
from pathlib import Path


PATCH_TAG = "# morningfire-patch-applied"


# ---------------------------------------------------------------------------
# Patch 1: library_symbol.py — _find_kicad_symbol_dir
# ---------------------------------------------------------------------------

# We replace the path-list initializer + env-var loop in
# _find_kicad_symbol_dir with a version that includes KiCad 10 and an
# optional user-specified install root.

_LIB_SYMBOL_OLD_RE = re.compile(
    r"""        possible_paths = \[
            "/usr/share/kicad/symbols",
            "/usr/local/share/kicad/symbols",
            "C:/Program Files/KiCad/9\.0/share/kicad/symbols",
            "C:/Program Files/KiCad/8\.0/share/kicad/symbols",
            "/Applications/KiCad/KiCad\.app/Contents/SharedSupport/symbols",
        \]

        # Check environment variable
        if "KICAD9_SYMBOL_DIR" in os\.environ:
            possible_paths\.insert\(0, os\.environ\["KICAD9_SYMBOL_DIR"\]\)
        if "KICAD8_SYMBOL_DIR" in os\.environ:
            possible_paths\.insert\(0, os\.environ\["KICAD8_SYMBOL_DIR"\]\)"""
)


def _lib_symbol_new(extra_roots):
    extras = "\n".join(
        f'            "{root.rstrip("/")}/share/kicad/symbols",'
        for root in extra_roots
    )
    return f"""        # {PATCH_TAG}
        possible_paths = [
            "/usr/share/kicad/symbols",
            "/usr/local/share/kicad/symbols",
            "C:/Program Files/KiCad/10.0/share/kicad/symbols",
            "C:/Program Files/KiCad/9.0/share/kicad/symbols",
            "C:/Program Files/KiCad/8.0/share/kicad/symbols",
{extras}
            "/Applications/KiCad/KiCad.app/Contents/SharedSupport/symbols",
        ]

        # Check environment variable
        for _env in ("KICAD10_SYMBOL_DIR", "KICAD9_SYMBOL_DIR", "KICAD8_SYMBOL_DIR", "KICAD_SYMBOL_DIR"):
            if _env in os.environ:
                possible_paths.insert(0, os.environ[_env])"""


# ---------------------------------------------------------------------------
# Patch 2: library.py — _find_kicad_footprint_dir
# ---------------------------------------------------------------------------

_LIB_FP_OLD_RE = re.compile(
    r"""        possible_paths = \[
            "/usr/share/kicad/footprints",
            "/usr/local/share/kicad/footprints",
            "C:/Program Files/KiCad/9\.0/share/kicad/footprints",
            "C:/Program Files/KiCad/8\.0/share/kicad/footprints",
            "/Applications/KiCad/KiCad\.app/Contents/SharedSupport/footprints",
        \]

        # Also check environment variable
        if "KICAD9_FOOTPRINT_DIR" in os\.environ:
            possible_paths\.insert\(0, os\.environ\["KICAD9_FOOTPRINT_DIR"\]\)
        if "KICAD8_FOOTPRINT_DIR" in os\.environ:
            possible_paths\.insert\(0, os\.environ\["KICAD8_FOOTPRINT_DIR"\]\)"""
)


def _lib_fp_new(extra_roots):
    extras = "\n".join(
        f'            "{root.rstrip("/")}/share/kicad/footprints",'
        for root in extra_roots
    )
    return f"""        # {PATCH_TAG}
        possible_paths = [
            "/usr/share/kicad/footprints",
            "/usr/local/share/kicad/footprints",
            "C:/Program Files/KiCad/10.0/share/kicad/footprints",
            "C:/Program Files/KiCad/9.0/share/kicad/footprints",
            "C:/Program Files/KiCad/8.0/share/kicad/footprints",
{extras}
            "/Applications/KiCad/KiCad.app/Contents/SharedSupport/footprints",
        ]

        # Also check environment variable
        for _env in ("KICAD10_FOOTPRINT_DIR", "KICAD9_FOOTPRINT_DIR", "KICAD8_FOOTPRINT_DIR", "KICAD_FOOTPRINT_DIR"):
            if _env in os.environ:
                possible_paths.insert(0, os.environ[_env])"""


# ---------------------------------------------------------------------------
# Patch 3: dynamic_symbol_loader.py — find_kicad_symbol_libraries
# ---------------------------------------------------------------------------

_DSL_OLD_RE = re.compile(
    r"""        possible_paths = \[
            Path\("/usr/share/kicad/symbols"\),
            Path\("/usr/local/share/kicad/symbols"\),
            Path\("C:/Program Files/KiCad/9\.0/share/kicad/symbols"\),
            Path\("C:/Program Files/KiCad/8\.0/share/kicad/symbols"\),
            Path\("/Applications/KiCad/KiCad\.app/Contents/SharedSupport/symbols"\),"""
)


def _dsl_new(extra_roots):
    extras = "\n".join(
        f'            Path("{root.rstrip("/")}/share/kicad/symbols"),'
        for root in extra_roots
    )
    return f"""        # {PATCH_TAG}
        possible_paths = [
            Path("/usr/share/kicad/symbols"),
            Path("/usr/local/share/kicad/symbols"),
            Path("C:/Program Files/KiCad/10.0/share/kicad/symbols"),
            Path("C:/Program Files/KiCad/9.0/share/kicad/symbols"),
            Path("C:/Program Files/KiCad/8.0/share/kicad/symbols"),
{extras}
            Path("/Applications/KiCad/KiCad.app/Contents/SharedSupport/symbols"),"""


# ---------------------------------------------------------------------------
# Generic patch applier
# ---------------------------------------------------------------------------


def _apply_patch(file_path, old_re, new_block, dry_run=False, label=""):
    """Apply a single patch to file_path.

    Returns one of: 'patched', 'already-patched', 'no-match', 'dry-run'.
    """
    if not file_path.exists():
        print(f"  [{label}] SKIP — file not found: {file_path}")
        return "no-file"

    text = file_path.read_text(encoding="utf-8")

    if PATCH_TAG in text and _is_patch_for(text, file_path):
        print(f"  [{label}] already patched")
        return "already-patched"

    m = old_re.search(text)
    if not m:
        print(f"  [{label}] UNEXPECTED CONTENT — refusing to patch (file may "
              f"have changed upstream). Inspect manually: {file_path}")
        return "no-match"

    new_text = text[: m.start()] + new_block + text[m.end():]

    if dry_run:
        print(f"  [{label}] would patch {file_path} "
              f"(+{new_block.count(chr(10))} lines, "
              f"-{m.group(0).count(chr(10))} lines)")
        return "dry-run"

    file_path.write_text(new_text, encoding="utf-8")
    print(f"  [{label}] patched: {file_path}")
    return "patched"


def _is_patch_for(text, file_path):
    """Heuristic: the PATCH_TAG appears near the function we patch."""
    return PATCH_TAG in text


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------


def main():
    parser = argparse.ArgumentParser(
        description="Patch a local KiCAD-MCP-Server checkout with library-path fixes.",
    )
    parser.add_argument(
        "mcp_dir",
        type=Path,
        help="Path to the cloned KiCAD-MCP-Server directory",
    )
    parser.add_argument(
        "--kicad-root",
        action="append",
        default=[],
        help="KiCad install root to add to the path search list (repeatable). "
             "Example: --kicad-root K:/KiCad --kicad-root D:/MyKiCad",
    )
    parser.add_argument(
        "--kicad-python",
        help="Path to KiCad's bundled python.exe — if given, install "
             "kicad-skip into it via pip",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Report what would be patched without writing",
    )
    args = parser.parse_args()

    if not args.mcp_dir.is_dir():
        sys.exit(f"Not a directory: {args.mcp_dir}")

    py_cmds = args.mcp_dir / "python" / "commands"
    if not py_cmds.is_dir():
        sys.exit(f"This doesn't look like a KiCAD-MCP-Server checkout "
                 f"(missing {py_cmds})")

    print(f"Patching MCP at: {args.mcp_dir}")
    print(f"Extra install roots: {args.kicad_root or '(none)'}")
    print(f"Dry run: {args.dry_run}")
    print()

    results = []
    extras = args.kicad_root

    results.append(_apply_patch(
        py_cmds / "library_symbol.py",
        _LIB_SYMBOL_OLD_RE,
        _lib_symbol_new(extras),
        dry_run=args.dry_run,
        label="library_symbol",
    ))
    results.append(_apply_patch(
        py_cmds / "library.py",
        _LIB_FP_OLD_RE,
        _lib_fp_new(extras),
        dry_run=args.dry_run,
        label="library",
    ))
    results.append(_apply_patch(
        py_cmds / "dynamic_symbol_loader.py",
        _DSL_OLD_RE,
        _dsl_new(extras),
        dry_run=args.dry_run,
        label="dynamic_symbol_loader",
    ))

    if args.kicad_python and not args.dry_run:
        print()
        print(f"Installing kicad-skip into {args.kicad_python} ...")
        try:
            subprocess.run(
                [args.kicad_python, "-m", "pip", "install", "kicad-skip"],
                check=True,
            )
            results.append("pip-installed")
        except subprocess.CalledProcessError as e:
            print(f"  pip install failed: {e}")
            results.append("pip-failed")
    elif args.kicad_python and args.dry_run:
        print(f"\nWould install kicad-skip into {args.kicad_python}")

    # Summary
    print()
    print("Summary:")
    for r in results:
        print(f"  - {r}")

    if "no-match" in results:
        print()
        print("WARNING: at least one file did not match the expected pattern.")
        print("The MCP source has likely diverged from the version this patch")
        print("script targets. Inspect the affected file(s) and either update")
        print("this script's regexes or apply the change by hand.")
        sys.exit(2)


if __name__ == "__main__":
    main()
