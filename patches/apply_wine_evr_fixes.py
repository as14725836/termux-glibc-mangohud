#!/usr/bin/env python3
"""Apply the Wine EVR input-format fix to Wine 11.18 and every newer version.

EVR's renderer can only copy ARGB32/RGB32/YUY2/NV12 samples while its input
type check accepted almost anything, so a decoder offering YV12 could connect
and then never deliver a frame (black video with working audio). The patch
makes the input type check reject the formats the renderer cannot copy.

The evr.c layout is identical from 11.18 through 11.23. Versions newer than
the newest known layout are patched best-effort: a patch that no longer
matches only produces a warning instead of failing the build.
"""
import argparse
from pathlib import Path
import re
import subprocess

MINIMUM = (11, 18)
NEWEST_KNOWN = (11, 23)
PATCH = "wine-evr-reject-unsupported-input.patch"
LABEL = "EVR input format whitelist"


def patch_path():
    return Path(__file__).resolve().with_name(PATCH)


def parse_version(raw):
    match = re.fullmatch(r"Wine version ([0-9]+(?:\.[0-9]+)*)(?:[-+][0-9A-Za-z][0-9A-Za-z.+_-]*)?", raw)
    if not match:
        raise RuntimeError(f"Unrecognized Wine VERSION: {raw!r}")
    parts = [int(part) for part in match.group(1).split(".")]
    while len(parts) > 2 and parts[-1] == 0:
        parts.pop()
    return tuple(parts)


def apply_fix(source):
    source = Path(source).resolve()
    raw_version = (source / "VERSION").read_text(encoding="utf-8").strip()
    version = parse_version(raw_version)
    if version < MINIMUM:
        return f"skip: {raw_version} (EVR fix requires 11.18+)"
    if not (source / "dlls/evr/evr.c").is_file():
        raise RuntimeError(f"dlls/evr/evr.c is missing for {raw_version}")

    common = ["git", "apply", "--whitespace=error-all"]
    patch = str(patch_path())
    forward = subprocess.run(common + ["--check", patch], cwd=source,
                             text=True, capture_output=True)
    if forward.returncode == 0:
        subprocess.run(common + [patch], cwd=source, check=True,
                       text=True, capture_output=True)
        subprocess.run(common + ["--check", "--reverse", patch], cwd=source,
                       check=True, text=True, capture_output=True)
        return f"applied: {raw_version} {LABEL} [{PATCH}]"

    reverse = subprocess.run(common + ["--check", "--reverse", patch], cwd=source,
                             text=True, capture_output=True)
    if reverse.returncode == 0:
        return f"already applied: {raw_version} {LABEL}"
    if version > NEWEST_KNOWN:
        print(f"warning: {raw_version}: {LABEL} did not match this newer layout", flush=True)
        return f"skip: {raw_version} ({LABEL} did not match the newer layout; unchanged)"
    raise RuntimeError(f"{raw_version}: patch {PATCH} does not match; stopping before configure.\n"
                       + forward.stderr + reverse.stderr)


def main():
    parser = argparse.ArgumentParser(description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("source", type=Path)
    args = parser.parse_args()
    try:
        print(apply_fix(args.source))
    except (OSError, RuntimeError, subprocess.CalledProcessError) as exc:
        parser.exit(1, f"Wine EVR fix: {exc}\n")


if __name__ == "__main__":
    main()
