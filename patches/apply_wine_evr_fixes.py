#!/usr/bin/env python3
"""Apply the EVR input-format whitelist to every Wine tree the workflows build.

The upstream commits reproduced here are

    fbbde53 evr: reject input formats that cannot be rendered
    92e17c2 evr: bring the EVR video fixes from termux-glibc-mangohud into the source
    f47b2d7 evr: drop the duplicated input-type check from evr.c

fbbde53 and f47b2d7 net out to exactly the evr.c that fbbde53 already produced
(f47b2d7 removes the second, duplicated check that 92e17c2 added), so this
module applies that final state once. 92e17c2 also touches dlls/dxva2/main.c,
dlls/evr/mixer.c and dlls/evr/sample.c; those hunks are injected by the
fix_evr_dxva2 / fix_evr_mf_samples / fix_evr_mf_mixer_cpu /
fix_d3d9_stretchrect_sysmem helpers, which both jobs run for every branch.

EVR's renderer can only copy ARGB32/RGB32/YUY2/NV12 samples while its input
type check accepts almost anything, so a decoder that only offers e.g. YV12 can
connect successfully and then never deliver a single frame. The result is a
black video window with working audio. The fix makes the input type check
reject every subtype the renderer cannot copy, so the graph tries the next
format the decoder can provide and the existing videoconvert path produces a
format the renderer can copy.

Applied in this order, so every branch gets the fix:

  1. the checked-in patch, byte exact for the layout it was generated from
     (Wine 11.18 - 11.23);
  2. a semantic anchor injection that only depends on the
     evr_test_input_type() function and on the MFVideoFormat_* names that
     evr_render() already uses, which covers the other branches (Proton 9.0,
     Wine 10.x, 11.17, newer 12.x layouts, ...);
  3. a warning and an unchanged tree when neither applies, so a tree that
     cannot be handled never turns a build red.
"""
import argparse
from pathlib import Path
import re
import subprocess

MINIMUM = (11, 18)
NEWEST_KNOWN = (11, 23)
PATCH = "wine-evr-reject-unsupported-input.patch"
LABEL = "EVR input format whitelist"

SENTINEL = "Rejecting unsupported input type"
HELPER_NAME = "evr_is_supported_input_type"
SUPPORTED = (
    "MFVideoFormat_ARGB32",
    "MFVideoFormat_RGB32",
    "MFVideoFormat_YUY2",
    "MFVideoFormat_NV12",
)

DEF_RE = re.compile(r"^static\s+HRESULT\s+evr_test_input_type\s*\(")
ARG_RE = re.compile(r"AM_MEDIA_TYPE\s*\*\s*(\w+)")
ANCHORS = (
    re.compile(r"^\s*if\s*\(\s*!\s*filter->presenter\s*\)"),
    re.compile(r"^\s*(?:hr|result|ret)\s*="),
    re.compile(r"^\s*return\b"),
)
INCLUDE_RE = re.compile(r'^#\s*include\s+"')
INITGUID_RE = re.compile(r'^#\s*include\s+"initguid\.h"')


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


def read_source_version(source):
    """Return (raw VERSION text, parsed tuple or None). Never raises."""
    try:
        raw = (Path(source) / "VERSION").read_text(encoding="utf-8").strip()
    except (OSError, UnicodeDecodeError):
        return "", None
    try:
        return raw, parse_version(raw)
    except RuntimeError:
        return raw, None


def evr_source(source):
    return Path(source) / "dlls/evr/evr.c"


def already_patched(text):
    return SENTINEL in text or HELPER_NAME in text


def _match_paren(text, start):
    depth = 0
    for index in range(start, len(text)):
        char = text[index]
        if char == "(":
            depth += 1
        elif char == ")":
            depth -= 1
            if depth == 0:
                return index
    return -1


def _body_anchor(lines, brace_index):
    for index in range(brace_index + 1, len(lines)):
        stripped = lines[index].strip()
        if stripped == "}":
            break
        for pattern in ANCHORS:
            if pattern.match(lines[index]):
                return index
    return None


def _indent(line):
    return line[: len(line) - len(line.lstrip())] or "    "


def _block_lines(argument, indent):
    return [
        f"{indent}/* evr_render() can only copy ARGB32, RGB32, YUY2 and NV12 samples, so\n",
        f"{indent} * rejecting anything else here keeps the negotiation and the rendering\n",
        f"{indent} * capability in sync. Otherwise the graph successfully connects with an\n",
        f"{indent} * unsupported subtype and then silently drops every frame, which looks\n",
        f"{indent} * like a black video window with working audio (for example MPEG-1 YV12\n",
        f"{indent} * video rendered through EVR). */\n",
        f"{indent}if (!IsEqualGUID(&{argument}->subtype, &MFVideoFormat_ARGB32)\n",
        f"{indent}        && !IsEqualGUID(&{argument}->subtype, &MFVideoFormat_RGB32)\n",
        f"{indent}        && !IsEqualGUID(&{argument}->subtype, &MFVideoFormat_YUY2)\n",
        f"{indent}        && !IsEqualGUID(&{argument}->subtype, &MFVideoFormat_NV12))\n",
        f"{indent}{{\n",
        f'{indent}    WARN("{SENTINEL} %s.\\n", debugstr_guid(&{argument}->subtype));\n',
        f"{indent}    return VFW_E_TYPE_NOT_ACCEPTED;\n",
        f"{indent}}}\n",
    ]


