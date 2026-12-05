#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Install a tiny working ICU layer for AdvHD games on Wine < 10.20."""
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
SRC_C = os.path.join(HERE, "icu-mini", "icu_mini_main.c")

SPECS = {
    "uloc_getDefault": "@ cdecl uloc_getDefault()",
    "ubrk_open": "@ cdecl ubrk_open(long str ptr long ptr)",
    "ubrk_first": "@ cdecl ubrk_first(ptr)",
    "utext_openUChars": "@ cdecl utext_openUChars(ptr ptr long ptr)",
    "utext_close": "@ cdecl utext_close(ptr)",
    "ubrk_current": "@ cdecl ubrk_current(ptr)",
    "ubrk_next": "@ cdecl ubrk_next(ptr)",
    "ubrk_setUText": "@ cdecl ubrk_setUText(ptr ptr ptr)",
    "ubrk_close": "@ cdecl ubrk_close(ptr)",
}

MAKEFILE = """MODULE    = icu.dll
IMPORTLIB = icu
EXTRADLLFLAGS = -Wb,--prefer-native
SOURCES   = main.c
"""
MARKER = "# Wine ICU mini compatibility layer: AdvHD symbols"


def log(msg):
    print(msg)


def read_text(path):
    with open(path, "rb") as f:
        return f.read().decode("utf-8", "surrogateescape")


def write_text(path, data):
    with open(path, "wb") as f:
        f.write(data.encode("utf-8", "surrogateescape"))


def parse_version(root):
    path = os.path.join(root, "VERSION")
    if not os.path.isfile(path):
        return None
    m = re.search(r"(\d+)\.(\d+)", read_text(path).strip()[:60])
    return (int(m.group(1)), int(m.group(2))) if m else None


def has_real_icu(root):
    return (os.path.isfile(os.path.join(root, "libs", "icucommon", "Makefile.in"))
            and os.path.isfile(os.path.join(root, "libs", "icui18n", "Makefile.in")))


def ensure_spec(root):
    path = os.path.join(root, "dlls", "icu", "icu.spec")
    if not os.path.isfile(path):
        log("dlls/icu/icu.spec: missing, skip")
        return False
    text = read_text(path)
    lines = text.splitlines()
    changed = False
    for name, new in SPECS.items():
        old_prefix = "@ stub " + name
        new_prefix = "@ cdecl " + name
        found = False
        for i, line in enumerate(lines):
            if line.startswith(old_prefix) or line.startswith(new_prefix):
                found = True
                if line != new:
                    lines[i] = new
                    log("icu.spec: %s -> %s" % (line, new))
                    changed = True
                break
        if not found:
            log("icu.spec: %s not found" % name)
    if changed:
        write_text(path, "\n".join(lines) + ("\n" if text.endswith("\n") else ""))
    return changed


def ensure_makefile(root):
    path = os.path.join(root, "dlls", "icu", "Makefile.in")
    text = read_text(path) if os.path.isfile(path) else ""
    if "MODULE" not in text or "IMPORTLIB" not in text:
        write_text(path, MAKEFILE)
        log("dlls/icu/Makefile.in: installed minimal Makefile")
        return True
    changed = False
    if "SOURCES" not in text:
        text += "SOURCES   = main.c\n"
        changed = True
    if MARKER not in text:
        text += MARKER + "\n"
        changed = True
    if changed:
        write_text(path, text)
        log("dlls/icu/Makefile.in: added main.c sources")
    return changed


def ensure_source(root):
    path = os.path.join(root, "dlls", "icu", "main.c")
    data = read_text(SRC_C)
    if os.path.isfile(path) and read_text(path) == data:
        log("dlls/icu/main.c: already installed")
        return False
    write_text(path, data)
    log("dlls/icu/main.c: installed")
    return True


def main():
    if len(sys.argv) < 2:
        print("usage: inject_icu_mini.py <wine-src-root>")
        return 2
    root = os.path.abspath(sys.argv[1])
    if not os.path.isdir(os.path.join(root, "dlls")):
        print("skip")
        return 0
    version = parse_version(root)
    log("Wine source: %s" % root)
    log("VERSION: %s" % ("%d.%d" % version if version else "unknown"))
    if version and version >= (10, 20):
        print("skip")
        return 0
    if has_real_icu(root):
        print("skip")
        return 0
    changed = ensure_spec(root)
    changed = ensure_makefile(root) or changed
    changed = ensure_source(root) or changed
    print("injected" if changed else "already")
    return 0


if __name__ == "__main__":
    sys.exit(main())
