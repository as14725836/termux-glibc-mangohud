#!/usr/bin/env python3
"""Apply the Wine OpenGL fixes to Wine 11.18 and every newer version.

Each fix is selected by the source layout it was written against, so older
releases only receive the patches that match their code:

  * 11.19 - 11.21  internal-context flags (make_thread_context_current helper)
  * 11.22 - 11.23  internal-context flags (get_thread_context helper)
  * 11.21 +        GL_MESA_map_buffer_client_pointer entry-point guard
  * 11.23 +        remote swapchain texture-export context restore

Wine 11.18 has none of the affected code and is left untouched. Versions
newer than the newest known layout are patched best-effort: a patch that no
longer matches only produces a warning instead of failing the build.
"""
import argparse
from dataclasses import dataclass
from pathlib import Path
import re
import subprocess

MINIMUM = (11, 18)


@dataclass(frozen=True)
class Fix:
    label: str
    filename: str
    minimum: tuple
    maximum: tuple = None

    @property
    def path(self):
        return Path(__file__).resolve().with_name(self.filename)


FIXES = (
    Fix("internal context flags (legacy helper)", "wine-opengl-context-flags-legacy.patch", (11, 19), (11, 21)),
    Fix("internal context flags", "wine-11.23-opengl-context-flags.patch", (11, 22)),
    Fix("client-pointer guard", "wine-11.23-opengl-client-pointer-guard.patch", (11, 21)),
    Fix("swapchain context restore", "wine-11.23-opengl-swapchain-context.patch", (11, 23)),
)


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
        return f"skip: {raw_version} (OpenGL fixes require 11.18+)"
    applicable = [fix for fix in FIXES
                  if version >= fix.minimum and (fix.maximum is None or version <= fix.maximum)]
    if not applicable:
        return f"skip: {raw_version} (no OpenGL fix applies to this layout; unchanged)"
    if not (source / "dlls/win32u/opengl.c").is_file():
        raise RuntimeError(f"dlls/win32u/opengl.c is missing for {raw_version}")

    common = ["git", "apply", "--whitespace=error-all"]
    pending, applied, skipped, warnings = [], [], [], []
    newest = max(fix.maximum or fix.minimum for fix in FIXES)

    # Check everything before touching the tree so a mismatch never leaves a
    # half-patched source behind.
    for fix in FIXES:
        if version < fix.minimum:
            skipped.append(f"{fix.label} (needs {fix.minimum[0]}.{fix.minimum[1]}+)")
            continue
        if fix.maximum and version > fix.maximum:
            skipped.append(f"{fix.label} (layouts {fix.minimum[0]}.{fix.minimum[1]}-{fix.maximum[0]}.{fix.maximum[1]})")
            continue
        forward = subprocess.run(common + ["--check", str(fix.path)], cwd=source,
                                 text=True, capture_output=True)
        if forward.returncode == 0:
            pending.append(fix)
            continue
        reverse = subprocess.run(common + ["--check", "--reverse", str(fix.path)],
                                 cwd=source, text=True, capture_output=True)
        if reverse.returncode == 0:
            applied.append(f"{fix.label} (already applied)")
            continue
        if version > newest:
            warnings.append(f"{fix.label} did not match this newer layout")
            continue
        raise RuntimeError(f"{raw_version}: patch {fix.filename} does not match; stopping before configure.\n"
                           + forward.stderr + reverse.stderr)

    for fix in pending:
        subprocess.run(common + [str(fix.path)], cwd=source, check=True,
                       text=True, capture_output=True)
    for fix in pending:
        subprocess.run(common + ["--check", "--reverse", str(fix.path)], cwd=source,
                       check=True, text=True, capture_output=True)
        applied.append(fix.label)

    for warning in warnings:
        print(f"warning: {raw_version}: {warning}", flush=True)
    if pending:
        status = "applied"
    elif applied:
        status = "already applied"
    else:
        return f"skip: {raw_version} (no OpenGL fix applies to this layout; unchanged)"
    summary = f"{status}: {raw_version} OpenGL fixes [{', '.join(applied) or 'none new'}]"
    if skipped:
        summary += f"; skipped: {', '.join(skipped)}"
    return summary


def main():
    parser = argparse.ArgumentParser(description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("source", type=Path)
    args = parser.parse_args()
    try:
        print(apply_fix(args.source))
    except (OSError, RuntimeError, subprocess.CalledProcessError) as exc:
        parser.exit(1, f"Wine OpenGL fixes: {exc}\n")


if __name__ == "__main__":
    main()