def inject_include(lines, stop_index):
    """Make sure VFW_E_TYPE_NOT_ACCEPTED is available. Returns True if edited."""
    if any('"vfwmsgs.h"' in line for line in lines):
        return False
    target = None
    for index, line in enumerate(lines[:stop_index]):
        if INITGUID_RE.match(line):
            target = index
    if target is None:
        for index, line in enumerate(lines[:stop_index]):
            if INCLUDE_RE.match(line):
                target = index
    if target is None:
        return False
    if not lines[target].endswith("\n"):
        lines[target] += "\n"
    lines.insert(target + 1, '#include "vfwmsgs.h"\n')
    return True


def inject_whitelist(source):
    """Anchor based injection that works on any tree keeping evr_test_input_type()."""
    path = evr_source(source)
    text = path.read_text(encoding="utf-8", errors="surrogateescape")
    if already_patched(text):
        return "already applied"
    missing = [name for name in SUPPORTED if name not in text]
    if missing:
        return f"skip: evr.c never uses {', '.join(missing)}"
    lines = text.splitlines(keepends=True)
    definition = None
    for index, line in enumerate(lines):
        if DEF_RE.match(line):
            definition = index
            break
    if definition is None:
        return "skip: evr.c has no evr_test_input_type() definition"
    joined = "".join(lines)
    offset = len("".join(lines[:definition])) + lines[definition].index("(")
    close = _match_paren(joined, offset)
    if close < 0:
        return "skip: evr.c has an unbalanced evr_test_input_type() signature"
    argument = ARG_RE.search(joined[offset:close])
    if not argument:
        return "skip: evr_test_input_type() has no AM_MEDIA_TYPE parameter"
    argument = argument.group(1)
    edited = inject_include(lines, definition)
    if edited:
        joined = "".join(lines)
        for index, line in enumerate(lines):
            if DEF_RE.match(line):
                definition = index
                break
    brace = definition
    while brace < len(lines) and "{" not in lines[brace]:
        brace += 1
    if brace >= len(lines):
        return "skip: evr_test_input_type() has no body"
    anchor = _body_anchor(lines, brace)
    if anchor is None:
        return "skip: evr_test_input_type() body has no injection anchor"
    block = _block_lines(argument, _indent(lines[anchor]))
    lines[anchor:anchor] = block
    path.write_text("".join(lines), encoding="utf-8", errors="surrogateescape")
    if not already_patched(path.read_text(encoding="utf-8", errors="surrogateescape")):
        return "skip: semantic injection did not verify"
    return "applied"


def apply_patch(source):
    """Byte exact application of the checked-in patch. Returns a status or None."""
    patch = str(patch_path())
    common = ["git", "apply", "--whitespace=nowarn"]
    forward = subprocess.run(common + ["--check", patch], cwd=source,
                             text=True, capture_output=True)
    if forward.returncode != 0:
        return None
    applied = subprocess.run(common + [patch], cwd=source, text=True, capture_output=True)
    if applied.returncode != 0:
        return None
    verify = subprocess.run(common + ["--check", "--reverse", patch], cwd=source,
                            text=True, capture_output=True)
    if verify.returncode != 0:
        return None
    return "applied"


def apply_fix(source):
    source = Path(source).resolve()
    if not (source / "dlls").is_dir():
        return f"skip: {source} is not a Wine source tree"
    if not evr_source(source).is_file():
        return "skip: this tree has no dlls/evr/evr.c"
    raw_version, version = read_source_version(source)
    label = raw_version or "unknown version"
    if already_patched(evr_source(source).read_text(encoding="utf-8", errors="surrogateescape")):
        return f"already applied: {label} {LABEL}"
    status = apply_patch(source)
    if status == "applied":
        return f"applied: {label} {LABEL} [{PATCH}]"
    status = inject_whitelist(source)
    if status == "applied":
        return f"applied: {label} {LABEL} [semantic anchor injection]"
    if status == "already applied":
        return f"already applied: {label} {LABEL}"
    print(f"warning: {label}: {status}", flush=True)
    return f"skip: {label} ({status.removeprefix('skip: ')}; tree left unchanged)"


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
