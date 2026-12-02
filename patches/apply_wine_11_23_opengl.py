#!/usr/bin/env python3
"""Apply the OpenGL swapchain fallback fix exclusively to Wine 11.23."""
import argparse
from pathlib import Path
import re
import subprocess

PATCH = Path(__file__).resolve().with_name("wine-11.23-opengl-swapchain-context.patch")
FLAGS_PATCH = Path(__file__).resolve().with_name("wine-11.23-opengl-context-flags.patch")
CLIENT_POINTER_PATCH = Path(__file__).resolve().with_name("wine-11.23-opengl-client-pointer-guard.patch")
PATCHES = (FLAGS_PATCH, PATCH, CLIENT_POINTER_PATCH)


def apply_fix(source):
    source = Path(source).resolve()
    version = (source / "VERSION").read_text(encoding="utf-8").strip()
    if not re.fullmatch(r"Wine version 11\.23(?:[-+][0-9A-Za-z][0-9A-Za-z.+_-]*)?", version):
        if not re.fullmatch(r"Wine version [0-9]+\.[0-9]+(?:\.[0-9]+)*(?:[-+][0-9A-Za-z][0-9A-Za-z.+_-]*)?", version):
            raise RuntimeError(f"Unrecognized Wine VERSION: {version!r}")
        return f"skip: {version} (fix is restricted to 11.23)"
    if not (source / "dlls/win32u/opengl.c").is_file():
        raise RuntimeError("Wine 11.23 OpenGL source is missing")
    common = ["git", "apply", "--whitespace=error-all"]
    pending = []
    # Check every patch before changing the source. An older workflow may have
    # already installed the flags conversion, but not the swapchain cleanup.
    for patch in PATCHES:
        forward = subprocess.run(common + ["--check", str(patch)], cwd=source,
                                 text=True, capture_output=True)
        if forward.returncode == 0:
            pending.append(patch)
            continue
        reverse = subprocess.run(common + ["--check", "--reverse", str(patch)],
                                 cwd=source, text=True, capture_output=True)
        if reverse.returncode:
            raise RuntimeError(f"Wine 11.23 patch {patch.name} does not match; stopping before configure.\n"
                               + forward.stderr + reverse.stderr)
    for patch in pending:
        subprocess.run(common + [str(patch)], cwd=source, check=True,
                       text=True, capture_output=True)
    for patch in PATCHES:
        subprocess.run(common + ["--check", "--reverse", str(patch)], cwd=source,
                       check=True, text=True, capture_output=True)
    status = "applied" if pending else "already applied"
    return f"{status}: Wine 11.23 OpenGL flags, client-pointer and swapchain fixes; reverse checks passed"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path)
    args = parser.parse_args()
    try:
        print(apply_fix(args.source))
    except (OSError, RuntimeError, subprocess.CalledProcessError) as exc:
        parser.exit(1, f"Wine 11.23 OpenGL fix: {exc}\n")


if __name__ == "__main__":
    main()
